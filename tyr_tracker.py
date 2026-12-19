import ctypes
import os
import queue
import re
import sqlite3
import threading
import time
import traceback
import hashlib
from datetime import datetime

# Make Windows report real pixel sizes, so overlay coordinates match the screen capture.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

_instance_mutex = None   # held for as long as the program runs


def already_running():
    """True if another copy of the tracker is already running (Windows named mutex).
    Two copies would both react to every screen, and both write to the database."""
    global _instance_mutex
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        _instance_mutex = kernel32.CreateMutexW(None, False, "Local\\TyrTrackerSingleInstance")
        return ctypes.get_last_error() == 183          # ERROR_ALREADY_EXISTS
    except Exception:
        return False                                    # not Windows / can't tell: carry on


if __name__ == "__main__" and already_running():
    try:   # pythonw has no console, so say it in a window
        ctypes.windll.user32.MessageBoxW(
            0, "Tyr Tracker is already running.\n\nPress F9 to stop that copy first.",
            "Tyr Tracker", 0x40)
    except Exception:
        pass
    print("Tyr Tracker is already running - exiting this copy.")
    raise SystemExit(0)

import tkinter as tk

import cv2
import easyocr
import keyboard
import mss
import numpy as np
from rapidfuzz import process, fuzz

# Newer versions of mss renamed mss.mss to mss.MSS (the old name now warns); older ones only have mss.mss
ScreenGrabber = getattr(mss, "MSS", None) or mss.mss

# ---------------- Settings ----------------
QUIT_KEY = "f9"        # stop the program

DB_FILE = "tyr_stats.db"
MATCH_THRESHOLD = 85   # fuzzy name matching, 0-100
UPSCALE = 2            # image enlargement before OCR; 1 is much faster but may misread more
OCR_BATCH = 16         # text boxes recognized per batch
SOLID_CONF = 0.5       # boxes below this are treated as background noise when locating a name
NAME_GAP_REF = 40      # boxes further than this (reference px) from the name are dropped
DEBUG_OCR = False      # True: print every OCR box per row (for tracking down misreads)
ROW_GAP = 20           # blank pixels between stacked rows (after upscaling)
TEST_IMAGE = None      # e.g. "end_screen.png" or "loading_screen.png" to test without the game

MARK_COLOR = "red"
MARK_FONT_PX = 22             # text height at 1440p; scales with your resolution
TOAST_POS = (60, 8)           # where status messages appear (x, y), top-left of screen
RECORD_TOAST_SECONDS = 5
QUIT_TOAST_SECONDS = 2        # how long "Shutting down..." shows before the program exits
OVERLAY_SECONDS = 20          # how long records show if loading-screen auto-detect is off
OVERLAY_MAX_SECONDS = 300     # safety cap: records always vanish after this, even if the watcher misses the exit
MARKS_HIDE_AFTER_MISSES = 2   # hide records after this many checks without the loading screen

# Reference layout for a 2560x1440 screen (scaled automatically for 16:9)
REF_W, REF_H = 2560, 1440

# Victory/defeat screen
BANNER = (1050, 70, 1500, 210)
ALLY_NAMES_X = (370, 730)
ENEMY_NAMES_X = (1850, 2190)
FIRST_ROW_CENTER = 375
ROW_PITCH = 86.3
ROWS = 8
ROW_HALF_HEIGHT = 30

# Loading screen
LOAD_ALLY_X = (296, 700)
LOAD_ENEMY_X = (1900, 2475)
LOAD_FIRST_ROW_CENTER = 234
LOAD_ROW_PITCH = 62.5
LOAD_ROWS = 8
LOAD_HALF_HEIGHT = 28
MARK_GAP = 14                 # pixels between a name and its record text (when not in a column)
ENEMY_COLUMN_X = 1950         # left edge of the enemy record column (reference coords)
ALLY_COLUMN_X = "auto"        # "auto" = column just past the longest ally name; a number = fixed x;
                              # None = right after each name (ragged)
ALLY_COLUMN_MAX_X = 660       # in "auto" mode the column never goes further right than this

# Records shown on the victory/defeat screen after a match is saved
END_ALLY_COLUMN_MAX_X = 620   # ally records start just past the longest name, but no further right than this
                              # (the stat numbers begin around x=740)
END_ENEMY_COLUMN_MIN_X = 1815 # enemy records sit just before the longest name, but no further left than this
                              # (the stat numbers end around x=1800)
END_MARK_WIDTH = 115          # approximate width of one record, used to place the enemy column

# Win rate by map and tank (stored in the my_games table)
KNOWN_MAPS = ["CORE", "DIVIDE", "SCORCH", "WIND VALLEY"]   # seen so far; new maps are learned
NAME_MATCH_MIN = 80                    # how close an OCR reading must be to a known map name (0-100)
MAP_NAME_REGION = (40, 50, 480, 90)    # map name, top-left of the results screen (reference coords)
TANK_REFS_DIR = "tank_refs"            # one picture per tank, named after it: ROOK.png, PYRE.png
MY_TAB_X = (52, 82)                    # the tab at the left of a results-screen row: yellow on your own row
TANK_PICTURE_X = (165, 372)            # the tank picture inside a results-screen row
TANK_MATCH_MIN = 30                    # matching image features needed to call it a match
TANK_MATCH_RATIO = 3.0                 # ...and the best match must beat the runner-up by this factor
TAB_MIN_VALUE = 40                     # how bright (0-255) your yellow tab must be; it is dull on a dimmed row

# Auto-detect the loading screen (shows win/loss records on it)
AUTO_LOADING = True
IMAGE_REF_DIR = "image_refs"           # reference images for auto-detect (small crops, see README)
LOADING_IMAGES = ("ally_label.png", "enemy_label.png")   # the ALLY TEAM / ENEMY TEAM labels
AUTO_POLL_SECONDS = 1.0                    # how often to check the screen
AUTO_DELAY_SECONDS = 1                     # wait after detection so all names have loaded
ALLY_LABEL = (116, 168, 246, 192)          # "ALLY TEAM" text (reference coords)
ENEMY_LABEL = (2302, 168, 2448, 192)       # "ENEMY TEAM" text
LABEL_SEARCH_PAD = (12, 8)                 # how far the live text may drift, x and y
LABEL_MATCH_MIN = 0.75                     # 0-1, higher = stricter

