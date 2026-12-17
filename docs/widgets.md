# Desktop widgets and customization

Built-in widgets now use a shared engine with editable JSON views and independent
Python controllers. Each built-in has its own `view.json` and `controller.py` package.
Use `trpstrata widget copy Clock my_clock` to create an editable copy in your config
directory. See [Widget engine](widget-engine.md) for copying packages, exporting a view,
grid layouts, structured styles, state bindings, and event handlers. Existing
custom Python components and GTK CSS remain supported.

Built-in views ship with five visual styles: **Nook** (pixel), **Nothing OS-inspired**
(monochrome modules), **Google Material** (tonal and rounded), **Apple**
(HIG-inspired), and **Transparent** (wallpaper-first, with no filled widget surfaces).
Choose one in **Widgets → Widget style**. The selection applies to all desktop widgets
and updates live; Nook remains the default. Nothing OS-inspired uses its monochrome
light/dark palettes and red signal accent. Google and Apple styles keep trpStrata's
wallpaper-derived colors. Transparent follows the active theme's text colors while
leaving cards and controls see-through. Custom views can still use predefined
layout and style classes in the [utility class guide](widget-utilities.md).

The same preference is available in the TUI and CLI:

```sh
trpstrata config set widget_style transparent  # nook, nothing, google, apple, or transparent
```

The desktop is one transparent GTK layout. Its cards share a stylesheet, but each has
its own component, position, width, height, text scale, props and on/off switch. The built-in cards are
**Clock**, **Calendar**, **System stats** (actual CPU, memory and disk usage), **Notes**,
**Logtime**, **Cleaner**, **Now playing**, **Launcher**, **File search**, **Quick links**,
**Volume**, **Brightness** and **Music visualizer**.

The Launcher remains a horizontal icon dock: app names stay available to accessibility
and tooltips, while search and page controls share the dock row.

## Arrange cards on the desktop

After installing this version with `./install.sh`, enable arrange mode:

```sh
trpstrata layout edit
```

- Drag a card to move it; it snaps to the grid while you drag.
- Drag any side edge to change width or height; drag a corner to change both.
  Eight handles and resize cursors appear in arrange mode. The opposite edge stays put.
- Scroll over a card to change its text/content scale independently of its box size.
- Positions and sizes are saved when you release the card. Scale ranges from 0.5 to 2.5.

**Snap to grid** is enabled by default, with 32-pixel cells and 8-pixel gaps. Cards can
span several cells; adjacent spans leave the configured gap. Snapping remains active
without drawing a desktop grid. Resizing the box keeps text size unchanged. Text that supports wrapping
reflows to the chosen width; the card stops shrinking at its content minimum so controls
stay visible. When narrowing adds text lines, the minimum height may increase. Positions stay within the work area
when the card fits; oversized content is kept at the nearest visible edge.

The GUI’s **Desktop widgets** group and TUI’s **Widgets** panel expose **Snap to grid**,
**Grid cell size (px)** and **Grid spacing (px)**. You can also use:

```sh
trpstrata config set layout_grid true
trpstrata config set layout_grid_size 32
trpstrata config set layout_grid_gap 8
```

Cell size accepts 8–128 pixels; spacing accepts 0–64. Grid settings apply to the entire
layout. Existing placements are displayed at the nearest grid position; dragging saves
that snapped position. Turn **Snap to grid** off for free movement and continuous edge/corner
resizing. This is an alignment grid, not automatic packing: dragging cards onto occupied
cells can still overlap them.

Finish with:

```sh
trpstrata layout done
```

Arrange mode raises the cards and accepts input only over the cards. Normal mode stays
below app windows and passes mouse input through to the desktop, except over widget buttons. Manual locking hides
the layout. The primary monitor's work area excludes GNOME's panel.

In normal mode the canvas uses a normal window with the window manager's **below** state.
This places interactive widgets above GNOME's transparent desktop-icons window and below
ordinary apps. Only the button rectangles accept pointer input; drag controllers are
enabled only in arrange mode.

## Independent switches

The graphical control panel lists each layout entry under **Desktop widgets**, including
user-defined cards. Each switch changes only that entry. **Show desktop widgets** is a
master switch; it preserves individual choices. The TUI's **Widgets** panel has the same
individual controls, and the CLI supports:

