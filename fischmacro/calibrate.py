"""Interactive calibration: pick regions and colours on a screenshot of the reel minigame."""
from __future__ import annotations

import time

import numpy as np

from .config import DEFAULT_REEL_FRACTION, DEFAULT_SHAKE_FRACTION, resolve_region, save
from .vision import auto_detect_progress, auto_detect_reel, column_profile, fit_fish_tolerance, progress_fraction, read_reel

WIN = "fisch-macro calibrate"


def _title(text: str) -> str:
    """Window title carrying the instructions, so they show without a terminal (e.g. from the app)."""
    return "Fischy: " + " ".join(text.split())[:150]


def _countdown(seconds: int, msg: str):
    for i in range(seconds, 0, -1):
        print(f"  {msg} - screenshot in {i}...", flush=True)
        time.sleep(1)


def _fit(img, max_w=1500, max_h=850):
    import cv2

    h, w = img.shape[:2]
    s = min(1.0, max_w / w, max_h / h)
    return (cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else img.copy()), s


def _select(title: str, img, scale: float, offset):
    import cv2

    print(f"\n>> {title}\n   Drag a box, then press ENTER/SPACE. Press C to keep the current setting.")
    win = _title(title + "  |  drag a box, then ENTER (C = skip)")
    x, y, w, h = cv2.selectROI(win, img, showCrosshair=False, fromCenter=False)
    cv2.destroyWindow(win)
    cv2.waitKey(1)
    if w < 3 or h < 3:
        return None
    ox, oy = offset
    return [ox + int(x / scale), oy + int(y / scale), max(1, int(w / scale)), max(1, int(h / scale))]


def _pick_color(title: str, crop, want_x: bool = False):
    """Show a stretched crop and return the [R,G,B] under the first click (3x3 median),
    or ([R,G,B], x) with want_x."""
    import cv2

    h, w = crop.shape[:2]
    fx = min(1600 / w, 8.0) if w < 1600 else 1600 / w
    fy = max(1.0, 220 / h)
    big = cv2.resize(crop, None, fx=fx, fy=fy, interpolation=cv2.INTER_NEAREST)
    clicked = []

    def cb(ev, x, y, _flags, _param):
        if ev == cv2.EVENT_LBUTTONDOWN:
            clicked.append((int(x / fx), int(y / fy)))

    print(f"\n>> {title}\n   Click on it. Press C to keep the current colour.")
    win = _title(title + "  |  click it (C = keep current)")
    cv2.namedWindow(win)
    cv2.setMouseCallback(win, cb)
    color = None
    while True:
        cv2.imshow(win, big)
        k = cv2.waitKey(30) & 0xFF
        if clicked:
            x, y = clicked[0]
            patch = crop[max(0, y - 1): y + 2, max(0, x - 1): x + 2].reshape(-1, 3)
            b, g, r = np.median(patch, axis=0)
            color = [int(r), int(g), int(b)]
            if want_x:
                color = (color, x)
            break
        if k in (27, ord("c"), ord("C")):
            break
    cv2.destroyWindow(win)
    cv2.waitKey(1)
    return color


def _preview(rc, crop):
    import cv2

    reading = read_reel(crop, rc)
    vis = crop.copy()
    if reading.bar:
        l, r = (int(v) for v in reading.bar)
        cv2.rectangle(vis, (l, 0), (r, vis.shape[0] - 1), (0, 255, 0), 1)
    if reading.fish is not None:
        x = int(reading.fish)
        cv2.line(vis, (x, 0), (x, vis.shape[0] - 1), (0, 0, 255), 1)
    h, w = vis.shape[:2]
    big = cv2.resize(vis, None, fx=min(1600 / w, 8.0), fy=max(1.0, 220 / h), interpolation=cv2.INTER_NEAREST)
    print(f"\n   Detection on your screenshot: {reading.describe()}")
    print("   (green box = your bar, red line = fish). Press any key to continue.")
    win = _title(f"Detected: {reading.describe()}  |  green = your bar, red = fish. Any key to continue")
    cv2.imshow(win, big)
    cv2.waitKey(0)
    cv2.destroyWindow(win)
    cv2.waitKey(1)
    return reading


