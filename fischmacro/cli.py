from __future__ import annotations

import argparse
import grp
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import __version__
from .config import (DEFAULT_REEL_FRACTION, DEFAULT_SHAKE_FRACTION, DEFAULTS, load, load_or_init,
                     resolve_region, save, validate)
from .control import Control, send_command


def _open_capture(cfg):
    from .capture import open_capture

    b = cfg["backend"]
    return open_capture(b["capture"], int(b["monitor"]), b.get("mss_backend", "auto"))


def _die(msg: str) -> int:
    print(f"error: {msg}", file=sys.stderr)
    return 1


# --------------------------------------------------------------------------- run
def cmd_run(args) -> int:
    cfg, path = load_or_init(args.config)
    if args.target is not None:
        cfg["general"]["target_fish"] = args.target
    if args.minutes is not None:
        cfg["general"]["max_minutes"] = args.minutes
    if args.shake:
        cfg["shake"]["mode"] = args.shake
    if args.capture:
        cfg["backend"]["capture"] = args.capture
    if args.input:
        cfg["backend"]["input"] = args.input
    if args.delay is not None:
        cfg["general"]["start_delay"] = args.delay
    if args.rod is not None:
        cfg["rods"]["active"] = args.rod
    if args.quest:
        cfg["quest"]["enabled"] = True
    if args.no_quest:
        cfg["quest"]["enabled"] = False
    if errs := validate(cfg):
        return _die("bad config " + str(path) + ":\n  " + "\n  ".join(errs))

    from .hotkeys import Hotkeys
    from .inputs import open_input
    from .macro import Logger, Macro

    log = Logger(cfg["general"]["log_file"])
    log(f"fisch-macro {__version__}  (config: {path})")
    try:
        cap = _open_capture(cfg)
        inp = open_input(cfg["backend"]["input"], cap.virtual)
    except RuntimeError as e:
        return _die(str(e))
    log(f"Capture: {cap.name}   Input: {inp.name}")
    if cfg["quest"]["enabled"]:
        from .quest import tesseract_available

        if not tesseract_available():
            return _die("the quest stop needs Tesseract OCR: " + _tesseract_hint())

    control = Control()
    hk = None
    if cfg["hotkeys"]["enabled"] and not args.no_hotkeys:
        def on_pause():
            control.toggle_pause()

        hk = Hotkeys(cfg["hotkeys"]["pause"], cfg["hotkeys"]["stop"], on_pause, control.request_stop)
        if hk.start():
            log(f"Hotkeys via {hk.backend}: {cfg['hotkeys']['pause']} = pause/resume, "
                f"{cfg['hotkeys']['stop']} = stop")
        else:
            log("Global hotkeys unavailable (see README). Use Ctrl+C here, or "
                "`fisch-macro pause|resume|stop` (bindable to a desktop shortcut).")
            hk = None
    else:
        log("Hotkeys off. Control with Ctrl+C or `fisch-macro pause|resume|stop`.")

    interrupts = {"n": 0}

    def on_signal(_sig, _frm):
        interrupts["n"] += 1
        control.request_stop()
        if interrupts["n"] >= 2:
            raise KeyboardInterrupt

    signal.signal(signal.SIGINT, on_signal)
    signal.signal(signal.SIGTERM, on_signal)

    try:
        Macro(cfg, cap, inp, control, log).run()
    finally:
        try:
            inp.mouse_up()
        except Exception:
            pass
        if hk:
            hk.stop()
        inp.close()
        cap.close()
    return 0


