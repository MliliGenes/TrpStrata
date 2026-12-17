"""User-editable desktop layout and component discovery. No GTK dependency."""
from dataclasses import dataclass, field
import importlib.util
import itertools
import json
import logging
import math
from pathlib import Path
import re
import sys

from . import storage
from . import settings
from .widget_utilities import UTILITIES, utility_style

DEFAULT_FILE = Path(__file__).with_name("desktop_layout.json")
ANCHORS = tuple(f"{vertical}-{horizontal}" for vertical in ("top", "center", "bottom")
                for horizontal in ("left", "center", "right"))
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*\Z")
MODULE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
AUTO_COMPONENTS = ("NowPlaying", "Launcher", "FileSearch", "QuickLinks", "Volume", "Brightness", "Visualizer")
log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Placement:
    id: str
    component: str
    anchor: str = "top-left"
    x: int = 0
    y: object = None
    enabled: bool = True
    class_name: str = ""
    props: dict = field(default_factory=dict)
    scale: float = 1
    width: object = None
    height: object = None


def parse_layout(document):
    if not isinstance(document, dict) or document.get("version") != 1:
        raise ValueError("layout.json must be an object with version: 1")
    if set(document) - {"version", "widgets", "removed_defaults"}:
        raise ValueError("Unknown desktop layout option")
    removed = document.get("removed_defaults", [])
    if (not isinstance(removed, list) or any(not isinstance(name, str) or name not in AUTO_COMPONENTS for name in removed)
            or len(removed) != len(set(removed))):
        raise ValueError("removed_defaults must be a list of unique automatically added component names")
    entries = document.get("widgets")
    if not isinstance(entries, list):
        raise ValueError("layout.json needs a widgets list")
    result, ids = [], set()
    allowed = set(Placement.__dataclass_fields__)
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) - allowed:
            raise ValueError("Each layout widget must be an object with supported placement options")
        for key in ("id", "component"):
            value = entry.get(key)
            if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
                raise ValueError(f"Widget {key} must be a simple name, for example 'clock'")
        if entry["id"] in ids:
            raise ValueError(f"Duplicate widget id: {entry['id']}")
        ids.add(entry["id"])
        placement = Placement(**entry)
        if placement.anchor not in ANCHORS:
            raise ValueError(f"Unknown anchor: {placement.anchor}; use one of {', '.join(ANCHORS)}")
        for name, value in (("x", placement.x), ("y", placement.y)):
            if name == "y" and value is None:
                continue
            if type(value) is not int or not -20000 <= value <= 20000:
                raise ValueError(f"Widget {name} must be an integer between -20000 and 20000")
        for name in ("width", "height"):
            value = getattr(placement, name)
            if value is not None and (type(value) is not int or not 1 <= value <= 20000):
                raise ValueError(f"Widget {name} must be null or an integer between 1 and 20000")
        if type(placement.enabled) is not bool:
            raise ValueError("Widget enabled must be true or false")
        if type(placement.scale) not in (int, float) or not math.isfinite(placement.scale) or not .5 <= placement.scale <= 2.5:
            raise ValueError("Widget scale must be between 0.5 and 2.5")
        if not isinstance(placement.class_name, str):
            raise ValueError("class_name must contain space-separated CSS classes or widget utilities")
        utility_style(placement.class_name)
        if any(not IDENTIFIER.fullmatch(name) and name not in UTILITIES and not name.startswith("u:")
               for name in placement.class_name.split()):
            raise ValueError("class_name must contain simple CSS classes or known widget utilities")
        if not isinstance(placement.props, dict) or "config" in placement.props or "key" in placement.props:
            raise ValueError("Widget props must be an object; config and key are supplied by the runtime")
        result.append(placement)
    return tuple(result)


def load_layout(path=None):
    with open(path or storage.LAYOUT) as source:
        return parse_layout(json.load(source))