def _try_auto(cfg, rod, shot, mon, offset):
    """Look for the bar and fish by themselves where the reel usually is. Returns
    (region, settings) if found and the user accepts the preview, else None."""
    import cv2

    from .rods import reel_settings

    regions = []
    if cfg["reel"]["region"]:
        regions.append(resolve_region(cfg["reel"]["region"], DEFAULT_REEL_FRACTION, mon))
    regions.append(resolve_region([], DEFAULT_REEL_FRACTION, mon))
    for region in regions:
        rx, ry, rw, rh = region
        crop = shot[ry - offset[1]: ry - offset[1] + rh, rx - offset[0]: rx - offset[0] + rw]
        if not crop.size:
            continue
        found = auto_detect_reel(crop, reel_settings(cfg, rod))
        if not found:
            continue
        rc = dict(reel_settings(cfg, rod), **found)
        reading = read_reel(crop, rc)
        vis = crop.copy()
        l, r = (int(v) for v in reading.bar)
        cv2.rectangle(vis, (l, 0), (r, vis.shape[0] - 1), (0, 255, 0), 2)
        x = int(reading.fish)
        cv2.line(vis, (x, 0), (x, vis.shape[0] - 1), (0, 0, 255), 2)
        h, w = vis.shape[:2]
        big = cv2.resize(vis, None, fx=min(1600 / w, 8.0), fy=max(1.0, 220 / h), interpolation=cv2.INTER_NEAREST)
        print(f"\n>> Auto-calibration found: {reading.describe()} (green = your bar, red = fish)")
        print("   ENTER/SPACE = use it, M = pick by hand instead")
        win = _title("Auto-calibrated: green = your bar, red = fish. ENTER = use it, M = pick by hand")
        cv2.imshow(win, big)
        k = cv2.waitKey(0) & 0xFF
        cv2.destroyWindow(win)
        cv2.waitKey(1)
        if k in (13, 10, 32):
            return list(region), found
        return None
    print("\n   Couldn't find the reel bar by itself, so pick it by hand.")
    return None


def _try_auto_progress(cfg, shot, mon, offset):
    """Look for the catch progress bar just under the reel. Returns True if found and accepted."""
    import cv2

    reel_abs = resolve_region(cfg["reel"]["region"], DEFAULT_REEL_FRACTION, mon)
    found = auto_detect_progress(shot, reel_abs, offset)
    if not found:
        print("\n   Couldn't find the progress bar by itself, so pick it by hand (or skip).")
        return False
    region, fill = found
    px, py, pw, ph = region
    x0, y0 = max(0, px - offset[0] - 20), max(0, py - offset[1] - 30)
    vis = shot[y0: py - offset[1] + ph + 30, x0: px - offset[0] + pw + 20].copy()
    cv2.rectangle(vis, (px - offset[0] - x0, py - offset[1] - y0),
                  (px - offset[0] - x0 + pw - 1, py - offset[1] - y0 + ph - 1), (0, 255, 0), 1)
    h, w = vis.shape[:2]
    big = cv2.resize(vis, None, fx=min(1600 / max(w, 1), 6.0), fy=min(1600 / max(w, 1), 6.0),
                     interpolation=cv2.INTER_NEAREST)
    print(f"\n>> Auto-calibration found the progress bar at {region} (green box)")
    print("   ENTER/SPACE = use it, M = pick by hand instead")
    win = _title("Progress bar found (green). ENTER = use it, M = pick by hand")
    cv2.imshow(win, big)
    k = cv2.waitKey(0) & 0xFF
    cv2.destroyWindow(win)
    cv2.waitKey(1)
    if k not in (13, 10, 32):
        return False
    cfg["progress"].update(enabled=True, region=region, fill_color=fill)
    pcrop = shot[py - offset[1]: py - offset[1] + ph, px - offset[0]: px - offset[0] + pw]
    frac = progress_fraction(pcrop, cfg["progress"])
    print(f"   Progress bar reads {frac:.0%} full on this screenshot.")
    if frac == 0:
        print("   Tip: it was empty here, so its left end may be cut short. If catches look wrong,\n"
              "   calibrate again on a screenshot where the progress bar is partly filled.")
    return True


