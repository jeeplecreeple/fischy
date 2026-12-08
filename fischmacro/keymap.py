"""Physical key names -> Linux evdev key codes.

Keys are named by *physical position* (evdev style), so the same name works
for the uinput backend and the X11 backend (X keycode = evdev code + 8).

Note for UK/ISO keyboards: the key left of Enter (labelled "#  ~") is BACKSLASH,
and the key left of Z (labelled "\\ |") is 102ND.  "HASH" is accepted as an
alias for BACKSLASH.
"""

EVDEV_CODES = {
    "ESC": 1, "1": 2, "2": 3, "3": 4, "4": 5, "5": 6, "6": 7, "7": 8, "8": 9,
    "9": 10, "0": 11, "MINUS": 12, "EQUAL": 13, "BACKSPACE": 14, "TAB": 15,
    "Q": 16, "W": 17, "E": 18, "R": 19, "T": 20, "Y": 21, "U": 22, "I": 23,
    "O": 24, "P": 25, "LEFTBRACE": 26, "RIGHTBRACE": 27, "ENTER": 28,
    "LEFTCTRL": 29, "A": 30, "S": 31, "D": 32, "F": 33, "G": 34, "H": 35,
    "J": 36, "K": 37, "L": 38, "SEMICOLON": 39, "APOSTROPHE": 40, "GRAVE": 41,
    "LEFTSHIFT": 42, "BACKSLASH": 43, "Z": 44, "X": 45, "C": 46, "V": 47,
    "B": 48, "N": 49, "M": 50, "COMMA": 51, "DOT": 52, "SLASH": 53,
    "RIGHTSHIFT": 54, "KPASTERISK": 55, "LEFTALT": 56, "SPACE": 57,
    "CAPSLOCK": 58, "F1": 59, "F2": 60, "F3": 61, "F4": 62, "F5": 63,
    "F6": 64, "F7": 65, "F8": 66, "F9": 67, "F10": 68, "NUMLOCK": 69,
    "SCROLLLOCK": 70, "102ND": 86, "F11": 87, "F12": 88, "KPENTER": 96,
    "RIGHTCTRL": 97, "RIGHTALT": 100, "HOME": 102, "UP": 103, "PAGEUP": 104,
    "LEFT": 105, "RIGHT": 106, "END": 107, "DOWN": 108, "PAGEDOWN": 109,
    "INSERT": 110, "DELETE": 111, "PAUSE": 119,
}

ALIASES = {
    "RETURN": "ENTER", "HASH": "BACKSLASH", "ESCAPE": "ESC",
    "BACKTICK": "GRAVE", "PERIOD": "DOT", "CTRL": "LEFTCTRL",
    "SHIFT": "LEFTSHIFT", "ALT": "LEFTALT", "DEL": "DELETE",
}


def normalize(name: str) -> str:
    n = str(name).strip().upper()
    if n.startswith("KEY_"):
        n = n[4:]
    return ALIASES.get(n, n)


def key_code(name: str) -> int:
    n = normalize(name)
    try:
        return EVDEV_CODES[n]
    except KeyError:
        raise ValueError(
            f"Unknown key name {name!r}. Use names like ENTER, BACKSLASH, F7, A, SPACE."
        ) from None
