"""The fishing loop: cast -> shake until the reel starts -> play the reel -> repeat."""
from __future__ import annotations

import math
import subprocess
import time
from datetime import datetime

from .config import DEFAULT_REEL_FRACTION, DEFAULT_SHAKE_FRACTION, resolve_region
from .quest import Quest, ocr_text
from .rods import AutoTuner, find_rod, load_tuning, reel_settings, rod_key, save_tuning
from .vision import ReelController, find_shake_buttons, progress_fraction, read_reel


from .capture import looks_black  # noqa: E402


def _tesseract_ok() -> bool:
    from .quest import tesseract_available

    return tesseract_available()


class StopRequested(Exception):
    pass


class Logger:
    def __init__(self, log_file: str = ""):
        self.file = open(log_file, "a") if log_file else None

    def __call__(self, msg: str):
        line = f"[{datetime.now():%H:%M:%S}] {msg}"
        print(line, flush=True)
        if self.file:
            self.file.write(line + "\n")
            self.file.flush()


class Macro:
    def __init__(self, cfg, capture, inp, control, log: Logger, tuning_path=None, ocr=None):
        self.cfg = cfg
        self.cap = capture
        self.inp = inp
        self.ctl = control
        self.log = log
        self.focus = None
        if cfg["general"].get("only_when_focused", True):
            from .focus import open_focus_watch

            self.focus = open_focus_watch()
        self._next_focus_check = 0.0
        self.black_streak = 0
        mon = capture.monitor
        self.shake_region = resolve_region(cfg["shake"]["region"], DEFAULT_SHAKE_FRACTION, mon)
        self.reel_region = resolve_region(cfg["reel"]["region"], DEFAULT_REEL_FRACTION, mon)
        pc = cfg["progress"]
        self.progress_region = resolve_region(pc["region"], None, mon) if pc["enabled"] else None
        qc = cfg["quest"]
        self.quest = Quest(cfg["quest_fish"], qc["stop_when"]) if qc["enabled"] else Quest([])
        # The catch popup is read when a quest is on, and also just to confirm catches (a reel the
        # macro scored as an escape is a catch if "You just caught" shows) once its area is set.
        want_popup = bool(self.quest) or (qc.get("verify_catches", True) and bool(qc["region"])
                                          and (ocr is not None or _tesseract_ok()))
        self.quest_region = resolve_region(qc["region"], None, mon) if want_popup and qc["region"] else None
        self.ocr = ocr or ocr_text
        self._popup_seen: list[tuple[str, float]] = []  # catch lines already counted, and when last seen
        self._popup_busy = False  # reeling or reading the popup ourselves: no background reads
        self._next_popup_poll = 0.0

        self.caught = 0
        self.escaped = 0
        self.no_bite = 0
        self.fail_streak = 0
        self.holding = False
        self.nav_on = False
        self.last_inside_ratio = 0.0
        self.started = time.monotonic()

        # Rods: the profile in use, its reel settings, and its auto-tuner.
        self.tuning_path = tuning_path
        self.tuning = load_tuning(tuning_path)
        self.rods = list(cfg["rod"])
        self.rod = find_rod(cfg, cfg["rods"]["active"]) if cfg["rods"]["active"] else None
        self.rod_caught = 0
        self.rod_started = time.monotonic()
        self._load_rod()

    # -- rods ------------------------------------------------------------
    def _load_rod(self):
        self.rc = reel_settings(self.cfg, self.rod, self.tuning)
        base = float(self.cfg["cast"]["bite_timeout"])
        self.bite_timeout = base
        if self.rod:
            from .rodcatalog import bite_timeout_for, find, load_catalog

            self.bite_timeout = bite_timeout_for(find(load_catalog(), self.rod["name"]), base)
        self.tuner = None
        if self.cfg["rods"]["autotune"]:
            self.tuner = AutoTuner(self.rc, self.tuning.get(rod_key(self.rod)),
                                   int(self.cfg["rods"]["reels_per_trial"]))
            self.rc.update(self.tuner.params())

    def _tune(self, score: float):
        if not self.tuner:
            return
        msg = self.tuner.record(score)
        self.rc.update(self.tuner.params())
        if msg:
            self.log(msg)
            self.tuning[rod_key(self.rod)] = self.tuner.state()
            try:
                save_tuning(self.tuning, self.tuning_path)
            except OSError as e:
                self.log(f"Could not save tuning: {e}")

    def switch_rod(self, rod: dict, why: str = ""):
        """Equip `rod` with its hotbar key. Does nothing if it is already the active rod."""
        if self.rod is rod or (self.rod and rod and self.rod.get("name") == rod.get("name")):
            return
        self._release_all()
        self.log(f"Switching to {rod['name']} (key {rod['key']}){' - ' + why if why else ''}")
        self.inp.key_tap(str(rod["key"]))
        self.rod = rod
        self.rod_caught = 0
        self.rod_started = time.monotonic()
        self._load_rod()
        self._sleep(float(self.cfg["rods"]["equip_delay"]))

    def _maybe_rotate_rod(self):
        rc = self.cfg["rods"]
        if len(self.rods) < 2:
            return
        n, mins = int(rc["switch_after_catches"]), float(rc["switch_after_minutes"])
        why = ""
        if n and self.rod_caught >= n:
            why = f"{self.rod_caught} catches"
        elif mins and time.monotonic() - self.rod_started >= mins * 60:
            why = f"{mins:g} min"
        if not why:
            return
        names = [r["name"] for r in self.rods]
        i = names.index(self.rod["name"]) if self.rod and self.rod["name"] in names else -1
        self.switch_rod(self.rods[(i + 1) % len(self.rods)], why)

    # -- helpers ---------------------------------------------------------
    def _checkpoint(self) -> bool:
        """Handle stop/pause. Returns True if we were paused (and have now resumed)."""
        self.ctl.poll()
        if self.ctl.stop:
            raise StopRequested
        if self._wait_for_focus():
            return True
        self._poll_popup()
        if not self.ctl.paused:
            return False
        self._release_all()
        self.log("Paused (press pause hotkey or `fisch-macro resume` to continue)")
        paused_at = time.monotonic()
        while self.ctl.paused:
            time.sleep(0.1)
            self.ctl.poll()
            if self.ctl.stop:
                raise StopRequested
        self.started += time.monotonic() - paused_at  # don't count paused time
        self.log("Resumed")
        return True

    def _game_unfocused(self) -> bool:
        """True only when we can tell another window has focus (unknown counts as focused)."""
        if self.focus is None:
            return False
        now = time.monotonic()
        if now < self._next_focus_check:
            return self._unfocused
        self._next_focus_check = now + 0.25
        self._unfocused = self.focus.game_focused() is False
        return self._unfocused

    _unfocused = False

    def _wait_for_focus(self) -> bool:
        """Hold off all input while another app has focus, so keys never land in it."""
        if not self._game_unfocused():
            return False
        if self.holding:
            self.inp.mouse_up()  # no key taps here: they would go to the other app
            self.holding = False
        self.log("Roblox isn't the focused window, so input is paused. Click back into Roblox to continue.")
        paused_at = time.monotonic()
        while self._game_unfocused():
            time.sleep(0.1)
            self.ctl.poll()
            if self.ctl.stop:
                raise StopRequested
        self.started += time.monotonic() - paused_at
        self.log("Roblox focused again, continuing")
        return True

    def _sleep(self, seconds: float):
        end = time.monotonic() + seconds
        while True:
            self._checkpoint()
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(0.05, left))

    def _set_hold(self, hold: bool):
        if hold != self.holding:
            (self.inp.mouse_down if hold else self.inp.mouse_up)()
            self.holding = hold

    def _nav(self, on: bool):
        if self.cfg["shake"]["nav_toggle"] and on != self.nav_on:
            self.inp.key_tap(self.cfg["shake"]["nav_key"])
            self.nav_on = on
            time.sleep(0.05)

    def _release_all(self):
        try:
            self._set_hold(False)
        finally:
            self.inp.mouse_up()
            self.holding = False
            if self.nav_on:
                self._nav(False)

    def _reel_reading(self):
        return read_reel(self.cap.grab(self.reel_region), self.rc)

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def rate(self) -> float:
        mins = self.elapsed() / 60
        return self.caught / mins if mins > 0.05 else 0.0

    # -- phases ----------------------------------------------------------
    def cast(self):
        c = self.cfg["cast"]
        self._set_hold(True)
        self._sleep(c["hold_seconds"])
        self._set_hold(False)
        self._sleep(c["wait_after_cast"])

    def wait_for_bite(self) -> bool:
        sc = self.cfg["shake"]
        mode = "none" if self.rod and self.rod.get("skip_shake") else sc["mode"]
        deadline = time.monotonic() + self.bite_timeout
        hits = 0
        last_press = 0.0
        last_click = None  # (x, y, t)
        try:
            while time.monotonic() < deadline:
                self._checkpoint()
                if self._reel_reading().present:
                    hits += 1
                    if hits >= 2:
                        return True
                else:
                    hits = 0
                now = time.monotonic()
                if mode == "navigation":
                    self._nav(True)
                    if now - last_press >= sc["interval"]:
                        self.inp.key_tap(sc["confirm_key"])
                        last_press = time.monotonic()
                elif mode == "click":
                    rx, ry, _, _ = self.shake_region
                    for bx, by, _area in find_shake_buttons(self.cap.grab(self.shake_region), sc):
                        ax, ay = rx + bx, ry + by
                        if last_click and now - last_click[2] < 0.6 and math.dist(
                            (ax, ay), last_click[:2]
                        ) < sc["repeat_click_distance"]:
                            continue
                        self.inp.click(ax, ay)
                        last_click = (ax, ay, time.monotonic())
                        break
                time.sleep(0.02)
            return False
        finally:
            self._nav(False)

    def reel(self) -> tuple[bool, float]:
        rc = self.rc
        ctrl = ReelController(rc["deadzone"], rc["lookahead"], coast=rc["fish_coast"])
        period = 1.0 / max(10, rc["loop_hz"])
        start = last_seen = time.monotonic()
        last_progress = None
        seen = inside = 0  # frames where the fish was visible / inside our bar
        try:
            while True:
                t0 = time.monotonic()
                if self._checkpoint():
                    ctrl.reset()
                    last_seen = time.monotonic()
                r = self._reel_reading()
                now = time.monotonic()
                if r.present:
                    last_seen = now
                    hold = ctrl.update(now, r.bar, r.fish, r.width)
                    if r.fish is not None:
                        seen += 1
                        inside += r.bar[0] <= r.fish <= r.bar[1]
                    self._set_hold(hold != bool(rc["invert"]))
                    if self.progress_region:
                        last_progress = progress_fraction(
                            self.cap.grab(self.progress_region), self.cfg["progress"]
                        )
                elif now - last_seen > rc["end_after_missing"]:
                    break
                if now - start > rc["max_duration"]:
                    self.log("Reel took too long, giving up on this one")
                    break
                time.sleep(max(0.0, period - (time.monotonic() - t0)))
        finally:
            self._set_hold(False)
        duration = last_seen - start
        self.last_inside_ratio = inside / seen if seen else 0.0
        if self.progress_region:
            ok = last_progress is not None and last_progress >= self.cfg["progress"]["success_fraction"]
        else:
            # No progress bar set up: the progress bar fills while the fish is in our bar and
            # drains while it is outside, so a reel that kept the fish inside most of the time
            # was a catch, and one that kept losing it was an escape.
            ok = duration >= 0.5 and self.last_inside_ratio >= rc["catch_min_inside"]
        return ok, duration

    # -- main loop -------------------------------------------------------
    def run(self) -> str:
        g = self.cfg["general"]
        target = int(g["target_fish"])
        max_s = float(g["max_minutes"]) * 60
        self.log(
            f"Target: {target or 'unlimited'} fish"
            + (f", time limit {g['max_minutes']} min" if max_s else "")
            + f" | shake: {self.cfg['shake']['mode']}"
        )
        if self.rod:
            self.log(f"Rod: {self.rod['name']} (keep it equipped), "
                     f"lookahead {self.rc['lookahead']:.2f}, deadzone {self.rc['deadzone']:.2f}"
                     + (", auto-tune on" if self.tuner else ""))
        self.log(f"Reel region {self.reel_region}, shake region {self.shake_region}")
        if self.quest:
            self.log(f"Quest: {self.quest.progress()} (stops when {self.quest.stop_when} are done)")
        if self.progress_region:
            self.log(f"Counting catches from the progress bar at {self.progress_region}")
        else:
            self.log("Counting catches from how long the fish stayed in your bar. For exact counts, "
                     "pick the progress bar in `fisch-macro calibrate`.")
        reason = "stopped"
        try:
            for i in range(int(g["start_delay"]), 0, -1):
                self.log(f"Starting in {i}... click into the Roblox window")
                self._sleep(1)
            self.started = time.monotonic()
            while True:
                if target and self.caught >= target:
                    reason = "target reached"
                    break
                if max_s and self.elapsed() >= max_s:
                    reason = "time limit"
                    break
                if self.quest.complete:
                    reason = "quest complete: " + self.quest.progress()
                    break
                if self.black_streak >= 3:
                    reason = "the screen capture is black"
                    self.log("The capture only sees black, so the game isn't visible to the macro. "
                             "Run More → Check setup.")
                    break
                if self.fail_streak >= int(g["max_failed_casts"]):
                    reason = f"{self.fail_streak} casts in a row without a bite"
                    self.log("Too many casts with no reel detected. Check `fisch-macro test-capture`"
                             " and your reel region/colours.")
                    break
                self.cycle()
        except StopRequested:
            reason = "stopped by user"
        finally:
            self._release_all()
        self.finish(reason)
        return reason

    def cycle(self):
        if looks_black(self.cap.grab_monitor()):
            self.black_streak += 1
            self.log("Screen capture is black, not casting")
            self._sleep(1)
            return
        self.black_streak = 0
        if not self._reel_reading().present:
            self.cast()
            if not self.wait_for_bite():
                self.no_bite += 1
                self.fail_streak += 1
                self.log(f"No bite within {self.bite_timeout:.0f}s, recasting")
                return
        self.fail_streak = 0
        self._popup_busy = True
        try:
            ok, dur = self.reel()
        finally:
            self._popup_busy = False
        if dur >= 0.5:
            self._tune(self.last_inside_ratio)
        how = "" if self.progress_region else f", fish in bar {self.last_inside_ratio:.0%}"
        if ok:
            self.caught += 1
            self.rod_caught += 1
            tgt = self.cfg["general"]["target_fish"]
            self.log(f"Caught #{self.caught}{'/' + str(tgt) if tgt else ''}  "
                     f"(reel {dur:.1f}s{how}, {self.rate():.1f} fish/min)")
        else:
            self.escaped += 1
            self.log(f"Fish escaped (reel {dur:.1f}s{how}). Escapes so far: {self.escaped}")
        if self.quest_region:
            self._check_quest(ok)
        self._sleep(self.cfg["general"]["after_catch_delay"])
        self._maybe_rotate_rod()

    def _read_popup(self) -> str:
        qc = self.cfg["quest"]
        self._sleep(qc["read_delay"])
        text = ""
        for i in range(max(1, int(qc["read_tries"]))):
            if i:
                self._sleep(0.3)
            try:
                text = self.ocr(self.cap.grab(self.quest_region))
            except Exception as e:  # tesseract missing, timed out...
                self.log(f"Could not read the catch popup: {e}")
                return ""
            if len(text.strip()) >= 3:
                break
        return text

    def _fresh_lines(self, lines: list[str]) -> list[str]:
        """The catch lines not counted yet. A popup stays up a few seconds and is read several
        times, so a line seen within the last few seconds is the same catch."""
        from .quest import _similar

        now = time.monotonic()
        keep = float(self.cfg["quest"].get("same_popup_seconds", 6.0))
        self._popup_seen = [(t, ts) for t, ts in self._popup_seen if now - ts < keep]
        fresh = []
        used = set()
        for line in lines:
            key = line.lower()
            hit = next((n for n, (t, _ts) in enumerate(self._popup_seen)
                        if n not in used and _similar(t, key) >= 0.85), None)
            if hit is None:
                fresh.append(line)
                self._popup_seen.append((key, now))
                used.add(len(self._popup_seen) - 1)
            else:
                used.add(hit)
                self._popup_seen[hit] = (self._popup_seen[hit][0], now)
        return fresh

    def _poll_popup(self):
        """Between casts, glance at the catch popup now and then: a rod passive (e.g. Polaris
        Serenade) can land a fish at any time, and it counts towards the quest."""
        if (self._popup_busy or not self.quest_region
                or not self.cfg["quest"].get("watch_always", True)):
            return
        now = time.monotonic()
        if now < self._next_popup_poll:
            return
        self._next_popup_poll = now + float(self.cfg["quest"].get("poll_seconds", 2.0))
        from .quest import split_catches

        self._popup_busy = True
        try:
            fresh = self._fresh_lines(split_catches(self.ocr(self.cap.grab(self.quest_region))))
        except Exception:
            fresh = []
        finally:
            self._popup_busy = False
        if fresh:
            self.log("A catch popup showed up between reels (rod passive?)")
            self._record_catches(fresh, True, extra=True)

    def _check_quest(self, ok: bool):
        from .quest import split_catches

        self._popup_busy = True
        try:
            text = self._read_popup()
            if not text:
                if ok:
                    self.log("Catch popup: no text read (check quest.region with `fisch-macro test-ocr`)")
                return
            from .quest import main_catches

            fresh = self._fresh_lines(split_catches(text))
            # Only a new main line counts, not a passive "Extra!" fish that happened to land now.
            if fresh and not ok and fresh[0] in main_catches(text):
                # The game says we caught it: the reel was scored wrong.
                self.escaped -= 1
                self.caught += 1
                self.rod_caught += 1
                ok = True
                self.log("The popup says 'You just caught', so that was a catch after all")
            self._record_catches(fresh[:1], ok)
            if len(fresh) > 1:
                self.log("More than one catch line (rod passive?)")
                self._record_catches(fresh[1:], True, extra=True)
            # Keep watching a moment: a passive's extra line can show up just after the first.
            end = time.monotonic() + float(self.cfg["quest"].get("watch_seconds", 2.5))
            while time.monotonic() < end and not (self.quest and self.quest.complete):
                self._sleep(0.4)
                try:
                    more = self._fresh_lines(split_catches(self.ocr(self.cap.grab(self.quest_region))))
                except Exception:
                    break
                if more:
                    self.log("Another catch line appeared (rod passive?)")
                    self._record_catches(more, True, extra=True)
        finally:
            self._popup_busy = False

    def _record_catches(self, lines: list[str], ok: bool, extra: bool = False):
        for line in lines:
            hits = self.quest.record(line) if self.quest else []
            self.log(f"Catch popup: {line!r}")
            if extra:
                self.caught += 1
                self.rod_caught += 1
            elif hits and not ok:
                # The popup names our fish, so it was a catch after all.
                self.escaped -= 1
                self.caught += 1
                self.rod_caught += 1
                ok = True
                self.log("The popup shows a catch, counting it")
            for t in hits:
                self.log(f"Quest: {t.describe()} {t.caught}/{t.count}{'  DONE' if t.done else ''}")

    def finish(self, reason: str):
        mins = self.elapsed() / 60
        self.log(f"Finished: {reason}. Caught {self.caught}, escaped {self.escaped}, "
                 f"no-bite casts {self.no_bite}, {mins:.1f} min")
        cmd = self.cfg["general"]["on_finish_command"]
        if cmd:
            try:
                subprocess.run(
                    cmd.format(caught=self.caught, minutes=f"{mins:.1f}", reason=reason),
                    shell=True, timeout=30,
                )
            except Exception as e:
                self.log(f"on_finish_command failed: {e}")