def ensure_layout():
    Path(storage.CONFIG_DIR).mkdir(parents=True, exist_ok=True)
    Path(storage.CUSTOM_WIDGETS).mkdir(parents=True, exist_ok=True)
    try:
        with open(storage.LAYOUT, "x") as target:
            target.write(DEFAULT_FILE.read_text())
    except FileExistsError:
        # Upgrade only the exact former starter layout; never overwrite custom placements.
        legacy = {"version": 1, "widgets": [{"id": "clock", "component": "Clock", "anchor": "top-center",
                  "x": 0, "enabled": True, "class_name": "clock-placement", "props": {}}]}
        if storage.read_json(storage.LAYOUT, {}) == legacy:
            storage.write(storage.LAYOUT, DEFAULT_FILE.read_text())
        else:
            current_default = json.loads(DEFAULT_FILE.read_text())
            existing = storage.read_json(storage.LAYOUT, {})
            additions = ("NowPlaying", "Logtime", "Launcher", "FileSearch", "QuickLinks", "Volume", "Brightness", "Visualizer")
            for omitted in itertools.chain.from_iterable(itertools.combinations(additions, size)
                                                          for size in range(1, len(additions) + 1)):
                previous_default = {**current_default, "widgets": [entry for entry in current_default["widgets"]
                                                                  if entry["component"] not in omitted]}
                if existing == previous_default:
                    storage.write(storage.LAYOUT, DEFAULT_FILE.read_text())
                    break

    # Make the new built-in discoverable in both control panels without moving existing cards.
    with storage.locked():
        document = storage.read_json(storage.LAYOUT, {})
        try:
            placements = parse_layout(document)
        except ValueError:
            return  # Leave malformed user edits for the normal reload/error handling.
        for component in AUTO_COMPONENTS:
            if (component in document.get("removed_defaults", []) or not placements
                    or any(item.component == component for item in placements)):
                continue
            entry = next(item.copy() for item in json.loads(DEFAULT_FILE.read_text())["widgets"]
                         if item["component"] == component)
            ids = {item["id"] for item in document["widgets"]}
            base, suffix = entry["id"], 2
            while entry["id"] in ids:
                entry["id"] = f"{base}-{suffix}"
                suffix += 1
            document["widgets"].append(entry)
            storage.write(storage.LAYOUT, json.dumps(document, indent=2) + "\n")


def save_placement(widget_id, **changes):
    """Persist one drag/resize against the latest document without discarding other edits."""
    with storage.locked():
        with open(storage.LAYOUT) as source:
            document = json.load(source)
        parse_layout(document)
        entry = next((entry for entry in document["widgets"] if entry["id"] == widget_id), None)
        if entry is None:
            raise ValueError(f"Widget no longer exists in the layout: {widget_id}")
        entry.update(changes)
        parse_layout(document)
        storage.write(storage.LAYOUT, json.dumps(document, indent=2) + "\n")


def add_widget(component, widget_id=None):
    """Validate a component and append one instance against the latest saved layout."""
    if not isinstance(component, str) or not MODULE_NAME.fullmatch(component):
        raise ValueError("Component must be a widget name, for example my_clock")
    if widget_id is not None and (not isinstance(widget_id, str) or not IDENTIFIER.fullmatch(widget_id)):
        raise ValueError("Widget ID must be a simple name, for example work-clock")
    ComponentLoader().load(component)
    with storage.locked():
        path = Path(storage.LAYOUT)
        document = json.loads(path.read_text() if path.exists() else DEFAULT_FILE.read_text())
        ids = {item.id for item in parse_layout(document)}
        if widget_id is None:
            base = component.lower()
            widget_id, suffix = base, 2
            while widget_id in ids:
                widget_id = f"{base}-{suffix}"
                suffix += 1
        elif widget_id in ids:
            raise ValueError(f"Widget ID already exists: {widget_id}")
        entry = {"id": widget_id, "component": component, "anchor": "top-left", "enabled": True}
        document["widgets"].append(entry)
        parse_layout(document)
        storage.write(storage.LAYOUT, json.dumps(document, indent=2) + "\n")
    return widget_id


def remove_widget(widget_id):
    """Remove only the layout instance; leave its source package and other instances intact."""
    with storage.locked():
        document = json.loads(Path(storage.LAYOUT).read_text())
        parse_layout(document)
        entry = next((item for item in document["widgets"] if item["id"] == widget_id), None)
        if entry is None:
            raise ValueError(f"Unknown widget: {widget_id}")
        document["widgets"].remove(entry)
        # Startup migrations must not recreate a deliberately removed built-in card.
        if entry["component"] in AUTO_COMPONENTS:
            removed = document.setdefault("removed_defaults", [])
            if entry["component"] not in removed:
                removed.append(entry["component"])
        parse_layout(document)
        storage.write(storage.LAYOUT, json.dumps(document, indent=2) + "\n")


def save_note(widget_id, title, text):
    """Update note content against the latest layout, preserving other edits."""
    if not isinstance(title, str) or not isinstance(text, str):
        raise ValueError("Note title and text must be strings")
    with storage.locked():
        with open(storage.LAYOUT) as source:
            document = json.load(source)
        parse_layout(document)
        entry = next((item for item in document["widgets"] if item["id"] == widget_id), None)
        if entry is None or entry["component"] != "Notes":
            raise ValueError("This Notes widget is no longer in the layout")
        entry["props"] = {**entry.get("props", {}), "title": title, "text": text}
        storage.write(storage.LAYOUT, json.dumps(document, indent=2) + "\n")


