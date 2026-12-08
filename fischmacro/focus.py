"""Is Roblox the focused window? So the macro never types into other apps.

Uses X11's _NET_ACTIVE_WINDOW, which covers X11 sessions and XWayland windows on Wayland.
Answers None when it can't tell (no X display, or a native Wayland window has focus), and the
macro then carries on as before.
"""
from __future__ import annotations

GAME_CLASSES = ("sober", "roblox", "vinegar")


class FocusWatch:
    def __init__(self):
        from Xlib import X, display  # python-xlib

        self._X = X
        self._d = display.Display()
        self._root = self._d.screen().root
        self._active = self._d.intern_atom("_NET_ACTIVE_WINDOW")

    def game_focused(self) -> bool | None:
        try:
            prop = self._root.get_full_property(self._active, self._X.AnyPropertyType)
            if not prop or not prop.value or not prop.value[0]:
                return None
            win = self._d.create_resource_object("window", prop.value[0])
            cls = win.get_wm_class()
            name = win.get_wm_name() or ""
        except Exception:
            return None
        text = " ".join([*(cls or ()), str(name)]).lower()
        if not text.strip():
            return None
        return any(g in text for g in GAME_CLASSES)

    def close(self):
        try:
            self._d.close()
        except Exception:
            pass


def open_focus_watch():
    try:
        return FocusWatch()
    except Exception:
        return None