# Auto-detect the victory/defeat screen (saves the match and shows updated records)
AUTO_END = True
END_IMAGES = ("handshake.png", "shield.png")             # the handshake and shield column icons
RECORD_COOLDOWN_SECONDS = 5                # after an end-screen read that errored, wait this long before retrying
SCOREBOARD_AREA = (48, 335, 2512, 1020)   # the table of players on the results screen (reference coords)
SETTLE_INTERVAL = 0.4                      # seconds between the two frames compared while waiting for the fade-in
SETTLE_DIFF_MAX = 1.5                      # frames this alike (average brightness change, 0-255) = fade-in finished
SETTLE_MAX_SECONDS = 6                     # give up waiting after this long and read the screen anyway
AUTO_END_DELAY_SECONDS = 0                 # optional wait before each end-screen read (0 = none)
HANDSHAKE_ICON = (868, 268, 912, 308)      # handshake column icon, ally side (reference coords)
SHIELD_ICON = (989, 268, 1033, 308)        # shield column icon, ally side
ICON_MATCH_MIN = 0.75                      # 0-1, higher = stricter

# ---------------- Logging ----------------
LOG_FILE = "tyr_tracker.log"    # also written when running without a console (pythonw)
_log_lock = threading.Lock()


def log(msg):
    line = f"{datetime.now():%H:%M:%S.%f}"[:-3] + f"  {msg}"
    print(line)
    try:
        with _log_lock, open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


# ---------------- Screen + OCR ----------------
reader = None  # created in main()


def grab_screen():
    if TEST_IMAGE:
        return cv2.imread(TEST_IMAGE)
    with ScreenGrabber() as sct:
        shot = np.array(sct.grab(sct.monitors[1]))  # primary monitor
    return cv2.cvtColor(shot, cv2.COLOR_BGRA2BGR)


def crop(img, x1, y1, x2, y2):
    h, w = img.shape[:2]
    sx, sy = w / REF_W, h / REF_H
    return img[int(y1 * sy):int(y2 * sy), int(x1 * sx):int(x2 * sx)]


def preprocess(region):
    gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
    gray = cv2.resize(gray, None, fx=UPSCALE, fy=UPSCALE, interpolation=cv2.INTER_CUBIC)
    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(4, 4))
    return clahe.apply(gray)


last_banner_text = ""   # what OCR saw in the banner area on the latest read (for the log)


def read_banner(img):
    """VICTORY, DEFEAT or None. Matches fragments, since OCR often garbles a letter or two."""
    global last_banner_text
    results = reader.readtext(preprocess(crop(img, *BANNER)))
    text = " ".join(t for _, t, _ in results).upper()
    last_banner_text = text
    if any(k in text for k in ("VICT", "ICTO", "CTOR", "TORY")):
        return "VICTORY"
    if any(k in text for k in ("DEFE", "EFEA", "FEAT")):
        return "DEFEAT"
    return None


def pick_name_line(items, align, gap_max, tol):
    """items: (y_center, x_min, x_max, text, conf) in OCR-canvas pixels, for one row.
    Returns the boxes that make up the name (the top text line), left to right.
    Weak boxes are ignored when locating the line, and boxes far from the name are dropped,
    so background texture misread as text can't stretch the name or drag it upward."""
    if not items:
        return []
    pool = [it for it in items if it[4] >= SOLID_CONF] or items
    top_y = min(it[0] for it in pool)
    line = [it for it in pool if it[0] - top_y < tol]
    # Chain boxes outward from the edge the name is anchored to (left for allies, right for enemies)
    line.sort(key=lambda it: it[1], reverse=(align == "right"))
    chain = [line[0]]
    for it in line[1:]:
        prev = chain[-1]
        gap = (prev[1] - it[2]) if align == "right" else (it[1] - prev[2])
        if gap > gap_max:
            break
        chain.append(it)
    chain.sort(key=lambda it: it[1])
    return chain


def as_letters(text):
    """Upper-case, with the digits OCR commonly confuses for letters put right (R0OK -> ROOK)."""
    return text.upper().translate(str.maketrans("01", "OI"))


def snap_name(raw, candidates):
    """The closest known name, if it's close enough; otherwise None."""
    if raw and candidates:
        match = process.extractOne(raw, candidates, scorer=fuzz.WRatio)
        if match and match[1] >= NAME_MATCH_MIN:
            return match[0]
    return None


def read_map(img):
    """The map name from the top-left corner of the results screen (e.g. WIND VALLEY), or None."""
    results = reader.readtext(preprocess(crop(img, *MAP_NAME_REGION)))
    parts = sorted((box[0][0], text) for box, text, conf in results if conf >= 0.3)
    text = re.sub(r"[^A-Z ]+", " ", as_letters(" ".join(t for _, t in parts)))
    text = " ".join(text.split())
    return text if len(text) >= 3 else None


# ---------------- Which tank is mine? (picture matching) ----------------
tank_refs = {"features": {}, "images": {}}   # filled by load_tank_refs() at startup
_sift = _clahe = _matcher = None