# --------------------------------------------------------------------- calibrate
def cmd_calibrate(args) -> int:
    cfg, path = load_or_init(args.config)
    from .calibrate import calibrate
    from .rods import find_rod

    if args.rod:
        if not find_rod(cfg, args.rod):
            if not args.key:
                return _die(f"no rod called {args.rod!r} yet. Add --key with its hotbar key, "
                            f"e.g. fisch-macro calibrate --rod {args.rod!r} --key 2")
            cfg["rod"].append({"name": args.rod, "key": args.key.upper()})
            if errs := validate(cfg):
                return _die("; ".join(errs))
        elif args.key:
            find_rod(cfg, args.rod)["key"] = args.key.upper()

    try:
        cap = _open_capture(cfg)
    except RuntimeError as e:
        if not args.image:
            return _die(str(e))
        cap = None
    if cap is None:
        import cv2

        img = cv2.imread(args.image)
        if img is None:
            return _die(f"cannot read {args.image}")

        class _Dummy:
            monitor = (0, 0, img.shape[1], img.shape[0])

        cap = _Dummy()
    if args.catch:
        from .calibrate import calibrate_catch

        calibrate_catch(cfg, path, cap, image_path=args.image, delay=args.delay)
        return 0
    calibrate(cfg, path, cap, image_path=args.image, delay=args.delay, rod_name=args.rod)
    return 0


