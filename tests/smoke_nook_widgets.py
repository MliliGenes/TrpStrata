"""Render every built-in with the Nook theme in native GTK."""
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trp_strata import widget_fonts
from trp_strata.components import Column
from trp_strata.gtk_renderer import Renderer
from trp_strata.widget_utilities import END, START, stylesheet
from trp_strata.widget_views import build_view
from gi.repository import Gdk, Gtk, GLib


def segments(count, filled):
    return [{"id": index, "filled": index < filled} for index in range(count)]


STATE = {
    "visible": True, "time": "14:32", "date": "SATURDAY 29 NOVEMBER", "show_date": True,
    "month": "NOVEMBER 2026", "day": "29",
    "cells": [
        {"id": index, "text": text, "weekday": True, "empty": False, "today": False}
        for index, text in enumerate(("M", "T", "W", "T", "F", "S", "S"))
    ] + [
        {"id": 7, "text": "", "weekday": False, "empty": True, "today": False},
        {"id": 8, "text": "29", "weekday": False, "empty": False, "today": True},
        {"id": 9, "text": "30", "weekday": False, "empty": False, "today": False},
    ],
    "metrics": [{"id": name, "text": "50%", "value": .5, "available": True, "waiting": False,
                 "segments": segments(12, 6)} for name in ("CPU", "MEMORY", "DISK")],
    "login": "EXAMPLE", "hours": "12", "fraction": .5, "percent": "50%",
    "period": "NOV 01 – NOV 29, 2026", "refresh_label": "REFRESH", "can_refresh": True,
    "segments": segments(16, 8), "status": "Goal · 180 hours", "enabled": True,
    "title": "EXAMPLE", "text": "Pixel style notes stay readable in a mono body face.",
    "level": "50%", "value": 50, "label": "Volume", "available": True,
    "mute_label": "MUTE", "show_mute": True, "error": "", "show_error": False,
    "show_hint": False, "show_status": False, "query": "", "show_pages": True,
    "can_previous": True, "can_next": True, "page": "1 / 2",
    "apps": [{"id": "example-app", "name": "Example", "icon": "application-x-executable", "tooltip": "Example app"}],
    "results": [{"id": "/tmp/example.txt", "name": "example.txt", "icon": "text-x-generic", "directory": "/tmp"}],
    "links": [{"id": "docs", "label": "Docs", "url": "https://example.com", "icon": "web-browser"}],
    "artwork": None, "artist": "Example artist", "show_artist": True,
    "album": "Example album", "show_album": True,
    "controls": [
        {"id": "Previous", "icon": "backward-step", "label": "PREVIOUS", "enabled": True, "primary": False},
        {"id": "PlayPause", "icon": "play", "label": "PLAY", "enabled": True, "primary": True},
        {"id": "Next", "icon": "forward-step", "label": "NEXT", "enabled": True, "primary": False},
    ],
    "hint": "No matching applications.", "show_hint": True,
    "bars": [0.04, 0.12, 0.3, 0.7, 0.42, 0.16, 0.08, 0.25, 0.6, 0.9, 0.4, 0.12,
             0.08, 0.2, 0.45, 0.72, 0.3, 0.11, 0.18, 0.5, 0.8, 0.35, 0.14, 0.05],
}


def settle(window):
    while GLib.MainContext.default().pending():
        GLib.MainContext.default().iteration(False)
    window.check_resize()


def classes(value):
    if isinstance(value, str):
        return value.split()
    if isinstance(value, list):
        return [name for item in value for name in classes(item)]
    if isinstance(value, dict):
        return [name for names in value for name in names.split()]
    return []


def mounted_classes(node):
    found = set(classes(node.element.props.get("class_name", "")))
    for child in node.children:
        found.update(mounted_classes(child))
    return found


def count_class(node, name):
    count = int(name in classes(node.element.props.get("class_name", "")))
    return count + sum(count_class(child, name) for child in node.children)


