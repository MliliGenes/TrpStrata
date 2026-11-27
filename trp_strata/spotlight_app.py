"""GTK4 search popup activated by GNOME's global custom shortcut."""
import sys
import ctypes
import ctypes.util

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from . import core
from .file_search import file_icon
from .spotlight import SpotlightModel

SEARCH_APP_ID = "io.github.TrpStrata.Search"


class SearchWindow(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Search", default_width=680)
        self.set_resizable(False)
        self.set_decorated(False)
        self.add_css_class("spotlight-window")
        config = core.load_config()
        self.model = SpotlightModel(config["spotlight_folders"])
        self.poll = GLib.timeout_add(150, self.poll_results)
        self.render_signature = None

        shell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                        margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        shell.add_css_class("spotlight-shell")
        self.entry = Gtk.SearchEntry(placeholder_text="Search apps, files, and folders…",
                                     hexpand=True)
        self.entry.add_css_class("spotlight-entry")
        shell.append(self.entry)

        self.listbox = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE,
                                   activate_on_single_click=False)
        self.listbox.add_css_class("spotlight-results")
        self.listbox.connect("row-activated", self.activate_row)
        scroller = Gtk.ScrolledWindow(vexpand=False, hscrollbar_policy=Gtk.PolicyType.NEVER,
                                      min_content_height=0, max_content_height=420)
        scroller.set_child(self.listbox)
        shell.append(scroller)

        self.status = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END,
                                visible=False)
        self.status.add_css_class("dim-label")
        shell.append(self.status)
        self.set_content(shell)

        self.entry.connect("search-changed", self.on_query_changed)
        self.connect("close-request", self.on_close_request)
        keys = Gtk.EventControllerKey()
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", self.on_key_pressed)
        self.add_controller(keys)
        self.render_results()

    def on_query_changed(self, entry):
        self.model.set_query(entry.get_text())
        if not self.poll:
            self.poll = GLib.timeout_add(150, self.poll_results)
        self.render_results()

    def render_results(self):
        results, status, busy = self.model.view()
        if not results and not self.entry.get_text().strip():
            status = "Type to search installed apps, files, and folders."
        elif busy and not status:
            status = "Indexing files…"
        signature = (self.entry.get_text(), tuple((result.kind, result.target, result.title, result.subtitle)
                                                  for result in results), status, busy)
        if signature == self.render_signature:
            return busy
        self.render_signature = signature
        while (child := self.listbox.get_first_child()) is not None:
            self.listbox.remove(child)
        for result in results:
            row = Gtk.ListBoxRow()
            row.result = result
            row.set_child(self.make_result_row(result))
            self.listbox.append(row)
        if results:
            self.listbox.select_row(self.listbox.get_row_at_index(0))
        self.status.set_text(status)
        self.status.set_visible(bool(self.entry.get_text().strip() and not results and status))
        return busy

    def center_on_screen(self):
        """Center the compact palette on the monitor containing its surface on X11."""
        surface = self.get_surface()
        if surface is None:
            return False
        try:
            display = surface.get_display()
            monitor = display.get_monitor_at_surface(surface) or display.get_primary_monitor()
            if monitor is None:
                return False
            geometry = monitor.get_geometry()
            scale = surface.get_scale_factor()
            width = self.get_width() * scale
            height = self.get_height() * scale
            from gi.repository import GdkX11
            xid = GdkX11.X11Surface.get_xid(surface)
            x11 = ctypes.CDLL(ctypes.util.find_library("X11"))
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XMoveWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int]
            x11.XFlush.argtypes = [ctypes.c_void_p]
            xdisplay = x11.XOpenDisplay(None)
            if not xdisplay:
                return False
            x = geometry.x * scale + max(0, (geometry.width * scale - width) // 2)
            y = geometry.y * scale + max(0, (geometry.height * scale - height) // 3)
            x11.XMoveWindow(xdisplay, xid, round(x), round(y))
            x11.XFlush(xdisplay)
        except (AttributeError, ImportError, OSError, TypeError):
            # Wayland does not allow client-side positioning; the compositor decides.
            return False
        return False

    @staticmethod
    def make_result_row(result):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14,
                      margin_top=8, margin_bottom=8, margin_start=10, margin_end=10)
        if isinstance(result.icon, Gio.Icon):
            image = Gtk.Image.new_from_gicon(result.icon)
        else:
            icon_name = file_icon(result.target) if result.kind in ("file", "folder") else result.icon
            image = Gtk.Image.new_from_icon_name(icon_name)
        image.set_pixel_size(28)
        row.append(image)
        labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        title = Gtk.Label(label=result.title, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        title.add_css_class("heading")
        subtitle = Gtk.Label(label=result.subtitle, xalign=0, ellipsize=Pango.EllipsizeMode.END)
        subtitle.add_css_class("dim-label")
        labels.append(title)
        labels.append(subtitle)
        row.append(labels)
        kind = Gtk.Label(label={"app": "APP", "file": "FILE", "folder": "FOLDER"}[result.kind])
        kind.add_css_class("dim-label")
        kind.add_css_class("caption")
        row.append(kind)
        return row

    def poll_results(self):
        if not self.get_visible():
            self.poll = 0
            return False
        busy = self.render_results()
        if not busy:
            self.poll = 0
        return busy

    def on_key_pressed(self, _controller, keyval, _keycode, _state):
        if keyval == Gdk.KEY_Escape:
            self.hide_search()
            return True
        if keyval in (Gdk.KEY_Up, Gdk.KEY_Down):
            rows = []
            child = self.listbox.get_first_child()
            while child is not None:
                rows.append(child)
                child = child.get_next_sibling()
            if rows:
                selected = self.listbox.get_selected_row()
                index = rows.index(selected) if selected in rows else 0
                index = max(0, min(len(rows) - 1, index + (1 if keyval == Gdk.KEY_Down else -1)))
                self.listbox.select_row(rows[index])
                return True
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            self.open_selected()
            return True
        return False

    def activate_row(self, _listbox, row):
        self.open_result(row.result)

    def open_selected(self):
        row = self.listbox.get_selected_row()
        if row is not None:
            self.open_result(row.result)

    def open_result(self, result):
        try:
            self.model.launch(result)
            self.hide_search()
        except Exception as error:
            self.status.set_text(str(error))

    def hide_search(self):
        self.hide()
        self.entry.set_text("")
        self.model.set_query("")
        self.render_results()

    def on_close_request(self, *_args):
        self.hide_search()
        return True

    def dispose_search(self):
        if self.poll:
            GLib.source_remove(self.poll)
            self.poll = 0
        self.model.close()


class SearchApp(Adw.Application):
    def __init__(self):
        super().__init__(application_id=SEARCH_APP_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.window = None

    def do_startup(self):
        Adw.Application.do_startup(self)
        css = Gtk.CssProvider()
        css.load_from_data(b"""
            .spotlight-window { background: transparent; }
            .spotlight-shell {
                background: @window_bg_color;
                border: 1px solid alpha(@window_fg_color, 0.12);
                border-radius: 16px;
                box-shadow: 0 12px 36px alpha(black, 0.30);
            }
            .spotlight-entry { min-height: 48px; font-size: 1.25em; }
            .spotlight-results { background: transparent; }
            .spotlight-results row { border-radius: 10px; }
            .spotlight-results row > box { padding: 2px 0; }
            .spotlight-results row:selected { background: alpha(@accent_bg_color, 0.2); }
        """)
        display = Gdk.Display.get_default()
        if display:
            Gtk.StyleContext.add_provider_for_display(display, css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def do_command_line(self, command_line):
        if "--toggle" in command_line.get_arguments():
            self.toggle_search()
        else:
            self.do_activate()
        return 0

    def toggle_search(self):
        if self.window is not None and self.window.get_visible():
            self.window.hide_search()
        else:
            self.show_search()

    def do_activate(self):
        if self.window is not None and self.window.get_visible():
            self.window.hide_search()
        else:
            self.show_search()

    def show_search(self):
        if self.window is None:
            self.window = SearchWindow(self)
        self.window.model.configure(core.load_config()["spotlight_folders"])
        if not self.window.poll:
            self.window.poll = GLib.timeout_add(150, self.window.poll_results)
        self.window.render_results()
        self.window.present()
        GLib.idle_add(self.window.center_on_screen)
        # Mutter may apply its initial placement after the first idle callback.
        GLib.timeout_add(120, self.window.center_on_screen)
        GLib.idle_add(self.window.entry.grab_focus)

    def do_shutdown(self):
        if self.window is not None:
            self.window.dispose_search()
        Adw.Application.do_shutdown(self)


def main(toggle=True):
    Adw.init()
    arguments = [sys.argv[0], "--toggle"] if toggle else None
    return SearchApp().run(arguments)