```sh
trpstrata layout list
trpstrata layout disable calendar
trpstrata layout enable calendar
trpstrata layout toggle notes
```

## Files you customize

```text
~/.config/trpstrata/
├── layout.json       which widgets load, their positions, scales and props
├── widgets.css       shared desktop-card styling
├── app.css           graphical control-panel styling
└── widgets/
    └── greeting.py   your own component; no app/core edits required
```

`XDG_CONFIG_HOME` is respected. These files survive updates. Layout, CSS and custom Python
component edits reload live. Invalid layout/CSS edits keep the previous working version;
a broken edit to an already-loaded custom component keeps its previous function and
writes the error to `~/.cache/trpstrata/helper.log`.

On school machines with `~/goinfre`, app files and caches are stored in
`~/goinfre/trpstrata`. The cache path above remains a compatibility link; your
customizations stay in the small home config folder. Use `trpstrata paths` to inspect locations.

## Layout format

For example, this layout contains two independently controlled cards:

```json
{
  "version": 1,
  "widgets": [
    {
      "id": "clock",
      "component": "Clock",
      "anchor": "top-center",
      "x": 0,
      "y": 32,
      "scale": 1.2,
      "enabled": true
    },
    {
      "id": "notes",
      "component": "Notes",
      "anchor": "bottom-right",
      "x": 32,
      "y": 32,
      "scale": 1,
      "class_name": "personal-note",
      "props": {"title": "Today", "text": "Build something useful."}
    }
  ]
}
```

Each `id` must be unique. The available built-in component names are `Clock`, `Calendar`,
`System`, `Notes`, `Logtime`, `Cleaner`, `NowPlaying`, `Launcher`, `FileSearch`,
`QuickLinks`, `Volume`, `Brightness` and `Visualizer`. Custom component names refer to Python
filenames in your `widgets/` folder, without `.py`.

Anchors combine `top`, `center` or `bottom` with `left`, `center` or `right`, for example
`top-left`, `center-center`, or `bottom-right`. Offsets point inward from an edge; centred
offsets move right/down. Cards are kept within the work area. Dragging saves a `top-left`
anchor with pixel offsets. If a Clock entry omits `y`, it uses the existing `clock_top`
preference. An explicit `y` overrides that preference.

Optional `width` and `height` set the card’s box dimensions in pixels, independently of
`scale` (which controls text, icons, and content). Border resizing saves both dimensions;
dragging the interior only changes position. The GUI and TUI show the saved dimensions.
Omit a dimension or set it to `null` to fit the content automatically again. Existing
layouts without these fields continue to fit their contents. For example:

```json
{"id": "notes", "component": "Notes", "anchor": "top-left", "x": 48, "y": 48,
 "width": 272, "height": 192, "scale": 1}
```

Explicit sizes still respect content minimums and grid spacing. Reduce text scale if you
need a card smaller than its controls or artwork allow. Scaling text does not change a
saved box size unless its content needs more room.

`enabled` defaults to true, `scale` to 1, offsets to zero, and props to an empty object.
The global `config` prop is supplied automatically. Multiple instances can use the same
component with different IDs and props.

```sh
trpstrata layout path      # print the layout file path
trpstrata layout reset     # replace placements with the default layout
```

Reset deliberately replaces `layout.json`; copy your custom layout first if you want to
keep it. The installer upgrades the exact former clock-only starter layout, and preserves
layouts that have been customized.

## Now playing

The `NowPlaying` card shows the title, artist, album, player and playback status, with
compact Font Awesome SVG playback buttons, with tooltips and accessible labels. Album artwork
comes from the player’s `mpris:artUrl` (local files or HTTP/HTTPS); a music-note placeholder
is shown when unavailable. Artwork loads in its own worker, with a 5 MiB limit, and stale
results are discarded when the track changes. It reads the session bus through Gio using MPRIS;
no playerctl or extra pip package is needed. Players must expose MPRIS (browser support
also depends on the browser and site). GTK itself does not discover external playback.

Playing sources take priority over paused or stopped ones. Among equally active sources,
the current source stays selected. Unsupported controls are disabled. With no player,
the card displays “Nothing playing”. Discovery refreshes about once a second in a worker
thread; slow or disappearing players cannot block GTK. Disabling the card cancels its
D-Bus calls and stops its worker.

