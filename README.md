# Fischy

A Linux auto-fisher for Roblox **Fisch**, with a floating glass menu. It casts, shakes, plays the reel minigame and stops when it hits your fish target, time limit or quest fish.

It works only from **screen pixels and normal mouse/keyboard input**. It never reads, writes or injects into the game's memory. Works on X11 and Wayland, including Roblox running through **Sober**.

<p align="center"><img src="docs/play.png" width="420" alt="Fischy's menu bar with the Play panel open"> <img src="docs/running.png" width="420" alt="Fischy while fishing"></p>

The menu is its own window floating above the game, not part of Roblox. Press **F6** to show or hide it. While fishing it tucks into a small status pill at the top of the screen that clicks pass straight through.

<p align="center"><img src="docs/pill.png" width="360" alt="Status pill while fishing"></p>

---

## Install

One line, nothing to download first:

```bash
curl -fsSL https://raw.githubusercontent.com/jeeplecreeple/fischy/main/install.sh | bash
```

* It asks whether to set up uinput, which is needed on Wayland. Answer **y**, then **log out and back in**. To skip the question, add `-s -- --with-uinput` (or `--no-uinput`) after `bash`.
* Installs into `~/.local/share/fisch-macro` (its own virtualenv) and adds the `fisch-macro` command to `~/.local/bin`.
* Needs Python 3.10+ with venv (`sudo apt install python3-venv` on Debian/Ubuntu).
* **Update:** More → Update in the app, or run the same line again. Your config and tuning are kept.
* **Uninstall:** `curl -fsSL https://raw.githubusercontent.com/jeeplecreeple/fischy/main/uninstall.sh | bash`

From a checkout instead: `git clone https://github.com/jeeplecreeple/fischy && cd fischy && ./install.sh`.

Then open **Fischy** from your app menu. More → *Check setup* shows what was detected and any problems.

## In-game setup (Fisch)

1. **Roblox settings → UI Navigation Toggle: on.** Note its key: usually `\`, which is the **`#` key next to Enter on UK keyboards**. The default `nav_key = "BACKSLASH"` means that physical key. If yours differs, change `shake.nav_key`.
2. Turn **off** *Higher Brightness*, *Higher Saturation* and *Wind Shake* in Fisch's settings. They change the reel colours.
3. Use a rod whose reel minigame has the standard white bar. Special rods recolour the bar; just run `calibrate` again with that rod.
4. Play fullscreen or maximised, and don't move the window after calibrating.
5. Keep the mouse pointer over the Roblox window, and keep Roblox focused while it runs.

## Using the app

Open **Fischy** from your app menu (or run `fischy`). The bar at the top has:

| | |
|---|---|
| **Logo** | Opens or closes the panel |
| **Play** | Live stats (caught, escaped, per minute, time), stop-after and time limits, which rod you're holding, the quest stop, and Start / Pause / Stop |
| **Settings** | Shake mode, auto-tune, calibration, quest fish, rods and hotkeys. Changes save straight away |
| **More** | Check setup, test screenshot, open the config file, update, quit |

**First time:** Settings → Calibrate → *Reel bar and colours*. Start fishing by hand so the reel minigame is on screen when the 6-second countdown ends, then follow the steps. Each step's instructions are in the window's title:

1. Drag a thin box over the reel bar track.
2. Click **your bar** (the light box you move).
3. Click the **fish marker**.
4. *(Recommended)* box the **progress bar** and click its filled part. This makes the catch count exact.
5. *(Optional, click-shake mode only)* box the area where SHAKE buttons appear.

Then press **Start fishing**. The menu hides and you get 5 seconds to click into Roblox.

| Key | Does |
|---|---|
| **F6** | Show / hide the menu |
| **F7** | Pause / resume |
| **F8** | Stop |