def widget_enabled(placement, config):
    return placement.enabled and (placement.component != "Clock" or config["clock"])


def save_quick_links(widget_id, title, links):
    from .quick_links import normalize_links
    if not isinstance(title, str):
        raise ValueError("Quick links title must be text")
    links = normalize_links(links)
    with storage.locked():
        with open(storage.LAYOUT) as source:
            document = json.load(source)
        parse_layout(document)
        entry = next((item for item in document["widgets"] if item["id"] == widget_id), None)
        if entry is None or entry["component"] != "QuickLinks":
            raise ValueError("This Quick Links widget is no longer in the layout")
        entry["props"] = {**entry.get("props", {}), "title": title, "links": links}
        storage.write(storage.LAYOUT, json.dumps(document, indent=2) + "\n")


def set_enabled(widget_id, enabled):
    if type(enabled) is not bool:
        raise ValueError("Widget enabled must be true or false")
    placement = next((item for item in load_layout() if item.id == widget_id), None)
    if placement is None:
        raise ValueError(f"Unknown widget: {widget_id}")
    if enabled and placement.component == "Clock" and not settings.load_config()["clock"]:
        # Enabling one clock must not also wake other instances hidden by the legacy clock preference.
        for other in load_layout():
            if other.component == "Clock" and other.id != widget_id:
                save_placement(other.id, enabled=False)
        settings.save_config(clock=True)
    save_placement(widget_id, enabled=enabled)


def widget_title(placement):
    title = placement.props.get("title") or {"Clock": "Clock", "Calendar": "Calendar", "System": "System stats", "Notes": "Notes", "NowPlaying": "Now playing", "Launcher": "App launcher", "FileSearch": "File search", "QuickLinks": "Quick links", "Visualizer": "Music visualizer"}.get(placement.component, placement.component)
    return str(title) if placement.id.replace("-", "").lower() == placement.component.lower() else f"{title} ({placement.id})"


def coordinates(placement, area_width, area_height, widget_width, widget_height, clock_top=32):
    """Offsets are inward from the selected edge; centred offsets move right/down."""
    vertical, horizontal = placement.anchor.split("-")
    free_x, free_y = max(0, area_width - widget_width), max(0, area_height - widget_height)
    offset_y = placement.y if placement.y is not None else clock_top if placement.component == "Clock" else 0
    x = placement.x if horizontal == "left" else free_x - placement.x if horizontal == "right" else free_x // 2 + placement.x
    y = offset_y if vertical == "top" else free_y - offset_y if vertical == "bottom" else free_y // 2 + offset_y
    return max(0, min(free_x, x)), max(0, min(free_y, y))


def grid_extent(size, cell, gap):
    """Smallest whole-cell footprint containing the content, excluding its last gutter."""
    return max(1, math.ceil((size + gap) / (cell + gap))) * (cell + gap) - gap


def grid_coordinate(value, extent, available, cell, gap):
    """Snap to the nearest origin that fits, with a gutter at the work-area edges."""
    pitch = cell + gap
    last = math.floor((available - extent - 2 * gap) / pitch)
    if last < 0:
        return max(0, min(max(0, available - extent), gap))
    index = math.floor((value - gap) / pitch + .5)
    return gap + max(0, min(last, index)) * pitch


def resize_edges(x, y, width, height, border=10):
    """Eight resize directions, or an empty string for the draggable interior."""
    if not (0 <= x < width and 0 <= y < height):
        return ""
    horizontal = "w" if x < min(border, width / 2) else "e" if x >= max(width / 2, width - border) else ""
    vertical = "n" if y < min(border, height / 2) else "s" if y >= max(height / 2, height - border) else ""
    return vertical + horizontal


def resize_rectangle(rect, dx, dy, edges, minimum, area, cell=None, gap=0):
    """Resize selected edges only; keep opposite edges fixed and honour content limits."""
    def axis(start, size, delta, leading, trailing, lower, bound):
        lower = max(1, lower)
        if cell is not None:
            lower = grid_extent(lower, cell, gap)
        if not leading and not trailing:
            return start, max(size, lower)
        wanted = size + (-delta if leading else delta)
        fixed = start + size if leading else start
        upper = fixed - gap if leading else bound - gap - fixed
        if cell is not None:
            pitch = cell + gap
            wanted = max(1, math.floor((wanted + gap) / pitch + .5)) * pitch - gap
            upper = math.floor((upper + gap) / pitch) * pitch - gap
        extent = round(max(lower, min(max(lower, upper), wanted)))
        return max(0, fixed - extent) if leading else start, extent
    x, y, width, height = rect
    x, width = axis(x, width, dx, "w" in edges, "e" in edges, minimum[0], area[0])
    y, height = axis(y, height, dy, "n" in edges, "s" in edges, minimum[1], area[1])
    return x, y, width, height