def main():
    if not Gtk.init_check()[0]:
        raise SystemExit("A GTK display is required")
    widget_fonts.register()
    source = Path(__file__).resolve().parents[1] / "trp_strata/styles/widgets.css"
    css = source.read_text()
    base = css.split(START, 1)[0]
    assert not re.search(r"blur\s*\(|gradient\s*\(", base, re.I)
    radii = re.findall(r"border-radius:\s*([^;]+)", base)
    assert all(re.fullmatch(r"0(?:px|em)?", radius.strip()) for radius in radii), radii
    assert "4px 4px 0 0 @nook_shadow" in base
    assert "@define-color nook_card @card_bg_color" in base
    assert "@define-color nook_primary @accent_bg_color" in base
    assert "@define-color nook_primary_foreground @accent_fg_color" in base
    assert "@define-color nook_muted_foreground @muted_fg_color" in base
    assert "@define-color nook_border @headerbar_border_color" in base

    ws_names = set(re.findall(r"@(ws_[a-z_]+)", css))
    palette = {name: "#777777" for name in ws_names}
    palette.update(ws_paper="#101020", ws_paper2="#202040", ws_sheet="#303060",
                   ws_ink="#F0F0FF", ws_muted="#A0A0C0", ws_accent="#CC6633",
                   ws_on_accent="#201008", ws_shadow="#000000", ws_ansi_red="#AA3333")
    ws_tokens = "".join(f"@define-color {name} {value};\n" for name, value in sorted(palette.items()))
    roles = {
        "accent_color": "#CC6633", "accent_bg_color": "#CC6633", "accent_fg_color": "#201008",
        "destructive_color": "#AA3333", "destructive_bg_color": "#AA3333", "destructive_fg_color": "#FFFFFF",
        "success_color": "#2F7B4C", "success_bg_color": "#5BAE72", "success_fg_color": "#111111",
        "warning_color": "#805000", "warning_bg_color": "#F2C879", "warning_fg_color": "#111111",
        "error_color": "#AA3333", "error_bg_color": "#AA3333", "error_fg_color": "#FFFFFF",
        "window_bg_color": "#101020", "window_fg_color": "#F0F0FF",
        "view_bg_color": "#202040", "view_fg_color": "#F0F0FF",
        "headerbar_bg_color": "#202040", "headerbar_fg_color": "#F0F0FF",
        "headerbar_border_color": "#A0A0C0", "card_bg_color": "#303060", "card_fg_color": "#F0F0FF",
        "popover_bg_color": "#303060", "popover_fg_color": "#F0F0FF",
        "dialog_bg_color": "#303060", "dialog_fg_color": "#F0F0FF",
        "sidebar_bg_color": "#202040", "sidebar_fg_color": "#F0F0FF",
        "shade_color": "#000000", "scrollbar_outline_color": "#A0A0C0",
        "muted_fg_color": "#A0A0C0", "hover_bg_color": "#202040",
    }
    role_tokens = "".join(f"@define-color {name} {value};\n" for name, value in roles.items())
    screen = Gdk.Screen.get_default()
    theme = Gtk.CssProvider()
    theme.load_from_data((ws_tokens + role_tokens + css + widget_fonts.css()).encode())
    utilities = Gtk.CssProvider()
    utilities.load_from_data((stylesheet() + widget_fonts.utility_css()).encode())
    Gtk.StyleContext.add_provider_for_screen(screen, theme, Gtk.STYLE_PROVIDER_PRIORITY_USER + 2)
    Gtk.StyleContext.add_provider_for_screen(screen, utilities, Gtk.STYLE_PROVIDER_PRIORITY_USER + 3)
    window = Gtk.OffscreenWindow()
    window.set_name("ws-desktop-widgets")
    packages = sorted((source.parent.parent / "widget_packages").glob("*/view.json"))
    assert len(packages) == 13
    rendered = []
    try:
        for path in packages:
            document = json.loads(path.read_text())
            view = document["view"]
            view_classes = classes(view.get("class_name", ""))
            assert any(name.startswith("nook-") for name in view_classes), path.parent.name
            assert not any(name.startswith(("rounded-", "shadow-", "bg-", "text-accent"))
                           for name in view_classes), (path.parent.name, view_classes)
            if path.parent.name == "launcher":
                dock = view["children"][1]
                assert dock["type"] == "Row" and "nook-dock-row" in dock["class_name"].split()
                apps = dock["children"][0]
                app_button = apps["template"]
                assert app_button["type"] == "Button" and app_button["show_label"] is False
                assert app_button["icon_position"] == "top" and "tooltip" in app_button
                assert app_button["events"]["click"]["handler"] == "launch"
                assert any(child.get("type") == "Search" for child in dock["children"])
            context = SimpleNamespace(state=STATE, props={}, instance=None, engine=None)
            tree = build_view(view, context)
            renderer = Renderer()
            root = renderer.render(Column(tree, class_name="desktop-widget"))
            window.add(root)
            window.show_all()
            settle(window)
            assert root.get_style_context().has_class("desktop-widget"), path.parent.name
            background = root.get_style_context().get_background_color(Gtk.StateFlags.NORMAL)
            assert (round(background.red * 255), round(background.green * 255),
                    round(background.blue * 255), round(background.alpha * 255)) == (48, 48, 96, 255), (
                        path.parent.name, background)
            assert root.get_style_context().get_border(Gtk.StateFlags.NORMAL).top == 2
            if path.parent.name == "launcher":
                app_button = renderer.find("example-app")
                assert app_button is not None
                assert not app_button.get_child().label.get_visible()
                assert app_button.get_child().image.size == 48
                assert app_button.get_tooltip_text() == "Example app"
                assert app_button.get_accessible().get_name() == app_button.get_tooltip_text()
                button_size = app_button.get_allocation()
                image = app_button.get_child().image
                image_x, image_y = image.translate_coordinates(app_button, 0, 0)
                image_size = image.get_allocation()
                assert abs(button_size.width - button_size.height) <= 1
                assert abs(image_x + image_size.width / 2 - button_size.width / 2) <= 1
                assert abs(image_y + image_size.height / 2 - button_size.height / 2) <= 1
            if path.parent.name == "system":
                assert count_class(renderer.root, "nook-segment") == 36
            if path.parent.name == "logtime":
                assert count_class(renderer.root, "nook-segment") == 16
            if path.parent.name == "visualizer":
                spectrum = renderer.find("spectrum")
                assert isinstance(spectrum, Gtk.DrawingArea)
                request = spectrum.get_size_request()
                assert request[0] >= 240
                assert request[1] >= 88
            if path.parent.name == "clock":
                family = renderer.find("time").get_style_context().get_font(Gtk.StateFlags.NORMAL).get_family()
                assert "Pixelify Sans" in family, family
            rendered.append(path.parent.name)
            window.remove(root)
            renderer.close()
    finally:
        window.destroy()
        Gtk.StyleContext.remove_provider_for_screen(screen, theme)
        Gtk.StyleContext.remove_provider_for_screen(screen, utilities)
    print(f"Nook GTK render: all {len(packages)} built-ins have opaque square cards and Nook styling")


if __name__ == "__main__":
    main()