New/default layouts include it. Existing nonempty layouts gain the card automatically
without changing any existing placements or settings. It appears in the GUI’s **Desktop
widgets** group and the TUI’s **Widgets** panel. Toggle it there, then enable **Arrange
widgets** to drag or resize it. Disabled instances stay disabled, and empty layouts stay
empty. You can also add it manually to `layout.json`:

```json
{"id": "now-playing", "component": "NowPlaying", "anchor": "center-right", "x": 32, "y": 0, "scale": 1}
```

Then use the GUI/TUI switch or `trpstrata layout enable now-playing`. Its view uses
predefined utilities for typography, artwork sizing and control states; copy it with
`trpstrata widget copy NowPlaying my_player` to customize those classes. It uses the
usual shared palette, arrange mode and button input handling.

## Music visualizer

The optional `Visualizer` widget displays 24 live, log-spaced bars from the system's
default audio output. It captures the PulseAudio monitor source, so it works with
PulseAudio and PipeWire's PulseAudio service; it does not need a particular music player.
Enable it in the GUI's **Desktop widgets** group or TUI's **Widgets** panel, then play
audio. If `parec` is unavailable, install `pulseaudio-utils`; the widget reports the
missing capture support rather than blocking the desktop. It is disabled by default
and is added disabled to existing nonempty layouts without moving other cards.

```sh
trpstrata layout enable visualizer
```

## Logtime

Set your login in the GUI's **Desktop widgets** settings, the TUI's **Widgets** panel,
or the CLI:

```sh
trpstrata config set logtime_username sel-mlil
trpstrata config set logtime_goal 180
trpstrata layout enable logtime
```

The hours goal is your own target, with an initial default of 180. The ring caps at 100%;
the actual hours always remain visible, including hours beyond the goal. An empty login
pauses requests. Each Logtime entry has its own switch and navigation state.

Each month starts on the **28th**: **October 2026** means **October 28–November 27**.
On October 27 the active period is September 28–October 27; on October 28 it rolls over
to October 28–November 27 automatically, including when the helper stays running.
Prev/Next shifts both endpoints by one month and fetches that period.
Dates are sent as UTC midnight ISO timestamps to
`https://logtime-med.1337.ma/api/get_log` using a JSON POST. No API key is required.

Requests run in a daemon thread with a 12-second timeout. Results refresh every five minutes;
Refresh requests an earlier update. Results for an old selection never replace the selected
user/period. Successful results are cached under `~/goinfre/trpstrata/cache/logtime`
when goinfre is available (otherwise the usual app cache). Cached hours remain visible if
a refresh fails, with an error message; an error retries after one minute.

New/default layouts include the card. To add it to an existing customized layout, append
this entry to its `widgets` array, preserving the other entries:

```json
{"id": "logtime", "component": "Logtime", "anchor": "bottom-left", "x": 32, "y": 32, "scale": 1}
```

Optional props `{"username": "another-login", "goal": 196}` override global preferences
for that one instance. Give multiple instances unique IDs. To change its look, copy the
widget and edit its Nook classes in `view.json`. Logtime progress is a 16-block meter;
the same segmented treatment is used for System metrics. Optional CSS overrides can
target the stable `#widget-logtime` card ID and its Nook classes.

## Nook styling and scaling

Built-ins use the supplied Nook geometry: opaque surfaces, 2px square borders, hard
4px shadows, and 4/8px spacing steps. Surface, text, border, shadow and accent colours
follow the active wallpaper palette in either light or dark mode; the extracted accent
is reserved for the current date, focus, primary actions and block-based System/Logtime
progress. Pixelify Sans is restricted to short headings and numbers; JetBrains Mono is
used for body copy, paths and status text. The cards never blur the wallpaper, and
arrange mode does not draw a grid overlay.

Appearance is defined in `trp_strata/styles/widgets.css`; package layouts live in
`trp_strata/widget_packages/*/view.json`. GTK CSS does not support browser positioning
or web grid layout; placement and snapping are handled by the layout engine. Card scale
still scales the text and its `em`-based spacing. Nook aliases map to the current
wallpaper tokens (`@nook_background` → `@ws_paper`, `@nook_card` → `@ws_sheet`,
`@nook_primary` → `@ws_accent`, and so on) and are available to personal
`widgets.css` overrides. Pixelify Sans and JetBrains Mono are registered only in the
desktop helper process; no system font install or network access is needed.

