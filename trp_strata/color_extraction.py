"""Bounded, deterministic wallpaper analysis and GNOME-style theme generation.

The public entry point is :func:`extract_theme`.  Analysis is performed on no more
than 128x128 samples, in OKLab; GdkPixbuf is used only for image decoding.  The
module's clustering, contrast, gamut mapping, theme construction and exporters do
not depend on GTK or any third-party Python package.
"""
from collections import Counter, OrderedDict
import colorsys
import copy
import hashlib
import heapq
import json
import math
import os
import random
import struct


# Last-resort neutral for an empty sample set; normal fallbacks are derived from
# the wallpaper's dominant tone in _neutral_fallback_accent().
DEFAULT_ACCENT = "#808080"
MAX_SIDE = 128
CHROMA_SIDE = 512
QUANTIZED_COLORS = 128
CLUSTER_COUNT = 8
KMEANS_ITERATIONS = 16
CHROMA_THRESHOLD = 0.08
TIER_ONE_CHROMA = 0.12
TIER_ONE_MIN_SHARE = 0.0005
TONES = (0, 10, 20, 30, 40, 50, 60, 70, 80, 90, 95, 99, 100)
THEME_CACHE_SIZE = 24
THEME_VERSION = 3
TERMINAL_CONTRAST = 4.5
_THEME_CACHE = OrderedDict()


# --- sRGB / OKLab / OKLCH ---------------------------------------------------------

def _linearize(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _encode(c):
    c = max(0.0, min(1.0, c))
    return 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055


def to_oklab(rgb):
    """Convert an sRGB triple in 0..1 to OKLab."""
    r, g, b = (_linearize(max(0.0, min(1.0, float(c)))) for c in rgb)
    l = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s,
            1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s,
            0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s)