def picture_features(img):
    """SIFT features of a tank picture (BGR). The same recipe is used for the reference
    pictures and the live ones, so they can be compared."""
    global _sift, _clahe, _matcher
    if _sift is None:
        _sift = cv2.SIFT_create(nfeatures=800)
        _clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(4, 4))
        _matcher = cv2.BFMatcher()
    gray = _clahe.apply(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
    gray = cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    return _sift.detectAndCompute(gray, None)


def load_tank_refs():
    """Loads every .png in tank_refs/. The file name is the tank's name: PYRE.png is the tank
    PYRE, and that's the name stored in the database and shown in the stats. Adding a tank is
    just dropping its picture in and restarting."""
    feats, images = {}, {}
    if os.path.isdir(TANK_REFS_DIR):
        for fn in sorted(os.listdir(TANK_REFS_DIR)):
            stem, ext = os.path.splitext(fn)
            if ext.lower() != ".png":
                continue
            key = " ".join(stem.upper().split())
            if not TANK_NAME_RE.fullmatch(key):
                log(f"tank_refs: skipped {fn} - use letters, digits, spaces, '-' or '_' in the name")
                continue
            if key in feats:
                log(f"tank_refs: skipped {fn} - another picture is already called {key}")
                continue
            img = cv2.imread(os.path.join(TANK_REFS_DIR, fn))
            if img is None:
                log(f"tank_refs: skipped {fn} - could not read it")
                continue
            kp, des = picture_features(img)
            if des is None or len(kp) < 4:
                log(f"tank_refs: skipped {fn} - too little detail to match")
                continue
            feats[key] = (kp, des)
            images[key] = img
    tank_refs["features"], tank_refs["images"] = feats, images
    if feats:
        log(f"Tank pictures: {len(feats)} loaded ({', '.join(sorted(feats))})")
    else:
        log(f"No tank pictures in {os.path.abspath(TANK_REFS_DIR)} - your tank won't be identified")


TANK_NAME_RE = re.compile(r"[A-Z0-9_ -]+")   # what a tank's name may contain (same rule as migrate_tank_names.py)


def tank_label(key):
    """The name shown for a tank. The picture's file name is the name, so it's the key itself."""
    return key


def row_tab_colors(img):
    """Median (hue, saturation, value) of the left-hand tab of each of your team's 8 rows."""
    out = []
    for i in range(ROWS):
        cy = FIRST_ROW_CENTER + i * ROW_PITCH
        tab = ref_region(img, (MY_TAB_X[0], int(cy - 30), MY_TAB_X[1], int(cy + 30)))
        h, s, v = (float(np.median(c)) for c in cv2.split(cv2.cvtColor(tab, cv2.COLOR_BGR2HSV)))
        out.append((h, s, v))
    return out


def is_my_tab(h, s, v):
    """Yellow: the tab (and name) of your own row."""
    return 15 <= h <= 40 and s > 100 and v > TAB_MIN_VALUE


def tank_picture(img, row):
    """The tank picture in row `row` (0-7) of the results screen, at reference size."""
    cy = FIRST_ROW_CENTER + row * ROW_PITCH
    return ref_region(img, (TANK_PICTURE_X[0], int(cy - 40), TANK_PICTURE_X[1], int(cy + 40)))


def match_score(live, ref):
    """How many image features of the live picture line up with a reference picture."""
    (kq, dq), (kt, dt) = live, ref
    if dq is None or len(kq) < 4:
        return 0
    pairs = _matcher.knnMatch(dq, dt, k=2)
    good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < 0.75 * p[1].distance]
    if len(good) < 4:
        return 0
    _, inliers = cv2.estimateAffinePartial2D(
        np.float32([kq[m.queryIdx].pt for m in good]),
        np.float32([kt[m.trainIdx].pt for m in good]),
        method=cv2.RANSAC, ransacReprojThreshold=6)
    return int(inliers.sum()) if inliers is not None else 0


def rank_tanks(picture):
    """[(score, tank key)] for every reference tank, best first."""
    live = picture_features(picture)
    return sorted(((match_score(live, f), k) for k, f in tank_refs["features"].items()),
                  reverse=True)


def is_clear_match(scores):
    best = scores[0][0]
    second = scores[1][0] if len(scores) > 1 else 0
    return best >= TANK_MATCH_MIN and best >= TANK_MATCH_RATIO * max(second, 1)