def calibrate(cfg: dict, path, capture, image_path: str | None = None, delay: int = 5,
              rod_name: str | None = None):
    import cv2

    from .rods import find_rod, reel_settings

    rod = find_rod(cfg, rod_name) if rod_name else None
    # Colours go to the rod's profile when calibrating a rod, else to [reel].
    colours = rod if rod is not None else cfg["reel"]
    if rod is not None:
        print(f"Calibrating rod {rod['name']!r}: equip it and start fishing with it.")

    mon = capture.monitor
    offset = (mon[0], mon[1])

    print("Calibration. You need a screenshot with the REEL MINIGAME visible.")
    print("Start fishing in Roblox so the reel bar is on screen when the countdown ends.")
    while True:
        if image_path:
            shot = cv2.imread(image_path)
            if shot is None:
                raise SystemExit(f"Could not read image {image_path}")
        else:
            _countdown(delay, "Get the reel minigame on screen")
            shot = capture.grab_monitor()
        disp, scale = _fit(shot)
        print("\n>> Is the reel bar visible? SPACE/ENTER = use this screenshot, R = retake, Q = quit")
        win = _title("Use this screenshot? SPACE = yes, R = retake, Q = quit")
        cv2.imshow(win, disp)
        k = cv2.waitKey(0) & 0xFF
        cv2.destroyWindow(win)
        cv2.waitKey(1)
        if k in (ord("q"), ord("Q"), 27):
            print("Cancelled, nothing saved.")
            return
        if k in (ord("r"), ord("R")) and not image_path:
            continue
        break

    auto = _try_auto(cfg, rod, shot, mon, offset)
    if auto:
        cfg["reel"]["region"], found = auto
        colours.update(found)
    reel = None if auto else _select("1/5  Select the REEL BAR strip (the whole track the bar moves along, keep it thin)",
                   disp, scale, offset)
    if reel:
        cfg["reel"]["region"] = reel
    reel_abs = resolve_region(cfg["reel"]["region"], DEFAULT_REEL_FRACTION, mon)
    rx, ry, rw, rh = reel_abs
    crop = shot[ry - offset[1]: ry - offset[1] + rh, rx - offset[0]: rx - offset[0] + rw]

    if crop.size and not auto:
        picked = _pick_color("2/5  Click on YOUR BAR (the box you control), on a plain part away from icons",
                             crop, want_x=True)
        if picked:
            colours["bar_color"], x = picked
            # Row-by-row colours too, so bars with a gradient (Serenade rods etc.) are matched.
            colours["bar_profile"] = column_profile(crop, x)
        picked = _pick_color("3/5  Click on the FISH marker (the thin line that moves on its own)", crop,
                             want_x=True)
        if picked:
            colours["fish_color"], x = picked
            colours["fish_tolerance"] = fit_fish_tolerance(crop, colours["fish_color"], x)
        _preview(reel_settings(cfg, rod), crop)

    prog = None if _try_auto_progress(cfg, shot, mon, offset) else _select("4/5  Select the PROGRESS BAR (the bar that fills as you reel), or press C to skip.\n"
                   "   With it, only real catches are counted. Without it, catches are estimated.",
                   disp, scale, offset)
    if prog:
        px, py, pw, ph = prog
        pcrop = shot[py - offset[1]: py - offset[1] + ph, px - offset[0]: px - offset[0] + pw]
        c = _pick_color("4/5  Click on the FILLED part of the progress bar", pcrop) if pcrop.size else None
        if c:
            cfg["progress"].update(enabled=True, region=prog, fill_color=c)
            frac = progress_fraction(pcrop, cfg["progress"])
            print(f"   Progress bar reads {frac:.0%} full on this screenshot.")
        else:
            print("   No fill colour picked, progress bar not enabled.")

    shake = _select("5/5  (Click-shake mode only) Select where SHAKE buttons pop up, or press C to skip",
                    disp, scale, offset)
    if shake:
        cfg["shake"]["region"] = shake

    cv2.destroyAllWindows()
    save(cfg, path)
    print(f"\nSaved to {path}")
    where = f"rod {rod['name']!r}: " if rod is not None else ""
    print(f"  reel region {cfg['reel']['region']}  {where}bar {colours.get('bar_color', cfg['reel']['bar_color'])}"
          f"  fish {colours.get('fish_color', cfg['reel']['fish_color'])}")
    if cfg["progress"]["enabled"]:
        print(f"  progress bar {cfg['progress']['region']}  fill {cfg['progress']['fill_color']}")
    print(f"  shake region {resolve_region(cfg['shake']['region'], DEFAULT_SHAKE_FRACTION, mon)}")
    print("Tip: run `fisch-macro test-reel` while reeling by hand to check tracking live.")