def _oklab_linear(lab):
    light, a, b = lab
    l = (light + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m = (light - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s = (light - 0.0894841775 * a - 1.2914855480 * b) ** 3
    return (4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
            -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
            -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s)


def from_oklab(lab):
    """Convert OKLab to an sRGB triple, clipping only for legacy callers.

    New theme colors use :func:`oklch_to_hex`, which reduces chroma before
    conversion instead of clipping individual channels.
    """
    return tuple(_encode(c) for c in _oklab_linear(lab))


def oklab_to_hex(lab):
    """Convert OKLab to sRGB by reducing chroma at fixed lightness and hue."""
    light, chroma, hue = _lab_to_lch(lab)
    return oklch_to_hex(light, chroma, hue)


def _lab_to_lch(lab):
    light, a, b = lab
    return light, math.hypot(a, b), math.degrees(math.atan2(b, a)) % 360


def _lch_to_lab(light, chroma, hue):
    angle = math.radians(hue % 360)
    return light, chroma * math.cos(angle), chroma * math.sin(angle)


def hex_to_rgb(value):
    value = value.lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    if len(value) != 6:
        raise ValueError("Expected a 3- or 6-digit hex color")
    try:
        return tuple(int(value[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError as error:
        raise ValueError("Invalid hex color") from error


def rgb_to_hex(rgb):
    return "#" + "".join(f"{round(max(0, min(1, c)) * 255):02X}" for c in rgb)


def _in_gamut(lab):
    return all(-1e-7 <= channel <= 1.0000001 for channel in _oklab_linear(lab))


def oklch_to_hex(light, chroma, hue):
    """Gamut-map by reducing OKLCH chroma at fixed hue and lightness."""
    light = max(0.0, min(1.0, float(light)))
    chroma = max(0.0, float(chroma))
    if chroma == 0 or _in_gamut(_lch_to_lab(light, chroma, hue)):
        return rgb_to_hex(_encode(c) for c in _oklab_linear(_lch_to_lab(light, chroma, hue)))
    low, high = 0.0, chroma
    for _ in range(22):
        middle = (low + high) / 2
        if _in_gamut(_lch_to_lab(light, middle, hue)):
            low = middle
        else:
            high = middle
    return rgb_to_hex(_encode(c) for c in _oklab_linear(_lch_to_lab(light, low, hue)))


def _distance(a, b):
    return sum((x - y) ** 2 for x, y in zip(a, b))


def _hue_distance(a, b):
    distance = abs((a - b) % 360)
    return min(distance, 360 - distance)


def luminance(color):
    r, g, b = ( _linearize(c) for c in hex_to_rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(foreground, background):
    lighter, darker = sorted((luminance(foreground), luminance(background)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


# --- bounded image loading ---------------------------------------------------------

def _pixbuf(path, decode_side=CHROMA_SIDE):
    """Decode at a bounded intermediate size and apply embedded orientation."""
    try:
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf
    except (ImportError, ValueError) as error:
        raise RuntimeError("Wallpaper decoding needs the system GdkPixbuf bindings") from error
    # Avoid upscaling small images: that would blend invisible RGB from transparent
    # pixels before we can discard them. Each analysis pass decodes only its bounded
    # working size (128px neutrals / 512px accent candidates).
    try:
        _format, source_width, source_height = GdkPixbuf.Pixbuf.get_file_info(os.fspath(path))
        if not source_width or not source_height:
            raise ValueError("Unsupported or corrupt image")
        target_width, target_height = min(source_width, decode_side), min(source_height, decode_side)
        pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(
            os.fspath(path), target_width, target_height, True)
        oriented = GdkPixbuf.Pixbuf.apply_embedded_orientation(pixbuf)
    except ValueError:
        raise
    except Exception as error:
        raise ValueError("Unable to decode wallpaper image") from error
    return oriented or pixbuf


def _area_resample_pixbuf(pixbuf, max_side=MAX_SIDE):
    """Return (OKLab, weight, luminance) samples using a linear-light box filter."""
    width, height = pixbuf.get_width(), pixbuf.get_height()
    if width < 1 or height < 1:
        raise ValueError("Image has no pixels")
    scale = min(1.0, max_side / max(width, height))
    out_w, out_h = max(1, int(round(width * scale))), max(1, int(round(height * scale)))
    data, stride, channels = pixbuf.get_pixels(), pixbuf.get_rowstride(), pixbuf.get_n_channels()
    has_alpha = pixbuf.get_has_alpha()

    # The common bounded-copy case maps to equally sized source boxes (512 -> 128).
    # Accumulate those boxes directly with a lookup table instead of materializing
    # a Python object for every source pixel and revisiting it during resampling.
    # This is still a true linear-light area average, including transparent-pixel
    # exclusion and semi-transparent compositing over black.
    if width % out_w == 0 and height % out_h == 0:
        box_w, box_h = width // out_w, height // out_h
        linear = tuple(_linearize(channel / 255) for channel in range(256))
        samples, converted = [], {}
        for oy in range(out_h):
            for ox in range(out_w):
                sums = [0.0, 0.0, 0.0]
                valid = 0
                for sy in range(oy * box_h, (oy + 1) * box_h):
                    row = sy * stride
                    for sx in range(ox * box_w, (ox + 1) * box_w):
                        i = row + sx * channels
                        alpha = data[i + 3] / 255 if has_alpha else 1.0
                        if alpha <= 0:
                            continue
                        valid += 1
                        if alpha == 1.0:
                            sums[0] += linear[data[i]]
                            sums[1] += linear[data[i + 1]]
                            sums[2] += linear[data[i + 2]]
                        else:
                            sums[0] += linear[data[i]] * alpha
                            sums[1] += linear[data[i + 1]] * alpha
                            sums[2] += linear[data[i + 2]] * alpha
                if not valid:
                    continue
                rgb_linear = tuple(channel / valid for channel in sums)
                key = tuple(round(channel * valid, 7) for channel in sums) + (valid,)
                converted_sample = converted.get(key)
                if converted_sample is None:
                    rgb = tuple(_encode(channel) for channel in rgb_linear)
                    lab = to_oklab(rgb)
                    lum = (0.2126 * rgb_linear[0] + 0.7152 * rgb_linear[1]
                           + 0.0722 * rgb_linear[2])
                    converted_sample = (lab, lum)
                    converted[key] = converted_sample
                samples.append((converted_sample[0], valid, converted_sample[1]))
        if not samples:
            return [(to_oklab((0.0, 0.0, 0.0)), 1.0, 0.0)]
        return samples

    # Decode the already bounded intermediate once. Alpha is composited over black
    # in linear RGB before box filtering; fully transparent pixels carry no weight.
    linear = []
    for y in range(height):
        row = y * stride
        current = []
        for x in range(width):
            i = row + x * channels
            alpha = data[i + 3] / 255 if has_alpha else 1.0
            if alpha <= 0:
                current.append(None)
                continue
            rgb = tuple(_linearize(data[i + j] / 255) * alpha for j in range(3))
            current.append((rgb, alpha))
        linear.append(current)

    samples = []
    for oy in range(out_h):
        y0, y1 = oy * height / out_h, (oy + 1) * height / out_h
        for ox in range(out_w):
            x0, x1 = ox * width / out_w, (ox + 1) * width / out_w
            total_area = valid_area = 0.0
            rgb_sum = [0.0, 0.0, 0.0]
            for sy in range(int(y0), min(height, int(math.ceil(y1)))):
                wy = min(y1, sy + 1) - max(y0, sy)
                for sx in range(int(x0), min(width, int(math.ceil(x1)))):
                    area = wy * (min(x1, sx + 1) - max(x0, sx))
                    total_area += area
                    pixel = linear[sy][sx]
                    if pixel is None:
                        continue
                    valid_area += area
                    for channel in range(3):
                        rgb_sum[channel] += pixel[0][channel] * area
            if valid_area <= 0:
                continue
            # The box's valid-pixel mean excludes transparent pixels. Semi-transparent
            # pixels were composited on black above, as specified.
            rgb = tuple(_encode(c / valid_area) for c in rgb_sum)
            lab = to_oklab(rgb)
            linear_rgb = tuple(c / valid_area for c in rgb_sum)
            lum = 0.2126 * linear_rgb[0] + 0.7152 * linear_rgb[1] + 0.0722 * linear_rgb[2]
            samples.append((lab, max(valid_area, total_area * 1e-12), lum))
    if not samples:
        # Entirely transparent images are treated as black rather than failing.
        samples.append((to_oklab((0.0, 0.0, 0.0)), 1.0, 0.0))
    return samples


def load_image(path, max_side=MAX_SIDE):
    """Load a bounded, area-filtered working copy as weighted OKLab samples."""
    decode_side = max_side if max_side >= CHROMA_SIDE else min(CHROMA_SIDE, max_side * 2)
    return _area_resample_pixbuf(_pixbuf(path, decode_side=decode_side), max_side=max_side)


def load_image_pair(path):
    """Return low-resolution neutral samples and the independent 512px chroma pass."""
    high = _pixbuf(path, decode_side=CHROMA_SIDE)
    # Generate distinct 128px and 512px analyses from the bounded decode. The
    # neutral downsample uses an exact linear-light area box filter; do not insert
    # an sRGB-scaled intermediate here.
    return _area_resample_pixbuf(high, MAX_SIDE), chroma_pass_pixbuf(high)


def _pixbuf_pixels(pixbuf):
    """Yield visible sRGB pixels, compositing partial alpha over black in linear light."""
    width, height = pixbuf.get_width(), pixbuf.get_height()
    data, stride, channels = pixbuf.get_pixels(), pixbuf.get_rowstride(), pixbuf.get_n_channels()
    has_alpha = pixbuf.get_has_alpha()
    composite_cache = {}
    for y in range(height):
        row = y * stride
        for x in range(width):
            i = row + x * channels
            alpha = data[i + 3] / 255 if has_alpha else 1.0
            if alpha <= 0:
                continue
            rgb = (data[i], data[i + 1], data[i + 2])
            if alpha < 1.0:
                key = (*rgb, data[i + 3])
                color = composite_cache.get(key)
                if color is None:
                    color = tuple(_encode(_linearize(c / 255) * alpha) for c in rgb)
                    composite_cache[key] = color
                yield color
            else:
                yield tuple(c / 255 for c in rgb)


# --- deterministic median cut and weighted OKLab k-means ---------------------------

def _normalise_samples(samples):
    result = []
    for sample in samples:
        if len(sample) == 3 and isinstance(sample[0], (tuple, list)):
            lab, weight, lum = sample
        elif len(sample) == 2 and isinstance(sample[0], (tuple, list)):
            lab, weight = sample
            rgb = from_oklab(lab)
            lin = tuple(_linearize(c) for c in rgb)
            lum = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
        else:
            rgb = tuple(max(0.0, min(1.0, float(c))) for c in sample[:3])
            lab = to_oklab(rgb)
            lin = tuple(_linearize(c) for c in rgb)
            lum = 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
            weight = sample[3] if len(sample) > 3 else 1.0
        weight = float(weight)
        if weight > 0 and math.isfinite(weight) and all(math.isfinite(float(c)) for c in lab):
            result.append((tuple(float(c) for c in lab), weight, float(lum)))
    if not result:
        result.append((to_oklab((0, 0, 0)), 1.0, 0.0))
    return result


def _weighted_centroid(points):
    total = sum(point[1] for point in points)
    return tuple(sum(point[0][axis] * point[1] for point in points) / total for axis in range(3)), total


def _median_cut(samples, limit=QUANTIZED_COLORS):
    """Quantize samples to a deterministic median-cut palette."""
    # Collapse near-identical colors before splitting. Coordinates are OKLab and the
    # binning is deliberately fine enough to retain useful gradients and noise.
    bins = {}
    for lab, weight, _lum in samples:
        key = (round(lab[0] * 255), round((lab[1] + 0.5) * 255), round((lab[2] + 0.5) * 255))
        if key in bins:
            old_lab, old_weight = bins[key]
            total = old_weight + weight
            bins[key] = (tuple((a * old_weight + b * weight) / total for a, b in zip(old_lab, lab)), total)
        else:
            bins[key] = (lab, weight)
    points = [(lab, weight) for _, (lab, weight) in sorted(bins.items())]
    if len(points) <= limit:
        return points
    def heap_entry(box, serial):
        if len(box) < 2:
            return None
        lows = [float("inf")] * 3
        highs = [float("-inf")] * 3
        weight = 0.0
        for lab, population in box:
            weight += population
            for axis in range(3):
                if lab[axis] < lows[axis]:
                    lows[axis] = lab[axis]
                if lab[axis] > highs[axis]:
                    highs[axis] = lab[axis]
        ranges = [highs[axis] - lows[axis] for axis in range(3)]
        axis = max(range(3), key=lambda a: (ranges[a], -a))
        score = ranges[axis] * math.sqrt(weight)
        return (-score, serial, axis, box)

    first = heap_entry(points, 0)
    heap = [first] if first else []
    leaves = []
    serial = 1
    while len(heap) + len(leaves) < limit:
        if not heap:
            break
        _negative_score, _serial, selected_axis, box = heapq.heappop(heap)
        box = sorted(box, key=lambda p: p[0][selected_axis])
        half = sum(p[1] for p in box) / 2
        accumulated, split_at = 0.0, 1
        for i, point in enumerate(box[:-1], 1):
            accumulated += point[1]
            if accumulated >= half:
                split_at = i
                break
        for child in (box[:split_at], box[split_at:]):
            entry = heap_entry(child, serial)
            serial += 1
            if entry:
                heapq.heappush(heap, entry)
            else:
                leaves.append(child)
    boxes = [entry[3] for entry in heap] + leaves
    result = [_weighted_centroid(box) for box in boxes]
    return sorted(result, key=lambda item: item[0])


def _weighted_choice(points, weights, rng):
    total = sum(weights)
    if total <= 0:
        return points[0]
    threshold = rng.random() * total
    current = 0.0
    for point, weight in zip(points, weights):
        current += weight
        if current >= threshold:
            return point
    return points[-1]


def quantize(samples, max_colors=QUANTIZED_COLORS):
    """Area-weighted median-cut quantizer in OKLab."""
    normalized = _normalise_samples(samples)
    if max_colors < 1:
        raise ValueError("max_colors must be positive")
    return _median_cut(normalized, max_colors)


def _kmeans(samples, k=CLUSTER_COUNT, iterations=KMEANS_ITERATIONS):
    if samples and isinstance(samples[0][0], (tuple, list)) and len(samples[0]) == 3:
        normalized = samples
    else:
        normalized = _normalise_samples(samples)
    points = _median_cut(normalized, QUANTIZED_COLORS)
    if not points:
        points = [(to_oklab((0, 0, 0)), 1.0)]
    k = max(1, min(int(k), len(points)))
    rng = random.Random(0x54525053)
    centers = [_weighted_choice(points, [p[1] for p in points], rng)[0]]
    while len(centers) < k:
        distances = [min(_distance(point[0], center) for center in centers) for point in points]
        weights = [point[1] * distance for point, distance in zip(points, distances)]
        if sum(weights) <= 1e-20:
            chosen = next((p[0] for p in points if p[0] not in centers), centers[-1])
        else:
            chosen = _weighted_choice(points, weights, rng)[0]
        centers.append(chosen)

    assignments = [0] * len(points)
    for _ in range(max(1, int(iterations))):
        buckets = [[] for _ in centers]
        for index, point in enumerate(points):
            cluster = min(range(k), key=lambda ci: (_distance(point[0], centers[ci]), ci))
            assignments[index] = cluster
            buckets[cluster].append(point)
        changed = False
        for ci, bucket in enumerate(buckets):
            if bucket:
                center, _weight = _weighted_centroid(bucket)
                if _distance(center, centers[ci]) > 1e-12:
                    changed = True
                centers[ci] = center
            else:
                # Deterministic farthest-point repair avoids empty clusters.
                farthest = max(range(len(points)), key=lambda i: (min(
                    _distance(points[i][0], c) for c in centers), -i))
                centers[ci] = points[farthest][0]
                changed = True
        if not changed:
            break

    buckets = [[] for _ in centers]
    for point in points:
        ci = min(range(k), key=lambda index: (_distance(point[0], centers[index]), index))
        buckets[ci].append(point)
    total = sum(point[1] for point in points)
    clusters = []
    for bucket in buckets:
        if not bucket:
            continue
        centroid, population = _weighted_centroid(bucket)
        mean_chroma = sum(math.hypot(p[0][1], p[0][2]) * p[1] for p in bucket) / population
        light, chroma, hue = _lab_to_lch(centroid)
        clusters.append({"lab": centroid, "lightness": light, "hue": hue,
                         "chroma": mean_chroma, "population": population / total})
    return sorted(clusters, key=lambda item: (-item["population"], item["hue"], item["lightness"]))


def cluster_colors(samples, k=CLUSTER_COUNT):
    """Quantize to 128 colors, then refine to weighted OKLab clusters."""
    return _kmeans(samples, k=k)


def neutral_pass(samples, k=CLUSTER_COUNT):
    """Analyze the low-resolution copy for weighted neutral/surface clusters."""
    normalized = _normalise_samples(samples)
    return {"samples": normalized, "clusters": _kmeans(normalized, k=k)}


def _weighted_median(values):
    values = sorted(values, key=lambda item: item[0])
    target = sum(weight for _value, weight in values) / 2
    accumulated = 0.0
    for value, weight in values:
        accumulated += weight
        if accumulated >= target:
            return value
    return values[-1][0]


# --- candidate scoring and tonal generation ----------------------------------------

def chroma_pass(pixels, min_chroma=CHROMA_THRESHOLD):
    """Histogram high-chroma colors by 10° hue and chroma without k-means.

    Pixels are grouped into small 5-bit RGB bins to cap memory on photographs, but
    each bin retains an original pixel as its representative; colors are never
    averaged. This preserves flat brand colors and makes edge antialiasing harmless.
    """
    buckets = {}
    total = 0
    for pixel in pixels:
        if len(pixel) == 2 and isinstance(pixel[0], (tuple, list)):
            rgb, weight = pixel
        else:
            rgb, weight = pixel[:3], pixel[3] if len(pixel) > 3 else 1.0
        if any(float(channel) > 1 for channel in rgb):
            rgb = tuple(float(channel) / 255 for channel in rgb)
        rgb8 = tuple(max(0, min(255, round(float(channel) * 255))) for channel in rgb)
        weight = float(weight)
        if weight <= 0:
            continue
        total += weight
        key = (rgb8[0] >> 3) << 10 | (rgb8[1] >> 3) << 5 | (rgb8[2] >> 3)
        spread = max(rgb8) - min(rgb8)
        entry = buckets.get(key)
        if entry is None:
            buckets[key] = [weight, rgb8, spread]
        else:
            entry[0] += weight
            # Keep the most saturated real member of a quantized bin, deterministically.
            if spread > entry[2] or (spread == entry[2] and rgb8 > entry[1]):
                entry[1], entry[2] = rgb8, spread

    hue_members = {}
    histogram = {}
    for key in sorted(buckets):
        weight, rgb8, _spread = buckets[key]
        rgb = tuple(channel / 255 for channel in rgb8)
        lab = to_oklab(rgb)
        light, chroma, hue = _lab_to_lch(lab)
        if chroma < min_chroma:
            continue
        hue_bin = int(hue // 10) % 36
        chroma_bin = int(chroma / 0.02)
        histogram[(hue_bin, chroma_bin)] = histogram.get((hue_bin, chroma_bin), 0.0) + weight
        hue_members.setdefault(hue_bin, []).append({
            "hex": rgb_to_hex(rgb), "lab": lab, "hue": hue,
            "lightness": light, "chroma": chroma, "weight": weight,
        })

    candidates = []
    for hue_bin, members in sorted(hue_members.items()):
        hue_share = sum(member["weight"] for member in members) / max(total, 1.0)
        hue_weight = sum(member["weight"] for member in members)
        density_floor = max(min(2.0, total * 0.00001), hue_weight * 0.005)
        dense = [member for member in members if member["weight"] >= density_floor]
        if not dense:
            continue
        # Select a real, dense high-chroma member rather than a hue/lightness mean.
        seed = min(dense, key=lambda member: (-member["chroma"], -member["weight"], member["hex"]))
        if seed["chroma"] >= TIER_ONE_CHROMA and hue_share >= TIER_ONE_MIN_SHARE:
            tier = 1
        elif 0.04 <= seed["chroma"] < TIER_ONE_CHROMA:
            tier = 2
        else:
            continue
        candidates.append({**seed, "hue_bin": hue_bin, "share": hue_share, "tier": tier})
    swatches = [{"hex": rgb_to_hex(tuple(channel / 255 for channel in rgb8)),
                 "share": weight / max(total, 1.0)}
                for weight, rgb8, _spread in sorted(
                    buckets.values(), key=lambda entry: (-entry[0], entry[1]))[:8]]
    return {"total": total, "histogram": histogram,
            "candidates": candidates, "swatches": swatches}


def chroma_pass_image(path, max_side=CHROMA_SIDE):
    """Run the chroma pass on an independent, bounded 512px image copy."""
    return chroma_pass_pixbuf(_pixbuf(path, decode_side=max_side))


def chroma_pass_pixbuf(pixbuf):
    """Analyze a decoded bounded copy without clustering or averaging chroma.

    A deterministic checkerboard evaluates half the 512px samples, then doubles
    their weights. This retains small solid regions (including corner blocks) while
    keeping the pure-Python scan within the slideshow budget.
    """
    channels = pixbuf.get_n_channels()
    if not pixbuf.get_has_alpha():
        pixbuf = pixbuf.add_alpha(False, 0, 0, 0)
    channels = pixbuf.get_n_channels()
    data, stride = pixbuf.get_pixels(), pixbuf.get_rowstride()
    width, height = pixbuf.get_width(), pixbuf.get_height()
    exemplars = {}
    composite_cache = {}

    def quantized_pixels():
        for y in range(height):
            start = y & 1
            row_start = y * stride + start * channels
            row_end = y * stride + width * channels
            row = data[row_start:row_end]
            usable = len(row) // 8 * 8
            for r, g, b, alpha, _r2, _g2, _b2, _a2 in struct.iter_unpack("8B", row[:usable]):
                if alpha == 0:
                    continue
                if alpha < 255:
                    key_rgba = (r, g, b, alpha)
                    composited = composite_cache.get(key_rgba)
                    if composited is None:
                        a = alpha / 255
                        composited = tuple(max(0, min(255, round(
                            _encode(_linearize(channel / 255) * a) * 255)))
                                           for channel in (r, g, b))
                        composite_cache[key_rgba] = composited
                    r, g, b = composited
                key = (r >> 3) << 10 | (g >> 3) << 5 | (b >> 3)
                if key not in exemplars:
                    exemplars[key] = (r, g, b)
                yield key
            # Keep the final checkerboard pixel in rows with an odd number of
            # remaining columns; otherwise one edge can lose enough weight to
            # push a 0.05% corner accent below its eligibility threshold.
            if len(row) - usable == 4:
                r, g, b, alpha = struct.unpack_from("4B", row, usable)
                if alpha:
                    if alpha < 255:
                        key_rgba = (r, g, b, alpha)
                        composited = composite_cache.get(key_rgba)
                        if composited is None:
                            a = alpha / 255
                            composited = tuple(max(0, min(255, round(
                                _encode(_linearize(channel / 255) * a) * 255)))
                                               for channel in (r, g, b))
                            composite_cache[key_rgba] = composited
                        r, g, b = composited
                    key = (r >> 3) << 10 | (g >> 3) << 5 | (b >> 3)
                    if key not in exemplars:
                        exemplars[key] = (r, g, b)
                    yield key

    counts = Counter(quantized_pixels())
    weighted_pixels = ((tuple(channel / 255 for channel in exemplars[key]), count * 2)
                       for key, count in counts.items())
    return chroma_pass(weighted_pixels)


def _pop_term(share):
    denominator = math.log10(0.05 / TIER_ONE_MIN_SHARE)
    return max(0.0, min(1.0, math.log10(max(share, 1e-12) / TIER_ONE_MIN_SHARE) / denominator))


def score_candidates(candidates):
    """Rank chroma-pass candidates by tier, chroma and logarithmic population."""
    candidates = [dict(item) for item in candidates]
    if not candidates:
        return []
    for item in candidates:
        item["score"] = (item["chroma"] / 0.30) * (0.4 + 0.6 * _pop_term(item["share"]))
    return sorted(candidates, key=lambda item: (item["tier"], -item["score"],
                                                -item["share"], item["hue"], item["hex"]))


def select_accent(chroma_result, accent_hint=None):
    """Select the seed, honoring tier priority and an optional nearby hue hint."""
    candidates = chroma_result.get("candidates", [])
    if accent_hint and candidates:
        hint_hue = _lab_to_lch(to_oklab(hex_to_rgb(accent_hint)))[2]
        preferred = [item for item in candidates if _hue_distance(item["hue"], hint_hue) <= 30]
        if preferred:
            candidates = preferred
    ranked = score_candidates(candidates)
    return ranked[0] if ranked else None


def _variant_chroma(chroma, variant, vibrance):
    scale = {"tonal": 0.88, "vibrant": 1.25, "neutral": 0.52, "monochrome": 0.12}[variant]
    return max(0.0, min(0.32, chroma * scale * vibrance))


def _ramp(hue, chroma, variant="tonal"):
    scale = 0.0 if variant == "monochrome" else 1.0
    return {str(tone): oklch_to_hex(tone / 100, chroma * scale, hue) for tone in TONES}


def adjust_color(hue, chroma, background, preferred_lightness=0.5, prefer_light=True):
    """Tune a same-hue text/icon color for WCAG 4.5:1 contrast on ``background``."""
    return _safe_color(hue, chroma, background, prefer_light, preferred_lightness)


def tonal_ramp(hue, chroma, variant="tonal"):
    """Generate the standard 0–100 OKLCH ramp with sRGB gamut mapping."""
    return _ramp(hue, chroma, variant)


def _safe_color(hue, chroma, background, prefer_light, preferred_lightness):
    """Choose a same-hue, gamut-safe color with WCAG text contrast."""
    preferred_lightness = max(0.01, min(0.99, preferred_lightness))
    preferred = oklch_to_hex(preferred_lightness, chroma, hue)
    if contrast(preferred, background) >= 4.5:
        return preferred
    choices = []
    for endpoint in (0.01, 0.99):
        end_color = oklch_to_hex(endpoint, chroma, hue)
        if contrast(end_color, background) < 4.5:
            continue
        low, high = sorted((endpoint, preferred_lightness))
        # The contrast-safe endpoint is either lighter or darker than the requested
        # tone. Binary-search the nearest safe point on that monotonic branch.
        for _ in range(12):
            middle = (low + high) / 2
            color = oklch_to_hex(middle, chroma, hue)
            passes = contrast(color, background) >= 4.5
            if endpoint < preferred_lightness:
                if passes:
                    low = middle
                else:
                    high = middle
            else:
                if passes:
                    high = middle
                else:
                    low = middle
        light = low if endpoint < preferred_lightness else high
        color = oklch_to_hex(light, chroma, hue)
        choices.append((abs(light - preferred_lightness), -contrast(color, background), color))
    if choices:
        return min(choices)[2]
    # The endpoints (near black / near white) guarantee a readable fallback.
    return oklch_to_hex(0.02 if not prefer_light else 0.98, min(chroma, 0.08), hue)


def _accent_pair(hue, chroma, prefer_light):
    target = 0.45 if prefer_light else 0.66
    def pair(light):
        bg = oklch_to_hex(light, chroma, hue)
        white_ratio = contrast("#FFFFFF", bg)
        dark_ratio = contrast("#111111", bg)
        fg, ratio = ("#FFFFFF", white_ratio) if white_ratio >= dark_ratio else ("#111111", dark_ratio)
        return bg, fg, ratio
    background, foreground, ratio = pair(target)
    if ratio >= 4.5:
        return background, foreground
    # Find the nearest passing lightness in 0.01 steps. Typical light/dark targets
    # pass immediately; the bounded scan handles unusual high-luminance hues.
    for offset in range(1, 51):
        for light in (target - offset / 100, target + offset / 100):
            if not 0.01 <= light <= 0.99:
                continue
            background, foreground, ratio = pair(light)
            if ratio >= 4.5:
                return background, foreground
    # Extremely unusual input: lower chroma, retain hue, and retry a useful midpoint.
    for reduced in (chroma * 0.65, chroma * 0.35, 0.0):
        for light in (0.35, 0.65, 0.50):
            background = oklch_to_hex(light, reduced, hue)
            white_ratio, dark_ratio = contrast("#FFFFFF", background), contrast("#111111", background)
            foreground = "#FFFFFF" if white_ratio >= dark_ratio else "#111111"
            if max(white_ratio, dark_ratio) >= 4.5:
                return background, foreground
    return "#000000", "#FFFFFF"


def _semantic_hue(base, accent_hue):
    delta = (accent_hue - base + 180) % 360 - 180
    return (base + max(-12.0, min(12.0, delta))) % 360


def _scheme(neutral_hue, neutral_chroma, variant, accent, semantic):
    dark = variant.get("dark", False)
    neutral_scale = 0.0 if variant["variant"] == "monochrome" else 0.45 if variant["variant"] == "neutral" else 1.0
    nc = neutral_chroma * neutral_scale
    # Values stay within the requested tonal neighborhoods while retaining a gentle
    # wallpaper hue. View backgrounds are not made darker than the window background.
    if dark:
        tones = {"window": 12, "view": 10, "header": 18, "card": 20,
                 "popover": 23, "dialog": 23, "sidebar": 15, "fg": 93}
    else:
        tones = {"window": 97, "view": 100, "header": 94, "card": 100,
                 "popover": 99, "dialog": 98, "sidebar": 95, "fg": 12}
    surfaces = {name: oklch_to_hex(light / 100, nc, neutral_hue)
                for name, light in tones.items() if name != "fg"}
    fg = oklch_to_hex(tones["fg"] / 100, min(nc, 0.02), neutral_hue)
    # A single foreground tuned against the window is also readable on views/cards.
    if contrast(fg, surfaces["window"]) < 4.5:
        fg = _safe_color(neutral_hue, 0.015, surfaces["window"], not dark,
                         0.92 if dark else 0.12)
    accent_bg, accent_fg = _accent_pair(accent["hue"], accent["chroma"], not dark)
    accent_color = _safe_color(accent["hue"], accent["chroma"], surfaces["window"],
                               dark, 0.76 if dark else 0.34)
    result = {
        "accent_color": accent_color, "accent_bg_color": accent_bg, "accent_fg_color": accent_fg,
        "window_bg_color": surfaces["window"], "window_fg_color": fg,
        "view_bg_color": surfaces["view"], "view_fg_color": fg,
        "headerbar_bg_color": surfaces["header"], "headerbar_fg_color": fg,
        "headerbar_border_color": _safe_color(neutral_hue, min(nc, 0.03), surfaces["header"],
                                                not dark, 0.82 if dark else 0.3),
        "card_bg_color": surfaces["card"], "card_fg_color": fg,
        "popover_bg_color": surfaces["popover"], "popover_fg_color": fg,
        "dialog_bg_color": surfaces["dialog"], "dialog_fg_color": fg,
        "sidebar_bg_color": surfaces["sidebar"], "sidebar_fg_color": fg,
        "shade_color": "#000000" if dark else "#111111",
        "scrollbar_outline_color": "#000000" if dark else "#FFFFFF",
    }
    for name, hue, chroma in semantic:
        bg, semantic_fg = _accent_pair(hue, chroma, not dark)
        text = _safe_color(hue, chroma, surfaces["window"], dark,
                           0.76 if dark else 0.34)
        result[name + "_color"] = text
        result[name + "_bg_color"] = bg
        result[name + "_fg_color"] = semantic_fg
    return result


def _mix_oklab(foreground, background, foreground_share):
    """Mix two sRGB colors perceptually, never by averaging encoded channels."""
    left, right = to_oklab(hex_to_rgb(foreground)), to_oklab(hex_to_rgb(background))
    return oklab_to_hex(tuple(a * foreground_share + b * (1 - foreground_share)
                              for a, b in zip(left, right)))


def _cluster_hex(cluster):
    return oklab_to_hex(cluster["lab"])


def _tone_from_base(base, delta, variant="tonal"):
    if abs(delta) < 1e-12:
        return base
    light, chroma, hue = _lab_to_lch(to_oklab(hex_to_rgb(base)))
    if chroma < 0.03:
        chroma = 0.0
    elif variant not in ("vibrant",):
        chroma = min(chroma, 0.008)
    if variant in ("neutral", "monochrome"):
        chroma = 0.0
    return oklch_to_hex(max(0.0, min(1.0, light + delta)), chroma, hue)


def _choose_fg(background, preferred, alternate):
    if contrast(preferred, background) >= 4.5:
        return preferred
    if contrast(alternate, background) >= 4.5:
        return alternate
    # Search the black/white lightness direction while retaining the preferred hue.
    lab = to_oklab(hex_to_rgb(preferred))
    light, chroma, hue = _lab_to_lch(lab)
    return _safe_color(hue, chroma, background, luminance(preferred) > luminance(background), light)


def _adjust_accent_bg(seed):
    """Keep the exact seed if either required foreground gives text contrast."""
    near_black = "#111111"
    white = "#FFFFFF"
    if contrast(near_black, seed) >= 4.5:
        return seed, near_black
    if contrast(white, seed) >= 4.5:
        return seed, white
    light, chroma, hue = _lab_to_lch(to_oklab(hex_to_rgb(seed)))
    # Move only as much OKLCH lightness as necessary, then reduce chroma if gamut
    # or contrast leaves no viable point. This is not used for the Nook orange.
    for delta in [step * 0.005 for step in range(1, 161)]:
        for candidate_light in (light - delta, light + delta):
            if not 0.01 <= candidate_light <= 0.99:
                continue
            candidate = oklch_to_hex(candidate_light, chroma, hue)
            if contrast(near_black, candidate) >= 4.5:
                return candidate, near_black
            if contrast(white, candidate) >= 4.5:
                return candidate, white
    for reduced in (chroma * 0.8, chroma * 0.6, chroma * 0.3, 0.0):
        candidate = oklch_to_hex(light, reduced, hue)
        if contrast(near_black, candidate) >= 4.5:
            return candidate, near_black
        if contrast(white, candidate) >= 4.5:
            return candidate, white
    return "#000000", "#FFFFFF"


def _safe_accent_text(seed, window_bg):
    if contrast(seed, window_bg) >= 4.5:
        return seed
    light, chroma, hue = _lab_to_lch(to_oklab(hex_to_rgb(seed)))
    prefer_light = luminance(window_bg) < luminance(seed)
    return _safe_color(hue, chroma, window_bg, prefer_light, light)


def _semantic_hues(accent_hue):
    """Return recognizable semantic hues, harmonized at most 10° from their bases."""
    result = {}
    for name, base in (("destructive", 2.0), ("error", 2.0),
                       ("success", 140.0), ("warning", 82.0)):
        hue = (base + max(-10.0, min(10.0, (accent_hue - base + 180) % 360 - 180))) % 360
        if name in ("destructive", "error") and _hue_distance(hue, accent_hue) < 25:
            choices = ((accent_hue - 25) % 360, (accent_hue + 25) % 360)
            hue = min(choices, key=lambda option: _hue_distance(option, base))
        result[name] = hue
    return result


def _semantic_pair(hue, window_bg, dark):
    chroma = 0.18
    bg = oklch_to_hex(0.64 if dark else 0.52, chroma, hue)
    bg, fg = _adjust_accent_bg(bg)
    text = _safe_accent_text(bg, window_bg)
    return text, bg, fg


def _anchored_scheme(mode, surfaces, foreground, muted_foreground, accent_seed,
                     accent_hue, accent_chroma, semantic_hues):
    dark = mode == "dark"
    accent_bg, accent_fg = _adjust_accent_bg(accent_seed)
    accent_color = _safe_accent_text(accent_seed, surfaces["window"])
    colors = {
        "accent_color": accent_color,
        "accent_bg_color": accent_bg,
        "accent_fg_color": accent_fg,
        "window_bg_color": surfaces["window"],
        "window_fg_color": foreground,
        "view_bg_color": surfaces["view"],
        "view_fg_color": foreground,
        "headerbar_bg_color": surfaces["header"],
        "headerbar_fg_color": foreground,
        "headerbar_border_color": surfaces["border"],
        "card_bg_color": surfaces["card"],
        "card_fg_color": foreground,
        "popover_bg_color": surfaces["popover"],
        "popover_fg_color": foreground,
        "dialog_bg_color": surfaces["dialog"],
        "dialog_fg_color": foreground,
        "sidebar_bg_color": surfaces["sidebar"],
        "sidebar_fg_color": foreground,
        "shade_color": "#000000" if dark else "#111111",
        "scrollbar_outline_color": surfaces["border"],
        "muted_fg_color": muted_foreground,
        "hover_bg_color": surfaces["hover"],
    }
    for name, hue in semantic_hues.items():
        text, bg, fg = _semantic_pair(hue, surfaces["window"], dark)
        colors[name + "_color"] = text
        colors[name + "_bg_color"] = bg
        colors[name + "_fg_color"] = fg
    return colors


def _contrast_safe_color(hue, chroma, background, preferred_lightness,
                         minimum=TERMINAL_CONTRAST):
    """Return the closest hue-preserving colour that meets ``minimum`` contrast.

    ``_safe_color`` is intentionally optimized for the common 4.5:1 text case.
    Terminal palettes need a second, defensive pass because every one of their
    sixteen slots is a foreground colour, including the traditionally dark
    ``black`` slot on a dark background.  The bounded search also checks the
    actual encoded hex values, after gamut mapping and rounding.
    """
    preferred_lightness = max(0.01, min(0.99, float(preferred_lightness)))
    preferred = oklch_to_hex(preferred_lightness, chroma, hue)
    if contrast(preferred, background) >= minimum:
        return preferred

    # Keep the fast path used by all existing role generation, then verify it
    # against the requested threshold.  This preserves stable colours when a
    # role already passes while making the terminal path harder to regress.
    candidate = _safe_color(hue, chroma, background,
                            preferred_lightness >= 0.5, preferred_lightness)
    if contrast(candidate, background) >= minimum:
        return candidate

    # Search progressively less saturated ramps.  At each level choose the
    # nearest passing tone, with stronger contrast as a deterministic tie-break.
    choices = []
    for chroma_scale in (1.0, 0.8, 0.6, 0.35, 0.0):
        current_chroma = max(0.0, chroma * chroma_scale)
        for step in range(1, 100):
            lightness = step / 100
            colour = oklch_to_hex(lightness, current_chroma, hue)
            ratio = contrast(colour, background)
            if ratio >= minimum:
                choices.append((abs(lightness - preferred_lightness),
                                -ratio, chroma_scale, lightness, colour))
        if choices:
            break
    if choices:
        return min(choices)[4]

    # Black or white always provides the most useful last resort for a normal
    # sRGB background.  Keep the fallback explicit for malformed/custom input.
    return max(("#111111", "#FFFFFF", "#000000"),
               key=lambda colour: contrast(colour, background))


def _lch_from_hex(colour):
    return _lab_to_lch(to_oklab(hex_to_rgb(colour)))


def _terminal_harmonized_hue(base, accent_hue, limit=12.0):
    """Move a standard terminal hue slightly toward the wallpaper accent."""
    delta = (accent_hue - base + 180) % 360 - 180
    return (base + max(-limit, min(limit, delta))) % 360


def build_terminal_palette(scheme, mode="dark"):
    """Build a readable, wallpaper-harmonized 16-colour terminal palette.

    Terminal colours are deliberately generated separately from GTK roles.  A
    surface or a filled control can be attractive in a widget while being an
    unusable terminal foreground.  Every returned slot is checked against the
    scheme's terminal background at ``TERMINAL_CONTRAST`` after conversion to
    hex, including black/bright-black and white/bright-white.
    """
    if mode not in ("light", "dark"):
        raise ValueError("mode must be light or dark")
    background = scheme.get("window_bg_color", scheme.get("paper"))
    if not background:
        raise ValueError("scheme needs a window_bg_color or paper background")
    dark = mode == "dark"
    _accent_light, accent_chroma, accent_hue = _lch_from_hex(
        scheme.get("accent_color", scheme.get("accent_text",
                                            scheme.get("accent_bg_color",
                                                       scheme.get("accent", "#808080")))))

    def role_seed(name, fallback_hue):
        colour = scheme.get(name + "_color")
        if colour:
            light, chroma, hue = _lch_from_hex(colour)
            return hue, max(0.06, min(0.24, chroma * 1.05))
        return fallback_hue, max(0.08, min(0.22, accent_chroma * 1.05))

    # Semantic hues keep their familiar meanings.  The wallpaper accent gives
    # the standard blue/magenta/cyan families a restrained, perceptual tint
    # without turning (for example) a red error into an arbitrary accent hue.
    red_hue, red_chroma = role_seed("destructive", 2.0)
    green_hue, green_chroma = role_seed("success", 142.0)
    yellow_hue, yellow_chroma = role_seed("warning", 82.0)
    blue_hue = _terminal_harmonized_hue(250.0, accent_hue)
    magenta_hue = _terminal_harmonized_hue(315.0, accent_hue)
    cyan_hue = _terminal_harmonized_hue(195.0, accent_hue)
    default_chroma = max(0.08, min(0.22, accent_chroma * 1.05 + 0.025))

    def neutral(lightness):
        return _contrast_safe_color(0.0, 0.0, background, lightness)

    def colour(hue, chroma, lightness):
        return _contrast_safe_color(hue, chroma, background, lightness)

    # In a light terminal, even "bright white" has to become a readable dark
    # neutral.  The slots remain ordered from darker to lighter within the
    # available contrast-safe range, rather than silently becoming white text
    # on a white background.
    if dark:
        black, bright_black = neutral(0.54), neutral(0.68)
        white, bright_white = neutral(0.82), neutral(0.95)
        normal_lightness, bright_lightness = 0.62, 0.79
    else:
        black, bright_black = neutral(0.10), neutral(0.25)
        white, bright_white = neutral(0.34), neutral(0.42)
        normal_lightness, bright_lightness = 0.30, 0.40

    normal = (
        colour(red_hue, red_chroma, normal_lightness),
        colour(green_hue, green_chroma, normal_lightness),
        colour(yellow_hue, yellow_chroma, normal_lightness),
        colour(blue_hue, default_chroma, normal_lightness),
        colour(magenta_hue, default_chroma, normal_lightness),
        colour(cyan_hue, default_chroma, normal_lightness),
    )
    bright = (
        colour(red_hue, min(0.26, red_chroma * 1.08), bright_lightness),
        colour(green_hue, min(0.26, green_chroma * 1.08), bright_lightness),
        colour(yellow_hue, min(0.26, yellow_chroma * 1.08), bright_lightness),
        colour(blue_hue, min(0.26, default_chroma * 1.08), bright_lightness),
        colour(magenta_hue, min(0.26, default_chroma * 1.08), bright_lightness),
        colour(cyan_hue, min(0.26, default_chroma * 1.08), bright_lightness),
    )
    result = [black, *normal, white, bright_black, *bright, bright_white]

    # A final invariant check protects callers that provide unusual custom
    # schemes and documents the contract of this function in executable form.
    for index, colour_value in enumerate(result):
        if contrast(colour_value, background) < TERMINAL_CONTRAST:
            light, chroma, hue = _lch_from_hex(colour_value)
            result[index] = _contrast_safe_color(
                hue, chroma, background, light)
    return result


def _validate_scheme_contrast(colors):
    """Repair text roles after all surface colours have been generated."""
    pairs = [
        ("window_fg_color", "window_bg_color"),
        ("view_fg_color", "view_bg_color"),
        ("headerbar_fg_color", "headerbar_bg_color"),
        ("card_fg_color", "card_bg_color"),
        ("popover_fg_color", "popover_bg_color"),
        ("dialog_fg_color", "dialog_bg_color"),
        ("sidebar_fg_color", "sidebar_bg_color"),
        ("muted_fg_color", "window_bg_color"),
        ("accent_color", "window_bg_color"),
        ("accent_fg_color", "accent_bg_color"),
    ]
    for name in ("destructive", "success", "warning", "error"):
        pairs.extend(((name + "_color", "window_bg_color"),
                      (name + "_fg_color", name + "_bg_color")))
    repairs = 0
    for foreground, background in pairs:
        if contrast(colors[foreground], colors[background]) >= TERMINAL_CONTRAST:
            continue
        light, chroma, hue = _lch_from_hex(colors[foreground])
        colors[foreground] = _contrast_safe_color(
            hue, chroma, colors[background], light)
        repairs += 1
    return repairs


def _validated_options(options=None):
    options = dict(options or {})
    variant = options.get("variant", "tonal")
    if variant not in ("tonal", "vibrant", "neutral", "monochrome"):
        raise ValueError("variant must be tonal, vibrant, neutral, or monochrome")
    scheme = options.get("force_scheme", "auto")
    if scheme not in ("auto", "light", "dark"):
        raise ValueError("force_scheme must be auto, light, or dark")
    vibrance = float(options.get("vibrance", 1.0))
    if not 0.0 <= vibrance <= 1.0:
        raise ValueError("vibrance must be between 0 and 1")
    override = options.get("accent_override")
    if override is not None:
        override = rgb_to_hex(hex_to_rgb(override)).lower()
    hint = options.get("accent_hint")
    if hint is not None:
        hint = rgb_to_hex(hex_to_rgb(hint)).lower()
    return {"variant": variant, "accent_override": override,
            "accent_hint": hint, "force_scheme": scheme, "vibrance": vibrance}


def _best_neutral(clusters, brightest=False, minimum_share=0.003):
    candidates = [cluster for cluster in clusters
                  if cluster["chroma"] < 0.03 and cluster["population"] >= minimum_share]
    if not candidates:
        candidates = [cluster for cluster in clusters if cluster["chroma"] < 0.03]
    if not candidates:
        return None
    return max(candidates, key=lambda cluster: cluster["lightness"]) if brightest else \
        min(candidates, key=lambda cluster: cluster["lightness"])


def _neutral_fallback_accent(clusters):
    """Choose a restrained gray accent that contrasts with the dominant wallpaper tone."""
    if not clusters:
        return DEFAULT_ACCENT
    neutrals = [cluster for cluster in clusters if cluster["chroma"] < 0.03]
    dominant = max(neutrals or clusters, key=lambda cluster: cluster["population"])
    # Dark wallpapers get a lighter gray accent and light wallpapers a darker one.
    # Keep it away from pure white/black so it remains a useful control fill.
    lightness = max(0.30, min(0.80, 0.80 - 0.50 * dominant["lightness"]))
    return oklch_to_hex(lightness, 0.0, 0.0)


def _make_surface_set(dark_base, light_base, clusters, variant):
    dark_l, _dark_c, dark_h = _lab_to_lch(to_oklab(hex_to_rgb(dark_base)))
    light_l, _light_c, light_h = _lab_to_lch(to_oklab(hex_to_rgb(light_base)))
    dark_offsets = {"window": 0.0, "view": 0.015, "header": 0.03, "card": 0.03,
                    "popover": 0.055, "dialog": 0.055, "sidebar": 0.02,
                    "border": 0.17, "hover": 0.10}
    light_offsets = {"window": 0.0, "view": 0.01, "header": 0.015, "card": 0.015,
                     "popover": 0.02, "dialog": 0.02, "sidebar": 0.01,
                     "border": -0.16, "hover": 0.03}

    def build(base, light, hue, offsets):
        result = {}
        for key, delta in offsets.items():
            result[key] = _tone_from_base(base, delta, variant)
        # Reuse observed neutral surfaces near the intended levels. In particular,
        # the Nook #2a bar remains available as a natural hover/active surface.
        target_hover_l = light + offsets["hover"]
        observed = [cluster for cluster in clusters if cluster["chroma"] < 0.03
                    and cluster["population"] >= 0.0005]
        if observed:
            nearest = min(observed, key=lambda cluster: abs(cluster["lightness"] - target_hover_l))
            if abs(nearest["lightness"] - target_hover_l) <= 0.025:
                result["hover"] = _cluster_hex(nearest)
        return result
    return build(dark_base, dark_l, dark_h, dark_offsets), \
        build(light_base, light_l, light_h, light_offsets)


def build_theme(pixels, options=None, chroma_pixels=None):
    """Build a complete theme from the 128px neutral and optional 512px chroma passes.

    ``pixels`` is an iterable of sRGB RGB triples or weighted ``(OKLab, weight, L)``
    samples. For files, :func:`extract_theme` supplies the independent chroma pass.
    """
    options = _validated_options(options)
    pixels = list(pixels)
    neutral_result = neutral_pass(pixels)
    samples = neutral_result["samples"]
    neutral_clusters = neutral_result["clusters"]
    if isinstance(chroma_pixels, dict) and "candidates" in chroma_pixels:
        chroma_result = chroma_pixels
    elif chroma_pixels is not None:
        chroma_result = chroma_pass(chroma_pixels)
    elif pixels and isinstance(pixels[0][0], (tuple, list)):
        chroma_result = chroma_pass((from_oklab(sample[0]), sample[1]) for sample in samples)
    else:
        chroma_result = chroma_pass(pixels)

    ranked = score_candidates(chroma_result["candidates"])
    chosen = None
    if options["accent_override"]:
        accent_seed = options["accent_override"].upper()
        accent_tier = "override"
        accent_share = 0.0
    else:
        chosen = select_accent(chroma_result, options["accent_hint"])
        if chosen:
            accent_seed = chosen["hex"]
            accent_tier = chosen["tier"]
            accent_share = chosen["share"]
        else:
            accent_seed = _neutral_fallback_accent(neutral_clusters)
            accent_tier = 0
            accent_share = 0.0
    accent_lab = to_oklab(hex_to_rgb(accent_seed))
    accent_light, accent_chroma, accent_hue = _lab_to_lch(accent_lab)
    ramp_chroma = _variant_chroma(accent_chroma, options["variant"], options["vibrance"])
    accent_info = {"hue": accent_hue, "chroma": ramp_chroma}
    # Keep the balanced/default seed byte-for-byte compatible with existing
    # themes. Subtle and vibrant modes deliberately change the applied accent
    # chroma at the same lightness and hue, so the user-facing control affects
    # the actual buttons/highlights as well as the tonal ramps.
    scheme_accent = accent_seed
    if options["variant"] != "tonal" or options["vibrance"] != 1.0:
        lightness = accent_light
        if options["variant"] == "vibrant":
            # Highly saturated sRGB seeds can already sit on the gamut edge;
            # increasing chroma alone would round back to the same hex value.
            lightness = min(0.96, lightness + 0.04 * options["vibrance"])
        scheme_accent = oklch_to_hex(lightness, ramp_chroma, accent_hue)
    accent = {"hex": accent_seed, "tier": accent_tier,
              "hue": round(accent_hue, 3), "chroma": round(accent_chroma, 5),
              "share": round(accent_share, 7), "applied_hex": scheme_accent,
              "tonal_ramp": _ramp(accent_hue, ramp_chroma, options["variant"])}

    # Only real hue-separated chroma candidates may become secondary or tertiary.
    chosen_hue = accent_hue
    remaining = []
    for candidate in ranked:
        if chosen and candidate["hue_bin"] == chosen["hue_bin"]:
            continue
        if _hue_distance(candidate["hue"], chosen_hue) >= 30:
            if all(_hue_distance(candidate["hue"], prior["hue"]) >= 30 for prior in remaining):
                remaining.append(candidate)
        if len(remaining) == 2:
            break
    extra_colors = []
    for candidate in remaining:
        c = _variant_chroma(candidate["chroma"], options["variant"], options["vibrance"])
        extra_colors.append({"hex": candidate["hex"], "tier": candidate["tier"],
                             "hue": round(candidate["hue"], 3),
                             "chroma": round(candidate["chroma"], 5),
                             "share": round(candidate["share"], 7),
                             "tonal_ramp": _ramp(candidate["hue"], c, options["variant"])})
    secondary = extra_colors[0] if extra_colors else None
    tertiary = extra_colors[1] if len(extra_colors) > 1 else None

    dominant = max(neutral_clusters, key=lambda cluster: cluster["population"])
    neutrals = [cluster for cluster in neutral_clusters if cluster["chroma"] < 0.03]
    neutral_anchor = dominant if dominant["chroma"] < 0.03 else (
        max(neutrals, key=lambda cluster: cluster["population"]) if neutrals else None)
    darkest = _best_neutral(neutral_clusters, brightest=False)
    brightest = _best_neutral(neutral_clusters, brightest=True)
    if neutral_anchor and 0.06 < neutral_anchor["lightness"] < 0.35:
        dark_base = _cluster_hex(neutral_anchor)
    elif darkest and darkest["lightness"] < 0.45:
        dark_base = _cluster_hex(darkest)
    else:
        dark_base = oklch_to_hex(0.12, 0.008 if options["variant"] == "vibrant" else 0.0,
                                 accent_hue)
    if brightest and brightest["lightness"] > 0.55:
        light_base = _cluster_hex(brightest)
    else:
        light_base = "#F3EFE6"
    dark_fg = _cluster_hex(brightest) if brightest and brightest["lightness"] > 0.55 else "#F3EFE6"
    light_fg = _cluster_hex(darkest) if darkest and darkest["lightness"] < 0.45 else "#111111"
    dark_fg = _choose_fg(dark_base, dark_fg, "#F3EFE6")
    light_fg = _choose_fg(light_base, light_fg, "#111111")
    dark_surfaces, light_surfaces = _make_surface_set(dark_base, light_base,
                                                       neutral_clusters, options["variant"])
    dark_muted = _mix_oklab(dark_fg, dark_base, 0.65)
    light_muted = _mix_oklab(light_fg, light_base, 0.65)
    if contrast(dark_muted, dark_base) < 4.5:
        dark_muted = _choose_fg(dark_base, dark_fg, "#FFFFFF")
    if contrast(light_muted, light_base) < 4.5:
        light_muted = _choose_fg(light_base, light_fg, "#111111")
    semantic_hues = _semantic_hues(accent_hue)
    dark_scheme = _anchored_scheme("dark", dark_surfaces, dark_fg, dark_muted,
                                    scheme_accent, accent_hue, ramp_chroma, semantic_hues)
    light_scheme = _anchored_scheme("light", light_surfaces, light_fg, light_muted,
                                     scheme_accent, accent_hue, ramp_chroma, semantic_hues)
    scheme_repairs = {
        "dark": _validate_scheme_contrast(dark_scheme),
        "light": _validate_scheme_contrast(light_scheme),
    }
    schemes = {"light": light_scheme, "dark": dark_scheme}
    terminal = {mode: build_terminal_palette(colors, mode)
                for mode, colors in schemes.items()}

    median_luminance = _weighted_median([(lum, weight) for _lab, weight, lum in samples])
    default_scheme = "dark" if median_luminance < 0.42 else "light"
    if options["force_scheme"] != "auto":
        default_scheme = options["force_scheme"]

    swatches = [{"hex": item["hex"], "share": round(item["share"], 7),
                 "population": round(item["share"], 7)}
                for item in chroma_result.get("swatches", [])]
    if not swatches:
        swatches = [{"hex": _cluster_hex(cluster), "share": round(cluster["population"], 7),
                     "population": round(cluster["population"], 7)} for cluster in neutral_clusters]
    if chosen and not any(item["hex"] == chosen["hex"] for item in swatches):
        swatches.append({"hex": chosen["hex"], "share": round(chosen["share"], 7),
                         "population": round(chosen["share"], 7)})
    swatches.sort(key=lambda item: (-item["share"], item["hex"]))
    if len(swatches) > 8:
        accent_swatch = next((item for item in swatches if chosen and item["hex"] == chosen["hex"]), None)
        swatches = swatches[:8]
        if accent_swatch and accent_swatch not in swatches:
            swatches[-1] = accent_swatch
            swatches.sort(key=lambda item: (-item["share"], item["hex"]))
    observed_hexes = {item["hex"] for item in swatches}
    generated_neutrals = [_tone_from_base(dark_base, step, options["variant"])
                          for step in (0.02, 0.05, 0.09, 0.14)]
    for color in (dark_surfaces["card"], dark_surfaces["hover"], dark_surfaces["border"],
                  light_surfaces["window"], dark_fg, *generated_neutrals):
        if len(swatches) >= 5:
            break
        if color not in observed_hexes:
            swatches.append({"hex": color, "share": 0.0, "population": 0.0})
            observed_hexes.add(color)

    neutral_hue = _lab_to_lch(to_oklab(hex_to_rgb(dark_base)))[2]
    neutral_ramp = _ramp(neutral_hue, 0.012, options["variant"])
    neutral_variant_ramp = _ramp(neutral_hue, 0.025, options["variant"])
    flat = [schemes[default_scheme]["accent_bg_color"],
            secondary["hex"] if secondary else dark_surfaces["card"],
            tertiary["hex"] if tertiary else dark_surfaces["hover"],
            schemes[default_scheme]["window_bg_color"],
            schemes[default_scheme]["window_fg_color"]]
    return {"version": THEME_VERSION, "default_scheme": default_scheme,
            "options": options,
            "accent": accent, "secondary": secondary, "tertiary": tertiary,
            "neutral": {"tonal_ramp": neutral_ramp},
            "neutral_variant": {"tonal_ramp": neutral_variant_ramp},
            "palette": swatches,
            "schemes": schemes,
            "terminal": terminal,
            "flat_palette": flat,
            "analysis": {"median_luminance": round(median_luminance, 6),
                         "scheme_repairs": scheme_repairs,
                         "grayscale_fallback": chosen is None and options["accent_override"] is None,
                         "accent_candidate": chosen,
                         "neutral_clusters": [{"hex": _cluster_hex(c),
                                               "lightness": round(c["lightness"], 5),
                                               "chroma": round(c["chroma"], 5),
                                               "share": round(c["population"], 7)}
                                              for c in neutral_clusters],
                         "chroma_histogram": [{"hue_bin": hue_bin, "chroma_bin": chroma_bin,
                                               "share": round(count / max(chroma_result["total"], 1), 7)}
                                              for (hue_bin, chroma_bin), count
                                              in sorted(chroma_result["histogram"].items())]}}


def extract_theme(path, options=None):
    """Extract a theme from an image, cached by file SHA-256 and normalized options."""
    normalized = _validated_options(options)
    digest = hashlib.sha256()
    with open(path, "rb") as image_file:
        for chunk in iter(lambda: image_file.read(1024 * 1024), b""):
            digest.update(chunk)
    key = (THEME_VERSION, digest.hexdigest(),
           json.dumps(normalized, sort_keys=True, separators=(",", ":")))
    if key in _THEME_CACHE:
        _THEME_CACHE.move_to_end(key)
        return copy.deepcopy(_THEME_CACHE[key])
    try:
        neutral_samples, chroma_result = load_image_pair(path)
    except ValueError:
        # A damaged/unsupported image still gets a deterministic, contrast-safe
        # neutral fallback instead of leaking a backend decoder exception.
        theme = build_theme([(0.0, 0.0, 0.0)], normalized)
        theme["analysis"]["image_error"] = "decode-failed"
    else:
        theme = build_theme(neutral_samples, normalized, chroma_pixels=chroma_result)
    _THEME_CACHE[key] = copy.deepcopy(theme)
    _THEME_CACHE.move_to_end(key)
    while len(_THEME_CACHE) > THEME_CACHE_SIZE:
        _THEME_CACHE.popitem(last=False)
    return theme


def clear_theme_cache():
    """Clear the bounded in-memory file-hash cache (primarily useful in tests)."""
    _THEME_CACHE.clear()


# --- exports and slideshow interpolation -------------------------------------------

def export_json(theme, indent=2):
    return json.dumps(theme, sort_keys=True, indent=indent)


def export_css(theme, scheme=None):
    """Export GNOME @define-color declarations plus CSS custom properties."""
    scheme = scheme or theme.get("default_scheme", "dark")
    if scheme not in theme["schemes"]:
        raise ValueError("scheme must be light or dark")
    colors = theme["schemes"][scheme]
    lines = [f"@define-color {name} {value};" for name, value in colors.items()]
    variables = "\n".join(f"  --{name.replace('_', '-')}: {value};" for name, value in colors.items())
    return "/* Generated from wallpaper colors */\n" + "\n".join(lines) + \
           f"\n:root {{\n{variables}\n}}\n"


def flat_palette(theme):
    """Return the widget-friendly five-color list in the selected default scheme."""
    return list(theme["flat_palette"])


def interpolate_themes(start, end, amount):
    """Interpolate matching hex colors in OKLab for slideshow-safe transitions."""
    amount = max(0.0, min(1.0, float(amount)))
    if amount == 0:
        return copy.deepcopy(start)
    if amount == 1:
        return copy.deepcopy(end)

    def blend(a, b):
        if isinstance(a, str) and isinstance(b, str) and a.startswith("#") and b.startswith("#"):
            left, right = to_oklab(hex_to_rgb(a)), to_oklab(hex_to_rgb(b))
            lab = tuple(x + (y - x) * amount for x, y in zip(left, right))
            return oklab_to_hex(lab)
        if isinstance(a, dict) and isinstance(b, dict):
            return {key: blend(a[key], b[key]) if key in b else a[key] for key in a}
        if isinstance(a, list) and isinstance(b, list):
            return [blend(x, b[i]) if i < len(b) else x for i, x in enumerate(a)]
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return a + (b - a) * amount
        return b if amount >= 1 else a
    return blend(start, end)


# --- compatibility for the original HLS tuple API ---------------------------------

def clusters(samples):
    """Legacy HLS-sample adapter; new callers should use :func:`cluster_colors`."""
    histogram = {}
    for hue, saturation, light in samples:
        rgb = colorsys.hls_to_rgb((hue % 360) / 360, light, saturation)
        lab = to_oklab(rgb)
        key = tuple(round(value * 31) for value in rgb)
        histogram[key] = histogram.get(key, 0) + 1
    points = [(to_oklab(tuple(c / 31 for c in key)), count) for key, count in sorted(histogram.items())]
    if len(points) > 32:
        points = _median_cut([(lab, count, 0.0) for lab, count in points], 32)
    return sorted(points, key=lambda item: (-item[1], item[0]))


def select(samples):
    """Legacy return shape retained for downstream users of the former extractor."""
    groups = clusters(samples)
    if not groups:
        return 0, 0, 0, 0, True
    total = sum(count for _, count in groups)
    dominant = groups[0][0]
    dom_h, _, dom_s = colorsys.rgb_to_hls(*from_oklab(dominant))
    colorful = [(lab, count) for lab, count in groups
                if 0.18 < lab[0] < 0.94 and math.hypot(lab[1], lab[2]) >= 0.025]
    mono = sum(count for _, count in colorful) / total < 0.04
    if mono or not colorful:
        return dom_h * 360, 0, dom_h * 360, 0, True
    candidates = [(lab, count) for lab, count in colorful if count / total >= 0.015]
    if not candidates:
        return dom_h * 360, 0, dom_h * 360, 0, True
    def score(item):
        lab, count = item
        return math.sqrt(count / total) * math.hypot(lab[1], lab[2])
    main = max(candidates, key=score)
    picks = [item for item in candidates if item[1] / total >= 0.025
             and _distance(item[0][1:], main[0][1:]) >= 0.09 ** 2
             and score(item) >= score(main) * 0.35]
    accent = max(picks, key=score) if picks else main
    acc_h, _, acc_s = colorsys.rgb_to_hls(*from_oklab(accent[0]))
    return dom_h * 360, dom_s, acc_h * 360, min(acc_s, 0.92), False