def save_tank_debug(img, picture=None, scores=None):
    """Writes what the matcher saw to disk so a failure can be looked at: the whole screen,
    and your tank picture next to the two closest reference pictures."""
    try:
        cv2.imwrite("debug_results_screen.png", img)
        saved = ["debug_results_screen.png"]
        if picture is not None and scores:
            tiles = [cv2.resize(picture, (414, 160))]
            cv2.putText(tiles[0], "your row", (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                        (255, 255, 255), 2, cv2.LINE_AA)
            for score, key in scores[:2]:
                ref = cv2.resize(tank_refs["images"][key], (360, 160))
                cv2.putText(ref, f"{key} ({score})", (8, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.8,
                            (255, 255, 255), 2, cv2.LINE_AA)
                tiles.append(ref)
            cv2.imwrite("debug_tank_row.png", np.hstack(tiles))
            saved.append("debug_tank_row.png")
        log("tank: saved " + " and ".join(saved) + " for inspection")
    except Exception:
        traceback.print_exc()


def identify_my_tank(img):
    """Which tank you played, from the picture in your own row of the results screen.
    Returns the tank's key, or None if it can't be told apart with confidence. When it can't,
    the log says why and the screen is saved as debug_results_screen.png."""
    if not tank_refs["features"]:
        return None
    colors = row_tab_colors(img)
    hits = [i for i, c in enumerate(colors) if is_my_tab(*c)]
    if len(hits) != 1:
        log(f"tank: expected one row with a yellow tab, found {len(hits)} {[i + 1 for i in hits]}. "
            "Tab colours (row: hue/saturation/value): "
            + "; ".join(f"{i + 1}: {h:.0f}/{s:.0f}/{v:.0f}" for i, (h, s, v) in enumerate(colors)))
        save_tank_debug(img)
        return None
    row = hits[0]
    picture = tank_picture(img, row)
    scores = rank_tanks(picture)
    ok = is_clear_match(scores)
    log(f"tank: your row is #{row + 1}; top matches "
        + ", ".join(f"{k}={s}" for s, k in scores[:3])
        + " -> " + ("accepted" if ok else "not clear enough, left empty"))
    if not ok:
        save_tank_debug(img, picture, scores)
    return scores[0][1] if ok else None


def read_rows(img, specs, aligns, skip_tag_only):
    """specs: one (x1, top, x2, bottom) per row, in reference coordinates.
    aligns: "left" or "right" per row, i.e. which edge the player's name is anchored to.
    Runs OCR once over all rows stacked into a single image.
    Returns a list the same length as specs: a dict
    {"name", "x_min", "x_max", "y"} in reference coordinates, or None."""
    t0 = time.time()
    h, w = img.shape[:2]
    sx, sy = w / REF_W, h / REF_H

    strips = [preprocess(crop(img, *s)) for s in specs]
    row_h = min(s.shape[0] for s in strips)
    width = max(s.shape[1] for s in strips)
    pitch = row_h + ROW_GAP

    canvas = np.zeros((pitch * len(strips), width), np.uint8)
    for i, s in enumerate(strips):
        canvas[i * pitch:i * pitch + row_h, :s.shape[1]] = s[:row_h]

    per_row = [[] for _ in strips]
    for box, text, conf in reader.readtext(canvas, batch_size=OCR_BATCH):
        if conf < 0.3:
            continue
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        y_center = (min(ys) + max(ys)) / 2
        i = int(y_center // pitch)
        if 0 <= i < len(strips):
            per_row[i].append((y_center - i * pitch, min(xs), max(xs), text, conf))

    tol = 12.5 * UPSCALE                   # boxes this close to the top line are part of the name
    gap_max = NAME_GAP_REF * UPSCALE * sx  # in OCR-canvas pixels
    results = []
    for n, (spec, align, items) in enumerate(zip(specs, aligns, per_row)):
        line = pick_name_line(items, align, gap_max, tol)
        if DEBUG_OCR:
            kept = {id(it) for it in line}
            print(f"  row {n} ({align}):")
            for it in sorted(items, key=lambda it: (it[0], it[1])):
                print(f"    {'KEPT' if id(it) in kept else 'drop'} y={it[0]:.0f} "
                      f"x={it[1]:.0f}-{it[2]:.0f} conf={it[4]:.2f} {it[3]!r}")
        if not line:
            results.append(None)
            continue
        name = " ".join(it[3] for it in line).strip(" :|")
        if not name or (skip_tag_only and name.startswith("[")):
            results.append(None)
            continue
        ys = sorted(it[0] for it in line)
        name_y = ys[len(ys) // 2]          # median, so one odd box can't shift it
        results.append({
            "name": name,
            "x_min": spec[0] + line[0][1] / UPSCALE / sx,
            "x_max": spec[0] + max(it[2] for it in line) / UPSCALE / sx,
            "y": spec[1] + name_y / UPSCALE / sy,
        })
    print(f"OCR: {len(specs)} rows in {time.time() - t0:.1f}s")
    return results


def read_team(img, x_range, align):
    specs = []
    for i in range(ROWS):
        cy = FIRST_ROW_CENTER + i * ROW_PITCH
        specs.append((x_range[0], cy - ROW_HALF_HEIGHT, x_range[1], cy + ROW_HALF_HEIGHT))
    infos = read_rows(img, specs, [align] * len(specs), skip_tag_only=True)
    return [info for info in infos if info]      # each: name, x_min, x_max, y


# ---------------- Database ----------------
def open_db():
    # Each thread opens its own connection (SQLite connections are thread-bound)
    con = sqlite3.connect(DB_FILE)
    con.execute("""CREATE TABLE IF NOT EXISTS matches (
                       id INTEGER PRIMARY KEY, played_at TEXT,
                       result TEXT, signature TEXT)""")
    con.execute("""CREATE TABLE IF NOT EXISTS entries (
                       match_id INTEGER, name TEXT, side TEXT, won INTEGER)""")
    con.execute("""CREATE TABLE IF NOT EXISTS games_recorded (
                       game_hash TEXT PRIMARY KEY, match_id INTEGER, recorded_at TEXT)""")
    # One row per saved match, from the recorder's point of view: which map, which tank, win or loss.
    # map/tank are NULL when they couldn't be read.
    con.execute("""CREATE TABLE IF NOT EXISTS my_games (
                       match_id INTEGER PRIMARY KEY, played_at TEXT,
                       map TEXT, tank TEXT, won INTEGER)""")
    return con


def init_db():
    """Makes sure the database and every table exist. On a brand-new install this creates
    a fresh empty database; an existing one is left as it is (and gains any missing table)."""
    existed = os.path.exists(DB_FILE)
    con = open_db()
    count = con.execute("SELECT COUNT(*) FROM matches").fetchone()[0]
    con.close()
    where = os.path.abspath(DB_FILE)
    log(f"Database {where}: " + (f"opened ({count} matches)" if existed
                                 else "not found - created a new, empty one"))


def distinct_values(con, column):
    """Maps or tanks already stored in my_games (column is 'map' or 'tank')."""
    return [r[0] for r in con.execute(
        f"SELECT DISTINCT {column} FROM my_games WHERE {column} IS NOT NULL")]


def known_names(con):
    return [r[0] for r in con.execute("SELECT DISTINCT name FROM entries")]


def canonical(raw, known):
    """Snap to an existing name if close enough; otherwise it's a new name."""
    if known:
        match = process.extractOne(raw, known, scorer=fuzz.WRatio)
        if match and match[1] >= MATCH_THRESHOLD:
            return match[0]
    return raw


def win_loss(con, name):
    wins, total = con.execute(
        "SELECT COALESCE(SUM(won), 0), COUNT(*) FROM entries WHERE name = ?",
        (name,)).fetchone()
    return wins, total - wins


# ---------------- Actions ----------------

def game_hash(names):
    """Returns (signature, hash). Same players in any order give the same hash."""
    signature = "|".join(sorted(names))
    return signature, hashlib.sha256(signature.encode("utf-8")).hexdigest()


def backfill_games_recorded(con):
    """Registers matches saved before games_recorded existed."""
    rows = con.execute(
        """SELECT id, played_at, signature FROM matches
           WHERE id NOT IN (SELECT match_id FROM games_recorded)""").fetchall()
    for match_id, played_at, signature in rows:
        ghash = hashlib.sha256(signature.encode("utf-8")).hexdigest()
        con.execute("INSERT OR IGNORE INTO games_recorded VALUES (?, ?, ?)",
                    (ghash, match_id, played_at))
    con.commit()


def end_marks(con, placed):
    """Records for the results screen: [(x, y, text, anchor)] in reference coordinates.
    placed: [(info, side, name)] where info has x_min, x_max and y of the name on screen."""
    ally_ends = [i["x_max"] for i, s, _ in placed if s == "ally"]
    enemy_starts = [i["x_min"] for i, s, _ in placed if s == "enemy"]
    ally_x = (min(max(ally_ends) + MARK_GAP, END_ALLY_COLUMN_MAX_X)
              if ally_ends else END_ALLY_COLUMN_MAX_X)
    enemy_x = (max(min(enemy_starts) - MARK_GAP - END_MARK_WIDTH, END_ENEMY_COLUMN_MIN_X)
               if enemy_starts else END_ENEMY_COLUMN_MIN_X)
    marks = []
    for info, side, name in placed:
        wins, losses = win_loss(con, name)      # includes the match that was just saved
        marks.append((ally_x if side == "ally" else enemy_x, info["y"],
                      f"[{wins} - {losses}]", "w"))
    return marks


def record_match(img, on_start=None):
    """Returns (message, marks). marks is the list of updated records to draw on the
    results screen, or None when nothing new was saved.
    on_start, if given, is called once the VICTORY/DEFEAT banner has been recognised."""
    result = read_banner(img)
    if result is None:
        return "Not on a VICTORY/DEFEAT screen - nothing recorded", None
    if on_start:
        on_start()

    teams = (("ally", read_team(img, ALLY_NAMES_X, "left")),
             ("enemy", read_team(img, ENEMY_NAMES_X, "right")))

    con = open_db()
    backfill_games_recorded(con)
    known = known_names(con)
    entries = []  # (name, side, won)
    placed = []   # (info, side, name), for positioning the records on screen
    for side, infos in teams:
        won = 1 if (side == "ally") == (result == "VICTORY") else 0
        for info in infos:
            name = canonical(info["name"], known)
            known.append(name)
            entries.append((name, side, won))
            placed.append((info, side, name))

    signature, ghash = game_hash([n for n, _, _ in entries])
    if con.execute("SELECT 1 FROM games_recorded WHERE game_hash = ?", (ghash,)).fetchone():
        con.close()
        return "Already recorded this match", None

    # Map and tank, both from this screen. Neither may ever stop the match from being saved.
    try:
        raw_map = read_map(img)
    except Exception:
        traceback.print_exc()
        raw_map = None
    map_name = (snap_name(raw_map, sorted(set(KNOWN_MAPS) | set(distinct_values(con, "map"))))
                or raw_map) if raw_map else None
    try:
        tank = identify_my_tank(img)
    except Exception:
        traceback.print_exc()
        tank = None

    now = datetime.now().isoformat(timespec="seconds")
    cur = con.execute("INSERT INTO matches (played_at, result, signature) VALUES (?, ?, ?)",
                      (now, result, signature))
    con.executemany("INSERT INTO entries VALUES (?, ?, ?, ?)",
                    [(cur.lastrowid, n, s, w) for n, s, w in entries])
    con.execute("INSERT INTO games_recorded VALUES (?, ?, ?)", (ghash, cur.lastrowid, now))
    con.execute("INSERT INTO my_games VALUES (?, ?, ?, ?, ?)",
                (cur.lastrowid, now, map_name, tank, 1 if result == "VICTORY" else 0))
    con.commit()
    marks = end_marks(con, placed)
    con.close()
    detail = f"map {map_name or '?'}, tank {tank_label(tank) if tank else '?'}"
    return f"Saved match data - {result}, {len(entries)} players ({detail})", marks


def read_loading_players(img):
    """Read both teams on the loading screen in a single OCR pass.
    Returns [{"name", "side", "x_min", "x_max", "y"}] in 2560x1440 reference coordinates."""
    specs, sides = [], []
    for side, (x1, x2) in (("ally", LOAD_ALLY_X), ("enemy", LOAD_ENEMY_X)):
        for i in range(LOAD_ROWS):
            cy = LOAD_FIRST_ROW_CENTER + i * LOAD_ROW_PITCH
            specs.append((x1, cy - LOAD_HALF_HEIGHT, x2, cy + LOAD_HALF_HEIGHT))
            sides.append(side)
    # skip_tag_only=False because real names can start with "[" (e.g. "[moist] PigShark")
    aligns = ["left" if s == "ally" else "right" for s in sides]
    infos = read_rows(img, specs, aligns, skip_tag_only=False)
    return [{"name": info["name"], "side": side, "x_min": info["x_min"],
             "x_max": info["x_max"], "y": info["y"]}
            for side, info in zip(sides, infos) if info]


def build_marks(img):
    """Returns (marks, status). marks = [(x, y, text, anchor)] in reference coordinates."""
    players = read_loading_players(img)
    print("Loading screen read:", [(p["side"], p["name"]) for p in players])
    if not players:
        return None, "No players found - is this the loading screen?"
    # Ally column: left edge of the records, or None to follow each name
    ally_x = None
    if ALLY_COLUMN_X == "auto":
        ends = [p["x_max"] for p in players if p["side"] == "ally"]
        if ends:
            ally_x = min(max(ends) + MARK_GAP, ALLY_COLUMN_MAX_X)
    elif ALLY_COLUMN_X is not None:
        ally_x = ALLY_COLUMN_X

    con = open_db()
    known = known_names(con)
    marks = []
    for p in players:
        name = canonical(p["name"], known)
        wins, losses = win_loss(con, name)
        text = f"[{wins} - {losses}]"
        if p["side"] == "ally":
            x = p["x_max"] + MARK_GAP if ally_x is None else ally_x
        else:
            # Fixed column, left of the names in both enemy layouts (the names shift left
            # once everyone has picked a tank, so anchoring to a name would overlap later)
            x = ENEMY_COLUMN_X
        marks.append((x, p["y"], text, "w"))
    con.close()
    return marks, f"{len(marks)} players"


# ---------------- Overlay (tkinter) ----------------
KEY = "#010101"  # colour that becomes see-through in the marks window


def make_click_through(win):
    """Let mouse clicks pass through the overlay to the game."""
    try:
        user32 = ctypes.windll.user32
        win.update_idletasks()
        hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
        GWL_EXSTYLE = -20
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        # LAYERED | TRANSPARENT | TOOLWINDOW | NOACTIVATE
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | 0x80000 | 0x20 | 0x80 | 0x08000000)
    except Exception:
        traceback.print_exc()


class Overlay:
    def __init__(self, ui_queue):
        self.q = ui_queue

        # Small status window (toast); this is the main Tk window
        self.root = tk.Tk()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.85)
        self.toast = tk.Label(self.root, justify="left", anchor="w",
                              font=("Consolas", 16, "bold"),
                              fg="white", bg="#101820", padx=14, pady=10)
        self.toast.pack()
        self.root.geometry(f"+{TOAST_POS[0]}+{TOAST_POS[1]}")
        self.root.withdraw()

        # Full-screen transparent window for the red records
        self.sw = self.root.winfo_screenwidth()
        self.sh = self.root.winfo_screenheight()
        self.marks = tk.Toplevel(self.root)
        self.marks.overrideredirect(True)
        self.marks.attributes("-topmost", True)
        self.marks.configure(bg=KEY)
        self.marks.attributes("-transparentcolor", KEY)
        self.marks.geometry(f"{self.sw}x{self.sh}+0+0")
        self.canvas = tk.Canvas(self.marks, bg=KEY, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.marks.withdraw()

        self.toast_job = None
        self.marks_job = None
        self.quitting = False
        self.marks_active = False      # records are meant to be on screen (even if briefly hidden)
        self.root.after(100, self.poll)

    def hide_all(self):
        for job in (self.toast_job, self.marks_job):
            if job:
                self.root.after_cancel(job)
        self.toast_job = self.marks_job = None
        self.marks_active = False
        self.root.withdraw()
        self.marks.withdraw()

    def show_toast(self, text, seconds):
        if self.toast_job:
            self.root.after_cancel(self.toast_job)
        self.toast.config(text=text)
        self.root.deiconify()
        self.toast_job = self.root.after(int(seconds * 1000), self.root.withdraw)

    def show_marks(self, marks, seconds):
        if self.marks_job:
            self.root.after_cancel(self.marks_job)
        sx, sy = self.sw / REF_W, self.sh / REF_H
        font = ("Consolas", -max(10, int(MARK_FONT_PX * sy)), "bold")  # negative = pixels
        self.canvas.delete("all")
        for x, y, text, anchor in marks:
            self.canvas.create_text(x * sx, y * sy, text=text, anchor=anchor,
                                    fill=MARK_COLOR, font=font)
        self.marks_active = True
        self.marks.deiconify()
        self.marks.attributes("-topmost", True)
        make_click_through(self.marks)
        self.marks_job = self.root.after(int(seconds * 1000), self.hide_marks)

    def hide_marks(self):
        if self.marks_job:
            self.root.after_cancel(self.marks_job)
            self.marks_job = None
        self.marks_active = False
        self.marks.withdraw()

    def hide_toast(self):
        if self.toast_job:
            self.root.after_cancel(self.toast_job)
            self.toast_job = None
        self.root.withdraw()

    def poll(self):
        try:
            while True:
                kind, payload, seconds = self.q.get_nowait()
                if kind == "quit":
                    if not self.quitting:
                        self.quitting = True
                        self.marks.withdraw()
                        self.show_toast("Shutting down...", QUIT_TOAST_SECONDS)
                        # destroy() ends mainloop(), so main() returns and the program exits
                        self.root.after(int(QUIT_TOAST_SECONDS * 1000), self.root.destroy)
                    return   # stop polling; nothing else should draw while shutting down
                elif kind == "hide":
                    self.hide_all()
                elif kind == "hide_marks":
                    self.hide_marks()
                elif kind == "hide_toast":
                    self.hide_toast()
                elif kind == "peek_hide":          # out of the way for a screenshot...
                    if self.marks_active:
                        self.marks.withdraw()
                elif kind == "peek_restore":       # ...and back again
                    if self.marks_active:
                        self.marks.deiconify()
                        self.marks.attributes("-topmost", True)
                        make_click_through(self.marks)
                elif kind == "toast":
                    self.show_toast(payload, seconds)
                elif kind == "marks":
                    self.show_marks(payload, seconds)
        except queue.Empty:
            pass
        self.root.after(100, self.poll)

    def run(self):
        self.root.mainloop()


# ---------------- Auto-detect the loading screen ----------------
def ref_region(img, box):
    """Crop a reference-coordinate box, resized to its reference size so scaling doesn't matter."""
    x1, y1, x2, y2 = box
    part = crop(img, x1, y1, x2, y2)
    return cv2.resize(part, (x2 - x1, y2 - y1), interpolation=cv2.INTER_AREA)


def label_template(ref_img, box):
    return cv2.cvtColor(ref_region(ref_img, box), cv2.COLOR_BGR2GRAY)


def label_score(img, box, template):
    """Best match (0-1) of the template within a small window around where it should be."""
    px, py = LABEL_SEARCH_PAD
    x1, y1, x2, y2 = box
    window = cv2.cvtColor(ref_region(img, (x1 - px, y1 - py, x2 + px, y2 + py)),
                          cv2.COLOR_BGR2GRAY)
    score = float(cv2.matchTemplate(window, template, cv2.TM_CCOEFF_NORMED).max())
    return score if np.isfinite(score) else 0.0


def all_match(img, boxes, templates, minimum):
    return all(label_score(img, box, tpl) >= minimum for box, tpl in zip(boxes, templates))


def load_templates(files, boxes):
    """Templates from image_ref/: one small picture per label or icon, in grayscale, sized to the
    box the matcher expects (the box is in reference coordinates, so it scales for any screen).
    Returns None, and logs why, if a file is missing or unreadable."""
    out = []
    for fn, box in zip(files, boxes):
        path = os.path.join(IMAGE_REF_DIR, fn)
        img = cv2.imread(path)
        if img is None:
            log(f"image_ref: could not load {path} - auto-detect for it is off")
            return None
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        out.append(cv2.resize(gray, (box[2] - box[0], box[3] - box[1]), interpolation=cv2.INTER_AREA))
    return out


def is_loading_screen(img, templates):
    return all_match(img, (ALLY_LABEL, ENEMY_LABEL), templates, LABEL_MATCH_MIN)


def is_end_screen(img, templates):
    return all_match(img, (HANDSHAKE_ICON, SHIELD_ICON), templates, ICON_MATCH_MIN)


class AutoTrigger:
    """Watches for one screen and submits `job` when it sees it.
    repeat=False: fires once per appearance; re-arms after the screen has been gone ~3 checks.
    repeat=True:  submits on every check while the screen is up, unless a job is already
                  queued or running, or the job has marked this visit as done
                  (auto_state["done"]); the first check without the screen clears that.
    key:          if set, screen_state[key] is kept up to date (True while the screen is up).
    on_gone:      called once when the screen has been missing for `gone_after` checks."""

    def __init__(self, label, check, job, delay, repeat=False, key=None,
                 on_gone=None, gone_after=2):
        self.label, self.check, self.job, self.delay, self.repeat = label, check, job, delay, repeat
        self.key, self.on_gone, self.gone_after = key, on_gone, gone_after
        self.armed = True
        self.absent = 0


def watcher(triggers):
    while True:
        time.sleep(AUTO_POLL_SECONDS)
        try:
            img = grab_screen()          # one screenshot per poll, shared by all triggers
        except Exception:
            continue
        for t in triggers:
            try:
                on = t.check(img)
            except Exception:
                continue
            if t.key:
                screen_state[t.key] = on
            if on:
                t.absent = 0
                if t.repeat:
                    if not auto_state["done"] and time.time() >= auto_state["next_ok"]:
                        if submit(t.job, only_if_idle=True):
                            log(f"{t.label} on screen -> {t.job}")
                elif t.armed and is_idle():
                    t.armed = False
                    log(f"{t.label} detected, waiting before reading...")
                    time.sleep(t.delay)
                    try:
                        still_there = t.check(grab_screen())
                    except Exception:
                        still_there = False
                    if still_there and submit(t.job, only_if_idle=True):
                        log(f"{t.label} -> {t.job}")
                    else:
                        t.armed = True   # screen went away, or another read is running: try again
                    break                # the screenshot is stale after waiting; re-poll
            else:
                t.absent += 1
                if t.on_gone and t.absent == t.gone_after:
                    t.on_gone()          # fires once per absence
                if t.repeat:
                    auto_state["msg"] = None     # screen gone: next visit reports afresh
                    auto_state["next_ok"] = 0.0  # ...and starts without any cooldown
                    auto_state["done"] = False   # a different screen was seen: look for a new match again
                    auto_state["visit"] += 1     # lets a slow read tell that its visit is over
                    auto_state["fails"] = 0
                elif t.absent >= 3:              # gone for ~3 checks: ready for the next one
                    t.armed = True


# ---------------- Wiring ----------------
jobs = queue.Queue()
ui_queue = queue.Queue()

pending = 0                          # jobs queued or running
pending_lock = threading.Lock()
auto_state = {"msg": None,           # last message shown for the auto end-screen read
              "next_ok": 0.0,       # time before which no new end-screen read may start
              "done": False,        # this visit to the results screen has been read; wait for it to be left
              "visit": 0,           # bumped whenever the results screen is seen to be gone
              "fails": 0}           # unreadable-banner attempts during this visit
screen_state = {"loading": False,    # watcher: is the loading screen up right now?
                "loading_watched": False,   # is the watcher checking for it at all?
                "end": False,        # watcher: is the results screen up right now?
                "end_watched": False,       # is the watcher checking for it at all?
                "marks_up": False}   # are records currently drawn on screen?


def submit(job, only_if_idle=False):
    """Queue a job. With only_if_idle, the idle check and the claim happen together, so two
    callers can never both get a job in. Returns True if queued."""
    global pending
    with pending_lock:
        if only_if_idle and pending:
            return False
        pending += 1
    jobs.put(job)
    return True


def is_idle():
    return pending == 0


def hide_all_msg():
    """Hide the toast and the records."""
    screen_state["marks_up"] = False
    ui_queue.put(("hide", None, 0))


def hide_marks_msg():
    """Hide just the records."""
    screen_state["marks_up"] = False
    ui_queue.put(("hide_marks", None, 0))


def show_marks_msg(marks, seconds):
    screen_state["marks_up"] = True
    ui_queue.put(("marks", marks, seconds))


def show_end_marks(marks):
    """Draw the updated records on the results screen, unless the screen has already gone."""
    watched = screen_state["end_watched"]
    if watched and not screen_state["end"]:
        print("Results screen already gone - not showing records")
        return
    # With the watcher running, records stay until it sees the screen go away
    show_marks_msg(marks, OVERLAY_MAX_SECONDS if watched else OVERLAY_SECONDS)


def grab_clean():
    """Screenshot with the records hidden for a moment. Otherwise the red text would be
    OCR'd as part of the names and could get a bogus match saved."""
    if not screen_state["marks_up"]:
        return grab_screen()
    ui_queue.put(("peek_hide", None, 0))
    time.sleep(0.3)
    img = grab_screen()
    ui_queue.put(("peek_restore", None, 0))
    return img


def scoreboard_signature(img):
    """A small grayscale picture of the scoreboard, for telling whether it is still changing."""
    part = cv2.cvtColor(crop(img, *SCOREBOARD_AREA), cv2.COLOR_BGR2GRAY)
    return cv2.resize(part, (128, 36), interpolation=cv2.INTER_AREA).astype(np.float32)


def wait_for_scoreboard(img):
    """The results screen fades in over a second or two. The icons and the VICTORY banner are
    recognisable almost at once, but the scoreboard is nearly invisible at first, and reading it
    then gives garbled names and no tank. So wait until two frames in a row look the same.
    Returns the settled frame."""
    started = time.time()
    previous = scoreboard_signature(img)
    while True:
        time.sleep(SETTLE_INTERVAL)
        img = grab_clean()
        current = scoreboard_signature(img)
        change = float(np.abs(current - previous).mean())
        if change < SETTLE_DIFF_MAX:
            log(f"results screen settled after {time.time() - started:.1f}s")
            return img
        previous = current
        if time.time() - started > SETTLE_MAX_SECONDS:
            log(f"results screen still changing after {SETTLE_MAX_SECONDS}s - reading it anyway")
            return img


def run_auto_record():
    """End screen spotted by the watcher. It keeps trying (about once a second) until it gets
    a conclusive read, because the screen may still be fading in. After a conclusive read
    (saved, or already recorded) it stops until some other screen has been seen."""
    if AUTO_END_DELAY_SECONDS:
        time.sleep(AUTO_END_DELAY_SECONDS)
    visit = auto_state["visit"]          # which visit to the results screen this read belongs to
    first = auto_state["msg"] is None
    if first and screen_state["marks_up"]:
        # Records left over from the previous match (we came back before they timed out)
        hide_marks_msg()
        time.sleep(0.3)
    img = wait_for_scoreboard(grab_clean())
    start_toast = (lambda: ui_queue.put(("toast", "Saving match data...", 60))) if first else None
    try:
        message, marks = record_match(img, on_start=start_toast)
    except Exception as e:
        traceback.print_exc()
        message, marks = f"Error: {e}", None
    if message.startswith("Not on a"):
        # Banner not readable yet (screen may still be fading in); the watcher retries.
        auto_state["fails"] += 1
        n = auto_state["fails"]
        if n in (1, 3):
            log(f"results screen detected but the banner is unreadable (attempt {n}); "
                f"OCR saw: {last_banner_text!r}")
        if n == 3:
            ui_queue.put(("toast", "Results screen found, but the VICTORY/DEFEAT banner "
                                   "couldn't be read - match not saved", 10))
            try:
                cv2.imwrite("debug_end_screen.png", img)
                log("saved debug_end_screen.png so the screen can be inspected")
            except Exception:
                pass
        return
    log(f"end screen read: {message}")

    # If the screen was left while we were busy, this read belongs to a finished visit:
    # it must not touch the state of the next one or draw anything over it.
    same_visit = auto_state["visit"] == visit
    if same_visit:
        auto_state["fails"] = 0
        auto_state["next_ok"] = time.time() + RECORD_COOLDOWN_SECONDS   # retry spacing after an error
        if not message.startswith("Error"):
            auto_state["done"] = True    # conclusive: don't read again until the screen has been left
    prev = (auto_state["msg"] or "") if same_visit else ""
    if message.startswith("Already recorded") and prev.startswith("Saved"):
        return   # we just saved this match; don't replace that message with "Already recorded"
    if first or message != auto_state["msg"]:
        ui_queue.put(("toast", message, RECORD_TOAST_SECONDS))
    if marks and same_visit:
        show_end_marks(marks)
    if same_visit:
        auto_state["msg"] = message


def worker():
    global pending
    while True:
        cmd = jobs.get()
        started = time.time()
        log(f"job start: {cmd}")
        try:
            if cmd == "auto_record":
                run_auto_record()
                continue
            # Loading screen: hide our own overlays first so they don't end up in the screenshot
            hide_all_msg()
            time.sleep(0.3)
            img = grab_screen()
            ui_queue.put(("toast", "Loading player data...", 60))
            marks, status = build_marks(img)
            watched = screen_state["loading_watched"]
            if marks and watched and not screen_state["loading"]:
                # OCR took longer than the loading screen stayed up
                log("Loading screen already gone - not showing records")
                hide_all_msg()
            elif marks:
                # With the watcher running, records stay until it sees the screen go away
                ui_queue.put(("hide_toast", None, 0))     # remove "Loading player data..."
                show_marks_msg(marks, OVERLAY_MAX_SECONDS if watched else OVERLAY_SECONDS)
            else:
                ui_queue.put(("toast", status, 6))
        except Exception as e:
            traceback.print_exc()
            ui_queue.put(("toast", f"Error: {e}", 8))
        finally:
            with pending_lock:
                pending -= 1
            log(f"job done: {cmd} ({time.time() - started:.1f}s)")


def main():
    global reader
    if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 1_000_000:
        os.remove(LOG_FILE)              # keep the log small
    log(f"Tyr Tracker started (process {os.getpid()}). Loading OCR models (takes a few seconds)...")
    reader = easyocr.Reader(["en"], verbose=False)
    reader.readtext(np.zeros((64, 256), np.uint8))   # warm-up so the first read isn't slow

    init_db()
    load_tank_refs()

    threading.Thread(target=worker, daemon=True).start()
    keyboard.add_hotkey(QUIT_KEY, lambda: ui_queue.put(("quit", None, 0)))

    triggers = []
    if AUTO_LOADING:
        templates = load_templates(LOADING_IMAGES, (ALLY_LABEL, ENEMY_LABEL))
        if templates is None:
            print("AUTO_LOADING off: see the image_ref message above")
        else:
            triggers.append(AutoTrigger("Loading screen",
                                        lambda img, t=templates: is_loading_screen(img, t),
                                        "overlay", AUTO_DELAY_SECONDS, key="loading",
                                        on_gone=hide_marks_msg,
                                        gone_after=MARKS_HIDE_AFTER_MISSES))
            screen_state["loading_watched"] = True
            print("Auto-detect on for loading screen (ALLY TEAM / ENEMY TEAM labels).")
    if AUTO_END:
        templates = load_templates(END_IMAGES, (HANDSHAKE_ICON, SHIELD_ICON))
        if templates is None:
            print("AUTO_END off: see the image_ref message above")
        else:
            triggers.append(AutoTrigger("End screen",
                                        lambda img, t=templates: is_end_screen(img, t),
                                        "auto_record", 0, repeat=True, key="end",
                                        on_gone=hide_marks_msg,
                                        gone_after=MARKS_HIDE_AFTER_MISSES))
            screen_state["end_watched"] = True
            print("Auto-detect on for end screen (handshake / shield icons).")
    if triggers:
        threading.Thread(target=watcher, args=(triggers,), daemon=True).start()

    log(f"Ready. Watching for the loading and results screens. {QUIT_KEY.upper()} = quit.")

    Overlay(ui_queue).run()


if __name__ == "__main__":
    main()