def calibrate_catch(cfg: dict, path, capture, image_path: str | None = None, delay: int = 6):
    """Pick the region of the catch popup text, for the quest stop."""
    import cv2

    from .quest import ocr_text, tesseract_available

    mon = capture.monitor
    offset = (mon[0], mon[1])
    print("Catch popup calibration. Catch a fish by hand so its name popup is on screen")
    print("when the countdown ends. Best with a fish that has a mutation, so the longest text shows.")
    while True:
        if image_path:
            shot = cv2.imread(image_path)
            if shot is None:
                raise SystemExit(f"Could not read image {image_path}")
        else:
            _countdown(delay, "Get the catch popup on screen")
            shot = capture.grab_monitor()
        disp, scale = _fit(shot)
        print("\n>> Is the popup with the fish name visible? SPACE/ENTER = use it, R = retake, Q = quit")
        win = _title("Use this screenshot? SPACE = yes, R = retake, Q = quit")
        cv2.imshow(win, disp)
        k = cv2.waitKey(0) & 0xFF
        cv2.destroyWindow(win)
        cv2.waitKey(1)
        if k in (ord("q"), ord("Q"), 27):
            print("Cancelled, nothing saved.")
            return
        if k in (ord("r"), ord("R")) and not image_path:
            continue
        break
    from .quest import locate_catch_line

    region = None
    if tesseract_available():
        print("\n   Looking for the 'You just caught a ...' line...")
        found = locate_catch_line(shot)
        if found:
            x, y, w, h = found
            vis = shot.copy()
            cv2.rectangle(vis, (x, y), (x + w, y + h), (0, 255, 0), 3)
            vdisp, _ = _fit(vis)
            print(">> Found it (green box). ENTER/SPACE = use it, M = draw the box by hand")
            win = _title("Found the catch line (green box). ENTER = use it, M = draw it by hand")
            cv2.imshow(win, vdisp)
            k = cv2.waitKey(0) & 0xFF
            cv2.destroyWindow(win)
            cv2.waitKey(1)
            if k in (13, 10, 32):
                region = [x + offset[0], y + offset[1], w, h]
        else:
            print("   Couldn't find it by itself, so draw the box by hand.")
    region = region or _select("Box the whole AREA where catch text CAN appear, not just the text showing now: nearly the "
                     "full screen width (long names, mutations and 'Extra!' grow both ways), and a line above and below",
                     disp, scale, offset)
    cv2.destroyAllWindows()
    if not region:
        print("No box drawn, nothing saved.")
        return
    cfg["quest"]["region"] = region
    save(cfg, path)
    print(f"\nSaved quest.region {region} to {path}")
    if tesseract_available():
        x, y, w, h = region
        crop = shot[y - offset[1]: y - offset[1] + h, x - offset[0]: x - offset[0] + w]
        text = ocr_text(crop)
        print(f"OCR reads: {text!r}")
        print("If that's garbled or missing the name, calibrate again with a tighter box around just that line.")
        disp_crop, _ = _fit(crop, 1200, 300)
        verdict = f"reads {text!r}" if text.strip() else "reads NOTHING, box just the name line"
        win = _title(f"Saved. OCR {verdict}. Any key to close")
        cv2.imshow(win, disp_crop)
        cv2.waitKey(0)
        cv2.destroyAllWindows()
    else:
        print("Install Tesseract OCR to use the quest stop (see `fisch-macro doctor`).")
