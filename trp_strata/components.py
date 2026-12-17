"""Small declarative widget vocabulary. Components are ordinary Python functions.

This module has no GTK dependency: component trees can be composed and tested headlessly.
"""
from dataclasses import dataclass, field, replace
from functools import wraps
from contextlib import contextmanager
from contextvars import ContextVar
import math

_models = ContextVar("widget_models", default=None)


@contextmanager
def component_scope(models):
    """Give one layout instance its own persistent models during rendering."""
    token = _models.set(models)
    try:
        yield
    finally:
        _models.reset(token)


def use_model(factory, key="model"):
    """Keep a model across renders; the runtime calls close() when it unmounts."""
    models = _models.get()
    if models is None:
        raise RuntimeError("use_model requires a desktop component scope")
    if key not in models:
        models[key] = factory()
    return models[key]


def close_models(models):
    for model in models.values():
        close = getattr(model, "close", None)
        if close is not None:
            close()
    models.clear()


@dataclass(frozen=True)
class Element:
    kind: object
    props: dict = field(default_factory=dict)
    children: tuple = ()
    key: object = None
    identity: tuple = ()


def component(function):
    """Defer a function component until rendering, passing its keyword props."""
    @wraps(function)
    def element(*, key=None, **props):
        return Element(function, props, key=key)
    return element


def _children(values):
    for value in values:
        if value is None or value is False:
            continue
        if isinstance(value, (tuple, list)):
            yield from _children(value)
        elif isinstance(value, Element):
            yield value
        else:
            raise TypeError("Children must be components, Text/Row/Column/Progress elements, or None.")


def _props(class_name, visible, expand, align):
    if not isinstance(class_name, str):
        raise TypeError("class_name must be a space-separated string of CSS classes")
    if type(visible) is not bool or type(expand) is not bool:
        raise TypeError("visible and expand must be booleans")
    if align not in ("fill", "start", "center", "end"):
        raise ValueError("align must be fill, start, center or end")
    return dict(class_name=class_name, visible=visible, expand=expand, align=align)


def _box(kind, children, spacing, class_name, visible, expand, align, key):
    if type(spacing) is not int or spacing < 0:
        raise ValueError("spacing must be a nonnegative integer")
    props = _props(class_name, visible, expand, align)
    props["spacing"] = spacing
    return Element(kind, props, tuple(_children(children)), key)


def Column(*children, spacing=0, homogeneous=False, class_name="", visible=True, expand=False, align="fill", key=None):
    if type(homogeneous) is not bool:
        raise TypeError("homogeneous must be a boolean")
    element = _box("column", children, spacing, class_name, visible, expand, align, key)
    return replace(element, props={**element.props, "homogeneous": homogeneous})


def Row(*children, spacing=0, homogeneous=False, class_name="", visible=True, expand=False, align="fill", key=None):
    if type(homogeneous) is not bool:
        raise TypeError("homogeneous must be a boolean")
    element = _box("row", children, spacing, class_name, visible, expand, align, key)
    return replace(element, props={**element.props, "homogeneous": homogeneous})


def Text(text="", *, class_name="", visible=True, expand=False, align="center", wrap=False, max_width_chars=-1, key=None):
    props = _props(class_name, visible, expand, align)
    props["text"] = str(text)
    if type(wrap) is not bool or type(max_width_chars) is not int or max_width_chars < -1:
        raise ValueError("wrap must be a boolean and max_width_chars must be -1 or a nonnegative integer")
    props.update(wrap=wrap, max_width_chars=max_width_chars)
    return Element("text", props, key=key)


def Progress(value=0, *, text=None, class_name="", visible=True, expand=False, align="fill", key=None):
    value = float(value)
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("Progress value must be between 0 and 1")
    props = _props(class_name, visible, expand, align)
    props.update(value=value, text=None if text is None else str(text))
    return Element("progress", props, key=key)


def Button(text, *, on_click, sensitive=True, tooltip="", icon=None, system_icon=None, icon_position="left", show_label=True, class_name="", visible=True, expand=False, align="fill", key=None):
    if not callable(on_click) or type(sensitive) is not bool:
        raise TypeError("Button needs an on_click callback and boolean sensitive")
    props = _props(class_name, visible, expand, align)
    if icon is not None:
        from .icons import validate_icon
        validate_icon(icon)
    if system_icon is not None and (not isinstance(system_icon, str) or not system_icon.strip()):
        raise ValueError("system_icon must be a nonempty serialized Gio icon")
    if icon is not None and system_icon is not None:
        raise ValueError("Choose either icon or system_icon")
    if icon_position not in ("left", "top"):
        raise ValueError("icon_position must be left or top")
    if type(show_label) is not bool:
        raise TypeError("show_label must be boolean")
    if not show_label and icon is None and system_icon is None:
        raise ValueError("An icon is required when show_label is false")
    props.update(text=str(text), on_click=on_click, sensitive=sensitive, tooltip=str(tooltip), icon=icon,
                 system_icon=system_icon, icon_position=icon_position, show_label=show_label)
    return Element("button", props, key=key)