Each card has a stable CSS ID, `#widget-<id>`, and the shared `.desktop-widget` class:

```css
/* All cards */
#ws-desktop-widgets .desktop-widget {
  border: 2px solid @nook_border;
  background: @nook_card;
  color: @nook_foreground;
  padding: 16px;
}

/* Only the clock instance whose id is "clock" */
#widget-clock .clock-time {
  font-family: "Pixelify Sans", sans-serif;
  font-size: 48px;
}

/* A class supplied by a layout entry */
#ws-desktop-widgets .personal-note {
  border-color: @nook_primary;
}
```

Built-ins use `nook-*` component classes and semantic `nook-primary` actions. The
utility catalogue remains available for custom/legacy packages; built-in views do not
use its rounded or soft-shadow utilities. See the [class reference](widget-utilities.md)
for layout utilities and GTK state selectors.

Wallpaper palette tokens such as `@ws_paper`, `@ws_sheet`, `@ws_ink`, `@ws_muted`,
`@ws_accent` and `@ws_shadow` remain available for custom components. Semantic aliases
such as `@color_background`, `@color_surface`, `@color_text`, `@color_accent` and the
complete ANSI colour set are documented in [`docs/colors.md`](colors.md). Do not edit
generated `theme.css`. For the control panel, edit `app.css`. The TUI can open the
layout and styles in `VISUAL`/`EDITOR`, falling back to `nano`.

## Add your own card

Create `~/.config/trpstrata/widgets/greeting.py`:

```python
from trp_strata.components import Column, Text, component

@component
def Widget(config, name="sel-mlil"):
    return Column(
        Text("HELLO", class_name="widget-label", align="start"),
        Text(name, class_name="greeting-name"),
        spacing=8,
    )
```

Add this object to the `widgets` list in `layout.json`:

```json
{
  "id": "hello",
  "component": "greeting",
  "anchor": "bottom-left",
  "x": 32,
  "y": 32,
  "props": {"name": "Your name"},
  "scale": 1
}
```

It appears automatically in the layout and GUI widget switches. No registration in the
app is needed. Custom files are ordinary Python code executed as your user. Use absolute
imports such as `from trp_strata.components import ...`.

Available elements:

| Element | Native GTK | Main props |
|---|---|---|
| `Column(*children)` | Vertical box | `spacing` |
| `Row(*children)` | Horizontal box | `spacing` |
| `Text(text)` | Label | `wrap`, `max_width_chars` |
| `Progress(value)` | Progress bar | Fraction 0..1, optional `text` |
| `Button(text)` | Button | `on_click` callback, `sensitive`, `tooltip` |
| `Icon(name)` | SVG drawing area | Bundled icon name, optional accessible `label` |
| `IconButton(name)` | Button + SVG icon | Required `label` and `on_click`, optional `sensitive` |
| `Image(data)` | Drawing area | Encoded image bytes or `None` for a placeholder; CSS size in `em` |
| `Ring(value, *children)` | Drawing area + overlay | Fraction 0..1, children inside the arc |

All support `class_name`, `visible`, `expand`, `align` and stable sibling `key` values.
Lists are flattened; `None` and `False` children are skipped. A component may return None.
The runtime refreshes once per second and updates native widgets in place, preserving
keyed children when reordered. Keep component functions fast: fetch network data in a
provider and render cached results. Don't perform blocking network calls inside render functions.

### SVG icons

The widgets ship with 24 **Font Awesome Free 6.7.2** solid SVG icons. They work offline
and use the same CSS color, disabled states and scaling as the surrounding widget.
No icon font, JavaScript, CDN or pip package is needed. GTK’s GdkPixbuf SVG loader
(provided by librsvg on the supported desktop setup) renders them at the display scale.

```python
from trp_strata.components import Icon, IconButton, Row

Row(
    Icon("music", label="Music"),
    IconButton("play", label="Play", on_click=model.play),
    IconButton("pause", label="Pause", on_click=model.pause),
    spacing=8,
)
```