def widget_geometry(placement):
    width = str(placement.width) if placement.width is not None else "auto"
    height = str(placement.height) if placement.height is not None else "auto"
    return f"{placement.anchor} · {width} × {height} px · {placement.scale:g}× text"


class ComponentLoader:
    """Resolve built-ins or user modules exporting a callable named Widget."""
    def __init__(self):
        from .widget_builtin_views import VIEWS, document
        from .widget_controllers import CONTROLLERS
        from .widget_views import definition
        self.builtins = {name: definition(document(name), CONTROLLERS) for name in VIEWS}
        self.cache = {}

    def load(self, name):
        if not MODULE_NAME.fullmatch(name):
            raise ValueError(f"Custom component names must be Python module names: {name}")
        package = Path(storage.CUSTOM_WIDGETS) / name
        if package.is_dir():
            return self.load_json(name, package / "view.json", package / "controller.py")
        json_path = Path(storage.CUSTOM_WIDGETS) / f"{name}.json"
        if json_path.exists():
            return self.load_json(name, json_path)
        if name in self.builtins:
            return self.builtins[name]
        path = Path(storage.CUSTOM_WIDGETS) / f"{name}.py"
        previous = self.cache.get(name)
        try:
            stat = path.stat()
            signature = (stat.st_mtime_ns, stat.st_size)
            if previous and previous[0] == signature:
                return previous[1]
            module_name = f"trp_strata_custom_{name}"
            spec = importlib.util.spec_from_file_location(module_name, path)
            module = importlib.util.module_from_spec(spec)
            old_module = sys.modules.get(module_name)
            sys.modules[module_name] = module
            try:
                # Compile the current source directly; rapid edits must not reuse stale bytecode.
                exec(compile(path.read_text(), str(path), "exec"), module.__dict__)
                factory = getattr(module, "Widget", None)
                if not callable(factory):
                    raise ValueError(f"{path.name} must export a @component function named Widget")
            except Exception:
                if old_module is None:
                    sys.modules.pop(module_name, None)
                else:
                    sys.modules[module_name] = old_module
                raise
            self.cache[name] = (signature, factory)
            return factory
        except Exception:
            if previous:
                log.exception("Cannot reload %s; keeping its last working component", name)
                return previous[1]
            raise

    def load_json(self, name, path, module_path=None):
        from .widget_controllers import CONTROLLERS
        from .widget_engine import Controller
        from .widget_views import definition
        previous = self.cache.get(name)
        module_path = module_path or path.with_suffix(".py")
        try:
            source = path.read_text()
            module_source = module_path.read_text() if module_path.exists() else None
            signature = (str(path), source, str(module_path), module_source)
            if previous and previous[0] == signature:
                return previous[1]
            controllers = dict(CONTROLLERS)
            if module_source is not None:
                # Keep controller identity (and state) across view-only edits.
                cached_module = self.cache.get((name, "controller"))
                module_signature = (str(module_path), module_source)
                if cached_module and cached_module[0] == module_signature:
                    controller = cached_module[1]
                else:
                    module_name = f"trp_strata_controller_{name}"
                    spec = importlib.util.spec_from_file_location(module_name, module_path)
                    module = importlib.util.module_from_spec(spec)
                    old_module = sys.modules.get(module_name)
                    sys.modules[module_name] = module
                    try:
                        exec(compile(module_source, str(module_path), "exec"), module.__dict__)
                        controller = getattr(module, "Controller", None)
                        if not isinstance(controller, type) or not issubclass(controller, Controller):
                            raise ValueError(f"{module_path.name} must export a Controller subclass")
                    except Exception:
                        if old_module is None:
                            sys.modules.pop(module_name, None)
                        else:
                            sys.modules[module_name] = old_module
                        raise
                controllers[name] = controller
                controllers["local"] = controller
            document = json.loads(source)
            if isinstance(document, dict):
                document.setdefault("controller", "local" if module_source is not None else "static")
            factory = definition(document, controllers)
            self.cache[name] = (signature, factory)
            if module_source is not None:
                self.cache[(name, "controller")] = (module_signature, controller)
            return factory
        except Exception:
            if previous:
                log.exception("Cannot reload %s; keeping its last working view", name)
                return previous[1]
            raise