def Icon(name, *, label="", class_name="", visible=True, expand=False, align="center", key=None):
    from .icons import validate_icon
    props = _props(class_name, visible, expand, align)
    props.update(name=validate_icon(name), label=str(label))
    return Element("icon", props, key=key)


def IconButton(name, *, label, on_click, **props):
    """An icon-only button with a required readable tooltip and accessible name."""
    if not isinstance(label, str) or not label.strip():
        raise ValueError("IconButton needs a nonempty accessible label")
    return Button(label, icon=name, tooltip=label, on_click=on_click, **props)


def Search(text="", *, on_change, on_submit=None, placeholder="Search…", class_name="", visible=True, expand=False, align="fill", key=None):
    if not callable(on_change) or (on_submit is not None and not callable(on_submit)):
        raise TypeError("Search needs an on_change callback and an optional on_submit callback")
    props = _props(class_name, visible, expand, align)
    props.update(text=str(text), on_change=on_change, on_submit=on_submit, placeholder=str(placeholder))
    return Element("search", props, key=key)


def Slider(value=0, *, on_change, label, sensitive=True, class_name="", visible=True, expand=False, align="fill", key=None):
    value = float(value)
    if not math.isfinite(value) or not 0 <= value <= 100:
        raise ValueError("Slider value must be between 0 and 100")
    if not callable(on_change) or type(sensitive) is not bool or not isinstance(label, str) or not label.strip():
        raise ValueError("Slider needs an on_change callback, a label and boolean sensitive")
    props = _props(class_name, visible, expand, align)
    props.update(value=value, on_change=on_change, label=label, sensitive=sensitive)
    return Element("slider", props, key=key)


def Image(data=None, *, class_name="", visible=True, expand=False, align="center", key=None):
    """Encoded image bytes; loading belongs in a scoped background model."""
    if data is not None and not isinstance(data, bytes):
        raise TypeError("Image data must be bytes or None")
    props = _props(class_name, visible, expand, align)
    props["data"] = data
    return Element("image", props, key=key)


def Spectrum(values, *, class_name="", visible=True, expand=True, align="fill", key=None):
    """A compact, theme-coloured audio spectrum rendered by the native host."""
    if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= 64:
        raise ValueError("Spectrum needs between 1 and 64 bar values")
    values = tuple(float(value) for value in values)
    if any(not math.isfinite(value) or not 0 <= value <= 1 for value in values):
        raise ValueError("Spectrum bar values must be finite numbers between 0 and 1")
    props = _props(class_name, visible, expand, align)
    props["values"] = values
    return Element("spectrum", props, key=key)


def Ring(value, *children, class_name="", visible=True, expand=False, align="center", key=None):
    """A 270-degree progress arc surrounding ordinary component children."""
    props = Progress(value, class_name=class_name, visible=visible, expand=expand, align=align).props
    return Element("ring", props, tuple(_children(children)), key)


def Grid(*children, columns=("1fr",), rows=("auto",), spacing=0, class_name="", visible=True, expand=False, align="fill", key=None):
    from .widget_styles import tracks
    element = _box("grid", children, spacing, class_name, visible, expand, align, key)
    return replace(element, props={**element.props, "columns": tracks(columns), "rows": tracks(rows)})


def _styled(factory):
    @wraps(factory)
    def build(*args, style=None, **kwargs):
        from .widget_utilities import resolve_style
        element = factory(*args, **kwargs)
        return replace(element, props={**element.props, "style": resolve_style(element.props["class_name"], style)})
    return build


# All primitive components share the same structured style contract.
Column, Row, Text, Progress, Button, Icon, Search, Slider, Image, Ring, Grid = (
    _styled(factory) for factory in (Column, Row, Text, Progress, Button, Icon, Search, Slider, Image, Ring, Grid))
Spectrum = _styled(Spectrum)
Box = Column


def resolve(element, _depth=0):
    """Evaluate function components and validate the whole tree before touching GTK."""
    if _depth > 64:
        raise ValueError("Component tree is too deep; check for a component rendering itself.")
    if element is None:
        return Column(visible=False)
    if not isinstance(element, Element):
        raise TypeError("A component must return an element or None")
    if element.key is not None and type(element.key) not in (str, int):
        raise TypeError("Element keys must be strings or integers")
    if callable(element.kind):
        result = resolve(element.kind(**element.props), _depth + 1)
        return replace(result, key=element.key if element.key is not None else result.key,
                       identity=(element.kind, *result.identity))
    if element.kind not in ("column", "row", "grid", "text", "progress", "button", "ring", "image", "icon", "search", "slider", "spectrum"):
        raise ValueError(f"Unknown element: {element.kind}")
    children = tuple(resolve(child, _depth + 1) for child in element.children)
    keys = [child.key for child in children if child.key is not None]
    if len(keys) != len(set(keys)):
        raise ValueError("Sibling components must have unique keys")
    if element.kind == "grid":
        from .widget_styles import grid_positions
        grid_positions(children, len(element.props.get("style", {}).get("columns", element.props["columns"])))
    return replace(element, children=children)