`IconButton` labels become tooltips and accessible names, rather than visible text.
Existing text buttons still work unchanged. A `Button("Play", icon="play", ...)` is
also supported for switching a keyed button between text and icon presentation.

List the available names without importing GTK:

```python
from trp_strata.icons import available_icons
print(available_icons())
```

Included: `play`, `pause`, `stop`, `backward-step`, `forward-step`, `volume-high`,
`volume-xmark`, `music`, `shuffle`, `repeat`, `clock`, `calendar`, `note-sticky`,
`chart-simple`, `gear`, `rotate-right`, `trash`, `plus`, `minus`, `xmark`, `check`,
`arrows-up-down-left-right`, `expand`, and `image`.

Use `.widget-icon { min-width: 1.1em; min-height: 1.1em; }` to size icons. They inherit
`color` from the button/card. Add further Free solid SVGs to
`trp_strata/assets/fontawesome/solid/`, retaining upstream attribution, then
reinstall/restart. SVG filenames are the icon names; unknown names produce a clear error.

[Font Awesome Free](https://github.com/FortAwesome/Font-Awesome/tree/6.7.2) SVGs are
licensed under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Upstream license
and attribution files are bundled in `assets/fontawesome/`; source SVGs are unmodified.

For a stateful card, use `model = use_model(MyModel, key="my-data")` inside your component
(import it from `trp_strata.components`). The runtime creates the model once per
layout entry and reuses it across renders. A model can expose navigation and background
fetch methods; pass those to `Button(on_click=model.refresh)`. Button clicks rerender
immediately. The runtime calls the model's optional `close()` method when the card is
disabled, removed, replaced or the helper exits. Keep background work independent of GTK;
consume results on the main thread, as `trp_strata/logtime.py` does. Navigation and
Refresh are inactive during arrange mode so a drag cannot accidentally change the period.

For future ranking cards, a provider can atomically write cached data such as
`~/.cache/trpstrata/student.json`. Keep credentials and ranking calculations in
that provider; show the data's refresh time in the widget. Define the ranking period and
population before implementing the leaderboard. User components do not create their own
windows, GTK applications or event loops.

## Keep-awake

```sh
trpstrata config set awake_method mouse
trpstrata config set awake_interval 60
trpstrata awake 60
trpstrata awake off
trpstrata config set awake_method inhibit
```

Mouse mode saves the pointer position, sends an XTEST movement to `(0, 0)` and immediately
returns to the saved coordinates. If already at `(0, 0)`, it uses a one-pixel excursion.
No keys or clicks are sent. Movement is skipped while keys or mouse buttons are held,
and requires logind to report an active, unlocked session. The GNOME inhibitor remains
active alongside mouse mode. If XTEST/libXtst or session information is unavailable,
only inhibition remains. Old `awake_method: "key"` preferences migrate to mouse mode.

`awake off`, expiry and logout stop keep-awake. `restore` also hides the full widget
layout and leaves arrange mode. Test whether synthetic input satisfies the school
machine's idle monitor; this depends on that environment.

## Framework files and verification

`components.py` defines the GTK-independent component API; `gtk_renderer.py` translates
it to GTK 3; `layout.py` loads placements and custom modules; `widget_runtime.py` owns
one desktop window and its layout. Built-in components live in `widgets/`. The control
panel uses GTK 4/libadwaita in a separate process.

```sh
/usr/bin/python3 -m unittest discover -s tests -v
/usr/bin/python3 tests/smoke_widgets.py     # GTK 3 display required
/usr/bin/python3 tests/smoke_controls.py    # GTK 4 display required
/usr/bin/python3 tests/run_pointer_smoke.py # isolated Xephyr display; X11 + libXtst required
```

Check window stacking, desktop-icon clicks, live dragging/resizing, monitor changes,
manual locking and the school's idle timeout on the target GNOME/X11 session.

Useful references: [GTK 3 CSS](https://docs.gtk.org/gtk3/css-overview.html),
[CSS properties](https://docs.gtk.org/gtk3/css-properties.html),
[GTK 3 API](https://docs.gtk.org/gtk3/),
[GTK 4 API](https://docs.gtk.org/gtk4/),
[PyGObject](https://pygobject.gnome.org/getting_started.html),
[XTEST](https://www.x.org/releases/current/doc/libXtst/xtestlib.html).
