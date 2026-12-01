"""Framework runtime: desktop window, CSS and refresh lifecycle for component trees.

The control panel uses GTK 4 in a separate process. Keep GTK versions separate.
"""
import logging
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

import cairo
import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from . import core, layout, storage, styles, widget_fonts  # noqa: E402
from .components import Column  # noqa: E402
from .gtk_renderer import Renderer  # noqa: E402
from .widget_engine import WidgetEngine, Context  # noqa: E402
from .gtk_widget_styles import validate_tree  # noqa: E402
from .widget_utilities import stylesheet as utility_stylesheet  # noqa: E402
from .widget_watch import WidgetWatch  # noqa: E402

log = logging.getLogger(__name__)


class CardBox(Gtk.EventBox):
    """Give Gtk.Fixed the chosen box dimensions instead of the child's natural width.

    Content minimums and height-for-width are measured by the runtime before setting
    these dimensions, so wrapping labels can be narrower without clipping controls.
    """
    def __init__(self):
        self.dimensions = (1, 1)
        super().__init__()

    def set_dimensions(self, width, height):
        if self.dimensions != (width, height):
            self.dimensions = (width, height)
            self.queue_resize()

    def do_get_request_mode(self):
        return Gtk.SizeRequestMode.CONSTANT_SIZE

    def do_get_preferred_width(self):
        return self.dimensions[0], self.dimensions[0]

    def do_get_preferred_height(self):
        return self.dimensions[1], self.dimensions[1]

    def do_get_preferred_height_for_width(self, width):
        return self.do_get_preferred_height()

    def do_get_preferred_width_for_height(self, height):
        return self.do_get_preferred_width()


@dataclass
class LayoutWidget:
    placement: object
    component: object
    renderer: Renderer
    container: object = None
    overlay: object = None
    grip: object = None
    preview_bounds: object = None
    gesture: object = None
    models: dict = field(default_factory=dict)
    last_tree: object = None