Hotkeys work through evdev (when you're in the `input` group) or X11 key grabs. If neither works on your desktop, bind `fisch-macro menu`, `fisch-macro toggle` and `fisch-macro stop` to keyboard shortcuts in your desktop's settings.

The macro also stops on its own when:

* it reaches the stop-after count or time limit, or every quest fish is caught,
* `max_failed_casts` casts in a row get no reel. Something is probably misaligned, so it stops instead of spamming.

<details>
<summary>Terminal commands (optional)</summary>

Everything the app does is also available from a terminal:

```bash
fisch-macro doctor              # what was detected and any problems
fisch-macro calibrate           # reel bar + colours
fisch-macro test-reel           # live tracking readout while you reel by hand (sends no input)
fisch-macro run -n 50 -m 90     # fish without the app: stop after 50 fish or 90 minutes
fisch-macro run --shake click   # click SHAKE buttons instead of UI navigation
fisch-macro pause | resume | stop
```

When a run finishes it runs `on_finish_command` if you set one:

```toml
on_finish_command = "notify-send 'Fisch macro' 'Done: {caught} fish ({reason})'"
```
</details>

## Rods

Each rod can have its own profile with its hotbar key, its own reel colours and its own tuning. In the app: Settings → Rods → **choose the rod from the list** (type to search), check its hotbar key → **Add**, then **Calibrate** next to it. Pick the rod you're holding on the Play panel.

The rod list comes from the [Fischipedia](https://fischipedia.org) wiki. Fischy ships with the rod names. Press **Update** next to *Rod list* (or run `fisch-macro rods --update`) to download the current list, then **every rod's own page** for its stats (lure speed, luck, control, resilience, max kg, passive, price). Rod pages are read 50 at a time, so it only takes a few requests. Any page whose infobox can't be read that way is opened on its own. If Fischipedia can't be reached, it falls back to the old Fandom wiki. A rod's lure speed sets how long the macro waits for a bite before recasting. From a terminal:

```bash
fisch-macro calibrate --rod "Rapid Rod" --key 2   # make a profile and pick its colours
fisch-macro run --rod "Rapid Rod"                 # say which rod you have equipped
fisch-macro rods                                  # list rods and what auto-tune learned
```

* **Auto-tune** (`rods.autotune`, on by default) learns the best `reel.lookahead` and `reel.deadzone` for each rod while you fish. Every few reels it tries a small change and keeps it only if the fish stays in your bar more. What it learns is saved in `~/.config/fisch-macro/tuning.toml` and used next time. `fisch-macro rods --reset-tuning "Rapid Rod"` starts that rod over.
* **Switching:** set `rods.switch_after_catches` or `rods.switch_after_minutes` and the macro rotates through your `[[rod]]` list in order, pressing each rod's key. Start with the `active` rod already equipped, since pressing a rod's key while it's held puts it away.
* Any `[reel]` colour or tuning setting can go in a `[[rod]]` block to override it for that rod.

## Quest stop (stop when you catch a specific fish)

Tell it which fish you want, with any mutations, and it stops once it has caught enough of them. It reads the catch popup with OCR, so it needs Tesseract: `sudo apt install tesseract-ocr` (or your distro's `tesseract` package).

In the app: Settings → Quest stop → type the fish name and mutations, tap the sub-mutations (Big, Giant, Shiny, Sparkling), set how many, **Add**. Then Settings → Calibrate → *Catch popup* once. From a terminal:

```bash
fisch-macro quest add "Pike" --mutation Albino --sub-mutation Shiny --count 2
fisch-macro quest add "Great White Shark"       # any mutation, once
fisch-macro calibrate --catch                     # box where the caught fish's name pops up
fisch-macro test-ocr                              # check it reads the popup while you catch by hand
fisch-macro run                                   # stops when every quest fish is caught
```

* `--mutation` / `-m` and `--sub-mutation` / `-s` (Big, Giant, Shiny, Sparkling) can be repeated. All listed ones must be on the fish. Leave them out to accept any.
* The name matches anywhere in the popup, so `"Pike"` also matches `"Northern Pike"`. Use the full name.
* Words are matched loosely, so a letter or two misread by OCR still counts.
* `quest.stop_when = "any"` stops at the first finished fish instead of all of them.
* `fisch-macro quest` lists them, `quest off` / `quest on` toggles the stop, `quest clear` empties the list. `run --no-quest` ignores it for one run.

## How it works

```
cast (hold LMB) → shake until reel bar appears → reel → count → repeat
```

* **Shake, `navigation` mode (default, most reliable):** turns on Roblox UI navigation, spams Enter on the SHAKE button, then turns navigation off when the reel starts.
* **Shake, `click` mode:** finds white round SHAKE buttons in the shake region and clicks them.
* **Reel:** reads the bar strip about 100 times a second. It finds your bar and the fish by colour, estimates both speeds, and holds or releases left-click to keep the fish near the middle of your bar. Holding pushes your bar right. If it's the other way round for you, set `reel.invert = true`.
* **Counting:** if you picked the progress bar in `calibrate`, a reel counts as a catch only if the bar was at least 85% full when it ended. Without it, the macro estimates: a reel counts if the fish stayed inside your bar at least half the time (`reel.catch_min_inside`). Escapes are logged either way.

## Wayland notes

The app runs its window through XWayland when it can, because Wayland doesn't let apps place an always-on-top window at the top of the screen. The glass looks see-through when your desktop has a compositor (all modern ones do).

| Session | Capture | Input |
|---|---|---|
| X11 | mss | X11 (XTest) or uinput |
| Wayland + Roblox/Sober as an XWayland window | mss | uinput |
| Wayland (Sway, Hyprland, other wlroots) | grim (slower) | uinput |
| GNOME / KDE Wayland | portal (screen sharing) | uinput |

On GNOME and KDE Wayland, ordinary screen grabs only see black, so Fischy uses the desktop's own screen sharing. The first time you start fishing, your desktop asks which screen to share: pick the one Roblox is on. Fischy remembers the choice, so it only asks again if you revoke it. A screen-sharing icon shows in the top bar while it runs.

This needs PyGObject, GStreamer and GStreamer's PipeWire plugin, which most GNOME and KDE installs already have. **More → Check setup** (or `fisch-macro doctor`) says on the `portal:` line whether anything is missing and the command to install it, e.g. on Ubuntu/Debian:

```bash
sudo apt install python3-gi gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-pipewire
```

Run `fisch-macro test-capture` and open `~/fisch-macro-capture.png` to check what the macro sees. `backend.capture` in the config forces one method (`mss`, `grim` or `portal`).

On multi-monitor Wayland setups, `click` shake mode can put clicks in the wrong place. The default `navigation` mode only uses keys and the current pointer position, so it isn't affected.

## Troubleshooting

| Problem | Fix |
|---|---|
| Casts but never reels / "no bite" every time | `fisch-macro test-capture`: is the red box on the reel bar? Run `calibrate` again. |
| Shake does nothing | UI Navigation must be on in Roblox, and `nav_key` must match its key. Try `--shake click`. |
| Bar chases the fish but overshoots | Raise `reel.lookahead` (0.2) or `reel.deadzone` (0.2). |
| Bar jitters / reacts late | Lower `reel.lookahead` (0.08). |
| Bar runs away from the fish | `reel.invert = true` |
| Fish shows as `?` in `test-reel` | Short gaps are fine: the macro keeps predicting the fish for `reel.fish_coast` seconds. If it is `?` most of the time, run `calibrate` again and click right on the fish marker, or raise `fish_tolerance`. |
| Roblox ignores input on Wayland | Needs uinput: run the install line with `bash -s -- --with-uinput`, then log out and back in. Check with `fisch-macro test-input`. |
| `evdev` failed to build | Install gcc + Python headers (the installer prints the command), then run the install line again. |

All settings, with comments: `fisch-macro config --edit`. Reset them: `fisch-macro config --reset`.

## A note on rules

Fisch currently tolerates macros, but sharing them in its official Discord isn't allowed. Roblox's own rules on automation are stricter than the game's. Use this on your own account and at your own risk.
