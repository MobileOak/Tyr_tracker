# Tyr Tracker

An unofficial helper for the game Tyr. It watches your screen and:

- **On the loading screen**, shows each player's win/loss record from *your own match history*
  as red text next to their name, like `[13 - 1]`.
- **On the results screen**, saves the match (every player, who won, the map, and the tank you
  played) to a local database, and shows the updated records.

Everything stays on your computer. The only download is the OCR model the first time you run it.

> **Not affiliated with the game's developers.** The tool only takes screenshots of your own
> screen and listens for one hotkey (F9), but some anti-cheat systems dislike screen-capture and
> keyboard-hook tools. Check the game's rules and use it at your own risk.

## What you need

- **Windows 10/11.** The overlay, single-copy guard and hotkey code are Windows-specific.
- **Python 3.** Developed on 3.14. If PyTorch won't install on a very new Python, use 3.12.
- **Game settings:** borderless windowed (not exclusive fullscreen), on your primary monitor,
  at a **16:9** resolution, English interface. Don't run the game as administrator, or the
  F9 hotkey may not work.

## Setup

1. **Get the code** and open a terminal in the project folder.
2. **Create an environment and install the packages** (the download is large because of PyTorch):
   ```
   python -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. **Reference screenshots.** The tracker recognises the loading and results screens by comparing
   them with two screenshots in the project folder:
   - `loading_screen.png`: the loading / tank-pick screen, showing "ALLY TEAM" and "ENEMY TEAM".
   - `end_screen.png`: a results screen, showing VICTORY or DEFEAT and the column icons.

   Take them full-screen at your game's resolution (not cropped). The repo may include examples;
   if the game looks different for you (resolution, language, UI scale, a game update), replace
   them with your own. Check with `python test_detect.py`: each screenshot should be recognised
   as the right screen. (It also tests a `main_menu.png` if you add one, which should be
   recognised as neither.)
4. **Tank pictures (optional).** Without them the tracker still works and saves matches with no
   tank. Each tank is one picture in `tank_refs/`, **named after the tank**: `tank_refs/ROOK.png`,
   `tank_refs/PYRE.png` and so on. To add a tank, drop its picture in and restart the tracker. There's
   no other mapping to edit. The file name is the name shown and stored (letters, digits, spaces, `-`
   and `_`; case doesn't matter). Pictures that can't be used are listed in the log at startup.
   - **From a screenshot:** `python add_tank.py screenshot.png PYRE` cuts the picture from your own row
     on a results screen (`--row N` picks another row, `--enemy` an enemy row).
   - **Starting from scratch:** `make_tank_refs.py` cuts starter pictures from two tank-pick screenshots,
     named by grid position (`L1`, `M4`, `H3` ...). Rename each one to the tank's name.

## Running

From the project folder, with the environment active:

```
python tyr_tracker.py
```

The first start downloads the OCR model and takes a while. Then the console says
`Auto-detect on for loading screen` and `... for end screen`. Play as normal. **Press F9 to quit**
(a "Shutting down..." message appears first). Only one copy can run at a time; a second copy shows
a message and exits.

For a double-click shortcut with no console window, create a shortcut with:

- **Target:** `"<project folder>\.venv\Scripts\pythonw.exe" tyr_tracker.py`
- **Start in:** `<project folder>`

"Start in" matters: every file path is relative, and without it the tracker would create an empty
database in the wrong place. Without a console, messages go to `tyr_tracker.log`.

## What you'll see

- **Loading screen:** "Loading player data...", then red `[wins - losses]` beside every player. They
  stay until the loading screen goes away. Players you've never seen show `[0 - 0]`.
- **Results screen:** the tracker waits for the scoreboard to finish fading in, then shows
  "Saving match data..." and finally
  `Saved match data - VICTORY, 16 players (map WIND VALLEY, tank ROOK)`. A `?` means the map or tank
  couldn't be read. The updated records appear beside each player and stay until you leave the screen.
- Opening an old match from your match history on the results screen saves it too, unless it's
  already recorded.

## Your data

Matches are stored in `tyr_stats.db` (SQLite), created automatically on first run. It contains
other players' names, so don't publish or share it. Records are your own history of
players you've met, nothing more.

## Settings

The settings are at the top of `tyr_tracker.py`. The ones people change most:

| Setting | What it does |
|---|---|
| `KNOWN_MAPS` | Map names used to correct OCR typos. Unlisted maps are learned automatically. |
| `AUTO_LOADING`, `AUTO_END` | Turn the loading-screen or results-screen automation off. |
| `MARK_COLOR`, `MARK_FONT_PX` | Colour and size of the on-screen records. |
| `ENEMY_COLUMN_X`, `ALLY_COLUMN_X` | Where the loading-screen records sit. |
| `QUIT_KEY` | The quit hotkey (default `f9`). |

Positions are measured from 2560x1440 screenshots and scaled for other 16:9 sizes.

## Tools

Run these from the project folder. The ones that change data make a backup copy and ask first.

| Script | What it does |
|---|---|
| `print_database.py` | Win/loss table and statistics. Options: `--last` (newest match), `--matches --limit N`, `--sort games`, `--min-games N`, `--me NAME`, `--no-stats`. |
| `find_similar_names.py` | Finds names that may be the same player misread by the OCR. Pass some text to search: `python find_similar_names.py "some name"`. |
| `delete_match.py N` | Deletes match number N (see `--last` / `--matches`). |
| `sanitize_db.py` | Deletes games whose map isn't in `KNOWN_MAPS`. `--dry-run` only previews. |
| `make_tank_refs.py` | Cuts starter pictures from tank-pick screenshots (named by grid position). |
| `migrate_tank_names.py` | One-time: converts an older `tank_refs/names.json` setup to name-based pictures. |
| `add_tank.py` | Adds one new tank to `tank_refs/` from a results-screen screenshot. |
| `test_detect.py` | Checks whether screenshots are recognised as the loading/results screen. |
| `test_tank.py` | Shows how the tank matcher scores a results-screen screenshot. |

## Troubleshooting

- **Nothing happens:** check `tyr_tracker.log`. If startup says a reference image couldn't be
  loaded, `loading_screen.png` / `end_screen.png` are missing or in the wrong folder.
- **Upgrading from `names.json`:** run `python migrate_tank_names.py` once. It previews the renames and
  database changes, backs up the database, then renames the pictures and updates the stored tanks.
- **"No tank pictures in ..." at startup:** the `tank_refs` folder is missing, empty, or has the
  pictures one folder too deep (`tank_refs\tank_refs\...`).
- **Tank shows `?`:** the log line starting `tank:` says why. If you just played a brand-new tank, it needs a
  picture: see `add_tank.py` above. On a failure the tracker saves
  `debug_results_screen.png` and `debug_tank_row.png` so you can see what it looked at; or run
  `python test_tank.py yourscreenshot.png`.
- **Records don't appear on the game:** the game must be in borderless windowed mode on the primary monitor.
- **F9 does nothing:** the game may be running as administrator; run the tracker the same way.
- **Misread names create duplicate players:** run `python find_similar_names.py` to see which.

## Limitations

- Built and tested on one machine and one account at 2560x1440. Recognising the loading and
  results screens, and the tank matching, also worked on shrunken copies of screenshots (down to
  1280x720), but nobody has run the game at those sizes, and the name reading was not tested there.
- English interface and 16:9 screens only. A game update that moves things around can break the
  positions in `tyr_tracker.py`.
- OCR isn't perfect: expect the odd misread name, especially names with unusual characters
  (kanji, Cyrillic, emoji).
- The tank matcher compares shapes against the pictures in `tank_refs/`. A tank without a
  reference picture, or an unusual skin, is left blank rather than guessed.