class DesktopWidgets:
    """Transparent, click-through desktop window with live user CSS."""
    def __init__(self, is_locked):
        styles.ensure_user_styles()
        widget_fonts.register()
        self.is_locked = is_locked
        self.loader = layout.ComponentLoader()
        self.frames = {}
        self.has_layout = False
        self.area = None
        self.positioning = False
        self.geometry_timer = 0
        self.closed = False
        self.module_timer = 0
        self.drag = None
        self.drag_timer = 0
        self.edit_mode = None
        self.scale_provider = None
        self.drawn_widgets = set()
        self.config = core.load_config()
        self.window = Gtk.Window(title="trpStrata widgets")
        self.window.set_name("ws-desktop-widgets")
        self.window.get_style_context().add_class("desktop-widgets")
        self.window.set_decorated(False)
        self.window.set_resizable(False)
        self.window.set_accept_focus(False)
        self.window.set_focus_on_map(False)
        self.window.connect("focus-out-event", lambda window, _event: window.set_accept_focus(False))
        self.window.set_skip_taskbar_hint(True)
        self.window.set_skip_pager_hint(True)
        # GNOME's full-screen desktop-icons window sits above other DESKTOP windows
        # and intercepts clicks even where it is transparent. A BELOW normal window
        # stays above that desktop layer while remaining beneath application windows.
        self.window.set_type_hint(Gdk.WindowTypeHint.NORMAL)
        self.window.set_keep_below(True)
        self.window.stick()
        self.window.set_app_paintable(True)
        self.canvas = Gtk.Fixed()
        self.canvas.set_name("desktop-layout")
        self.window.add(self.canvas)
        self.canvas.show()
        screen = self.window.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None:
            self.window.set_visual(visual)
        self.window.connect("realize", lambda *_: self.input_region())
        self.window.connect("size-allocate", lambda *_: self.position())
        self.screen_handler = screen.connect("monitors-changed", lambda *_: self.position())
        self.module_monitor = WidgetWatch(storage.CUSTOM_WIDGETS, self.on_module_change)
        self.provider = None
        self.utility_provider = None
        self.custom_provider = None
        self.engine = WidgetEngine(defer=GLib.idle_add, repeat=GLib.timeout_add,
                                   cancel=GLib.source_remove,
                                   on_render=lambda ids: self.update(ids, refresh=False), validate=validate_tree)
        self.reload()
        # Host visibility still follows session locking; controllers schedule their own data updates.
        self.timer = GLib.timeout_add_seconds(1, lambda: self.update(refresh=False))

    def reload(self):
        self.config = core.load_config()
        self.reload_layout()
        # A fresh provider prevents old rules lingering after a file is emptied or deleted.
        provider = Gtk.CssProvider()
        fallback = "@define-color ws_paper #171A21; @define-color ws_ink #F4F5F7; " \
                   "@define-color ws_muted #BAC0CE; @define-color ws_accent #91B9FF; " \
                   "@define-color ws_sheet #232833; @define-color ws_on_accent #111827; " \
                   "@define-color ws_accent_text #A3C8FF; @define-color ws_shadow #000000; " \
                   "@define-color ws_ansi_black #171A21; @define-color ws_ansi_red #FF6B81; " \
                   "@define-color ws_ansi_green #8BD49C; @define-color ws_ansi_yellow #F2C879; " \
                   "@define-color ws_ansi_blue #91B9FF; @define-color ws_ansi_magenta #E39BD4; " \
                   "@define-color ws_ansi_cyan #80D4D4; @define-color ws_ansi_white #F4F5F7; " \
                    "@define-color ws_ansi_bright_black #BAC0CE; @define-color ws_ansi_bright_red #FF9AAA; " \
                    "@define-color ws_ansi_bright_green #B4E7BE; @define-color ws_ansi_bright_yellow #F8DDA4; " \
                    "@define-color ws_ansi_bright_blue #A3C8FF; @define-color ws_ansi_bright_magenta #F0BCE4; " \
                    "@define-color ws_ansi_bright_cyan #A8E8E8; @define-color ws_ansi_bright_white #FFFFFF;\n" \
                    "@define-color accent_color @ws_accent_text; " \
                    "@define-color accent_bg_color @ws_accent; " \
                    "@define-color accent_fg_color @ws_on_accent; " \
                    "@define-color destructive_color @ws_ansi_red; " \
                    "@define-color destructive_bg_color @ws_ansi_red; " \
                    "@define-color destructive_fg_color #FFFFFF; " \
                    "@define-color success_color @ws_ansi_green; " \
                    "@define-color success_bg_color @ws_ansi_green; " \
                    "@define-color success_fg_color #111111; " \
                    "@define-color warning_color @ws_ansi_yellow; " \
                    "@define-color warning_bg_color @ws_ansi_yellow; " \
                    "@define-color warning_fg_color #111111; " \
                    "@define-color error_color @ws_ansi_red; " \
                    "@define-color error_bg_color @ws_ansi_red; " \
                    "@define-color error_fg_color #FFFFFF; " \
                    "@define-color window_bg_color @ws_paper; " \
                    "@define-color window_fg_color @ws_ink; " \
                    "@define-color view_bg_color @ws_paper2; " \
                    "@define-color view_fg_color @ws_ink; " \
                    "@define-color headerbar_bg_color @ws_paper2; " \
                    "@define-color headerbar_fg_color @ws_ink; " \
                    "@define-color headerbar_border_color @ws_muted; " \
                    "@define-color card_bg_color @ws_sheet; " \
                    "@define-color card_fg_color @ws_ink; " \
                    "@define-color popover_bg_color @ws_sheet; " \
                    "@define-color popover_fg_color @ws_ink; " \
                    "@define-color dialog_bg_color @ws_sheet; " \
                    "@define-color dialog_fg_color @ws_ink; " \
                    "@define-color sidebar_bg_color @ws_paper2; " \
                    "@define-color sidebar_fg_color @ws_ink; " \
                    "@define-color muted_fg_color @ws_muted; " \
                    "@define-color hover_bg_color @ws_paper2; " \
                     "@define-color shade_color @ws_shadow; " \
                     "@define-color scrollbar_outline_color @ws_muted;\n"
        widget_css = styles.widget_stylesheet(self.config.get("widget_style", "nook"),
                                              core.effective_mode(self.config))
        try:
            theme = Path(core.THEME_CSS).read_text() if Path(core.THEME_CSS).exists() else ""
            custom = Path(core.WIDGETS_CSS).read_text() if Path(core.WIDGETS_CSS).exists() else ""
            colors = styles.DIRECTORY.joinpath("colors.css").read_text()
            font_css = widget_fonts.css()
            provider.load_from_data((fallback + theme + colors + styles.DIRECTORY.joinpath("widgets.css").read_text()
                                     + font_css + widget_css).encode())
            utility_provider = Gtk.CssProvider()
            utility_provider.load_from_data((utility_stylesheet() + widget_fonts.utility_css()).encode())
            custom_provider = Gtk.CssProvider()
            custom_provider.load_from_data(custom.encode())
        except (OSError, GLib.Error) as error:
            log.warning("Cannot reload widget CSS; keeping previous style: %s", error)
            if self.provider is None:
                provider = Gtk.CssProvider()
                provider.load_from_data((fallback + styles.DIRECTORY.joinpath("colors.css").read_text()
                                         + styles.DIRECTORY.joinpath("widgets.css").read_text()
                                         + widget_fonts.css() + widget_css).encode())
                utility_provider = Gtk.CssProvider()
                utility_provider.load_from_data((utility_stylesheet() + widget_fonts.utility_css()).encode())
                custom_provider = Gtk.CssProvider()
            else:
                provider = None
        if provider is not None:
            screen = self.window.get_screen()
            Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_USER + 2)
            if self.provider:
                Gtk.StyleContext.remove_provider_for_screen(screen, self.provider)
            self.provider = provider
            for attribute, replacement, priority in (("utility_provider", utility_provider, 3),
                                                      ("custom_provider", custom_provider, 4)):
                Gtk.StyleContext.add_provider_for_screen(screen, replacement, Gtk.STYLE_PROVIDER_PRIORITY_USER + priority)
                previous = getattr(self, attribute)
                if previous is not None:
                    Gtk.StyleContext.remove_provider_for_screen(screen, previous)
                setattr(self, attribute, replacement)
        self.update()

    def queue_geometry(self, *_args):
        # GTK resolves inherited font/CSS sizes lazily. Remeasure after style changes
        # even when the old minimum request prevents a window size-allocate signal.
        if not self.closed and not self.geometry_timer:
            self.geometry_timer = GLib.idle_add(self.refresh_geometry)

    def refresh_geometry(self):
        self.geometry_timer = 0
        self.position()
        if self.drag:
            self.drag_frame()
        return False

    def card_size(self, frame):
        if frame.preview_bounds is not None:
            width, height = frame.preview_bounds[2:]
        else:
            content = frame.renderer.root.widget
            minimum, natural = content.get_preferred_width()
            width = max(1, minimum, frame.placement.width if frame.placement.width is not None else natural)
            if self.config["layout_grid"]:
                width = layout.grid_extent(width, self.config["layout_grid_size"], self.config["layout_grid_gap"])
            minimum, natural = content.get_preferred_height_for_width(width)
            height = max(1, minimum, frame.placement.height if frame.placement.height is not None else natural)
            if self.config["layout_grid"]:
                height = layout.grid_extent(height, self.config["layout_grid_size"], self.config["layout_grid_gap"])
        frame.container.set_dimensions(width, height)
        return width, height

    def snap_position(self, x, y, width, height):
        if self.config["layout_grid"]:
            cell, gap = self.config["layout_grid_size"], self.config["layout_grid_gap"]
            return (layout.grid_coordinate(x, width, self.area[2], cell, gap),
                    layout.grid_coordinate(y, height, self.area[3], cell, gap))
        return (max(0, min(max(0, self.area[2] - width), round(x))),
                max(0, min(max(0, self.area[3] - height), round(y))))

    def on_module_change(self):
        if self.module_timer:
            GLib.source_remove(self.module_timer)
        self.module_timer = GLib.timeout_add(300, self.reload_modules)

    def reload_modules(self):
        self.module_timer = 0
        self.reload_layout()
        self.update()
        return False

    def reload_layout(self):
        try:
            placements = layout.load_layout()
        except (OSError, ValueError) as error:
            log.warning("Cannot reload layout.json; keeping the previous layout: %s", error)
            if self.has_layout:
                return
            placements = layout.load_layout(layout.DEFAULT_FILE)
        updated = {}
        for placement in placements:
            previous = self.frames.get(placement.id)
            try:
                factory = self.loader.load(placement.component) if placement.enabled else None
            except Exception:
                log.exception("Cannot load widget %s (%s)", placement.id, placement.component)
                if previous:
                    updated[placement.id] = previous
                continue
            if previous:
                if previous.placement != placement or previous.component is not factory:
                    previous.last_tree = object()
                previous.placement, previous.component = placement, factory
                if not self.drag or self.drag["id"] != placement.id:
                    previous.preview_bounds = None
                updated[placement.id] = previous
            else:
                updated[placement.id] = LayoutWidget(placement, factory, Renderer())
            if not placement.enabled:
                self.engine.remove(placement.id)
        for name, frame in self.frames.items():
            if name not in updated:
                self.engine.remove(name)
                frame.renderer.close()
                if frame.container is not None:
                    frame.container.destroy()
        self.frames = updated
        if self.drag and (self.drag["id"] not in updated or not updated[self.drag["id"]].placement.enabled):
            self.cancel_drag(self.drag["id"])
        self.has_layout = True
        self.scale_styles()

    def scale_styles(self):
        provider = Gtk.CssProvider()
        css = "\n".join(f"#widget-{name} {{ font-size: {14 * frame.placement.scale:.3f}px; }}"
                        for name, frame in self.frames.items())
        provider.load_from_data(css.encode())
        screen = self.window.get_screen()
        Gtk.StyleContext.add_provider_for_screen(screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_USER + 3)
        if self.scale_provider is not None:
            Gtk.StyleContext.remove_provider_for_screen(screen, self.scale_provider)
        self.scale_provider = provider

    def arrange_mode(self):
        enabled = self.config["layout_edit"]
        if enabled == self.edit_mode:
            return
        self.edit_mode = enabled
        if enabled:
            self.window.set_focus(None)
            self.window.set_accept_focus(False)
        self.stop_drag_timer()
        self.drag = None
        for frame in self.frames.values():
            frame.preview_bounds = None
        self.set_cursor("")
        context = self.window.get_style_context()
        (context.add_class if enabled else context.remove_class)("layout-edit")
        # In arrange mode the cards sit above desktop icons and accept input only in their rectangles.
        self.window.hide()
        self.window.set_keep_below(not enabled)
        self.window.set_keep_above(enabled)
        self.window.set_type_hint(Gdk.WindowTypeHint.UTILITY if enabled else Gdk.WindowTypeHint.NORMAL)
        for frame in self.frames.values():
            if frame.container is not None:
                frame.container.set_above_child(enabled)
            if frame.gesture is not None:
                self.drag_phase(frame.gesture)

    def drag_phase(self, gesture):
        # A capture-phase recognizer must not compete with child button gestures.
        gesture.set_propagation_phase(Gtk.PropagationPhase.CAPTURE if self.edit_mode else Gtk.PropagationPhase.NONE)

    def input_region(self):
        native = self.window.get_window()
        if native is None:
            return
        rectangles = []
        if self.edit_mode:
            for frame in self.frames.values():
                if frame.container is not None and frame.renderer.visible:
                    x, y = self.canvas.child_get(frame.container, "x", "y")
                    width, height = frame.container.get_allocated_width(), frame.container.get_allocated_height()
                    rectangles.append(cairo.RectangleInt(x, y, max(1, width), max(1, height)))
        else:
            for frame in self.frames.values():
                if frame.container is None or not frame.renderer.visible:
                    continue
                for button in frame.renderer.controls():
                    point = button.translate_coordinates(self.canvas, 0, 0)
                    if point is not None:
                        rectangles.append(cairo.RectangleInt(point[0], point[1],
                                          button.get_allocated_width(), button.get_allocated_height()))
        native.set_pass_through(not rectangles)
        region = cairo.Region(rectangles)
        native.input_shape_combine_region(region, 0, 0)
        return region

    def mount(self, name, frame, widget):
        if frame.container is None:
            frame.container = CardBox()
            frame.container.set_visible_window(True)
            # Capture the entire card, including windowless border/overlay areas.
            # Put child controls back on top when leaving arrange mode.
            frame.container.set_above_child(bool(self.edit_mode))
            frame.container.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK
                                       | Gdk.EventMask.POINTER_MOTION_MASK | Gdk.EventMask.SCROLL_MASK
                                       | Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
            frame.gesture = Gtk.GestureDrag.new(frame.container)
            frame.gesture.set_button(1)
            self.drag_phase(frame.gesture)
            frame.gesture.connect("drag-begin", lambda gesture, x, y: self.gesture_begin(name, gesture, x, y))
            frame.gesture.connect("drag-update", self.gesture_motion)
            frame.gesture.connect("drag-end", self.gesture_end)
            frame.gesture.connect("cancel", lambda *_: self.cancel_drag(name))
            frame.container.connect("scroll-event", lambda _box, event: self.scroll_scale(name, event))
            frame.container.connect("motion-notify-event", lambda _box, event: self.hover_card(name, event))
            frame.container.connect("leave-notify-event", lambda *_: self.set_cursor("") if not self.drag else False)
            frame.overlay = Gtk.Overlay()
            frame.container.add(frame.overlay)
            frame.grip = Gtk.DrawingArea()
            frame.grip.connect("draw", self.draw_handles)
            frame.grip.get_style_context().add_class("resize-grip")
            frame.overlay.add_overlay(frame.grip)
            frame.overlay.set_overlay_pass_through(frame.grip, True)
            frame.overlay.show()
            self.canvas.put(frame.container, 0, 0)
        if widget.get_parent() is None:
            frame.overlay.add(widget)
        if widget not in self.drawn_widgets:
            widget.connect("style-updated", self.queue_geometry)
            self.drawn_widgets.add(widget)
            widget.connect("destroy", lambda current: self.drawn_widgets.discard(current))
        frame.grip.set_visible(bool(self.edit_mode))
        if frame.renderer.visible:
            self.card_size(frame)
        frame.container.set_visible(frame.renderer.visible)

    @staticmethod
    def draw_handles(widget, cr):
        width, height = widget.get_allocated_width(), widget.get_allocated_height()
        color = widget.get_style_context().get_color(Gtk.StateFlags.NORMAL)
        cr.set_source_rgba(color.red, color.green, color.blue, color.alpha)
        for x, y in ((3, 3), (width / 2, 3), (width - 3, 3),
                     (3, height / 2), (width - 3, height / 2),
                     (3, height - 3), (width / 2, height - 3), (width - 3, height - 3)):
            cr.rectangle(x - 2, y - 2, 4, 4)
        cr.fill()
        return False

    def set_cursor(self, edges):
        native = self.window.get_window()
        if native is not None:
            name = {"n": "n-resize", "s": "s-resize", "w": "w-resize", "e": "e-resize",
                    "nw": "nw-resize", "ne": "ne-resize", "sw": "sw-resize", "se": "se-resize"}.get(edges)
            native.set_cursor(Gdk.Cursor.new_from_name(self.window.get_display(), name) if name else None)
        return False

    def hover_card(self, name, event):
        if self.edit_mode and not self.drag and self.area is not None:
            frame = self.frames[name]
            x, y = self.canvas.child_get(frame.container, "x", "y")
            self.set_cursor(layout.resize_edges(event.x_root - self.area[0] - x,
                                                event.y_root - self.area[1] - y,
                                                frame.container.get_allocated_width(),
                                                frame.container.get_allocated_height()))
        return False

    def begin_drag(self, name, event):
        if not self.edit_mode or event.button != 1 or self.area is None:
            return False
        frame = self.frames[name]
        x, y = self.canvas.child_get(frame.container, "x", "y")
        width, height = frame.container.get_allocated_width(), frame.container.get_allocated_height()
        local_x, local_y = event.x_root - self.area[0] - x, event.y_root - self.area[1] - y
        edges = layout.resize_edges(local_x, local_y, width, height)
        self.set_cursor(edges)
        self.drag = dict(id=name, root_x=event.x_root, root_y=event.y_root, x=x, y=y,
                         width=max(1, width), height=max(1, height), scale=frame.placement.scale,
                         resize=edges)
        self.stop_drag_timer()
        self.drag_timer = GLib.timeout_add(16, self.drag_frame)
        return True

    def stop_drag_timer(self):
        if self.drag_timer:
            GLib.source_remove(self.drag_timer)
            self.drag_timer = 0

    def drag_frame(self):
        if not self.drag or self.drag["id"] not in self.frames:
            self.drag_timer = 0
            return False
        frame = self.frames[self.drag["id"]]
        if self.drag["resize"] and frame.preview_bounds is not None:
            x, y, width, height = frame.preview_bounds
            frame.container.set_dimensions(width, height)
            self.allocate_card(frame, x, y, width, height)
        self.input_region()
        return True

    def gesture_begin(self, name, gesture, x, y):
        if not self.edit_mode or self.area is None:
            return
        frame = self.frames[name]
        left, top = self.canvas.child_get(frame.container, "x", "y")
        root_x, root_y = self.gesture_point(gesture, self.area[0] + left + x, self.area[1] + top + y)
        event = SimpleNamespace(button=1, x_root=root_x, y_root=root_y)
        if self.begin_drag(name, event):
            gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    @staticmethod
    def gesture_point(gesture, fallback_x, fallback_y):
        event = gesture.get_last_event(gesture.get_last_updated_sequence())
        if event is not None:
            valid, x, y = event.get_root_coords()
            if valid:
                return x, y
        return fallback_x, fallback_y

    def gesture_motion(self, gesture, dx, dy):
        if self.drag:
            x, y = self.gesture_point(gesture, self.drag["root_x"] + dx, self.drag["root_y"] + dy)
            self.drag_motion(SimpleNamespace(x_root=x, y_root=y))

    def gesture_end(self, gesture, dx, dy):
        if self.drag:
            self.gesture_motion(gesture, dx, dy)
            self.end_drag(SimpleNamespace(button=1))

    def cancel_drag(self, name):
        if self.drag and self.drag["id"] == name:
            self.stop_drag_timer()
            self.drag = None
            if name in self.frames:
                self.frames[name].preview_bounds = None
            self.set_cursor("")
            self.position()

    def allocate_card(self, frame, x, y, width, height):
        if tuple(self.canvas.child_get(frame.container, "x", "y")) != (x, y):
            self.canvas.move(frame.container, x, y)
        allocation = frame.container.get_allocation()
        if (allocation.x, allocation.y, allocation.width, allocation.height) != (x, y, width, height):
            allocation.x, allocation.y = x, y
            allocation.width, allocation.height = width, height
            frame.container.size_allocate(allocation)
            self.canvas.queue_draw()

    def move_card(self, frame, x, y):
        """Apply native allocation now; queued Gtk.Fixed layout alone can lag under motion."""
        self.canvas.move(frame.container, x, y)
        allocation = frame.container.get_allocation()
        allocation.x, allocation.y = x, y
        frame.container.size_allocate(allocation)
        self.canvas.queue_draw()

    def drag_motion(self, event):
        if not self.drag or self.drag["id"] not in self.frames:
            return False
        drag = self.drag
        frame = self.frames[drag["id"]]
        dx, dy = event.x_root - drag["root_x"], event.y_root - drag["root_y"]
        if drag["resize"]:
            content = frame.renderer.root.widget
            min_width = max(1, content.get_preferred_width()[0])
            cell = self.config["layout_grid_size"] if self.config["layout_grid"] else None
            gap = self.config["layout_grid_gap"] if cell is not None else 0
            initial = (drag["x"], drag["y"], drag["width"], drag["height"])
            bounds = layout.resize_rectangle(initial, dx, dy, drag["resize"], (min_width, 1),
                                             self.area[2:], cell, gap)
            min_height = max(1, content.get_preferred_height_for_width(bounds[2])[0])
            frame.preview_bounds = layout.resize_rectangle(initial, dx, dy, drag["resize"],
                                                           (min_width, min_height), self.area[2:], cell, gap)
            self.drag_frame()
        else:
            width, height = frame.container.get_allocated_width(), frame.container.get_allocated_height()
            x, y = self.snap_position(drag["x"] + dx, drag["y"] + dy, width, height)
            self.move_card(frame, x, y)
        self.input_region()
        return True

    def end_drag(self, event):
        if not self.drag or event.button != 1:
            return False
        name, resizing = self.drag["id"], bool(self.drag["resize"])
        self.drag_frame()
        self.stop_drag_timer()
        self.drag = None
        self.set_cursor("")
        frame = self.frames.get(name)
        if frame is None:
            return True
        x, y = self.canvas.child_get(frame.container, "x", "y")
        try:
            dimensions = dict(width=frame.preview_bounds[2], height=frame.preview_bounds[3]) if resizing and frame.preview_bounds else {}
            layout.save_placement(name, anchor="top-left", x=x, y=y, **dimensions)
            self.reload_layout()
        except (OSError, ValueError):
            log.exception("Could not save placement for %s", name)
        frame.preview_bounds = None
        self.update()
        return True

    def scroll_scale(self, name, event):
        if not self.edit_mode or self.drag:
            return False
        direction = event.direction
        if direction not in (Gdk.ScrollDirection.UP, Gdk.ScrollDirection.DOWN):
            return False
        frame = self.frames[name]
        scale = round(max(.5, min(2.5, frame.placement.scale + (.1 if direction == Gdk.ScrollDirection.UP else -.1))), 2)
        try:
            layout.save_placement(name, scale=scale)
            self.reload_layout()
            self.update()
        except (OSError, ValueError):
            log.exception("Could not save scale for %s", name)
        return True

    def position(self):
        if self.positioning:
            return
        display = self.window.get_display()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        if monitor is None:
            return
        self.positioning = True
        try:
            area = monitor.get_workarea()
            if area.width <= 0 or area.height <= 0:
                return
            geometry = (area.x, area.y, area.width, area.height)
            if geometry != self.area:
                self.area = geometry
                self.canvas.set_size_request(area.width, area.height)
                self.window.resize(area.width, area.height)
                self.window.move(area.x, area.y)
            for frame in self.frames.values():
                if frame.renderer.root is None or not frame.renderer.visible:
                    continue
                if frame.container is None:
                    continue
                widget = frame.container
                width, height = self.card_size(frame)
                x, y = layout.coordinates(frame.placement, area.width, area.height,
                                           width, height, self.config["clock_top"])
                x, y = self.snap_position(x, y, width, height)
                if not self.drag or self.drag["id"] != frame.placement.id:
                    self.allocate_card(frame, x, y, width, height)
            self.input_region()
        finally:
            self.positioning = False

    def update(self, widget_ids=None, refresh=True):
        self.arrange_mode()
        if self.config["widgets_enabled"] and not self.is_locked():
            for name, frame in self.frames.items():
                if widget_ids is not None and name not in widget_ids:
                    continue
                placement = frame.placement
                try:
                    enabled = placement.enabled and frame.component is not None
                    if enabled:
                        instance = self.engine.mount(name, frame.component, {"config": self.config, **placement.props})
                        frame.models = instance.models
                        if refresh:
                            if hasattr(instance.controller, "refresh"):
                                instance.controller.refresh(Context(self.engine, instance))
                            elif instance.controller is None:
                                instance.dirty = True
                        tree = self.engine.render(name)
                    else:
                        self.engine.remove(name)
                        frame.models = {}
                        tree = None
                    frame.renderer.interactive = not self.edit_mode
                    if tree is not frame.last_tree or frame.renderer.root is None:
                        widget = frame.renderer.render(Column(tree, visible=enabled,
                                                               class_name=f"desktop-widget {placement.class_name}"))
                        frame.last_tree = tree
                    else:
                        widget = frame.renderer.root.widget
                    widget.set_name(f"widget-{name}")
                    self.mount(name, frame, widget)
                except Exception:
                    log.exception("Cannot render desktop widget %s", name)
            self.window.set_visible(any(frame.renderer.visible for frame in self.frames.values()))
            self.position()
        else:
            self.stop_drag_timer()
            self.drag = None
            for frame in self.frames.values():
                frame.preview_bounds = None
            self.set_cursor("")
            self.window.hide()
        return True

    def close(self):
        self.closed = True
        self.stop_drag_timer()
        GLib.source_remove(self.timer)
        if self.module_timer:
            GLib.source_remove(self.module_timer)
        if self.geometry_timer:
            GLib.source_remove(self.geometry_timer)
        self.module_monitor.cancel()
        self.window.get_screen().disconnect(self.screen_handler)
        if self.provider:
            Gtk.StyleContext.remove_provider_for_screen(self.window.get_screen(), self.provider)
        for provider in (self.utility_provider, self.custom_provider):
            if provider is not None:
                Gtk.StyleContext.remove_provider_for_screen(self.window.get_screen(), provider)
        self.engine.close()
        for frame in self.frames.values():
            frame.renderer.close()
        if self.scale_provider:
            Gtk.StyleContext.remove_provider_for_screen(self.window.get_screen(), self.scale_provider)
        self.window.destroy()
