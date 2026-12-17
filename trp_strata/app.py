"""The trpStrata window: pick a wallpaper, see its colours, choose light or dark."""
import concurrent.futures
import logging
import os
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk  # noqa: E402

from . import core, layout, styles  # noqa: E402

APP_ID = "io.github.TrpStrata"
THUMB_W, THUMB_H = 480, 270          # pixels on disk; shown at half size, sharp on HiDPI screens
ROTATIONS = [(0, "Never"), (1, "Every hour"), (3, "Every 3 hours"), (5, "Every 5 hours"),
             (12, "Every 12 hours"), (24, "Once a day")]
SWATCHES = ["paper", "sheet", "ink", "muted", "accent"]
AWAKE_CHOICES = [(None, "Off"), (30, "For 30 minutes"), (60, "For 1 hour"), (120, "For 2 hours"),
                 (core.FOREVER, "Until I turn it off"), ("custom", "Custom duration…")]

def cover(path, width, height):
    """The picture scaled to fill width × height, centre-cropped."""
    _fmt, w, h = GdkPixbuf.Pixbuf.get_file_info(path)
    if not w or not h:
        raise GLib.Error("unreadable")
    k = max(width / w, height / h)
    pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, max(width, round(w * k)), max(height, round(h * k)), False)
    return pb.new_subpixbuf((pb.get_width() - width) // 2, (pb.get_height() - height) // 2, width, height)


def thumbnail(path):
    """A cached 16:9 thumbnail as a pixbuf, or None."""
    out = os.path.join(core.CACHE_DIR, "thumbs", core._cache_name(path, ".png"))
    if os.path.exists(out):
        return GdkPixbuf.Pixbuf.new_from_file(out)
    still = core.still_of(path)
    if still is None:
        return None
    pb = cover(still, THUMB_W, THUMB_H)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    pb.savev(out, "png", [], [])
    return pb


def swatch(colour):
    area = Gtk.DrawingArea(content_width=26, content_height=26, tooltip_text=colour)
    area.add_css_class("swatch")
    area.set_overflow(Gtk.Overflow.HIDDEN)
    rgba = Gdk.RGBA()
    rgba.parse(colour)

    def draw(_area, cr, w, h):
        cr.set_source_rgb(rgba.red, rgba.green, rgba.blue)
        cr.rectangle(0, 0, w, h)
        cr.fill()
        cr.set_source_rgba(0.5, 0.5, 0.5, 0.35)
        cr.set_line_width(2)
        cr.rectangle(0, 0, w, h)
        cr.stroke()
    area.set_draw_func(draw)
    return area


def accent_button(colour, activate):
    """Make a compact, keyboard-accessible wallpaper accent choice."""
    button = Gtk.Button(child=swatch(colour), tooltip_text=f"Use {colour} as the accent",
                        css_classes=["flat"])
    button.connect("clicked", lambda *_: activate(colour))
    return button


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="trpStrata", default_width=1040, default_height=760)
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=2)
        self.widget_pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        self.thumbs = {}            # path -> button in the grid
        self.busy = False
        self.showing_awake = False
        self.syncing_config = False
        self.mode_buttons = {}
        self.switches = {}
        self.config = core.load_config()

        self.toasts = Adw.ToastOverlay()
        self.navigation = Adw.Flap(fold_policy=Adw.FlapFoldPolicy.AUTO,
                                   fold_threshold_policy=Adw.FoldThresholdPolicy.NATURAL,
                                   vexpand=True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        box.append(self.build_header())
        self.pages = Gtk.Stack(vexpand=True, hexpand=True, hhomogeneous=False, vhomogeneous=False,
                               transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=150)
        self.section_pages = {}
        now, library = self.build_now(), self.build_library()
        groups = self.build_options()
        palette_group = Adw.PreferencesGroup(
            title="Wallpaper palette",
            description="Colours extracted from your current background. Choose an accent below or keep it automatic.")
        palette_group.add(self.palettes)
        accent_row = Adw.ActionRow(title="Accent colour",
                                   subtitle="Use a sampled wallpaper colour for buttons and highlights.")
        auto = Gtk.Button(label="Auto", valign=Gtk.Align.CENTER)
        auto.connect("clicked", lambda *_: self.choose_accent(""))
        accent_row.add_suffix(auto)
        palette_group.add(accent_row)
        self.add_section("wallpaper", "Wallpaper", "Choose your background and how often it changes.",
                         now, library, groups["rotation"])
        self.add_section("appearance", "Appearance", "Match your applications and terminal to your wallpaper.",
                         palette_group, groups["appearance"])
        self.add_section("widgets", "Widgets", "Arrange your desktop and configure individual widgets.", *groups["widgets"])
        self.add_section("screen", "Screen", "Manage keep-awake behaviour and your lock screen.", groups["screen"])
        self.add_section("tools", "Tools", "Reapply your theme or restore your original desktop.", self.build_tools())
        self.sidebar = Gtk.StackSidebar(stack=self.pages, vexpand=True)
        self.sidebar.add_css_class("navigation-sidebar")
        sidebar_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, width_request=190)
        sidebar_box.add_css_class("section-sidebar")
        sidebar_box.append(Gtk.Label(label="PERSONALIZE", xalign=0, margin_start=20, margin_top=20,
                                     margin_bottom=12, css_classes=["caption", "dim-label"]))
        sidebar_box.append(self.sidebar)
        self.navigation.set_flap(sidebar_box)
        self.navigation.set_separator(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        self.navigation.set_content(self.pages)
        self.pages.connect("notify::visible-child-name", self.on_section_changed)
        self.navigation.connect("notify::reveal-flap", lambda nav, _param:
                                self.sidebar_toggle.set_active(nav.get_reveal_flap()))
        self.on_section_changed(self.pages, None)
        box.append(self.navigation)
        self.toasts.set_child(box)
        self.set_content(self.toasts)

        drop = Gtk.DropTarget.new(Gio.File, Gdk.DragAction.COPY)
        drop.connect("drop", lambda _t, file, *_: self.use(file.get_path()) or True)
        self.add_controller(drop)

        # the helper may change the wallpaper on its own (rotation); follow along
        os.makedirs(core.CONFIG_DIR, exist_ok=True)
        self.refresh_timer = 0
        self.monitor = Gio.File.new_for_path(core.CONFIG_DIR).monitor_directory(Gio.FileMonitorFlags.NONE, None)
        self.monitor.connect("changed", self.on_file_change)
        self.show_current()
        self.load_library()
        self.set_focus(self.first_focus)     # otherwise focus lands in the grid and scrolls the top away

    # --- layout --------------------------------------------------------------------------

    def build_header(self):
        header = Adw.HeaderBar()
        self.sidebar_toggle = Gtk.ToggleButton(icon_name="sidebar-show-symbolic", active=True,
                                               tooltip_text="Show or hide sections")
        self.sidebar_toggle.connect("toggled", lambda button: self.navigation.set_reveal_flap(button.get_active()))
        header.pack_start(self.sidebar_toggle)
        self.section_title = Adw.WindowTitle(title="trpStrata", subtitle="Wallpaper")
        header.set_title_widget(self.section_title)
        self.spinner = Gtk.Spinner()
        header.pack_start(self.spinner)

        menu = Gio.Menu()
        menu.append("Restore original look", "win.restore")
        menu.append("About trpStrata", "win.about")
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu"))
        for name, handler in (("restore", self.ask_restore), ("about", self.about)):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", handler)
            self.add_action(action)
        return header

    def add_section(self, name, title, description, *groups):
        scroller = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        clamp = Adw.Clamp(maximum_size=820, tightening_threshold=600)
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24,
                       margin_top=28, margin_bottom=32, margin_start=24, margin_end=24)
        heading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        heading.append(Gtk.Label(label=title, xalign=0, css_classes=["title-1"]))
        heading.append(Gtk.Label(label=description, xalign=0, wrap=True, css_classes=["dim-label"]))
        page.append(heading)
        for group in groups:
            page.append(group)
        clamp.set_child(page)
        scroller.set_child(clamp)
        self.pages.add_titled(scroller, name, title)
        self.section_pages[name] = scroller

    def on_section_changed(self, stack, _param):
        child = stack.get_visible_child()
        if child is not None:
            self.section_title.set_subtitle(stack.get_page(child).get_title())
        if self.navigation.get_folded():
            self.navigation.set_reveal_flap(False)

    def build_tools(self):
        group = Adw.PreferencesGroup(title="Desktop tools")
        for title, subtitle, label, action in (
                ("Reapply colours", "Regenerate your theme from the current wallpaper", "Apply",
                 lambda *_: self.run(lambda: core.apply_theme() or True)),
                ("Restore original look", "Restore your original theme, terminal and wallpaper settings", "Restore", self.ask_restore),
                ("About trpStrata", "Application information and licence", "About", self.about)):
            row = Adw.ActionRow(title=title, subtitle=subtitle)
            button = Gtk.Button(label=label, valign=Gtk.Align.CENTER)
            button.connect("clicked", action)
            row.add_suffix(button)
            row.set_activatable_widget(button)
            group.add(row)
        return group

    def build_now(self):
        row = Gtk.Box(spacing=20)
        self.hero = Gtk.Picture(can_shrink=True, keep_aspect_ratio=True, width_request=320, height_request=180)
        self.hero.add_css_class("hero")
        self.hero.add_css_class("card")
        self.hero.set_overflow(Gtk.Overflow.HIDDEN)
        row.append(self.hero)

        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, valign=Gtk.Align.CENTER, hexpand=True)
        self.title = Gtk.Label(xalign=0, wrap=True, css_classes=["title-2"])
        self.subtitle = Gtk.Label(xalign=0, wrap=True, css_classes=["dim-label"])
        info.append(self.title)
        info.append(self.subtitle)
        self.palettes = Gtk.Grid(row_spacing=6, column_spacing=6, margin_top=6)

        buttons = Gtk.Box(spacing=8, margin_top=8)
        nxt = Gtk.Button(label="Next wallpaper", css_classes=["suggested-action", "pill"])
        nxt.connect("clicked", lambda _b: self.run(core.next_wallpaper, "Nothing else in this folder yet"))
        pick = Gtk.Button(label="Open a file…", css_classes=["pill"])
        pick.connect("clicked", self.choose_file)
        buttons.append(nxt)
        buttons.append(pick)
        info.append(buttons)
        row.append(info)
        self.first_focus = nxt
        return row

    def build_library(self):
        group = Adw.PreferencesGroup(title="Your wallpapers")
        change = Gtk.Button(label="Change folder…", css_classes=["flat"], valign=Gtk.Align.CENTER)
        change.connect("clicked", self.choose_folder)
        self.library_refresh = Gtk.Button(label="Refresh", css_classes=["flat"], valign=Gtk.Align.CENTER,
                                          tooltip_text="Rescan this folder for new or updated wallpapers")
        self.library_refresh.connect("clicked", lambda *_: self.load_library())
        controls = Gtk.Box(spacing=6)
        controls.append(self.library_refresh)
        controls.append(change)
        group.set_header_suffix(controls)
        self.library_group = group

        self.grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                                min_children_per_line=3, max_children_per_line=3,
                                row_spacing=12, column_spacing=12, margin_top=6)
        self.empty = Adw.StatusPage(icon_name="folder-pictures-symbolic", title="No wallpapers here yet",
                                    description="Put pictures or videos in this folder, choose another "
                                                "folder, or drop a file on this window.")
        self.empty.add_css_class("compact")
        group.add(self.grid)
        group.add(self.empty)
        return group

    def build_options(self):
        look = Adw.PreferencesGroup(title="Colours")
        mode_row = Adw.ActionRow(title="Light or dark",
                                 subtitle=f"Auto is light from {self.config['light_from']:02d}:00 "
                                          f"and dark from {self.config['dark_from']:02d}:00")
        self.mode_row = mode_row
        modes = Gtk.Box(css_classes=["linked"], valign=Gtk.Align.CENTER)
        first = None
        for mode, label in (("light", "Light"), ("dark", "Dark"), ("auto", "Auto")):
            button = Gtk.ToggleButton(label=label, group=first, active=self.config["mode"] == mode)
            button.connect("toggled", self.on_mode, mode)
            self.mode_buttons[mode] = button
            first = first or button
            modes.append(button)
        mode_row.add_suffix(modes)
        look.add(mode_row)
        variant_row = Adw.ComboRow(
            title="Colour character",
            subtitle="Choose subtle, balanced or vibrant wallpaper colours",
            model=Gtk.StringList.new(["Subtle", "Balanced", "Vibrant"]),
        )
        variant_row.set_selected(("subtle", "balanced", "vibrant").index(self.config["theme_variant"]))
        variant_row.connect("notify::selected", self.on_variant)
        self.variant_combo = variant_row
        look.add(variant_row)
        look.add(self.switch_row("See-through windows", "Let the wallpaper show behind app windows", "glass"))
        look.add(self.switch_row("Recolour the Terminal", "Adds a “trpStrata” profile to GNOME Terminal",
                                 "terminal"))

        widgets = Adw.PreferencesGroup(title="Desktop widgets",
                                       description="Each widget has its own switch. Arrange cards on the desktop or style them in widgets.css.")
        widgets.add(self.switch_row("Show desktop widgets", "Clock, notes, launchers, file search, quick links, volume, brightness and more", "widgets_enabled"))
        self.widget_style_combo = Adw.ComboRow(
            title="Widget style",
            subtitle="Choose the visual language for every desktop widget",
            model=Gtk.StringList.new([label for _name, label in styles.WIDGET_STYLES]),
        )
        self.widget_style_combo.set_selected(next(
            index for index, (name, _label) in enumerate(styles.WIDGET_STYLES)
            if name == self.config["widget_style"]
        ))
        self.widget_style_combo.connect("notify::selected", self.on_widget_style)
        widgets.add(self.widget_style_combo)
        widgets.add(self.switch_row("Arrange widgets", "Drag inside to move; drag any edge/corner to resize; scroll to scale text", "layout_edit"))
        widgets.add(self.switch_row("Snap to grid", "Align card positions and sizes, with gaps between cells", "layout_grid"))
        self.grid_spins = {}
        for key, title, lower, upper in (("layout_grid_size", "Grid cell size (px)", 8, 128),
                                         ("layout_grid_gap", "Grid spacing (px)", 0, 64)):
            row = Adw.ActionRow(title=title)
            spin = Gtk.SpinButton.new_with_range(lower, upper, 1)
            spin.set_value(self.config[key])
            spin.set_valign(Gtk.Align.CENTER)
            spin.connect("value-changed", lambda widget, key=key: self.save(**{key: widget.get_value_as_int()}))
            row.add_suffix(spin)
            self.grid_spins[key] = spin
            widgets.add(row)
        self.widget_rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        widgets.add(self.widget_rows)
        self.load_widget_rows()

        spotlight = Adw.PreferencesGroup(title="Spotlight search",
                                         description="Search installed apps, filenames, and folders from a global shortcut. Hidden folders are skipped.")
        spotlight.add(self.switch_row("Enable global search", "Press the shortcut to show or hide the search panel",
                                      "spotlight_enabled", recolour=False))
        from .spotlight_shortcut import input_shortcut_conflict
        shortcut_conflict = input_shortcut_conflict(self.config["spotlight_shortcut"])
        shortcut_row = Adw.ActionRow(title="Keyboard shortcut",
                                     subtitle=self.spotlight_shortcut_description(shortcut_conflict))
        self.spotlight_shortcut_row = shortcut_row
        self.spotlight_shortcut_entry = Gtk.Entry(text=self.config["spotlight_shortcut"],
                                                 valign=Gtk.Align.CENTER, width_chars=18)
        self.spotlight_shortcut_entry.set_placeholder_text("<Super>space")
        save_shortcut = Gtk.Button(label="Save", valign=Gtk.Align.CENTER)
        save_shortcut.connect("clicked", lambda *_: self.save_spotlight_shortcut())
        self.spotlight_shortcut_entry.connect("activate", lambda *_: self.save_spotlight_shortcut())
        shortcut_row.add_suffix(self.spotlight_shortcut_entry)
        shortcut_row.add_suffix(save_shortcut)
        spotlight.add(shortcut_row)
        folders_row = Adw.ActionRow(title="Indexed folders", subtitle="Your home folder is always included")
        add_folder = Gtk.Button(label="Add folder…", valign=Gtk.Align.CENTER)
        add_folder.connect("clicked", self.choose_spotlight_folder)
        folders_row.add_suffix(add_folder)
        spotlight.add(folders_row)
        self.spotlight_group = spotlight
        self.spotlight_folder_rows = []
        self.render_spotlight_folders()
        self.logtime_entries = {}
        for key, title in (("logtime_username", "Logtime username"), ("logtime_goal", "Logtime goal (hours)")):
            row = Adw.ActionRow(title=title)
            entry = Gtk.Entry(text=str(self.config[key]), valign=Gtk.Align.CENTER, width_chars=14)
            entry.connect("activate", lambda _entry: self.save_logtime())
            row.add_suffix(entry)
            self.logtime_entries[key] = entry
            widgets.add(row)
        row = Adw.ActionRow(title="Apply Logtime settings", subtitle="Each period starts on the 28th and ends on the following month's 27th")
        apply = Gtk.Button(label="Apply", valign=Gtk.Align.CENTER)
        apply.connect("clicked", lambda *_: self.save_logtime())
        row.add_suffix(apply)
        widgets.add(row)

        auto = Adw.PreferencesGroup(title="Change automatically",
                                    description="Picks a random wallpaper from your folder.")
        combo = Adw.ComboRow(title="New wallpaper")
        self.rotation_combo = combo
        self.update_rotation()
        combo.connect("notify::selected", self.on_rotation)
        auto.add(combo)

        screen = Adw.PreferencesGroup(title="Screen")
        screen.add(self.switch_row("Lock-screen wallpaper", "Show the wallpaper when the screen is locked", "lock_screen"))
        self.awake_row = Adw.ComboRow(title="Keep screen awake",
                                      model=Gtk.StringList.new([label for _m, label in AWAKE_CHOICES]))
        self.awake_row.connect("notify::selected", self.on_awake)
        screen.add(self.awake_row)
        method = Adw.ComboRow(title="Keep-awake method", model=Gtk.StringList.new(["GNOME + periodic mouse movement", "GNOME inhibitor only"]),
                             subtitle="Pointer moves to (0, 0) and back only while Keep screen awake is on")
        method.set_selected(0 if self.config["awake_method"] == "mouse" else 1)
        method.connect("notify::selected", lambda c, _p: self.save(awake_method="mouse" if c.get_selected() == 0 else "inhibit"))
        self.awake_method_combo = method
        screen.add(method)
        password = Adw.ActionRow(title="Lock-screen password", subtitle="Leave empty to disable the themed lock overlay")
        password_entry = Gtk.Entry(text=self.config["lock_password"], visibility=False, placeholder_text="Password",
                                   valign=Gtk.Align.CENTER, width_chars=18)
        password_entry.connect("activate", lambda entry: self.save(lock_password=entry.get_text()))
        password.add_suffix(password_entry)
        self.lock_password_entry = password_entry
        screen.add(password)
        lock_now = Gtk.Button(label="Lock now", css_classes=["pill"], valign=Gtk.Align.CENTER)
        lock_now.set_tooltip_text("Show the themed lock screen")
        lock_now.connect("clicked", lambda *_: self.lock_now())
        lock_row = Adw.ActionRow(title="Lock screen now", subtitle="Requires a non-empty lock-screen password")
        lock_row.add_suffix(lock_now)
        screen.add(lock_row)
        self.show_awake()
        GLib.timeout_add_seconds(30, self.show_awake)     # count down, and notice when it runs out
        return {"appearance": look, "widgets": (widgets, spotlight), "rotation": auto, "screen": screen}

    def save_spotlight_shortcut(self):
        try:
            self.save(spotlight_shortcut=self.spotlight_shortcut_entry.get_text())
            from .spotlight_shortcut import input_shortcut_conflict
            conflict = input_shortcut_conflict(self.config["spotlight_shortcut"])
            self.spotlight_shortcut_row.set_subtitle(self.spotlight_shortcut_description(conflict))
            title = ("Shortcut conflicts with GNOME input switching" if conflict else "Search shortcut saved")
            self.toasts.add_toast(Adw.Toast(title=title))
        except ValueError as error:
            self.toasts.add_toast(Adw.Toast(title=str(error)))

    @staticmethod
    def spotlight_shortcut_description(conflict):
        if conflict:
            return f"Also assigned to GNOME input switching ({conflict}); choose another. Use GTK syntax, for example Ctrl+Alt+F."
        return "Super+Space may be reserved by GNOME for input switching. Use GTK syntax, for example Ctrl+Alt+F."

    def render_spotlight_folders(self):
        for row in self.spotlight_folder_rows:
            self.spotlight_group.remove(row)
        self.spotlight_folder_rows = []
        for path in self.config["spotlight_folders"]:
            row = Adw.ActionRow(title=os.path.basename(path) or path, subtitle=path)
            remove = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER,
                                tooltip_text="Remove this indexed folder")
            remove.connect("clicked", lambda _button, folder=path: self.remove_spotlight_folder(folder))
            row.add_suffix(remove)
            self.spotlight_group.add(row)
            self.spotlight_folder_rows.append(row)

    def remove_spotlight_folder(self, folder):
        self.save(spotlight_folders=[path for path in self.config["spotlight_folders"] if path != folder])
        self.render_spotlight_folders()

    def choose_spotlight_folder(self, _button):
        dialog = Gtk.FileChooserNative(title="Add a search folder", transient_for=self,
                                       action=Gtk.FileChooserAction.SELECT_FOLDER)

        def response(d, result):
            if result == Gtk.ResponseType.ACCEPT:
                path = d.get_file().get_path()
                try:
                    self.save(spotlight_folders=[*self.config["spotlight_folders"], path])
                    self.render_spotlight_folders()
                except ValueError as error:
                    self.toasts.add_toast(Adw.Toast(title=str(error)))
            self.dialog = None
        dialog.connect("response", response)
        self.dialog = dialog
        dialog.show()

    def lock_now(self):
        if not self.config.get("lock_password"):
            self.toasts.add_toast(Adw.Toast(title="Set a lock-screen password first"))
            return
        import subprocess
        subprocess.Popen([os.path.realpath(os.path.join(os.path.dirname(__file__), "..", "trpstrata")), "lock"],
                         start_new_session=True)


    def on_awake(self, row, _param):
        if self.showing_awake:
            return
        duration = AWAKE_CHOICES[row.get_selected()][0]
        if duration == "custom":
            self.choose_awake_duration()
            return
        core.keep_awake(duration)
        self.show_awake()

    def choose_awake_duration(self):
        dialog = Gtk.Dialog(title="Custom keep-awake duration", transient_for=self, modal=True)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        apply = dialog.add_button("Keep awake", Gtk.ResponseType.ACCEPT)
        apply.add_css_class("suggested-action")
        content = dialog.get_content_area()
        content.set_spacing(12)
        for edge in ("top", "bottom", "start", "end"):
            getattr(content, f"set_margin_{edge}")(16)
        content.append(Gtk.Label(label="Choose how long to keep the screen awake.", xalign=0,
                                 wrap=True))

        duration = core.awake_minutes() or 60
        hours, minutes = divmod(duration, 60)
        fields = Gtk.Box(spacing=8, halign=Gtk.Align.START)
        hour_spin = Gtk.SpinButton.new_with_range(0, 999, 1)
        hour_spin.set_value(hours)
        hour_spin.set_numeric(True)
        minute_spin = Gtk.SpinButton.new_with_range(0, 59, 1)
        minute_spin.set_value(minutes)
        minute_spin.set_numeric(True)
        fields.append(Gtk.Label(label="Hours"))
        fields.append(hour_spin)
        fields.append(Gtk.Label(label="Minutes"))
        fields.append(minute_spin)
        content.append(fields)
        dialog.hour_spin, dialog.minute_spin = hour_spin, minute_spin

        def respond(_dialog, response):
            dialog.destroy()
            if response == Gtk.ResponseType.ACCEPT:
                total_minutes = hour_spin.get_value_as_int() * 60 + minute_spin.get_value_as_int()
                if total_minutes <= 0:
                    self.toasts.add_toast(Adw.Toast(title="Choose a duration greater than zero"))
                else:
                    core.keep_awake(total_minutes)
            self.show_awake()

        dialog.connect("response", respond)
        self.awake_duration_dialog = dialog
        dialog.present()
        return dialog

    def save_logtime(self):
        try:
            self.save(**{key: entry.get_text() for key, entry in self.logtime_entries.items()})
        except ValueError as error:
            self.toasts.add_toast(Adw.Toast(title=str(error)))

    def load_widget_rows(self):
        while child := self.widget_rows.get_first_child():
            self.widget_rows.remove(child)
        self.widget_toggles = {}
        self.note_edit_buttons = {}
        self.link_edit_buttons = {}
        try:
            placements = layout.load_layout()
        except (OSError, ValueError) as error:
            self.widget_rows.append(Adw.ActionRow(title="Cannot load widget layout", subtitle=str(error)))
            return
        for placement in placements:
            row = Adw.ActionRow(title=layout.widget_title(placement),
                                subtitle=layout.widget_geometry(placement))
            switch = Gtk.Switch(active=layout.widget_enabled(placement, self.config), valign=Gtk.Align.CENTER)
            switch.connect("notify::active", self.on_widget_toggle, placement.id)
            if placement.component == "Notes":
                edit = Gtk.Button(label="Edit", valign=Gtk.Align.CENTER)
                edit.set_tooltip_text("Edit this note's title and text")
                edit.connect("clicked", lambda _button, widget_id=placement.id: self.edit_note(widget_id))
                row.add_suffix(edit)
                self.note_edit_buttons[placement.id] = edit
            elif placement.component == "QuickLinks":
                edit = Gtk.Button(label="Edit", valign=Gtk.Align.CENTER)
                edit.set_tooltip_text("Add, rename or remove website links")
                edit.connect("clicked", lambda _button, widget_id=placement.id: self.edit_quick_links(widget_id))
                row.add_suffix(edit)
                self.link_edit_buttons[placement.id] = edit
            row.add_suffix(switch)
            row.set_activatable_widget(switch)
            self.widget_rows.append(row)
            self.widget_toggles[placement.id] = switch

    def edit_quick_links(self, widget_id):
        from .quick_links_editor import show_editor
        return show_editor(self, widget_id)

    def edit_note(self, widget_id):
        from .widgets.notes import DEFAULT_TITLE, DEFAULT_TEXT
        try:
            placement = next((item for item in layout.load_layout()
                              if item.id == widget_id and item.component == "Notes"), None)
            if placement is None:
                raise ValueError("This Notes widget is no longer in the layout")
        except (OSError, ValueError) as error:
            self.toasts.add_toast(Adw.Toast(title=str(error)))
            return None
        dialog = Gtk.Dialog(title="Edit note", transient_for=self, modal=True,
                            default_width=460, default_height=400)
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        save = dialog.add_button("Save", Gtk.ResponseType.ACCEPT)
        save.add_css_class("suggested-action")
        content = dialog.get_content_area()
        content.set_spacing(12)
        for edge in ("top", "bottom", "start", "end"):
            getattr(content, f"set_margin_{edge}")(16)
        title_label = Gtk.Label(label="Title", xalign=0)
        title_entry = Gtk.Entry(text=str(placement.props.get("title", DEFAULT_TITLE)))
        title_label.set_mnemonic_widget(title_entry)
        content.append(title_label)
        content.append(title_entry)
        text_label = Gtk.Label(label="Note", xalign=0)
        text_view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR,
                                 top_margin=10, bottom_margin=10, left_margin=10, right_margin=10)
        text_label.set_mnemonic_widget(text_view)
        buffer = text_view.get_buffer()
        buffer.set_text(str(placement.props.get("text", DEFAULT_TEXT)))
        scroll = Gtk.ScrolledWindow(vexpand=True, min_content_height=200, has_frame=True)
        scroll.set_child(text_view)
        content.append(text_label)
        content.append(scroll)
        error_label = Gtk.Label(wrap=True, xalign=0, visible=False)
        error_label.add_css_class("error")
        content.append(error_label)
        dialog.title_entry, dialog.text_buffer = title_entry, buffer

        def respond(_dialog, response):
            if response != Gtk.ResponseType.ACCEPT:
                dialog.destroy()
                return
            title = title_entry.get_text()
            text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
            dialog.set_response_sensitive(Gtk.ResponseType.ACCEPT, False)
            dialog.set_response_sensitive(Gtk.ResponseType.CANCEL, False)
            dialog.set_deletable(False)
            content.set_sensitive(False)

            def finish(future):
                try:
                    future.result()
                except Exception as error:
                    content.set_sensitive(True)
                    dialog.set_response_sensitive(Gtk.ResponseType.ACCEPT, True)
                    dialog.set_response_sensitive(Gtk.ResponseType.CANCEL, True)
                    dialog.set_deletable(True)
                    error_label.set_text(str(error))
                    error_label.set_visible(True)
                else:
                    dialog.destroy()
                    self.load_widget_rows()
                    self.toasts.add_toast(Adw.Toast(title="Note saved"))
                return False

            self.widget_pool.submit(layout.save_note, widget_id, title, text).add_done_callback(
                lambda future: GLib.idle_add(finish, future))

        dialog.connect("response", respond)
        dialog.present()
        return dialog

    def on_widget_toggle(self, switch, _param, widget_id):
        enabled = switch.get_active()
        def change():
            layout.set_enabled(widget_id, enabled)
            core.start_helper()
            return True
        def finish(future):
            try:
                future.result()
            except Exception as error:
                self.toasts.add_toast(Adw.Toast(title=str(error)))
            self.sync_from_disk()
            return False
        self.widget_pool.submit(change).add_done_callback(lambda future: GLib.idle_add(finish, future))

    def update_rotation(self):
        choices = list(ROTATIONS)
        hours = self.config["rotate_hours"]
        if hours not in [h for h, _label in choices]:
            choices.append((hours, f"Every {hours:g} hours"))
        self.rotation_hours = [h for h, _label in choices]
        self.rotation_combo.set_model(Gtk.StringList.new([label for _h, label in choices]))
        self.rotation_combo.set_selected(self.rotation_hours.index(hours))

    def on_rotation(self, row, _param):
        if not self.syncing_config and row.get_selected() < len(self.rotation_hours):
            self.save(rotate_hours=self.rotation_hours[row.get_selected()])

    def show_awake(self):
        """Show whether "keep awake" is on and until when; it ends at logout either way."""
        until = core.awake_until()
        self.showing_awake = True
        if until is None:
            self.awake_row.set_selected(0)
            self.awake_row.set_subtitle("The screen locks after you've been away for a while, as usual")
        elif until == core.FOREVER:
            self.awake_row.set_selected(next(i for i, (minutes, _label) in enumerate(AWAKE_CHOICES)
                                             if minutes == core.FOREVER))
            self.awake_row.set_subtitle("On until you turn it off or log out. Lock it yourself (Super+L) "
                                        "when you walk away")
        else:
            choices = [m for m, _l in AWAKE_CHOICES]
            minutes = core.awake_minutes()
            self.awake_row.set_selected(choices.index(minutes) if minutes in choices else choices.index("custom"))
            self.awake_row.set_subtitle(GLib.DateTime.new_from_unix_local(int(until)).format(
                "On until %H:%M. Lock it yourself (Super+L) when you walk away"))
        self.showing_awake = False
        return True

    def switch_row(self, title, subtitle, key, recolour=True):
        row = Adw.ActionRow(title=title, subtitle=subtitle)
        switch = Gtk.Switch(active=self.config[key], valign=Gtk.Align.CENTER)
        switch.connect("notify::active", lambda s, _p: self.save(recolour=recolour, **{key: s.get_active()}))
        self.switches[key] = switch
        row.add_suffix(switch)
        row.set_activatable_widget(switch)
        return row

    # --- showing state -------------------------------------------------------------------

    def on_file_change(self, _monitor, file, _other, _event):
        if file.get_basename() not in ("state.json", "config.json", "layout.json"):
            return
        if self.refresh_timer:
            GLib.source_remove(self.refresh_timer)
        self.refresh_timer = GLib.timeout_add(300, self.sync_from_disk)

    def sync_from_disk(self):
        self.refresh_timer = 0
        previous = self.config
        self.config = core.load_config()
        self.syncing_config = True
        try:
            for mode, button in self.mode_buttons.items():
                button.set_active(self.config["mode"] == mode)
            self.variant_combo.set_selected(("subtle", "balanced", "vibrant").index(self.config["theme_variant"]))
            self.widget_style_combo.set_selected(next(
                index for index, (name, _label) in enumerate(styles.WIDGET_STYLES)
                if name == self.config["widget_style"]
            ))
            for key, switch in self.switches.items():
                switch.set_active(self.config[key])
            for key, spin in self.grid_spins.items():
                spin.set_value(self.config[key])
            for key, entry in self.logtime_entries.items():
                if previous[key] != self.config[key]:
                    entry.set_text(str(self.config[key]))
            self.update_rotation()
            self.awake_method_combo.set_selected(0 if self.config["awake_method"] == "mouse" else 1)
            self.lock_password_entry.set_text(self.config["lock_password"])
            self.spotlight_shortcut_entry.set_text(self.config["spotlight_shortcut"])
            self.mode_row.set_subtitle(f"Auto is light from {self.config['light_from']:02d}:00 "
                                       f"and dark from {self.config['dark_from']:02d}:00")
        finally:
            self.syncing_config = False
        if previous["folder"] != self.config["folder"]:
            self.load_library()
        self.load_widget_rows()
        self.render_spotlight_folders()
        self.show_current()
        return False

    def show_current(self):
        state = core.load_state()
        path, still = state.get("wallpaper"), state.get("still")
        if path:
            self.title.set_label(os.path.splitext(os.path.basename(path))[0])
            mode = state.get("mode", core.effective_mode())
            self.subtitle.set_label(f"{'Video' if core.is_video(path) else 'Picture'} · {mode} colours")
        else:
            self.title.set_label("Pick a wallpaper")
            self.subtitle.set_label("Your desktop will be recoloured to match it.")
        if still and os.path.exists(still):
            self.pool.submit(self.load_hero, still)
        else:
            self.hero.set_paintable(None)

        child = self.palettes.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.palettes.remove(child)
            child = nxt
        for y, mode in enumerate(("light", "dark")):
            pal = state.get("palette", {}).get(mode)
            if not pal:
                continue
            self.palettes.attach(Gtk.Label(label=mode.title(), xalign=0, css_classes=["caption", "dim-label"],
                                           width_chars=5), 0, y, 1, 1)
            colours = [pal[k] for k in SWATCHES] + pal["ansi"][1:7]
            for x, colour in enumerate(colours):
                self.palettes.attach(swatch(colour), x + 1, y, 1, 1)

        palette = state.get("palette", {}).get("light") or state.get("palette", {}).get("dark")
        candidates = palette.get("swatches", []) if palette else []
        if candidates:
            row = 2
            self.palettes.attach(Gtk.Label(label="Accents", xalign=0,
                                           css_classes=["caption", "dim-label"], width_chars=5),
                                 0, row, 1, 1)
            selected = (self.config.get("accent_override") or "").upper()
            for x, colour in enumerate(candidates):
                button = accent_button(colour, self.choose_accent)
                if selected and colour.upper() == selected:
                    button.add_css_class("suggested-action")
                self.palettes.attach(button, x + 1, row, 1, 1)

        current = os.path.realpath(path) if path else None
        for p, button in self.thumbs.items():
            (button.add_css_class if os.path.realpath(p) == current else button.remove_css_class)("current")
        return False

    def load_hero(self, still):
        try:
            pb = cover(still, 768, 432)
        except GLib.Error:
            return
        GLib.idle_add(lambda: self.hero.set_paintable(Gdk.Texture.new_for_pixbuf(pb)) and False)

    def load_library(self):
        self.config = core.load_config()
        folder = self.config["folder"]
        self.library_group.set_description("Built-in wallpapers" if os.path.realpath(folder) == os.path.realpath(core.BUILT_IN)
                                           else folder.replace(core.HOME, "~", 1))
        while child := self.grid.get_first_child():
            self.grid.remove(child)
        self.thumbs.clear()
        files = core.wallpapers(folder)
        self.empty.set_visible(not files)
        self.grid.set_visible(bool(files))
        for path in files:
            picture = Gtk.Picture(can_shrink=True, keep_aspect_ratio=True,
                                  width_request=THUMB_W // 2, height_request=THUMB_H // 2)
            overlay = Gtk.Overlay(child=picture)
            if core.is_video(path):
                overlay.add_overlay(Gtk.Label(label="VIDEO", css_classes=["badge"],
                                              halign=Gtk.Align.START, valign=Gtk.Align.END))
            button = Gtk.Button(child=overlay, tooltip_text=os.path.basename(path), css_classes=["thumb", "flat"],
                                halign=Gtk.Align.CENTER)
            button.set_overflow(Gtk.Overflow.HIDDEN)
            button.connect("clicked", lambda _b, p=path: self.use(p))
            self.grid.append(button)
            self.thumbs[path] = button
            self.pool.submit(self.load_thumb, path, picture)
        self.show_current()

    def load_thumb(self, path, picture):
        try:
            pb = thumbnail(path)
        except (GLib.Error, OSError):
            pb = None
        if pb is not None:
            GLib.idle_add(lambda: picture.set_paintable(Gdk.Texture.new_for_pixbuf(pb)) and False)

    # --- actions -------------------------------------------------------------------------

    def run(self, job, nothing_message=None):
        """Run a change off the main thread so the window stays responsive."""
        if self.busy:
            return
        self.busy = True
        self.spinner.start()

        def work():
            try:
                result, error = job(), None
            except Exception as e:      # shown to the user, not swallowed
                result, error = None, str(e)
            GLib.idle_add(done, result, error)

        def done(result, error):
            self.busy = False
            self.spinner.stop()
            self.show_current()
            if error:
                self.toasts.add_toast(Adw.Toast(title=error))
            elif isinstance(result, dict) and result.get("native_wallpaper_pending_login"):
                dialog = Gtk.MessageDialog(
                    transient_for=self, modal=True,
                    message_type=Gtk.MessageType.INFO, buttons=Gtk.ButtonsType.OK,
                    text="Wallpaper saved — log out and back in once",
                    secondary_text=("GNOME Shell needs to load your personal wallpaper profile. "
                                    "Save your work, then log out and log back in normally. "
                                    "After that, selecting pictures in this app will change "
                                    "the desktop immediately."),
                )
                dialog.connect("response", lambda window, _response: window.destroy())
                dialog.present()
            elif result is None and nothing_message:
                self.toasts.add_toast(Adw.Toast(title=nothing_message))
            return False

        threading.Thread(target=work, daemon=True).start()

    def use(self, path):
        if path:
            self.run(lambda: core.set_wallpaper(path) or True)

    def save(self, recolour=False, **changes):
        if self.syncing_config:
            return
        self.config = core.save_config(**changes)
        if recolour:
            self.run(lambda: core.apply_theme() or True)

    def on_widget_style(self, row, _property):
        index = row.get_selected()
        if 0 <= index < len(styles.WIDGET_STYLES):
            self.save(widget_style=styles.WIDGET_STYLES[index][0])

    def on_variant(self, row, _property):
        index = row.get_selected()
        variants = ("subtle", "balanced", "vibrant")
        if 0 <= index < len(variants) and self.config["theme_variant"] != variants[index]:
            self.save(recolour=True, theme_variant=variants[index])

    def choose_accent(self, colour):
        value = colour.upper() if colour else ""
        if self.config.get("accent_override", "").upper() == value:
            return
        self.save(recolour=True, accent_override=value)

    def on_mode(self, button, mode):
        if button.get_active() and self.config["mode"] != mode:
            self.save(recolour=True, mode=mode)

    def choose_file(self, _button):
        dialog = Gtk.FileChooserNative(title="Choose a wallpaper", transient_for=self, action=Gtk.FileChooserAction.OPEN)
        media = Gtk.FileFilter(name="Pictures and videos")
        for ext in core.IMAGE_EXT + core.VIDEO_EXT:
            media.add_suffix(ext.lstrip("."))
        dialog.add_filter(media)
        dialog.set_current_folder(Gio.File.new_for_path(self.config["folder"]))

        def response(d, r):
            if r == Gtk.ResponseType.ACCEPT:
                self.use(d.get_file().get_path())
            self.dialog = None
        dialog.connect("response", response)
        self.dialog = dialog          # native dialogs must be kept alive while open
        dialog.show()

    def choose_folder(self, _button):
        dialog = Gtk.FileChooserNative(title="Choose your wallpaper folder", transient_for=self,
                                       action=Gtk.FileChooserAction.SELECT_FOLDER)
        if os.path.isdir(self.config["folder"]):
            dialog.set_current_folder(Gio.File.new_for_path(self.config["folder"]))

        def response(d, r):
            if r == Gtk.ResponseType.ACCEPT:
                self.save(folder=d.get_file().get_path())
                self.load_library()
            self.dialog = None
        dialog.connect("response", response)
        self.dialog = dialog
        dialog.show()

    def ask_restore(self, *_):
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, message_type=Gtk.MessageType.QUESTION,
                                   text="Restore your original look?",
                                   secondary_text="Your colours, theme, terminal and lock screen go back to "
                                                  "how they were, and the wallpaper is removed. Your pictures "
                                                  "stay where they are.")
        dialog.add_button("Cancel", Gtk.ResponseType.CANCEL)
        restore = dialog.add_button("Restore", Gtk.ResponseType.ACCEPT)
        restore.add_css_class("destructive-action")

        def response(d, r):
            d.destroy()
            if r == Gtk.ResponseType.ACCEPT:
                self.run(lambda: core.restore() or True)
                self.toasts.add_toast(Adw.Toast(title="Original look restored"))
        dialog.connect("response", response)
        dialog.present()

    def about(self, *_):
        Gtk.AboutDialog(transient_for=self, modal=True, program_name="trpStrata", logo_icon_name=APP_ID,
                        comments="Change your wallpaper and recolour your desktop to match it.",
                        version="1.0", license_type=Gtk.License.MIT_X11).present()


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS
                         if hasattr(Gio.ApplicationFlags, "DEFAULT_FLAGS") else Gio.ApplicationFlags.FLAGS_NONE)

    def do_startup(self):
        Adw.Application.do_startup(self)
        styles.ensure_user_styles()
        provider = Gtk.CssProvider()
        provider.load_from_data((styles.DIRECTORY / "colors.css").read_text().encode()
                                + (styles.DIRECTORY / "app.css").read_bytes())
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        # GTK reads gtk.css only at start-up; reload it (and the colours it imports) whenever they change,
        # just above GTK's own copy, so this window recolours with the desktop instead of on restart
        self.user_css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), self.user_css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
        self.custom_css = None
        self.css_timer = 0
        self.css_monitor = Gio.File.new_for_path(core.CONFIG_DIR).monitor_directory(Gio.FileMonitorFlags.NONE, None)
        self.css_monitor.connect("changed", self.on_css_change)
        self.reload_user_css()
        core.start_helper()

    def reload_user_css(self):
        self.css_timer = 0
        gtk_css = os.path.join(core.HOME, ".config", "gtk-4.0", "gtk.css")
        try:
            self.user_css.load_from_data(b"")
            if os.path.exists(gtk_css):
                self.user_css.load_from_path(gtk_css)
            provider = Gtk.CssProvider()
            if os.path.exists(core.APP_CSS):
                provider.load_from_path(core.APP_CSS)
            display = Gdk.Display.get_default()
            Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_USER + 2)
            if self.custom_css:
                Gtk.StyleContext.remove_provider_for_display(display, self.custom_css)
            self.custom_css = provider
        except GLib.Error as error:
            logging.getLogger(__name__).warning("Cannot reload app CSS: %s", error)
        return False

    def on_css_change(self, _monitor, file, _other, _event):
        if file.get_basename() not in ("theme.css", "app.css"):
            return
        if self.css_timer:
            GLib.source_remove(self.css_timer)
        self.css_timer = GLib.timeout_add(150, self.reload_user_css)

    def do_activate(self):
        (self.get_active_window() or Window(self)).present()


def main():
    # so GNOME matches the window to its launcher (name and icon in the top bar), not "python3"
    GLib.set_prgname(APP_ID)
    GLib.set_application_name("trpStrata")
    return App().run(None)