# ---------------------------------------------------------------------- testing
def cmd_test_capture(args) -> int:
    import cv2

    from .capture import looks_black
    from .vision import read_reel

    cfg, _ = load(args.config)
    try:
        cap = _open_capture(cfg)
    except RuntimeError as e:
        return _die(str(e))
    if args.delay:
        for i in range(args.delay, 0, -1):
            print(f"screenshot in {i}...", flush=True)
            time.sleep(1)
    img = cap.grab_monitor()
    mon = cap.monitor
    ox, oy = mon[0], mon[1]
    vis = img.copy()
    regions = {
        "shake": (resolve_region(cfg["shake"]["region"], DEFAULT_SHAKE_FRACTION, mon), (0, 200, 0)),
        "reel": (resolve_region(cfg["reel"]["region"], DEFAULT_REEL_FRACTION, mon), (0, 0, 255)),
    }
    if cfg["progress"]["enabled"]:
        regions["progress"] = (resolve_region(cfg["progress"]["region"], None, mon), (255, 0, 0))
    for name, (r, col) in regions.items():
        if not r:
            continue
        x, y, w, h = r
        cv2.rectangle(vis, (x - ox, y - oy), (x - ox + w, y - oy + h), col, 2)
        cv2.putText(vis, name, (x - ox, max(15, y - oy - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, col, 2)
    out = Path(args.out).expanduser()
    cv2.imwrite(str(out), vis)
    print(f"Backend: {cap.name}, monitor {mon}")
    print(f"Saved {out}  (green = shake area, red = reel strip)")
    if looks_black(img):
        print("WARNING: the screenshot is black. The capture backend cannot see your screen; see README > Wayland.")
    rr = regions["reel"][0]
    print("Reel detection right now:", read_reel(cap.grab(rr), cfg["reel"]).describe())
    cap.close()
    return 0


def cmd_test_reel(args) -> int:
    from .vision import read_reel

    cfg, _ = load(args.config)
    try:
        cap = _open_capture(cfg)
    except RuntimeError as e:
        return _die(str(e))
    region = resolve_region(cfg["reel"]["region"], DEFAULT_REEL_FRACTION, cap.monitor)
    print(f"Watching reel strip {region} for {args.seconds}s (no input is sent). Ctrl+C to stop.")
    end = time.monotonic() + args.seconds
    frames = 0
    t0 = time.monotonic()
    try:
        while time.monotonic() < end:
            r = read_reel(cap.grab(region), cfg["reel"])
            frames += 1
            print(f"\r{r.describe():<48}", end="", flush=True)
            time.sleep(0.05)
    except KeyboardInterrupt:
        pass
    print(f"\n~{frames / max(time.monotonic() - t0, 1e-3):.0f} fps at 20 fps cap")
    return 0


def cmd_test_input(args) -> int:
    from .inputs import open_input

    cfg, _ = load(args.config)
    try:
        cap = _open_capture(cfg)
        inp = open_input(args.input or cfg["backend"]["input"], cap.virtual)
    except RuntimeError as e:
        return _die(str(e))
    print(f"Input backend: {inp.name}")
    print("Click into a text editor. In 5 seconds this will type 'fisch' and press Enter.")
    time.sleep(5)
    for k in "FISCH":
        inp.key_tap(k)
        time.sleep(0.05)
    inp.key_tap("ENTER")
    print("Done. If 'fisch' appeared, keyboard input works. Mouse uses the same device.")
    inp.close()
    return 0


# ----------------------------------------------------------------------- doctor
def cmd_doctor(args) -> int:
    from .inputs import uinput_available

    print(f"fisch-macro {__version__}, Python {sys.version.split()[0]}")
    print(f"Session:   XDG_SESSION_TYPE={os.environ.get('XDG_SESSION_TYPE', '?')}  "
          f"DISPLAY={os.environ.get('DISPLAY', '-')}  WAYLAND_DISPLAY={os.environ.get('WAYLAND_DISPLAY', '-')}")
    ok, why = uinput_available()
    print(f"uinput:    {'OK' if ok else 'unavailable - ' + why}")
    try:
        in_input = "input" in [grp.getgrgid(g).gr_name for g in os.getgroups()]
    except Exception:
        in_input = False
    print(f"input grp: {'yes (hotkeys work in every window)' if in_input else 'NO - hotkeys only work while an X11 window has focus. Fix: sudo usermod -aG input $USER, then log out and in'}")
    try:
        import mss

        print(f"mss:       {getattr(mss, '__version__', '?')}")
    except Exception as e:
        print(f"mss:       not importable - {e}")
    print(f"grim:      {'found' if shutil.which('grim') else 'not found'}")
    from .portal import status as portal_status

    print(f"portal:    {portal_status()}")
    print(f"tesseract: {'found' if shutil.which('tesseract') else 'not found (only needed for the quest stop)'}")
    if shutil.which("flatpak"):
        r = subprocess.run(["flatpak", "info", "org.vinegarhq.Sober"], capture_output=True)
        print(f"Sober:     {'installed (flatpak)' if r.returncode == 0 else 'not found as flatpak'}")
    cfg, path = load(args.config)
    print(f"Config:    {path} {'(exists)' if path.exists() else '(defaults, not created yet)'}")
    errs = validate(cfg)
    print("           " + ("valid" if not errs else "; ".join(errs)))
    try:
        from .capture import looks_black

        cap = _open_capture(cfg)
        black = looks_black(cap.grab_monitor())
        print(f"Capture:   {cap.name}, monitor {cap.monitor}{'  WARNING: image is black' if black else ''}")
        print(f"Regions:   reel {resolve_region(cfg['reel']['region'], DEFAULT_REEL_FRACTION, cap.monitor)}"
              f"  shake {resolve_region(cfg['shake']['region'], DEFAULT_SHAKE_FRACTION, cap.monitor)}")
        cap.close()
    except Exception as e:
        print(f"Capture:   FAILED - {type(e).__name__}: {e}")
    return 0


# ------------------------------------------------------------------------ quest
def _tesseract_hint() -> str:
    for mgr, cmd in (("apt", "sudo apt install tesseract-ocr"), ("dnf", "sudo dnf install tesseract"),
                     ("pacman", "sudo pacman -S tesseract tesseract-data-eng"),
                     ("zypper", "sudo zypper install tesseract-ocr")):
        if shutil.which(mgr):
            return cmd
    return "install the 'tesseract' package"


def cmd_quest(args) -> int:
    from .quest import Target

    cfg, path = load_or_init(args.config)
    fish = cfg["quest_fish"]
    if args.action == "add":
        if not args.name:
            return _die("give the fish name, e.g. fisch-macro quest add \"Pike\" --mutation Albino")
        fish.append({"name": args.name, "mutations": args.mutation or [],
                     "sub_mutations": args.sub_mutation or [], "count": args.count})
        if not args.keep_off:
            cfg["quest"]["enabled"] = True
        if errs := validate(cfg):
            print("note: " + "; ".join(errs))
        save(cfg, path)
        print(f"Added: {Target.from_cfg(fish[-1]).describe()} x{args.count}")
    elif args.action == "clear":
        cfg["quest_fish"] = []
        cfg["quest"]["enabled"] = False
        save(cfg, path)
        print("Quest list cleared and quest stop turned off.")
        return 0
    elif args.action == "off":
        cfg["quest"]["enabled"] = False
        save(cfg, path)
        print("Quest stop turned off (list kept).")
        return 0
    elif args.action == "on":
        cfg["quest"]["enabled"] = True
        save(cfg, path)
    q = cfg["quest"]
    print(f"Quest stop: {'ON' if q['enabled'] else 'off'}, stops when {q['stop_when']} are caught")
    for t in cfg["quest_fish"]:
        tt = Target.from_cfg(t)
        print(f"  {tt.describe():<40} x{tt.count}")
    if not cfg["quest_fish"]:
        print("  (no fish listed)")
    if q["enabled"] and len(q["region"]) != 4:
        print("Next: fisch-macro calibrate --catch   (pick where the catch popup text appears)")
    return 0


def cmd_test_ocr(args) -> int:
    from .quest import Quest, ocr_text, tesseract_available

    if not tesseract_available():
        return _die("Tesseract OCR is not installed: " + _tesseract_hint())
    cfg, _ = load(args.config)
    region = resolve_region(cfg["quest"]["region"], None, (0, 0, 0, 0))
    if not region:
        return _die("quest.region is not set. Run: fisch-macro calibrate --catch")
    try:
        cap = _open_capture(cfg)
    except RuntimeError as e:
        return _die(str(e))
    print(f"Catch a fish: reading the popup region {region} every second for {args.seconds:.0f}s.")
    q = Quest(cfg["quest_fish"])
    end = time.monotonic() + args.seconds
    try:
        while time.monotonic() < end:
            text = ocr_text(cap.grab(region))
            hits = [t.describe() for t in q.targets if t.matches(text)]
            print(f"  {text!r}" + (f"  -> matches {', '.join(hits)}" if hits else ""))
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    cap.close()
    return 0


# ------------------------------------------------------------------------- rods
def cmd_rods(args) -> int:
    from .rods import load_tuning, rod_key, save_tuning, tuning_path

    cfg, path = load(args.config)
    tuning = load_tuning()
    if args.update:
        from .rodcatalog import fetch_catalog

        try:
            data = fetch_catalog()
        except RuntimeError as e:
            return _die(f"couldn't download the rod list: {e}")
        print(f"Got {len(data['rods'])} rods from {data['source']} ({data['page']}).")
        return 0
    if args.reset_tuning is not None:
        name = args.reset_tuning
        if name:
            tuning.pop(name, None)
        else:
            tuning = {}
        save_tuning(tuning)
        print(f"Cleared learned tuning for {name or 'all rods'} in {tuning_path()}")
        return 0
    rods = cfg["rod"]
    if not rods:
        print(f"No rods set up in {path}.")
        print("Add one with: fisch-macro calibrate --rod \"Rod Name\" --key 2   (2 = its hotbar key)")
        return 0
    active = cfg["rods"]["active"].lower()
    for rod in rods:
        t = tuning.get(rod_key(rod), {})
        learned = (f"lookahead {t['lookahead']:.2f}, deadzone {t['deadzone']:.2f}, "
                   f"fish in bar {t.get('score', 0):.0%} over {t.get('reels', 0)} reels") if t else "not tuned yet"
        mark = "*" if rod["name"].lower() == active else " "
        print(f"{mark} {rod['name']:<24} key {rod['key']:<4} {learned}")
    r = cfg["rods"]
    if r["switch_after_catches"] or r["switch_after_minutes"]:
        print(f"Switching every {r['switch_after_catches'] or '-'} catches / {r['switch_after_minutes'] or '-'} min")
    return 0


# -------------------------------------------------------------------------- gui
def cmd_gui(args) -> int:
    try:
        from .gui.app import main as gui_main
    except ImportError as e:
        return _die(f"the app needs PySide6 ({e}). Re-run the installer, or: pip install PySide6-Essentials")
    return gui_main(getattr(args, "config", None), start_hidden=getattr(args, "hidden", False))


def cmd_menu(args) -> int:
    from .gui.app import send_to_running_gui

    if send_to_running_gui(args.action):
        return 0
    if args.action == "hide":
        return 0
    return cmd_gui(args)


# ----------------------------------------------------------------------- update
INSTALL_URL = "https://raw.githubusercontent.com/jeeplecreeple/fischy/main/install.sh"
ARCHIVE_URL = "https://github.com/jeeplecreeple/fischy/archive/refs/heads/{branch}.tar.gz"


def cmd_update(args) -> int:
    url = ARCHIVE_URL.format(branch=args.branch)
    pip = [sys.executable, "-m", "pip", "install", "--quiet"]
    print(f"Updating fisch-macro {__version__} from {url} ...")
    for extra in (["--force-reinstall", "--no-deps"], []):
        r = subprocess.call(pip + extra + [url])
        if r != 0:
            return _die("update failed. You can also re-run the installer:\n"
                        f"  curl -fsSL {INSTALL_URL} | bash")
    out = subprocess.run([sys.executable, "-c", "import fischmacro; print(fischmacro.__version__)"],
                         capture_output=True, text=True).stdout.strip()
    print(f"Updated to {out or 'the latest version'}. Your config and tuning were kept.")
    return 0


# ----------------------------------------------------------------------- config
def cmd_config(args) -> int:
    if args.reset:
        _, path = load(args.config)
        import copy

        save(copy.deepcopy(DEFAULTS), path)
        print(f"Reset {path} to defaults")
        return 0
    cfg, path = load_or_init(args.config)
    if args.edit:
        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "nano"
        return subprocess.call([editor, str(path)])
    print(path)
    return 0


def cmd_control(args) -> int:
    send_command(args.cmd)
    print(f"sent '{args.cmd}'")
    return 0


# ------------------------------------------------------------------------- main
def main(argv=None) -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", help="config file (default ~/.config/fisch-macro/config.toml)")

    p = argparse.ArgumentParser(
        prog="fisch-macro",
        description="Screen-reading auto-fisher for Roblox Fisch on Linux. "
                    "Reads pixels and sends input only; never touches game memory.",
        parents=[common],
    )
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", metavar="COMMAND")

    g = sub.add_parser("gui", parents=[common], help="open the Fischy app (the default)")
    g.add_argument("--hidden", action="store_true", help="start with the menu hidden (press F6)")
    g.set_defaults(fn=cmd_gui)

    g = sub.add_parser("menu", parents=[common], help="show/hide the app's menu (bind to a desktop shortcut)")
    g.add_argument("action", nargs="?", default="toggle", choices=["toggle", "show", "hide"])
    g.add_argument("--hidden", action="store_true", help=argparse.SUPPRESS)
    g.set_defaults(fn=cmd_menu)

    r = sub.add_parser("run", parents=[common], help="start fishing without the app (terminal only)")
    r.add_argument("-n", "--target", type=int, help="stop after N fish (0 = no limit)")
    r.add_argument("-m", "--minutes", type=float, help="stop after M minutes")
    r.add_argument("--shake", choices=["navigation", "click", "none"])
    r.add_argument("--capture", choices=["auto", "mss", "grim", "portal"])
    r.add_argument("--input", choices=["auto", "uinput", "x11"])
    r.add_argument("--delay", type=float, help="seconds before starting")
    r.add_argument("--no-hotkeys", action="store_true")
    r.add_argument("--rod", help="name of the rod you have equipped (a [[rod]] in the config)")
    r.add_argument("--quest", action="store_true", help="turn the quest stop on for this run")
    r.add_argument("--no-quest", action="store_true", help="turn the quest stop off for this run")
    r.set_defaults(fn=cmd_run)

    c = sub.add_parser("calibrate", parents=[common], help="pick reel/shake regions and colours")
    c.add_argument("--image", help="calibrate from a saved screenshot instead of capturing")
    c.add_argument("--delay", type=int, default=6, help="countdown before the screenshot")
    c.add_argument("--rod", help="save the colours to this rod's profile instead of [reel]")
    c.add_argument("--key", help="with --rod: the hotbar key that equips the rod (creates the profile)")
    c.add_argument("--catch", action="store_true", help="pick where the catch popup text appears (quest stop)")
    c.set_defaults(fn=cmd_calibrate)

    t = sub.add_parser("test-capture", parents=[common], help="save a screenshot with regions drawn")
    t.add_argument("--out", default="~/fisch-macro-capture.png")
    t.add_argument("--delay", type=int, default=3)
    t.set_defaults(fn=cmd_test_capture)

    t = sub.add_parser("test-reel", parents=[common], help="live reel detection readout (no input)")
    t.add_argument("--seconds", type=float, default=60)
    t.set_defaults(fn=cmd_test_reel)

    t = sub.add_parser("test-input", parents=[common], help="type 'fisch' to check input works")
    t.add_argument("--input", choices=["auto", "uinput", "x11"])
    t.set_defaults(fn=cmd_test_input)

    sub.add_parser("doctor", parents=[common], help="check environment & permissions").set_defaults(fn=cmd_doctor)

    t = sub.add_parser("quest", parents=[common], help="list/add the fish to stop on (quest stop)")
    t.add_argument("action", nargs="?", default="list", choices=["list", "add", "clear", "on", "off"])
    t.add_argument("name", nargs="?", help="with add: fish name, e.g. \"Pike\"")
    t.add_argument("--mutation", "-m", action="append", help="required mutation (repeatable)")
    t.add_argument("--sub-mutation", "-s", action="append",
                   help="required sub-mutation: Big, Giant, Shiny or Sparkling (repeatable)")
    t.add_argument("--count", "-c", type=int, default=1, help="how many to catch (default 1)")
    t.add_argument("--keep-off", action="store_true", help="with add: don't turn the quest stop on")
    t.set_defaults(fn=cmd_quest)

    t = sub.add_parser("test-ocr", parents=[common], help="read the catch popup live (quest stop)")
    t.add_argument("--seconds", type=float, default=60)
    t.set_defaults(fn=cmd_test_ocr)

    t = sub.add_parser("rods", parents=[common], help="list rod profiles and what auto-tune learned")
    t.add_argument("--update", action="store_true", help="download the rod list from Fischipedia")
    t.add_argument("--reset-tuning", nargs="?", const="", metavar="ROD",
                   help="forget learned tuning for ROD (or all rods)")
    t.set_defaults(fn=cmd_rods)

    t = sub.add_parser("update", help="update to the latest version from GitHub")
    t.add_argument("--branch", default="main", help=argparse.SUPPRESS)
    t.set_defaults(fn=cmd_update)

    t = sub.add_parser("config", parents=[common], help="show/edit/reset the config file")
    t.add_argument("--edit", action="store_true")
    t.add_argument("--reset", action="store_true")
    t.set_defaults(fn=cmd_config)

    for name, desc in (("pause", "pause a running macro"), ("resume", "resume a paused macro"),
                       ("toggle", "pause/resume"), ("stop", "stop a running macro")):
        sub.add_parser(name, help=desc).set_defaults(fn=cmd_control)

    args = p.parse_args(argv)
    if not getattr(args, "fn", None):
        return cmd_gui(args)  # no command: open the app
    return args.fn(args)
