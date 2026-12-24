"""
Skill auto-presser with class profiles, cooldown-aware modes, rotation
recording, and reading of the game screen (HP/MP, target, skill cooldowns,
class name), with a small control window and live terminal commands.

Run:
    python auto_skills.py          -> starts on DEFAULT_PROFILE
    python auto_skills.py VDK      -> starts on the VDK profile
    python auto_skills.py LOO bg   -> LOO, sending keys even when the game is in the background
    add "nogui" to run without the control window

Reads from the game picture (never from game memory or files):
    - HP / MP bars, the target's HP bar (kill counting, no-target handling)
    - skill bar icons: darker icon / countdown numbers = skill on cooldown
    - your class name, to switch profile when you change class in game
Also: potion / low-HP pause / death pause, mana saving, timer and kill goal,
sound alerts, and a CSV log per session in logs\\.

Hotkeys (work from anywhere):
    F8  = start / pause
    F6  = faster   (gap - 0.1s, or replay speed +10% in recorded mode)
    F7  = slower   (gap + 0.1s, or replay speed -10% in recorded mode)
    F10 = next class profile
    F11 = start / stop recording your own rotation (max 60s)
    F12 = mark a point while calibrating the HP/MP bars
    F9  = quit

Type "help" in the terminal for all commands.

Modes:
    rotation  - go through "rot" in order; a skill still on cooldown is skipped.
    priority  - every press uses the FIRST skill in "rot" that is off cooldown
                and whose HP/MP rules pass.
    recorded  - replays the keys and timing you recorded.

HP/MP reading:
    The script takes a picture of the game window and checks the colours along
    the HP and MP bars (it never touches game memory or files). The bars are
    found automatically for any window size (maximized, windowed, resized), so
    no setup is needed; "calib hp" / "calib mp" exist as a manual fallback. That enables:
      - skill rules, e.g. "if 5 mp>50" or "if 3 hp<70"
      - potion key when HP is low ("potion 6 40")
      - pausing when HP drops too low ("pausehp 20") or when you die

Changes are saved to skill_profiles.json / screen_settings.json next to
this script. Standard library only (ctypes + Windows API).
"""

import csv
import ctypes
import json
import os
import queue
import re
import shutil
import statistics
import struct
import subprocess
import sys
import traceback
import tempfile
import threading
import time
from ctypes import wintypes
from pathlib import Path

try:
    import aqw_wiki            # AQW Wiki look-ups for drop advice (aqw_wiki.py next to this script)
except ImportError:
    aqw_wiki = None

try:
    import winsound
except ImportError:  # not on Windows
    winsound = None

# ---------------- settings ----------------
WINDOW_TITLE_CONTAINS = "AQWorlds"  # the game window's title contains this
# How keys are sent (change at runtime with the "send" command):
#   "focus" - real key presses, only while the game is the active window
#   "bg"    - key messages posted straight to the game window, so it keeps
#             working when another window is in front (don't MINIMIZE the game)
#   "bgchar"- like "bg" but also posts a character message, for games that need it
SEND_MODE = "focus"
APP_VERSION = "1.1.4"
FROZEN = bool(getattr(sys, "frozen", False))   # running as AQW-Helper.exe (PyInstaller), not as a script
# Your files (settings, profiles, items, logs, wiki cache) live next to the script - or next to the .exe
HERE = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
PROFILES_FILE = HERE / "skill_profiles.json"
SETTINGS_FILE = HERE / "screen_settings.json"
SNAPSHOT_FILE = HERE / "game_snapshot.bmp"
LOG_DIR = HERE / "logs"
AUTOCLASS_EVERY = 20       # seconds between in-game class checks
DEFAULT_PROFILE = "LOO"
MIN_GAP, MAX_GAP, GAP_STEP = 0.3, 5.0, 0.1
RECORD_SECONDS = 60
RECORD_COUNTDOWN = 3
SPAM_MERGE_SECONDS = 0.6   # repeat presses of the same key closer than this count as one press

TOGGLE_KEY = 0x77        # F8
QUIT_KEY = 0x78          # F9
FASTER_KEY = 0x75        # F6
SLOWER_KEY = 0x76        # F7
NEXT_PROFILE_KEY = 0x79  # F10
RECORD_KEY = 0x7A        # F11
MARK_KEY = 0x7B          # F12
# ------------------------------------------


# Class data: base skill cooldowns (seconds) from each class's AQW Wiki page,
# a priority order from community bot presets (highest priority first, key 1 /
# auto attack added last as filler), and HP/MP rules from those presets.
# Haste makes real cooldowns shorter, so these are on the safe side.
# Rules only apply once the HP/MP bars are calibrated ("calib hp" / "calib mp").
def _cds(*values: float) -> dict[str, float]:
    return {str(i + 1): v for i, v in enumerate(values)}


# Orders and rules follow the community class guides (solarisaqw.lol class guides, Dec 2026).
# "cycleN" = only after N other skill presses (stack builders); "sinceK>S" = S seconds after key K.
CLASS_DATA = {
    #        priority order                 cooldowns for keys 1..5        rules
    "LOO":  (["5", "4", "2", "3", "1"], _cds(2, 8, 16, 8, 8), {}),          # Lord of Order: just spam
    "VDK":  (["5", "2", "3", "4", "1"], _cds(2, 5, 5, 5, 10),               # Verus DoomKnight:
             {"5": ["cycle7"]}),                                            #   5 at ~10 Doom stacks
    "SC":   (["3", "5", "2", "4", "1"], _cds(2, 6, 18, 12, 30), {}),        # StoneCrusher: 3 (mana+cdr) 5 2
    "KE":   (["5", "2", "3", "4", "1"], _cds(2.5, 3, 3, 5, 16),             # King's Echo: 2 3x8 5
             {"5": ["cycle9"], "4": ["hp<60"]}),
    "LR":   (["4", "5", "2", "3", "1"], _cds(1.5, 6, 6, 6, 12), {}),        # Legion Revenant: just spam
    "AP":   (["4", "5", "2", "3", "1"], _cds(2, 5, 10, 25, 25),             # ArchPaladin: spam 2 3,
             {"5": ["since4>15"]}),                                         #   5 when 4 is almost over
    "CAV":  (["5", "3", "2", "4", "1"], _cds(3, 6, 15, 6, 35),              # Chaos Avenger (offensive)
             {k: ["mp>50"] for k in "234"}),                                #   auto attacks restack mana
    "VHL":  (["4", "5", "3", "2", "1"], _cds(2.3, 4, 5, 4, 15),             # Void Highlord: 4 5 3 2,
             {"2": ["hp>30"]}),                                             #   then 4 3 2 until 5 is up
    "LICH": (["5", "4", "2", "3", "1"], _cds(2, 6, 5, 1.5, 3), {}),         # Lich: 5 4 2 3 loop
    "AF":   (["4", "3", "2", "5", "1"], _cds(2, 3, 3, 26, 26),              # ArchFiend: 4 whenever up,
             {"5": ["cycle8"]}),                                            #   5 after 8 stacks of 2/3
    "SOS":  (["4", "5", "2", "1"], _cds(2, 1.5, 12, 8, 10),                 # Sovereign of Storms: 4 2(x5+) 5
             {"5": ["cycle5"]}),
    "AI":   (["2", "3", "4", "5", "1"], _cds(2, 4, 3, 3, 3),                # Arcana Invoker: 2 starts stacks,
             {"2": ["every120"]}),                                          #   spam 3 4 5 (empowered 2 min)
    "SHAMAN": (["5", "2", "3", "4", "1"], _cds(2, 3, 3, 15, 20),            # Shaman: 5, then 2 3 spam,
               {"4": ["every60"]}),                                         #   4 sparingly
    "YML":  (["5", "3", "2", "4", "1"], _cds(2, 3, 8, 3, 6),                # Yami no Ronin: 3 puts Yami on
             {"5": ["since3>7", "since3<10"], "3": ["since3>9"]}),          #   (10s); 5 hits hardest late in it
}

# Classes whose guide gives a fixed sequence (repeated keys): these use rotation mode
CLASS_SEQUENCES = {
    "DOT": (["3", "2", "3", "5", "4", "1"], _cds(2, 4, 2.5, 10, 6)),          # Dragon of Time, single target
}

# Extra variants from the guides (not linked to an in-game class name)
CLASS_VARIANTS = {
    "KE-DEF":  ("KE", "priority", ["4", "2", "3", "5", "1"], {"5": ["cycle9"]}),
    "CAV-DEF": ("CAV", "priority", ["5", "4", "2", "3", "1"], {k: ["mp>50"] for k in "234"}),
    "DOT-AOE": ("DOT", "rotation", ["3", "2", "3", "5", "4", "3", "5", "1"], {}),
    "DOT-SURV": ("DOT", "rotation", ["3", "2", "3", "5", "3", "4", "1"], {}),
}

# One-line guide notes, shown with the profile
CLASS_NOTES = {
    "LOO": "just spam; save 5 for big boss hits if needed",
    "VDK": "press 5, spam 2 3 4 to 10 Doom stacks, 5 again",
    "SC": "3 first (mana + cooldowns), 5 is the main damage, 2 for mana",
    "KE": "full damage: 2, 3 x8, 5 (Corvak refills mana); KE-DEF opens with 4",
    "LR": "just spam; time 2 (Decay) on healing bosses",
    "AP": "spam 2 and 3, keep buffs up, 5 when 4 is almost over",
    "CAV": "offensive 5 3 2 4 (CAV-DEF: 5 4 2 3); auto attacks restack mana",
    "VHL": "4 5 3 2, then 4 3 2 until 5 is ready again",
    "LICH": "5 4 2 3 loop (54 prebuff, 53, 523)",
    "AF": "stack 2/3 to 8, then 5; 4 every time it's ready",
    "SOS": "4, 2 five+ times (no mana needed), 5; 3 then 2 to self-heal",
    "AI": "2 starts stacks, spam 3 4 5, 2 again after empowered mode",
    "SHAMAN": "5, then spam 2 3; 4 sparingly",
    "DOT": "3 2 3 5 4 (DOT-AOE / DOT-SURV for packs or survival)",
    "YML": "3 (Yami), 2 and 4 while it ticks (1/4 build Flash), 5 late in Yami (7-10s after 3) for the "
           "big hit, 3 again only after that (9s+) so haste doesn't reset Yami early",
}

# In-game class names (as shown under your name) -> profile, for automatic class switching
CLASS_NAMES = {
    "LOO": "Lord of Order", "VDK": "Verus DoomKnight", "SC": "StoneCrusher", "KE": "King's Echo",
    "LR": "Legion Revenant", "AP": "ArchPaladin", "CAV": "Chaos Avenger", "VHL": "Void Highlord",
    "LICH": "Lich", "AF": "ArchFiend", "SOS": "Sovereign of Storms", "AI": "Arcana Invoker",
    "SHAMAN": "Shaman", "DOT": "Dragon of Time", "YML": "Yami no Ronin",
}

# Earlier default orders/rules: a saved profile still holding one of these gets the new guide order
OLD_DEFAULTS = {
    "VDK": (["2", "3", "4", "5", "1"], {}),
    "SC": (["4", "3", "2", "5", "1"], {}),
    "KE": (["2", "3", "4", "5", "1"], {"3": ["mp>25"], "4": ["hp<75", "mp>50"]}),
    "AP": (["4", "5", "2", "3", "1"], {"3": ["hp<70"]}),
    "CAV": (["5", "4", "2", "3", "1"], {k: ["mp>50"] for k in "2345"}),
    "VHL": (["2", "3", "5", "4", "1"], {"2": ["hp>30"], "4": ["hp>90"]}),
    "LICH": (["5", "4", "3", "2", "1"], {}),
    "AF": (["4", "2", "3", "5", "1"], {}),
    "YML": (["5", "3", "2", "4", "1"], {"5": ["since3>7", "since3<10"]}),  # recast 3 too early (haste)
}


def _profile(rotation=("1", "2", "3", "4", "5"), gap=1.5, cooldowns=None, mode="rotation", rules=None,
             game_class=""):
    return {"mode": mode, "rotation": list(rotation), "gap": gap,
            "cooldowns": dict(cooldowns or {}), "rules": {k: list(v) for k, v in (rules or {}).items()},
            "recorded": [], "speed": 1.0, "class": game_class,
            # fight phases: opener = keys used in order when a new target appears;
            # execute = priority list used instead of "rotation" once the target's HP is low
            "opener": [], "execute": [], "execute_below": 20,
            # boss = priority list used once a fight lasts boss_after seconds (bosses, tough mobs)
            "boss": [], "boss_after": 8.0}


def default_profiles() -> dict:
    profiles = {name: _profile(order, cooldowns=cds, mode="priority", rules=rules, game_class=name)
                for name, (order, cds, rules) in CLASS_DATA.items()}
    for name, (order, cds) in CLASS_SEQUENCES.items():
        profiles[name] = _profile(order, cooldowns=cds, mode="rotation", game_class=name)
    for name, (base, mode, order, rules) in CLASS_VARIANTS.items():
        profiles[name] = _profile(order, cooldowns=profiles[base]["cooldowns"], mode=mode, rules=rules,
                                  game_class=base)
    profiles["basic"] = _profile(gap=1.0)
    return profiles


def _letters(text: str) -> str:
    return re.sub(r"[^a-z]", "", text.lower())


def match_class(text: str) -> str | None:
    """'Void Highlord, Rank 10' -> 'VHL' (None if it isn't one of the known classes)."""
    name = _letters(text.split(",")[0])
    if not name:
        return None
    by_length = sorted(CLASS_NAMES.items(), key=lambda kv: -len(kv[1]))
    for abbr, full in by_length:
        if _letters(full) == name:
            return abbr
    for abbr, full in by_length:
        if _letters(full) in name:
            return abbr
    # one or two letters misread ('Lord of Oraer', 'Leqion Revenant'): the clearly closest class name
    import difflib
    scored = sorted(((difflib.SequenceMatcher(None, _letters(full), name).ratio(), abbr)
                     for abbr, full in CLASS_NAMES.items()), reverse=True)
    if scored and scored[0][0] >= 0.85 and (len(scored) < 2 or scored[0][0] - scored[1][0] >= 0.08):
        return scored[0][1]
    return None


# Classes without a built-in setup: a setup is made the first time you play one (ready skills, 5 first,
# from the skill bar) and remembered by the in-game name (the profile's "class_name").
GENERIC_ORDER = ["5", "4", "3", "2", "1"]
# Starting cooldowns: without them an unreadable skill bar would mean pressing 5 over and over. The real
# ones replace them as they are read from the skill bar (and missed presses raise one that is too short).
GENERIC_CDS = {"1": 2.0, "2": 3.0, "3": 5.0, "4": 8.0, "5": 12.0}


def class_name_part(text: str) -> str | None:
    """'Rustbucket, Rank 7' -> 'Rustbucket'; None when it doesn't look like a class name (a misread)."""
    name = " ".join((text or "").split(",")[0].split())
    letters = _letters(name)
    if not 3 <= len(letters) <= 30 or not re.fullmatch(r"[A-Za-z][A-Za-z '\-:]*", name):
        return None
    return name


def setup_for_class_name(text: str, profiles: dict) -> str | None:
    """The setup made for this in-game class (by its "class_name"), allowing one or two misread letters."""
    import difflib
    name = _letters(class_name_part(text) or "")
    if not name:
        return None
    named = [(n, _letters(p.get("class_name", ""))) for n, p in profiles.items() if p.get("class_name")]
    for n, cn in named:
        if cn == name:
            return n
    scored = sorted(((difflib.SequenceMatcher(None, cn, name).ratio(), n) for n, cn in named), reverse=True)
    if scored and scored[0][0] >= 0.85 and (len(scored) < 2 or scored[0][0] - scored[1][0] >= 0.08):
        return scored[0][1]
    return None


def new_setup_name(class_name: str, profiles: dict) -> str:
    """'Blaze Binder' -> 'BLAZEBINDER' (not clashing with a setup that's already there)."""
    base = re.sub(r"[^A-Z]", "", class_name.upper())[:16] or "CLASS"
    name, n = base, 2
    while name in profiles:
        name, n = f"{base}{n}", n + 1
    return name


def generic_profile(class_name: str) -> dict:
    """A starting setup for a class the helper has no guide for: priority mode, 5 first then 4 3 2,
    each pressed when the skill bar shows it ready (cooldowns are learned from the bar as you fight)."""
    p = _profile(GENERIC_ORDER, cooldowns=GENERIC_CDS, mode="priority")
    p["class_name"] = class_name
    return p


# ---------------- skill info boxes (hover a skill icon: the game shows a white box bottom right) ----------------
TIP_COST_RE = re.compile(r"(\d+)\s*mana", re.I)
TIP_CD_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*s(?:ec|econds?)?\.?\s*cool\s*down", re.I)
TIP_TARGETS_RE = re.compile(r"(\d+)\s*targets?\b", re.I)
TIP_TAGS = {   # what a skill does, from the words of its description
    "damage": r"deals? [^.]*damage|damage to|\battack\b",
    "heal": r"\bheal(s|ing|ed)?\b|restor\w*[^.]*\b(hp|health)\b|regenerat\w*[^.]*\b(hp|health)\b",
    "mana": r"(restor|gain|regain|recover|refill)\w*[^.]*\bmana\b|mana regen",
    "buff": r"increas\w* your|your [^.]*(increased|boosted)|empower|\bhaste\b|critical|bonus",
    "defense": r"dodge|damage taken|shield|immun|absorb|reduc\w* (incoming|the damage you)",
    "debuff": r"\bstun|\bslow|(decreas|reduc)\w* (their|its|the target|enemy|your target)",
    "dot": r"over time|toxin|poison|bleed|\bburn|ignite",
    # makes the target take more damage for a while: worth pressing before the other skills
    "amp": r"increas\w* the (damage|dot|dots)\b[^.]*\b(they|it|the target|your target) takes?|"
           r"(damage|dot) (they|the target) takes? (is )?increas",
}
TIP_HPCOST_RE = re.compile(r"cost\w*\s+(\d+)%\s+of\s+your\s+(?:max(?:imum)?\s+)?(?:hp|health)", re.I)


def parse_skill_tip(lines: list[str]) -> dict | None:
    """The info box's lines -> {'name', 'mana', 'cd', 'kind', 'targets', 'text', 'tags'} (None if it
    isn't a skill box: no name or no 'N mana' / 'N sec cooldown' line)."""
    lines = [" ".join(str(x).split()) for x in lines if str(x).strip()]
    head = next((i for i, ln in enumerate(lines) if TIP_COST_RE.search(ln) or TIP_CD_RE.search(ln)), None)
    if head is None or head == 0:
        return None
    cost, cd = TIP_COST_RE.search(lines[head]), TIP_CD_RE.search(lines[head])
    rest = lines[head + 1:]
    kind = rest[0] if rest and rest[0].lower() in ("physical", "magical", "true", "true damage") else ""
    text = " ".join(rest[1:] if kind else rest)
    low = text.lower()
    tm = TIP_TARGETS_RE.search(low)
    targets = int(tm.group(1)) if tm else (9 if re.search(r"all (nearby )?(targets|enemies)", low) else
                                           (1 if "damage" in low else 0))
    hp_cost = TIP_HPCOST_RE.search(text)
    return {"name": lines[head - 1], "mana": int(cost.group(1)) if cost else 0,
            "cd": float(cd.group(1).replace(",", ".")) if cd else None, "kind": kind, "targets": targets,
            "hp_cost": int(hp_cost.group(1)) if hp_cost else 0,
            "text": text, "tags": [t for t, rx in TIP_TAGS.items() if re.search(rx, low)]}


def skill_role(info: dict) -> str:
    """heal / mana (used only when low), buff (no damage: keep it up), or damage."""
    tags = info.get("tags", [])
    if "damage" in tags:
        return "damage"
    if "heal" in tags:
        return "heal"
    if "mana" in tags:
        return "mana"
    return "buff" if tags else "damage"


def plan_skills(infos: dict[str, dict]) -> tuple[list[str], dict[str, list[str]], dict[str, float], list[str]]:
    """Skill info boxes (key -> parse_skill_tip) -> (priority order, rules, cooldowns, notes).
    Buffs first (kept up whenever ready), then skills that make the target take more damage, then ones
    that leave damage over time, then the rest - more targets, then longer cooldown first; 1 last. A heal
    only below 70% HP, a mana skill only below 50% MP; a skill that costs mana only when there is enough
    (pressing it without would be lost); one that costs HP only while HP is well above that.
    Slot 6 (an item) is only noted."""
    order_keys = [k for k in ("2", "3", "4", "5") if k in infos]
    role = {k: skill_role(infos[k]) for k in order_keys}

    def rank(k: str) -> int:
        tags = infos[k].get("tags", [])
        if role[k] != "damage":
            return {"heal": 0, "mana": 1, "buff": 2}[role[k]]
        return 3 if "amp" in tags else (4 if "dot" in tags else 5)
    order = sorted(order_keys, key=lambda k: (rank(k), -min(infos[k].get("targets", 1), 3),
                                              -(infos[k].get("cd") or 0), k))
    order.append("1")
    rules: dict[str, list[str]] = {}
    for k in order_keys:
        r = []
        if role[k] == "heal":
            r.append("hp<70")
        elif role[k] == "mana":
            r.append("mp<50")
        mana = int(infos[k].get("mana") or 0)
        if mana >= 10 and role[k] != "mana":
            r.append(f"mp>{min(95, mana - 1)}")
        hp_cost = int(infos[k].get("hp_cost") or 0)
        if hp_cost:
            r.append(f"hp>{min(90, max(40, 2 * hp_cost + 10))}")   # never spend HP you can't afford
        if r:
            rules[k] = r
    cds = {k: float(i["cd"]) for k, i in infos.items() if k in "12345" and i.get("cd")}
    notes = []
    six = infos.get("6")
    if six and "heal" in six.get("tags", []):
        notes.append(f"slot 6 ({six['name']}) heals: 'potion 6 40' uses it below 40% HP")
    elif six and "mana" in six.get("tags", []):
        notes.append(f"slot 6 ({six['name']}) gives mana: 'mppotion 6 25' uses it below 25% MP")
    return order, rules, cds, notes


def skill_tip_line(key: str, info: dict, rules: list[str] | None = None) -> str:
    """'2 Venom Fangs: 6 mana, 6s, 1 target - damage, dot, defense'"""
    bits = [f"{info.get('mana', 0)} mana"] + ([f"{info['cd']:g}s"] if info.get("cd") else [])
    if info.get("hp_cost"):
        bits.append(f"costs {info['hp_cost']}% HP")
    if info.get("targets", 0) > 1:
        bits.append("all targets" if info["targets"] >= 9 else f"{info['targets']} targets")
    tags = ", ".join(info.get("tags", [])) or "?"
    return f"{key} {info.get('name', '?')}: {', '.join(bits)} - {tags}" + (f"  [{' '.join(rules)}]" if rules else "")


# ---------------- Windows API ----------------
user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
try:
    user32.SetProcessDPIAware()  # real pixel coordinates on scaled displays
except AttributeError:
    pass

SCAN_CODES = {"1": 0x02, "2": 0x03, "3": 0x04, "4": 0x05, "5": 0x06,
              "6": 0x07, "7": 0x08, "8": 0x09, "9": 0x0A, "0": 0x0B}
VK_CODES = {k: ord(k) for k in SCAN_CODES}  # virtual-key code of '1' is ord('1')

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008
ULONG_PTR = ctypes.c_size_t


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD),
                ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user32.IsWindow.argtypes = (wintypes.HWND,)
user32.IsIconic.argtypes = (wintypes.HWND,)
user32.IsWindowVisible.argtypes = (wintypes.HWND,)
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextLengthW.argtypes = (wintypes.HWND,)
user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
user32.GetClientRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
user32.GetDC.argtypes = (wintypes.HWND,)
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = (wintypes.HWND, wintypes.HDC)
user32.PrintWindow.argtypes = (wintypes.HWND, wintypes.HDC, wintypes.UINT)
user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
user32.ScreenToClient.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.POINT))
gdi32.CreateCompatibleDC.argtypes = (wintypes.HDC,)
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes = (wintypes.HDC, ctypes.c_int, ctypes.c_int)
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = (wintypes.HDC, wintypes.HGDIOBJ)
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = (wintypes.HGDIOBJ,)
gdi32.DeleteDC.argtypes = (wintypes.HDC,)
gdi32.BitBlt.argtypes = (wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD)
gdi32.GetDIBits.argtypes = (wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
                            ctypes.c_void_p, ctypes.POINTER(BITMAPINFO), wintypes.UINT)

WM_KEYDOWN, WM_KEYUP, WM_CHAR = 0x0100, 0x0101, 0x0102
PW_CLIENTONLY_FULLCONTENT = 0x1 | 0x2
SRCCOPY = 0x00CC0020
SEND_MODES = ("focus", "bg", "bgchar")
EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

send_mode = SEND_MODE
_game_hwnd = None


def window_title(hwnd) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def active_window_title() -> str:
    return window_title(user32.GetForegroundWindow())


def game_focused() -> bool:
    return WINDOW_TITLE_CONTAINS.lower() in active_window_title().lower()


def find_game_window():
    """Handle of the visible game window (cached), or None if it isn't open."""
    global _game_hwnd
    if _game_hwnd and user32.IsWindow(_game_hwnd) and \
            WINDOW_TITLE_CONTAINS.lower() in window_title(_game_hwnd).lower():
        return _game_hwnd
    found = []

    @EnumWindowsProc
    def on_window(hwnd, _):
        if user32.IsWindowVisible(hwnd) and WINDOW_TITLE_CONTAINS.lower() in window_title(hwnd).lower():
            found.append(hwnd)
            return False
        return True

    user32.EnumWindows(on_window, 0)
    _game_hwnd = found[0] if found else None
    return _game_hwnd


def game_ready() -> bool:
    """Can keys be delivered right now in the current send mode?"""
    if send_mode == "focus":
        return game_focused()
    hwnd = find_game_window()
    return bool(hwnd) and not user32.IsIconic(hwnd)  # minimized windows usually ignore input


# ---- key names <-> Windows key codes (for remapping skill keys and hotkeys) ----
user32.VkKeyScanW.argtypes = (wintypes.WCHAR,)
user32.VkKeyScanW.restype = ctypes.c_short
user32.MapVirtualKeyW.argtypes = (wintypes.UINT, wintypes.UINT)
user32.MapVirtualKeyW.restype = wintypes.UINT
NAMED_KEYS = {"space": 0x20, "tab": 0x09, "enter": 0x0D, "esc": 0x1B, "shift": 0x10, "ctrl": 0x11,
              "alt": 0x12, "pause": 0x13, "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23,
              "pageup": 0x21, "pagedown": 0x22, **{f"f{i}": 0x6F + i for i in range(1, 25)},
              **{f"num{i}": 0x60 + i for i in range(10)}}

# logical skill key (what profiles use: "1".."0") -> the key actually pressed in game
keymap: dict[str, str] = {}


def key_vk(name: str) -> int | None:
    """Virtual-key code for a key name like '1', 'q', 'F8', 'space' (None if unknown)."""
    n = name.strip().lower()
    if n in NAMED_KEYS:
        return NAMED_KEYS[n]
    if len(n) == 1:
        code = user32.VkKeyScanW(n)
        return None if code == -1 else code & 0xFF
    return None


def physical(key: str) -> str:
    return keymap.get(key, key)


def _send_input(key: str) -> None:
    vk = key_vk(physical(key))
    if vk is None:
        return
    scan = user32.MapVirtualKeyW(vk, 0)
    down = INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, scan, KEYEVENTF_SCANCODE, 0, 0))
    up = INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, scan, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP, 0, 0))
    user32.SendInput(1, ctypes.byref(down), ctypes.sizeof(INPUT))
    time.sleep(0.05)
    user32.SendInput(1, ctypes.byref(up), ctypes.sizeof(INPUT))


def _post_message(key: str, with_char: bool) -> None:
    hwnd = find_game_window()
    name = physical(key)
    vk = key_vk(name)
    if not hwnd or vk is None:
        return
    scan = user32.MapVirtualKeyW(vk, 0)
    down_lp = 1 | (scan << 16)                       # repeat 1, scan code
    up_lp = 1 | (scan << 16) | (1 << 30) | (1 << 31)  # previous-state + transition bits
    user32.PostMessageW(hwnd, WM_KEYDOWN, vk, down_lp)
    if with_char and len(name) == 1:
        user32.PostMessageW(hwnd, WM_CHAR, ord(name), down_lp)
    time.sleep(0.05)
    user32.PostMessageW(hwnd, WM_KEYUP, vk, up_lp)


def send_key(key: str) -> None:
    if send_mode == "focus":
        _send_input(key)
    else:
        _post_message(key, with_char=send_mode == "bgchar")


KEY_LOCK = threading.Lock()   # skill presses wait while a chat line is being typed
KEYEVENTF_UNICODE = 0x0004
CHAT_MAX = 150


def clean_chat_text(text: str) -> str:
    """One printable line, at most CHAT_MAX characters."""
    text = " ".join((text or "").split())
    return "".join(c for c in text if c.isprintable() and ord(c) < 0x10000)[:CHAT_MAX]


def _tap_vk(code: int) -> None:
    for flags in (0, KEYEVENTF_KEYUP):
        i = INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(code, 0, flags, 0, 0))
        user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))
        time.sleep(0.03)


def _type_char(c: str) -> None:
    for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
        i = INPUT(type=INPUT_KEYBOARD, ki=KEYBDINPUT(0, ord(c), flags, 0, 0))
        user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))
        time.sleep(0.015)


def _bring_forward(hwnd) -> bool:
    if user32.GetForegroundWindow() == hwnd:
        return True
    _tap_vk(0x12)  # a quick Alt lets this program move another window to the front
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.3)
    return user32.GetForegroundWindow() == hwnd


def type_in_chat(text: str, keep_end: bool = False) -> str | None:
    """Type one line into the game chat and send it (Enter, text, Enter). The game comes to the
    front for about a second - the chat box ignores background input - then the window you had
    in front gets focus back. Returns None when typed, else why not."""
    text = clean_chat_text(text)
    if not text:
        return "nothing to type"
    if keep_end:
        text += " "   # '/say ' - the space is what makes the game switch channel
    hwnd = find_game_window()
    if not hwnd:
        return "the game window isn't open"
    if user32.IsIconic(hwnd):
        return "the game is minimized"
    prev = user32.GetForegroundWindow()
    with KEY_LOCK:
        if not _bring_forward(hwnd):
            return "Windows wouldn't bring the game to the front"
        _tap_vk(0x0D)
        time.sleep(0.35)
        for c in text:
            _type_char(c)
        time.sleep(0.25)
        _tap_vk(0x0D)
        time.sleep(0.2)
        if prev and prev != hwnd and user32.IsWindow(prev):
            _bring_forward(prev)
    return None


# Drop box buttons: hovering the right end of a row shows a green tick (accept), a red cross
# (decline) and a grey '?' on that row. Measured on the live game (stage coordinates).
DROP_HOVER_X = 590.0
DROP_BUTTON_COLORS = {"accept": (0, 153, 0), "decline": (153, 0, 0)}
DROP_BUTTON_X = (535, 600)   # where the buttons can be (x range)


def find_drop_button(frame: "Frame", row_y: float, which: str) -> tuple[float, float] | None:
    """Stage centre of a row's tick ('accept') or cross ('decline'), if it is showing."""
    want = DROP_BUTTON_COLORS[which]
    s, ox, oy = stage_transform(frame.width, frame.height)
    xs, ys = [], []
    y0, y1 = int(oy + (row_y - 9) * s), int(oy + (row_y + 9) * s)
    x0, x1 = int(ox + DROP_BUTTON_X[0] * s), int(ox + DROP_BUTTON_X[1] * s)
    data, w = frame.data, frame.width
    for y in range(max(0, y0), min(frame.height, y1)):
        for x in range(max(0, x0), min(w, x1)):
            i = (y * w + x) * 4
            if (abs(data[i + 2] - want[0]) <= 30 and abs(data[i + 1] - want[1]) <= 30
                    and abs(data[i] - want[2]) <= 30):
                xs.append(x)
                ys.append(y)
    if len(xs) < 30 * s * s:   # a real button is ~15x12 stage pixels
        return None
    return ((min(xs) + max(xs)) / 2 - ox) / s, ((min(ys) + max(ys)) / 2 - oy) / s


def _stage_to_screen(hwnd, frame: "Frame", X: float, Y: float) -> tuple[int, int]:
    s, ox, oy = stage_transform(frame.width, frame.height)
    pt = wintypes.POINT(int(ox + X * s), int(oy + Y * s))
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y


def _mouse_click() -> None:
    for flags in (0x0002, 0x0004):   # left button down, up
        i = INPUT(type=0, mi=MOUSEINPUT(0, 0, 0, flags, 0, 0))
        user32.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))
        time.sleep(0.06)


TIP_WAIT = 0.6   # seconds the game takes to show a skill's info box after the mouse arrives


def hover_skill_tips(keys=("1", "2", "3", "4", "5", "6")) -> "dict[str, list[str] | None] | str":
    """Point the mouse at each skill icon and read its info box -> {key: lines or None}, or a problem.
    The game comes to the front for a few seconds (the box only shows for the real mouse); the mouse
    and the window you had in front are put back. Nothing is clicked."""
    if os.environ.get("AQW_HELPER_OFFLINE") == "1":
        return "offline (tests never move the mouse)"
    hwnd = find_game_window()
    if not hwnd:
        return "the game window isn't open"
    if user32.IsIconic(hwnd):
        return "the game is minimized"
    prev = user32.GetForegroundWindow()
    old = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(old))
    out: dict[str, list[str] | None] = {}
    with KEY_LOCK:
        if not _bring_forward(hwnd):
            return "Windows wouldn't bring the game to the front"
        try:
            frame = capture_game()
            if frame is None:
                return "can't take a picture of the game"
            names: dict[str, str] = {}

            def read_one(key: str, tries: int) -> list[str] | None:
                user32.SetCursorPos(*_stage_to_screen(hwnd, frame, SKILL_SLOTS[key], SKILL_Y))
                time.sleep(TIP_WAIT)
                for _ in range(tries):
                    shot = capture_game()
                    lines = read_skill_tip(shot) if shot is not None else None
                    info = parse_skill_tip(lines or [])
                    # a box with another slot's name is still the last one (this slot has none yet)
                    if info and info["name"] not in (n for k, n in names.items() if k != key):
                        names[key] = info["name"]
                        return lines
                    time.sleep(0.3)
                return None
            for key in keys:
                out[key] = read_one(key, 3)
            missing = [k for k in keys if not out.get(k)]
            if missing:
                # right after a class change the skill bar may still be loading: move off it, wait, try again
                user32.SetCursorPos(*_stage_to_screen(hwnd, frame, 480, 300))
                time.sleep(1.2)
                for key in missing:
                    out[key] = read_one(key, 6)
        finally:
            user32.SetCursorPos(old.x, old.y)
            if prev and prev != hwnd and user32.IsWindow(prev):
                _bring_forward(prev)
    return out


def drop_row_match(target: str, name: str) -> bool:
    t, n = ItemTracker._key(target), ItemTracker._key(name)
    return bool(t) and (t == n or t in n or item_matches(target, name))


CHAT_LABEL_BOX = (60, 500, 170, 530)   # stage box of the chat box label: 'Chat' (normal) / 'Guild:' / 'Party:'


CHAT_MIRROR_WORDS = {"guild": "guild", "g": "guild", "local": "zone", "zone": "zone", "white": "zone",
                     "whisper": "whisper", "whispers": "whisper", "w": "whisper", "pm": "whisper"}


def mirror_channels(mode: str) -> set[str]:
    """'off' / 'all' / any mix of 'guild', 'local', 'whispers' -> the chat channels sent to Discord."""
    words = re.findall(r"[a-z]+", str(mode).lower())
    if "all" in words:
        return {"guild", "zone", "whisper"}
    return {CHAT_MIRROR_WORDS[w] for w in words if w in CHAT_MIRROR_WORDS}


def mirror_text(chans: set[str]) -> str:
    if not chans:
        return "off"
    if chans == {"guild", "zone", "whisper"}:
        return "all"
    return " + ".join(n for c, n in (("guild", "guild"), ("zone", "local"), ("whisper", "whispers")) if c in chans)


def parse_mirror(args: list[str]) -> str | None:
    """Words typed after 'mirror' -> the value to save, or None if not understood."""
    words = [w.lower().strip(",+") for w in args if w.strip(",+")]
    if not words:
        return None
    if words == ["off"]:
        return "off"
    if any(w not in CHAT_MIRROR_WORDS and w != "all" for w in words):
        return None
    return mirror_text(mirror_channels(" ".join(words))).replace(" + ", " ")


def chat_channel(frame: "Frame | None" = None) -> str:
    """Which channel the chat box sends to: zone ('Chat'), guild, party, or '' if it can't be read."""
    t = (read_stage_text(CHAT_LABEL_BOX, frame, 3) or "").lower()
    for word, chan in (("guild", "guild"), ("party", "party"), ("chat", "zone"), ("say", "zone")):
        if word in t:
            return chan
    return ""


def pressed(vk: int) -> bool:
    # Low bit = pressed since last call; avoids repeat-triggering while held
    return bool(user32.GetAsyncKeyState(vk) & 0x0001)


def is_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


DEFAULT_HOTKEYS = {"toggle": "F8", "quit": "F9", "faster": "F6", "slower": "F7",
                   "next_profile": "F10", "record": "F11", "mark": "F12"}
HOTKEYS = {TOGGLE_KEY: "toggle", QUIT_KEY: "quit", FASTER_KEY: "faster", SLOWER_KEY: "slower",
           NEXT_PROFILE_KEY: "next_profile", RECORD_KEY: "record", MARK_KEY: "mark"}


def set_hotkeys(names: dict[str, str]) -> list[str]:
    """Apply {'toggle': 'F8', ...}. Returns the actions whose key name wasn't recognised."""
    bad, table = [], {}
    for action, default in DEFAULT_HOTKEYS.items():
        vk = key_vk(names.get(action, default))
        if vk is None:
            bad.append(action)
            vk = key_vk(default)
        table[vk] = action
    HOTKEYS.clear()
    HOTKEYS.update(table)
    return bad


def hotkey_label(action: str, names: dict[str, str]) -> str:
    return names.get(action, DEFAULT_HOTKEYS[action]).upper()


def check_hotkeys() -> str | None:
    for vk, name in list(HOTKEYS.items()):
        if pressed(vk):
            return name
    return None


# ---------------- screen capture ----------------
class Frame:
    """A captured picture of the game window's client area (BGRA, top-down)."""

    def __init__(self, width: int, height: int, data: bytes):
        self.width, self.height, self.data = width, height, data

    def pixel(self, x: int, y: int) -> tuple[int, int, int]:
        x = min(max(0, x), self.width - 1)
        y = min(max(0, y), self.height - 1)
        i = (y * self.width + x) * 4
        b, g, r = self.data[i], self.data[i + 1], self.data[i + 2]
        return r, g, b


_last_capture: list = [0.0, None]   # [time, Frame] of the newest picture, shared by the readers


def recent_frame(max_age: float) -> "Frame | None":
    """The newest picture of the game if it is at most max_age seconds old (saves taking another)."""
    t, frame = _last_capture
    return frame if frame is not None and time.monotonic() - t <= max_age else None


def capture_game() -> Frame | None:
    """Picture of the game window, also when it's behind other windows (not minimized)."""
    frame = _capture_game()
    if frame is not None:
        _last_capture[0], _last_capture[1] = time.monotonic(), frame
    return frame


def _capture_game() -> Frame | None:
    hwnd = find_game_window()
    if not hwnd or user32.IsIconic(hwnd):
        return None
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    w, h = rect.right - rect.left, rect.bottom - rect.top
    if w <= 0 or h <= 0:
        return None
    win_dc = user32.GetDC(hwnd)
    mem_dc = gdi32.CreateCompatibleDC(win_dc)
    bmp = gdi32.CreateCompatibleBitmap(win_dc, w, h)
    old = gdi32.SelectObject(mem_dc, bmp)
    try:
        if not user32.PrintWindow(hwnd, mem_dc, PW_CLIENTONLY_FULLCONTENT):
            gdi32.BitBlt(mem_dc, 0, 0, w, h, win_dc, 0, 0, SRCCOPY)
        info = BITMAPINFO()
        info.bmiHeader = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(w * h * 4)
        lines = gdi32.GetDIBits(mem_dc, bmp, 0, h, buf, ctypes.byref(info), 0)
        return Frame(w, h, buf.raw) if lines else None
    finally:
        gdi32.SelectObject(mem_dc, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, win_dc)


def save_bmp(path: Path, frame: Frame) -> None:
    size = len(frame.data)
    header = struct.pack("<2sIHHI", b"BM", 54 + size, 0, 0, 54)
    info = struct.pack("<IiiHHIIiiII", 40, frame.width, -frame.height, 1, 32, 0, size, 2835, 2835, 0, 0)
    path.write_bytes(header + info + frame.data)


def cursor_in_game() -> tuple[int, int] | None:
    hwnd = find_game_window()
    if not hwnd:
        return None
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    user32.ScreenToClient(hwnd, ctypes.byref(pt))
    return pt.x, pt.y


# ---------------- HP / MP bar reading ----------------
DEFAULT_SETTINGS = {"layout": "auto", "bars": {}, "tol": 60, "potion_key": "", "potion_below": 40,
                    "potion_cd": 30, "pause_below": 0,
                    "skillbar": True,          # read skill cooldowns from the skill bar icons
                    "notarget": "attack",      # no target: attack (key 1 only) | wait | skills (ignore)
                    "target_alert": 30,        # beep after this many seconds without a target (0 = off)
                    "manasave_low": 0,         # MP below this % -> auto attack only (0 = off) ...
                    "manasave_high": 60,       # ... until MP is back above this %
                    "sound": True, "autoclass": True,
                    "volume": 60,              # beep volume 0-100
                    "sound_events": {"goal": True, "death": True, "lowhp": True, "notarget": True,
                                     "drop": True, "class": True, "kill": False, "wanted": True,
                                     "quest": True, "invfull": True, "disconnect": True},
                    "smart": True,             # press as soon as the skill bar shows a skill ready
                    "smart_gap": 0.5,          # ... but never faster than this between presses
                    "mp_potion_key": "", "mp_potion_below": 25, "mp_potion_cd": 30,
                    "buffs": [],               # [{"key": "7", "every": 600}] timed consumables
                    "drops": True,             # read item drop pop-ups
                    "ocr_samples": True,       # keep small pictures of what OCR had to correct in logs/ocr_samples
                    "update_check": True,      # look for a newer helper on GitHub at start (and every 12 h)
                    "auto_update": False,      # install a newer helper by itself at start (else: type 'update')
                    "cd_fix_done": False,      # set once the cooldowns raised by older versions were put back
                    "setup_checked": "",       # when the setup check ran by itself on the first start (once)
                    "skills_auto": True,       # a class without a built-in setup: read its skill info boxes by
                                               # itself (mouse over each icon, ~5s) and decide order/rules from them
                    "item_goals": {},          # {"Bonecastle Token": 50}
                    "webhook": "",             # Discord webhook URL for alerts
                    "discord_ping": "",        # who each Discord alert pings: role id, @here, @everyone, user:<id>
                    "discord_summary": 0,      # minutes between Discord summaries (no ping); 0 = off
                    "discord_session_end": True,  # post the session's totals when the helper stops / restarts
                    "dropbox_alert": 8,        # Discord alert when this many different items wait in the drop box (0 = off)
                    "first_drop": True,        # alert when an item drops that you never had before
                    "wiki": True,              # look new drops up on the AQW Wiki (cached in wiki_cache.json)
                    "drop_advice": "discord",  # keep / skip hint for new drops: off | on (terminal) | discord (+ Discord)
                    "wiki_goals": [],          # items you work towards: their merge materials count as 'keep'
                    "wiki_endgame": None,      # words that mark end-game merges/shops/quests (None = built-in list)
                    "bot_token": "",           # Discord bot token: answers '!aqw' in bot_channel (read-only)
                    "bot_channel": "",         # Discord channel ID the bot listens in
                    "bot_owner": "",           # Discord user ID allowed to use '!aqw' (pause/quit/want/goal need it)
                    "alert_screens": True,     # attach a game screenshot to death / disconnect / bag / goal alerts
                    "drop_reactions": True,    # '!aqw box' + new-drop advice: one message per item, tap \u2705 / \u274C (bot only)
                    "chat_mirror": "all",      # game chat to Discord: off | all | any of guild, local, whispers ("guild whispers")
                    "risk_accepted": "",       # when you accepted the ban-risk notice (nothing starts before that)
                    "chat_watch": [],          # words in game chat that ping you on Discord (your name always does)
                    "my_name": "",             # your character's name (learned when you chat from Discord)
                    "reset_reminder": 15,      # Discord note this many minutes before the daily reset (0 = off)
                    "weekly_report": True,     # Discord report of your week, Sunday evening
                    "hotkeys": {},             # {"toggle": "F5", ...}
                    "keymap": {},              # {"1": "q"} logical skill key -> key pressed in game
                    "on_death": "wait",        # wait (press nothing until you're back alive) | pause
                    "noprogress": 10,          # pause + alert after this many minutes with no kill/drop (0 = off)
                    "disconnect_pause": True,  # pause + alert when the game shows a disconnect / login screen
                    "learn_cd": True,          # read the cooldown numbers and keep each skill's real cooldown
                    "verify_presses": True,    # check each skill press shows up on the skill bar
                    "wanted": [],              # items that beep + message when they drop
                    "invfull_margin": 3,       # warn when this few inventory spaces are left
                    "map_profiles": {},        # {"ultradage": "LR-ULTRA"} room name -> setup
                    "window": {"topmost": True, "alpha": 1.0, "compact": False, "dark": False,
                               "overlay": False, "mini": False, "x": None, "y": None}}
BAR_SAMPLES = 40

# The game draws a 960x550 stage, scaled evenly to fit the window and centred
# (black borders where the window's shape differs). The player's HP/MP bars sit
# at fixed spots on that stage - measured from the live game - so their position
# can be worked out for any window size, then fine-tuned from the actual pixels.
STAGE_W, STAGE_H = 960, 550
AUTO_BARS = {
    "hp": {"x1": 91.5, "x2": 197.0, "y": 54.0, "kind": "red"},
    "mp": {"x1": 91.5, "x2": 197.0, "y": 64.3, "kind": "blue"},
}
AUTO_SAMPLES = 60
# The target's panel appears to the right of yours; its HP bar is on the same row as yours.
TARGET_BAR = {"x1": 325.0, "x2": 432.0, "y": 54.0, "kind": "red"}
# Skill bar slot centres (stage x) for keys 1-6, all on the same row.
SKILL_SLOTS = {"1": 367.0, "2": 412.2, "3": 457.4, "4": 502.7, "5": 547.9, "6": 593.2}
SKILL_Y, SKILL_HALF = 512.5, 11.0
# The stage's class-name line ("Void Highlord, Rank 10") under your name.
CLASS_TEXT_BOX = (92, 35, 205, 48)
# Your character's name, just above the class line.
NAME_TEXT_BOX = (92, 22, 205, 36)
# Where item pop-ups like "Bonecastle Token x 8" appear (above the skill bar).
DROP_TEXT_BOX = (330, 448, 630, 488)


def stage_transform(width: int, height: int) -> tuple[float, float, float]:
    """(scale, x offset, y offset) of the game stage inside the window."""
    s = min(width / STAGE_W, height / STAGE_H)
    return s, (width - STAGE_W * s) / 2, (height - STAGE_H * s) / 2


def is_bar_color(kind: str, c: tuple[int, int, int]) -> bool:
    r, g, b = c
    if kind == "red":
        return r >= 90 and r > 2.5 * g and r > 2.5 * b
    return b >= 120 and b > 1.8 * r and b > 1.3 * g


def color_distance(a, b) -> float:
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


class SkillBar:
    """Tells which skills are ready by looking at the skill bar icons.

    A skill on cooldown is drawn darker, and with the game's cooldown visualizer
    on it also shows white countdown numbers. Each slot is compared with how it
    looks when ready, learned on the fly, so it works for any class's icons:
    - brightness: a slowly fading 'brightest seen' level
    - white: the icon's own white, taken from the look seen most often while bright.
      A ready icon is a still picture and looks exactly the same every time, while the
      global-cooldown sweep and countdown digits keep changing, so they never win.
      (Taking the least white seen went wrong on white icons such as VHL's skull: the
      sweep hid the white for a moment and the real ready look then read as digits.)
    """

    READY_RATIO = 0.85     # at least this bright compared with the slot's ready look
    WHITE_MARGIN = 0.04    # at most this much more white (countdown digits) than when ready
    HALF_LIFE = 120.0      # seconds for the learned ready look to fade, so odd highlights don't stick

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.reset()

    def reset(self) -> None:
        self.ref_bright: dict[str, float] = {}
        self.ref_white: dict[str, float] = {}
        self.last: float | None = None
        self.levels: dict[str, tuple[float, float]] = {}
        self.looks: dict[str, dict[tuple[float, float], float]] = {}

    def reset_slot(self, key: str) -> None:
        """Forget how one slot looks when ready (it gets learned again from the next reads)."""
        for d in (self.ref_bright, self.ref_white, self.looks):
            d.pop(key, None)

    @staticmethod
    def features(frame: "Frame", cx: float, cy: float, s: float) -> tuple[float, float]:
        """(brightness of the non-white pixels, share of near-white pixels) inside a slot."""
        steps = [i * 1.5 for i in range(-int(SKILL_HALF / 1.5), int(SKILL_HALF / 1.5) + 1)]
        white, total, bright_sum, count = 0, 0, 0.0, 0
        for dy in steps:
            for dx in steps:
                r, g, b = frame.pixel(round(cx + dx * s), round(cy + dy * s))
                total += 1
                if min(r, g, b) >= 215 and max(r, g, b) - min(r, g, b) <= 30:
                    white += 1
                else:
                    bright_sum += (r + g + b) / 3
                    count += 1
        return (bright_sum / count if count else 255.0), white / total

    def read(self, frame: "Frame") -> dict[str, bool]:
        now = self.clock()
        dt = 0.0 if self.last is None else now - self.last
        self.last = now
        fade = 0.5 ** (dt / self.HALF_LIFE)
        s, ox, oy = stage_transform(frame.width, frame.height)
        ready = {}
        for key, sx in SKILL_SLOTS.items():
            bright, white = self.features(frame, ox + sx * s, oy + SKILL_Y * s, s)
            self.levels[key] = (bright, white)
            # Every look of the slot is counted (fading over time). A ready icon is a still picture,
            # so its exact look comes back again and again; the cooldown sweep and countdown digits
            # change every frame, and a flash/glow is rare. So the 'ready look' = the most frequent
            # look among the bright, repeated ones - one bright flash can't make the normal icon
            # look 'too dark' (that kept YML's skill 5 from being used).
            looks = self.looks.setdefault(key, {})
            for k in list(looks):
                looks[k] *= fade
                if looks[k] < 0.05:
                    del looks[k]
            look = (round(bright, 1), round(white, 3))
            looks[look] = looks.get(look, 0.0) + 1.0
            if len(looks) > 80:
                for k in sorted(looks, key=looks.get)[:len(looks) - 80]:
                    del looks[k]
            repeated = {k: w for k, w in looks.items() if w >= 1.5}
            if repeated:
                top = max(b for b, _ in repeated)
                ready_looks = {k: w for k, w in repeated.items() if k[0] >= top * 0.5}
                usual = max(ready_looks.items(), key=lambda kv: kv[1])[0]
                rb, rw = usual
            else:  # nothing seen twice yet: the brightest so far, and its white
                rb = max(bright, self.ref_bright.get(key, 0.0) * fade)
                rw = white if bright >= rb else self.ref_white.get(key)
            self.ref_bright[key] = rb
            self.ref_white[key] = rw
            bright_ok = bright >= rb * self.READY_RATIO
            # extra white on top of the icon's own white = countdown digits
            ready[key] = bright_ok and (rw is None or white <= rw + self.WHITE_MARGIN)
        return ready


class BarReader:
    """Reads how full the HP/MP bars are.

    auto   (default): finds the bars from the game's layout for the current window
                      size and reads them by colour (red HP, blue MP). No setup.
    manual: uses the lines from 'calib hp' / 'calib mp' and the colours saved then.
    """

    def __init__(self, settings: dict, capture=capture_game):
        self.settings = settings
        self.capture = capture
        self._cache: tuple[float, dict | None] = (0.0, None)
        self.warned_black = False
        self._auto_size: tuple[int, int] | None = None
        self.auto_lines: dict[str, dict] = {}
        self.skills = SkillBar()

    def target_line(self, frame: Frame) -> dict:
        """The target's HP bar, and whether a target is selected at all."""
        s, ox, oy = stage_transform(frame.width, frame.height)
        x1, x2 = round(ox + TARGET_BAR["x1"] * s), round(ox + TARGET_BAR["x2"] * s)
        hp = self.auto_lines.get("hp") if self.auto() else None
        rows = hp["rows"] if hp and hp.get("found") else [round(oy + TARGET_BAR["y"] * s)]
        # the bar fills from the left, so its first few percent are red while the target is alive
        xs = range(x1, max(x1 + 2, round(x1 + (x2 - x1) * 0.05)), max(1, round(s / 2)))
        present = any(sum(is_bar_color("red", frame.pixel(x, y)) for x in xs) >= max(2, len(xs) // 2)
                      for y in rows)
        return {"x1": x1, "x2": x2, "y": rows[len(rows) // 2], "rows": rows, "kind": "red", "found": present}

    def extras(self, frame: Frame) -> dict:
        """Target and skill readiness - read from the game's fixed layout in every mode."""
        target = self.target_line(frame)
        out = {"target": target["found"], "thp": self.measure_line(target, frame) if target["found"] else None}
        if self.settings.get("skillbar", True):
            out["ready"] = self.skills.read(frame)
        return out

    def auto(self) -> bool:
        return self.settings.get("layout", "auto") == "auto"

    def active(self) -> bool:
        return self.auto() or bool(self.settings["bars"])

    # -- auto layout --
    def locate(self, frame: Frame) -> dict[str, dict]:
        """Bar lines (in window pixels) for this frame size; re-found when the window size changes."""
        if self._auto_size == (frame.width, frame.height):
            return self.auto_lines
        s, ox, oy = stage_transform(frame.width, frame.height)
        lines = {}
        for name, bar in AUTO_BARS.items():
            x1, x2, y0 = ox + bar["x1"] * s, ox + bar["x2"] * s, oy + bar["y"] * s
            # fine-tune the row: the one with the most bar colour over the bar's left part
            # (the left part stays coloured unless the bar is nearly empty)
            xs = range(round(x1), round(x1 + (x2 - x1) * 0.3), max(1, round(s)))
            counts = {}
            best_y, best_count = round(y0), 0
            for dy in sorted(range(-round(5 * s), round(5 * s) + 1), key=abs):
                y = round(y0 + dy)
                counts[y] = sum(is_bar_color(bar["kind"], frame.pixel(x, y)) for x in xs)
                if counts[y] > best_count:
                    best_y, best_count = y, counts[y]
            found = best_count >= len(xs) // 2
            rows = [best_y if found else round(y0)]
            if found:
                # the bar's coloured band around best_y; also read near its top and bottom
                # edges, where the HP/MP numbers printed on the bar don't reach
                top = bottom = best_y
                while counts.get(top - 1, 0) >= len(xs) * 0.6:
                    top -= 1
                while counts.get(bottom + 1, 0) >= len(xs) * 0.6:
                    bottom += 1
                inset = 1 if bottom - top >= 4 else 0
                rows = sorted({top + inset, best_y, bottom - inset})
            lines[name] = {"x1": round(x1), "x2": round(x2), "y": rows[len(rows) // 2], "rows": rows,
                           "kind": bar["kind"], "found": found}
        # only cache once both bars were actually seen, so a loading screen doesn't stick
        if all(line["found"] for line in lines.values()):
            self._auto_size = (frame.width, frame.height)
        self.auto_lines = lines
        return lines

    @staticmethod
    def measure_line(line: dict, frame: Frame) -> float:
        n = AUTO_SAMPLES
        xs = [round(line["x1"] + (line["x2"] - line["x1"]) * i / (n - 1)) for i in range(n)]
        best = 0.0
        for y in line.get("rows", [line["y"]]):
            filled = [is_bar_color(line["kind"], frame.pixel(x, y)) for x in xs]
            # rightmost filled point that has a filled neighbour (ignores single stray pixels;
            # white numbers on the bar are simply "not filled" and skipped over)
            last = max((i for i in range(n) if filled[i] and (i == 0 or filled[i - 1])), default=-1)
            best = max(best, (last + 1) / n * 100)
        return best

    def describe(self) -> str:
        if not self.auto():
            return "HP/MP layout: manual calibration (type 'calib auto' to switch to automatic)"
        if not self.auto_lines:
            return "HP/MP layout: automatic (not seen yet)"
        parts = [f"{k.upper()} x{v['x1']}-{v['x2']} rows {','.join(map(str, v['rows']))}"
                 f"{'' if v['found'] else ' (not found yet)'}"
                 for k, v in self.auto_lines.items()]
        return "HP/MP layout: automatic | " + " | ".join(parts)

    @staticmethod
    def points(bar: dict, width: int, height: int) -> list[tuple[int, int]]:
        cw, ch = bar["client"]
        sx, sy = width / cw, height / ch  # follow window resizes
        (x1, y1), (x2, y2) = bar["p1"], bar["p2"]
        n = BAR_SAMPLES
        return [(round((x1 + (x2 - x1) * i / (n - 1)) * sx), round((y1 + (y2 - y1) * i / (n - 1)) * sy))
                for i in range(n)]

    def calibrate(self, name: str, p1, p2, frame: Frame) -> str:
        bar = {"client": [frame.width, frame.height], "p1": list(p1), "p2": list(p2)}
        ref = [frame.pixel(x, y) for x, y in self.points(bar, frame.width, frame.height)]
        if all(c == (0, 0, 0) for c in ref):
            return "Picture of the game came back black - keep the game visible (not minimized) and try again."
        # Skip sample points that don't look like the bar (e.g. the HP numbers drawn on top),
        # otherwise white text could look "filled" even when the bar is empty there.
        median = [statistics.median(c[i] for c in ref) for i in range(3)]
        use = [color_distance(c, median) <= self.settings["tol"] * 2 for c in ref]
        if sum(use) < BAR_SAMPLES // 2:
            return "That line doesn't look like a solid bar - try again, hovering along the bar's middle/top edge."
        bar["ref"] = [list(c) for c in ref]
        bar["use"] = use
        self.settings["bars"][name] = bar
        self.settings["layout"] = "manual"
        self._cache = (0.0, None)
        return (f"{name.upper()} bar calibrated ({BAR_SAMPLES - sum(use)} text/edge points ignored) - "
                f"now reads {self.measure(bar, frame):.0f}% (should be ~100%).")

    def measure(self, bar: dict, frame: Frame) -> float:
        tol = self.settings["tol"]
        pts = self.points(bar, frame.width, frame.height)
        use = bar.get("use") or [True] * len(pts)
        filled = [ok and color_distance(frame.pixel(x, y), ref) <= tol
                  for (x, y), ref, ok in zip(pts, bar["ref"], use)]
        last = max((i for i, f in enumerate(filled) if f), default=-1)
        if last == max(i for i, ok in enumerate(use) if ok):
            last = len(pts) - 1  # last usable point is filled -> treat as full
        return (last + 1) / len(pts) * 100

    def read(self, max_age: float = 0.25) -> dict | None:
        """{'hp': %, 'mp': %} for calibrated bars, or None if the game can't be captured."""
        now = time.monotonic()
        if now - self._cache[0] < max_age:
            return self._cache[1]
        frame = self.capture() if self.active() else None
        state = None
        if frame and self.auto():
            # black picture check on a 24x24 grid over the window
            grid = ((x, y) for y in range(0, frame.height, max(1, frame.height // 24))
                    for x in range(0, frame.width, max(1, frame.width // 24)))
            if any(frame.pixel(x, y) != (0, 0, 0) for x, y in grid):
                state = {name: self.measure_line(line, frame) for name, line in self.locate(frame).items()}
                state.update(self.extras(frame))
            elif not self.warned_black:
                print("Warning: picture of the game is black, HP/MP can't be read "
                      "(game minimized or hidden in a way Windows can't capture).")
                self.warned_black = True
        elif frame:
            samples = [frame.pixel(x, y) for bar in self.settings["bars"].values()
                       for x, y in self.points(bar, frame.width, frame.height)]
            if any(c != (0, 0, 0) for c in samples):
                state = {name: self.measure(bar, frame) for name, bar in self.settings["bars"].items()}
                state.update(self.extras(frame))
            elif not self.warned_black:
                print("Warning: picture of the game is black, HP/MP can't be read "
                      "(game minimized or hidden in a way Windows can't capture).")
                self.warned_black = True
        self._cache = (now, state)
        return state


# ---------------- skill rules ----------------
# Rule tokens per skill (all must pass):
#   hp<50  mp>20  thp<20      your HP / MP / the target's HP in %
#   after4                     only right after skill 4 was used
#   every30                    at most once every 30 seconds
#   once                       only once per fight (a fight starts when a new target appears)
#   cycle8                     only after 8 other skill presses since this key (stack builders)
#   since4>15  since4<10       seconds since skill 4 was last used (never used counts as very long)
STAT_RULE = re.compile(r"^(hp|mp|thp)([<>])(\d+(?:\.\d+)?)$")
AFTER_RULE = re.compile(r"^after:?([0-9])$")
EVERY_RULE = re.compile(r"^every:?(\d+(?:\.\d+)?)s?$")
CYCLE_RULE = re.compile(r"^cycle:?(\d+)$")
SINCE_RULE = re.compile(r"^since:?([0-9])([<>])(\d+(?:\.\d+)?)s?$")


def parse_rule(rule: str) -> tuple:
    r = rule.strip().lower()
    m = STAT_RULE.match(r)
    if m:
        return "stat", m.group(1), m.group(2), float(m.group(3))
    m = AFTER_RULE.match(r)
    if m:
        return "after", m.group(1)
    m = EVERY_RULE.match(r)
    if m:
        return "every", float(m.group(1))
    m = CYCLE_RULE.match(r)
    if m:
        return "cycle", int(m.group(1))
    m = SINCE_RULE.match(r)
    if m:
        return "since", m.group(1), m.group(2), float(m.group(3))
    if r == "once":
        return ("once",)
    raise ValueError(rule)


def rules_pass(rules: list[str], state: dict | None, ctx: dict | None = None) -> bool:
    """True if every rule passes. Rules whose value can't be read right now are ignored.
    ctx: {'last_key': ..., 'since': seconds since this key was used, 'fight_uses': uses this fight}."""
    for rule in rules:
        kind, *args = parse_rule(rule)
        if kind == "stat":
            stat, op, value = args
            current = state.get(stat) if state else None
            if current is None:
                continue
            if (op == ">" and not current > value) or (op == "<" and not current < value):
                return False
        elif ctx is None:
            continue
        elif kind == "after" and ctx.get("last_key") != args[0]:
            return False
        elif kind == "every" and ctx.get("since", float("inf")) < args[0]:
            return False
        elif kind == "once" and ctx.get("fight_uses", 0) >= 1:
            return False
        elif kind == "cycle" and ctx.get("presses_since", float("inf")) < args[0]:
            return False
        elif kind == "since":
            other, op, value = args
            elapsed = ctx.get("since_key", {}).get(other, float("inf"))
            if (op == ">" and not elapsed > value) or (op == "<" and not elapsed < value):
                return False
    return True


# ---------------- profiles / settings on disk ----------------
def write_atomic(path: Path, text: str, backup: bool = False) -> None:
    """Write a file so it is never left half-written (a crash or power cut mid-save): write a temporary
    file, then swap it in. backup: keep the previous good version as <name>.bak first."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    if backup and path.exists():
        try:
            json.loads(path.read_text(encoding="utf-8"))   # only a file that still reads is worth keeping
            os.replace(path, path.with_name(path.name + ".bak"))
        except (OSError, ValueError):
            pass
    os.replace(tmp, path)


def load_json(path: Path) -> dict | None:
    """A saved JSON object. A damaged file is set aside as <name>.broken (so the next save can't wipe
    what's in it unseen) and the last good copy (<name>.bak) is used instead, if there is one."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
        err = "not a JSON object"
    except (OSError, ValueError) as e:
        err = str(e)
    bak = path.with_name(path.name + ".bak")
    try:
        os.replace(path, path.with_name(path.name + ".broken"))
    except OSError:
        pass
    try:
        data = json.loads(bak.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            shutil.copyfile(bak, path)
            print(f"{path.name} was damaged ({err}) - using the last good copy; the damaged one is "
                  f"{path.name}.broken")
            return data
    except (OSError, ValueError):
        pass
    print(f"Could not read {path.name} ({err}); using defaults. The damaged file is kept as {path.name}.broken")
    return None


def load_profiles() -> dict:
    profiles = default_profiles()
    saved = load_json(PROFILES_FILE)
    if saved:
        for name, data in saved.items():
            # fields missing from older saves (like "rules") come from the class defaults
            profiles[name] = {**profiles.get(name, _profile()), **data}
            old = OLD_DEFAULTS.get(name)
            if old and data.get("rotation") == old[0] and ("rules" not in data or data["rules"] == old[1]):
                # still the earlier built-in order: move to the guide order (recording and mode kept)
                order, _, rules = CLASS_DATA[name]
                profiles[name]["rotation"] = list(order)
                profiles[name]["rules"] = {k: list(v) for k, v in rules.items()}
                print(f"[{name}] order updated to the class guide: {' '.join(order)}")
            cleaned = clean_replay(profiles[name]["recorded"])
            if len(cleaned) < len(profiles[name]["recorded"]):
                print(f"[{name}] recording cleaned: {len(profiles[name]['recorded'])} -> "
                      f"{len(cleaned)} presses (spammed keys merged)")
                profiles[name]["recorded"] = cleaned
        print(f"Loaded saved profiles from {PROFILES_FILE.name}")
    return profiles


def save_profiles(profiles: dict, quiet: bool = False) -> None:
    write_atomic(PROFILES_FILE, json.dumps(profiles, indent=2), backup=True)
    if not quiet:
        print(f"Saved to {PROFILES_FILE.name}")


def load_settings() -> dict:
    settings = json.loads(json.dumps(DEFAULT_SETTINGS))  # deep copy
    saved = load_json(SETTINGS_FILE) or {}
    for key, value in saved.items():
        if isinstance(value, dict) and isinstance(settings.get(key), dict) and key in ("window", "sound_events"):
            settings[key].update(value)
        else:
            settings[key] = value
    return settings


def save_settings(settings: dict) -> None:
    write_atomic(SETTINGS_FILE, json.dumps(settings, indent=2), backup=True)


def describe(name: str, p: dict) -> str:
    line = f"[{name}] mode: {p['mode']} | rot: {' '.join(p['rotation'])} | gap: {p['gap']:.1f}s"
    if p.get("opener"):
        line += f" | opener: {' '.join(p['opener'])}"
    if p.get("execute"):
        line += f" | execute<{p.get('execute_below', 20):g}%: {' '.join(p['execute'])}"
    if p.get("boss"):
        line += f" | boss>{float(p.get('boss_after', 8)):g}s: {' '.join(p['boss'])}"
    if p["cooldowns"]:
        line += " | cd: " + " ".join(f"{k}={v:g}" for k, v in sorted(p["cooldowns"].items()))
    if p.get("rules"):
        line += " | if: " + " ".join(f"{k}:{'&'.join(v)}" for k, v in sorted(p["rules"].items()) if v)
    if p["recorded"]:
        line += f" | recorded: {len(p['recorded'])} presses @ x{p['speed']:.1f}"
    return line


# ---------------- skill engine ----------------
class Engine:
    """Decides which key to press next for the active profile."""

    MIN_RETRY = 1.0       # never press the same key again within this time (the icon needs a moment)
    OPENER_PATIENCE = 3.0  # wait this long for an opener skill to be ready before skipping it
    ROTATION_PATIENCE = 2.5  # rotation mode: wait this long for the next key before skipping it

    def __init__(self, profiles: dict, name: str, send=send_key, clock=time.monotonic, smart=None, extra=None):
        self.profiles = profiles
        self.send = send
        self.clock = clock
        self.smart = smart or (lambda: (False, 0.5))
        self.extra = extra or (lambda: 0.0)  # added wait (the game asked us to slow down)
        self.select(name)

    def select(self, name: str) -> None:
        self.name = name
        self.p = self.profiles[name]
        self.icon_ignore = set()
        self.reset()

    def reset(self) -> None:
        self.last_used: dict[str, float] = {}
        self.index = 0
        self.rec_index = 0
        self.last_key: str | None = None
        self.opener_queue: list[str] = []
        self.opener_started = 0.0
        self.fight_uses: dict[str, int] = {}
        self.skill_presses = 0                 # presses of keys other than 1 (auto attack)
        self.press_mark: dict[str, int] = {}   # skill_presses count when each key was last used
        self.waiting_since: float | None = None  # rotation mode: when we started waiting for the next key
        self.fight_started: float | None = None  # when the current target was first selected
        # keys whose skill bar icon can't be read (use listed cooldown) - kept until the class changes
        self.icon_ignore: set[str] = getattr(self, "icon_ignore", set())

    def new_fight(self) -> None:
        """A new target appeared: run the opener and reset 'once' rules."""
        self.opener_queue = list(self.p.get("opener", []))
        self.opener_started = self.clock()
        self.fight_started = self.opener_started
        self.fight_uses = {}

    def phase(self, state: dict | None) -> str:
        if self.opener_queue:
            return "opener"
        target = bool(state and state.get("target"))
        thp = state.get("thp") if target else None
        if self.p.get("execute") and thp is not None and thp < self.p.get("execute_below", 20):
            return "execute"
        if (self.p.get("boss") and target and self.fight_started is not None
                and self.clock() - self.fight_started >= float(self.p.get("boss_after", 8))):
            return "boss"  # this enemy takes long to kill: use the boss order
        return "main"

    def _cooled(self, key: str, now: float, state: dict | None) -> bool:
        """Off cooldown: from the skill bar icons when readable, else from the listed cooldown."""
        since = now - self.last_used.get(key, float("-inf"))
        cd = self.p["cooldowns"].get(key, 0.0)
        for pair, wait in self.p.get("lock_after", {}).items():
            # the game ignores this key for a moment right after some other skill (learned per pair, '5>2')
            before, _, after = pair.partition(">")
            if after == key and now - self.last_used.get(before, float("-inf")) < float(wait):
                return False
        icons = (state or {}).get("ready")
        if icons and key in icons and key not in self.icon_ignore:
            # The skill bar shows the real cooldown (haste included). Haste can at most
            # halve a cooldown, so half the listed cooldown is a safe minimum.
            return since >= max(self.MIN_RETRY, cd * 0.5) and bool(icons[key])
        return since >= cd

    def _allowed(self, key: str, now: float, state: dict | None) -> bool:
        """The key's rules pass (HP/MP, stacks, timing)."""
        rules = self.p.get("rules", {}).get(key, [])
        if not rules:
            return True
        mark = self.press_mark.get(key)
        ctx = {"last_key": self.last_key, "since": now - self.last_used.get(key, float("-inf")),
               "fight_uses": self.fight_uses.get(key, 0),
               "presses_since": float("inf") if mark is None else self.skill_presses - mark,
               "since_key": {k: now - t for k, t in self.last_used.items()}}
        return rules_pass(rules, state, ctx)

    def _ready(self, key: str, now: float, state: dict | None) -> bool:
        return self._cooled(key, now, state) and self._allowed(key, now, state)

    def _press(self, key: str, now: float) -> None:
        if key != "1":
            self.skill_presses += 1
        self.press_mark[key] = self.skill_presses
        self.last_used[key] = now
        self.last_key = key
        self.fight_uses[key] = self.fight_uses.get(key, 0) + 1
        self.send(key)

    def _gap(self, state: dict | None) -> float:
        enabled, smart_gap = self.smart()
        if enabled and state and state.get("ready"):
            gap = smart_gap + self.extra()  # the skill bar says when things are ready: short wait
        else:
            gap = self.p["gap"] + self.extra()
        return gap

    def step(self, state: dict | None = None, only: list[str] | None = None) -> float:
        """Press at most one key (limited to `only` if given). Returns how long to wait next."""
        p = self.p
        if p["mode"] == "recorded" and p["recorded"]:
            key, wait = p["recorded"][self.rec_index]
            self.rec_index = (self.rec_index + 1) % len(p["recorded"])
            if only is None or key in only:
                self.last_key = key
                self.send(key)
            elif only:
                self.send(only[0])
            return max(0.05, wait / p["speed"])

        now = self.clock()
        while self.opener_queue:
            key = self.opener_queue[0]
            if only is not None and key not in only:
                self.opener_queue.clear()  # e.g. mana saving kicked in: drop the opener
                break
            if self._ready(key, now, state):
                self.opener_queue.pop(0)
                self._press(key, now)
                return self._gap(state)
            if now - self.opener_started > self.OPENER_PATIENCE:
                self.opener_queue.pop(0)  # not coming off cooldown in time: skip it
                self.opener_started = now
                continue
            return 0.1

        phase = self.phase(state)
        keys = p["execute"] if phase == "execute" else (p["boss"] if phase == "boss" else p["rotation"])
        if not keys:
            return 0.2
        n = len(keys)
        in_order = p["mode"] == "rotation" and phase == "main"
        if in_order:
            # keep the sequence (e.g. 3 2 3 5 4): wait a little for the next key instead of
            # jumping ahead; skip it only if its rules block it or it takes too long
            for _ in range(n):
                i = self.index % n
                key = keys[i]
                usable = only is None or key in only
                if usable and self._allowed(key, now, state):
                    if self._cooled(key, now, state):
                        self.index = (i + 1) % n
                        self.waiting_since = None
                        self._press(key, now)
                        return self._gap(state)
                    # only wait if the listed cooldown says it's back soon
                    remaining = self.p["cooldowns"].get(key, 0.0) - (now - self.last_used.get(key, float("-inf")))
                    if self.waiting_since is None:
                        self.waiting_since = now
                    if remaining <= self.ROTATION_PATIENCE and now - self.waiting_since < self.ROTATION_PATIENCE:
                        return 0.1
                self.index = (i + 1) % n  # skip this key
                self.waiting_since = None
            return 0.1
        for key in keys:  # priority: first usable key wins
            if only is not None and key not in only:
                continue
            if self._ready(key, now, state):
                self._press(key, now)
                return self._gap(state)
        return 0.1  # everything on cooldown or blocked by rules


# ---------------- rotation recorder ----------------
class Recorder:
    """Watches your own skill-key presses in the game window and turns them into a replay."""

    def __init__(self, max_seconds: float = RECORD_SECONDS, countdown: float = 0.0, clock=time.monotonic):
        self.clock = clock
        self.begin = clock() + countdown
        self.end = self.begin + max_seconds
        self.events: list[tuple[str, float]] = []
        self.held: set[str] = set()
        self.announced = countdown <= 0
        self.vks = {k: key_vk(physical(k)) for k in SCAN_CODES}

    def poll(self) -> None:
        now = self.clock()
        if now < self.begin:
            return
        if not self.announced:
            print(f"Recording now - play your rotation in the game ({self.end - self.begin:.0f}s max, F11 to stop)")
            self.announced = True
        focused = game_focused()
        for key, vk in self.vks.items():
            down = focused and vk is not None and is_down(vk)
            if down and key not in self.held:
                self.events.append((key, now))
            if down:
                self.held.add(key)
            else:
                self.held.discard(key)

    def started(self) -> bool:
        return self.clock() >= self.begin

    def expired(self) -> bool:
        return self.clock() >= self.end

    def presses(self) -> list[tuple[str, float]]:
        return merge_spam(self.events)


def merge_spam(events: list[tuple[str, float]], window: float = SPAM_MERGE_SECONDS) -> list[tuple[str, float]]:
    """Mashing a key (2 2 2 within a moment) counts as one press, timed at the first one."""
    out: list[tuple[str, float]] = []
    prev_key, prev_t = None, float("-inf")
    for key, t in events:
        if not (key == prev_key and t - prev_t < window):
            out.append((key, t))
        prev_key, prev_t = key, t
    return out


def build_replay(events: list[tuple[str, float]]) -> list[list]:
    """Turn (key, time) presses into [key, wait-until-next] pairs. Last wait = median wait."""
    if len(events) < 2:
        return []
    waits = [round(min(10.0, max(0.1, b[1] - a[1])), 2) for a, b in zip(events, events[1:])]
    waits.append(round(statistics.median(waits), 2))
    return [[key, wait] for (key, _), wait in zip(events, waits)]


def clean_replay(replay: list[list]) -> list[list]:
    """Merge spammed presses in a saved replay ([key, wait] pairs)."""
    if len(replay) < 2:
        return replay
    events, t = [], 0.0
    for key, wait in replay:
        events.append((key, t))
        t += wait
    merged = merge_spam(events)
    return replay if len(merged) == len(events) else (build_replay(merged) or replay)


def learned_cooldowns(events: list[tuple[str, float]]) -> dict[str, float]:
    """Shortest time you left between two presses of the same key (a cooldown estimate)."""
    last: dict[str, float] = {}
    best: dict[str, float] = {}
    for key, t in events:
        if key in last:
            best[key] = round(min(best.get(key, float("inf")), t - last[key]), 1)
        last[key] = t
    return best


class AutoTuner:
    """Watches you play: your key presses plus the skill bar, then builds a priority order and
    real cooldowns (haste included). Skills you use the moment they come off cooldown rank highest."""

    def __init__(self, seconds: float, countdown: float = RECORD_COUNTDOWN, clock=time.monotonic):
        self.clock = clock
        self.recorder = Recorder(seconds, countdown, clock)
        self.ready_log: list[tuple[float, dict[str, bool]]] = []
        self.last_sample = 0.0

    def sample(self, state: dict | None) -> None:
        if self.recorder.started() and state and state.get("ready"):
            self.ready_log.append((self.clock(), dict(state["ready"])))

    def result(self) -> tuple[list[str], dict[str, float], str]:
        presses = self.recorder.presses()
        keys = sorted({k for k, _ in presses})
        if not presses:
            return [], {}, "no key presses seen"
        log = self.ready_log
        cds: dict[str, float] = {}
        reactions: dict[str, float] = {}
        if len(log) >= 5:
            for key in keys:
                durations = []
                for k, t in presses:
                    if k != key:
                        continue
                    # after the press the icon goes dark; time until it's ready again = cooldown
                    dark = next((lt for lt, r in log if t < lt <= t + 2.0 and not r.get(key, True)), None)
                    if dark is None:
                        continue
                    back = next((lt for lt, r in log if lt > dark and r.get(key, False)), None)
                    if back is not None:
                        durations.append(back - t)
                if durations:
                    cds[key] = round(statistics.median(durations), 1)
                delays = []
                for (t1, r1), (t2, r2) in zip(log, log[1:]):
                    if not r1.get(key, True) and r2.get(key, False):  # icon just became ready
                        nxt = next((t for k, t in presses if k == key and t >= t2 - 0.3), None)
                        if nxt is not None and nxt - t2 < 15:
                            delays.append(max(0.0, nxt - t2))
                if delays:
                    reactions[key] = statistics.median(delays)
            how = "from the skill bar"
        else:
            cds = learned_cooldowns(presses)
            how = "from your timing (skill bar not readable)"
        counts = {k: sum(1 for kk, _ in presses if kk == k) for k in keys}
        skills = [k for k in keys if k != "1"]
        skills.sort(key=lambda k: (reactions.get(k, 99.0), -counts[k]))
        order = skills + ["1"]
        return order, cds, how


# ---------------- session stats, log, sounds, alerts ----------------
class Stats:
    """Kills, deaths, potions, drops, skill presses and running time for this session."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.started = time.strftime("%Y-%m-%d %H:%M:%S")
        self.kills = self.deaths = self.potions = 0
        self.aoe = 0                       # extra kills the XP gains show (several enemies at once)
        self.presses: dict[str, int] = {}
        self.drops: dict[str, dict] = {}   # item -> {"count": pop-ups seen, "qty": last number shown}
        self.run_acc = 0.0
        self.run_since: float | None = None

    def set_running(self, on: bool) -> None:
        now = self.clock()
        if on and self.run_since is None:
            self.run_since = now
        elif not on and self.run_since is not None:
            self.run_acc += now - self.run_since
            self.run_since = None

    def run_time(self) -> float:
        return self.run_acc + (self.clock() - self.run_since if self.run_since is not None else 0.0)

    def per_hour(self, n: int) -> float:
        t = self.run_time()
        return n / t * 3600 if t >= 60 else 0.0

    def kills_per_hour(self) -> float:
        """Kills per hour incl. AoE kills (as Discord and compare show it; AoE is most kills when farming)."""
        return self.per_hour(self.kills + self.aoe)

    def summary(self) -> str:
        presses = " ".join(f"{k}x{v}" for k, v in sorted(self.presses.items())) or "none"
        drops = ", ".join(f"{n} x{d['qty']}" for n, d in self.drops.items()) or "none"
        aoe = f" +~{self.aoe} AoE" if self.aoe else ""
        return (f"ran {fmt_time(self.run_time())} | kills {self.kills}{aoe} ({self.kills_per_hour():.0f}/h) | "
                f"deaths {self.deaths} | potions {self.potions} | drops {drops} | presses {presses}")


def fmt_time(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def parse_duration(text: str) -> float:
    """'30m', '1h30m', '90s', '1.5h' -> seconds. A plain number means minutes."""
    t = text.strip().lower()
    if re.fullmatch(r"\d+(\.\d+)?", t):
        return float(t) * 60
    m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)h)?(?:(\d+(?:\.\d+)?)m)?(?:(\d+(?:\.\d+)?)s)?", t)
    if not m or not any(m.groups()):
        raise ValueError(text)
    h, mi, s = (float(g) if g else 0.0 for g in m.groups())
    return h * 3600 + mi * 60 + s


class SessionLog:
    """One CSV file per session in logs/, written as things happen (survives a hard stop)."""

    HEADER = ["time", "seconds", "event", "class", "detail"]

    def __init__(self, folder: Path | None = None):
        self.folder = folder or LOG_DIR
        self.path: Path | None = None
        self.t0 = time.monotonic()

    def event(self, name: str, game_class: str, detail: str = "") -> None:
        try:
            if self.path is None:
                self.folder.mkdir(exist_ok=True)
                self.path = self.folder / time.strftime("session_%Y%m%d_%H%M%S.csv")
                with self.path.open("w", newline="", encoding="utf-8") as f:
                    csv.writer(f).writerow(self.HEADER)
            with self.path.open("a", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow([time.strftime("%Y-%m-%d %H:%M:%S"),
                                        f"{time.monotonic() - self.t0:.0f}", name, game_class, detail])
        except OSError:
            pass


SOUNDS = {
    "death": [(440, 250), (330, 250), (220, 450)],
    "lowhp": [(700, 180), (700, 180)],
    "goal": [(660, 150), (880, 300)],
    "notarget": [(520, 250)],
    "class": [(1000, 90)],
    "drop": [(1200, 60)],
    "kill": [(880, 45)],
    "test": [(660, 120), (880, 120), (1100, 180)],
    "wanted": [(988, 120), (1319, 120), (988, 120), (1319, 260)],
    "quest": [(784, 120), (988, 120), (1175, 240)],
    "invfull": [(600, 160), (450, 260)],
    "disconnect": [(300, 300), (300, 300), (300, 500)],
}

# events you can switch on/off one by one (settings["sound_events"])
SOUND_EVENTS = {"goal": "goal / timer done", "death": "death", "lowhp": "low HP pause",
                "notarget": "no enemy", "drop": "item drop", "class": "class switch", "kill": "every kill",
                "wanted": "wanted item", "quest": "quest ready", "invfull": "bag / drop box full",
                "disconnect": "disconnect / stuck"}


def tone_wav(notes: list[tuple[int, int]], volume: float) -> bytes:
    """A small WAV (sine tones with soft edges) at the given volume 0-100."""
    import array
    import io
    import math
    import wave
    rate = 22050
    v = max(0.0, min(100.0, volume)) / 100
    amp = 30000 * v * v  # squared: the slider feels even to the ear
    samples = array.array("h")
    for freq, ms in notes:
        n = int(rate * ms / 1000)
        fade = max(1, int(rate * 0.006))
        step = 2 * math.pi * freq / rate
        for i in range(n):
            edge = min(1.0, i / fade, (n - 1 - i) / fade)
            samples.append(int(amp * edge * math.sin(step * i)))
        samples.extend([0] * int(rate * 0.03))  # short gap between notes
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())
    return buf.getvalue()


def beep(kind: str, enabled: bool = True, volume: float = 60) -> None:
    if not enabled or winsound is None or volume <= 0 or kind not in SOUNDS:
        return

    def play():
        try:
            winsound.PlaySound(tone_wav(SOUNDS[kind], volume), winsound.SND_MEMORY)
        except (RuntimeError, OSError):
            for freq, ms in SOUNDS[kind]:  # fallback: system beeper (no volume control)
                winsound.Beep(freq, ms)

    threading.Thread(target=play, daemon=True).start()


# Discord alert look: kind -> (title, colour)
DISCORD_STYLE = {
    "death":      ("\U0001F480 You died", 0xC0392B),
    "lowhp":      ("\u2764\ufe0f Low HP - paused", 0xE67E22),
    "disconnect": ("\U0001F50C Disconnected?", 0xE74C3C),
    "goal":       ("\U0001F3AF Goal reached", 0x2ECC71),
    "wanted":     ("\u2B50 Wanted drop!", 0xF1C40F),
    "invfull":    ("\U0001F392 Bag almost full", 0xE67E22),
    "quest":      ("\U0001F4DC Quest ready to turn in", 0x3498DB),
    "test":       ("\u2705 Test message", 0x95A5A6),
    "first":      ("\U0001F195 First-ever drop", 0x9B59B6),
    "session":    ("\U0001F3C1 Session ended", 0x7F8C8D),
    "dropbox":    ("\U0001F4E6 Drop box filling up", 0xE67E22),
    "status":     ("\U0001FA7A Helper status", 0x95A5A6),
    "restart":    ("\U0001F504 Restarting", 0x7F8C8D),
    "crash":      ("\U0001F4A5 Helper crashed", 0xC0392B),
    "health":     ("\U0001FA7A Helper slowing down", 0xE67E22),
    "summary":    ("\U0001F4CA Farming summary", 0x34495E),
    "chat":       ("\U0001F4AC Game chat", 0x1ABC9C),
    "advice":     ("\U0001F50E Drop check", 0x5865F2),
    "wiki":       ("\U0001F4D6 AQW Wiki", 0x5865F2),
    "reset":      ("\u23F0 Daily reset soon", 0xF39C12),
    "week":       ("\U0001F4C5 Your week in AQW", 0x8E44AD),
}


def discord_mention(ping: str) -> tuple[str, dict]:
    """'123456' (role id) / '<@&123>' / 'user:123' / '<@123>' / '@here' / '@everyone' -> (text, allowed_mentions)."""
    p = (ping or "").strip()
    m = re.fullmatch(r"<@&(\d{5,25})>|(\d{5,25})|role:(\d{5,25})", p)
    if m:
        rid = next(g for g in m.groups() if g)
        return f"<@&{rid}>", {"parse": [], "roles": [rid]}
    m = re.fullmatch(r"<@!?(\d{5,25})>|user:(\d{5,25})", p)
    if m:
        uid = next(g for g in m.groups() if g)
        return f"<@{uid}>", {"parse": [], "users": [uid]}
    if p.lower() in ("@here", "here", "@everyone", "everyone"):
        return "@" + p.lower().lstrip("@"), {"parse": ["everyone"]}
    return "", {"parse": []}


def discord_payload(kind: str, text: str, fields: list[tuple[str, str]] | None = None, ping: str = "") -> dict:
    """A tidy Discord message: the ping on its own, then one embed (title, what happened, a few facts)."""
    title, colour = DISCORD_STYLE.get(kind, ("\U0001F514 Alert", 0x7F8C8D))
    mention, allowed = discord_mention(ping)
    embed = {"title": title, "description": text[:3800], "color": colour,
             "footer": {"text": "AQW helper"},
             "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    if fields:
        embed["fields"] = [{"name": n, "value": v[:200], "inline": True} for n, v in fields if v][:9]
    return {"username": "AQW Helper", "content": mention, "embeds": [embed], "allowed_mentions": allowed}


DISCORD_API = "https://discord.com/api/v10"


def discord_api(method: str, path: str, token: str, body: dict | None = None) -> tuple[int, object, dict]:
    """One Discord REST call with a bot token -> (HTTP status, parsed JSON or None, headers)."""
    import urllib.error
    import urllib.request
    req = urllib.request.Request(DISCORD_API + path, method=method,
                                 data=json.dumps(body).encode("utf-8") if body is not None else None,
                                 headers={"Authorization": f"Bot {token}", "Content-Type": "application/json",
                                          "User-Agent": "DiscordBot (local helper, 1.0)"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None), dict(resp.headers)
    except urllib.error.HTTPError as err:
        try:
            data = json.loads(err.read() or b"null")
        except ValueError:
            data = None
        return err.code, data, dict(err.headers or {})
    except (urllib.error.URLError, OSError, ValueError):
        return 0, None, {}


def frame_png(frame: "Frame", step: int = 2) -> bytes:
    """The game picture as a PNG, every `step`-th pixel (half size by default) - plain Python, no extra modules."""
    import zlib
    data = frame.data if isinstance(frame.data, (bytes, bytearray)) else bytes(frame.data)
    w2, stride = frame.width // step, frame.width * 4
    rows = []
    for y in range(0, frame.height - step + 1, step):
        px = data[y * stride:y * stride + w2 * step * 4]
        out = bytearray(3 * w2)
        out[0::3], out[1::3], out[2::3] = px[2::4 * step], px[1::4 * step], px[0::4 * step]
        rows.append(b"\x00" + bytes(out))

    def chunk(tag: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w2, len(rows), 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows), 6)) + chunk(b"IEND", b""))


def notify_file(url: str, payload: dict, filename: str, data: bytes, done=None) -> None:
    """Post a discord_payload with one attached file (e.g. a screenshot) to a webhook, in the background."""
    if not url:
        return
    import uuid
    boundary = "aqwhelper" + uuid.uuid4().hex
    payload = dict(payload, attachments=[{"id": 0, "filename": filename}])
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\n"
            f"Content-Type: application/json\r\n\r\n{json.dumps(payload)}\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"files[0]\"; filename=\"{filename}\"\r\n"
            f"Content-Type: image/png\r\n\r\n").encode("utf-8") + data + f"\r\n--{boundary}--\r\n".encode("ascii")

    def post():
        import urllib.error
        import urllib.request
        try:
            req = urllib.request.Request(url, data=body, headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}", "User-Agent": "auto-skills"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                ok, info = 200 <= resp.status < 300, f"HTTP {resp.status}"
        except (urllib.error.URLError, ValueError, OSError) as err:
            ok, info = False, str(err)
        if done:
            done(ok, info)

    threading.Thread(target=post, daemon=True).start()


SCREEN_ALERTS = {"death", "disconnect", "invfull", "lowhp", "goal", "dropbox"}   # alerts that get a screenshot


def bot_post(token: str, channel: str, payload: dict, png: bytes | None = None, done=None,
             reply_to: str | None = None) -> None:
    """Post a discord_payload as the bot (when no webhook is set), with an optional screenshot,
    in the background. done(ok, info) is called after; info starts with the HTTP status."""
    body = {k: v for k, v in payload.items() if k != "username"}   # a bot posts under its own name
    if reply_to:
        body["message_reference"] = {"message_id": str(reply_to), "fail_if_not_exists": False}

    def post():
        import urllib.error
        import urllib.request
        url = f"{DISCORD_API}/channels/{channel}/messages"
        headers = {"Authorization": f"Bot {token}", "User-Agent": "DiscordBot (local helper, 1.0)"}
        if png:
            import uuid
            boundary = "aqwhelper" + uuid.uuid4().hex
            pl = dict(body, attachments=[{"id": 0, "filename": "screen.png"}])
            data = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\n"
                    f"Content-Type: application/json\r\n\r\n{json.dumps(pl)}\r\n"
                    f"--{boundary}\r\nContent-Disposition: form-data; name=\"files[0]\"; filename=\"screen.png\"\r\n"
                    f"Content-Type: image/png\r\n\r\n").encode("utf-8") + png + f"\r\n--{boundary}--\r\n".encode("ascii")
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        else:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        ok, info = False, "?"
        for attempt in range(2):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=30) as resp:
                    ok, info = 200 <= resp.status < 300, f"HTTP {resp.status}"
                break
            except urllib.error.HTTPError as err:
                ok, info = False, f"HTTP {err.code}"
                if err.code == 429 and attempt == 0:   # rate limited: wait as told, once
                    try:
                        time.sleep(min(10.0, float(json.loads(err.read() or b"{}").get("retry_after", 2))))
                    except (ValueError, AttributeError):
                        time.sleep(2)
                    continue
                break
            except (urllib.error.URLError, ValueError, OSError) as err:
                ok, info = False, str(err)
                break
        if done:
            done(ok, info)

    threading.Thread(target=post, daemon=True).start()


def notify(url: str, text, done=None) -> None:
    """Post a message (plain text or a discord_payload dict) to a Discord webhook in the background.
    done(ok, info) is called after."""
    if not url:
        return
    body = text if isinstance(text, dict) else {"content": str(text)[:1900], "allowed_mentions": {"parse": []}}

    def post():
        import urllib.error
        import urllib.request
        try:
            req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                         headers={"Content-Type": "application/json", "User-Agent": "auto-skills"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                ok, info = 200 <= resp.status < 300, f"HTTP {resp.status}"
        except (urllib.error.URLError, ValueError, OSError) as err:
            ok, info = False, str(err)
        if done:
            done(ok, info)

    threading.Thread(target=post, daemon=True).start()


# ---------------- reading text from the game (Windows text recognition) ----------------
OCR_SERVER = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapTransform, Windows.Graphics, ContentType = WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, [Type]$type) {
    $task = $asTaskGeneric.MakeGenericMethod($type).Invoke($null, @($op))
    $task.Wait(-1) | Out-Null
    $task.Result
}
$engine = $null
try {
    $null = [Windows.Globalization.Language, Windows.Foundation, ContentType = WindowsRuntime]
    foreach ($tag in @('en-US', 'en-GB', 'en')) {
        $lang = New-Object Windows.Globalization.Language($tag)
        if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($lang)) {
            $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang); break
        }
    }
} catch { $engine = $null }
if ($engine -eq $null) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
[Console]::Out.WriteLine("READY"); [Console]::Out.Flush()
while ($true) {
    $path = [Console]::In.ReadLine()
    if ($path -eq $null -or $path -eq 'EXIT') { break }
    $box = $path.StartsWith('BOX ')
    if ($box) { $path = $path.Substring(4) }
    $up = 1.0
    if ($path.StartsWith('UP')) {
        $sp = $path.IndexOf(' ')
        $up = [double]::Parse($path.Substring(2, $sp - 2), [Globalization.CultureInfo]::InvariantCulture)
        $path = $path.Substring($sp + 1)
    }
    try {
        $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
        $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        if ($up -gt 1.0) {
            # small game window: enlarge first, OCR misses letters under ~10 px (boxes come back enlarged)
            $tr = New-Object Windows.Graphics.Imaging.BitmapTransform
            $tr.ScaledWidth = [uint32][math]::Round($decoder.PixelWidth * $up)
            $tr.ScaledHeight = [uint32][math]::Round($decoder.PixelHeight * $up)
            $tr.InterpolationMode = [Windows.Graphics.Imaging.BitmapInterpolationMode]::Cubic
            $bitmap = Await ($decoder.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8,
                [Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied, $tr,
                [Windows.Graphics.Imaging.ExifOrientationMode]::IgnoreExifOrientation,
                [Windows.Graphics.Imaging.ColorManagementMode]::DoNotColorManage)) ([Windows.Graphics.Imaging.SoftwareBitmap])
        } else {
            $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        }
        $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $stream.Dispose()
        if ($box) {
            $items = foreach ($l in $result.Lines) {
                $x1 = 99999; $y1 = 99999; $x2 = 0; $y2 = 0
                $ws = foreach ($w in $l.Words) { $r = $w.BoundingRect
                    if ($r.X -lt $x1) { $x1 = $r.X }; if ($r.Y -lt $y1) { $y1 = $r.Y }
                    if ($r.X + $r.Width -gt $x2) { $x2 = $r.X + $r.Width }
                    if ($r.Y + $r.Height -gt $y2) { $y2 = $r.Y + $r.Height }
                    @{t = $w.Text; b = @([int]$r.X, [int]$r.Y, [int]($r.X + $r.Width), [int]($r.Y + $r.Height))} }
                @{t = $l.Text; b = @([int]$x1, [int]$y1, [int]$x2, [int]$y2); w = @($ws)} }
            $text = ConvertTo-Json -Compress -Depth 6 -InputObject @($items)
        } else {
            $text = ($result.Lines | ForEach-Object { $_.Text }) -join ' | '
        }
        [Console]::Out.WriteLine("OK " + $text)
    } catch { [Console]::Out.WriteLine("ERR " + $_.Exception.Message) }
    [Console]::Out.Flush()
}
"""
OCR_DIR = Path(tempfile.gettempdir()) / "auto_skills"


class OcrWorker:
    """One long-running PowerShell process doing Windows text recognition (~50-150 ms per image).
    Watchdog: an answer that takes longer than TIMEOUT means the process hung - it is stopped and
    a fresh one is started on the next read (so a stuck OCR never freezes the drop tracking)."""

    TIMEOUT = 10.0
    START_TIMEOUT = 40.0

    def __init__(self):
        self.proc: subprocess.Popen | None = None
        self.lock = threading.Lock()
        self.counter = 0
        self.failed = False
        self.answers = None              # queue of lines from the process (filled by a reader thread)
        self.stats = {"reads": 0, "slow": 0, "restarts": 0, "errors": 0, "ms": 0.0}

    def _start(self) -> bool:
        import queue
        try:
            OCR_DIR.mkdir(exist_ok=True)
            script = OCR_DIR / "ocr_server.ps1"
            script.write_text(OCR_SERVER, encoding="utf-8")
            self.proc = subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                encoding="utf-8", errors="replace",  # item names can have accents
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            answers = self.answers = queue.Queue()
            proc = self.proc

            def pump():   # its own thread: a read that never comes back can't block the helper
                try:
                    for line in proc.stdout:
                        answers.put(line)
                except (OSError, ValueError):
                    pass
                answers.put(None)
            threading.Thread(target=pump, daemon=True).start()
            if (self._answer(self.START_TIMEOUT) or "").strip() == "READY":
                return True
        except OSError:
            pass
        self._stop()
        self.failed = True
        return False

    def _answer(self, timeout: float) -> str | None:
        import queue
        try:
            return self.answers.get(timeout=timeout)
        except queue.Empty:
            return None

    def _stop(self) -> None:
        proc, self.proc = self.proc, None
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass

    def read(self, image: Frame, boxes: bool | str = False, up: float = 1.0):
        """Text of the picture (lines joined by ' | '); with boxes=True a list of (text, (x1, y1, x2, y2));
        with boxes="words" a list of (text, box, [(word, box), ...]). up > 1: the OCR process enlarges the
        picture that much first (small text); boxes are still in the picture's own pixels."""
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                if self.proc is not None or self.stats["reads"]:
                    self.stats["restarts"] += 1
                if not self._start():
                    return None
            for _ in range(5):  # the helper can keep a just-read file open briefly: use a fresh name
                self.counter += 1
                path = OCR_DIR / f"img_{os.getpid()}_{self.counter % 40}.bmp"  # own names: a 2nd copy can't clash
                try:
                    save_bmp(path, image)
                    break
                except OSError:
                    continue
            else:
                return None
            started = time.monotonic()
            try:
                self.proc.stdin.write(("BOX " if boxes else "") + (f"UP{up:.2f} " if up > 1.0 else "")
                                      + str(path) + "\n")
                self.proc.stdin.flush()
            except (OSError, ValueError):
                self._stop()
                return None
            line = self._answer(self.TIMEOUT)
            took = time.monotonic() - started
            self.stats["reads"] += 1
            self.stats["ms"] += took * 1000
            if line is None:          # hung (or died): start over next time
                self.stats["slow"] += 1
                self._stop()
                return None
            line = line.strip()
            if not line.startswith("OK "):
                self.stats["errors"] += 1
                return None
            body = line[3:].strip()
            if not boxes:
                return body
            try:
                data = json.loads(body) if body and body != "null" else []
            except ValueError:
                return None
            if isinstance(data, dict):
                data = [data]
            k = up if up > 1.0 else 1.0

            def back(b) -> tuple:
                return tuple(round(v / k) for v in b) if k != 1.0 else tuple(b)
            if boxes != "words":
                return [(str(d["t"]), back(d["b"])) for d in data if isinstance(d, dict)]
            out = []
            for d in data:
                if not isinstance(d, dict):
                    continue
                ws = d.get("w") or []
                ws = [ws] if isinstance(ws, dict) else ws
                out.append((str(d["t"]), back(d["b"]),
                            [(str(w["t"]), back(w["b"])) for w in ws if isinstance(w, dict) and "b" in w]))
            return out

    def close(self) -> None:
        with self.lock:
            if self.proc and self.proc.poll() is None:
                try:
                    self.proc.stdin.write("EXIT\n")
                    self.proc.stdin.flush()
                except OSError:
                    pass


OCR = OcrWorker()


def crop_scaled(frame: Frame, x1: int, y1: int, x2: int, y2: int, k: int = 3) -> Frame:
    w, h = (x2 - x1) * k, (y2 - y1) * k
    out = bytearray(w * h * 4)
    for y in range(h):
        row = (y1 + y // k)
        for x in range(w):
            r, g, b = frame.pixel(x1 + x // k, row)
            i = (y * w + x) * 4
            out[i:i + 4] = bytes((b, g, r, 255))
    return Frame(w, h, bytes(out))


def read_stage_text(box: tuple, frame: Frame | None = None, k: int = 3) -> str | None:
    frame = frame or capture_game()
    if frame is None:
        return None
    s, ox, oy = stage_transform(frame.width, frame.height)
    x1, y1, x2, y2 = box
    crop = crop_scaled(frame, round(ox + x1 * s), round(oy + y1 * s), round(ox + x2 * s), round(oy + y2 * s), k)
    return OCR.read(crop)


def read_class_text(frame: Frame | None = None) -> str | None:
    """Text of the class line under your name, e.g. 'Void Highlord, Rank 10' (None if unreadable)."""
    return read_stage_text(CLASS_TEXT_BOX, frame) or None


def read_name_text(frame: Frame | None = None) -> str | None:
    """Your character's name from the top left (OCR reads '_' as a space: 'NOVA SEVEN')."""
    text = read_stage_text(NAME_TEXT_BOX, frame)
    text = " ".join((text or "").split())
    return text if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 _'.-]{1,24}", text) else None


SKILL_TIP_AREA = (600, 40, 958, 494)   # stage area where the white skill info box appears (bottom right)


def find_tip_box(frame: Frame) -> tuple[int, int, int, int] | None:
    """Stage box of the white skill info box, or None. Found as the widest block of white columns, then
    the rows inside it that are mostly white (text lines leave plenty of white around them)."""
    s, ox, oy = stage_transform(frame.width, frame.height)
    X1, Y1, X2, Y2 = SKILL_TIP_AREA

    def white(X: int, Y: int) -> bool:
        r, g, b = frame.pixel(int(ox + (X + 0.5) * s), int(oy + (Y + 0.5) * s))
        return r >= 232 and g >= 232 and b >= 232
    grid = [[white(X, Y) for X in range(X1, X2)] for Y in range(Y1, Y2)]

    def longest(flags: list[bool], gap: int) -> tuple[int, int] | None:
        best, start, last = None, None, None
        for i, f in enumerate(flags + [False] * (gap + 1)):
            if f:
                start = i if start is None or i - last > gap + 1 else start
                last = i
            elif start is not None and i - last > gap:
                if best is None or last - start > best[1] - best[0]:
                    best = (start, last)
                start = None
        return best
    cols = [sum(row[i] for row in grid) >= 30 for i in range(X2 - X1)]
    xr = longest(cols, 2)
    if xr is None or xr[1] - xr[0] < 90:
        return None
    width = xr[1] - xr[0] + 1
    rows = [sum(row[xr[0]:xr[1] + 1]) >= 0.55 * width for row in grid]
    yr = longest(rows, 4)
    if yr is None or yr[1] - yr[0] < 20:
        return None
    return X1 + xr[0], Y1 + yr[0], X1 + xr[1] + 1, Y1 + yr[1] + 1


def read_skill_tip(frame: Frame) -> list[str] | None:
    """The text lines of the skill info box on screen (None if there's no box)."""
    box = find_tip_box(frame)
    if box is None:
        return None
    s, ox, oy = stage_transform(frame.width, frame.height)
    x1, y1 = int(ox + box[0] * s), int(oy + box[1] * s)
    x2, y2 = int(ox + box[2] * s), int(oy + box[3] * s)
    img = crop_scaled(frame, x1, y1, x2, y2, 1 if s >= 1.5 else 2)
    lines = OCR.read(img, boxes=True)
    return [ln[0] for ln in lines] if lines else None


# ---------------- what OCR had to correct (the `ocr` command, logs/ocr_samples) ----------------
class OcrLog:
    """Counts per screen area of reads and corrections, the latest corrections, and a small enlarged
    picture of each corrected spot in logs/ocr_samples/ (the newest KEEP), so misreads can be seen,
    measured and turned into tests."""

    KEEP = 200

    def __init__(self):
        self.lock = threading.Lock()
        self.counts: dict[str, dict[str, int]] = {}
        self.recent: list[tuple[str, str, str, str, str]] = []   # (time, area, read, used, picture file or '')
        self.folder: Path | None = None                     # set by the App (None: no pictures)

    def count(self, area: str, what: str = "reads", n: int = 1) -> None:
        with self.lock:
            c = self.counts.setdefault(area, {})
            c[what] = c.get(what, 0) + n

    def note(self, area: str, read: str, used: str, frame: "Frame | None" = None, box: tuple | None = None) -> str:
        """One correction: OCR said `read`, the helper used `used` (box: frame pixels of the spot).
        Returns the picture's file name ('' when none was saved)."""
        self.count(area, "fixed")
        name = self._picture(area, read, used, frame, box)
        with self.lock:
            self.recent = (self.recent + [(time.strftime("%H:%M:%S"), area, read, used, name)])[-30:]
        return name

    def _picture(self, area: str, read: str, used: str, frame: "Frame | None", box: tuple | None) -> str:
        if self.folder is None or frame is None or box is None:
            return ""
        try:
            x1, y1, x2, y2 = (int(v) for v in box)
            x1, y1 = max(0, x1 - 6), max(0, y1 - 4)
            x2, y2 = min(frame.width, x2 + 6), min(frame.height, y2 + 4)
            if x2 - x1 < 2 or y2 - y1 < 2 or (x2 - x1) * (y2 - y1) > 400 * 60:
                return ""
            self.folder.mkdir(parents=True, exist_ok=True)

            def safe(t: str) -> str:
                return re.sub(r"[^A-Za-z0-9]+", "_", t)[:30].strip("_") or "_"
            name = f"{time.strftime('%Y%m%d_%H%M%S')}_{area}_{safe(read)}__{safe(used)}.png"
            (self.folder / name).write_bytes(frame_png(crop_scaled(frame, x1, y1, x2, y2, 3), 1))
            files = sorted(self.folder.glob("*.png"))
            for old in files[:-self.KEEP]:
                old.unlink(missing_ok=True)
            return name
        except (OSError, ValueError):
            return ""

    def lines(self) -> tuple[list[str], list[tuple]]:
        """(one line per area, the latest corrections)."""
        with self.lock:
            counts = {a: dict(c) for a, c in self.counts.items()}
            recent = list(self.recent)
        out = []
        for area in sorted(counts):
            c = counts[area]
            reads, fixed = c.get("reads", 0), c.get("fixed", 0)
            extra = "".join(f", {c[k]} {k}" for k in sorted(c) if k not in ("reads", "fixed"))
            share = f" ({fixed / reads:.1%})" if reads else ""
            out.append(f"{area}: {reads} read, {fixed} corrected{share}{extra}")
        return out, recent


OCR_LOG = OcrLog()


# ---------------- reading numbers by their shape ----------------
# Amounts ('x 112'), quest progress ('3/10') and the like are drawn in one font. Each digit's shape
# (a small grid of its light pixels) is learned from reads OCR gets right, then numbers are read by
# matching shapes - this doesn't drop or invent a digit the way OCR does ('x 11' read as 'x 1').
# A character is only trusted after OCR read it in CONFIRM different places / amounts (a shape that
# looks like another trusted character is never learned), and a number is only taken from shapes
# when every character matches one clearly; otherwise OCR's text is used.
# (Checked on 423 real digits from the drop box and quest list: 422 read right, 1 unsure, none wrong.)
# Only amounts ('x 12'), progress ('3/10') and the XP counter are read this way: damage pop-ups, chat and
# skill countdowns use other fonts, and learning those once turned a '1' into a '2'.
GLYPH_W, GLYPH_H = 8, 12
NUM_WORD_RE = re.compile(r"^[xX\u00d7]?[\dOoIl|/]{1,12}$")


def number_text(word: str) -> str | None:
    """An amount / progress word in plain form ('xl1' -> 'x11', 'O/1' -> '0/1'); None if it isn't one."""
    w = word.strip()
    if not NUM_WORD_RE.match(w) or not re.search(r"\d", w):
        return None
    head = "x" if w[:1] in "xX\u00d7" else ""
    body = w[len(head):].translate(str.maketrans("OoIl|", "00111"))
    if not body or body[0] == "/" or body[-1] == "/" or body.count("/") > 1:
        return None
    return head + body


def glyph_cuts(frame: "Frame", x1, y1, x2, y2) -> list[tuple]:
    """The light marks inside a frame box, split where a column is empty:
    [(x1, y1, x2, y2, shape, width / height, (r, g, b))] - shape is the mark's lightness on a GLYPH_W x GLYPH_H
    grid, one digit 0-9 per cell (grey levels, not just on/off: text drawn half a pixel further
    over looks almost the same that way)."""
    x1, y1 = max(0, int(x1)), max(0, int(y1))
    x2, y2 = min(frame.width, int(x2)), min(frame.height, int(y2))
    if x2 - x1 < 2 or y2 - y1 < 4:
        return []
    d, fw = frame.data, frame.width
    lit, rgb = [], []
    for y in range(y1, y2):
        row = []
        rgb.append([])
        for x in range(x1, x2):
            i = (y * fw + x) * 4
            b, g, r = d[i], d[i + 1], d[i + 2]
            rgb[-1].append((r, g, b))
            # light text of any colour (white, gold for rare items and XP); the dark outline splits the digits
            row.append(min(1.0, max(0.0, (max(r, g, b) - 60) / 160)))
        lit.append(row)
    w, h = x2 - x1, y2 - y1
    on = [[v >= 0.5 for v in row] for row in lit]
    cols = [any(on[y][x] for y in range(h)) for x in range(w)]
    runs, start = [], None
    for x, c in enumerate(cols + [False]):
        if c and start is None:
            start = x
        elif not c and start is not None:
            runs.append((start, x))
            start = None
    cuts = []
    for a, b in runs:
        ys = [y for y in range(h) if any(on[y][x] for x in range(a, b))]
        top, bot = ys[0], ys[-1] + 1
        gw, gh = b - a, bot - top
        cells = []
        for gy in range(GLYPH_H):
            ya, yb = top + gy * gh / GLYPH_H, top + (gy + 1) * gh / GLYPH_H
            for gx in range(GLYPH_W):
                xa, xb = a + gx * gw / GLYPH_W, a + (gx + 1) * gw / GLYPH_W
                tot = area = 0.0
                for y in range(int(ya), min(h, int(-(-yb // 1)))):
                    wy = min(yb, y + 1) - max(ya, y)
                    if wy <= 0:
                        continue
                    for x in range(int(xa), min(w, int(-(-xb // 1)))):
                        wx = min(xb, x + 1) - max(xa, x)
                        if wx > 0:
                            tot += lit[y][x] * wx * wy
                            area += wx * wy
                cells.append(str(min(9, round(9 * tot / area))) if area else "0")
        px = [rgb[y][x] for y in range(top, bot) for x in range(a, b) if on[y][x]]
        colour = tuple(sum(p[k] for p in px) // len(px) for k in range(3))
        cuts.append((x1 + a, y1 + top, x1 + b, y1 + bot, "".join(cells), gw / gh, colour))
    return cuts


def word_cuts(frame: "Frame", box: tuple, last: bool) -> list[tuple]:
    """The marks of one OCR word (frame pixels). The box is widened a little - to the right too when the
    word ends its line, where OCR tends to lose a digit ('x 11' boxed as 'x 1')."""
    x1, y1, x2, y2 = (int(v) for v in box)
    h = max(1, y2 - y1)
    pad = max(2, round(h * 0.2))
    cuts = glyph_cuts(frame, x1 - 1, y1 - pad, x2 + (round(h * 0.8) if last else 1), y2 + pad)
    if not cuts:
        return []
    tall = max(c[3] - c[1] for c in cuts)
    keep = []
    for c in cuts:
        if c[3] - c[1] < 0.45 * tall:
            continue                      # specks
        if c[2] <= x1:
            continue                      # the end of the word before
        if c[0] >= x2:
            if not keep or c[0] - keep[-1][2] > 0.45 * tall:
                break                     # past the word, after a space: something else
            ref = keep[0]
            if abs((c[3] - c[1]) - (ref[3] - ref[1])) > 0.2 * tall or \
                    sum(abs(p - q) for p, q in zip(c[6], ref[6])) > 90:
                break                     # another colour or size: the gold AC logo after a white amount
        keep.append(c)
    return keep


def glyph_dist(shape: str, aspect: float, rel: float, g: dict) -> float:
    """How different a mark is from a learned shape (same character drawn again: ~0-8, other digits: 12+)."""
    return sum(abs(ord(a) - ord(b)) for a, b in zip(shape, g["b"])) / 9 + 3 * abs(aspect - g["a"]) + 3 * abs(rel - g["r"])


class GlyphReader:
    CONFIRM = 3        # different places / amounts a character must have been read in before it's trusted
    MAX_PER = 16       # shapes kept per character and size (the same digit drawn at a slightly different spot)
    SURE = 10.0        # a match must be at most this far ...
    GAP = 4.0          # ... and this much nearer than the best other character
    SAME = 2.0         # a shape this near one already kept is the same one

    VERSION = 2        # files of older versions learned from every number on screen: start again

    def __init__(self, path: Path | None = None):
        self.path = path
        self.glyphs: list[dict] = []
        self.dirty = False
        self.lock = threading.Lock()
        self.last_used: list[dict] = []    # the shapes the latest read matched
        self.fixes: list[dict] = []        # latest numbers changed by shape (for 'ocr' / 'ocr undo')

    def load(self, path: Path | None = None) -> None:
        self.path = path or self.path
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("v") != self.VERSION:
                self.glyphs = []
                return
            self.glyphs = [g for g in data.get("glyphs", []) if isinstance(g, dict)
                           and len(g.get("b", "")) == GLYPH_W * GLYPH_H and str(g.get("c")) in list("0123456789x/")
                           and isinstance(g.get("ctx"), list)]
        except (OSError, ValueError, AttributeError, TypeError):
            self.glyphs = []

    def save(self) -> None:
        if not self.dirty or self.path is None:
            return
        try:
            with self.lock:
                body = json.dumps({"v": self.VERSION, "glyphs": self.glyphs}, separators=(",", ":"))
                self.dirty = False
            write_atomic(self.path, body)
        except OSError:
            pass

    def _trusted(self) -> set[str]:
        seen: dict[str, set] = {}
        for g in self.glyphs:
            seen.setdefault(g["c"], set()).update(g["ctx"])
        return {c for c, ctx in seen.items() if len(ctx) >= self.CONFIRM}

    def known(self) -> str:
        """Characters with trusted shapes, e.g. '0123456789/'."""
        with self.lock:
            return "".join(sorted(self._trusted()))

    def _best(self, bits, aspect, rel, h, which: dict | None = None) -> dict[str, float]:
        """Distance to the nearest trusted shape of each character (which: character -> that shape)."""
        best: dict[str, float] = {}
        trusted = self._trusted()
        for g in self.glyphs:
            if g["c"] not in trusted or abs(g["h"] - h) > max(2, h * 0.15):
                continue
            dd = glyph_dist(bits, aspect, rel, g)
            if dd < best.get(g["c"], 1e9):
                best[g["c"]] = dd
                if which is not None:
                    which[g["c"]] = g
        return best

    def read(self, cuts: list[tuple]) -> str | None:
        """The characters of these marks, or None unless every one clearly matches a trusted shape."""
        if not cuts:
            return None
        tall = max(c[3] - c[1] for c in cuts)
        out, used = [], []
        with self.lock:
            self.last_used = []
            for c in cuts:
                h = c[3] - c[1]
                which: dict = {}
                best = self._best(c[4], c[5], h / tall, h, which)
                if not best:
                    return None
                ranked = sorted(best.items(), key=lambda kv: kv[1])
                d1 = ranked[0][1]
                d2 = ranked[1][1] if len(ranked) > 1 else 1e9
                if d1 > self.SURE or d2 - d1 < self.GAP:
                    return None
                out.append(ranked[0][0])
                used.append(which[ranked[0][0]])
            self.last_used = used
        return "".join(out)

    def note_fix(self, read: str, used: str, picture: str = "") -> None:
        """A number was changed by shape: remember which shapes did it, so 'ocr undo' can forget them."""
        with self.lock:
            self.fixes = (self.fixes + [{"t": time.strftime("%H:%M:%S"), "read": read, "used": used,
                                         "pic": picture, "glyphs": list(self.last_used)}])[-10:]

    def undo(self) -> tuple[dict, int] | None:
        """Forget the shapes behind the latest change (it was wrong) -> (that change, shapes removed)."""
        with self.lock:
            if not self.fixes:
                return None
            fix = self.fixes.pop()
            ids = {id(g) for g in fix["glyphs"]}
            before = len(self.glyphs)
            self.glyphs = [g for g in self.glyphs if id(g) not in ids]
            self.dirty = True
            return fix, before - len(self.glyphs)

    def learn(self, cuts: list[tuple], text: str, ctx: str) -> bool:
        """Remember the shapes of a word OCR read as `text` (one mark per character)."""
        if not cuts or len(cuts) != len(text) or any(ch not in "0123456789x/" for ch in text):
            return False
        tall = max(c[3] - c[1] for c in cuts)
        with self.lock:
            todo = []
            for c, ch in zip(cuts, text):
                h = c[3] - c[1]
                rel = h / tall
                best = self._best(c[4], c[5], rel, h)
                if min((dd for k, dd in best.items() if k != ch), default=1e9) <= self.SURE:
                    return False      # it looks like another character we know: OCR probably misread it
                todo.append((c, ch, h, rel))
            for c, ch, h, rel in todo:
                same = [g for g in self.glyphs if g["c"] == ch and abs(g["h"] - h) <= 1
                        and glyph_dist(c[4], c[5], rel, g) <= self.SAME]
                if same:
                    g = min(same, key=lambda g: glyph_dist(c[4], c[5], rel, g))
                    if ctx not in g["ctx"]:
                        g["ctx"] = (g["ctx"] + [ctx])[-8:]
                        self.dirty = True
                    continue
                self.glyphs.append({"c": ch, "h": h, "b": c[4], "a": round(c[5], 3), "r": round(rel, 3), "ctx": [ctx]})
                self.dirty = True
                group = [g for g in self.glyphs if g["c"] == ch and abs(g["h"] - h) <= 1]
                if len(group) > self.MAX_PER:   # keep the best-confirmed shapes
                    drop = min(group, key=lambda g: len(g["ctx"]))
                    self.glyphs.remove(drop)
        return True


GLYPHS = GlyphReader()


def number_word_ok(words: list[tuple], i: int, norm: str) -> bool:
    """Only amounts ('x 12', 'x12') and progress ('3/10') are in the font the shapes are learned from."""
    if norm.startswith("x") or "/" in norm:
        return True
    return i > 0 and words[i - 1][0].strip() in ("x", "X", "\u00d7")


def fix_number_words(frame: "Frame", text: str, words: list[tuple], any_number: bool = False) -> str:
    """An OCR line with its amount / progress numbers read again by shape where they differ
    ('Bone Dust x 1' -> 'Bone Dust x 11'). Numbers it can't read clearly by shape stay as OCR read
    them, and teach the shapes. any_number: also plain numbers (the XP counter)."""
    if not words or not any(number_text(w) for w, _ in words):
        return text
    out, changed = [], False
    for i, (w, box) in enumerate(words):
        norm = number_text(w)
        if norm is None or box[3] - box[1] < 6 or not (any_number or number_word_ok(words, i, norm)):
            out.append(w)
            continue
        cuts = word_cuts(frame, box, i == len(words) - 1)
        got = GLYPHS.read(cuts)
        OCR_LOG.count("numbers")
        if got is not None and got.startswith("x") and not norm.startswith("x"):
            got = got[1:]                 # the widened box caught the 'x' of 'x 11'
        if got is not None and (not got or got.startswith("x") != norm.startswith("x")
                                or ("/" in got) != ("/" in norm) or not re.search(r"\d", got)):
            got = None
        if got is None:
            OCR_LOG.count("numbers", "unsure")
            if GLYPHS.learn(cuts, norm, f"{norm}@{int(box[1])}"):
                OCR_LOG.count("numbers", "taught")
            out.append(w)
        elif got != norm and len(re.sub(r"\D", "", got)) == 1 == len(re.sub(r"\D", "", norm)):
            OCR_LOG.count("numbers", "not changed")   # one digit for another: OCR is as likely to be right
            out.append(w)
        elif got != norm:
            pic = OCR_LOG.note("numbers", w, got, frame, (cuts[0][0], box[1], cuts[-1][2], box[3]))
            GLYPHS.note_fix(w, got, pic)
            out.append(got)
            changed = True
        else:
            out.append(w)
    return " ".join(out) if changed else text


# 'Name x 3', also with the gold AC logo after it read as '&' / 'Ac' ('Cafe Wall TV x 3 &')
# 'Name x 3', also with the gold AC logo after it read as junk ('x 3 &', 'x 4 AD', "x 2 It'") and
# the amount with letters for digits ('x IO' = 10)
# OCR sometimes splits narrow digits ('x 11' -> 'x 1 1'): a lone digit group after a space is part of the amount
DROP_RE = re.compile(r"^\s*(.+?)\s*[xX\u00d7]\s*((?:\d|[Il|])[\dOoIl|]{0,4}(?: \d{1,3})?)(?:\s+\S{1,3})?\s*$")


def digits_lost(full: str, short: str) -> bool:
    """True when 'short' is 'full' with digits missing (11 -> 1, 156 -> 16): the typical misread,
    so a lower amount like that is never taken over the higher one."""
    it = iter(full)
    return len(short) < len(full) and all(c in it for c in short)


def drop_qty(text: str) -> int:
    return int(text.replace(" ", "").translate(str.maketrans("OoIl|", "00111")))


def parse_drops(text: str | None) -> list[tuple[str, int]]:
    """'Bonecastle Token x 8 | Bone Dust x 3' -> [('Bonecastle Token', 8), ('Bone Dust', 3)]."""
    out = []
    for part in (text or "").split("|"):
        m = DROP_RE.match(part)
        if m and len(_letters(m.group(1))) >= 3:
            out.append((m.group(1).strip(), drop_qty(m.group(2))))
    return out


def item_matches(goal: str, item: str) -> bool:
    g, i = _letters(goal), _letters(item)
    return bool(g) and (g == i or g in i)


# ---------------- reading items from the screen ----------------
# Where things are (stage coordinates, measured on the live game):
#   drop notice  "Vaden Helm Token" / "Item"  or  "Bonecastle Token  x30" / "Resource added to Bank"
#                around x 380-600, y 380-492 (it moves up when the drop box is showing)
#   drop box     "Bonecastle Token x 30"  stack growing up from the bottom middle, x 330-640, bottom row y 440-492 (pending)
#   inventory    rows "Name xN" at x ~650, y 105-465 (shows 'Item spaces')
#   bank window  bank rows at x ~85, inventory rows at x ~656 (shows 'Bank spaces')
#   item details "Vaden Helm Token" / "Item - 290/333"  (held / max stack)
#   chat         lines at x < 60, y 370-495 ("Please slow down. Last action was too soon!")
ITEM_TYPE_RE = re.compile(r"^(?:(?P<temp>temp\w*\s+item)|(?P<quest>quest\s+item)|(?P<res>resource.*)|"
                          r"(?P<house>house\s+item)|(?P<item>item)|(?P<bank>.*added to (?:the )?bank))$", re.I)
ITEM_INFO_RE = re.compile(r"(?:item|resource|quest item|temp\w* item)\s*[-–]\s*(\d+)\s*/\s*(\d+)", re.I)
DROP_PARTIAL_RE = re.compile(r"^\s*(.+?)\s+[xX\u00d7]\s*(?:[^\w\s]{1,2}|\s[A-Za-z&]{1,2})?\s*$")  # 'Name x' - the logo hid the amount
# the item icon left of a drop box row read as junk letters ('\ufffdA Late Night Shop')
ICON_JUNK_RE = re.compile(r"^[^\w\s(\[]+\w?\s+")
DROPBOX_LEFT, DROPBOX_RIGHT = 25, 30   # stage px a row's start may be off the column (icon read / letters lost)
QTY_ONLY_RE = re.compile(r"^[xX\u00d7]\s?(\d+)$")
ROW_RE = re.compile(r"^(.+?)(?:\s+[xX\u00d7]\s?(\d+))?\s*\)?$")
NOT_ITEM = re.compile(r"^(item name|items? \(|all \(|class \(|misc \(|house \(|lvl\b|bank \(|inventory \(|search|"
                      r"gold$|ac$|accessories|v accessories|item spaces|bank spaces|\d+$|\d[\d,]*g$)", re.I)
NOT_ITEM_ANY = re.compile(r"item spaces|bank spaces|\d+\s*/\s*\d+\s*$", re.I)  # panel footers ('120 / 120')
# more things on the same screen read (positions measured on the live game, stage coordinates):
#   quest tracker  'Current Quests:' top right (x ~714), quest name, then 'Mission 2 Item 0/1' (x ~728)
#   XP counter     '86505224' under the skill bar (x ~461, y ~536), grows after each kill
#   gold pop-up    '585 g' floats up after a kill
#   countdowns     '6.0' over a skill icon on cooldown (row y ~500-513), one per slot
#   room           chat 'You joined "hbchallenge-1"'
QUEST_REQ_RE = re.compile(r"^(.*?\S)\s*:?\s+(\d{1,5})\s*/\s*(\d{1,5})$")
XP_RE = re.compile(r"^\d{5,12}$")
GOLD_RE = re.compile(r"^\+?(\d{1,3}(?:[,.]\d{3})*|\d{1,7})\s*g(?:old)?$", re.I)
CD_TOKEN_RE = re.compile(r"^\d{1,2}\.\d$")
SPACES_RE = re.compile(r"(\d{1,3})\s*(?:/|\s[1lI|]\s)\s*(\d{1,3})")
JOINED_RE = re.compile(r'You joined\s*["\u201c\u201d]?([A-Za-z0-9_]+)')
DISCONNECT_RE = re.compile(r"connection (?:was )?lost|lost (?:the )?connection|disconnected|you have been logged out|"
                           r"connection (?:failed|error|interrupted|timed out)|select (?:a )?server|server list", re.I)
DEAD_RE = re.compile(r"respawn|you (?:have )?died|you are dead", re.I)
SLOW_RE = re.compile(r"slow down|last action.{0,15}too soon", re.I)


def _kind_of(type_line: str) -> str | None:
    m = ITEM_TYPE_RE.match(type_line.strip())
    if not m:
        return None
    if m.group("temp"):
        return "temp"
    if m.group("quest"):
        return "quest"
    if m.group("res") or m.group("bank"):
        return "resource"
    if m.group("house"):
        return "house"
    return "item"


def _row(text: str) -> tuple[str, int] | None:
    text = text.strip().strip("|").strip()
    if not text or NOT_ITEM.match(text) or NOT_ITEM_ANY.search(text) or len(_letters(text)) < 3:
        return None
    m = ROW_RE.match(text)
    if not m:
        return None
    return m.group(1).strip(), int(m.group(2) or 1)


def parse_screen(lines: list[tuple[str, tuple]]) -> dict:
    """Sort OCR lines (text, (x1, y1, x2, y2) in stage coordinates) into what the game is showing."""
    out = {"notices": [], "dropbox": [], "dropbox_boxes": [], "dropbox_col": None, "inventory": None, "bank": None, "info": None,
           "chat": [], "chat_slow": False, "quests": None, "xp": None, "gold": [], "cooldowns": {},
           "inv_space": None, "bank_space": None, "joined": None, "disconnect": False, "dead_text": False}
    texts = [t for t, _ in lines]
    used = set()
    # drop notices: a type line ("Item", "Resource added to Bank", ...) with the name just above it
    for i, (text, (x1, y1, x2, y2)) in enumerate(lines):
        if not (360 <= x1 <= 620 and 370 <= y1 <= 495):
            continue
        kind = _kind_of(text)
        if kind is None:
            continue
        above = [(j, t, b) for j, (t, b) in enumerate(lines) if j != i and j not in used
                 and -20 <= y1 - b[3] <= 6 and b[1] < y1 and abs(b[0] - x1) <= 30]
        if not above:
            continue
        # the closest line above (left edges line up, smallest gap)
        j, name_text, nb = min(above, key=lambda a: abs(a[2][0] - x1) + 2 * abs(y1 - a[2][3]))
        m = DROP_RE.match(name_text)
        name, qty = (m.group(1).strip(), drop_qty(m.group(2))) if m else (name_text.strip(), 1)
        if not m:  # the big "x30" is often read as its own line, just right of the name
            near = [(b[0] - nb[2], k, q) for k, (t, b) in enumerate(lines)
                    if k not in used and (q := QTY_ONLY_RE.match(t.strip()))
                    and -4 <= b[0] - nb[2] <= 60 and abs((b[1] + b[3]) / 2 - (nb[1] + nb[3]) / 2) <= 12]
            if near:
                _, k, q = min(near)
                qty = int(q.group(1))
                used.add(k)
        if len(_letters(name)) >= 3:
            out["notices"].append((name, qty, kind))
            used.update({i, j})
    # drop box: a gold-bordered stack of "Name x N" rows that grows upward from the bottom middle.
    # Start at the bottom row, then walk up the same column (rows ~21 apart) to the top of the stack.
    cands = []
    for i, (text, (x1, y1, x2, y2)) in enumerate(lines):
        if i in used or not (330 <= x1 <= 640 and 0 <= y1 <= 495):  # a full box reaches the top
            continue
        m = DROP_RE.match(text)
        if m and len(_letters(m.group(1))) >= 3:
            cands.append((y1, x1, ICON_JUNK_RE.sub("", m.group(1).strip()), drop_qty(m.group(2)), (x1, y1, x2, y2)))
        elif (m := DROP_PARTIAL_RE.match(text)) and len(_letters(m.group(1))) >= 3:
            cands.append((y1, x1, ICON_JUNK_RE.sub("", m.group(1).strip()), None, (x1, y1, x2, y2)))  # amount read again later
    bottom = [c for c in cands if c[0] >= 440 and c[3] is not None]
    if bottom:
        # the column is where most rows start: one row's start can be off (in a small window an item's icon
        # is read as a letter, or a first letter is lost), so the bottom row alone can't be trusted for it
        firm = [c for c in cands if c[3] is not None]
        col_x = max(firm, key=lambda c: (sum(abs(d[1] - c[1]) <= 10 for d in firm), c[0]))[1]
        col_x = statistics.median(d[1] for d in firm if abs(d[1] - col_x) <= 10)
        in_col = lambda x: -DROPBOX_LEFT <= x - col_x <= DROPBOX_RIGHT
        stack = sorted((c for c in cands if in_col(c[1])), reverse=True)
        rows, last_y = [], None
        for y1, x1, name, qty, box in stack:
            if last_y is not None and not (10 <= last_y - y1 <= 50):
                if last_y - y1 > 50:
                    break  # a gap of more than one row: the stack ended
                continue   # same row read twice / overlapping text
            rows.append((name, qty, box))
            last_y = y1
        rows.reverse()  # top to bottom, as on screen
        # anything else in the old bottom strip (a second column) still counts
        rows += [(n, q, b) for y, x, n, q, b in bottom if not in_col(x)]
        out["dropbox_rows"] = rows  # with amount None where the logo hid it
        out["dropbox"] = [(n, q) for n, q, _ in rows if q is not None]
        out["dropbox_boxes"] = [b for _, q, b in rows if q is not None]
        xs = sorted(b[0] for _, _, b in rows)
        out["dropbox_col"] = xs[len(xs) // 2]  # where the text starts (most rows read it right)
    bank_open = any("bank spaces" in t.lower() or t.lower().startswith("bank (") for t in texts)
    inv_open = bank_open or any("item spaces" in t.lower() for t in texts)
    if inv_open:
        inv = {}
        for text, (x1, y1, x2, y2) in lines:
            if 630 <= x1 <= 690 and 105 <= y1 <= 468:
                r = _row(text)
                if r:
                    inv[r[0]] = r[1]
        out["inventory"] = inv
    if bank_open:
        bank = {}
        for text, (x1, y1, x2, y2) in lines:
            if 70 <= x1 <= 110 and 135 <= y1 <= 462:
                r = _row(text)
                if r:
                    bank[r[0]] = r[1]
        out["bank"] = bank
    for i, (text, (x1, y1, x2, y2)) in enumerate(lines):
        m = ITEM_INFO_RE.search(text)
        if m:
            above = [(t, b) for t, b in lines if 0 <= y1 - b[3] <= 12 and abs(b[0] - x1) <= 20]
            if above:
                name = max(above, key=lambda a: a[1][3])[0].strip()
                out["info"] = (name, int(m.group(1)), int(m.group(2)))
            break
    if not bank_open:
        parts = sorted([(b[1], b[0], t) for t, b in lines if b[0] < 60 and 370 <= b[1] <= 500
                        and not t.strip().lower().startswith("chat")])
        rows: list[list] = []  # join the time stamp and the message on the same row
        for y, x, t in parts:
            if rows and abs(rows[-1][0] - y) <= 4:
                rows[-1][1].append((x, t))
            else:
                rows.append([y, [(x, t)]])
        chat = [" ".join(t for _, t in sorted(items)) for _, items in rows]
        out["chat"] = chat
        out["chat_slow"] = bool(chat) and bool(SLOW_RE.search(chat[-1]))
        for row in reversed(chat):
            m = JOINED_RE.search(row)
            if m:
                out["joined"] = (row, m.group(1).split("-")[0].lower())
                break
    parse_extras(lines, out)
    return out


def parse_extras(lines: list[tuple[str, tuple]], out: dict) -> None:
    """Quests, XP, gold pop-ups, skill countdowns, bag/bank space, disconnect and death text."""
    # quest tracker (only when its header is on screen, so spell names etc. aren't taken for quests)
    def header(t: str) -> bool:   # 'Current Quests' ('CurrentQuests' in a small window)
        return t.replace(" ", "").lower().startswith("currentquest")
    if any(header(t) and b[0] >= 660 and b[1] <= 60 for t, b in lines):
        col = sorted([(b[1], b[0], t.strip(), b) for t, b in lines if b[0] >= 690 and b[1] <= 330],
                     key=lambda r: r[0])
        quests, title, last_y = [], None, None
        for y, x, t, b in col:
            if header(t):
                last_y = b[3]
                continue
            m = QUEST_REQ_RE.match(t)
            if m and x >= 700:
                have, need = int(m.group(2)), int(m.group(3))
                if need > 0 and have <= need * 10:
                    quests.append({"quest": title or "?", "item": m.group(1).strip(), "have": have, "need": need})
                last_y = b[3]
            elif last_y is not None and 0 <= y - last_y <= 22 and len(_letters(t)) >= 3 and x <= 740:
                title, last_y = t, b[3]  # a quest name: right under the header or the line before
        out["quests"] = quests
    for t, (x1, y1, x2, y2) in lines:
        t = t.strip()
        if 400 <= x1 <= 560 and 525 <= y1 <= 550 and XP_RE.match(t.replace(",", "")):
            out["xp"] = int(t.replace(",", ""))
        m = GOLD_RE.match(t)
        if m and 60 <= y1 <= 480 and 150 <= x1 <= 860:
            out["gold"].append(int(re.sub(r"[,.]", "", m.group(1))))
            out.setdefault("gold_at", []).append((out["gold"][-1], (x1 + x2) / 2))
        low = t.lower()
        if "item spaces" in low or "bank spaces" in low:
            m = SPACES_RE.search(t)
            if m and 0 < int(m.group(2)) <= 999 and int(m.group(1)) <= int(m.group(2)):
                out["bank_space" if "bank spaces" in low else "inv_space"] = (int(m.group(1)), int(m.group(2)))
        if (x1 >= 60 or y1 < 360) and DISCONNECT_RE.search(t):
            out["disconnect"] = True
        if (x1 >= 60 or y1 < 360) and DEAD_RE.search(t):
            out["dead_text"] = True
        # countdown numbers over the skill icons: one line may hold several slots ('0.2 2.0')
        if 340 <= x1 <= 600 and 490 <= y1 <= 516 and y2 <= 522:
            tokens = t.split()
            width = (x2 - x1) / max(1, len(tokens))
            for i, tok in enumerate(tokens):
                if not CD_TOKEN_RE.match(tok):
                    continue
                cx = x1 + (i + 0.5) * width
                key, sx = min(SKILL_SLOTS.items(), key=lambda kv: abs(kv[1] - cx))
                if abs(sx - cx) <= 22:
                    out["cooldowns"][key] = float(tok)


CHAT_AREA = (46, 365, 330, 500)    # stage box of the chat lines, right of the grey times, above the chat input
CHAT_CHANNELS = {"g": "guild", "p": "whisper", "b": "zone", "w": "zone"}


def chat_px(r: int, g: int, b: int) -> str:
    """Chat text colour of one pixel: w(hite name) b(lue zone) g(reen guild) p(ink whisper) c(yan) y(ellow) or ''.
    The scene behind the chat (grey rocks ~192,192,216 etc.) matches none of them."""
    if min(r, g, b) >= 228 and max(r, g, b) - min(r, g, b) <= 24:
        return "w"
    if g >= 190 and b >= 190 and r <= 80:
        return "c"
    if b >= 185 and b - r >= 50 and g > r:
        return "b"
    if g >= 190 and r < 190 and b < 90:
        return "g"
    if r >= 190 and b >= 170 and g <= 160:
        return "p"
    if r >= 200 and g >= 180 and b <= 110:
        return "y"
    # the soft edges of the letters (OCR reads whole letters far better with them)
    if min(r, g, b) >= 185 and max(r, g, b) - min(r, g, b) <= 16:
        return "w"
    if b >= 150 and b - r >= 40 and g > r:
        return "b"
    if g >= 150 and b < 100 and g - r >= 30:
        return "g"
    return ""


def chat_mask(frame: Frame, x1: int, y1: int, x2: int, y2: int, k: int = 2) -> Frame:
    """Only chat-coloured pixels, black on white, k times bigger: OCR reads this far better than
    text drawn over a bright scene."""
    w, h = (x2 - x1) * k, (y2 - y1) * k
    out = bytearray(b"\xff" * (w * h * 4))
    d, fw = frame.data, frame.width
    black = b"\x00\x00\x00\xff" * k
    for yy in range(y2 - y1):
        base = ((y1 + yy) * fw + x1) * 4
        for xx in range(x2 - x1):
            i = base + xx * 4
            if chat_px(d[i + 2], d[i + 1], d[i]):
                for dy in range(k):
                    o = ((yy * k + dy) * w + xx * k) * 4
                    out[o:o + 4 * k] = black
    return Frame(w, h, bytes(out))


def chat_colours(frame: Frame, box: tuple, first_px: int) -> tuple[str, str]:
    """(colour of the row's first word, main non-white colour or 'w') inside a frame pixel box."""
    x1, y1, x2, y2 = (int(v) for v in box)
    x1, y1, x2, y2 = max(0, x1), max(0, y1), min(frame.width, x2), min(frame.height, y2)
    first: dict[str, int] = {}
    total: dict[str, int] = {}
    d, w = frame.data, frame.width
    for y in range(y1, y2, 2):           # every 2nd pixel is plenty for colours
        for x in range(x1, x2, 2):
            i = (y * w + x) * 4
            c = chat_px(d[i + 2], d[i + 1], d[i])
            if c:
                total[c] = total.get(c, 0) + 1
                if x < x1 + first_px:
                    first[c] = first.get(c, 0) + 1
    f = max(first, key=first.get) if first else ""
    coloured = {c: n for c, n in total.items() if c != "w"}
    main = max(coloured, key=coloured.get) if coloured and max(coloured.values()) * 6 >= sum(total.values()) else "w"
    return f, main


UNKNOWN_ROOM = "room not read"   # sessions logged before the room label was read


CHAT_WHO_RE = re.compile(r"(?:\[?[A-Za-z0-9 _'.-]{1,30}\]\s*)?[A-Za-z0-9][A-Za-z0-9 _'.-]{0,24}")
CHAT_TAG_RE = re.compile(r"^\s*[\[(|{]?\s*guild", re.I)
# AQW whispers are one pink row: 'From name: text' (to you) / 'To name: text' (yours). OCR reads 'From'
# as 'Frot-II' / 'Frorn' and sometimes drops 'To' altogether ('nova seven: hi').
WHISPER_RE = re.compile(r"^\s*(?:(fr\S{0,5}|t[o0])\s+)?([A-Za-z0-9][A-Za-z0-9 _'.-]{0,24}?)\s*:\s*(.*)$", re.I)


def chat_messages(rows: list[tuple[str, float, float, str, str]]) -> list[dict]:
    """Chat rows (text, x, y, first colour, main colour) -> messages {'chan', 'who', 'text'}.
    A row starting with a white name begins a message; a row in the message's own colour continues it;
    cyan / yellow rows are game messages and are left out."""
    msgs: list[dict] = []
    split_rows = []
    for text, x, y, first, main in rows:   # two guild lines run together: split before a '[Guild]' in the middle
        parts = re.split(r"\s+(?=[\[(|{]\s*guild\b)", text, flags=re.I)
        split_rows.append((parts[0], x, y, first, main))
        split_rows += [(part, x, y + 0.1 * (i + 1), "g", main) for i, part in enumerate(parts[1:])]
    for text, x, y, first, main in sorted(split_rows, key=lambda r: (r[2], r[1])):
        text = " ".join(strip_chat_symbols(text).split())
        if not text:
            continue
        if first == "w" or CHAT_TAG_RE.match(text):   # a white name, or a green '[Guild]' tag before it
            msgs.append({"main": main, "text": text})
        elif first == "p" and WHISPER_RE.match(text) and (
                re.match(r"^\s*(?:fr\S{0,5}|t[o0])\s", text, re.I) or not msgs or msgs[-1]["main"] != "p"):
            msgs.append({"main": "p", "text": text, "whisper": True})   # 'From name: ...' / 'To name: ...'
        elif first in ("c", "y", ""):
            msgs.append({"main": "c", "text": text})   # game message (or unreadable): a break
        elif msgs and msgs[-1]["main"] == first:
            msgs[-1]["text"] += " " + text
        # a continued row whose first row scrolled away is left out
    out = []
    for m in msgs:
        chan = CHAT_CHANNELS.get(m["main"])
        text = m["text"]
        if not chan:
            continue
        if m.get("whisper"):
            w = WHISPER_RE.match(text)
            if not w or not w.group(3).strip():
                continue
            sent = bool(w.group(1)) and w.group(1)[0].lower() == "t" or not w.group(1)
            out.append({"chan": "whisper", "who": fix_chat_name(w.group(2).strip()), "text": fix_chat_text(w.group(3)),
                        "server": "", "via": "", "dir": "to" if sent else "from"})
            continue
        if chan == "guild" or re.match(r"^\[?\s*guild\b", text, re.I):
            chan = "guild"
            text = re.sub(r"^\s*[\[(|{]?\s*guild\s*[\])|}1lIH]?\s*", "", text, flags=re.I)
        text = re.sub(r"^[\s'`\"\u2018\u2019\u201c\u201d.,;~-]+(?=[A-Za-z0-9\[])", "", text)   # "'Pocket123: xD"
        who, sep, said = text.partition(":")
        if not sep or not said.strip() or not CHAT_WHO_RE.fullmatch(who.strip()):
            continue   # not 'Name: message' (or a misread / two rows run together)
        who = who.strip()
        if re.match(r"^[^\[\]]+\]", who):
            who = "[" + who   # '[Guild][Safiria]' read as one word lost a bracket
        m = split_guild({"chan": chan, "who": who, "text": said.strip()})
        m["who"] = fix_chat_name(m["who"])
        m["text"] = fix_chat_text(m["text"])
        if m["text"]:
            out.append(m)
    return out


ROOM_NUM_RE = re.compile(r"\b([A-Za-z]{3,})-([0-9lI|oO]{1,6})(?![A-Za-z0-9])")


def fix_chat_text(text: str) -> str:
    """Common misreads in a chat message: a stray quote / comma left in front of the text (from the
    relay's '<name>'), and room numbers after a dash ('desolich-l' / 'desolich-I' -> 'desolich-1')."""
    text = re.sub(r"^[\s'`\"\u2018\u2019\u201c\u201d,>\u203a\u00bb]+(?=\S)", "", text).strip()

    def room(m: re.Match) -> str:
        num = m.group(2)
        if not re.search(r"[0-9lI|]", num) or (num.isalpha() and len(num) > 1):
            return m.group(0)   # 'chat-lol' stays; one misread letter or digits mixed with misreads are fixed
        return m.group(1) + "-" + num.translate(str.maketrans("lI|oO", "11100"))
    text = ROOM_NUM_RE.sub(room, text)
    # a slash command the OCR read with a brace / bar in front ('{join' / '|goto' / 'ljoin' -> '/join')
    text = re.sub(r"(?<![\w/])[{}\\|(\[](?=(?:" + CHAT_SLASH_WORDS + r")\b)", "/", text, flags=re.I)
    return re.sub(r"(?<!\S)[lI1](?=(?:join|goto)\b)", "/", text, flags=re.I)


CHAT_SLASH_WORDS = "join|goto|tell|whisper|friend|cel|emote|ignore|party|follow"


def strip_chat_symbols(text: str) -> str:
    """Bullets, boxes and other symbols the OCR makes of coloured spots in the scene (AQW chat can't
    send them anyway)."""
    import unicodedata
    return "".join(" " if c == "\ufffd" or (ord(c) > 126 and unicodedata.category(c)[0] in "SC"
                                              and c not in "\u00a3\u20ac\u00a9")
                   or c in "\u2022\u00b7" else c for c in text)


def fix_chat_name(who: str) -> str:
    """Digits in a name read as letters / split by a space: 'Pocketl 23' -> 'Pocket123'."""
    # 'Pocketl 23': an 'l' after a consonant ('tl' ends no name), not 'Raizel 7' / 'Carl 2' / 'Bill 2'
    who = re.sub(r"(?<=[bcdfghjkmnpqstvwxzBCDFGHJKMNPQSTVWXZ0-9])l(?=\s?\d)|(?<=[a-z0-9])[I|](?=\s?\d)", "1", who)
    who = re.sub(r"(?<=[A-Za-z])l (?=\d\d)", "1", who)   # 'lunarwavol 23': the space shows a split '123'
    who = re.sub(r"(?<=\d)[lI|](?=\d|\s|$)", "1", who)                    # '12l' -> '121'
    who = re.sub(r"(?<=\d)[oO](?=\d)", "0", who)
    return re.sub(r"(?<=\d) (?=\d)", "", who)                               # '1 23' -> '123'


_chat_names: dict = {}   # lower-case name -> [name as read, times read, last read]


def _name_diffs(a: str, b: str) -> int | None:
    """Letters that differ between two names of the same length (None if a digit stands against a
    digit - 'Player12' / 'Player13' are two players - or the lengths differ)."""
    if len(a) != len(b):
        return None
    n = 0
    for x, y in zip(a.lower(), b.lower()):
        if x != y:
            if x.isdigit() and y.isdigit():
                return None
            n += 1
    return n


def misread_of(who: str, other: str) -> bool:
    """'em6ik' / 'Cephalu5': a digit inside letters, or digits only where the other name has letters."""
    if re.search(r"[A-Za-z]\d+[A-Za-z]", other):
        return False
    if re.search(r"[A-Za-z]\d+[A-Za-z]", who):
        return True
    pairs = [(x, y) for x, y in zip(who, other) if x.lower() != y.lower()]
    return bool(pairs) and all(not x.isalpha() and y.isalpha() for x, y in pairs)


def remember_chat_names(msgs: list[dict], now: float | None = None) -> list[dict]:
    """Fix a name the scene covered ('em6ik knight' under a monster's eye -> 'Omnik knight', read
    right a moment before): a name read for the first time that differs in a letter or two from a
    name read more often is taken as that name."""
    now = time.time() if now is None else now
    for k in [k for k, e in _chat_names.items() if now - e[2] > 1800]:
        del _chat_names[k]
    reads: dict[str, int] = {}
    as_read: dict[str, str] = {}
    for m in msgs:
        reads[m["who"].lower()] = reads.get(m["who"].lower(), 0) + 1
        as_read.setdefault(m["who"].lower(), m["who"])
    for i, m in enumerate(msgs):
        who = m["who"]
        mine = _chat_names.get(who.lower(), [who, 0, now])[1] + reads[who.lower()]
        best, best_n = None, 0
        for key in set(_chat_names) | set(reads):
            other = _chat_names[key][0] if key in _chat_names else as_read[key]
            n = _name_diffs(who, other)
            if not n or len(who) < 5 or n > max(1, len(who) // 5):
                continue
            count = _chat_names.get(key, [other, 0, now])[1] + reads.get(key, 0)
            if count > mine or (count == mine and misread_of(who, other)):
                if best is None or count > best_n:
                    best, best_n = other, count
        if not best and re.fullmatch(r"\d{1,4}", who):
            # '23': the scene covered the front of 'Pocket123' - take the name that ends in those digits
            ends = {(_chat_names[k][0] if k in _chat_names else as_read[k]) for k in set(_chat_names) | set(reads)}
            ends = [o for o in ends if len(o) > len(who) + 2 and o.endswith(who)]
            near = [msgs[j]["who"] for j in (i - 1, i + 1) if 0 <= j < len(msgs) and msgs[j]["who"] in ends]
            if near:
                best = near[0]    # the line next to it (the same speaker going on)
            elif len(ends) == 1:
                best = ends[0]
        if best:
            if best != m["who"]:
                OCR_LOG.note("chat names", m["who"], best)
            m["who"] = best
    for m in msgs:
        e = _chat_names.setdefault(m["who"].lower(), [m["who"], 0, now])
        e[1] += 1
        e[2] = now
    return msgs


def split_guild(m: dict) -> dict:
    """Cross-server guild chat: '[Safiria] name: msg' -> server 'Safiria' (no tag = your server).
    A relay account that forwards other guilds' chat writes '<player> msg' -> who = player, via = relay."""
    m.setdefault("server", "")
    m.setdefault("via", "")
    if m["chan"] != "guild":
        return m
    t = re.match(r"^\[([^\[\]]{1,30})\]\s*(.+)$", m["who"])
    if t:
        m["server"], m["who"] = t.group(1).strip(), t.group(2).strip()
    r = re.match(r"^[<\u2039\u00ab]\s*([^<>]{1,30}?)\s*[>\u203a\u00bb]\s*(.*)$", m["text"])
    if r and r.group(2):
        m["via"], m["who"], m["text"] = m["who"], r.group(1), r.group(2)
    return m


_chat_cache: list = [None, []]   # [fingerprint of the chat area, messages read from it]


def read_chat(frame: Frame) -> list[dict]:
    """The chat lines on screen, read from a colour mask of the chat area (not read again while
    the chat area looks exactly the same as last time)."""
    s, ox, oy = stage_transform(frame.width, frame.height)
    x1, y1 = int(ox + CHAT_AREA[0] * s), int(oy + CHAT_AREA[1] * s)
    x2, y2 = int(ox + CHAT_AREA[2] * s), int(oy + CHAT_AREA[3] * s)
    import zlib
    fp = (frame.width, frame.height, zlib.crc32(b"".join(
        frame.data[(y * frame.width + x1) * 4:(y * frame.width + x2) * 4] for y in range(y1, y2, 2))))
    if fp == _chat_cache[0]:
        return [dict(m) for m in _chat_cache[1]]
    msgs = remember_chat_names(_read_chat(frame, x1, y1, x2, y2, s, ox, oy))
    _chat_cache[0], _chat_cache[1] = fp, [dict(m) for m in msgs]
    return msgs


def chat_rows_image(mask: Frame, k: int) -> tuple[Frame, list[tuple[int, int, int]]]:
    """The chat mask with its text rows pulled apart by a blank strip, and specks of the scene between
    rows left out, so OCR can't run two rows together or read a speck as a letter.
    Returns (picture, [(top in picture, top in mask, height)])."""
    w, h = mask.width, mask.height
    d = mask.data
    dark = [sum(1 for x in range(0, w * 4, 4 * k) if d[r * k * w * 4 + x] == 0) for r in range(h // k)]
    bands, start, gap = [], None, 0
    for r, n in enumerate(dark + [0, 0]):
        if n:
            start = r if start is None else start
            gap = 0
        elif start is not None:
            gap += 1
            if gap > 1:                       # two empty rows end a text row
                bands.append((start, r - gap + 1))
                start, gap = None, 0
    heights = sorted(b - a for a, b in bands)
    usual = heights[len(heights) // 2] if heights else 0      # one text row (two close rows can join)
    bands = [(a, b) for a, b in bands if b - a >= max(3, usual * 0.4) and sum(dark[a:b]) >= 6]
    if not bands:
        return mask, [(0, 0, h)]
    pad, space = 1, 8                         # rows of the mask kept around a band / blank rows between
    parts, where, top = [], [], 0
    white = b"\xff" * (w * 4 * k)
    for a, b in bands:
        a, b = max(0, a - pad), min(h // k, b + pad)
        parts.append(d[a * k * w * 4:b * k * w * 4])
        where.append((top, a * k, (b - a) * k))
        top += (b - a) * k
        parts.append(white * space)
        top += space * k
    return Frame(w, top, b"".join(parts)), where


def _read_chat(frame: Frame, x1: int, y1: int, x2: int, y2: int, s: float, ox: float, oy: float) -> list[dict]:
    k = 3
    picture, where = chat_rows_image(chat_mask(frame, x1, y1, x2, y2, k), k)
    boxes = OCR.read(picture, boxes=True) or []
    rows = []
    for text, (bx1, by1, bx2, by2) in boxes:
        mid = (by1 + by2) / 2                # back to where the row is in the chat
        top, at, hh = min(where, key=lambda wh: 0 if wh[0] <= mid < wh[0] + wh[2] else
                          min(abs(mid - wh[0]), abs(mid - wh[0] - wh[2])))
        by1, by2 = by1 - top + at, by2 - top + at
        fb = (x1 + bx1 / k, y1 + by1 / k, x1 + bx2 / k, y1 + by2 / k)   # frame pixels
        x_stage = (fb[0] - ox) / s
        if x_stage > 70 and len(re.sub(r"[^A-Za-z0-9]", "", text)) < 3:
            continue   # a scrap from the scene (coloured spots on a monster, ...), not a chat row
        first, main = chat_colours(frame, fb, int(12 * s))
        rows.append((text, x_stage, (fb[1] - oy) / s, first, main))
    merged: list[list] = []   # OCR may split one row into pieces: join pieces on the same row
    for text, x, y, first, main in sorted(rows, key=lambda r: (r[2], r[1])):
        if merged and abs(merged[-1][2] - y) <= 5:
            row = merged[-1]
            row[0] += " " + text
            if row[4] == "w" and main != "w":
                row[4] = main
        else:
            merged.append([text, x, y, first, main])
    return chat_messages([tuple(r) for r in merged])


class ChatMirror:
    """Which chat messages are new. Chat is a stack: new lines appear at the bottom and push the
    others up. So only lines below the lowest line already known can be new, and a new line has to
    read the same on two looks in a row before it counts (OCR differs a little between looks)."""

    FORGET = 120.0      # a known line is forgotten this long after it was last on screen
    PENDING = 20.0      # a new line not read again within this long is dropped

    def __init__(self):
        self.seen: list[list] = []      # [key, last seen]
        self.pending: list[list] = []   # [key, first seen, message]
        self.primed = False

    @staticmethod
    def key(msg: dict) -> str:
        return msg.get("dir", "") + re.sub(r"[^a-z0-9]", "", (msg["who"] + msg["text"]).lower())

    @staticmethod
    def same(a: str, b: str) -> bool:
        import difflib
        return a == b or (min(len(a), len(b)) >= 8 and (a in b or b in a)) \
            or difflib.SequenceMatcher(None, a, b).ratio() >= 0.8

    def known(self, k: str, now: float) -> bool:
        for e in self.seen:
            if self.same(e[0], k):
                e[1] = now
                return True
        return False

    def new(self, msgs: list[dict], now: float | None = None) -> list[dict]:
        now = time.monotonic() if now is None else now
        self.seen = [e for e in self.seen if now - e[1] <= self.FORGET]
        lost = sum(1 for p in self.pending if now - p[1] > self.PENDING)
        if lost:   # read once, never the same again: a misread line (or one that scrolled away at once)
            OCR_LOG.count("chat lines", "unconfirmed", lost)
        self.pending = [p for p in self.pending if now - p[1] <= self.PENDING]
        keys = [self.key(m) for m in msgs]
        if not self.primed:     # what was on screen before: not new
            self.primed = True
            self.seen += [[k, now] for k in keys if len(k) >= 2]
            return []
        known = [len(k) >= 2 and self.known(k, now) for k in keys]
        lowest = max((i for i, kn in enumerate(known) if kn), default=-1)
        for i in range(lowest):   # above the lowest known line: old (maybe misread) - remember, never send
            if not known[i] and len(keys[i]) >= 2:
                self.seen.append([keys[i], now])
        fresh = []
        for m, k in zip(msgs[lowest + 1:], keys[lowest + 1:]):
            if len(k) < 2:
                continue
            match = next((p for p in self.pending if self.same(p[0], k)), None)
            if match is None:
                self.pending.append([k, now, m])
                continue
            self.pending.remove(match)
            OCR_LOG.count("chat lines")
            if match[0] != k:
                OCR_LOG.count("chat lines", "read differently twice")
            best = m if len(m["text"]) >= len(match[2]["text"]) else match[2]
            self.seen.append([k, now])
            fresh.append(best)
        return fresh


def ocr_upscale(scale: float) -> float:
    """How much a small game window is enlarged before OCR: about as big as a 1900 px wide window
    (the stage scale `scale` is 2 there), in quarter steps, at most 2x."""
    if scale >= 1.55:
        return 1.0
    return min(2.0, round(2.0 / scale * 4) / 4)


def read_screen(frame: Frame | None = None) -> dict | None:
    """OCR the whole game picture once and sort what it shows (None if the game can't be read)."""
    taken = time.monotonic()
    if frame is None:
        frame = recent_frame(0.4)   # the skill loop may have just taken one
        if frame is not None:
            taken = _last_capture[0]
        else:
            frame = capture_game()
    if frame is None:
        return None
    s, ox, oy = stage_transform(frame.width, frame.height)
    boxes = OCR.read(frame, boxes="words", up=ocr_upscale(s))
    if boxes is None:
        return None

    def numbers(r: tuple) -> str:
        if len(r) < 3:
            return r[0]
        x1, y1 = (r[1][0] - ox) / s, (r[1][1] - oy) / s
        if x1 < 330 and 365 <= y1 <= 500:
            return r[0]                                  # chat: other fonts, read separately
        return fix_number_words(frame, r[0], r[2], any_number=400 <= x1 <= 560 and 525 <= y1 <= 550)
    boxes = [(numbers(r), r[1]) for r in boxes]
    lines = [(t, ((b[0] - ox) / s, (b[1] - oy) / s, (b[2] - ox) / s, (b[3] - oy) / s)) for t, b in boxes]
    out = parse_screen(lines)
    out["t"] = taken
    fix_drop_names(out, frame)
    try:
        out["chat_msgs"] = None if out["bank"] is not None else read_chat(frame)
    except Exception:
        out["chat_msgs"] = None
    try:
        out["room"] = read_room_label(frame)
    except Exception:
        out["room"] = None
    if out["room"] is None:   # small window: the label's own read can miss it, the whole-screen read may not
        ax1, ay1, ax2, ay2 = ROOM_LABEL_AREA
        label = " ".join(t for t, b in sorted(lines, key=lambda r: r[1][0])
                         if ax1 - 20 <= b[0] <= ax2 and ay1 - 6 <= b[1] <= ay2)
        out["room"] = room_label_text(label)
    return out


# Bottom right of the stage: '16 player(s) in battleontown-1' (white count, yellow room name).
ROOM_LABEL_AREA = (700, 476, 948, 495)
ROOM_LABEL_RE = re.compile(r"(\d{1,4})\s*play\w*\W*s?\W*\s*in\s+([A-Za-z0-9_]{3,30})\s*-\s*([0-9lI|oO]{1,6})\b")
_room_cache: list = [None, None]   # [fingerprint of the label area, what was read]


def room_label_text(text: str) -> tuple[str, str, int] | None:
    """'16 player(s) in battleontown-l' -> ('battleontown', 'battleontown-1', 16)."""
    m = ROOM_LABEL_RE.search(text or "")
    if not m:
        return None
    base = m.group(2).lower()
    num = m.group(3).translate(str.maketrans("lI|oO", "11100"))
    return base, f"{base}-{num}", int(m.group(1))


def read_room_label(frame: Frame) -> tuple[str, str, int] | None:
    """The room you're in, from the label at the bottom right (only its white and yellow letters are
    read; not read again while the label looks the same)."""
    s, ox, oy = stage_transform(frame.width, frame.height)
    ax1, ay1, ax2, ay2 = ROOM_LABEL_AREA
    x1, y1 = max(0, int(ox + ax1 * s)), max(0, int(oy + ay1 * s))
    x2, y2 = min(frame.width, int(ox + ax2 * s)), min(frame.height, int(oy + ay2 * s))
    if x2 <= x1 or y2 <= y1:
        return None
    d, fw, k = frame.data, frame.width, 2
    w, h = (x2 - x1) * k, (y2 - y1) * k
    mask = bytearray(b"\xff" * (w * h * 4))
    black = b"\x00\x00\x00\xff" * k
    keyed = bytearray()
    for yy in range(y2 - y1):
        base = ((y1 + yy) * fw + x1) * 4
        row = []
        for xx in range(x2 - x1):
            i = base + xx * 4
            b, g, r = d[i], d[i + 1], d[i + 2]
            on = (min(r, g, b) >= 200 and max(r, g, b) - min(r, g, b) <= 30) or (r >= 190 and g >= 190 and b <= 90)
            row.append(on)
            if on:
                for dy in range(k):
                    o = ((yy * k + dy) * w + xx * k) * 4
                    mask[o:o + 4 * k] = black
        keyed += bytes(row)
    import zlib
    fp = (frame.width, frame.height, zlib.crc32(bytes(keyed)))
    if fp == _room_cache[0]:
        return _room_cache[1]
    got = room_label_text(" ".join(t for t, _ in (OCR.read(Frame(w, h, bytes(mask)), boxes=True) or [])))
    _room_cache[0], _room_cache[1] = fp, got
    return got


DROP_NAME_FIXES: dict[str, str] = {}  # damaged drop box name -> name read again from just that row
DROP_NAME_TRIES: dict[str, int] = {}  # looks a damaged name couldn't be repaired yet
DROP_NAME_PATIENCE = 3                # hold a damaged row back this many looks before using it as read
DROP_NAME_OK: set[str] = set()        # names that read the same from just their row (nothing to fix)
KNOWN_ITEM_NAMES: set[str] = set()    # item names the tracker knows + wiki page names (kept up to date by the App)
# letters OCR mixes up in the game's font ('Diemond' for 'Diamond', 'Lich Bone S1icers')
OCR_LOOKALIKE = ("aeoc", "il1I|!tfj", "nhr", "uv", "O0DQ", "S5s", "B8", "gq9", "Z2z", "G6", "T7")
_snap_cache: dict[str, str | None] = {}
_snap_noted: set[str] = set()


def lookalike(a: str, b: str) -> bool:
    return a.lower() == b.lower() or any(a in g and b in g for g in OCR_LOOKALIKE)


def snap_name(name: str, known=None) -> str | None:
    """The known item name a read is a misread of: same length, one letter (two in a long name) swapped
    for one OCR typically confuses it with, and only one known name fits. None if nothing (or several) fit."""
    known = KNOWN_ITEM_NAMES if known is None else known
    if len(name) < 6 or name in known:
        return None
    # the item's icon read as a few junk characters in front ("e', King Alteon Pet")
    m = re.match(r"^(\S{1,3})\s+(.+)$", name)
    if m and re.search(r"[^\w]", m.group(1)) and m.group(2) in known:
        return m.group(2)
    key = f"{len(known)}|{name}"
    if key in _snap_cache:
        return _snap_cache[key]
    most = 1 if len(name) < 16 else 2
    hits = []
    for k in list(known):
        if len(k) != len(name):
            continue
        diff = [(x, y) for x, y in zip(name, k) if x != y]
        if 1 <= len(diff) <= most and all(lookalike(x, y) for x, y in diff):
            hits.append(k)
            if len(hits) > 1:
                break
    got = hits[0] if len(hits) == 1 else None
    if len(_snap_cache) > 5000:
        _snap_cache.clear()
    _snap_cache[key] = got
    return got


def load_name_fixes(path: Path) -> None:
    """Name repairs learned in earlier sessions ('ot de Deux' -> 'Pot de Deux')."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(data, dict):
        # only repairs of visibly damaged names (small or missing first letter) are kept
        good = {str(k): str(v) for k, v in data.items() if str(k)[:1] and not str(k)[:1].isupper()}
        DROP_NAME_FIXES.update(good)
        KNOWN_ITEM_NAMES.update(good.values())


def save_name_fixes(path: Path) -> None:
    try:
        write_atomic(path, json.dumps(dict(sorted(DROP_NAME_FIXES.items())), indent=1))
    except OSError:
        pass


def _word_counts(names) -> dict[str, int]:
    counts: dict[str, int] = {}
    for n in names:
        for w in re.findall(r"[A-Za-z][A-Za-z'!]*", n):
            counts[w] = counts.get(w, 0) + 1
    return counts


def vocab_fix(name: str, counts: dict[str, int], allow_lost: bool = True) -> str | None:
    """'wafe Stool' / 'Oafe Stool' / 'ot de Deux' -> 'Cafe Stool' / 'Pot de Deux' when the box (or a known item)
    spells that word right more often: one first letter changed, or the first letter lost."""
    m = re.match(r"\s*([A-Za-z][A-Za-z'!]*)(.*)$", name)
    if not m:
        return None
    w, rest = m.group(1), m.group(2)
    own = 0 if w[:1].islower() else counts.get(w, 0)  # 'wafe' in other rows is the same misread, not a spelling
    cands = {v for v in counts if v[:1].isupper() and v != w and counts[v] > own
             and ((len(v) == len(w) and v[1:].lower() == w[1:].lower())
                  or (allow_lost and len(v) == len(w) + 1 and v[1:].lower() == w.lower()))}
    if not cands:
        return None
    ranked = sorted(cands, key=lambda v: -counts[v])
    if len(ranked) > 1 and counts[ranked[0]] == counts[ranked[1]]:
        return None  # 'Cafe' vs 'Oafe' equally common: can't tell
    first = ranked[0]
    if w[:1].islower() and first.lower() == w.lower():  # the whole line came out small ('cafe wall TV')
        rest = re.sub(r"[a-z][A-Za-z'!]*", lambda mm: next(
            (v for v in counts if v.lower() == mm.group(0).lower() and v[:1].isupper()
             and counts[v] > counts.get(mm.group(0), 0)), mm.group(0)), rest)
    return first + rest


def drop_name_damaged(name: str, box: tuple, col: float | None) -> bool:
    """The item icon touches the first letter: 'wafe Ceiling Light' (C misread), 'ot de Deux' (P lost)."""
    first = name[:1]
    return (not first.isalnum()) or first.islower() or (col is not None and box[0] - col > 3)


def fix_drop_names(out: dict, frame: Frame | None, reread=None) -> None:
    """Read damaged drop box rows again from just that row, enlarged, starting right at the text
    (the item icon overlaps the first letter). OCR of such a small crop shifts with half a pixel,
    so each row is read at two start points and two widths, and a result is used only when at
    least two reads agree."""
    reread = reread or (lambda box: read_stage_text(box, frame, 3) if frame else None)
    col = out.get("dropbox_col")
    hold = set()
    if col is None:
        return
    starts = (col + 0.5, col + 1.0)  # a hair right of where the text starts: clear of the icon edge

    def same_but_first(cand: str, name: str) -> bool:
        a, b = _letters(cand), _letters(name)
        if not a or not (cand[:1].isupper() or cand[:1].isdigit()) or cand == name:
            return False
        if a == b:  # only the capitals differ ('cafe wall TV' -> 'Cafe Wall TV')
            return not name[:1].isupper()
        return a[1:] == b[1:] or a[1:] == b

    def read(box, start, extra):
        return (reread((start, box[1] - 3, box[2] + extra, box[3] + 4)) or "").strip()

    def agreed(votes) -> bool:
        # two reads agree and none disagrees: no need for the rest (each read costs ~0.2s)
        return len(votes) == 1 and max(votes.values()) >= 2

    def voted_name(name, box):
        votes: dict[str, int] = {}
        for start in (col, col + 0.5, col + 1.0):
            for extra in (30, 60, 110):
                text = read(box, start, extra)
                m = DROP_RE.match(text) or re.match(r"^(.+?)\s+[xX\u00d7](?:\s.*)?$", text)  # amount cut off
                cand = m.group(1).strip() if m else ""
                if same_but_first(cand, name):
                    votes[cand] = votes.get(cand, 0) + 1
                    if agreed(votes):
                        return cand
        ranked = sorted(votes.items(), key=lambda kv: -kv[1])
        if ranked and ranked[0][1] >= 2 and (len(ranked) == 1 or ranked[0][1] > ranked[1][1]):
            return ranked[0][0]
        return None

    def voted_qty(box):
        # wide crops only: a narrow one cuts 'x 10' to 'x 1'
        votes: dict[int, int] = {}
        for start in (col, col + 0.5, col + 1.0):
            for extra in (30, 60, 110):
                m = re.search(r"[xX\u00d7]\s*(\d{1,5}(?: \d{1,3}\b)?)\b", read(box, start, extra))
                if m:
                    q = int(m.group(1).replace(" ", ""))
                    votes[q] = votes.get(q, 0) + 1
                    if agreed(votes):
                        return q
        ranked = sorted(votes.items(), key=lambda kv: -kv[1])
        if ranked and ranked[0][1] >= 2 and (len(ranked) == 1 or ranked[0][1] > ranked[1][1]):
            return ranked[0][0]
        return None

    # rows whose amount the AC logo hid ('Cafe Barrel II x'): read the amount from just that row
    # (a wrong amount would count drops that didn't happen, so two reads must agree)
    rows = out.get("dropbox_rows") or []
    if any(q is None for _, q, _ in rows):
        rows = [(n, q if q is not None else voted_qty(b), b) for n, q, b in rows]
        rows = [r for r in rows if r[1] is not None]
        out["dropbox"] = [(n, q) for n, q, _ in rows]
        out["dropbox_boxes"] = [b for _, _, b in rows]

    out["dropbox"] = [(re.sub(r"\b([A-Z])([A-Z])([a-z]{2,})", lambda mm: mm.group(1) + mm.group(2).lower()
                              + mm.group(3), n), q) for n, q in out["dropbox"]]
    names = [n for n, _ in out["dropbox"]]
    OCR_LOG.count("drop names", n=len(names))

    def learned(name, fixed, box):   # a new repair: counted, with a picture of the row
        DROP_NAME_FIXES[name] = fixed
        if frame is None:
            OCR_LOG.note("drop names", name, fixed)
            return
        sc, ox, oy = stage_transform(frame.width, frame.height)
        OCR_LOG.note("drop names", name, fixed, frame,
                     (ox + box[0] * sc, oy + box[1] * sc, ox + box[2] * sc, oy + box[3] * sc))
    for i, ((name, qty), box) in enumerate(zip(out["dropbox"], out.get("dropbox_boxes", []))):
        if name in DROP_NAME_FIXES:
            out["dropbox"][i] = (DROP_NAME_FIXES[name], qty)
            continue
        damaged = drop_name_damaged(name, box, col)
        if name in KNOWN_ITEM_NAMES:
            continue  # a real item name we've seen before
        # 1) the box spells the word right in other rows (or a known item has it): 'wafe' / 'Oafe' -> 'Cafe'.
        # A name that looks fine (capital first letter, starts at the column) can't have lost a letter, and
        # only other drop box rows may correct it: the inventory is full of 'Plate' items, which would turn
        # a correct 'Late Night Scarbucks Shop' into 'Plate Night ...'.
        if damaged:
            fixed = vocab_fix(name, _word_counts(names[:i] + names[i + 1:] + sorted(KNOWN_ITEM_NAMES)))
        else:
            fixed = vocab_fix(name, _word_counts(names[:i] + names[i + 1:]), allow_lost=False)
        # one letter OCR typically confuses, and a known item (or wiki page) is spelled that way
        fixed = fixed or snap_name(name)
        if fixed:
            learned(name, fixed, box)
            out["dropbox"][i] = (fixed, qty)
            continue
        if not damaged:
            # looks fine ('DoomCoin'): never changed by a re-read - icon pixels can add a letter
            # ('PoomCoin', 'Plate Night'); only the spelling in other rows above may correct it
            DROP_NAME_OK.add(name)
            continue
        # 2) visibly damaged: read just that row again (the clear winner of six reads)
        fixed = voted_name(name, box)
        if fixed:
            learned(name, fixed, box)
            out["dropbox"][i] = (fixed, qty)
        elif not damaged:
            DROP_NAME_OK.add(name)  # looks fine and reads the same: nothing to fix
        else:
            # a row still sliding in reads badly: don't count it under the broken name yet
            DROP_NAME_TRIES[name] = DROP_NAME_TRIES.get(name, 0) + 1
            if DROP_NAME_TRIES[name] <= DROP_NAME_PATIENCE:
                hold.add(i)
    if hold:  # left out for this look (a missing row is not treated as gone)
        out["dropbox"] = [r for i, r in enumerate(out["dropbox"]) if i not in hold]
        out["dropbox_boxes"] = [b for i, b in enumerate(out["dropbox_boxes"]) if i not in hold]


class ItemTracker:
    """Counts what you receive (drop notices), what sits in the drop box, and what you hold
    (read from the inventory / bank lists whenever they're open). Remembered in items.json."""

    NOTICE_REPEAT = 6.0  # the same notice stays on screen a few seconds
    BOX_SHOW = 6.0       # keep showing a drop box line this long after it was last read
    BOX_STALE = 8.0      # after accepting, ignore the old amount if it is read again this soon
    START_GRACE = 15.0   # a drop box seen this soon after start was already waiting (not counted)

    def __init__(self, path: Path | None = None, clock=time.monotonic):
        self.path = path
        self.clock = clock
        self.db: dict[str, dict] = {}
        if path is not None and path.exists():
            try:
                self.db = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self.db = {}
        self._tidy_db()
        self.session: dict[str, dict] = {}
        self.pending: dict[str, int] = {}       # drop box right now (for showing)
        self.box_last: dict[str, int] = {}      # last confirmed drop box amount, kept while not visible
        self.box_seen: dict[str, float] = {}
        self.box_try: dict[str, int] = {}       # amount read last time, waiting for a second read
        self.accepted: dict[str, tuple[int, float]] = {}
        self.started = clock()
        self.baseline: dict[str, int] = {}      # drop box amount already there before this session
        self.box_settled = False                # the box has been read the same twice since start
        self.box_looks = 0
        self.first_look: float | None = None    # first time the drop box could be read
        self.glimpsed: dict[str, float] = {}    # row key -> first time the row was seen in any form
        self.box_low: dict[str, int] = {}       # looks in a row an amount read lower than before
        self.box_reset: dict[str, float] = {}   # row back lower after being out of sight -> since when
        self.RESET_WAIT = 20.0                   # a lower amount like '112' -> '1' must hold this long
        self.STEP_MAX = 5                        # most one look can add to a row (one or two kills)
        self.recent: dict[tuple, float] = {}
        self.dirty = getattr(self, "dirty", False)  # True if _tidy_db merged something

    # names in lists can be cut short: "Diamond of Nul..."
    def _tidy_db(self) -> None:
        """Merge misread copies saved by earlier versions ('deptus Relic', 'Undead Energv')
        into the fuller / more used spelling, and drop panel text saved as an item."""
        for n in [n for n in self.db if NOT_ITEM_ANY.search(n)]:
            del self.db[n]
        names = [n for n in self.db if not n.endswith(("...", "…")) and len(self._key(n)) >= 8]
        for i, x in enumerate(names):
            for y in names[i + 1:]:
                if x not in self.db or y not in self.db:
                    continue
                kx, ky = self._key(x), self._key(y)
                if kx != ky and not self._one_off(kx, ky):
                    continue
                ex, ey = self.db[x], self.db[y]
                keep, drop = (x, y) if (len(kx), ex.get("lifetime", 0)) >= (len(ky), ey.get("lifetime", 0)) \
                    else (y, x)
                k, d = self.db[keep], self.db.pop(drop)
                for f in ("inv", "bank", "max"):
                    if k.get(f) is None:
                        k[f] = d.get(f)
                k["lifetime"] = k.get("lifetime", 0) + d.get("lifetime", 0)
                k["kind"] = k.get("kind") or d.get("kind", "")
                k["seen"] = max(k.get("seen", ""), d.get("seen", ""))
                self.dirty = True

    @staticmethod
    def _key(name: str) -> str:
        return re.sub(r"[^a-z0-9]", "", name.lower())

    @staticmethod
    def _one_off(a: str, b: str) -> bool:
        """a and b differ by one letter (changed, added or left out) - not a digit."""
        if a == b or abs(len(a) - len(b)) > 1:
            return False
        if len(a) == len(b):
            diff = [(x, y) for x, y in zip(a, b) if x != y]
            return len(diff) == 1 and not (diff[0][0].isdigit() or diff[0][1].isdigit())
        if len(a) > len(b):
            a, b = b, a
        for i in range(len(b)):
            if b[:i] + b[i + 1:] == a:
                return not b[i].isdigit()
        return False

    def canon(self, name: str) -> str:
        name = re.sub(r"[\s_.,;:|'`~-]+$", "", name.strip()) if not name.strip().endswith(("...", "…")) \
            else name.strip()   # 'Shards_' -> 'Shards' (a misread speck after the name)
        if name.endswith("...") or name.endswith("…"):
            stem = _letters(name.rstrip(".…"))
            matches = [n for n in list(self.db) + list(self.session) if _letters(n).startswith(stem)]
            if matches:
                return max(matches, key=len)
        key = self._key(name)
        known = list(self.session) + list(self.db)
        for n in known:
            if self._key(n) == key:
                return n
        if len(key) >= 8 and not name.endswith(("...", "…")):  # one misread letter ('Undead Energv')
            for n in known:
                if self._one_off(self._key(n), key):
                    return n
        snapped = snap_name(name)   # 'Diemond Forever' -> 'Diamond Forever' (a wiki page name)
        if snapped:
            if name not in _snap_noted:   # counted once per misread, not on every look
                _snap_noted.add(name)
                OCR_LOG.note("item names", name, snapped)
            return snapped
        return name

    def _entry(self, name: str) -> dict:
        return self.db.setdefault(name, {"inv": None, "bank": None, "max": None, "kind": "", "seen": "",
                                         "lifetime": 0})

    def _sess(self, name: str) -> dict:
        return self.session.setdefault(name, {"got": 0, "notices": 0, "dropped": 0, "kind": ""})

    def on_notice(self, name: str, qty: int, kind: str) -> int:
        """A drop notice: you received qty of name. Returns how many were counted (0 = repeat)."""
        now = self.clock()
        name = self.canon(name)
        self.recent = {k: t for k, t in self.recent.items() if now - t < self.NOTICE_REPEAT}
        key = (name, qty, kind)
        if key in self.recent:
            self.recent[key] = now
            return 0
        self.recent[key] = now
        if name in self.box_last or name in self.box_try:
            self.accepted[name] = (qty, now)
            self.box_last[name] = 0
            self.pending.pop(name, None)
        counted = qty
        if name in self.baseline:  # part of this was in the drop box before the session started
            counted = max(0, qty - self.baseline.pop(name))
        s, e = self._sess(name), self._entry(name)
        s["got"] += counted
        s["notices"] += 1
        s["kind"] = e["kind"] = kind
        e["lifetime"] += counted
        if kind == "resource" and e["bank"] is not None:
            e["bank"] += qty
        elif e["inv"] is not None:
            e["inv"] += qty
        self.dirty = True
        return counted

    GLIMPSE_OLD = 8.0  # a row seen (even unreadable) longer ago than this was already there
    NEW_ROW_MAX = 25   # a brand-new drop box row with more than this was already there, not one drop

    @staticmethod
    def row_key(name: str) -> str:
        return _letters(name)[1:]  # without the first letter: 'wafe Stool' and 'Cafe Stool' are the same row

    def on_dropbox(self, rows: list[tuple[str, int]], glimpsed=(), scrolled_in: str | None = None
                   ) -> list[tuple[str, int]]:
        """Drop box lines (they stay at the bottom until you press tick or cross).
        Returns the new drops seen since the last look [(name, added)].

        A line that is not read once (covered by a pop-up, an effect, a misread) is not
        treated as gone: the last amount is kept, so it is not counted again when it comes
        back. An amount must be read twice in a row before it counts."""
        now = self.clock()
        if self.first_look is None:
            self.first_look = now  # the grace starts when we can actually see (game minimized at start, ...)
        for g in list(glimpsed) + [n for n, _ in rows]:
            self.glimpsed.setdefault(self.row_key(g), now)
        seen: dict[str, int] = {}
        for name, qty in rows:
            seen[self.canon(name)] = qty
        new = []
        for name, qty in seen.items():
            last = self.box_last.get(name)
            tried = self.box_try.get(name)
            if qty != last and tried != qty:
                # first time this amount is read: wait for the next look - unless it keeps rising
                # (last 471, then 472, now 473): the 472 read last look is confirmed by the next one,
                # so a row that changes every kill (faster than two looks) isn't counted in batches
                if (last is not None and tried is not None and last < tried < qty
                        and qty - last <= 2 * self.STEP_MAX):
                    qty = tried  # count up to the earlier read; the new amount waits for its own check
                else:
                    continue
            prev_seen = self.box_seen.get(name)
            self.box_seen[name] = now
            low = last is not None and last > 0 and qty < last
            acc = self.accepted.get(name)
            mine = bool(acc) and now - acc[1] < 300   # the helper accepted / declined this row itself
            if low and name in self.box_reset and not mine:
                if now - self.box_reset[name] < self.RESET_WAIT and digits_lost(str(last), str(qty)):
                    continue   # still looks like '112' with digits lost: wait (nothing counted)
                # lower for a while, or now a different number: emptied in the game and dropped again
                self.box_reset.pop(name, None)
                self.box_low.pop(name, None)
            elif low and not mine and digits_lost(str(last), str(qty)) and (
                    prev_seen is None or now - prev_seen >= 3.0):
                # back after being out of sight (the list moved, a pop-up) and lower in a lost-digits way
                # ('112' read as '1', then '11'): don't count it as emptied + refilled until it holds
                self.box_reset[name] = now
                continue
            elif last is not None and last > 0 and qty < last and prev_seen is not None and now - prev_seen < 3.0:
                # lower while the row never left the screen: a misread ('x 10' read as 'x 1') - amounts
                # only go down when you accept/decline, and then the row disappears. If the lower amount
                # holds for several looks, the old one was the misread: take it quietly (no drop counted).
                self.box_low[name] = self.box_low.get(name, 0) + 1
                if self.box_low[name] >= 4 and not digits_lost(str(last), str(qty)):
                    self.box_last[name] = qty
                    self.box_low.pop(name, None)
                continue
            else:
                self.box_reset.pop(name, None)
            self.box_low.pop(name, None)
            if acc and qty == acc[0] and now - acc[1] < self.BOX_STALE:
                continue  # the box we just accepted, still on screen for a moment
            if last is None:
                # a row that was on screen a while (unreadable until now), or one scrolling into view at
                # the top of an overflowing box (after you accept something), was already waiting
                seen_at = self.glimpsed.get(self.row_key(name), now)
                if (now - seen_at > self.GLIMPSE_OLD or (scrolled_in and self.canon(scrolled_in) == name)
                        or qty > self.NEW_ROW_MAX):  # one kill doesn't drop a stack of 100
                    if name not in self.baseline and not self.session.get(name, {}).get("dropped"):
                        self.baseline[name] = qty
                    self.box_last[name] = qty
                    continue
                # rows already there at start (the first steady read) or big stacks seen early were
                # waiting before we started watching; a single new item after that is a real drop
                if ((qty > 1 or not self.box_settled) and now - self.first_look < self.START_GRACE
                        and name not in self.baseline
                        and not self.session.get(name, {}).get("dropped")):
                    self.baseline[name] = qty  # was already waiting before we started watching
                    self.box_last[name] = qty
                    continue
                added = qty
            else:
                added = qty - last if qty >= last else qty  # smaller: emptied (tick or cross), new drops
            self.box_last[name] = qty
            if added > 0:
                self._sess(name)["dropped"] += added
                new.append((name, added))
        self.box_looks += 1
        if seen == self.box_try and self.box_looks >= 2:
            self.box_settled = True  # same rows twice in a row (an empty box counts too)
        self.box_try = seen
        self.pending = {n: q for n, q in self.box_last.items()
                        if q > 0 and now - self.box_seen.get(n, -1e9) < self.BOX_SHOW}
        return new

    def on_list(self, where: str, rows: dict[str, int]) -> None:
        stamp = time.strftime("%Y-%m-%d %H:%M")
        for name, qty in rows.items():
            e = self._entry(self.canon(name))
            e[where] = qty
            e["seen"] = stamp
        if rows:
            self.dirty = True

    def on_info(self, name: str, held: int, max_stack: int) -> None:
        e = self._entry(self.canon(name))
        e["inv"], e["max"] = held, max_stack
        e["seen"] = time.strftime("%Y-%m-%d %H:%M")
        self.dirty = True

    def held(self, name: str) -> int | None:
        e = self.db.get(self.canon(name))
        if not e or (e["inv"] is None and e["bank"] is None):
            return None
        return (e["inv"] or 0) + (e["bank"] or 0)

    def progress(self, goal_name: str) -> tuple[str | None, int]:
        """(matching item, amount to compare with the goal): what you hold if known, else this session's count."""
        name = next((n for n in list(self.session) + list(self.db) if item_matches(goal_name, n)), None)
        if name is None:
            return None, 0
        held = self.held(name)
        return name, held if held is not None else self.session.get(name, {}).get("got", 0)

    def rows(self, run_seconds: float, kills: int, goals: dict) -> list[dict]:
        """One row per item seen this session (plus goal items), for the window / terminal."""
        names = list(self.session)
        for g in goals:
            n, _ = self.progress(g)
            if n and n not in names:
                names.append(n)
        out = []
        advise = getattr(self, "advise", None)
        for name in names:
            s = self.session.get(name, {"got": 0, "notices": 0, "dropped": 0, "kind": ""})
            e = self.db.get(name, {})
            # notices count items when you receive them, the drop box counts them as they drop:
            # same items, two routes - the larger is this session's total
            got = max(s["got"], s["dropped"])
            per_hour = got / run_seconds * 3600 if run_seconds >= 60 else 0.0
            goal = next((int(v) for g, v in goals.items() if item_matches(g, name)), None)
            held = self.held(name)
            have = held if held is not None else got
            eta = None
            if goal and per_hour > 0 and have < goal:
                eta = (goal - have) / per_hour * 3600
            out.append({"name": name, "kind": s["kind"] or e.get("kind", ""), "got": got,
                        "per_hour": per_hour, "per_kill": got / kills if kills else 0.0,
                        "pending": self.pending.get(name, 0), "held": held, "max": e.get("max"),
                        "goal": goal, "eta": eta, "advice": advise(name) if advise else ""})
        return out

    def save(self) -> None:
        if self.path is not None and self.dirty:
            try:
                write_atomic(self.path, json.dumps(self.db, indent=1, ensure_ascii=False), backup=True)
                self.dirty = False
            except OSError:
                pass


def item_row_text(r: dict) -> str:
    parts = [f"{r['name']}" + (f" ({r['kind']})" if r['kind'] else ""), f"got {r['got']}"]
    if r["per_hour"]:
        parts.append(f"{r['per_hour']:.0f}/h")
    if r["per_kill"]:
        parts.append(f"{r['per_kill']:.2f}/kill")
    if r["pending"]:
        parts.append(f"drop box x{r['pending']}")
    if r["held"] is not None:
        parts.append(f"have {r['held']}" + (f"/{r['max']}" if r["max"] else ""))
    if r["goal"]:
        parts.append(f"goal {r['goal']}" + (f" in ~{fmt_time(r['eta'])}" if r["eta"] else ""))
    if r.get("advice"):
        parts.append(r["advice"])
    return " | ".join(parts)


class Pacer:
    """Slows pressing down when the game says 'Please slow down. Last action was too soon!',
    and speeds back up after a quiet minute."""

    STEP, MAX, DECAY_AFTER, DECAY = 0.2, 2.0, 45.0, 0.1

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.extra = 0.0
        self.warnings = 0
        self.last_warn = float("-inf")
        self.last_decay = clock()
        self.last_chat: list[str] | None = None

    def on_chat(self, chat: list[str], slow_now: bool) -> bool:
        """Returns True when a new warning was seen."""
        now = self.clock()
        changed = self.last_chat is not None and chat != self.last_chat
        first = self.last_chat is None
        self.last_chat = chat
        if slow_now and (changed or first) and now - self.last_warn > 2.0:
            self.extra = min(self.MAX, self.extra + self.STEP)
            self.warnings += 1
            self.last_warn = self.last_decay = now
            return True
        if not slow_now and self.extra > 0 and now - self.last_warn > self.DECAY_AFTER \
                and now - self.last_decay > self.DECAY_AFTER:
            self.extra = max(0.0, round(self.extra - self.DECAY, 2))
            self.last_decay = now
        return False


# ---------------- profile sharing ----------------
class CooldownLearner:
    """Real cooldowns from the countdown numbers on the skill bar (haste and gear included).

    The first number shown after a press is the full cooldown; the screen is read about once a
    second, so the highest number seen over several presses is the real value. A value counts
    once it has been seen twice (within 0.15s of each other), and each reading must be followed
    by one that counted down from it at clock speed."""

    WINDOW = 900.0   # only the last 15 minutes count (gear / buffs change)

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.seen: dict[str, list[tuple[float, float]]] = {}
        self.pending: dict[str, tuple[float, float]] = {}   # last reading, not yet confirmed
        self.presses: dict[str, float] = {}                 # key -> time of its last confirmed press
        self.est: dict[str, list[tuple[float, float]]] = {}  # key -> [(time, countdown + time since press)]

    def reset(self) -> None:
        self.seen.clear()
        self.pending.clear()
        self.presses.clear()
        self.est.clear()

    def pressed(self, key: str, at: float) -> None:
        """A press that showed up on the skill bar (its icon went dark) at this time."""
        self.presses[key] = at

    MIN_EST = 4

    def add(self, cooldowns: dict[str, float], at: float | None = None) -> None:
        """A reading counts only once the next reading of that slot (within 4s) has counted down
        from it at the speed of the clock: the number flashing in right after a press is sometimes
        misread ('20.0' read as '35.0', followed by 19.8 two seconds later), and always the same way."""
        now = self.clock() if at is None else at
        for key, value in cooldowns.items():
            if key == "6" or not 0.5 <= value <= 60:
                continue
            prev = self.pending.get(key)
            self.pending[key] = (now, value)
            if prev is None:
                continue
            dt = now - prev[0]
            if not 0 < dt <= 4.0 or abs(prev[1] - dt - value) > 1.0 + 0.1 * dt:
                continue  # a new press, a gap, or a misread on either side
            vals = [v for v in self.seen.get(key, []) if now - v[0] <= self.WINDOW]
            vals.append(prev)
            self.seen[key] = vals[-60:]
            # exact: the countdown shown + how long ago the press went in = the full cooldown
            pt = self.presses.get(key)
            if pt is not None and 0 < prev[0] - pt <= 60:
                full = prev[1] + (prev[0] - pt)
                if full <= 60:
                    ests = [e for e in self.est.get(key, []) if now - e[0] <= self.WINDOW]
                    ests.append((prev[0], full))
                    self.est[key] = ests[-30:]

    MIN_READS = 6

    def learned(self, listed: dict[str, float] | None = None) -> dict[str, float]:
        """Per key: the highest countdown number that was read at least twice (within 0.15s),
        out of at least 6 readings. A value far below the listed cooldown needs 12 readings
        (early on only the ends of countdowns may have been caught)."""
        now = self.clock()
        out = {}
        for key, ests in self.est.items():   # press time + countdown: the median of a few presses
            es = sorted(e for t, e in ests if now - t <= self.WINDOW)
            if len(es) >= self.MIN_EST:
                out[key] = round(statistics.median(es), 1)
        for key, vals in self.seen.items():
            if key in out:
                continue
            vs = sorted((v for t, v in vals if now - t <= self.WINDOW), reverse=True)
            if len(vs) < self.MIN_READS:
                continue
            best = next((v for i, v in enumerate(vs[:-1]) if v - vs[i + 1] <= 0.15), None)
            if best is None or best < 1.0:
                continue
            if listed and best < 0.6 * float(listed.get(key, 0)) and len(vs) < 2 * self.MIN_READS:
                continue
            out[key] = best
        return out


class QuestTracker:
    """Quest requirements from the in-game quest tracker: progress, rate, time left, and
    'ready to turn in' once every requirement of a quest is met. Numbers must be read twice
    in a row before they count (one misread doesn't move anything). A number that drops to itself
    with digits missing ('10/10' read as '1/10' or '10/1') is held back HOLD seconds: OCR loses a
    digit far more often than a quest really goes back (a turn-in still counts after the wait)."""

    HOLD = 20.0

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.reqs: dict[tuple[str, str], dict] = {}   # (quest, item) -> {have, need, gained, first}
        self._try: dict[tuple[str, str], tuple[int, int]] = {}
        self.done: set[str] = set()
        self.low: dict[tuple[str, str], float] = {}   # since when a 'digits lost' read is held back

    def on_quests(self, quests: list[dict]) -> tuple[list[tuple[str, str, int]], list[str]]:
        """Returns (progress [(quest, item, +n)], quests that just became ready)."""
        now = self.clock()
        progress, ready = [], []
        seen = {}
        for q in quests:
            key = (q["quest"], q["item"])
            val = (q["have"], q["need"])
            seen[key] = val
            if self._try.get(key) != val:
                continue  # wait for a second read
            r = self.reqs.get(key)
            if r is None:
                self.reqs[key] = {"have": val[0], "need": val[1], "gained": 0, "first": now, "last": now}
                continue
            lost = (val[0] < r["have"] and digits_lost(str(r["have"]), str(val[0]))) or \
                   (val[1] != r["need"] and digits_lost(str(r["need"]), str(val[1])))
            if lost and now - self.low.setdefault(key, now) < self.HOLD:
                continue      # probably a misread: wait and see if it reads right again
            self.low.pop(key, None)
            if val[0] > r["have"]:
                progress.append((key[0], key[1], val[0] - r["have"]))
                r["gained"] += val[0] - r["have"]
                r["last"] = now
            r["have"], r["need"] = val
        self._try = seen
        visible = {q for q, _ in seen}
        for quest in visible:
            reqs = [r for (qq, _), r in self.reqs.items() if qq == quest and (qq, _) in seen]
            complete = bool(reqs) and all(r["have"] >= r["need"] for r in reqs)
            if complete and quest not in self.done:
                self.done.add(quest)
                ready.append(quest)
            elif not complete:
                self.done.discard(quest)  # turned in (counts went back down) or not there yet
        return progress, ready

    def rows(self, run_seconds: float) -> list[dict]:
        out = []
        for (quest, item), r in self.reqs.items():
            rate = r["gained"] / run_seconds * 3600 if run_seconds >= 60 and r["gained"] else 0.0
            left = max(0, r["need"] - r["have"])
            eta = left / rate * 3600 if rate and left else None
            out.append({"quest": quest, "item": item, "have": r["have"], "need": r["need"],
                        "per_hour": rate, "eta": eta, "ready": quest in self.done})
        return out


class XpKillEstimator:
    """How many kills the XP gains add up to (with the gold pop-ups, the larger count is used). The kill counter only sees the enemy you have selected;
    an area skill that kills two or three at once gives two or three kills' worth of XP.
    One kill's XP = a low quartile of recent gains (a gain is usually one kill); big gains
    (quest turn-ins, bonuses) are left out."""

    MIN_GAINS = 8
    BIG = 6  # a gain over 6 kills' worth isn't from kills

    def __init__(self):
        self.gains: list[int] = []

    def add(self, gain: int) -> None:
        if gain > 0:
            self.gains.append(int(gain))

    def per_kill(self) -> int | None:
        recent = sorted(self.gains[-60:])
        if len(recent) < self.MIN_GAINS:
            return None
        return recent[len(recent) // 4] or None

    def kills(self) -> int | None:
        pk = self.per_kill()
        if not pk:
            return None
        return sum(max(1, round(g / pk)) for g in self.gains if g <= self.BIG * pk)


class RateTracker:
    """XP (from the counter under the skill bar) and gold (from the '585 g' pop-ups)."""

    GOLD_REPEAT = 3.0

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.xp = self.gold = 0
        self.gains: list[int] = []   # XP gains not yet handed to the kill estimate
        self.gold_pops = 0           # gold pop-ups seen (one per enemy killed - works at max level too)
        self._pops: list[list] = []  # [gold, x, last seen] of pop-ups on screen
        self._xp_last: int | None = None
        self._xp_try: int | None = None
        self._gold_seen: dict[int, float] = {}

    POP_REPEAT = 2.0   # a pop-up floats ~1.5s: the same one is seen on one or two looks
    POP_NEAR_X = 40    # stage px: pop-ups of different enemies are this far apart

    def on_screen(self, xp: int | None, gold: list[int], counting: bool,
                  gold_at: list[tuple[int, float]] | None = None) -> None:
        now = self.clock()
        if xp is not None:
            if xp == self._xp_try:  # read twice in a row: trust it
                if self._xp_last is not None and counting and 0 < xp - self._xp_last < 5_000_000:
                    self.xp += xp - self._xp_last
                    self.gains.append(xp - self._xp_last)
                self._xp_last = xp
            self._xp_try = xp
        self._gold_seen = {g: t for g, t in self._gold_seen.items() if now - t < self.GOLD_REPEAT}
        # kills: each enemy shows its own pop-up over it. The same pop-up read again on the next look
        # (same spot, same amount or misread by a digit or two: 585 / 586) is one kill; the same amount
        # over two different enemies is two.
        self._pops = [p for p in self._pops if now - p[2] < self.POP_REPEAT]
        fresh = []
        for g, x in (gold_at if gold_at is not None else [(g, None) for g in gold]):
            same = next((p for p in self._pops if abs(p[0] - g) <= max(2, 0.02 * g)
                         and (x is None or p[1] is None or abs(p[1] - x) <= self.POP_NEAR_X)), None)
            if same:
                same[2] = now
                continue
            fresh.append([g, x, now])
            if counting:
                self.gold_pops += 1
        self._pops += fresh
        for g in gold:
            if g in self._gold_seen:
                self._gold_seen[g] = now
                continue
            self._gold_seen[g] = now
            if counting:
                self.gold += g


def short_num(n: float) -> str:
    return f"{n / 1e6:.1f}M" if n >= 1e6 else (f"{n / 1e3:.1f}k" if n >= 1e3 else f"{n:.0f}")


SHARE_PREFIX = "AQWS1:"


def export_code(name: str, profile: dict) -> str:
    import base64
    import zlib
    payload = json.dumps({"name": name, "profile": profile}, separators=(",", ":")).encode("utf-8")
    return SHARE_PREFIX + base64.urlsafe_b64encode(zlib.compress(payload, 9)).decode("ascii")


def import_payload(source: str) -> tuple[str, dict]:
    """A share code or a path to an exported .json file -> (name, profile)."""
    import base64
    import zlib
    source = source.strip().strip('"')
    if source.startswith(SHARE_PREFIX):
        data = json.loads(zlib.decompress(base64.urlsafe_b64decode(source[len(SHARE_PREFIX):])).decode("utf-8"))
    else:
        data = json.loads(Path(source).read_text(encoding="utf-8"))
    name, profile = str(data["name"]).upper(), dict(data["profile"])
    clean = {**_profile(), **{k: v for k, v in profile.items() if k in _profile()}}
    for field in ("rotation", "opener", "execute", "boss"):
        if any(k not in SCAN_CODES for k in clean[field]):
            raise ValueError(f"bad keys in {field}")
    for rules in clean["rules"].values():
        for r in rules:
            parse_rule(r)
    return name, clean


# ---------------- stats report ----------------
LOG_DROP_RE = re.compile(r"^(.*?) (?:x(\d+) \(|\+(\d+) \()")


def read_sessions(folder: Path) -> list[dict]:
    """Every session log: start, running time, kills, deaths, potions, drops (item -> qty), kill times."""
    sessions = []
    for path in sorted(folder.glob("session_*.csv")):
        try:
            rows = list(csv.DictReader(path.open(encoding="utf-8")))
        except (OSError, csv.Error):
            continue
        if not rows:
            continue
        running, since, run, room = False, 0.0, 0.0, UNKNOWN_ROOM
        sess = {"file": path.name, "start": rows[0]["time"], "day": rows[0]["time"][:10], "kills": 0, "deaths": 0,
                "potions": 0, "drops": {}, "kills_t": [], "classes": [], "per_class": {},
                "aoe": 0, "drops_t": [], "deaths_t": [], "disc_t": [], "presses": {}, "per_room": {},
                "downtime": ""}
        for row in rows:
            try:
                t = float(row["seconds"] or 0)
            except ValueError:
                continue
            cls, ev = row["class"], row["event"]
            if cls and cls not in sess["classes"]:
                sess["classes"].append(cls)
            pc = sess["per_class"].setdefault(cls or "?", {"kills": 0, "time": 0.0, "deaths": 0})
            pr = sess["per_room"].setdefault((cls or "?", room), {"kills": 0, "aoe": 0, "time": 0.0,
                                                                 "deaths": 0, "drops": 0, "items": {}})
            detail = row.get("detail") or ""
            if running:
                pc["time"] += t - since
                pr["time"] += t - since
                run += t - since
                since = t
            if ev == "start":
                running, since = True, t
            elif ev == "checkpoint":   # totals so far (a killed session never writes its summary)
                m = re.search(r"presses (.*?)(?: \| |$)", detail)
                if m:
                    sess["presses"] = {k: int(v) for k, v in re.findall(r"(\w+)x(\d+)", m.group(1))}
                m = re.search(r"\| (no target.*)$", detail)
                if m:
                    sess["downtime"] = m.group(1)
            elif ev in ("pause", "summary"):
                running = False
                if ev == "pause" and "disconnect" in detail.lower():
                    sess["disc_t"].append(run)
                if ev == "summary":
                    m = re.search(r"presses (.*)$", detail)
                    if m:
                        sess["presses"] = {k: int(v) for k, v in re.findall(r"(\w+)x(\d+)", m.group(1))}
            elif ev == "map":
                room = detail or room
            elif ev == "kill":
                sess["kills"] += 1
                pc["kills"] += 1
                pr["kills"] += 1
                sess["kills_t"].append(run)
            elif ev == "aoe":
                m = re.match(r"\+(\d+)", detail)
                if m:
                    sess["aoe"] += int(m.group(1))
                    pr["aoe"] += int(m.group(1))
            elif ev == "downtime":
                sess["downtime"] = detail
            elif ev == "death":
                sess["deaths"] += 1
                pc["deaths"] += 1
                pr["deaths"] += 1
                sess["deaths_t"].append(run)
            elif ev == "potion":
                sess["potions"] += 1
            elif ev == "drop":
                m = LOG_DROP_RE.match(detail)
                if m:
                    name = m.group(1).strip()
                    qty = int(m.group(2) or m.group(3))
                    sess["drops"][name] = sess["drops"].get(name, 0) + qty
                    sess["drops_t"].append((run, qty))
                    pr["drops"] += qty
                    pr["items"][name] = pr["items"].get(name, 0) + qty
        sess["run"] = run
        sessions.append(sess)
    return sessions


def known_drop_keys(folder: Path) -> set[str]:
    """Every item name that ever dropped in a logged session (letters/digits only, lower case)."""
    keys = set()
    for path in folder.glob("session_*.csv"):
        try:
            with path.open(encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    if row.get("event") == "drop":
                        m = LOG_DROP_RE.match(row.get("detail") or "")
                        if m:
                            keys.add(ItemTracker._key(m.group(1)))
        except (OSError, csv.Error):
            continue
    return keys


def compare_rows(folder: Path, days: int = 14) -> list[dict]:
    """Per room and class over the last `days` days: running time, kills (+AoE), drops, deaths, per hour."""
    cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
    agg: dict[tuple, dict] = {}
    for sess in read_sessions(folder):
        if sess["day"] < cutoff:
            continue
        for key, v in sess["per_room"].items():
            a = agg.setdefault(key, {"kills": 0, "aoe": 0, "time": 0.0, "deaths": 0, "drops": 0})
            for k in a:
                a[k] += v.get(k, 0)
    rows = []
    for (cls, room), a in agg.items():
        if a["time"] < 120 or cls == "?":
            continue
        h = a["time"] / 3600
        rows.append({"room": room, "class": cls, "time": a["time"], "kills": a["kills"], "aoe": a["aoe"],
                     "kph": (a["kills"] + a["aoe"]) / h, "dph": a["drops"] / h, "deaths": a["deaths"]})
    room_time: dict[str, float] = {}
    for r in rows:
        room_time[r["room"]] = room_time.get(r["room"], 0.0) + r["time"]
    rows.sort(key=lambda r: (-room_time[r["room"]], -r["kph"]))
    return rows


def rate_rows(folder: Path, days: int = 30, item: str = "") -> list[dict]:
    """Observed drop rates from your own logs, per item and room: how many dropped, per 100 kills
    (kills incl. AoE in that room), 1 in N kills, per hour."""
    cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
    rooms: dict[str, dict] = {}
    got: dict[tuple[str, str], int] = {}
    for sess in read_sessions(folder):
        if sess["day"] < cutoff:
            continue
        for (cls, room), v in sess["per_room"].items():
            r = rooms.setdefault(room, {"kills": 0, "time": 0.0})
            r["kills"] += v["kills"] + v["aoe"]
            r["time"] += v["time"]
            for name, qty in v.get("items", {}).items():
                got[(name, room)] = got.get((name, room), 0) + qty
    out = []
    for (name, room), qty in got.items():
        if item and not item_matches(item, name):
            continue
        r = rooms[room]
        out.append({"item": name, "room": room, "qty": qty, "kills": r["kills"], "time": r["time"],
                    "per100": qty / r["kills"] * 100 if r["kills"] else 0.0,
                    "one_in": r["kills"] / qty if qty and r["kills"] else 0.0,
                    "per_hour": qty / r["time"] * 3600 if r["time"] >= 60 else 0.0})
    out.sort(key=lambda x: (-x["qty"], x["item"]))
    return out


def rate_lines(folder: Path, days: int = 30, item: str = "", limit: int = 15) -> list[str]:
    rows = rate_rows(folder, days, item)
    if not rows:
        return []
    lines = [f"Drop rates seen in your last {days} days (wiki has no drop rates - these are yours):",
             "Item                      Room            got   per 100 kills  1 in N kills  per hour"]
    for r in rows[:limit]:
        one_in = f"{r['one_in']:.1f}" if r["one_in"] else "-"
        lines.append(f"{r['item'][:24]:<24}  {r['room'][:14]:<14}  {r['qty']:>4}  {r['per100']:>13.1f}  "
                     f"{one_in:>12}  {r['per_hour']:>8.0f}")
    if len(rows) > limit:
        lines.append(f"... {len(rows) - limit} more (rates <item> for one item)")
    return lines


def us_eastern_offset(utc_ts: float) -> int:
    """Hours from UTC of US Eastern time (AQW's server clock): -4 in summer time, -5 in winter.
    Summer time runs from the 2nd Sunday of March to the 1st Sunday of November, 2:00 local."""
    import calendar
    y = time.gmtime(utc_ts).tm_year

    def sunday(month: int, n: int) -> int:
        first = time.gmtime(calendar.timegm((y, month, 1, 0, 0, 0))).tm_wday   # Monday = 0
        return 1 + (6 - first) % 7 + 7 * (n - 1)
    start = calendar.timegm((y, 3, sunday(3, 2), 7, 0, 0))    # 2:00 EST
    end = calendar.timegm((y, 11, sunday(11, 1), 6, 0, 0))    # 2:00 EDT
    return -4 if start <= utc_ts < end else -5


def server_clock(utc_ts: float | None = None) -> tuple[str, float]:
    """(server date 'YYYY-MM-DD', seconds until the next server midnight = the daily quest reset)."""
    ts = time.time() if utc_ts is None else utc_ts
    g = time.gmtime(ts + us_eastern_offset(ts) * 3600)
    return time.strftime("%Y-%m-%d", g), 86400.0 - (g.tm_hour * 3600 + g.tm_min * 60 + g.tm_sec)


EQUIP_WORDS = {"sword", "dagger", "axe", "mace", "staff", "wand", "polearm", "gun", "bow", "gauntlet", "whip",
               "scythe", "armor", "class", "helm", "cape", "pet", "ground", "necklace", "misc-weapon"}


def wiki_max_stack(page: dict) -> int | None:
    """How many of an item fit in one stack, from a wiki page: its 'Max Stack' when given, 1 for gear
    (weapons, armor, helms, capes, pets), None when unknown."""
    stack = page.get("stack")
    if isinstance(stack, int) and stack > 0:
        return stack
    words = {str(t).lower() for t in page.get("tags", [])} | {str(page.get("type", "")).lower()}
    return 1 if words & EQUIP_WORDS else None


def item_class_rows(folder: Path, item: str, days: int = 90) -> list[dict]:
    """Where and with which class an item dropped fastest for you: per (class, room) qty and per hour."""
    cutoff = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
    agg: dict[tuple, dict] = {}
    for sess in read_sessions(folder):
        if sess["day"] < cutoff:
            continue
        for (cls, room), v in sess["per_room"].items():
            got = sum(q for n, q in v.get("items", {}).items() if item_matches(item, n))
            a = agg.setdefault((cls, room), {"qty": 0, "time": 0.0, "kills": 0})
            a["qty"] += got
            a["time"] += v["time"]
            a["kills"] += v["kills"] + v["aoe"]
    rows = [{"class": c, "room": r, "qty": a["qty"], "time": a["time"], "kills": a["kills"],
             "per_hour": a["qty"] / a["time"] * 3600}
            for (c, r), a in agg.items() if a["qty"] and a["time"] >= 120 and c != "?"]
    rows.sort(key=lambda x: -x["per_hour"])
    return rows


def week_report(folder: Path, now: float | None = None, goals: list[str] | None = None) -> list[str]:
    """The last 7 days from your logs, as short phone-friendly lines ([] when you didn't play)."""
    now = time.time() if now is None else now
    day = lambda back: time.strftime("%Y-%m-%d", time.localtime(now - back * 86400))   # noqa: E731
    this_from, last_from, today = day(6), day(13), day(0)
    weeks = {"this": [], "last": []}
    for sess in read_sessions(folder):
        if this_from <= sess["day"] <= today:
            weeks["this"].append(sess)
        elif last_from <= sess["day"] < this_from:
            weeks["last"].append(sess)
    cur = weeks["this"]
    if not cur or sum(x["run"] for x in cur) < 60:
        return []

    def totals(ss):
        return (sum(x["run"] for x in ss), sum(x["kills"] + x["aoe"] for x in ss), sum(x["deaths"] for x in ss))
    run, kills, deaths = totals(cur)
    days_played = sorted({x["day"] for x in cur})
    lines = [f"\u23F1 **{fmt_time(run)}** played \u00b7 \u2694\ufe0f **{kills:,} kills**"
             + (f" \u00b7 \U0001F480 {deaths}" if deaths else ""),
             f"\U0001F4C5 {len(days_played)} day{'s' if len(days_played) != 1 else ''} \u00b7 "
             f"{len(cur)} session{'s' if len(cur) != 1 else ''}"]
    prev_run, prev_kills, _ = totals(weeks["last"])
    if prev_run >= 60:
        pct = lambda a, b: f"{'+' if a >= b else ''}{(a - b) / b * 100:.0f}%" if b else "new"   # noqa: E731
        lines.append(f"\U0001F4C8 vs last week: time {pct(run, prev_run)} \u00b7 kills {pct(kills, prev_kills)}")
    per_day: dict[str, float] = {}
    for x in cur:
        per_day[x["day"]] = per_day.get(x["day"], 0.0) + x["run"]
    best_day = max(per_day, key=per_day.get)
    lines.append(f"\U0001F525 Busiest day: {time.strftime('%A', time.strptime(best_day, '%Y-%m-%d'))} "
                 f"({fmt_time(per_day[best_day])})")
    farms: dict[tuple, dict] = {}
    items: dict[str, int] = {}
    for x in cur:
        for key, v in x["per_room"].items():
            a = farms.setdefault(key, {"kills": 0, "time": 0.0})
            a["kills"] += v["kills"] + v["aoe"]
            a["time"] += v["time"]
        for n, q in x["drops"].items():
            items[n] = items.get(n, 0) + q
    best = sorted(((a["kills"] / a["time"] * 3600, cls, room, a["time"]) for (cls, room), a in farms.items()
                   if a["time"] >= 300 and cls != "?" and room != UNKNOWN_ROOM), reverse=True)[:3]
    if best:
        lines += ["", "**Best farms** (kills per hour)"]
        lines += [f"\u2022 {room} \u00b7 {cls} \u00b7 **{kph:.0f}/h** ({fmt_time(t)})" for kph, cls, room, t in best]
    if items:
        top = sorted(items.items(), key=lambda kv: -kv[1])[:8]
        lines += ["", "**Top drops**"] + [f"\u2022 {n} **\u00d7{q:,}**" for n, q in top]
        if len(items) > 8:
            lines.append(f"\u2022 ... {len(items) - 8} more kinds")
    want = [g for g in (goals or []) if any(item_matches(g, n) for n in items)]
    if want:
        lines += ["", "**Goal items this week**"]
        lines += [f"\u2022 {g}: +{sum(q for n, q in items.items() if item_matches(g, n)):,}" for g in want[:5]]
    return lines


def parse_whisper(raw: str) -> tuple[str, str]:
    """'Bob hi there' / 'super space alot > hi' / '"super space" hi' -> (name, message)."""
    raw = " ".join((raw or "").split())
    m = re.match(r'^"([^"]{1,30})"\s+(.+)$', raw)
    if m:
        name, msg = m.group(1), m.group(2)
    elif ">" in raw:
        name, _, msg = raw.partition(">")
    else:
        name, _, msg = raw.partition(" ")
    name, msg = name.strip(), msg.strip()
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9 _]{0,29}", name):
        return "", msg
    return name, msg


def whisper_line(name: str, msg: str) -> str:
    """What to type: '/w Bob hi' - a name with spaces uses AQW's 'name> message' form instead."""
    return f"{name}> {msg}" if " " in name else f"/w {name} {msg}"


def md_labels(lines: list[str]) -> list[str]:
    """'Used to merge (2): a, b' -> '**Used to merge (2):** a, b' (easier to scan on a phone)."""
    out = []
    for ln in lines:
        m = re.match(r"^([A-Z][A-Za-z ]{2,30}(?: \(\d+\))?):\s+(.+)$", ln)
        out.append(f"**{m.group(1)}:** {m.group(2)}" if m and not ln.startswith("http") else ln)
    return out


def compare_discord(folder: Path, days: int = 14) -> list[str]:
    """Best class per room as short lines (reads well on a phone)."""
    rows = compare_rows(folder, days)
    out: list[str] = []
    rooms: dict[str, list[dict]] = {}
    for r in rows:
        rooms.setdefault(r["room"], []).append(r)
    for room, rs in list(rooms.items())[:8]:
        if out:
            out.append("")
        out.append(f"\U0001F5FA **{room}**")
        for i, r in enumerate(rs[:4]):
            mark = "\U0001F947" if i == 0 and len(rs) > 1 else "\u2022"
            out.append(f"{mark} **{r['class']}** \u2014 {r['kph']:.0f} kills/h \u00b7 {r['dph']:.0f} drops/h"
                       f" \u00b7 {r['deaths']} deaths \u00b7 {fmt_time(r['time'])}")
    return out


def history_discord(folder: Path, days: int = 7) -> list[str]:
    """Per-day totals as short lines."""
    by_day: dict[str, dict] = {}
    for sess in read_sessions(folder):
        d = by_day.setdefault(sess["day"], {"run": 0.0, "kills": 0, "aoe": 0, "deaths": 0, "drops": {}})
        d["run"] += sess["run"]
        d["kills"] += sess["kills"]
        d["aoe"] += sess.get("aoe", 0)
        d["deaths"] += sess["deaths"]
        for k, v in sess["drops"].items():
            d["drops"][k] = d["drops"].get(k, 0) + v
    out: list[str] = []
    for day in sorted(by_day)[-days:]:
        d = by_day[day]
        try:
            label = time.strftime("%a %d %b", time.strptime(day, "%Y-%m-%d"))
        except ValueError:
            label = day
        kills = d["kills"] + d["aoe"]
        kph = kills / d["run"] * 3600 if d["run"] >= 60 else 0
        if out:
            out.append("")
        out.append(f"\U0001F4C5 **{label}** \u2014 {fmt_time(d['run'])} \u00b7 {kills} kills ({kph:.0f}/h)"
                   + (f" \u00b7 {d['deaths']} deaths" if d["deaths"] else ""))
        top = sorted(d["drops"].items(), key=lambda kv: -kv[1])[:3]
        if top:
            out.append("\u2514 " + ", ".join(f"{k} \u00d7{v}" for k, v in top))
    return out


def rates_discord(folder: Path, days: int = 30, item: str = "", limit: int = 10) -> list[str]:
    rows = rate_rows(folder, days, item)
    out: list[str] = []
    for r in rows[:limit]:
        if out:
            out.append("")
        out.append(f"\U0001F3B2 **{r['item']}** \u00b7 {r['room']}")
        out.append("\u2514 " + (f"1 in {r['one_in']:.0f} kills" if r["one_in"] else "no kills logged")
                   + f" \u00b7 {r['per100']:.1f} per 100 kills \u00b7 {r['per_hour']:.0f}/h \u00b7 {r['qty']} total")
    if len(rows) > limit:
        out += ["", f"... {len(rows) - limit} more \u2014 `!aqw rates <item>` for one item"]
    return out


def compare_lines(folder: Path, days: int = 14) -> list[str]:
    rows = compare_rows(folder, days)
    if not rows:
        return []
    lines = [f"Last {days} days - which class farms each room best (kills incl. AoE):",
             "Room              Class      running   kills/h  drops/h  deaths"]
    best: dict[str, str] = {}
    for r in rows:
        best.setdefault(r["room"], r["class"])
    for r in rows:
        mark = "  <- best" if (best[r["room"]] == r["class"] and r["room"] != UNKNOWN_ROOM
                               and sum(x["room"] == r["room"] for x in rows) > 1) else ""
        lines.append(f"{r['room'][:16]:<16}  {r['class'][:9]:<9}  {fmt_time(r['time']):>8}  {r['kph']:>7.0f}  "
                     f"{r['dph']:>7.0f}  {r['deaths']:>6}{mark}")
    return lines


def usage_hints(name: str, p: dict, usage: dict, fight: float, presses: dict) -> list[tuple[str, str, str]]:
    """Skills that sat unused while fighting: [(key, kind, advice)].
    usage[key] = {"ready": s off cooldown and allowed, "blocked": s off cooldown but a rule said no,
    "mp": MP% x seconds while blocked}; fight = seconds with a target; presses = presses in that time."""
    out = []
    if fight <= 0:
        return out
    order = [k for k in p["rotation"] if k != "1"]
    top = max([presses.get(k, 0) for k in order] or [0])
    for key in order:
        u = usage.get(key)
        if not u:
            continue
        n = presses.get(key, 0)
        rules = " ".join(p.get("rules", {}).get(key, []))
        mins = max(1, round(fight / 60))
        if rules and u["blocked"] / fight >= 0.5 and n <= max(2, top * 0.1):
            avg_mp = u["mp"] / u["blocked"] if u["blocked"] else 0.0
            fix = (f"'if {key} mp>{max(10, int(avg_mp) - 10)}' (a lower MP limit) or 'if {key} clear'"
                   if "mp" in rules and avg_mp else f"'if {key} clear'")
            out.append((key, "blocked",
                        f"[{name}] skill {key} was off cooldown {u['blocked'] / fight:.0%} of the fighting time, "
                        f"but its rule '{rules}' kept it off (used {n}x in {mins} min"
                        + (f", MP about {avg_mp:.0f}%" if avg_mp else "") + f"). To use it: {fix}."))
        elif top >= 5 and u["ready"] / fight >= 0.6 and n <= top * 0.25:
            earlier = order[:1] + [key] + [k for k in order[1:] if k != key] if order[0] != key else order
            rest = [k for k in p["rotation"] if k not in earlier]
            out.append((key, "unused",
                        f"[{name}] skill {key} was ready {u['ready'] / fight:.0%} of the fighting time but used only "
                        f"{n}x (your most used skill {top}x) - enemies die before its turn. To use it more: "
                        f"'rot {' '.join(earlier + rest)}'; or only on long fights: "
                        f"'boss {' '.join([key] + [k for k in p['rotation'] if k != key])}'."))
    return out


def history_lines(folder: Path, days: int = 7) -> list[str]:
    """Per-day totals over the last `days` days that have logs."""
    by_day: dict[str, dict] = {}
    for sess in read_sessions(folder):
        d = by_day.setdefault(sess["day"], {"run": 0.0, "kills": 0, "deaths": 0, "drops": {}, "sessions": 0})
        d["run"] += sess["run"]
        d["kills"] += sess["kills"] + sess.get("aoe", 0)   # incl. AoE kills, like '!aqw history' and compare
        d["deaths"] += sess["deaths"]
        d["sessions"] += 1
        for k, v in sess["drops"].items():
            d["drops"][k] = d["drops"].get(k, 0) + v
    if not by_day:
        return []
    lines = ["Day         running   kills  /hour  deaths  top drops"]
    total = {"run": 0.0, "kills": 0, "deaths": 0}
    for day in sorted(by_day)[-days:]:
        d = by_day[day]
        kph = d["kills"] / d["run"] * 3600 if d["run"] >= 60 else 0
        top = ", ".join(f"{k} x{v}" for k, v in sorted(d["drops"].items(), key=lambda kv: -kv[1])[:3])
        lines.append(f"{day}  {fmt_time(d['run']):>8}  {d['kills']:>6}  {kph:>5.0f}  {d['deaths']:>6}  {top}")
        for k in total:
            total[k] += d[k]
    lines.append(f"Last {min(days, len(by_day))} day(s): running {fmt_time(total['run'])}, "
                 f"{total['kills']} kills (incl. AoE), {total['deaths']} deaths")
    return lines


def build_report(folder: Path | None = None, live: dict | None = None) -> Path | None:
    """HTML report from the session logs: sessions, per-class kills/hour, kills over time."""
    import html
    folder = folder or LOG_DIR
    files = sorted(folder.glob("session_*.csv"))
    if not files:
        return None
    sessions, per_class = [], {}
    for path in files:
        try:
            rows = list(csv.DictReader(path.open(encoding="utf-8")))
        except (OSError, csv.Error):
            continue
        if not rows:
            continue
        running, since, run_total = False, 0.0, 0.0
        kills_t, s = [], {"file": path.name, "start": rows[0]["time"], "kills": 0, "deaths": 0,
                          "potions": 0, "drops": 0, "classes": []}
        for row in rows:
            t = float(row["seconds"] or 0)
            cls, ev = row["class"], row["event"]
            if cls and cls not in s["classes"]:
                s["classes"].append(cls)
            pc = per_class.setdefault(cls or "?", {"kills": 0, "time": 0.0, "deaths": 0})
            if running:
                pc["time"] += t - since
                run_total += t - since
                since = t
            if ev == "start":
                running, since = True, t
            elif ev in ("pause", "summary"):
                running = False
            elif ev == "kill":
                s["kills"] += 1
                pc["kills"] += 1
                kills_t.append(run_total)
            elif ev == "death":
                s["deaths"] += 1
                pc["deaths"] += 1
            elif ev == "potion":
                s["potions"] += 1
            elif ev == "drop":
                s["drops"] += 1
        s["run"], s["kills_t"] = run_total, kills_t
        s["kph"] = s["kills"] / run_total * 3600 if run_total >= 60 else 0.0
        sessions.append(s)
    if not sessions:
        return None

    def chart(points: list[float], width=640, height=180, marks=()) -> str:
        if not points:
            return "<p>No kills in this session.</p>"
        total = max([points[-1]] + [t for t, _, _ in marks] + [1.0])
        coords = " ".join(f"{40 + (t / total) * (width - 60):.1f},{height - 25 - (i + 1) / len(points) * (height - 45):.1f}"
                          for i, t in enumerate(points))
        lines_ = "".join(
            f'<line x1="{40 + t / total * (width - 60):.1f}" y1="20" x2="{40 + t / total * (width - 60):.1f}" '
            f'y2="{height - 25}" stroke="{colour}" stroke-dasharray="4 3"><title>{html.escape(label)}</title></line>'
            for t, colour, label in marks)
        legend = ('<text x="120" y="16" font-size="11" fill="#c0392b">| death</text>'
                  '<text x="180" y="16" font-size="11" fill="#7f8c8d">| disconnect</text>') if marks else ""
        return (f'<svg width="{width}" height="{height}" style="background:#fafafa;border:1px solid #ddd">'
                f'{lines_}<polyline fill="none" stroke="#2a6fdb" stroke-width="2" points="40,{height - 25} {coords}"/>'
                f'<text x="40" y="{height - 6}" font-size="11">0</text>'
                f'<text x="{width - 60}" y="{height - 6}" font-size="11">{fmt_time(total)} running</text>'
                f'<text x="4" y="16" font-size="11">{len(points)} kills</text>{legend}</svg>')

    def bins_svg(kills_t: list[float], drops_t: list[tuple[float, int]], step=300, width=640, height=170) -> str:
        end = max(kills_t[-1:] + [t for t, _ in drops_t[-1:]] + [1.0])
        n = max(1, min(48, int(end // step) + 1))
        kb, db = [0] * n, [0] * n
        for t in kills_t:
            kb[min(n - 1, int(t // step))] += 1
        for t, q in drops_t:
            db[min(n - 1, int(t // step))] += q
        top = max(kb + db + [1])
        w = (width - 50) / n
        bars = "".join(
            f'<rect x="{40 + i * w:.1f}" y="{height - 25 - (height - 45) * kb[i] / top:.1f}" width="{w * 0.42:.1f}" '
            f'height="{(height - 45) * kb[i] / top:.1f}" fill="#2a6fdb"><title>{kb[i]} kills</title></rect>'
            f'<rect x="{40 + i * w + w * 0.45:.1f}" y="{height - 25 - (height - 45) * db[i] / top:.1f}" '
            f'width="{w * 0.42:.1f}" height="{(height - 45) * db[i] / top:.1f}" fill="#e67e22">'
            f'<title>{db[i]} items</title></rect>' for i in range(n))
        return (f'<svg width="{width}" height="{height}" style="background:#fafafa;border:1px solid #ddd">{bars}'
                f'<text x="4" y="16" font-size="11"><tspan fill="#2a6fdb">kills</tspan> / '
                f'<tspan fill="#e67e22">items dropped</tspan> every {step // 60} min (max {top})</text>'
                f'<text x="40" y="{height - 6}" font-size="11">0</text>'
                f'<text x="{width - 80}" y="{height - 6}" font-size="11">{fmt_time(end)}</text></svg>')

    rows_html = "".join(
        f"<tr><td>{html.escape(s['start'])}</td><td>{html.escape(', '.join(s['classes']))}</td>"
        f"<td>{fmt_time(s['run'])}</td><td>{s['kills']}</td><td>{s['kph']:.0f}</td><td>{s['deaths']}</td>"
        f"<td>{s['potions']}</td><td>{s['drops']}</td></tr>" for s in reversed(sessions))
    class_html = "".join(
        f"<tr><td>{html.escape(c)}</td><td>{fmt_time(v['time'])}</td><td>{v['kills']}</td>"
        f"<td>{(v['kills'] / v['time'] * 3600 if v['time'] >= 60 else 0):.0f}</td><td>{v['deaths']}</td></tr>"
        for c, v in sorted(per_class.items(), key=lambda kv: -kv[1]["time"]) if v["time"] > 0 or v["kills"])
    latest = sessions[-1]
    detail = read_sessions(folder)

    def bars_svg(items: list[tuple[str, float]], unit: str, width=640) -> str:
        if not items:
            return "<p>Nothing yet.</p>"
        top = max(v for _, v in items) or 1
        h = 22 * len(items) + 10
        rows = "".join(
            f'<text x="4" y="{18 + i * 22}" font-size="12">{html.escape(name[:28])}</text>'
            f'<rect x="210" y="{6 + i * 22}" width="{(width - 300) * v / top:.1f}" height="16" fill="#2a6fdb"/>'
            f'<text x="{216 + (width - 300) * v / top:.1f}" y="{18 + i * 22}" font-size="12">{v:.0f}{unit}</text>'
            for i, (name, v) in enumerate(items))
        return f'<svg width="{width}" height="{h}" style="background:#fafafa;border:1px solid #ddd">{rows}</svg>'

    days: dict[str, list] = {}
    for sess in detail:
        d = days.setdefault(sess["day"], [0, 0.0])
        d[0] += sess["kills"]
        d[1] += sess["run"]
    day_items = [(day, d[0]) for day, d in sorted(days.items())[-14:]]
    last = detail[-1] if detail else {"drops": {}, "run": 0}
    hours = max(last["run"], 60) / 3600
    drop_items = sorted(((n, q / hours) for n, q in last["drops"].items()), key=lambda kv: -kv[1])[:12]
    extra_html = (f"<h2>Kills per day (last 14 days)</h2>{bars_svg(day_items, '')}"
                  f"<h2>Latest session: drops per hour</h2>{bars_svg(drop_items, '/h')}")
    live = live or {}
    marks = ([(t, "#c0392b", "death") for t in last.get("deaths_t", [])]
             + [(t, "#7f8c8d", "disconnect") for t in last.get("disc_t", [])])
    presses = live.get("presses") or last.get("presses") or {}
    press_items = sorted(((f"key {k}", float(v)) for k, v in presses.items()), key=lambda kv: kv[0])
    downtime = live.get("downtime") or last.get("downtime", "")
    aoe = last.get("aoe", 0)
    session_html = (f"<h2>Latest session: kills and drops every 5 minutes</h2>"
                    f"{bins_svg(last.get('kills_t', []), last.get('drops_t', []))}"
                    + (f"<p>Kills counted from XP (area skills hitting several enemies): +{aoe}</p>" if aoe else "")
                    + (f"<p>Downtime: {html.escape(downtime)}</p>" if downtime else "")
                    + f"<h2>Latest session: skill presses</h2>{bars_svg(press_items, 'x')}"
                    + ("<h2>Hints</h2><ul>" + "".join(f"<li>{html.escape(h)}</li>" for h in live["hints"]) + "</ul>"
                       if live.get("hints") else ""))
    crows = compare_rows(folder, 14)
    best_room: dict[str, str] = {}
    for r in crows:
        best_room.setdefault(r["room"], r["class"])
    compare_html = ("<h2>Which class farms each room best (last 14 days)</h2><table><tr><th>Room</th><th>Class</th>"
                    "<th>Running</th><th>Kills/hour (incl. AoE)</th><th>Drops/hour</th><th>Deaths</th></tr>"
                    + "".join(f"<tr><td>{html.escape(r['room'])}</td><td>{html.escape(r['class'])}"
                              f"{' &#9733;' if best_room[r['room']] == r['class'] else ''}</td>"
                              f"<td>{fmt_time(r['time'])}</td><td>{r['kph']:.0f}</td><td>{r['dph']:.0f}</td>"
                              f"<td>{r['deaths']}</td></tr>" for r in crows) + "</table>") if crows else ""
    page = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>AQW skills report</title>
<style>body{{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#222}}table{{border-collapse:collapse;margin-bottom:24px}}
td,th{{border:1px solid #ddd;padding:4px 10px;text-align:right}}td:first-child,th:first-child{{text-align:left}}th{{background:#f2f2f2}}</style>
</head><body><h1>AQW skills report</h1><p>{len(sessions)} sessions, made {time.strftime('%Y-%m-%d %H:%M')}</p>
<h2>Latest session: kills over time</h2><p>{html.escape(latest['start'])} · {html.escape(', '.join(latest['classes']))}</p>
{chart(latest['kills_t'], marks=marks)}
{session_html}
{extra_html}
{compare_html}
<h2>By class</h2><table><tr><th>Class</th><th>Running</th><th>Kills</th><th>Kills/hour</th><th>Deaths</th></tr>{class_html}</table>
<h2>Sessions</h2><table><tr><th>Started</th><th>Classes</th><th>Running</th><th>Kills</th><th>Kills/hour</th><th>Deaths</th><th>Potions</th><th>Drops</th></tr>{rows_html}</table>
</body></html>"""
    out = folder / "report.html"
    out.write_text(page, encoding="utf-8")
    return out


# ---------------- terminal commands ----------------
QUICK_START = """Quick start (all you need to play):
  F8                       start / pause pressing skills (F9 quits)
  check                    is everything working? one line per part, with a fix for each problem
  class NAME | list        pick a setup by hand (it follows your in-game class by itself)
  skills read              reads each skill's info box in the game: real cooldowns + when to press each
                           (a class without a built-in setup does this by itself)
  autotune                 or fight yourself for a minute: it builds the order from how you play
Everything below is optional."""

HELP = QUICK_START + """

Commands (everything is also in the control window's tabs):
 Fighting
  rot 5 4 2 3 1            skill order              gap 1.2          seconds between presses
  mode rotation|priority|recorded                   speed 1.2        replay speed (recorded mode)
  opener 4 5 | opener clear       keys used in order when a new target appears
  execute 2 1 | execute clear     priority list once the target's HP is low;  executebelow 20
  boss 3 4 5 2 1 | boss clear     priority list once a fight lasts long (bosses);  bossafter 8 (seconds)
  cd 2=6 4=12 | cd clear | cd learned               cooldowns (used when the skill bar can't be read)
  cd reset                 undo cooldowns raised after missed presses (they also drift back by themselves)
  if 5 mp>50 thp>30 | if 3 after4 | if 2 every30 | if 5 once | if 3 clear | if clear
  if 5 cycle8 (after 8 other skill presses)  | if 5 since4>15 (15s+ after skill 4)
  guide | guide reset      show the class guide note / reset this class to the guide order
  skills | skills read | skills apply | skills auto on|off   what each skill does (from its info box in
                           the game: mana, real cooldown, HP cost, targets) and the order / rules decided from it
  smart on|off | smartgap 0.5     press as soon as the skill bar shows a skill ready
  autotune [seconds]       watch you play, then build the order + real cooldowns for this class
  rec [seconds] | stop     record your rotation for replay
 Reading the game
  hp | calib show          HP, MP, target, which skills are ready / where the bars were found
  skillbar on|off   notarget attack|wait|skills   targetalert 30   autoclass on|off   whatclass
  drops on|off | drops     read item pop-ups / list what dropped
 Safety, consumables, limits
  potion 6 40 [30] | potion off       HP potion        mppotion 7 25 [30] | mppotion off
  buff 8 10m | buff 8 off | buff list  press a key on a timer (elixirs, scrolls)
  pausehp 20   manasave 20 60 | manasave off   timer 30m | timer off   killgoal 200 | killgoal off
  itemgoal Bonecastle Token 50 | itemgoal Bonecastle Token off | itemgoal off
  drops                    this session: got, per hour, per kill, drop box, have, goal + time left
  items [name]             what you have (read when your inventory / bank is open in the game)
  pace | pace reset        extra wait added when the game says 'slow down'
  want Blinding Light of Destiny | want <name> off | want list     beep + message when it drops
  box                      the drop box as a numbered list (with keep/skip from the wiki)
  dropreactions on|off     '!aqw box' also posts one message per item: tap \u2705 accept / \u274C decline
  accept <item> | accept 2 | accept 1,3 | accept all      click the tick on those drop box rows
  decline <item> | decline 2 | decline all (then: decline all yes)   click the cross (can't be undone)
  decline skip             decline only the items the wiki marks SKIP (Discord: tap \U0001F9F9 under '!aqw box')
  value                    what the drop box sells for (wiki sellback)
  where <item>             where it drops (AQW Wiki) + the room/class that got it fastest for you
                           (the game comes to the front while clicking, then your window gets focus back)
  quests                   quest tracker progress, rate, time left (open the tracker in the game)
  invmargin 3              warn when this few bag spaces are left
  ondeath wait|pause       wait until you're back alive (default) or pause
  noprogress 10 | noprogress off     pause + alert after 10 min without kills/drops
  disconnectpause on|off   pause + alert on a disconnect / server screen
  cds | learncd on|off     real cooldowns read from the skill bar (kept in the setup automatically)
  verifypress on|off       check each press shows up on the skill bar (retry once, warn if keys get lost)
  mapprofile ultradage LR-ULTRA | mapprofile ultradage off | mapprofiles     setup per room
 Alerts & info
  sound on|off | sound test   volume 0-100   soundevent drop|kill|goal|death|lowhp|notarget|class on|off   sounds
  webhook <discord url> | webhook off | webhook test   stats   report   history [days]
  ping <role id> | @here | @everyone | user:<id> | off   who Discord alerts ping
  summary 60 | summary off | summary now    Discord summary every 60 min (kills, drops, goals - no ping)
  discordbot <bot token> <channel id> | discordbot off   answer '!aqw ...' typed in that channel ('!aqw help')
  (no webhook? the bot posts everything itself - it needs Send Messages, Embed Links, Attach Files)
  discordbot pair | discordbot owner <user id>|off   only your Discord account may use '!aqw' (needed for pause/quit)
  alertscreens on|off      attach a game screenshot to death / disconnect / bag full / goal alerts
  chatmirror off|all|guild|local|whispers   game chat to Discord; mix them: chatmirror guild whispers
  chatlog                  the last chat lines read (who said what, which channel)
  watch | watch add <word> | watch remove <word> | watch off | watch name <you>   chat lines with your
                           name or a word ping you on Discord (even with the mirror off)
  resetreminder 15 | off   Discord note before the daily reset (midnight server time, US Eastern)
  week | week on|off       your last 7 days; posted to Discord every Sunday evening
  restart                  close cleanly (summary saved, Discord told) and start again in this window
  version | update check   your version / is a newer one on GitHub?
  update | update auto on|off   download the newest release (checked against its SHA256), install, restart
  status                   running/paused, reads per minute, CPU, memory, presses seen, bag, chat, Discord
  cdcheck [seconds]        measure every skill's real cooldown while you fight (default 120s), then compare
  cds                      cooldowns measured so far vs this setup
  (stuck on guild chat? '!aqw say' switches back first; in game type '/say ' with a space)
  firstdrop on|off         alert when an item drops that you never had before
 Drops & the AQW Wiki (advice only - you accept / decline drops yourself)
  wiki <item>              what it is, where it's used, keep/skip advice, your drop rate
  wiki | wiki on|off       status / look-ups on or off (pages cached 30 days in wiki_cache.json)
  dropadvice off|on|discord  keep/skip hint when an item you don't have yet drops (discord = also post)
  wiki goal add <item> | wiki goal remove <item> | wiki goals   e.g. wiki goal add Void Highlord (Class)
  wiki endgame add|remove <words> | wiki endgame reset           words that mark end-game merges / shops
  need <item>              merge materials for an item (from the wiki), with what you have
  junk                     held items the wiki says are used nowhere (sell them yourself)
  rates [days] [item]      your own drop rates per room: per 100 kills, 1 in N kills, per hour
  hints                    skills that sit unused (order / rule advice)   downtime   time without a target
  compare [days]           which class farms each room best (kills incl. AoE, drops per hour)
  check | doctor           check everything the script needs, with a fix for each problem
  ocr | ocr forget | ocr samples on|off   how well the screen is read: corrections per area, learned
                           digit shapes, pictures of corrected spots in logs/ocr_samples
  ocr undo                 a number was changed wrongly: forget the digit shapes behind the last change
  why                      for each skill: icon ready?, cooldown done?, rules ok?, last used
  trace [seconds] | off    log every skill decision (and why) to logs/trace.txt (default 60s)
                           (any command can also be written to commands.txt next to the script)
 Profiles & keys
  class NAME   new NAME   list   show   save   export [NAME]   import <file or code>
  send focus|bg|bgchar     hotkey toggle F5 | hotkeys     keymap 1=q 2=w | keymap clear
  window compact|dark|overlay|topmost|mini on|off | window alpha 0.85   (mini = small info strip)
  start | pause | toggle | help | quit"""

PROFILE_COMMANDS = {"rot", "gap", "speed", "cd", "if", "mode", "opener", "execute", "executebelow", "new",
                    "boss", "bossafter"}


def stdin_reader(commands: "queue.Queue[str]") -> None:
    while True:
        try:
            line = input()
        except (EOFError, KeyboardInterrupt):
            return
        if line.strip():
            commands.put(line.strip())


def cd_raise_repairs(folder: Path) -> dict[tuple[str, str], tuple[float, float]]:
    """Cooldowns older versions raised after 'missed' presses that were really kills (the game ignores a
    press when the target just died): (class, key) -> (value before the first raise, value after the last)."""
    out: dict[tuple[str, str], tuple[float, float]] = {}
    for f in sorted(Path(folder).glob("session_*.csv")):
        try:
            with open(f, encoding="utf-8", newline="") as fh:
                for row in csv.reader(fh):
                    if len(row) < 5 or row[2] not in ("cd_raise", "cd_lower"):
                        continue
                    m = re.match(r"(\w+): ([\d.]+) -> ([\d.]+)", row[4])
                    if not m:
                        continue
                    k = (row[3], m.group(1))
                    old, new = float(m.group(2)), float(m.group(3))
                    out[k] = (out[k][0] if k in out else old, new)
        except (OSError, ValueError, csv.Error):
            continue
    return {k: v for k, v in out.items() if v[1] > v[0]}


def repair_cooldowns(profiles: dict, folder: Path) -> list[str]:
    """Put back the cooldowns older versions raised by mistake (only where nothing changed them since)."""
    done = []
    for (cls, key), (first, last) in sorted(cd_raise_repairs(folder).items()):
        cds = (profiles.get(cls) or {}).get("cooldowns")
        if isinstance(cds, dict) and key in cds and abs(float(cds[key]) - last) < 0.05:
            cds[key] = first
            done.append(f"{cls} {key}: {last:g}s -> {first:g}s")
    return done


class App:
    def __init__(self, start_name: str):
        self.profiles = load_profiles()
        self.settings = load_settings()
        bad = set_hotkeys(self.settings["hotkeys"])
        if bad:
            print(f"Unknown hotkey names for {', '.join(bad)} - using the defaults for those.")
        keymap.clear()
        keymap.update(self.settings["keymap"])
        self.bars = BarReader(self.settings)
        self.pacer = Pacer()
        self.engine = Engine(self.profiles, start_name, send=self.press,
                             smart=lambda: (self.settings["smart"], self.settings["smart_gap"]),
                             extra=lambda: self.pacer.extra)
        self.stats = Stats()
        self.items = ItemTracker(HERE / "items.json")
        load_name_fixes(HERE / "name_fixes.json")
        self.name_fixes_saved = len(DROP_NAME_FIXES)
        GLYPHS.load(HERE / "digit_glyphs.json")       # digit shapes learned in earlier sessions
        OCR_LOG.folder = (LOG_DIR / "ocr_samples") if self.settings.get("ocr_samples", True) else None
        self.goals_hit: set = set()
        self.last_idle_attack = 0.0
        self.trace_until = 0.0     # 'trace': log each decision until this time
        self.trace_t0 = 0.0
        self.stuck: dict[str, float] = {}       # seconds each skill looked 'not ready' when it should be
        self.stuck_resets: dict[str, int] = {}
        self._stuck_last: float | None = None
        self.log = SessionLog()
        if not self.settings.get("cd_fix_done"):
            fixed = repair_cooldowns(self.profiles, LOG_DIR)
            if fixed:
                save_profiles(self.profiles, quiet=True)
                print("Cooldowns raised by mistake by older versions put back: " + ", ".join(fixed))
            self.settings["cd_fix_done"] = True
            save_settings(self.settings)
        self.cd_lowered: dict[str, float] = {}   # key -> when its raised cooldown was last lowered a step
        self.crash: str | None = None            # traceback if the main loop died
        self.health: list[dict] = []             # every 5 min: memory, OCR memory, OCR read time
        self._ocr_seen = (0, 0.0)                # OCR reads / ms at the last health sample
        self.reader_errors = 0                   # errors in the screen reading thread (it carries on)
        self.running = False
        self.recorder: Recorder | None = None
        self.autotuner: AutoTuner | None = None
        self.calibrating: dict | None = None
        self.learned: dict[str, float] = {}
        self.commands: "queue.Queue[str]" = queue.Queue()
        self.quit = False
        self.dead_since: float | None = None
        self.potion_last = float("-inf")
        self.mp_potion_last = float("-inf")
        self.buff_last: dict[str, float] = {}
        # things the control window shows
        self.last_state: dict | None = None
        self.last_key = ""
        self.last_msg = ""
        self.class_text = ""
        self.unknown_class = ""                # class without a setup, read once, waiting for a second read
        self.check_asks: queue.Queue = queue.Queue()   # '!aqw check' waiting for the main loop
        self.skills_tried: set[str] = set()    # made setups whose skills were read (or tried) this session
        self.name_try = ""                     # character name read once from the game, waiting for a second read
        self.export_code = ""
        # target / kill tracking
        self.last_target_hp: float | None = None
        self.had_target = False
        self.absent_reads = 0
        self.no_target_since: float | None = None
        self.no_target_alerted = False
        self.mana_saving = False
        # limits
        self.stop_at: float | None = None
        self.kill_goal: int | None = None
        self._last_idle_read = 0.0
        self._recent_drops: dict[tuple[str, int], float] = {}
        # end-to-end helpers
        self.cd_learner = CooldownLearner()
        self.key_checks: dict[str, list[tuple[float, bool]]] = {}   # key -> [(time, press showed up)]
        self.cd_floor: dict[str, tuple[float, float]] = {}          # key -> (raised to, when): not lowered for 15 min
        self.target_change_at = -1e9   # when the target last died / vanished / changed (presses then may not go off)
        self.press_hist: list[tuple[float, str, bool]] = []   # checked skill presses: (pressed at, key, went off)
        self.lock_checks: dict[str, list[tuple[float, float, bool]]] = {}  # '5>2' -> presses of 2 right after 5
        self.lock_ok: dict[str, int] = {}                      # '5>2' -> such presses in a row that went off
        self.quests = QuestTracker()
        self.rates = RateTracker()
        self.press_checks: list[dict] = []     # skill presses waiting to show up on the skill bar
        self.press_recent: list[bool] = []     # last 20 results (True = it showed up)
        self.press_ok = self.press_missed = 0
        self.press_warned = 0.0
        self.retry_at: dict[str, float] = {}
        self.respawning = False                # died: waiting to be back alive
        self.last_progress = time.monotonic()  # last kill / drop / quest progress
        self.hud_missing_since: float | None = None
        self.current_map = ""
        self.last_join_row: str | None = None
        self.room_full = ""          # 'battleontown-1' from the label at the bottom right
        self.room_players: int | None = None
        self.room_seen: tuple | None = None   # a new room name must read the same twice before it counts
        self.map_deaths: dict[str, int] = {}
        self.warned: dict[str, float] = {}     # warning kind -> when it was last given
        self.inv_space: tuple[int, int] | None = None
        self.wanted_seen: dict[str, float] = {}
        self.doctor_report: list[str] = []
        self.popup: tuple[str, list[str]] | None = None  # (title, lines) for the control window to show
        # skill use (hints): seconds each skill sat ready / blocked while fighting
        self.usage: dict[str, dict] = {}
        self.usage_fight = 0.0
        self.usage_presses: dict[str, int] = {}
        self.usage_class = ""
        self._usage_last: float | None = None
        self.usage_last_window: tuple | None = None
        self.hinted: set = set()
        self.hints: list[str] = []
        # downtime: time with / without a target, waits for the next enemy, kill times
        self.dt_target = self.dt_none = 0.0
        self._dt_last: float | None = None
        self._none_started: float | None = None
        self.waits: list[float] = []
        self.kill_times: list[float] = []
        # kills counted from XP (area skills)
        self.xpk = XpKillEstimator()
        self.aoe_done = 0          # AoE kills from earlier rooms
        self.aoe_kills0 = 0        # kill counter when this room's estimate started
        # first-ever drops and Discord summaries
        self.known_drops: set[str] = known_drop_keys(LOG_DIR) | {ItemTracker._key(n) for n in self.items.db}
        self.summary_base: dict | None = None
        self.restart = False                   # 'restart': quit, then the supervisor starts a fresh copy
        self.looks: list[float] = []           # times of the screen reads in the last minute
        self.cpu_samples = [(time.monotonic(), time.process_time())]
        self.cdcheck_until = 0.0
        self.cdcheck_start: dict | None = None
        self.last_checkpoint = time.monotonic()
        self.bot_after: str | None = None      # last Discord message id the bot has seen
        self.react_msgs: dict[str, dict] = {}  # Discord message id -> drop box item / 'all' message waiting for a tap
        self.react_queue: list[dict] = []      # advice messages to post with reactions (from the reader thread)
        self.react_lock = threading.Lock()
        self.after_reply = None                # set by bot_reply: posts the item messages after its answer
        self.react_old = self.load_react_ids() # messages left by an earlier run: deleted on the first look
        self.bot_problem = ""                  # last bot error told to you (said once)
        self.bot_wake = threading.Event()      # set when the bot settings change
        self.bot_pair_until = 0.0              # 'discordbot pair': the next '!aqw pair' sets the owner
        self.chat_mirror = ChatMirror()
        from collections import deque
        self.chat_recent = deque(maxlen=30)    # last chat lines read (any channel), for '!aqw chat'
        self.chat_screen: list[dict] = []      # the chat lines on screen at the last look (old ones too)
        self.chat_out: list[dict] = []         # chat lines waiting to go to Discord
        self.chat_sent_at = 0.0
        self.last_typed = 0.0
        self.box_numbered: list[str] = []      # names in the last numbered drop box list ('accept 2')
        self.decline_all_until = 0.0           # 'decline all' must be confirmed with 'decline all yes' before this
        # drop advice from the AQW Wiki
        self.advice_ready: "queue.Queue[str]" = queue.Queue()   # names whose wiki page just arrived
        self.advice_wait: dict[str, str] = {}  # name -> 'box' / 'popup', waiting for its wiki page
        self.advised: set[str] = set()         # items given advice this session
        self.advice_out: list[str] = []        # advice lines waiting to go to Discord
        self.advice_sent_at = 0.0
        self.wiki = aqw_wiki.Wiki(HERE / "wiki_cache.json") if aqw_wiki else None
        if self.wiki is not None and os.environ.get("AQW_HELPER_OFFLINE") == "1":
            self.wiki.fetch = lambda url: (0, "")   # tests: never touch the network
        if self.wiki is not None:
            self.wiki.on_ready = self.advice_ready.put
            # real item names from the wiki: a drop read with one wrong letter is matched to them
            KNOWN_ITEM_NAMES.update(t for t in self.wiki.titles() if t[:1].isupper())
            self.items.advise = self.short_advice

    # -- helpers --
    @property
    def p(self) -> dict:
        return self.engine.p

    @property
    def game_class(self) -> str:
        return self.p.get("class") or self.engine.name

    def say(self, msg: str) -> None:
        try:
            print(msg)
        except UnicodeEncodeError:   # a console that can't show emoji (old code page): show the rest
            enc = getattr(sys.stdout, "encoding", None) or "ascii"
            print(msg.encode(enc, "replace").decode(enc, "replace"))
        self.last_msg = msg

    def can_post(self) -> bool:
        """Can the helper post to Discord: through the webhook, or (no webhook) as the bot."""
        s = self.settings
        return bool(s.get("webhook") or (s.get("bot_token") and s.get("bot_channel")))

    def post_route(self) -> str:
        s = self.settings
        return "webhook" if s.get("webhook") else ("bot" if self.can_post() else "")

    def post(self, body: dict, png: bytes | None = None, done=None, reply_to: str | None = None) -> None:
        """Send one Discord message: the webhook if one is set, else the bot (in the bot's channel)."""
        s = self.settings
        if s.get("webhook"):
            if png:
                notify_file(s["webhook"], body, "screen.png", png, done)
            else:
                notify(s["webhook"], body, done)
        elif s.get("bot_token") and s.get("bot_channel"):
            def after(ok: bool, info: str) -> None:
                if not ok and "403" in info:
                    self.bot_problem_once("the bot can't post in that channel - give it Send Messages, Embed Links "
                                          "and Attach Files there (or set a webhook).")
                if done:
                    done(ok, info)
            bot_post(s["bot_token"], str(s["bot_channel"]), body, png, after, reply_to)
        elif done:
            done(False, "no webhook or bot set")

    def alert(self, sound: str, text: str, kind: str | None = None) -> None:
        """Sound + Discord message for important events (with a screenshot for deaths, disconnects, ...)."""
        self.sound(sound)
        kind = kind or sound
        payload = self.discord_message(kind, text)
        if not self.can_post():
            return
        if kind in SCREEN_ALERTS and self.settings.get("alert_screens", True):
            threading.Thread(target=self.send_with_screen, args=(payload,), daemon=True).start()
        else:
            self.post(payload)

    def screen_png(self) -> bytes | None:
        try:
            frame = capture_game()
            return frame_png(frame) if frame else None
        except Exception:
            return None

    def send_with_screen(self, payload: dict) -> None:
        """Background: take a screenshot and post it with the message (plain message if no picture)."""
        png = self.screen_png()
        if png:
            payload["embeds"][0]["image"] = {"url": "attachment://screen.png"}
        self.post(payload, png)

    def discord_message(self, kind: str, text: str) -> dict:
        st = self.stats
        top = sorted(st.drops.items(), key=lambda kv: -kv[1].get("qty", 0))[:3]
        fields = [("Class", CLASS_NAMES.get(self.game_class, self.game_class)),
                  ("Room", getattr(self, "current_map", None) or ""),
                  ("Run", f"{fmt_time(st.run_time())} \u00b7 {st.kills} kills"
                          + (f" +{st.aoe} AoE" if st.aoe else "") + f" ({st.kills_per_hour():.0f}/h)"),
                  ("Deaths", str(st.deaths) if st.deaths else ""),
                  ("Top drops", ", ".join(f"{n} x{d.get('qty', 0)}" for n, d in top))]
        return discord_payload(kind, text, fields, self.settings.get("discord_ping", ""))

    def sound(self, kind: str) -> None:
        """Beep if sounds are on and this event is switched on."""
        s = self.settings
        if s["sound"] and s.get("sound_events", {}).get(kind, True):
            beep(kind, True, s.get("volume", 60))

    def press(self, key: str) -> None:
        with KEY_LOCK:  # not while a chat line is being typed
            send_key(key)
        self.last_key = key
        self.stats.presses[key] = self.stats.presses.get(key, 0) + 1
        self.usage_presses[key] = self.usage_presses.get(key, 0) + 1
        st = self.last_state or {}
        thp = st.get("thp")
        if (self.running and key in ("2", "3", "4", "5") and self.settings.get("verify_presses", True)
                and st.get("ready") and st.get("target") and not (thp is not None and thp <= 5)):
            # (not when the target is about to die: the game drops that press, the key did reach it)
            self.press_checks.append({"key": key, "t": time.monotonic()})

    def verify_presses(self, state: dict | None) -> None:
        """A skill press should make its icon go dark within a moment. If it never does,
        the key probably didn't reach the game: allow one quick retry, and warn if it keeps happening."""
        if not self.press_checks:
            return
        now = time.monotonic()
        icons = (state or {}).get("ready") or {}
        keep = []
        for c in self.press_checks:
            age = now - c["t"]
            if age >= 0.15 and c["key"] in icons and not icons[c["key"]]:
                self._press_result(True, c["key"], c["t"])
                self.cd_learner.pressed(c["key"], c["t"])
            elif age > 2.6:
                # the target died / changed right after the press, or is at 0 HP playing its death: the game
                # ignored the press, the key wasn't lost (waits 2.6s so a death just after it is seen first)
                thp = state.get("thp") if state else None
                if state and state.get("target") and icons and self.target_change_at < c["t"] - 0.3 \
                        and not (thp is not None and thp <= 5):
                    self._press_result(False, c["key"], c["t"])
            else:
                keep.append(c)
        self.press_checks = keep[-10:]

    MISS_WINDOW = 300.0   # a key that misses 3+ times (30%+ of its presses) in 5 minutes gets +0.5s cooldown

    LOCK_MAX = 1.5     # a press this soon after another skill went off may be ignored by the game (busy)
    LOCK_LOWER_AFTER = 30

    def _lock_check(self, ok: bool, key: str, t: float, now: float) -> str | None:
        """Was this press right after another skill that went off? The game ignores some skills for a
        moment right after certain others (with LOO: 2 right after 5, while 4 right after 5 is fine).
        Learns that wait per pair ('5>2'). Returns the earlier skill's key when this press was ignored
        because of it (not a lost key, not a cooldown problem)."""
        prev = next(((pt, pk) for pt, pk, pok in reversed(self.press_hist) if pt < t and pok), None)
        if prev is None or prev[1] == key or t - prev[0] >= self.LOCK_MAX:
            return None
        pk, d = prev[1], t - prev[0]
        pair = f"{pk}>{key}"
        hist = [x for x in self.lock_checks.get(pair, []) if now - x[0] <= 600] + [(now, d, ok)]
        self.lock_checks[pair] = hist[-12:]
        cur = float(self.p.get("lock_after", {}).get(pair, 0) or 0)
        if ok:
            self.lock_ok[pair] = self.lock_ok.get(pair, 0) + 1
            if cur and self.lock_ok[pair] >= self.LOCK_LOWER_AFTER:
                self.lock_ok[pair] = 0
                self.commands.put(f"_lock {pair} {round(cur - 0.1, 2)}")   # try a little shorter again
            return None
        self.lock_ok[pair] = 0
        misses = [x for x in hist if not x[2]]
        if len(misses) >= 3 and len(misses) >= 0.5 * len(hist):
            new = min(self.LOCK_MAX, round(max(x[1] for x in misses) + 0.25, 2))
            if new > cur:
                self.commands.put(f"_lock {pair} {new}")
                self.lock_checks[pair] = []
        return pk

    def _press_result(self, ok: bool, key: str, t: float | None = None) -> None:
        now = time.monotonic()
        if t is not None:
            busy = self._lock_check(ok, key, t, now)
            self.press_hist = (self.press_hist + [(t, key, ok)])[-20:]
            if busy:   # ignored because skill `busy` had just gone off: retry soon, no cooldown change
                self.log.event("dropped_press", self.game_class, f"{key} after {busy}")
                if now - self.retry_at.get(key, -1e9) > 10:
                    self.retry_at[key] = now
                    self.engine.last_used.pop(key, None)
                return
        self.press_recent = (self.press_recent + [ok])[-20:]
        hist = [(t, o) for t, o in self.key_checks.get(key, []) if now - t <= self.MISS_WINDOW] + [(now, ok)]
        self.key_checks[key] = hist
        if ok:
            self.press_ok += 1
            self._maybe_lower_cd(key, hist, now)
            return
        misses = sum(1 for _, o in hist if not o)
        if misses >= 3 and misses >= 0.3 * len(hist) and key in self.p.get("cooldowns", {}):
            self.commands.put(f"_cdmiss {key}")
            self.key_checks[key] = []
        self.press_missed += 1
        self.log.event("missed_press", self.game_class, key)
        if now - self.retry_at.get(key, -1e9) > 10:
            self.retry_at[key] = now
            self.engine.last_used.pop(key, None)  # try that key again right away (once)
        misses = self.press_recent.count(False)
        if len(self.press_recent) >= 10 and misses >= 6 and now - self.press_warned > 300:
            self.press_warned = now
            self.say(f"{misses} of the last {len(self.press_recent)} skill presses didn't show up on the skill bar - "
                     "keys may not be reaching the game. Try 'send focus' (game in front) or 'send bgchar', "
                     "or type 'check'.")

    CD_LOWER_AFTER = 8   # presses in a row that all showed up before a raised cooldown is tried 0.5s lower

    def _maybe_lower_cd(self, key: str, hist: list, now: float) -> None:
        """A cooldown raised after missed presses goes back down a step at a time while presses keep
        landing (never below what it was before the raise); a real miss raises it again."""
        base = self.p.get("cd_base", {}).get(key)
        cur = self.p.get("cooldowns", {}).get(key)
        if base is None or cur is None:
            return
        floor = self.cd_floor.get(key)
        if floor and now - floor[1] < 900:
            return    # raised less than 15 minutes ago
        if len(hist) < self.CD_LOWER_AFTER or not all(o for _, o in hist[-self.CD_LOWER_AFTER:]):
            return
        if now - self.cd_lowered.get(key, -1e9) < 300:
            return
        self.cd_lowered[key] = now
        self.commands.put(f"_cdlower {key}")

    def warn_once(self, kind: str, every: float, sound: str, text: str, discord: bool = False) -> bool:
        """Say (and beep) a warning, at most once per `every` seconds for this kind."""
        now = time.monotonic()
        if now - self.warned.get(kind, -1e9) < every:
            return False
        self.warned[kind] = now
        self.say(text)
        if discord:
            self.alert(sound, text, kind=kind if kind in DISCORD_STYLE else None)
        else:
            self.sound(sound)
        self.log.event("warning", self.game_class, f"{kind}: {text[:120]}")
        return True

    def show(self) -> None:
        if getattr(self, "quiet", False):
            return  # a batch of changes from the window: shown once at the end
        print(describe(self.engine.name, self.p))
        note = CLASS_NOTES.get(self.p.get("class") or "")
        if note:
            print(f"  guide: {note}")
        if self.p["mode"] == "recorded" and self.p.get("recorded"):
            print("  (replaying your recording blindly - 'mode priority' uses the order above with the skill bar)")
        if any(self.p.get("rules", {}).values()) and not self.bars.active():
            print("  (HP/MP rules are off until you run 'calib hp' / 'calib mp')")

    def find(self, name: str) -> str | None:
        return next((k for k in self.profiles if k.lower() == name.lower()), None)

    def select(self, name: str) -> None:
        self.engine.select(name)
        self.bars.skills.reset()  # new class = new icons
        self.stuck.clear()
        self.stuck_resets.clear()
        self.cd_learner.reset()
        self.press_recent.clear()
        self.log.event("class", self.game_class)
        p = self.profiles.get(name, {})
        partly = p.get("skill_info") and not all(k in p["skill_info"] for k in "2345")
        if (p.get("class_name") and (not p.get("skill_info") or partly) and self.settings.get("skills_auto", True)
                and name not in self.skills_tried):
            self.skills_tried.add(name)   # once a session: a failed read isn't retried over and over
            self.commands.put("_skillsauto")

    def set_running(self, value: bool, reason: str = "") -> None:
        self.running = value
        self.dead_since = None
        self.respawning = False
        self.hud_missing_since = None
        self.press_checks.clear()
        if value:
            self.last_progress = time.monotonic()
        self.stats.set_running(value)
        self.log.event("start" if value else "pause", self.game_class, reason)
        self.say(("RUNNING" if value else "PAUSED") + (f" - {reason}" if reason else ""))

    def state_text(self, state: dict | None) -> str:
        if not self.bars.active():
            return "HP/MP not calibrated (use 'calib hp' / 'calib mp')"
        if state is None:
            return "HP/MP: can't read the game picture right now"
        parts = [f"{k.upper()} {state[k]:.0f}%" for k in ("hp", "mp") if k in state]
        if "target" in state:
            parts.append(f"target {state['thp']:.0f}%" if state["target"] else "no target")
        if "ready" in state:
            parts.append("ready: " + (" ".join(k for k, ok in state["ready"].items() if ok) or "none"))
        return " | ".join(parts)

    # -- recording / auto-tune --
    def start_recording(self, seconds: float = RECORD_SECONDS, countdown: float = 0.0) -> None:
        if self.running:
            self.set_running(False, "recording")
        self.recorder = Recorder(seconds, countdown)
        if countdown:
            self.say(f"Recording starts in {countdown:.0f}s - click into the game.")

    def stop_recording(self) -> None:
        rec, self.recorder = self.recorder, None
        if rec is None:
            return
        presses = rec.presses()
        replay = build_replay(presses)
        if not replay:
            self.say("Recording stopped: need at least 2 key presses, nothing changed.")
            return
        self.p["recorded"] = replay
        self.p["mode"] = "recorded"
        self.p["speed"] = 1.0
        self.engine.reset()
        merged = len(rec.events) - len(presses)
        self.say(f"Recorded {len(replay)} presses: {' '.join(k for k, _ in replay)}"
                 + (f"  ({merged} spammed presses merged)" if merged else ""))
        self.learned = learned_cooldowns(presses)
        if self.learned:
            print("Your timing between repeats (cooldown estimate): "
                  + " ".join(f"{k}={v:g}" for k, v in sorted(self.learned.items()))
                  + "   -> 'cd learned' + 'mode priority' to use them")
        save_profiles(self.profiles)
        self.show()
        print("Press F8 to replay it.")

    def start_autotune(self, seconds: float) -> None:
        if self.running:
            self.set_running(False, "auto-tune")
        self.autotuner = AutoTuner(seconds)
        self.say(f"Auto-tune: in {RECORD_COUNTDOWN}s, fight normally for {seconds:.0f}s using your usual skills "
                 "(click into the game). Type 'stop' to finish early.")

    def finish_autotune(self) -> None:
        tuner, self.autotuner = self.autotuner, None
        if tuner is None:
            return
        order, cds, how = tuner.result()
        if len(order) < 2:
            self.say("Auto-tune: not enough skill presses seen - nothing changed.")
            return
        self.p["rotation"] = order
        self.p["cooldowns"].update(cds)
        self.p["mode"] = "priority"
        self.engine.reset()
        save_profiles(self.profiles, quiet=True)
        self.say(f"Auto-tune done ({how}): order {' '.join(order)}"
                 + (" | cooldowns " + " ".join(f"{k}={v:g}" for k, v in sorted(cds.items())) if cds else ""))
        self.show()

    # -- calibration --
    def start_calibration(self, bar: str) -> None:
        if self.running:
            self.set_running(False, "calibrating")
        self.calibrating = {"bar": bar, "points": []}
        print(f"Calibrating {bar.upper()} bar (make sure your {bar.upper()} is FULL):")
        print(f"  1) hover the mouse over the LEFT end of the {bar.upper()} bar and press "
              f"{hotkey_label('mark', self.settings['hotkeys'])}")

    def mark_point(self) -> None:
        cal = self.calibrating
        if not cal:
            print("The mark hotkey is only used during 'calib hp' / 'calib mp'.")
            return
        pos = cursor_in_game()
        if pos is None:
            print("Game window not found.")
            return
        cal["points"].append(pos)
        if len(cal["points"]) == 1:
            print(f"  left end = {pos}. 2) now hover over the RIGHT end and press the mark hotkey again")
            return
        self.calibrating = None
        frame = capture_game()
        if frame is None:
            print("Couldn't take a picture of the game window (is it minimized?).")
            return
        print("  " + self.bars.calibrate(cal["bar"], cal["points"][0], cal["points"][1], frame))
        save_settings(self.settings)

    # -- reading the game while running --
    def track_target(self, state: dict | None) -> None:
        """Count kills, start fights (opener), and notice when there's no target."""
        if not state or "target" not in state:
            return
        now = time.monotonic()
        dt = 0.0 if self._dt_last is None else min(now - self._dt_last, 2.0)
        self._dt_last = now
        if state["target"]:
            self.dt_target += dt
        else:
            self.dt_none += dt
        self.check_downtime()
        if state["target"]:
            if self._none_started is not None:
                wait = now - self._none_started
                if 0.5 <= wait <= 300:
                    self.waits = (self.waits + [wait])[-200:]
                self._none_started = None
            thp = state["thp"]
            fresh_swap = self.last_target_hp is not None and self.last_target_hp <= 5 and thp >= 90
            if fresh_swap:
                self.count_kill()
            if not self.had_target or fresh_swap:
                self.target_change_at = now
                self.engine.new_fight()
            self.had_target = True
            self.last_target_hp = thp
            self.absent_reads = 0
            self.no_target_since = None
            self.no_target_alerted = False
            return
        self.absent_reads += 1
        if self.absent_reads == 1:
            self.target_change_at = now
        if self._none_started is None:
            self._none_started = now
        # target gone for 2 readings in a row after it was low -> it died
        if self.absent_reads == 2 and self.last_target_hp is not None and self.last_target_hp <= 30:
            self.count_kill()
        if self.absent_reads >= 2:
            self.last_target_hp = None
            self.had_target = False
        if self.no_target_since is None:
            self.no_target_since = now
        alert = self.settings["target_alert"]
        if alert and not self.no_target_alerted and now - self.no_target_since >= alert:
            self.no_target_alerted = True
            self.say(f"No target for {alert:g}s.")
            self.sound("notarget")
            self.log.event("no_target", self.game_class, f"{alert:g}s")

    STUCK_AFTER = 20.0   # a skill unused this long (and 2x its cooldown) while fighting = suspicious

    def check_stuck(self, state: dict | None, only: list[str] | None) -> None:
        """Notice a skill that never gets pressed because its icon keeps reading 'not ready'
        although its cooldown is long over. Re-learn that icon; if it keeps happening, stop
        trusting the icon for that key and use its listed cooldown instead."""
        now = time.monotonic()
        dt = 0.0 if self._stuck_last is None else min(now - self._stuck_last, 2.0)
        self._stuck_last = now
        icons = (state or {}).get("ready")
        e = self.engine
        if not icons or not state.get("target") or e.p["mode"] == "recorded":
            return
        mp = state.get("mp")
        for key in e.p["rotation"]:
            if key == "1" or key not in icons or key in e.icon_ignore:
                continue
            cd = e.p["cooldowns"].get(key, 0.0)
            since = now - e.last_used.get(key, float("-inf"))
            if icons[key] or since <= cd + 3:
                self.stuck.pop(key, None)  # reads ready, or was just used: fine
                continue
            if not ((only is None or key in only) and (mp is None or mp >= 40) and e._allowed(key, now, state)):
                continue  # rules / mana say no right now: keep the count, don't add to it
            self.stuck[key] = self.stuck.get(key, 0.0) + dt
            if self.stuck[key] < max(self.STUCK_AFTER, 2 * cd):
                continue
            self.stuck.pop(key, None)
            n = self.stuck_resets[key] = self.stuck_resets.get(key, 0) + 1
            if n >= 3:
                e.icon_ignore.add(key)
                self.say(f"Skill {key} keeps reading as 'on cooldown' on the skill bar - "
                         f"using its listed cooldown ({cd:g}s) for it from now on.")
            else:
                self.bars.skills.reset_slot(key)
                self.say(f"Skill {key} wasn't used for a while although it should be ready - "
                         f"re-learning how its icon looks.")
            self.log.event("stuck_skill", self.game_class, f"{key} #{n}")

    def count_kill(self) -> None:
        self.stats.kills += 1
        self.last_progress = time.monotonic()
        self.kill_times = (self.kill_times + [self.last_progress])[-300:]
        self.log.event("kill", self.game_class, str(self.stats.kills))
        self.sound("kill")

    def downtime_text(self) -> str:
        total = self.dt_target + self.dt_none
        if total < 60:
            return ""
        gaps = [b - a for a, b in zip(self.kill_times, self.kill_times[1:]) if b - a < 300]
        waits = self.waits[-50:]
        return (f"no target {self.dt_none / total:.0%} of the time"
                + (f" | {sum(gaps) / len(gaps):.1f}s between kills" if gaps else "")
                + (f" | about {sum(waits) / len(waits):.1f}s waiting for the next enemy" if waits else ""))

    DOWNTIME_HINT = 0.4   # no target this share of the time (10+ min in a room) -> suggest another room

    def check_downtime(self) -> None:
        total = self.dt_target + self.dt_none
        room = self.current_map or "this room"
        if total >= 600 and self.dt_none / total >= self.DOWNTIME_HINT and ("downtime", room) not in self.hinted:
            self.hinted.add(("downtime", room))
            waits = self.waits[-50:]
            text = (f"In {room} you had no target {self.dt_none / total:.0%} of the time"
                    + (f" (about {sum(waits) / len(waits):.0f}s each time)" if waits else "")
                    + " - the room may be crowded; another room number (e.g. /join " + room.split("-")[0]
                    + "-1234) could be faster.")
            self.hints.append(text)
            self.say("Hint: " + text)
            self.log.event("hint", self.game_class, text)

    def reset_downtime(self) -> None:
        """A new room: log the old room's downtime and start counting again."""
        text = self.downtime_text()
        if text:
            self.log.event("downtime", self.game_class, text)
        self.dt_target = self.dt_none = 0.0
        self.waits.clear()
        self._none_started = None

    HINT_WINDOW = 300.0   # seconds of fighting per skill-use check

    def check_usage(self, state: dict | None, only: list[str] | None) -> None:
        """Count how long each skill sat ready (or blocked by its rule) while fighting; every 5 min of
        fighting, give advice once for skills that hardly get used."""
        now = time.monotonic()
        dt = 0.0 if self._usage_last is None else min(now - self._usage_last, 2.0)
        self._usage_last = now
        e = self.engine
        if e.name != self.usage_class:
            self.usage_class = e.name
            self.usage.clear()
            self.usage_presses.clear()
            self.usage_fight = 0.0
        if not dt or not state or not state.get("target") or e.p["mode"] == "recorded":
            return
        self.usage_fight += dt
        mp = state.get("mp")
        for key in e.p["rotation"]:
            if key == "1" or (only is not None and key not in only) or not e._cooled(key, now, state):
                continue
            u = self.usage.setdefault(key, {"ready": 0.0, "blocked": 0.0, "mp": 0.0})
            if e._allowed(key, now, state):
                u["ready"] += dt
            else:
                u["blocked"] += dt
                u["mp"] += (mp or 0.0) * dt
        if self.usage_fight < self.HINT_WINDOW:
            return
        for key, kind, text in usage_hints(e.name, e.p, self.usage, self.usage_fight, self.usage_presses):
            if (e.name, key, kind) in self.hinted:
                continue
            self.hinted.add((e.name, key, kind))
            self.hints.append(text)
            self.say("Hint: " + text)
            self.log.event("hint", self.game_class, text)
        self.usage_last_window = ({k: dict(v) for k, v in self.usage.items()}, self.usage_fight,
                                  dict(self.usage_presses))
        self.usage.clear()
        self.usage_presses.clear()
        self.usage_fight = 0.0

    def usage_report(self) -> list[str]:
        if self.usage_fight >= 30:
            usage, fight, presses = self.usage, self.usage_fight, self.usage_presses
        elif self.usage_last_window:
            usage, fight, presses = self.usage_last_window
        else:
            return []
        lines = [f"[{self.engine.name}] last {fmt_time(fight)} of fighting: how often each skill sat ready"]
        for key in self.p["rotation"]:
            if key == "1":
                continue
            u = usage.get(key, {"ready": 0.0, "blocked": 0.0})
            lines.append(f"skill {key}: used {presses.get(key, 0)}x | ready but waiting {u['ready'] / fight:.0%}"
                         + (f" | blocked by rule {u['blocked'] / fight:.0%}" if u["blocked"] else ""))
        advice = usage_hints(self.engine.name, self.p, usage, fight, presses)
        lines += ["Hint: " + t for _, _, t in advice] or ["No advice - every skill gets used."]
        return lines

    def update_aoe(self) -> None:
        """Kills beyond the ones counted on the selected target (area skills, enemies you never selected):
        from the gold pop-ups (one per enemy) and the XP gains, whichever shows more."""
        for gain in self.rates.gains:
            self.xpk.add(gain)
        self.rates.gains.clear()
        # both can only miss kills (a pop-up gone between two looks; XP frozen at max), never add any:
        # use whichever shows more
        pops = self.rates.gold_pops - getattr(self, "gold0", 0)
        options = [(n, how) for n, how in ((pops if pops >= 5 else None, "gold pop-ups"),
                                           (self.xpk.kills(), f"XP: {self.xpk.per_kill()} per kill")) if n is not None]
        if not options:
            return
        est, how = max(options)
        # the XP often shows a kill a moment before the kill counter does: a gap counts only once it
        # has held for 3 looks in a row (the counter catches up within one or two)
        self.aoe_recent = (getattr(self, "aoe_recent", []) + [self.aoe_done + max(0, est - (self.stats.kills - self.aoe_kills0))])[-3:]
        extra = min(self.aoe_recent) if len(self.aoe_recent) == 3 else 0
        if extra > self.stats.aoe:
            self.log.event("aoe", self.game_class, f"+{extra - self.stats.aoe} ({how})")
            self.stats.aoe = extra

    def new_room_estimate(self) -> None:
        """Different enemies give different XP: start a new XP-per-kill estimate."""
        self.aoe_done = self.stats.aoe
        self.aoe_kills0 = self.stats.kills
        self.aoe_recent = []
        self.gold0 = self.rates.gold_pops
        self.xpk = XpKillEstimator()

    def summary_snapshot(self) -> dict:
        st = self.stats
        return {"run": st.run_time(), "kills": st.kills, "aoe": st.aoe, "deaths": st.deaths, "xp": self.rates.xp,
                "drops": {n: d.get("qty", 0) for n, d in st.drops.items()}}

    def summary_payload(self, base: dict) -> dict:
        st, now = self.stats, self.summary_snapshot()
        run = max(1.0, now["run"] - base["run"])
        kills, aoe = now["kills"] - base["kills"], now["aoe"] - base["aoe"]
        gained = sorted(((n, q - base["drops"].get(n, 0)) for n, q in now["drops"].items()
                         if q - base["drops"].get(n, 0) > 0), key=lambda kv: -kv[1])
        text = (f"\u23F1 **{fmt_time(run)}** \u00b7 \u2694\ufe0f **{kills + aoe} kills**"
                + (f" ({aoe} by AoE)" if aoe else "") + f" \u00b7 {(kills + aoe) / run * 3600:.0f}/h")
        if now["xp"] > base["xp"]:
            text += f"\n\u2728 XP +{short_num(now['xp'] - base['xp'])}"
        if gained:
            text += "\n\n\U0001F392 **Drops**\n" + "\n".join(f"\u2022 {n} **+{q}**" for n, q in gained[:10])
            if len(gained) > 10:
                text += f"\n\u2022 ... {len(gained) - 10} more"
        else:
            text += "\n\n\U0001F392 No drops."
        goals = self.settings.get("item_goals", {})
        if goals:
            rows = {r["name"]: r for r in self.items.rows(st.run_time(), st.kills, goals)}
            parts = []
            for goal, target in goals.items():
                name, have = self.items.progress(goal)
                eta = rows.get(name or "", {}).get("eta")
                parts.append(f"\u2022 {name or goal} **{have}/{target}**" + (f" \u00b7 ~{fmt_time(eta)} left" if eta else ""))
            text += "\n\n\U0001F3AF **Goals**\n" + "\n".join(parts)
        deaths = now["deaths"] - base["deaths"]
        if deaths:
            text += f"\n\n\U0001F480 Deaths: {deaths}"
        if self.downtime_text():
            text += f"\n\u23F3 {self.downtime_text()}"
        fields = [("Class", CLASS_NAMES.get(self.game_class, self.game_class)),
                  ("Room", self.current_map or ""),
                  ("Session", f"{fmt_time(st.run_time())} \u00b7 {st.kills} kills" + (f" +{st.aoe}" if st.aoe else ""))]
        return discord_payload("summary", text, fields, "")  # never pings

    def send_summary(self) -> None:
        base = self.summary_base or {"run": 0.0, "kills": 0, "aoe": 0, "deaths": 0, "xp": 0, "drops": {}}
        self.post(self.summary_payload(base))
        self.summary_base = self.summary_snapshot()

    CHECKPOINT_EVERY = 300.0

    def check_checkpoint(self, now: float | None = None) -> None:
        """Every 5 minutes write the session's totals to the log, so a session that is killed
        (not quit) still has its key presses and downtime for 'compare', 'history' and reports."""
        now = time.monotonic() if now is None else now
        if now - self.last_checkpoint >= self.CHECKPOINT_EVERY:
            self.last_checkpoint = now
            self.log.event("checkpoint", self.game_class, self.stats.summary()
                           + (f" | {self.downtime_text()}" if self.downtime_text() else ""))
            self.sample_health(now)

    HEALTH_AFTER = 3600.0   # judge growth only after an hour

    def sample_health(self, now: float) -> dict:
        """Memory of the helper and of the OCR reader, and how long OCR reads took since the last sample;
        logged, and a warning (terminal + Discord, every 2 h at most) if they keep climbing."""
        st = OCR.stats
        reads, ms = st["reads"] - self._ocr_seen[0], st["ms"] - self._ocr_seen[1]
        self._ocr_seen = (st["reads"], st["ms"])
        proc = OCR.proc
        h = {"t": now, "mem": process_memory_mb(),
             "ocr_mem": process_memory_mb(proc.pid) if proc is not None and proc.poll() is None else None,
             "ocr_ms": ms / reads if reads >= 5 else None}
        self.health = (self.health + [h])[-300:]
        self.log.event("health", self.game_class, self.health_text(h))
        self.check_health(now)
        return h

    @staticmethod
    def health_text(h: dict) -> str:
        parts = []
        if h.get("mem") is not None:
            parts.append(f"helper {h['mem']:.0f} MB")
        if h.get("ocr_mem") is not None:
            parts.append(f"OCR {h['ocr_mem']:.0f} MB")
        if h.get("ocr_ms") is not None:
            parts.append(f"OCR read ~{h['ocr_ms']:.0f} ms")
        return " \u00b7 ".join(parts) or "not measured"

    def health_problems(self, now: float) -> list[str]:
        """What grew a lot compared with the first 20 minutes (only after an hour)."""
        if len(self.health) < 6 or now - self.health[0]["t"] < self.HEALTH_AFTER - 1:
            return []
        first = [h for h in self.health if h["t"] - self.health[0]["t"] <= 1201]
        cur = self.health[-1]
        out = []
        for k, label, grow, add in (("mem", "helper memory", 2.0, 300), ("ocr_mem", "OCR reader memory", 2.0, 300),
                                    ("ocr_ms", "OCR read time", 3.0, 1000)):
            base = [h[k] for h in first if h.get(k) is not None]
            if not base or cur.get(k) is None:
                continue
            b = min(base)
            if cur[k] > max(grow * b, b + add):
                unit = "ms" if k == "ocr_ms" else "MB"
                out.append(f"{label} {b:.0f} -> {cur[k]:.0f} {unit}")
        return out

    def check_health(self, now: float) -> None:
        bad = self.health_problems(now)
        if bad:
            self.warn_once("health", 7200, "", f"The helper is slowing down after {fmt_time(round(now - self.health[0]['t']))}: "
                           + ", ".join(bad) + ". Type 'restart' (or '!aqw restart') to clear it.", discord=True)

    def cpu_percent(self) -> float | None:
        """This program's CPU use over the last few minutes, in % of one core (the text reader runs separately)."""
        now, cpu = time.monotonic(), time.process_time()
        old = next(((t, c) for t, c in self.cpu_samples if now - t >= 20), None)
        if old is None:
            return None
        return (cpu - old[1]) / (now - old[0]) * 100

    def status_lines(self, channel: str | None = None) -> list[str]:
        st, s = self.stats, self.settings
        cpu = self.cpu_percent()
        recent = self.press_recent
        lines = [
            f"**{'Running' if self.running else 'Paused'}** \u00b7 {CLASS_NAMES.get(self.game_class, self.game_class)}"
            f" \u00b7 room {self.room_full or self.current_map or '?'}"
            + (f" ({self.room_players} players)" if self.room_players and self.room_full else "")
            + f" \u00b7 run {fmt_time(st.run_time())}",
            f"Kills {st.kills}" + (f" +{st.aoe} AoE" if st.aoe else "") + f" \u00b7 deaths {st.deaths}"
            f" \u00b7 drops {sum(d.get('qty', 0) for d in st.drops.values())}",
            f"Screen reads: {len(self.looks)}/min \u00b7 CPU {cpu:.0f}% of a core" if cpu is not None
            else f"Screen reads: {len(self.looks)}/min",
            f"Skill presses seen on the skill bar: {recent.count(True)}/{len(recent)} of the last {len(recent)}"
            if recent else "Skill presses: none checked yet",
        ]
        if self.inv_space:
            lines.append(f"Bag {self.inv_space[0]}/{self.inv_space[1]} \u00b7 drop box {len(self.items.pending)} items")
        elif self.items.pending:
            lines.append(f"Drop box {len(self.items.pending)} items")
        if channel:
            lines.append(f"Chat box sends to: {channel}")
        if self.chat_recent:
            lines.append("Last chat read: " + self.chat_plain(self.chat_recent[-1])[:120])
        lines.append(f"Cooldowns: " + " ".join(f"{k}={v:g}" for k, v in sorted(self.p.get('cooldowns', {}).items()))
                     + ("" if not self.p.get("lock_after") else " \u00b7 wait after: "
                        + " ".join(f"{k} {v:g}s" for k, v in sorted(self.p["lock_after"].items()))))
        if self.health or self.reader_errors:
            lines.append("Health: " + (self.health_text(self.health[-1]) if self.health else "not measured yet")
                         + (f" \u00b7 {self.reader_errors} screen reading errors (logs/crash.txt)" if self.reader_errors else ""))
        lines.append(self.wiki_status())
        lines.append("Discord: " + {"webhook": "posting via webhook \u2713", "bot": "posting via the bot \u2713"}.get(
                         self.post_route(), "nowhere to post (no webhook or bot)")
                     + (" \u00b7 bot \u2713" if s.get("bot_token") else "")
                     + (f" \u00b7 problem: {self.bot_problem}" if self.bot_problem and "listening" not in self.bot_problem else ""))
        return lines

    CDCHECK_SECONDS = 120.0

    def cdcheck_report(self) -> list[str]:
        """Measured (press time + countdown) vs saved cooldown, per key."""
        learned = self.cd_learner.learned()
        exact = {k for k, e in self.cd_learner.est.items() if len(e) >= self.cd_learner.MIN_EST}
        out = []
        for k, saved in sorted(self.p.get("cooldowns", {}).items()):
            v = learned.get(k)
            n = len(self.cd_learner.est.get(k, []))
            if v is None:
                out.append(f"  {k}: saved {saved:g}s | not measured yet ({n} timed presses)")
                continue
            diff = v - float(saved)
            note = "ok" if abs(diff) < max(0.3, 0.1 * float(saved)) else ("saved is too SHORT" if diff > 0 else "saved is too long")
            out.append(f"  {k}: saved {saved:g}s | measured {v:g}s ({'press timing' if k in exact else 'highest countdown'},"
                       f" {n} timed presses) -> {note}")
        return out

    def check_cdcheck(self, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if self.cdcheck_until and now >= self.cdcheck_until:
            self.cdcheck_until = 0.0
            print("Cooldown check (measured on the skill bar while fighting):")
            for line in self.cdcheck_report():
                print(line)
            print("  'learncd on' saves measured values automatically; or set one: cd <key> <seconds>")

    def session_end_post(self, restarting: bool) -> None:
        """Post the session's totals to Discord (and wait a few seconds for it to go out)."""
        s, st = self.settings, self.stats
        if not self.can_post() or not s.get("discord_session_end", True) or st.run_time() < 60:
            return
        body = self.summary_payload({"run": 0.0, "kills": 0, "aoe": 0, "deaths": 0, "xp": 0, "drops": {}})
        e = body["embeds"][0]
        e["title"] = DISCORD_STYLE["restart" if restarting else "session"][0]
        e["color"] = DISCORD_STYLE["session"][1]
        presses = " \u00b7 ".join(f"{k}\u00d7{v}" for k, v in sorted(st.presses.items()))
        if presses:
            e.setdefault("fields", []).append({"name": "Key presses", "value": presses[:200], "inline": False})
        done = threading.Event()
        self.post(body, done=lambda ok, info: done.set())
        done.wait(8)

    def check_summary(self) -> None:
        s = self.settings
        mins = float(s.get("discord_summary", 0) or 0)
        if not mins or not self.can_post():
            return
        if self.summary_base is None:
            self.summary_base = self.summary_snapshot()
            return
        if self.running and self.stats.run_time() - self.summary_base["run"] >= mins * 60:
            self.send_summary()

    BOT_EVERY = 10.0   # seconds between checks of the Discord channel
    BOT_PREFIX = "!aqw"

    BOT_CONTROL = {"pause", "quit", "want", "goal"}   # change something: the paired owner only

    def bot_text(self, title: str, lines: list[str], code: bool = False) -> dict:
        text = "\n".join(lines) or "Nothing yet."
        if code:
            text = "```\n" + text[:1400] + "\n```"
        body = discord_payload("summary", text, None, "")
        body["embeds"][0]["title"] = title
        return body

    CHECK_WAIT = 15.0   # seconds '!aqw check' waits for the main loop

    def bot_reply(self, text: str, author: dict | None = None) -> tuple[dict, bytes | None] | None:
        """What '!aqw ...' answers -> (message, screenshot or None). Changing anything (start, pause,
        typing in game chat, ...) needs the paired owner."""
        words = text.strip().split()
        if not words or words[0].lower() != self.BOT_PREFIX:
            return None
        sub = words[1].lower() if len(words) > 1 else "summary"
        sub = {"shot": "screen", "resume": "start", "unpause": "start", "go": "start", "tell": "w",
               "whisper": "w", "reply": "r", "worth": "value"}.get(sub, sub)
        rest = words[2:]
        author = author or {}
        s, st = self.settings, self.stats
        owner = str(s.get("bot_owner", "") or "")
        if sub == "pair":
            if time.monotonic() > self.bot_pair_until:
                return self.bot_text("\U0001F512 Not pairing", ["Type `discordbot pair` in the helper first, "
                                                                  "then `!aqw pair` here within 5 minutes."]), None
            s["bot_owner"] = str(author.get("id", ""))
            save_settings(s)
            self.bot_pair_until = 0.0
            self.say(f"Discord bot: paired with {author.get('username', '?')} - only they can use '!aqw' now.")
            return self.bot_text("\U0001F512 Paired", [f"Only **{author.get('username', 'you')}** can use "
                                                       f"`{self.BOT_PREFIX}` now."]), None
        if owner and str(author.get("id", "")) != owner:
            return None  # somebody else: ignored
        if (sub in ("pause", "quit", "start", "say", "join", "mirror", "g", "guild", "restart",
                    "accept", "decline", "reject", "take", "w", "r", "update")
                or (sub in ("want", "goal", "watch", "ocr", "skills") and rest)) and not owner:
            return self.bot_text("\U0001F512 Owner only", ["Pair first so nobody else can control the helper: "
                                                            "type `discordbot pair` in the helper, then "
                                                            "`!aqw pair` here."]), None
        if sub in ("summary", "stats", "s"):
            body = self.summary_payload({"run": 0.0, "kills": 0, "aoe": 0, "deaths": 0, "xp": 0, "drops": {}})
            body["embeds"][0]["title"] = "\U0001F4CA Session so far" + (" (running)" if self.running else " (paused)")
            return body, None
        if sub in ("drops", "d", "loot"):
            hours = st.run_time() / 3600
            got = sorted(((n, d.get("qty", 0)) for n, d in st.drops.items() if d.get("qty", 0) > 0),
                         key=lambda kv: -kv[1])
            lines = [f"\u2022 {n} **+{q}**" + (f" \u00b7 {q / hours:.0f}/h" if hours >= 1 / 60 else "") for n, q in got[:15]]
            box = [f"\u2022 {n} \u00d7{q}" for n, q in list(self.items.pending.items())[:10]]
            text = ("\n".join(lines) or "No drops yet this session.") + (
                "\n\n\U0001F4E6 **In the drop box**\n" + "\n".join(box) if box else "")
            body = discord_payload("summary", text, [("Session", f"{fmt_time(st.run_time())} \u00b7 {st.kills} kills"
                                                      + (f" +{st.aoe}" if st.aoe else ""))], "")
            body["embeds"][0]["title"] = "\U0001F392 Drops this session"
            return body, None
        if sub == "box":
            lines = self.box_lines()
            body = self.bot_text(f"\U0001F4E6 Drop box \u00b7 {len(lines)} waiting",
                                 lines or ["Empty."])
            if lines:
                tap = self.reactions_on() and str(author.get("id", "")) == owner
                body["embeds"][0]["footer"] = {"text": ("Tap \u2705 / \u274C under each item below \u00b7 or "
                                                        if tap else "") + "!aqw accept 2 \u00b7 !aqw decline 3"}
                if tap:
                    rows = list(getattr(self, "box_rows", []))
                    self.after_reply = lambda api, r=rows: self.post_box_items(api, r)
                worth = self.value_lines(list(getattr(self, "box_rows", [])))
                if worth:
                    body["embeds"][0]["description"] += "\n\n" + worth[0]
            return body, None
        if sub == "value":
            self.box_lines()
            rows = list(getattr(self, "box_rows", []))
            return self.bot_text("\U0001F4B0 Drop box value", self.value_lines(rows, full=True)
                                 if rows else ["The drop box is empty."]), None
        if sub in ("w", "r"):
            raw = " ".join(text.strip().split()[2:])
            if sub == "r":
                line = clean_chat_text("/r " + raw) if raw.strip() else ""
                usage = "Use `!aqw r <text>` (answers the last whisper)."
            else:
                name, msg = parse_whisper(raw)
                line = clean_chat_text(whisper_line(name, msg)) if name and msg else ""
                usage = ("Use `!aqw w <name> <text>` \u00b7 a name with spaces: "
                         "`!aqw w super space alot > hi`")
            if not line:
                return self.bot_text("\U0001F7E3 Whisper", [usage]), None
            wait = 2.0 - (time.monotonic() - self.last_typed)
            if wait > 0:
                time.sleep(wait)   # the game says 'slow down' to fast chat
            problem = type_in_chat(line)
            self.last_typed = time.monotonic()
            self.log.event("discord_cmd", self.game_class, f"whisper: {line[:80]}")
            if problem:
                return self.bot_text("\u26A0 Not sent", [f"Couldn't type it: {problem}."]), None
            return self.bot_text("\U0001F7E3 Whisper sent", [f"`{line}`"]), None
        if sub == "watch":
            body = self.bot_text("\U0001F514 Chat pings", self.watch_command(rest))
            return body, None
        if sub == "where":
            if not rest:
                return self.bot_text("\U0001F5FA Where to farm", ["Use `!aqw where <item>`."]), None
            return self.bot_text("\U0001F5FA " + " ".join(rest)[:80], self.where_lines(" ".join(rest))), None
        if sub in ("week", "weekly"):
            lines = week_report(LOG_DIR, goals=self.wiki_goal_list())
            body = discord_payload("week", "\n".join(lines) or "No farming logged in the last 7 days.")
            return body, None
        if sub in ("accept", "decline", "reject", "take"):
            action = "decline" if sub in ("decline", "reject") else "accept"
            title, lines = self.drop_command(action, rest, self.box_numbered)
            self.say(f"Discord: {title.replace('**', '')}" + "".join(
                "\n  " + ln.replace("**", "").replace("`", "") for ln in lines[:10]))   # shown here too
            body = self.bot_text(("\U0001F4E6 " if not title.startswith("\u26A0") else "") + title, lines)
            return body, None
        if sub in ("quests", "quest", "q"):
            rows = self.quests.rows(st.run_time())
            lines = [f"{'\u2705' if r.get('ready') else '\u23F3'} {r.get('quest', '?')}: {r.get('item', '?')} "
                     f"{r.get('have', 0)}/{r.get('need', 0)}" for r in rows]
            return self.bot_text("\U0001F4DC Quests", lines or ["No quests read - keep the quest tracker open."]), None
        if sub in ("goals", "goal") and not rest:
            goals = s.get("item_goals", {})
            rows = {r["name"]: r for r in self.items.rows(st.run_time(), st.kills, goals)}
            lines = []
            for goal, target in goals.items():
                name, have = self.items.progress(goal)
                eta = rows.get(name or "", {}).get("eta")
                lines.append(f"{name or goal}: {have}/{target}" + (f" (~{fmt_time(eta)} left)" if eta else ""))
            return self.bot_text("\U0001F3AF Item goals", lines or ["No item goals (`!aqw goal <item> <n>`)."]), None
        if sub == "ocr":
            if rest and rest[0].lower() == "undo":
                self.commands.put("ocr undo")
                return self.bot_text("\U0001F50D Screen reading", ["Forgetting the digit shapes behind the "
                                                                    "last number fix."]), None
            return self.bot_text("\U0001F50D Screen reading", self.ocr_lines(discord=True)), None
        if sub == "skills":
            if rest and rest[0].lower() in ("read", "learn"):
                self.commands.put("skills read")
                return self.bot_text("\U0001F9E0 Skills", ["Reading each skill's info box in the game "
                                                           "(the mouse moves over the skill bar for ~5s)."]), None
            return self.bot_text(f"\U0001F9E0 Skills \u00b7 {self.engine.name}", self.skills_lines(discord=True)), None
        if sub in ("check", "doctor"):
            # run on the main loop (it reads the bars and skill bar, which the main loop also uses)
            ask = {"done": threading.Event()}
            self.check_asks.put(ask)
            self.commands.put("_checkdiscord")
            if not ask["done"].wait(self.CHECK_WAIT) or "lines" not in ask:
                return self.bot_text("\U0001FA7A Setup check", ["The helper is busy - try again in a moment."]), None
            return self.bot_text("\U0001FA7A Setup check", ask["lines"]), None
        if sub == "version":
            info = latest_release()
            newer = info is not None and version_key(info["version"]) > version_key(APP_VERSION)
            return self.bot_text("\u2139 Version", [f"You have **{APP_VERSION}**" + (" (exe)" if FROZEN else ""),
                                                     (f"**v{info['version']}** is out: `!aqw update`" if newer else
                                                      "That's the newest." if info else "Couldn't reach GitHub.")]), None
        if sub == "update":
            self.commands.put("update")
            return self.bot_text("\u2B06 Update", ["Looking for a newer version on GitHub. If there is one it is "
                                                   "downloaded, checked and installed, then the helper restarts."]), None
        if sub == "hints":
            rep_lines = self.usage_report()
            lines = ([f"**{rep_lines[0]}**"] + [f"\u2022 {ln}" for ln in rep_lines[1:]]) if rep_lines else []
            return self.bot_text("\U0001F4A1 Skill use", lines or ["No fighting time yet."]), None
        if sub in ("compare", "history"):
            days = int(rest[0]) if rest and rest[0].isdigit() else (14 if sub == "compare" else 7)
            lines = compare_discord(LOG_DIR, days) if sub == "compare" else history_discord(LOG_DIR, days)
            return self.bot_text("\U0001F4C8 " + (f"Best class per room \u00b7 {days} days" if sub == "compare"
                                                   else f"History \u00b7 last {days} days"),
                                 lines or ["No session logs yet."]), None
        if sub in ("screen", "ss", "screenshot"):
            png = self.screen_png()
            body = self.bot_text("\U0001F5BC Game screen", [self.strip_text()])
            if png:
                body["embeds"][0]["image"] = {"url": "attachment://screen.png"}
            else:
                body["embeds"][0]["description"] = "Can't see the game window (minimized or closed)."
            return body, png
        if sub == "pause":
            if not self.running:
                return self.bot_text("\u23F8 Already paused", ["`!aqw start` starts it again."]), None
            self.commands.put("pause Discord")
            self.log.event("discord_cmd", self.game_class, "pause")
            return self.bot_text("\u23F8 Paused", ["The helper stopped pressing keys. `!aqw start` starts it again."]), None
        if sub == "start":
            if self.running:
                return self.bot_text("\u25B6 Already running", [self.strip_text()]), None
            self.commands.put("start Discord")
            self.log.event("discord_cmd", self.game_class, "start")
            return self.bot_text("\u25B6 Started", [f"Pressing skills again ({self.game_class})."]), None
        if sub in ("g", "guild"):
            line = clean_chat_text(" ".join(text.strip().split()[2:]))
            if not line:
                return self.bot_text("\U0001F7E2 Guild chat", ["Use `!aqw g <text>`."]), None
            wait = 2.0 - (time.monotonic() - self.last_typed)
            if wait > 0:
                time.sleep(wait)
            problem = type_in_chat(clean_chat_text("/g " + line))
            if not problem:
                time.sleep(2.0)   # the game says 'slow down' to fast chat
                back = self.zone_chat(force=True)
                problem = f"sent to guild, but {back}" if back else None
            self.last_typed = time.monotonic()
            self.note_typed(line)
            self.log.event("discord_cmd", self.game_class, f"guild: {line[:80]}")
            if problem:
                return self.bot_text("\u26A0 Guild chat", [f"Problem: {problem}."]), None
            return self.bot_text("\U0001F7E2 Sent to guild", [f"`{line}`", "Chat is back on normal (zone)."]), None
        if sub in ("say", "join"):
            line = " ".join(text.strip().split()[2:])
            said = line
            if sub == "join":
                if not re.fullmatch(r"[A-Za-z0-9_]+(?:-\d{1,6})?", line):
                    return self.bot_text("\U0001F5FA Join", ["Use `!aqw join <room>` or `!aqw join <room>-1234`."]), None
                line = "/join " + line
            line = clean_chat_text(line)
            if not line:
                return self.bot_text("\U0001F4AC Say", ["Use `!aqw say <text>` (a /command works too)."]), None
            wait = 2.0 - (time.monotonic() - self.last_typed)
            if wait > 0:
                time.sleep(wait)   # the game says 'slow down' to fast chat
            problem = self.zone_chat() if not line.startswith("/") else None   # stuck on guild? back to normal first
            if not problem:
                problem = type_in_chat(line)
            self.last_typed = time.monotonic()
            self.log.event("discord_cmd", self.game_class, f"{sub}: {line[:80]}")
            if not problem and sub == "say" and not line.startswith("/"):
                self.note_typed(said)
            if problem:
                return self.bot_text("\u26A0 Not typed", [f"Couldn't type it: {problem}."]), None
            return self.bot_text("\U0001F4AC Typed in game", [f"`{line}`"]), None
        if sub == "status":
            return self.bot_text("\U0001FA7A Helper status", self.status_lines(chat_channel())), None
        if sub == "wiki":
            if not rest:
                return self.bot_text("\U0001F4D6 AQW Wiki", [self.wiki_status(), "`!aqw wiki <item>` \u00b7 "
                                     "`!aqw need <item>` \u00b7 `!aqw junk` \u00b7 `!aqw rates [item]` \u00b7 "
                                     "`!aqw advice off|on|discord`"]), None
            body = self.bot_text("\U0001F4D6 " + " ".join(rest)[:80], md_labels(self.wiki_lines(" ".join(rest))))
            body["embeds"][0]["color"] = DISCORD_STYLE["wiki"][1]
            return body, None
        if sub == "need":
            if not rest:
                return self.bot_text("\U0001F4D6 Need", ["Use `!aqw need <item>`, e.g. "
                                                          "`!aqw need Void Highlord (Class)`."]), None
            return self.bot_text("\U0001F4D6 Needed for " + " ".join(rest)[:60], self.need_lines(" ".join(rest))), None
        if sub == "junk":
            return self.bot_text("\U0001F4B0 Items used nowhere", self.junk_lines()), None
        if sub in ("rates", "rate"):
            days = int(rest[0]) if rest and rest[0].isdigit() else 30
            item = " ".join(rest[1:] if rest and rest[0].isdigit() else rest)
            body = self.bot_text(f"\U0001F3B2 Your drop rates \u00b7 {days} days", rates_discord(LOG_DIR, days, item)
                                 or ["No drops logged yet."])
            body["embeds"][0]["footer"] = {"text": "Measured from your own logs (the wiki has no drop rates)"}
            return body, None
        if sub == "advice":
            mode = rest[0].lower() if rest else ""
            if mode in ("off", "on", "discord"):
                if not owner:
                    return self.bot_text("\U0001F512 Owner only", ["Pair first (`discordbot pair`)."]), None
                s["drop_advice"] = mode
                save_settings(s)
            return self.bot_text("\U0001F50E Drop advice", [f"Now: **{s.get('drop_advice', 'discord')}** "
                                 "(`!aqw advice off|on|discord`)."]), None
        if sub == "chat":
            lines = [self.chat_line(m) for m in list(self.chat_recent)[-15:]]
            if not lines and self.chat_screen:
                lines = ["Nothing new since the helper started. On screen now:"] + [
                    self.chat_line(m) for m in self.chat_screen[-15:]]
            return self.bot_text("\U0001F4AC Chat read lately", lines or ["No chat read yet."]), None
        if sub == "mirror":
            mode = parse_mirror(rest)
            now_txt = mirror_text(mirror_channels(s.get("chat_mirror", "all")))
            if mode is None:
                return self.bot_text("\U0001F4AC Chat mirror", [
                    f"Now: **{now_txt}**",
                    "",
                    "`!aqw mirror all` \u00b7 `!aqw mirror off`",
                    "`!aqw mirror guild` \u00b7 `!aqw mirror local` \u00b7 `!aqw mirror whispers`",
                    "Mix them: `!aqw mirror guild whispers`"]), None
            s["chat_mirror"] = mode
            save_settings(s)
            return self.bot_text("\U0001F4AC Chat mirror", [f"Now: **{mirror_text(mirror_channels(mode))}**"]), None
        if sub == "restart":
            if os.environ.get(CHILD_ENV) != "1":
                return self.bot_text("\U0001F504 Can't restart", ["This copy was started without the supervisor - "
                                                                  "restart it at the PC."]), None
            self.log.event("discord_cmd", self.game_class, "restart")
            threading.Timer(3.0, lambda: self.commands.put("restart")).start()   # let the reply go out first
            return self.bot_text("\U0001F504 Restarting", ["Back in about 10 seconds, paused "
                                                            "(`!aqw start` to go on)."]), None
        if sub == "quit":
            self.log.event("discord_cmd", self.game_class, "quit")
            threading.Timer(3.0, lambda: self.commands.put("quit")).start()   # let the reply go out first
            return self.bot_text("\U0001F6D1 Quitting", ["The helper closes in a few seconds."]), None
        if sub == "want":
            if not rest:
                return self.bot_text("\u2B50 Wanted items", s.get("wanted", []) or ["None."]), None
            self.commands.put("want " + " ".join(rest))
            return self.bot_text("\u2B50 Wanted list", [f"`want {' '.join(rest)}` sent to the helper."]), None
        if sub == "goal":
            if len(rest) < 2 or not (rest[-1].isdigit() or rest[-1].lower() == "off"):
                return self.bot_text("\U0001F3AF Item goal", ["Use `!aqw goal <item name> <amount>` or "
                                                              "`!aqw goal <item name> off`."]), None
            self.commands.put("itemgoal " + " ".join(rest))
            return self.bot_text("\U0001F3AF Item goal", [f"`itemgoal {' '.join(rest)}` sent to the helper."]), None
        p = self.BOT_PREFIX
        body = self.bot_text("\u2139 Commands", [
            "\U0001F4CA **Info**",
            f"`{p}` summary \u00b7 `{p} drops` \u00b7 `{p} quests` \u00b7 `{p} goals`",
            f"`{p} status` \u00b7 `{p} shot` \u00b7 `{p} chat` \u00b7 `{p} hints`",
            f"`{p} compare` \u00b7 `{p} history` \u00b7 `{p} week`",
            f"`{p} check` \u2014 is everything working?",
            f"`{p} skills` \u2014 what each skill does, the order",
            f"`{p} skills read` \u2014 read them again (owner)",
            f"`{p} ocr` \u2014 how well the screen is read",
            f"`{p} ocr undo` \u2014 forget a wrong number fix (owner)",
            "",
            "\U0001F4D6 **Drops & AQW Wiki**",
            f"`{p} wiki <item>` \u2014 keep or skip?",
            f"`{p} need <item>` \u2014 merge list",
            f"`{p} junk` \u00b7 `{p} rates [item]`",
            f"`{p} where <item>` \u2014 where to farm it",
            "",
            "\U0001F4E6 **Drop box** \u00b7 owner",
            f"`{p} box` \u2014 numbered list",
            f"`{p} accept 2` \u00b7 `{p} accept all`",
            f"`{p} decline 3` \u00b7 `{p} decline all`",
            f"`{p} decline skip` \u2014 only the SKIP items",
            f"`{p} value` \u2014 what the box sells for",
            "",
            "\U0001F3AE **Control** \u00b7 owner",
            f"`{p} start` \u00b7 `{p} pause` \u00b7 `{p} restart` \u00b7 `{p} quit`",
            f"`{p} version` \u00b7 `{p} update` \u2014 newest from GitHub",
            f"`{p} want <item>` \u00b7 `{p} goal <item> <n>`",
            f"`{p} advice off|on|discord`",
            "",
            "\U0001F4AC **Game chat** \u00b7 owner",
            f"`{p} say <text>` \u00b7 `{p} g <text>` \u00b7 `{p} join <room>`",
            f"`{p} w <name> <text>` \u00b7 `{p} r <text>` \u2014 whisper / reply",
            f"`{p} watch add <word>` \u2014 ping me when chat says it",
            f"`{p} mirror all|off|guild|local|whispers`"])
        body["embeds"][0]["footer"] = {"text": "Typing and clicking bring the game to the front for a moment"}
        return body, None

    # -- drop box: accept / decline rows by clicking their tick / cross (only when you ask) --
    DROP_CLICK_GAP = 0.9    # seconds between two clicks (the game says 'slow down' to fast actions)

    def drop_rows_now(self) -> list[tuple[str, int, tuple]] | None:
        """The drop box rows on screen right now, top to bottom: [(name, qty, stage box)]."""
        frame = capture_game()
        sc = read_screen(frame) if frame is not None else None
        if sc is None:
            return None
        return [(n, q if q is not None else 0, b) for n, q, b in (sc.get("dropbox_rows") or [])]

    def drop_action(self, action: str, targets: list[str] | None, limit: int = 40
                    ) -> tuple[list[tuple[str, int]], str | None]:
        """Click the tick (accept) or cross (decline) of drop box rows. targets = item names, None = every row.
        The game comes to the front while clicking (background clicks don't reach it), then the window
        you had in front gets focus back. Returns ([(name, qty) done], problem or None)."""
        hwnd = find_game_window()
        if not hwnd:
            return [], "the game window isn't open"
        if user32.IsIconic(hwnd):
            return [], "the game is minimized"
        done: list[tuple[str, int]] = []
        problem = None
        prev = user32.GetForegroundWindow()
        old = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(old))
        todo = list(targets) if targets is not None else None
        stuck: dict[str, int] = {}
        with KEY_LOCK:
            if not _bring_forward(hwnd):
                return [], "Windows wouldn't bring the game to the front"
            try:
                for _ in range(limit):
                    rows = self.drop_rows_now()
                    if rows is None:
                        problem = "can't read the game screen"
                        break
                    if todo is None:
                        pick = rows[-1] if rows else None
                    else:
                        while todo and not any(drop_row_match(todo[0], n) for n, _, _ in rows):
                            if not any(drop_row_match(todo[0], n) for n, _ in done):
                                problem = f"'{todo[0]}' isn't in the drop box"
                            todo.pop(0)
                        pick = next((r for r in rows if todo and drop_row_match(todo[0], r[0])), None)
                    if pick is None:
                        break
                    name, qty, box = pick
                    row_y = (box[1] + box[3]) / 2 + 1
                    frame = capture_game()
                    user32.SetCursorPos(*_stage_to_screen(hwnd, frame, DROP_HOVER_X, row_y))
                    time.sleep(0.35)
                    frame = capture_game()
                    btn = find_drop_button(frame, row_y, action) if frame is not None else None
                    if btn is None:
                        problem = f"no {'tick' if action == 'accept' else 'cross'} showed up on '{name}'"
                        break
                    user32.SetCursorPos(*_stage_to_screen(hwnd, frame, *btn))
                    time.sleep(0.12)
                    _mouse_click()
                    time.sleep(self.DROP_CLICK_GAP)
                    after = self.drop_rows_now() or []
                    if any(ItemTracker._key(n) == ItemTracker._key(name) and q == qty for n, q, _ in after):
                        stuck[name] = stuck.get(name, 0) + 1
                        if stuck[name] >= 2:
                            problem = (f"'{name}' stayed in the drop box" +
                                       (" - is your bag full?" if action == "accept" else ""))
                            break
                        continue
                    done.append((name, qty))
                    self.log.event("drop_" + action, self.game_class, f"{name} x{qty}")
                    if todo is not None and todo:
                        todo.pop(0)
                        if not todo:
                            break
            finally:
                user32.SetCursorPos(old.x, old.y)
                if prev and prev != hwnd and user32.IsWindow(prev):
                    _bring_forward(prev)
        return done, problem

    def drop_command(self, action: str, words: list[str], numbered: list[str] | None = None
                     ) -> tuple[str, list[str]]:
        """'accept'/'decline' + what was typed -> (title, lines). 'all' or names, or numbers from the last box list.
        Declining everything needs 'yes' at the end (it can't be undone)."""
        text = " ".join(words).strip()
        verb = "Accept" if action == "accept" else "Decline"
        if not text:
            return f"{verb} drops", [f"Use `{action} <item>`, `{action} 2` (number from the box list) or `{action} all`."]
        if text.lower() in ("skip", "skips", "skipped", "junk") and action == "decline":
            rows = self.drop_rows_now()
            if rows is None:
                return "Nothing declined", ["\u26A0 Can't see the drop box (is the game minimized?)."]
            targets = self.skip_names([(n, q) for n, q, _ in rows])
            if not targets:
                return "Nothing declined", ["No item in the drop box is marked SKIP by the wiki."]
            done, problem = self.drop_action("decline", targets)
            lines = [f"\u274C {n} x{q}" for n, q in done] + ([f"\u26A0 {problem[0].upper() + problem[1:]}."]
                                                            if problem else [])
            return (f"Declined {len(done)} SKIP item{'s' if len(done) != 1 else ''}" if done
                    else "Nothing declined"), lines or ["Nothing happened."]
        if text.lower() in ("all", "all yes", "everything", "everything yes"):
            if action == "decline" and not text.lower().endswith("yes"):
                rows = self.drop_rows_now() or []
                self.decline_all_until = time.monotonic() + 60
                return "\u26A0 Decline everything?", (
                    [f"This throws away all {len(rows)} items in the drop box:"]
                    + [f"\u2022 {n} x{q}" for n, q, _ in rows[:15]] + ([f"\u2022 ... {len(rows) - 15} more"] if len(rows) > 15 else [])
                    + ["", "Send **decline all yes** within a minute to do it."])
            if action == "decline" and time.monotonic() > getattr(self, "decline_all_until", 0):
                return "\u26A0 Decline everything?", ["Ask with **decline all** first (it lists what would go)."]
            targets = None
        else:
            targets = []
            for part in re.split(r"\s*,\s*", text):
                if part.isdigit() and numbered:
                    i = int(part) - 1
                    if not 0 <= i < len(numbered):
                        return f"{verb} drops", [f"There's no number {part} in the last box list (1-{len(numbered)})."]
                    targets.append(numbered[i])
                elif part:
                    targets.append(part)
        done, problem = self.drop_action(action, targets)
        icon = "\u2705" if action == "accept" else "\u274C"
        lines = [f"{icon} {n} x{q}" for n, q in done]
        if problem:
            lines.append(f"\u26A0 {problem[0].upper() + problem[1:]}.")
        if not done and not problem:
            lines.append("The drop box is empty.")
        past = "Accepted" if action == "accept" else "Declined"
        title = f"{past} {len(done)} item{'s' if len(done) != 1 else ''}" if done else f"Nothing {past.lower()}"
        return title, lines

    def box_lines(self) -> list[str]:
        """The drop box as a numbered list (read now), with the wiki verdict when known."""
        rows = self.drop_rows_now()
        if rows is None:
            rows = [(n, q, None) for n, q in self.items.pending.items()]
        self.box_numbered = [n for n, _, _ in rows]
        self.box_rows = [(n, q) for n, q, _ in rows]
        out = []
        for i, (n, q, _) in enumerate(rows, 1):
            tag = self.short_advice(n)
            icon = {"keep": " \u2705", "skip": " \u274C", "maybe": " \U0001F914"}.get(tag, "")
            out.append(f"`{i}` **{n}** x{q}{icon}")
        return out

    def skip_names(self, rows: list[tuple[str, int]]) -> list[str]:
        """Drop box items the wiki marks SKIP (never a wanted item)."""
        wanted = self.settings.get("wanted", [])
        return [n for n, _ in rows if self.short_advice(n) == "skip" and not any(item_matches(w, n) for w in wanted)]

    def box_value(self, rows: list[tuple[str, int]]) -> dict:
        """Gold the drop box sells for (wiki sellback x qty, from the cache); AC items and unknown ones counted."""
        out = {"gold": 0, "ac": 0, "unknown": 0, "top": [], "kept": {}}
        for n, q in rows:
            page = self.wiki.cached(n) if self.wiki_on() else None
            if page is None and self.wiki_on():
                self.wiki.lookup(n)   # looked up in the background for next time
            if not page:
                out["unknown"] += 1
            elif page.get("sell_ac"):
                out["ac"] += 1
            elif page.get("sell_gold") is None:
                out["unknown"] += 1
            else:
                units = max(1, q)
                cap = wiki_max_stack(page)
                if cap:
                    units = min(units, cap)   # 'Brutal Battle Blades x122' in the box is still one sword
                    out["kept"][n] = units
                out["gold"] += int(page["sell_gold"]) * units
                out["top"].append((int(page["sell_gold"]) * units, n, q))
        out["top"].sort(reverse=True)
        return out

    def value_lines(self, rows: list[tuple[str, int]], full: bool = False) -> list[str]:
        if not rows or not self.wiki_on():
            return []
        v = self.box_value(rows)
        if not v["top"] and not v["ac"]:
            return ["\U0001F4B0 Value: not looked up on the wiki yet - ask again in a minute."] if full else []
        first = f"\U0001F4B0 Sells for about **{v['gold']:,} gold**"
        extra = []
        if v["ac"]:
            extra.append(f"{v['ac']} AC item{'s' if v['ac'] != 1 else ''}")
        if v["unknown"]:
            extra.append(f"{v['unknown']} not looked up")
        lines = [first + (f" ({' \u00b7 '.join(extra)})" if extra else "")]
        if full:
            lines += ["", "**Worth the most**"] + [f"\u2022 {n} x{q}: {g:,} gold" + (
                f" (only {v['kept'][n]} fits)" if v["kept"].get(n, q) < q else "") for g, n, q in v["top"][:3]]
            lines += ["", "Sellback from the AQW Wiki \u00b7 stacks may sell differently in the shop."]
        return lines

    def where_lines(self, name: str) -> list[str]:
        """Where an item comes from (AQW Wiki) and where it dropped fastest for you (your logs)."""
        out: list[str] = []
        page = self.wiki.resolve(name) if self.wiki_on() else None
        if page:
            self.wiki.save()
            out.append(f"**{page['title']}**" + (f" \u00b7 {page['type']}" if page.get("type") else ""))
            for label, key in (("Dropped by", "dropped_by"), ("Locations", "locations"), ("Reward from", "rewards")):
                vals = page.get(key) or []
                if vals:
                    out.append(f"**{label}:** " + ", ".join(vals[:8]) + (" ..." if len(vals) > 8 else ""))
            if len(out) == 1:
                out.append("The wiki lists no monster, room or quest for it (shop or merge item?).")
            if page.get("slug"):
                out.append(f"https://aqwwiki.wikidot.com/{page['slug']}")
        elif self.wiki_on():
            out.append("Not found on the AQW Wiki (or it can't be reached right now).")
        rows = item_class_rows(LOG_DIR, name, 90)
        if rows:
            out += ["", "**Fastest for you** (last 90 days)"]
            out += [f"\u2022 {r['room']} \u00b7 {r['class']}: {r['qty']:,} in {fmt_time(r['time'])} = "
                    f"**{r['per_hour']:.0f}/h**" for r in rows[:3]]
        elif out:
            out += ["", "You haven't got it in a logged session yet."]
        return out or ["Nothing known about it."]

    def watch_command(self, args: list[str]) -> list[str]:
        """watch | watch add <word> | watch remove <word> | watch off | watch name <your name>."""
        s = self.settings
        words = list(s.get("chat_watch", []))
        sub = args[0].lower() if args else ""
        word = " ".join(args[1:]).strip()
        if sub in ("add", "+") and word:
            if word.lower() not in (w.lower() for w in words):
                words.append(word)
        elif sub in ("remove", "rm", "del", "-") and word:
            words = [w for w in words if w.lower() != word.lower()]
        elif sub in ("off", "clear", "none"):
            words = []
        elif sub == "name" and word:
            s["my_name"] = word if word.lower() not in ("off", "none") else ""
        elif sub:
            return ["Use `watch add <word>` \u00b7 `watch remove <word>` \u00b7 `watch off` \u00b7 "
                    "`watch name <your character>`"]
        if sub:
            s["chat_watch"] = words
            save_settings(s)
        me = s.get("my_name") or "not read yet (it's read from the game's top left in a minute)"
        return [f"**Your name:** {me}",
                "**Words:** " + (", ".join(words) if words else "none"),
                "A chat line with your name or a word pings you on Discord, even with the mirror off."]

    def note_typed(self, text: str) -> None:
        """Something you typed from Discord: when it shows up in chat, the name in front of it is yours."""
        key = re.sub(r"[^a-z0-9]", "", (text or "").lower())
        if len(key) >= 3:
            self.typed_lines = [e for e in getattr(self, "typed_lines", []) if time.monotonic() - e[0] < 90]
            self.typed_lines.append((time.monotonic(), key))

    def learn_my_name(self, m: dict) -> None:
        typed = getattr(self, "typed_lines", [])
        if not typed or m.get("via") or m["chan"] not in ("zone", "guild"):
            return
        key = re.sub(r"[^a-z0-9]", "", m["text"].lower())
        now = time.monotonic()
        if any(now - t < 90 and k == key for t, k in typed):
            self.typed_lines = []
            if m["who"] and m["who"] != self.settings.get("my_name"):
                self.settings["my_name"] = m["who"]
                save_settings(self.settings)
                self.say(f"Your character name is {m['who']} - chat lines with it ping you on Discord.")

    def check_name(self, frame: Frame | None = None) -> None:
        """Learn your character's name from the top left of the game (only while none is set): the
        same name has to be read twice in a row."""
        if self.settings.get("my_name"):
            return
        name = read_name_text(frame)
        if not name:
            return
        if name.lower() != self.name_try.lower():
            self.name_try = name
            return
        self.settings["my_name"] = name
        save_settings(self.settings)
        self.say(f"Your character name is {name} (read from the game) - chat lines with it ping you on Discord.")

    def chat_hit(self, m: dict) -> str:
        """The watched word (or your name) a chat line says, '' if none. Your own lines never count.
        '_' and spaces count the same ('NOVA_SEVEN' / 'nova seven': OCR reads '_' as a space)."""
        s = self.settings

        def norm(t: str) -> str:
            return " ".join(t.lower().replace("_", " ").split())
        me = str(s.get("my_name", "") or "")
        if me and norm(m["who"]) == norm(me):
            return ""
        low = norm(m["text"])
        for w in ([me] if me else []) + list(s.get("chat_watch", [])):
            if w and re.search(r"(?<![a-z0-9])" + re.escape(norm(w)) + r"(?![a-z0-9])", low):
                return w
        return ""

    SCHEDULE_EVERY = 30.0

    def check_schedule(self, utc_now: float | None = None) -> None:
        """Daily reset reminder and the Sunday weekly report (each sent once)."""
        mono = time.monotonic()
        if utc_now is None and mono < getattr(self, "schedule_next", 0.0):
            return
        self.schedule_next = mono + self.SCHEDULE_EVERY
        s = self.settings
        if not self.can_post():
            return
        ts = time.time() if utc_now is None else utc_now
        day, left = server_clock(ts)
        mins = float(s.get("reset_reminder") or 0)
        if mins > 0 and left <= mins * 60 and s.get("reset_reminded") != day:
            s["reset_reminded"] = day
            save_settings(s)
            self.post(discord_payload("reset", f"Daily quests reset in **{max(1, round(left / 60))} min** "
                                      "(midnight server time).\nDo your dailies before then!"))
        lt = time.localtime(ts)
        if lt.tm_wday == 6 and lt.tm_hour >= 20:
            wid = time.strftime("%G-W%V", lt)
        elif lt.tm_wday == 0:
            wid = time.strftime("%G-W%V", time.localtime(ts - 86400))   # missed Sunday evening
        else:
            wid = ""
        if wid and s.get("weekly_report", True) and s.get("weekly_sent") != wid:
            s["weekly_sent"] = wid
            save_settings(s)
            lines = week_report(LOG_DIR, ts, self.wiki_goal_list())
            if lines:
                self.post(discord_payload("week", "\n".join(lines)))

    # -- AQW Wiki: drop advice, goal trees, junk --
    def wiki_on(self) -> bool:
        return self.wiki is not None and bool(self.settings.get("wiki", True))

    def endgame_words(self) -> list[str]:
        words = self.settings.get("wiki_endgame")
        return list(aqw_wiki.DEFAULT_ENDGAME) if words is None else list(words)

    def wiki_goal_list(self) -> list[str]:
        s = self.settings
        return list(dict.fromkeys(list(s.get("wiki_goals", [])) + list(s.get("item_goals", {}))))

    def wiki_advice(self, name: str, page: dict | None) -> dict:
        goals = self.wiki.goal_items(self.wiki_goal_list()) if self.wiki else set()
        return aqw_wiki.advise(page, goals, self.settings.get("wanted", []), self.endgame_words(), name)

    def short_advice(self, name: str) -> str:
        """'KEEP' / 'SKIP' / ... from the cache only (for item rows); '' when not looked up."""
        if not self.wiki_on():
            return ""
        page = self.wiki.cached(name)
        if page is None:
            return ""
        a = self.wiki_advice(name, page)
        return "" if a["level"] == "unknown" else a["verdict"].lower()

    def owned_before(self, name: str) -> bool:
        """You already have this item (inventory / bank read before, or received in an earlier session)."""
        e = self.items.db.get(self.items.canon(name))
        if not e:
            return False
        gained = max(self.items.session.get(name, {}).get("got", 0), 0)
        if e.get("inv") is not None or e.get("bank") is not None:
            return (e.get("inv") or 0) + (e.get("bank") or 0) - gained > 0
        return e.get("lifetime", 0) - gained > 0

    ADVICE_ICONS = {"KEEP": "\u2705", "SKIP": "\u274C", "MAYBE": "\U0001F914", "?": "\u2754"}
    ADVICE_EVERY = 10.0

    def check_drop_advice(self, new_drops: list[tuple[str, str]], now: float | None = None) -> None:
        """New items (ones you don't have yet) -> a keep / skip hint from the AQW Wiki."""
        s = self.settings
        now = time.monotonic() if now is None else now
        mode = str(s.get("drop_advice", "discord")).lower()
        if not self.wiki_on() or mode == "off":
            return
        for name, where in new_drops:
            if (name in self.advised or name.endswith(("...", "\u2026"))
                    or len(ItemTracker._key(name)) < 4):
                continue
            self.advised.add(name)
            if self.owned_before(name):
                continue   # you have it already: no advice needed
            page = self.wiki.lookup(name, self.items.session.get(name, {}).get("kind", ""))
            if page is None:
                self.advice_wait[aqw_wiki.clean_name(name)] = where
            else:
                self.give_advice(name, page, where)
        while True:
            try:
                n = self.advice_ready.get_nowait()
            except queue.Empty:
                break
            where = self.advice_wait.pop(n, None)
            if where is not None:
                page = self.wiki.cached(n)
                if page is not None:
                    self.give_advice(n, page, where)
        if self.advice_out and now - self.advice_sent_at >= self.ADVICE_EVERY and self.can_post():
            body = discord_payload("advice", "\n\n".join(self.advice_out[:10]), None, "")
            body["embeds"][0]["footer"] = {"text": "From the AQW Wiki \u00b7 !aqw box, then !aqw accept 2 / decline 3"}
            self.post(body)
            self.advice_out.clear()
            self.advice_sent_at = now

    def give_advice(self, name: str, page: dict, where: str) -> None:
        a = self.wiki_advice(name, page)
        if where == "box" and a["verdict"] == "KEEP":
            tail = " - accept it in the drop box"
        elif where == "box" and a["verdict"] == "SKIP":
            tail = " - you can decline it in the drop box"
        else:
            tail = ""
        self.say(f"[drop check] {aqw_wiki.advice_text(name, a)}{tail}")
        self.log.event("advice", self.game_class, f"{name}: {a['verdict']} - {a['why']}"[:200])
        if (where == "box" and str(self.settings.get("drop_advice", "discord")).lower() == "discord"
                and self.reactions_on() and self.wiki.should_post(name)):
            url = page.get("url") if page and not page.get("missing") else ""
            safe = re.sub(r"([*_`~|>\\])", r"\\\1", name)
            self.queue_advice_react(name, f"{self.ADVICE_ICONS.get(a['verdict'], '')} **{safe}** \u2014 **{a['verdict']}**"
                                          + (f" \u00b7 [wiki](<{url}>)" if url else "")
                                          + f"\n\u2514 {a['why']}\n\u2514 tap \u2705 accept \u00b7 \u274C decline")
        elif str(self.settings.get("drop_advice", "discord")).lower() == "discord" and self.wiki.should_post(name):
            url = page.get("url") if page and not page.get("missing") else ""
            safe = re.sub(r"([*_`~|>\\])", r"\\\1", name)
            self.advice_out.append(f"{self.ADVICE_ICONS.get(a['verdict'], '')} **{safe}** \u2014 **{a['verdict']}**"
                                   + (f" \u00b7 [wiki](<{url}>)" if url else "")
                                   + f"\n\u2514 {a['why']}" + (f"\n\u2514 {tail.strip(' -')}" if tail else ""))

    def wiki_lines(self, name: str) -> list[str]:
        """Everything about one item (blocks while the wiki page is fetched)."""
        if self.wiki is None:
            return ["aqw_wiki.py is missing next to the script."]
        page = self.wiki.resolve(name)
        if page is None:
            return ["Can't reach the AQW Wiki right now - try again later."]
        self.wiki.save()
        lines = self.wiki.summary(page)
        a = self.wiki_advice(name, page)
        held = self.items.held(name)
        lines.insert(1, f"Advice: {a['verdict']} - {a['why']}" + (f" (you have {held})" if held is not None else ""))
        rates = rate_rows(LOG_DIR, 30, name)
        if rates:
            r = rates[0]
            lines.append(f"Your drop rate: {r['qty']} in {r['room']} = {r['per100']:.1f} per 100 kills, "
                         f"{r['per_hour']:.0f}/h (last 30 days)")
        return lines

    def need_lines(self, goal: str) -> list[str]:
        """What a goal item merges from (AQW Wiki), with what you have."""
        if self.wiki is None:
            return ["aqw_wiki.py is missing next to the script."]
        t = self.wiki.tree(goal)
        self.wiki.save()
        if not t.get("found"):
            return [f"No AQW Wiki page found for '{goal}' (try the exact name, e.g. 'Void Highlord (Class)')."]
        if not t["lines"]:
            return [f"{t['title']}: no merge list on its wiki page (quest / shop item?)."]
        out = [f"{t['title']} - merge materials (deeper lines = what those merge from; "
               "many also come from quests):"]
        for d, name, qty in t["lines"][:30]:
            have = self.items.held(name)
            mark = "" if have is None else (" \u2713" if have >= qty else f" (have {have})")
            out.append("  " * (d - 1) + f"- {name} x{qty:,}{mark}")
        if len(t["lines"]) > 30:
            out.append(f"... {len(t['lines']) - 30} more")
        return out

    def junk_lines(self) -> list[str]:
        """Items you hold that the wiki says are used nowhere (sell them yourself if you like)."""
        if not self.wiki_on():
            return ["Wiki look-ups are off (wiki on)."]
        junk, unknown = [], 0
        for name, e in self.items.db.items():
            held = (e.get("inv") or 0) + (e.get("bank") or 0)
            if held <= 0:
                continue
            page = self.wiki.lookup(name)
            if page is None:
                unknown += 1
                continue
            a = self.wiki_advice(name, page)
            if a["level"] == "skip":
                junk.append(f"{name} x{held}" + (f" - sells for {page['sell_gold']:,} gold" if page.get("sell_gold")
                                                  else " - " + a["why"]))
        lines = (["Held items with no merge / quest use on the wiki (your call to sell):"] + junk[:25]
                 if junk else ["Nothing useless found among the items looked up so far."])
        if unknown:
            lines.append(f"Looking up {unknown} more items in the background - ask again in a few minutes.")
        return lines

    def wiki_status(self) -> str:
        if self.wiki is None:
            return "Wiki: aqw_wiki.py missing"
        s = self.settings
        return (f"Wiki: {'on' if s.get('wiki', True) else 'off'} \u00b7 {len(self.wiki.pages)} pages cached"
                f" \u00b7 drop advice: {s.get('drop_advice', 'discord')}"
                + (f" \u00b7 goals: {', '.join(self.wiki_goal_list())}" if self.wiki_goal_list() else "")
                + (f" \u00b7 {self.wiki.errors} fetch errors" if self.wiki.errors else ""))

    def zone_chat(self, force: bool = False) -> str | None:
        """Make the chat box send to normal (zone) chat: '/say ' switches it; the box label is
        read back ('Chat' = normal). None when done, else why not."""
        chan = chat_channel()
        if chan == "zone" or (chan == "" and not force):
            return None
        for _ in range(2):
            problem = type_in_chat("/say", keep_end=True)
            if problem:
                return f"couldn't switch chat back to normal: {problem}"
            time.sleep(0.6)
            chan = chat_channel()
            if chan in ("zone", ""):
                return None
            time.sleep(2.0)
        return f"chat stayed on {chan} - type /say and a space in the game to switch back"

    def bot_problem_once(self, text: str) -> None:
        if text != self.bot_problem:
            self.bot_problem = text
            self.say("Discord bot: " + text)

    def bot_check(self, api=None) -> None:
        """One look at the channel: answer new '!aqw' messages through the webhook."""
        api = api or discord_api
        s = self.settings
        token, channel = s.get("bot_token", ""), str(s.get("bot_channel", ""))
        if not token or not channel:
            return
        if self.bot_after is None:  # start from the newest message: old ones aren't answered
            status, data, _ = api("GET", f"/channels/{channel}/messages?limit=1", token)
            if status != 200:
                self.bot_error(status, data)
                return
            self.bot_after = data[0]["id"] if data else "0"
            self.bot_problem_once("listening for '!aqw' in the channel.")
            return
        status, data, headers = api("GET", f"/channels/{channel}/messages?after={self.bot_after}&limit=20", token)
        if status != 200:
            self.bot_error(status, data, headers)
            return
        for msg in sorted(data or [], key=lambda m: int(m["id"])):
            self.bot_after = msg["id"]
            author = msg.get("author") or {}
            if author.get("bot") or msg.get("webhook_id"):
                continue  # our own replies and other bots
            content = msg.get("content") or ""
            if not content and msg.get("type", 0) == 0 and not msg.get("attachments"):
                self.bot_problem_once("messages arrive without text - turn on 'Message Content Intent' for the bot "
                                      "(Developer Portal > your app > Bot).")
            reply = self.bot_reply(content, author)
            if reply is None:
                continue
            body, png = reply
            after, self.after_reply = self.after_reply, None
            if after is not None and png is None:
                self.bot_send(api, body, reply_to=msg.get("id"))   # the answer first, then its item messages
                after(api)
            else:
                self.post(body, png, reply_to=msg.get("id"))
        self.check_reactions(api)

    # -- Discord reactions: tap \u2705 / \u274C under a drop box item --
    REACT_OK, REACT_NO, REACT_ALL_NO = "\u2705", "\u274C", "\U0001F5D1\ufe0f"
    REACT_SKIP = "\U0001F9F9"   # broom: decline only the items the wiki marks SKIP
    REACT_ITEMS = 10          # most item messages one '!aqw box' posts
    REACT_LIFE = 1800.0       # an untouched item message is removed after this long
    REACT_DONE_LIFE = 90.0    # a handled item message is removed this long after

    def react_file(self) -> Path:
        return HERE / "discord_reacts.json"

    def load_react_ids(self) -> list[str]:
        try:
            return [str(i) for i in json.loads(self.react_file().read_text(encoding="utf-8"))]
        except (OSError, ValueError, TypeError):
            return []

    def save_react_ids(self) -> None:
        try:
            self.react_file().write_text(json.dumps(list(self.react_msgs)), encoding="utf-8")
        except OSError:
            pass

    def bot_call(self, api, method: str, path: str, body: dict | None = None):
        """One Discord call as the bot, waiting and trying once more if Discord says 'too fast'."""
        token = self.settings.get("bot_token", "")
        for attempt in range(3):
            status, data, headers = api(method, path, token, body)
            if status != 429:
                return status, data
            try:
                time.sleep(min(5.0, float((data or {}).get("retry_after", 1)) + 0.1))
            except (TypeError, ValueError, AttributeError):
                time.sleep(1.0)
        return status, data

    def bot_send(self, api, payload: dict, reply_to: str | None = None) -> str | None:
        """Post a message as the bot right now; returns its id."""
        channel = str(self.settings.get("bot_channel", ""))
        body = {k: v for k, v in payload.items() if k != "username"}
        if reply_to:
            body["message_reference"] = {"message_id": str(reply_to), "fail_if_not_exists": False}
        status, data = self.bot_call(api, "POST", f"/channels/{channel}/messages", body)
        if status == 403:
            self.bot_problem_once("can't post in the channel - the bot needs Send Messages and Embed Links.")
        return str(data["id"]) if status in (200, 201) and isinstance(data, dict) and data.get("id") else None

    def bot_react(self, api, msg_id: str, emoji: str) -> bool:
        import urllib.parse
        channel = str(self.settings.get("bot_channel", ""))
        status, _ = self.bot_call(api, "PUT", f"/channels/{channel}/messages/{msg_id}/reactions/"
                                  f"{urllib.parse.quote(emoji)}/@me")
        if status == 403:
            self.bot_problem_once("can't add reactions - give the bot 'Add Reactions' (you can still add "
                                  "\u2705 / \u274C yourself under the item messages).")
        time.sleep(0.3)   # Discord allows only a few reactions per second
        return status in (200, 204)

    def bot_edit(self, api, msg_id: str, text: str) -> None:
        channel = str(self.settings.get("bot_channel", ""))
        self.bot_call(api, "PATCH", f"/channels/{channel}/messages/{msg_id}", {"content": text, "embeds": []})

    def bot_delete(self, api, msg_id: str) -> None:
        channel = str(self.settings.get("bot_channel", ""))
        self.bot_call(api, "DELETE", f"/channels/{channel}/messages/{msg_id}")

    def reactions_on(self) -> bool:
        s = self.settings
        return bool(s.get("drop_reactions", True) and s.get("bot_token") and s.get("bot_channel")
                    and s.get("bot_owner"))

    @staticmethod
    def item_line(name: str, qty: int, tag: str = "") -> str:
        safe = re.sub(r"([*_`~|>\\])", r"\\\1", name)
        icon = {"keep": " \u00b7 \u2705 keep", "skip": " \u00b7 \u274C skip", "maybe": " \u00b7 \U0001F914 maybe"}.get(tag, "")
        return f"\U0001F4E6 **{safe}** \u00d7{qty}{icon}"

    def post_box_items(self, api, rows: list[tuple[str, int]]) -> None:
        """One small message per drop box item with \u2705 / \u274C under it, then one for 'all'."""
        with self.react_lock:
            old = [i for i, m in self.react_msgs.items() if m["kind"] in ("item", "all")]
        for i in old:                       # an older box list: gone
            self.bot_delete(api, i)
            with self.react_lock:
                self.react_msgs.pop(i, None)
        now = time.monotonic()
        for name, qty in rows[:self.REACT_ITEMS]:
            mid = self.bot_send(api, {"content": self.item_line(name, qty, self.short_advice(name)),
                                      "allowed_mentions": {"parse": []}})
            if not mid:
                continue
            with self.react_lock:
                self.react_msgs[mid] = {"kind": "item", "name": name, "qty": qty, "t": now, "seen": {}}
            self.bot_react(api, mid, self.REACT_OK)
            self.bot_react(api, mid, self.REACT_NO)
        skips = self.skip_names(rows)
        if len(rows) > 1 or skips:
            more = f" ({len(rows) - self.REACT_ITEMS} more not shown)" if len(rows) > self.REACT_ITEMS else ""
            broom = (f"\n{self.REACT_SKIP} decline the **{len(skips)} SKIP** item{'s' if len(skips) != 1 else ''}"
                     if skips else "")
            mid = self.bot_send(api, {"content": f"**All {len(rows)} items**{more}: \u2705 accept all \u00b7 "
                                                 f"\U0001F5D1\ufe0f decline all (asks first){broom}",
                                      "allowed_mentions": {"parse": []}})
            if mid:
                with self.react_lock:
                    self.react_msgs[mid] = {"kind": "all", "t": now, "seen": {}, "confirm": 0.0, "skip": skips}
                self.bot_react(api, mid, self.REACT_OK)
                self.bot_react(api, mid, self.REACT_ALL_NO)
                if skips:
                    self.bot_react(api, mid, self.REACT_SKIP)
        self.save_react_ids()

    def queue_advice_react(self, name: str, text: str) -> None:
        """A new drop's advice as its own message with \u2705 / \u274C (posted by the bot thread)."""
        with self.react_lock:
            self.react_queue.append({"name": name, "text": text})
        self.bot_wake.set()

    def owner_reacted(self, api, msg_id: str, emoji: str) -> bool:
        import urllib.parse
        channel = str(self.settings.get("bot_channel", ""))
        status, users = self.bot_call(api, "GET", f"/channels/{channel}/messages/{msg_id}/reactions/"
                                      f"{urllib.parse.quote(emoji)}?limit=25")
        owner = str(self.settings.get("bot_owner", ""))
        return status == 200 and any(str(u.get("id")) == owner for u in users or [])

    def check_reactions(self, api) -> None:
        """Post queued advice messages, act on the owner's taps, tidy up old item messages."""
        now = time.monotonic()
        channel = str(self.settings.get("bot_channel", ""))
        for mid in self.react_old:          # left by an earlier run of the helper
            self.bot_delete(api, mid)
        if self.react_old:
            self.react_old = []
            self.save_react_ids()
        with self.react_lock:
            queue_, self.react_queue = self.react_queue, []
        for q in queue_:
            if not self.reactions_on():
                break
            mid = self.bot_send(api, {"content": q["text"], "allowed_mentions": {"parse": []}})
            if mid:
                with self.react_lock:
                    self.react_msgs[mid] = {"kind": "item", "name": q["name"], "qty": 0, "t": now, "seen": {}}
                self.bot_react(api, mid, self.REACT_OK)
                self.bot_react(api, mid, self.REACT_NO)
                self.save_react_ids()
        with self.react_lock:
            msgs = dict(self.react_msgs)
        if not msgs:
            return
        for mid, m in msgs.items():         # handled or old: remove
            if (m.get("done_at") and now - m["done_at"] >= self.REACT_DONE_LIFE) or now - m["t"] >= self.REACT_LIFE:
                self.bot_delete(api, mid)
                with self.react_lock:
                    self.react_msgs.pop(mid, None)
                self.save_react_ids()
        with self.react_lock:
            open_ = {i: m for i, m in self.react_msgs.items() if not m.get("done_at")}
        if not open_ or not self.reactions_on():
            return
        status, data = self.bot_call(api, "GET", f"/channels/{channel}/messages?limit=100")
        if status != 200:
            return
        found = {str(d.get("id")): d for d in data or []}
        for mid, m in open_.items():
            d = found.get(mid)
            if d is None:
                status, d = self.bot_call(api, "GET", f"/channels/{channel}/messages/{mid}")
                if status == 404:
                    with self.react_lock:
                        self.react_msgs.pop(mid, None)
                    self.save_react_ids()
                    continue
                if status != 200:
                    continue
            for r in (d or {}).get("reactions") or []:
                emoji = (r.get("emoji") or {}).get("name", "")
                others = int(r.get("count", 0)) - (1 if r.get("me") else 0)
                if others <= 0:
                    m["seen"][emoji] = 0      # taken off: tapping again counts
                    continue
                if others == m["seen"].get(emoji):
                    continue
                m["seen"][emoji] = others
                if not self.owner_reacted(api, mid, emoji):
                    continue
                self.on_reaction(api, mid, m, emoji)
                break

    def on_reaction(self, api, mid: str, m: dict, emoji: str) -> None:
        """The owner tapped a reaction on an item / 'all' message."""
        ok, no, trash = self.REACT_OK, self.REACT_NO, self.REACT_ALL_NO
        base = emoji.replace("\ufe0f", "")
        if m["kind"] == "item" and base in (ok, no):
            action = "accept" if base == ok else "decline"
            done, problem = self.drop_action(action, [m["name"]])
            self.react_said(action, done, problem)
            if done:
                n, q = done[0]
                self.bot_edit(api, mid, f"{ok if action == 'accept' else no} {'Accepted' if action == 'accept' else 'Declined'}"
                                        f" **{n}** \u00d7{q}")
            else:
                self.bot_edit(api, mid, f"\u26A0 **{m['name']}**: {problem or 'nothing happened'}")
            self.log.event("discord_react", self.game_class, f"{action} {m['name']}")
            m["done_at"] = time.monotonic()
        elif m["kind"] == "all" and base == ok:
            done, problem = self.drop_action("accept", None)
            self.react_said("accept all", done, problem)
            self.bot_edit(api, mid, f"{ok} Accepted {len(done)} items" + (f" \u00b7 \u26A0 {problem}" if problem else ""))
            self.finish_items(api, "accepted")
            m["done_at"] = time.monotonic()
        elif m["kind"] == "all" and base == self.REACT_SKIP and m.get("skip"):
            done, problem = self.drop_action("decline", list(m["skip"]))
            self.react_said("decline skip", done, problem)
            self.bot_edit(api, mid, f"{self.REACT_SKIP} Declined {len(done)} SKIP item{'s' if len(done) != 1 else ''}"
                                    + (": " + ", ".join(f"{n} \u00d7{q}" for n, q in done[:8]) if done else "")
                                    + (f" \u00b7 \u26A0 {problem}" if problem else ""))
            gone = {n for n, _ in done}
            with self.react_lock:
                items = [(i, x) for i, x in self.react_msgs.items()
                         if x["kind"] == "item" and not x.get("done_at") and x["name"] in gone]
            for i, x in items:
                self.bot_edit(api, i, f"~~{self.item_line(x['name'], x['qty'])}~~ declined (SKIP)")
                x["done_at"] = time.monotonic()
            m["skip"] = []
            self.log.event("discord_react", self.game_class, f"decline skip {len(done)}")
        elif m["kind"] == "all" and base == trash.replace("\ufe0f", ""):
            m["confirm"] = time.monotonic() + 60
            self.bot_edit(api, mid, f"\u26A0 **Decline everything?** It can't be undone. Tap {no} within a minute to do it.")
            self.bot_react(api, mid, no)
        elif m["kind"] == "all" and base == no:
            if time.monotonic() > m.get("confirm", 0):
                self.bot_edit(api, mid, f"Too late - tap {trash} again (take it off first) to decline everything.")
                return
            done, problem = self.drop_action("decline", None)
            self.react_said("decline all", done, problem)
            self.bot_edit(api, mid, f"{no} Declined {len(done)} items" + (f" \u00b7 \u26A0 {problem}" if problem else ""))
            self.finish_items(api, "declined")
            m["done_at"] = time.monotonic()
        with self.react_lock:
            if mid in self.react_msgs:
                self.react_msgs[mid] = m

    def react_said(self, what: str, done: list, problem: str | None) -> None:
        """A line in the terminal for a Discord tap, like a typed command gets."""
        items = ", ".join(f"{n} x{q}" for n, q in done[:8]) or "nothing"
        self.say(f"Discord tap ({what}): {items}" + (f" - {problem}" if problem else ""))

    def finish_items(self, api, word: str) -> None:
        """After accept / decline all: the item messages are done too."""
        now = time.monotonic()
        with self.react_lock:
            items = [(i, m) for i, m in self.react_msgs.items() if m["kind"] == "item" and not m.get("done_at")]
        for i, m in items:
            self.bot_edit(api, i, f"~~{self.item_line(m['name'], m['qty'])}~~ {word}")
            m["done_at"] = now

    def bot_error(self, status: int, data, headers: dict | None = None) -> None:
        if status == 401:
            self.bot_problem_once("the token was refused - copy it again (Developer Portal > Bot > Reset Token).")
        elif status == 403:
            self.bot_problem_once("no access to that channel - invite the bot to your server and let it see "
                                  "the channel (View Channel + Read Message History).")
        elif status == 404:
            self.bot_problem_once("channel not found - check the channel ID (right-click the channel > Copy Channel ID).")
        elif status == 429:
            try:
                time.sleep(min(30.0, float((data or {}).get("retry_after", 5))))
            except (TypeError, ValueError, AttributeError):
                time.sleep(5)
        elif status == 0:
            pass  # no internet for a moment: try again next time
        else:
            self.bot_problem_once(f"Discord answered {status}.")

    def bot_loop(self) -> None:
        """Background: check the Discord channel every 10s while a bot token and channel are set."""
        while not self.quit:
            try:
                self.bot_check()
            except Exception as err:  # never let Discord trouble stop the helper
                self.bot_problem_once(f"error {err!r}")
            self.bot_wake.wait(self.BOT_EVERY)
            self.bot_wake.clear()

    HUD_MISSING = 60.0   # seconds without your HP bar while running -> pause (disconnected / loading screen)

    def check_alarms(self, state: dict | None) -> bool:
        """Pause + alert when the game can't be seen for a while, or nothing happens for too long."""
        now = time.monotonic()
        s = self.settings
        if self.bars.active() and (state is None or state.get("hp") is None):
            if self.hud_missing_since is None:
                self.hud_missing_since = now
            elif now - self.hud_missing_since >= self.HUD_MISSING:
                self.hud_missing_since = None
                self.alert("disconnect", "Can't see your HP bar for a minute (disconnected, loading screen or "
                                         "the game is hidden/minimized) - paused.")
                self.set_running(False, "can't see your HP bar for 60s")
                return True
        else:
            self.hud_missing_since = None
        minutes = float(s.get("noprogress") or 0)
        if minutes and not self.respawning and now - self.last_progress >= minutes * 60:
            self.alert("disconnect", f"No kills or drops for {minutes:g} minutes - paused "
                                     "(stuck, lagged out or in the wrong room?).")
            self.set_running(False, f"no kills or drops for {minutes:g} min")
            return True
        return False

    def check_limits(self) -> bool:
        """Timer / kill goal reached -> pause. Returns True if it paused."""
        if self.stop_at is not None and time.monotonic() >= self.stop_at:
            self.stop_at = None
            self.alert("goal", "timer finished - paused")
            self.set_running(False, "timer finished")
            return True
        if self.kill_goal is not None and self.stats.kills >= self.kill_goal:
            self.kill_goal = None
            self.alert("goal", f"kill goal reached ({self.stats.kills} kills) - paused")
            self.set_running(False, f"kill goal reached ({self.stats.kills} kills)")
            return True
        return False

    def safety(self, state: dict | None) -> bool:
        """Handle death / low HP / potions. Returns True if it acted (skip the normal skill press)."""
        hp = state.get("hp") if state else None
        mp = state.get("mp") if state else None
        now = time.monotonic()
        s = self.settings
        if hp is not None:
            if hp <= 1:
                if self.respawning:
                    self.wait(0.5)  # dead: press nothing until you're back
                    return True
                if self.dead_since is None:
                    self.dead_since = now
                elif now - self.dead_since >= 2:
                    self.stats.deaths += 1
                    where = self.current_map or "?"
                    self.map_deaths[where] = self.map_deaths.get(where, 0) + 1
                    self.log.event("death", self.game_class, f"{self.stats.deaths} map={where}")
                    if s.get("on_death", "wait") == "pause":
                        self.alert("death", "HP reads 0% - looks like you died. Paused.")
                        self.set_running(False, "HP reads 0% - looks like you died")
                    else:
                        self.respawning = True
                        self.alert("death", "You died - waiting until you're back alive, then pressing again.")
                        self.say("Died - pressing nothing until you're back alive (walk back to the fight).")
                    return True
                self.wait(0.2)
                return True
            if self.respawning:
                if hp < 50:
                    self.wait(0.5)
                    return True
                self.respawning = False
                self.dead_since = None
                self.last_progress = now
                self.say(f"Back alive (HP {hp:.0f}%) - pressing skills again.")
            self.dead_since = None
            if s["pause_below"] and hp < s["pause_below"]:
                self.alert("lowhp", f"HP {hp:.0f}% below {s['pause_below']:g}% - paused")
                self.set_running(False, f"HP {hp:.0f}% is below {s['pause_below']:g}%")
                return True
            if s["potion_key"] and hp < s["potion_below"] and now - self.potion_last >= s["potion_cd"]:
                self.press(s["potion_key"])
                self.potion_last = now
                self.stats.potions += 1
                self.log.event("potion", self.game_class, f"HP {hp:.0f}%")
                self.say(f"HP {hp:.0f}% - pressed potion key {s['potion_key']}")
                self.wait(self.p["gap"])
                return True
        else:
            self.dead_since = None
        if mp is not None and s["mp_potion_key"] and mp < s["mp_potion_below"] \
                and now - self.mp_potion_last >= s["mp_potion_cd"]:
            self.press(s["mp_potion_key"])
            self.mp_potion_last = now
            self.stats.potions += 1
            self.log.event("potion", self.game_class, f"MP {mp:.0f}%")
            self.say(f"MP {mp:.0f}% - pressed MP potion key {s['mp_potion_key']}")
            self.wait(self.p["gap"])
            return True
        return False

    def check_buffs(self) -> bool:
        """Press timed consumables (elixirs, scrolls) when they're due. Returns True if it pressed one."""
        now = time.monotonic()
        for buff in self.settings["buffs"]:
            key, every = buff["key"], float(buff["every"])
            last = self.buff_last.get(key)
            if last is None or now - last >= every:
                self.press(key)
                self.buff_last[key] = now
                self.log.event("buff", self.game_class, key)
                self.say(f"Buff: pressed {key} (every {fmt_time(every)})")
                self.wait(self.p["gap"])
                return True
        return False

    def allowed_keys(self, state: dict | None) -> list[str] | None:
        """Which keys may be pressed now: None = all, ['1'] = auto attack only, [] = none."""
        s = self.settings
        mp = state.get("mp") if state else None
        if s["manasave_low"] and mp is not None:
            if self.mana_saving and mp >= s["manasave_high"]:
                self.mana_saving = False
                self.say(f"MP {mp:.0f}% - skills back on")
            elif not self.mana_saving and mp < s["manasave_low"]:
                self.mana_saving = True
                self.say(f"MP {mp:.0f}% - auto attack only until MP > {s['manasave_high']:g}%")
        else:
            self.mana_saving = False
        if state and state.get("target") is False and s["notarget"] != "skills":
            return [] if s["notarget"] == "wait" else ["1"]
        return ["1"] if self.mana_saving else None

    # -- background readers --
    def check_class(self, force: bool = False) -> None:
        """Read the in-game class name and switch profile if it changed."""
        text = read_class_text()
        if text is None:
            if force:
                self.say("Couldn't read the class name from the game.")
            return
        self.class_text = text
        self.check_name()
        abbr = match_class(text)
        # the setup in use counts first, so your own variant of it ('new WARRIOR-BOSS') is kept
        made = None if abbr else (setup_for_class_name(text, {self.engine.name: self.p})
                                  or setup_for_class_name(text, self.profiles))
        if force:
            self.say(f"In-game class: '{text}' -> " + (abbr or made or "no setup yet"))
        if abbr and abbr in self.profiles and self.p.get("class") != abbr:
            self.unknown_class = ""
            self.say(f"In-game class is now {CLASS_NAMES[abbr]} - switching to {abbr}")
            self.sound("class")
            self.commands.put(f"class {abbr}")
        elif made:
            self.unknown_class = ""
            if self.engine.name != made:
                self.say(f"In-game class is now {self.profiles[made].get('class_name')} - switching to {made}")
                self.sound("class")
                self.commands.put(f"class {made}")
        elif not abbr and (name := class_name_part(text)):
            # No setup for this class yet. Only after the same name is read twice (one misread must not
            # make a junk setup), make one instead of carrying on with the last class's order.
            if _letters(name) == self.unknown_class:
                self.unknown_class = ""
                self.commands.put(f"_classsetup {name}")
            else:
                self.unknown_class = _letters(name)

    def on_screen(self, sc: dict | None) -> None:
        """Use one read of the whole screen: drop notices, drop box, inventory/bank lists, chat warnings."""
        if sc is None:
            return
        now = time.monotonic()
        self.looks = [t for t in self.looks if now - t <= 60] + [now]
        if now - self.cpu_samples[-1][0] >= 30:
            self.cpu_samples = (self.cpu_samples + [(now, time.process_time())])[-12:]
        sc["new_drops"] = []  # (name, where) counted on this look - wanted alerts use only these
        for name, qty, kind in sc["notices"]:
            counted = self.items.on_notice(name, qty, kind)
            if counted:
                name = self.items.canon(name)
                sc["new_drops"].append((name, "popup"))
                sess = self.items.session[name]
                self.stats.drops[name] = {"count": sess["notices"], "qty": sess["got"]}
                self.log.event("drop", self.game_class, f"{name} x{counted} ({kind})")
                held = self.items.held(name)
                self.say(f"Got {name} x{counted} ({kind})" + (f" - you have {held}" if held is not None else ""))
                self.last_progress = time.monotonic()
                self.sound("drop")
        glimpsed = [n for n, _, _ in sc.get("dropbox_rows") or []]
        boxes = sc.get("dropbox_boxes") or []
        top_hidden = bool(boxes) and min(b[1] for b in boxes) < 25 and len(boxes) >= 18
        for name, added in self.items.on_dropbox(sc["dropbox"], glimpsed,
                                                 sc["dropbox"][0][0] if top_hidden and sc["dropbox"] else None):
            sc["new_drops"].append((name, "box"))
            sess = self.items.session[name]
            self.stats.drops[name] = {"count": max(sess["notices"], 1), "qty": max(sess["got"], sess["dropped"])}
            self.log.event("drop", self.game_class, f"{name} +{added} (drop box x{self.items.pending.get(name, 0)})")
            self.say(f"Drop: {name} +{added} (drop box now x{self.items.pending.get(name, 0)})")
            self.last_progress = time.monotonic()
            self.sound("drop")
        if sc["inventory"] is not None:
            self.items.on_list("inv", sc["inventory"])
        if sc["bank"] is not None:
            self.items.on_list("bank", sc["bank"])
        if sc["info"]:
            self.items.on_info(*sc["info"])
        if self.running and self.pacer.on_chat(sc["chat"], sc["chat_slow"]):
            self.say(f"Game says 'slow down' - adding {self.pacer.extra:.1f}s between presses")
        self.check_item_goals()
        KNOWN_ITEM_NAMES.update(n for n in list(self.items.session) + list(self.items.db)
                                if n[:1].isupper() and n not in DROP_NAME_FIXES)
        if len(DROP_NAME_FIXES) != getattr(self, "name_fixes_saved", 0):
            self.name_fixes_saved = len(DROP_NAME_FIXES)
            save_name_fixes(HERE / "name_fixes.json")
        self.on_screen_extras(sc)

    CHAT_ICONS = {"guild": "\U0001F7E2", "whisper": "\U0001F7E3", "zone": "\U0001F535"}   # the game's colours
    CHAT_EVERY = 5.0   # seconds between chat posts to Discord (lines are grouped)

    def chat_line(self, m: dict) -> str:
        def safe(t: str) -> str:
            return re.sub(r"([*_`~|>\\])", r"\\\1", t).replace("@", "@\u200b")
        extra = []
        if m.get("server"):
            extra.append(f"[{m['server']}]")
        if m.get("via"):
            extra.append(f"via {m['via']}")
        tail = f" *({safe(' '.join(extra))})*" if extra else ""
        bell = "\U0001F514 " if m.get("hit") else ""
        to = "you \u2192 " if m.get("dir") == "to" else ""
        return f"{bell}{self.CHAT_ICONS.get(m['chan'], '')} {to}**{safe(m['who'])}**{tail}: {safe(m['text'])}"

    @staticmethod
    def chat_plain(m: dict) -> str:
        extra = " ".join(x for x in ((f"[{m['server']}]" if m.get("server") else ""),
                                       (f"via {m['via']}" if m.get("via") else "")) if x)
        to = "you -> " if m.get("dir") == "to" else ""
        return f"{to}{m['who']}" + (f" ({extra})" if extra else "") + f": {m['text']}"

    def update_room(self, room: tuple | None, joined: tuple | None = None) -> None:
        """room = ('battleontown', 'battleontown-1', players) from the label; joined = the chat's
        'You joined ...' line (row, room), used when the label can't be read."""
        if room:
            if self.room_seen == room[:2]:          # a new name must read the same twice in a row
                self.room_players = room[2]
                if room[1] != self.room_full:
                    first = not self.room_full and not self.current_map
                    self.room_full = room[1]
                    self.set_room(room[0], quiet=first)
            self.room_seen = room[:2]
        if joined and joined[0] != self.last_join_row:
            first = self.last_join_row is None
            self.last_join_row = joined[0]
            if not room and joined[1] != self.current_map:
                self.set_room(joined[1], quiet=first)

    def set_room(self, name: str, quiet: bool = False) -> None:
        """You're in another room ('battleontown' - the instance number is left out, so battleontown-1
        and battleontown-5 count as the same farm in the logs)."""
        s = self.settings
        if name == self.current_map:
            if not quiet and self.room_full:
                self.say(f"Room: {self.room_full}")
            return
        if self.current_map:
            self.reset_downtime()
            self.new_room_estimate()
        self.current_map = name
        self.log.event("map", self.game_class, self.current_map)
        if not quiet:
            self.say(f"Room: {self.room_full or self.current_map}")
        want = s.get("map_profiles", {}).get(self.current_map)
        if want and want in self.profiles and want != self.engine.name:
            self.say(f"Room {self.current_map} -> using setup {want}")
            self.commands.put(f"class {want}")

    def check_chat(self, msgs: list[dict] | None, now: float | None = None) -> None:
        """New guild / zone / whisper lines -> Discord, grouped every few seconds; whispers ping."""
        s = self.settings
        mode = str(s.get("chat_mirror", "all")).lower()
        now = time.monotonic() if now is None else now
        if msgs is None:
            return   # chat not readable on this look (bank open, ...)
        self.chat_screen = [dict(m) for m in msgs]
        if mode == "off" or not self.can_post():
            mode = "none"   # still remembered for the chat command
        keep = mirror_channels(mode) if mode != "none" else set()
        for m in self.chat_mirror.new(msgs or [], now):
            self.chat_recent.append(m)
            self.log.event("chat", self.game_class, f"{m['chan']}: {self.chat_plain(m)[:160]}")
            self.learn_my_name(m)
            hit = self.chat_hit(m)
            if hit:
                m = dict(m, hit=hit)
                self.log.event("chat_watch", self.game_class, f"{hit}: {self.chat_plain(m)[:120]}")
                self.say(f"Chat mentions '{hit}': {self.chat_plain(m)[:120]}")
            if m["chan"] in keep or (hit and self.can_post()):
                self.chat_out.append(m)
        if self.chat_out and now - self.chat_sent_at >= self.CHAT_EVERY:
            lines = [self.chat_line(m) for m in self.chat_out[-15:]]
            whisper = any((m["chan"] == "whisper" and m.get("dir") != "to") or m.get("hit") for m in self.chat_out)
            body = discord_payload("chat", "\n".join(lines), None, s.get("discord_ping", "") if whisper else "")
            body["embeds"][0]["footer"] = {"text": "Reply: !aqw say \u00b7 Guild: !aqw g \u00b7 Whisper: !aqw w <name> / !aqw r"}
            self.post(body)
            self.chat_out.clear()
            self.chat_sent_at = now

    def on_screen_extras(self, sc: dict) -> None:
        """Disconnects, wanted drops, bag space, quests, XP/gold, rooms, real cooldowns."""
        s = self.settings
        now = time.monotonic()
        self.check_chat(sc.get("chat_msgs"))
        if sc.get("disconnect") and self.running and s.get("disconnect_pause", True):
            self.commands.put("_alarm disconnect The game shows a disconnect / server screen")
        # wanted items: only a new drop alerts (not one already sitting in the drop box)
        for name, where in sc.get("new_drops", []):
            if any(item_matches(w, name) for w in s.get("wanted", [])) and now - self.wanted_seen.get(name, -1e9) > 30:
                self.wanted_seen[name] = now
                self.last_progress = now
                if where == "box":
                    held = self.items.pending.get(name, 0)
                    self.alert("wanted", f"**{name}** dropped (drop box now x{held}) - accept it in the drop box!")
                else:
                    self.alert("wanted", f"**{name}** dropped and was added to your items.")
                self.say(f"*** WANTED: {name} dropped{' - accept it in the drop box!' if where == 'box' else ''} ***")
                self.log.event("wanted", self.game_class, name)
        self.check_drop_advice(sc.get("new_drops", []), now)
        # an item you never had before (not in any log, your inventory or bank)
        for name, where in sc.get("new_drops", []):
            key = ItemTracker._key(name)
            if not key or key in self.known_drops:
                continue
            self.known_drops.add(key)
            if (not s.get("first_drop", True) or len(key) < 4 or name.endswith(("...", "\u2026"))
                    or any(item_matches(w, name) for w in s.get("wanted", []))):
                continue  # wanted items already alerted above
            where_txt = (f"(drop box x{self.items.pending.get(name, 0)} - accept it!)" if where == "box"
                         else "(added to your items)")
            self.alert("wanted", f"**{name}** dropped for the first time ever {where_txt}", kind="first")
            self.say(f"*** FIRST EVER: {name} {where_txt} ***")
            self.log.event("first_drop", self.game_class, name)
        # bag / bank space and a crowded drop box
        if sc.get("inv_space"):
            self.inv_space = sc["inv_space"]
            used, top = self.inv_space
            if top - used <= int(s.get("invfull_margin", 3)):
                self.warn_once("invfull", 600, "invfull",
                               f"Inventory almost full ({used}/{top}) - new drops may be lost. Make some space.",
                               discord=True)
        limit = int(s.get("dropbox_alert", 8) or 0)
        if limit and len(self.items.pending) >= limit:
            waiting = sorted(self.items.pending.items(), key=lambda kv: -kv[1])
            self.warn_once("dropbox", 600, "invfull",
                           f"**{len(waiting)} different items** are waiting in the drop box:\n"
                           + "\n".join(f"\u2022 {n} \u00d7{q}" for n, q in waiting[:8])
                           + (f"\n\u2022 ... {len(waiting) - 8} more" if len(waiting) > 8 else "")
                           + "\n\n`!aqw box` \u00b7 `!aqw accept all` \u00b7 `!aqw decline 2`",
                           discord=True)
        # quests
        if sc.get("quests") is not None:
            progress, ready = self.quests.on_quests(sc["quests"])
            if progress:
                self.last_progress = now
            for quest in ready:
                self.alert("quest", f"Quest ready to turn in: {quest}")
                self.say(f"Quest ready to turn in: {quest}")
                self.log.event("quest", self.game_class, quest)
        # XP and gold
        self.rates.on_screen(sc.get("xp"), sc.get("gold", []), self.running, sc.get("gold_at"))
        self.update_aoe()
        # rooms: per-room setups. The label at the bottom right ('16 player(s) in battleontown-1') is the
        # surest; the chat's 'You joined ...' line is used when the label can't be read
        self.update_room(sc.get("room"), sc.get("joined"))

        # real cooldowns from the countdown numbers
        if sc.get("cooldowns"):
            self.cd_learner.add(sc["cooldowns"], sc.get("t"))
            if s.get("learn_cd", True):
                changes = []
                for k, v in sorted(self.cd_learner.learned(self.p["cooldowns"]).items()):
                    old = float(self.p["cooldowns"].get(k, 0))
                    if not (k in self.p["rotation"] or k == "1"):
                        continue
                    if abs(old - v) < max(0.3, 0.1 * old):
                        continue  # small wobble: keep the saved value
                    floor = self.cd_floor.get(k)
                    if floor and v < floor[0] and now - floor[1] < 900:
                        continue  # raised because the key kept missing: don't lower it again yet
                    changes.append(f"{k}={v:g}")
                if changes and now - self.warned.get("_cdlearn", -1e9) > 5:
                    self.warned["_cdlearn"] = now
                    self.commands.put("_cdlearn " + " ".join(changes))

    def check_item_goals(self) -> None:
        for goal, target in self.settings["item_goals"].items():
            name, have = self.items.progress(goal)
            key = (goal, int(target))
            if name and have >= int(target) and key not in self.goals_hit:
                self.goals_hit.add(key)
                self.commands.put(f"_pause item goal reached: {name} {have}/{target}")

    def read_command_file(self) -> None:
        """Commands written to commands.txt (one per line) run as if typed; the file is then removed."""
        path = HERE / "commands.txt"
        try:
            if not path.exists():
                return
            lines = path.read_text(encoding="utf-8-sig").splitlines()
            path.unlink()
        except OSError:
            return
        for line in lines:
            if line.strip():
                self.commands.put(line.strip())

    def trace_step(self, state: dict | None, only: list[str] | None, before: dict, wait: float) -> None:
        """One line per engine step: what was pressed, and for each key why it was / wasn't usable."""
        e, now = self.engine, time.monotonic()
        pressed = next((k for k, t in e.last_used.items() if before.get(k) != t), None)
        icons = (state or {}).get("ready") or {}
        st = state or {}
        parts = []
        for key in e.p["rotation"]:
            since = now - e.last_used.get(key, float("-inf"))
            icon = "R" if icons.get(key) else ("c" if key in icons else "?")
            lv = self.bars.skills.levels.get(key)
            ref = self.bars.skills.ref_bright.get(key)
            flags = icon
            if lv:
                flags += f"{lv[0]:.0f}/{ref or 0:.0f}"
            if not e._cooled(key, now, state):
                flags += " cd"
            if not e._allowed(key, now, state):
                flags += " rule"
            if only is not None and key not in only:
                flags += " only"
            parts.append(f"{key}[{flags} {'-' if since == float('inf') else f'{since:.1f}'}]")
        line = (f"{now - self.trace_t0:7.2f} {'PRESS ' + pressed if pressed else 'wait   '} next {wait:.2f}"
                f" | tgt {'y' if st.get('target') else 'n'} thp {st.get('thp', '?')} hp {st.get('hp', '?')}"
                f" mp {st.get('mp', '?')} | " + " ".join(parts))
        try:
            with open(LOG_DIR / "trace.txt", "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass

    def reader_loop(self) -> None:
        """Background: read the whole screen (~1.2s while running, ~3s while paused), class name every 20s."""
        last_class = last_screen = last_save = 0.0
        started = time.monotonic()
        first_check = not self.settings.get("setup_checked")
        while not self.quit:
            now = time.monotonic()
            try:
                self.read_command_file()
                busy = self.recorder or self.autotuner
                if find_game_window() and not busy:
                    if self.settings["drops"] and now - last_screen >= (1.1 if self.running else 3.0):
                        last_screen = now
                        self.on_screen(read_screen())
                    if now - last_save >= 30:
                        last_save = now
                        self.items.save()
                        GLYPHS.save()
                    self.check_summary()
                    self.check_checkpoint()
                    self.check_cdcheck()
                    # a class without a setup is read again soon (two equal reads make its setup)
                    if self.settings["autoclass"] and now - last_class >= (3.0 if self.unknown_class
                                                                           else AUTOCLASS_EVERY):
                        last_class = now
                        self.check_class()
                    if first_check and ((self.class_text and now - started >= 15) or now - started >= 90):
                        first_check = False
                        self.commands.put("_firstcheck")
            except Exception as err:   # one bad read must not stop screen reading for the rest of the session
                self.reader_errors += 1
                write_crash("screen reading (carried on)", traceback.format_exc())
                self.warn_once("reader_error", 600, "", f"Screen reading hit an error ({type(err).__name__}) - "
                               "saved to logs/crash.txt, carrying on.")
            for _ in range(12):
                if self.quit:
                    return
                time.sleep(0.1)

    # -- hotkeys --
    def on_hotkey(self, hit: str) -> None:
        if hit == "quit":
            self.quit = True
        elif hit == "mark":
            self.mark_point()
        elif hit == "record":
            if self.recorder:
                self.stop_recording()
            elif not self.autotuner:
                self.start_recording()
                self.say(f"Recording - play your rotation ({RECORD_SECONDS}s max, "
                         f"{hotkey_label('record', self.settings['hotkeys'])} to stop)")
        elif self.recorder or self.autotuner:
            return  # ignore other hotkeys while recording
        elif hit == "toggle":
            self.set_running(not self.running, f"{hotkey_label('toggle', self.settings['hotkeys'])} key")
        elif hit in ("faster", "slower"):
            faster = hit == "faster"
            if self.p["mode"] == "recorded" and self.p["recorded"]:
                self.p["speed"] = round(min(3.0, max(0.3, self.p["speed"] + (0.1 if faster else -0.1))), 2)
                self.say(f"replay speed = x{self.p['speed']:.1f}")
            else:
                gap = self.p["gap"] + (-GAP_STEP if faster else GAP_STEP)
                self.p["gap"] = round(min(MAX_GAP, max(MIN_GAP, gap)), 2)
                self.say(f"gap = {self.p['gap']:.1f}s")
        elif hit == "next_profile":
            names = list(self.profiles)
            self.select(names[(names.index(self.engine.name) + 1) % len(names)])
            self.show()

    # -- terminal commands --
    def keys_arg(self, args: list[str]) -> list[str]:
        bad = [k for k in args if k not in SCAN_CODES]
        if bad:
            raise ValueError(bad)
        return args

    def on_command(self, line: str) -> None:
        global send_mode
        parts = line.split()
        cmd, args = parts[0].lower(), parts[1:]
        on_off = {"on": True, "off": False}
        s = self.settings
        try:
            if cmd == "help":
                print(HELP)
            elif cmd == "_pause":
                if self.running:
                    reason = " ".join(args)
                    self.alert("goal", reason + " - paused")
                    self.set_running(False, reason)
            elif cmd == "_alarm":
                if self.running:
                    reason = " ".join(args[1:])
                    self.alert(args[0], reason + " - paused")
                    self.set_running(False, reason)
            elif cmd == "_cdlearn":
                done = []
                for item in args:
                    key, value = item.split("=")
                    old = self.p["cooldowns"].get(key)
                    self.p["cooldowns"][key] = round(float(value), 1)
                    done.append(f"{key}: {old if old is not None else '?'}s -> {float(value):g}s")
                save_profiles(self.profiles, quiet=True)
                self.say("Real cooldowns from the skill bar (saved to this setup): " + ", ".join(done))
            elif cmd == "_cdmiss":
                key = args[0]
                old = float(self.p["cooldowns"].get(key, 0))
                self.p.setdefault("cd_base", {}).setdefault(key, old)   # 'cd reset' / lowering goes back to this
                new = round(min(60.0, old + 0.5), 1)
                self.p["cooldowns"][key] = new
                self.cd_floor[key] = (new, time.monotonic())
                save_profiles(self.profiles, quiet=True)
                self.log.event("cd_raise", self.game_class, f"{key}: {old:g} -> {new:g}")
                self.say(f"Skill {key} keeps not going off - cooldown {old:g}s -> {new:g}s (saved to this setup)")
            elif cmd == "_lock":
                key, value = args[0], float(args[1])
                smart_gap = float(self.settings.get("smart_gap", 0.5))
                locks = self.p.setdefault("lock_after", {})
                old = float(locks.get(key, 0) or 0)
                if value <= smart_gap + 0.05:
                    locks.pop(key, None)
                else:
                    locks[key] = round(value, 2)
                if not locks:
                    self.p.pop("lock_after", None)
                save_profiles(self.profiles, quiet=True)
                self.log.event("skill_lock", self.game_class, f"{key}: {old:g} -> {locks.get(key, 0):g}")
                if value > old:
                    before, _, after = key.partition(">")
                    self.say(f"The game ignores skill {after} right after skill {before} - waiting "
                             f"{value:g}s between them (saved to this setup)")
            elif cmd == "_cdlower":
                key = args[0]
                base = self.p.get("cd_base", {}).get(key)
                old = self.p["cooldowns"].get(key)
                if base is None or old is None:
                    return
                new = max(float(base), round(float(old) - 0.5, 1))
                self.p["cooldowns"][key] = new
                if new <= base:
                    self.p["cd_base"].pop(key, None)
                save_profiles(self.profiles, quiet=True)
                self.log.event("cd_lower", self.game_class, f"{key}: {float(old):g} -> {new:g}")
                self.say(f"Skill {key} goes off fine again - cooldown {float(old):g}s -> {new:g}s")
            elif cmd == "show":
                self.show()
                print("  " + self.state_text(self.bars.read(0)))
            elif cmd == "_quiet":
                self.quiet = bool(args) and args[0] == "on"
                if not self.quiet:
                    self.show()
            elif cmd == "guide":
                defaults = default_profiles()
                base = self.engine.name if self.engine.name in defaults else self.p.get("class")
                note = CLASS_NOTES.get(self.p.get("class") or "", (
                    f"no built-in guide for {self.p['class_name']} - 'skills read' decides from what each skill "
                    "does, 'autotune' from your own play"
                    if self.p.get("class_name") else "no guide note for this profile"))
                if args and args[0].lower() == "reset":
                    if base not in defaults:
                        raise ValueError("no built-in guide order for this profile")
                    d = defaults[base]
                    for field in ("rotation", "rules", "cooldowns"):
                        self.p[field] = json.loads(json.dumps(d[field]))
                    if self.p["mode"] != "recorded":
                        self.p["mode"] = d["mode"]
                    self.engine.reset()
                    save_profiles(self.profiles, quiet=True)
                    self.say(f"{self.engine.name} reset to the guide: {note}")
                    self.show()
                else:
                    self.say(f"{self.engine.name} guide: {note}")
            elif cmd == "list":
                for name, p in self.profiles.items():
                    print(("* " if name == self.engine.name else "  ") + describe(name, p))
            elif cmd == "save":
                save_profiles(self.profiles)
                save_settings(s)
            elif cmd == "reload":
                # re-read both files after editing them by hand; refuse if either has a JSON error
                for path in (PROFILES_FILE, SETTINGS_FILE):
                    if path.exists():
                        try:
                            json.loads(path.read_text(encoding="utf-8"))
                        except ValueError as err:
                            raise ValueError(f"{path.name} has an error ({err}) - nothing reloaded") from None
                fresh_profiles, fresh_settings = load_profiles(), load_settings()
                self.profiles.clear()
                self.profiles.update(fresh_profiles)
                s.clear()
                s.update(fresh_settings)
                set_hotkeys(s["hotkeys"])
                keymap.clear()
                keymap.update(s["keymap"])
                self.select(self.engine.name if self.engine.name in self.profiles else next(iter(self.profiles)))
                self.say(f"Reloaded {PROFILES_FILE.name} and {SETTINGS_FILE.name} from disk")
            elif cmd in ("start", "pause"):
                self.set_running(cmd == "start", f"from {' '.join(args)}" if args else "")
            elif cmd == "toggle":
                self.set_running(not self.running, f"from {' '.join(args)}" if args else "")
            elif cmd == "status":
                for line in self.status_lines(chat_channel()):
                    print("  " + line.replace("**", ""))
            elif cmd == "cdcheck":
                secs = float(args[0]) if args and args[0].replace(".", "").isdigit() else self.CDCHECK_SECONDS
                self.cdcheck_until = time.monotonic() + secs
                self.say(f"Measuring cooldowns for {secs:.0f}s - fight normally (the helper must be running). "
                         "Results are printed when it's done; 'cds' shows them any time.")
            elif cmd in ("update", "version"):
                if cmd == "version" or (args and args[0].lower() == "check"):
                    if cmd == "version":
                        self.say(f"AQW helper {APP_VERSION}" + (" (exe)" if FROZEN else " (from source)"))
                    threading.Thread(target=self.check_update, daemon=True).start()
                elif args and args[0].lower() in ("auto", "autoon", "autooff") and len(args) > 1:
                    s["auto_update"] = args[1].lower() == "on"
                    self.say(f"Automatic updates {'on' if s['auto_update'] else 'off'}.")
                else:
                    self.say("Looking for an update on GitHub ...")
                    threading.Thread(target=self.check_update, kwargs={"install": True}, daemon=True).start()
            elif cmd == "restart":
                if os.environ.get(CHILD_ENV) != "1":
                    self.say("This copy wasn't started with a supervisor, so it can't restart itself - "
                             "quit and start it again (python auto_skills.py ...).")
                    return
                self.say("Restarting (summary saved first)...")
                self.restart = True
                self.quit = True
            elif cmd in ("quit", "exit"):
                self.quit = True
            elif cmd == "class":
                match = self.find(args[0]) if args else None
                if not match:
                    print(f"Unknown class. Available: {', '.join(self.profiles)}")
                    return
                self.select(match)
                self.show()
            elif cmd == "new":
                name = args[0].upper()
                self.profiles[name] = json.loads(json.dumps(self.p))
                # a setup made while playing a class belongs to that class (it switches to it by itself)
                playing = class_name_part(self.class_text) if self.class_text else None
                if playing:
                    abbr = match_class(self.class_text)
                    self.profiles[name]["class"] = abbr or ""
                    if abbr:
                        self.profiles[name].pop("class_name", None)
                    else:
                        self.profiles[name]["class_name"] = playing
                self.select(name)
                self.say(f"Created profile {name} from current settings.")
                self.show()
            elif cmd == "_classsetup":
                # first time on a class without a built-in setup (two equal reads of its name)
                class_name = " ".join(args)
                have = setup_for_class_name(class_name, self.profiles)
                if not have:
                    have = new_setup_name(class_name, self.profiles)
                    self.profiles[have] = generic_profile(class_name)
                    save_profiles(self.profiles, quiet=True)
                    self.log.event("class_setup", have, class_name)
                    self.say(f"No built-in setup for {class_name}: made setup {have}. It presses ready skills, "
                             "5 first, then 4 3 2, using the skill bar"
                             + (" - until your skills are read (next)." if s.get("skills_auto", True) else "."))
                    if not s.get("skills_auto", True):
                        self.say("  For a better order: 'skills read' reads what each skill does, "
                                 "or 'autotune' watches you fight for a minute.")
                    self.sound("class")
                self.select(have)
                self.show()
            elif cmd == "_skillsauto":
                # a made setup whose skills were never read: read them now and decide by itself
                info = self.p.get("skill_info") or {}
                if self.p.get("class_name") and not all(k in info for k in "2345") and s.get("skills_auto", True):
                    self.say("Reading your skills: the mouse goes over each skill icon for about 5 seconds "
                             "(nothing is clicked).")
                    self.read_skills(apply=self.plan_is_ours())
            elif cmd == "skills":
                sub = args[0].lower() if args else ""
                if sub in ("read", "learn"):
                    self.read_skills(apply=self.plan_is_ours() or (len(args) > 1 and args[1].lower() == "apply"))
                elif sub == "apply":
                    infos = self.p.get("skill_info")
                    if not infos:
                        raise ValueError("no skill info yet - type 'skills read' first")
                    self.apply_skill_plan(infos)
                elif sub == "auto" and len(args) > 1 and args[1].lower() in on_off:
                    s["skills_auto"] = on_off[args[1].lower()]
                    save_settings(s)
                    self.say(f"Reading the skills of a new class by itself: {'on' if s['skills_auto'] else 'off'}")
                else:
                    for ln in self.skills_lines():
                        print("  " + ln)
            elif cmd == "rot":
                if not args:
                    raise ValueError("no keys")
                self.p["rotation"] = self.keys_arg(args)
                self.engine.reset()
                self.show()
            elif cmd in ("opener", "execute", "boss"):
                self.p[cmd] = [] if args and args[0].lower() == "clear" else self.keys_arg(args)
                self.engine.reset()
                self.show()
            elif cmd == "executebelow":
                self.p["execute_below"] = max(1.0, min(99.0, float(args[0])))
                self.show()
            elif cmd == "bossafter":
                self.p["boss_after"] = max(2.0, min(120.0, float(args[0])))
                self.show()
            elif cmd == "gap":
                self.p["gap"] = round(min(MAX_GAP, max(MIN_GAP, float(args[0]))), 2)
                self.show()
            elif cmd == "speed":
                self.p["speed"] = round(min(3.0, max(0.3, float(args[0]))), 2)
                self.show()
            elif cmd == "cd":
                if args and args[0].lower() == "reset":
                    base = self.p.pop("cd_base", {})
                    if not base:
                        print("No cooldowns were raised after missed presses - nothing to reset.")
                        return
                    self.p["cooldowns"].update(base)
                    for k in base:
                        self.cd_floor.pop(k, None)
                    save_profiles(self.profiles, quiet=True)
                    self.say("Cooldowns back to before the 'missed press' raises: "
                             + ", ".join(f"{k}={v:g}" for k, v in sorted(base.items())))
                elif args and args[0].lower() == "clear":
                    self.p["cooldowns"] = {}
                    self.p.pop("cd_base", None)
                    self.p.pop("lock_after", None)
                elif args and args[0].lower() == "learned":
                    if not self.learned:
                        print("No recording with repeated skills yet - record first.")
                        return
                    self.p["cooldowns"].update(self.learned)
                else:
                    for item in args:
                        key, value = item.split("=")
                        if key not in SCAN_CODES:
                            raise ValueError(key)
                        self.p.get("cd_base", {}).pop(key, None)   # set by hand: keep it as given
                        if float(value) <= 0:
                            self.p["cooldowns"].pop(key, None)
                        else:
                            self.p["cooldowns"][key] = float(value)
                self.engine.reset()
                self.show()
            elif cmd == "if":
                rules = self.p.setdefault("rules", {})
                if args[0].lower() == "clear":
                    rules.clear()
                elif args[0] in SCAN_CODES:
                    key, conds = args[0], args[1:]
                    if conds and conds[0].lower() == "clear":
                        rules.pop(key, None)
                    else:
                        if not conds:
                            raise ValueError("no rule")
                        for c in conds:
                            parse_rule(c)  # validate
                        rules[key] = [c.lower() for c in conds]
                else:
                    raise ValueError(args[0])
                self.show()
            elif cmd == "mode":
                mode = args[0].lower()
                if mode not in ("rotation", "priority", "recorded"):
                    raise ValueError(mode)
                if mode == "recorded" and not self.p["recorded"]:
                    print("No recording for this profile yet - use 'rec' first.")
                    return
                self.p["mode"] = mode
                self.engine.reset()
                self.show()
            elif cmd == "send":
                mode = args[0].lower() if args else ""
                if mode not in SEND_MODES:
                    print(f"send mode is '{send_mode}'. Use: send focus | send bg | send bgchar")
                    return
                send_mode = mode
                self.say(f"send mode = {send_mode}"
                         + ("" if mode == "focus" else " (works with the game behind other windows; don't minimize it)"))
            elif cmd == "calib":
                sub = args[0].lower() if args else ""
                if sub in ("hp", "mp"):
                    self.start_calibration(sub)
                elif sub == "tol":
                    s["tol"] = max(5, min(200, int(args[1])))
                    save_settings(s)
                    print(f"colour tolerance = {s['tol']}  | " + self.state_text(self.bars.read(0)))
                elif sub in ("auto", "clear", "show"):
                    if sub != "show":
                        s["layout"] = "auto"
                        if sub == "clear":
                            s["bars"] = {}
                        save_settings(s)
                    print(self.state_text(self.bars.read(0)))
                    print(self.bars.describe())
                else:
                    print("Usage: calib auto | calib show | calib hp | calib mp | calib tol 60 | calib clear")
            elif cmd == "hp":
                self.say(self.state_text(self.bars.read(0)))
            elif cmd == "sound" and args and args[0].lower() == "test":
                beep("test", True, s.get("volume", 60))
                self.say(f"Test beep at volume {s.get('volume', 60):g}" + ("" if s["sound"] else " (sounds are off)"))
            elif cmd == "volume":
                s["volume"] = max(0.0, min(100.0, float(args[0])))
                save_settings(s)
                self.say(f"Volume {s['volume']:.0f}")
            elif cmd == "soundevent":
                if args[0].lower() not in SOUND_EVENTS or args[1].lower() not in on_off:
                    raise ValueError("soundevent " + "|".join(SOUND_EVENTS) + " on|off")
                s.setdefault("sound_events", {})[args[0].lower()] = on_off[args[1].lower()]
                save_settings(s)
                self.say(f"Beep for {SOUND_EVENTS[args[0].lower()]}: {args[1].lower()}")
            elif cmd == "sounds":
                ev = s.get("sound_events", {})
                self.say(f"Sounds {'on' if s['sound'] else 'off'}, volume {s.get('volume', 60):.0f} | "
                         + " ".join(f"{k}={'on' if ev.get(k, True) else 'off'}" for k in SOUND_EVENTS))
            elif cmd in ("skillbar", "smart", "autoclass", "sound", "drops", "learncd", "verifypress",
                         "disconnectpause", "learn_cd", "verify_presses", "disconnect_pause", "firstdrop",
                         "alertscreens") \
                    and args and args[0].lower() in on_off:
                cmd = {"learncd": "learn_cd", "verifypress": "verify_presses",
                       "disconnectpause": "disconnect_pause", "firstdrop": "first_drop",
                       "alertscreens": "alert_screens"}.get(cmd, cmd)
                s[cmd] = on_off[args[0].lower()]
                if cmd == "skillbar":
                    self.bars.skills.reset()
                    self.engine.icon_ignore.clear()
                    self.stuck.clear()
                    self.stuck_resets.clear()
                save_settings(s)
                self.say(f"{cmd} {'on' if s[cmd] else 'off'}")
                if cmd == "sound":
                    beep("class", s["sound"], s.get("volume", 60))
            elif cmd == "drops":
                rows = self.items.rows(self.stats.run_time(), self.stats.kills, s["item_goals"])
                if not rows:
                    self.say("No drops seen yet this session.")
                for r in rows:
                    print("  " + item_row_text(r))
            elif cmd == "items":
                term = " ".join(args)
                known = sorted((n, e) for n, e in self.items.db.items() if not term or item_matches(term, n))
                if not known:
                    self.say("No items known yet - open your inventory or bank in the game for a moment.")
                for n, e in known[:60]:
                    have = self.items.held(n)
                    print(f"  {n}: " + (f"have {have}" if have is not None else "amount unknown")
                          + (f" (inventory {e['inv']}, bank {e['bank']})" if e["inv"] is not None and e["bank"] is not None else "")
                          + (f" / max {e['max']}" if e.get("max") else "")
                          + (f" | got {e['lifetime']} with this script" if e.get("lifetime") else "")
                          + (f" | seen {e['seen']}" if e.get("seen") else ""))
            elif cmd == "pace":
                if args and args[0].lower() == "reset":
                    self.pacer.extra = 0.0
                self.say(f"Extra wait between presses: {self.pacer.extra:.1f}s "
                         f"({self.pacer.warnings} 'slow down' warnings this session)")
            elif cmd == "smartgap":
                s["smart_gap"] = round(max(0.2, min(3.0, float(args[0]))), 2)
                save_settings(s)
                self.say(f"smart timing: at least {s['smart_gap']:g}s between presses")
            elif cmd == "notarget":
                choice = args[0].lower()
                if choice not in ("attack", "wait", "skills"):
                    raise ValueError(choice)
                s["notarget"] = choice
                save_settings(s)
                self.say({"attack": "No target: press key 1 only (auto attack picks the nearest monster)",
                          "wait": "No target: do nothing until you pick one",
                          "skills": "No target: keep using skills as normal"}[choice])
            elif cmd == "targetalert":
                s["target_alert"] = max(0.0, float(args[0]))
                save_settings(s)
                self.say(f"No-target alert after {s['target_alert']:g}s" if s["target_alert"] else "No-target alert off")
            elif cmd == "whatclass":
                threading.Thread(target=self.check_class, kwargs={"force": True}, daemon=True).start()
            elif cmd in ("potion", "mppotion"):
                prefix = "" if cmd == "potion" else "mp_"
                if args and args[0].lower() == "off":
                    s[f"{prefix}potion_key"] = ""
                    self.say(f"{'HP' if cmd == 'potion' else 'MP'} potion off.")
                else:
                    if args[0] not in SCAN_CODES:
                        raise ValueError(args[0])
                    s[f"{prefix}potion_key"] = args[0]
                    s[f"{prefix}potion_below"] = float(args[1]) if len(args) > 1 else (40 if cmd == "potion" else 25)
                    s[f"{prefix}potion_cd"] = float(args[2]) if len(args) > 2 else 30
                    self.say(f"{'HP' if cmd == 'potion' else 'MP'} potion: key {args[0]} when below "
                             f"{s[f'{prefix}potion_below']:g}% (at most every {s[f'{prefix}potion_cd']:g}s)")
                save_settings(s)
            elif cmd == "buff":
                if args[0].lower() == "list":
                    self.say(", ".join(f"key {b['key']} every {fmt_time(b['every'])}" for b in s["buffs"]) or "No buffs.")
                    return
                key = args[0]
                if key not in SCAN_CODES:
                    raise ValueError(key)
                s["buffs"] = [b for b in s["buffs"] if b["key"] != key]
                if args[1].lower() != "off":
                    s["buffs"].append({"key": key, "every": parse_duration(args[1])})
                    self.buff_last.pop(key, None)
                    self.say(f"Buff: press {key} every {fmt_time(s['buffs'][-1]['every'])}")
                else:
                    self.say(f"Buff on key {key} off.")
                save_settings(s)
            elif cmd == "pausehp":
                s["pause_below"] = max(0.0, float(args[0]))
                save_settings(s)
                self.say(f"Pause when HP < {s['pause_below']:g}%" if s["pause_below"]
                         else "Low-HP pause off (death still pauses).")
            elif cmd == "manasave":
                if args[0].lower() == "off":
                    s["manasave_low"] = 0
                    self.say("Mana saving off.")
                else:
                    low = float(args[0])
                    high = float(args[1]) if len(args) > 1 else max(low + 20, 60)
                    if not 0 < low < high <= 100:
                        raise ValueError(line)
                    s["manasave_low"], s["manasave_high"] = low, high
                    self.say(f"Mana saving: below {low:g}% MP use auto attack only, until MP > {high:g}%")
                save_settings(s)
            elif cmd == "timer":
                if args[0].lower() == "off":
                    self.stop_at = None
                    self.say("Timer off.")
                else:
                    seconds = parse_duration(args[0])
                    self.stop_at = time.monotonic() + seconds
                    self.say(f"Will pause in {fmt_time(seconds)}.")
            elif cmd == "killgoal":
                if args[0].lower() == "off":
                    self.kill_goal = None
                    self.say("Kill goal off.")
                else:
                    self.kill_goal = self.stats.kills + int(args[0])
                    self.say(f"Will pause after {int(args[0])} more kills (at {self.kill_goal} total).")
            elif cmd == "chatlog":
                shown = list(self.chat_recent)[-15:]
                if not shown and self.chat_screen:
                    print("  No new chat since the helper started. On screen now:")
                    shown = self.chat_screen[-15:]
                for m in shown or [{"chan": "", "who": "-", "text": "no chat read yet"}]:
                    print(f"  [{m['chan']}] {self.chat_plain(m) if m['chan'] else m['who'] + ': ' + m['text']}")
            elif cmd == "chatmirror":
                mode = parse_mirror(args)
                if mode is None:
                    self.say(f"Chat mirror: {mirror_text(mirror_channels(s.get('chat_mirror', 'all')))}  "
                             "(chatmirror off | all | guild | local | whispers - mix them: chatmirror guild whispers)")
                    return
                s["chat_mirror"] = mode
                save_settings(s)
                self.say(f"Chat mirror: {mirror_text(mirror_channels(mode))}")
            elif cmd == "itemgoal":
                if args == ["off"]:
                    s["item_goals"] = {}
                    self.say("All item goals off.")
                elif args[-1].lower() == "off":
                    name = " ".join(args[:-1])
                    s["item_goals"] = {g: v for g, v in s["item_goals"].items() if not item_matches(name, g)}
                    self.say(f"Item goal for '{name}' off.")
                else:
                    qty, name = int(args[-1]), " ".join(args[:-1])
                    if not _letters(name):
                        raise ValueError(line)
                    s["item_goals"][name] = qty
                    self.say(f"Will pause when a pop-up shows {name} x{qty} or more.")
                save_settings(s)
            elif cmd == "webhook":
                if args[0].lower() == "off":
                    s["webhook"] = ""
                    self.say("Webhook off." + (" Messages now go through the bot." if self.can_post() else
                                               " Nothing will be posted to Discord until a webhook or the bot is set."))
                elif args[0].lower() == "test":
                    route = self.post_route()
                    if not route:
                        self.say("Nowhere to post - set a webhook (webhook <url>) or the bot (discordbot <token> <channel id>)")
                        return
                    self.post(self.discord_message("test", f"The helper can reach this channel (via the {route})."
                                                   + ("" if s.get("discord_ping") else
                                                      " No ping set yet: type  ping <role id>")),
                              done=lambda ok, info: self.say(f"Discord test via the {route}: "
                                                             f"{'sent' if ok else 'failed'} ({info})"))
                else:
                    if not args[0].startswith("https://"):
                        raise ValueError(args[0])
                    s["webhook"] = args[0]
                    self.say("Webhook set. Alerts go there for death, low HP, timer, kill and item goals.")
                save_settings(s)
            elif cmd == "ping":
                if not args:
                    self.say(f"Discord ping: {s.get('discord_ping') or 'none'}  (ping <role id> | @here | "
                             "@everyone | user:<id> | off)")
                    return
                value = " ".join(args).strip()
                if value.lower() in ("off", "none", "clear"):
                    s["discord_ping"] = ""
                    self.say("Discord alerts won't ping anyone.")
                else:
                    mention, _ = discord_mention(value)
                    if not mention:
                        raise ValueError("need a role id (digits), <@&id>, user:<id>, @here or @everyone")
                    s["discord_ping"] = value
                    self.say(f"Discord alerts will ping {mention}.")
                save_settings(s)
            elif cmd == "discordbot":
                if not args:
                    on = bool(s.get("bot_token")) and bool(s.get("bot_channel"))
                    self.say(f"Discord bot: {'on, channel ' + str(s['bot_channel']) if on else 'off'}"
                             "  (discordbot <bot token> <channel id> | discordbot off)")
                    return
                if args[0].lower() == "pair":
                    self.bot_pair_until = time.monotonic() + 300
                    self.say("Type '!aqw pair' in the Discord channel within 5 minutes - that account becomes the "
                             "only one '!aqw' answers.")
                    return
                if args[0].lower() == "owner":
                    value = args[1] if len(args) > 1 else ""
                    if value.lower() in ("off", "none", "clear"):
                        s["bot_owner"] = ""
                    elif re.fullmatch(r"\d{5,25}", value):
                        s["bot_owner"] = value
                    else:
                        self.say(f"Discord bot owner: {s.get('bot_owner') or 'none'}  (discordbot owner <user id> | "
                                 "discordbot owner off | discordbot pair)")
                        return
                    save_settings(s)
                    self.say(f"Discord bot owner: {s['bot_owner'] or 'none (anyone in the channel can read)'}")
                    return
                if args[0].lower() == "off":
                    s["bot_token"], s["bot_channel"] = "", ""
                    self.say("Discord bot off.")
                else:
                    if len(args) != 2 or not re.fullmatch(r"\d{5,25}", args[1]) or len(args[0]) < 50:
                        raise ValueError("use: discordbot <bot token> <channel id>")
                    s["bot_token"], s["bot_channel"] = args[0], args[1]
                    self.say(f"Discord bot set for channel {args[1]} - type '!aqw' there in a few seconds.")
                self.bot_after, self.bot_problem = None, ""
                save_settings(s)
                self.bot_wake.set()
            elif cmd == "summary":
                if args and args[0].lower() == "now":
                    if not self.can_post():
                        raise ValueError("no Discord webhook or bot set")
                    self.send_summary()
                    self.say("Summary sent to Discord.")
                    return
                if args:
                    s["discord_summary"] = 0 if args[0].lower() in ("off", "0") else max(10.0, float(args[0]))
                    save_settings(s)
                    self.summary_base = None
                mins = s.get("discord_summary", 0)
                self.say(f"Discord summary every {mins:g} min (no ping)" if mins
                         else "Discord summary off (summary 60 = every hour)")
            elif cmd == "hints":
                lines = self.usage_report()
                for ln in lines:
                    print("  " + ln)
                self.popup = ("Skill use", lines)
                self.say(lines[0] if lines else "No fighting time yet.")
            elif cmd == "downtime":
                self.say(self.downtime_text() or "Not enough running time yet (1 min).")
            elif cmd == "wiki":
                sub = args[0].lower() if args else ""
                if not args:
                    self.say(self.wiki_status())
                elif sub in ("on", "off") and len(args) == 1:
                    s["wiki"] = sub == "on"
                    save_settings(s)
                    self.say(self.wiki_status())
                elif sub in ("goal", "goals"):
                    goals = s.setdefault("wiki_goals", [])
                    what, name = (args[1].lower() if len(args) > 1 else ""), " ".join(args[2:])
                    if what == "add" and name:
                        if name not in goals:
                            goals.append(name)
                        self.wiki.queue_tree(name) if self.wiki else None
                    elif what in ("remove", "off") and name:
                        s["wiki_goals"] = [g for g in goals if g.lower() != name.lower()]
                    elif what:
                        raise ValueError("wiki goal add <item> | wiki goal remove <item> | wiki goals")
                    save_settings(s)
                    self.say("Wiki goals (their merge materials count as KEEP): "
                             + (", ".join(s["wiki_goals"]) or "none") + "  (item goals count too)")
                elif sub == "endgame":
                    words = self.endgame_words()
                    what, word = (args[1].lower() if len(args) > 1 else ""), " ".join(args[2:])
                    if what == "add" and word:
                        words.append(word)
                    elif what in ("remove", "off") and word:
                        words = [w for w in words if w.lower() != word.lower()]
                    elif what == "reset":
                        words = None
                    elif what:
                        raise ValueError("wiki endgame add <words> | wiki endgame remove <words> | wiki endgame reset")
                    if what:
                        s["wiki_endgame"] = words
                        save_settings(s)
                    self.say("End-game words: " + ", ".join(self.endgame_words()))
                else:
                    name = " ".join(args)
                    def show_wiki(n=name):
                        lines = self.wiki_lines(n)
                        for ln in lines:
                            print("  " + ln)
                        self.popup = (f"AQW Wiki - {n}", lines)
                    self.say(f"Looking up '{name}' on the AQW Wiki...")
                    threading.Thread(target=show_wiki, daemon=True).start()
            elif cmd in ("accept", "decline"):
                def run_drop(c=cmd, w=list(args)):
                    title, lines = self.drop_command(c, w, self.box_numbered)
                    self.say(title.replace("**", ""))
                    for ln in lines:
                        print("  " + ln.replace("**", "").replace("`", ""))
                threading.Thread(target=run_drop, daemon=True).start()
            elif cmd in ("box", "value"):
                def show_box(c=cmd):
                    lines = self.box_lines()
                    if c == "box":
                        print("Drop box (accept 2 / decline 3 / decline skip / accept all / decline all):")
                        for ln in lines or ["  empty"]:
                            print("  " + ln.replace("**", "").replace("`", ""))
                    for ln in self.value_lines(list(getattr(self, "box_rows", [])), full=(c == "value")):
                        print("  " + ln.replace("**", ""))
                threading.Thread(target=show_box, daemon=True).start()
            elif cmd == "where":
                if not args:
                    raise ValueError("where <item>")
                def show_where(n=" ".join(args)):
                    lines = [ln.replace("**", "") for ln in self.where_lines(n)]
                    for ln in lines:
                        print("  " + ln)
                    self.popup = (f"Where to farm {n}", lines)
                self.say(f"Looking up where '{' '.join(args)}' comes from...")
                threading.Thread(target=show_where, daemon=True).start()
            elif cmd == "watch":
                for ln in self.watch_command(list(args)):
                    print("  " + ln.replace("**", "").replace("`", ""))
            elif cmd in ("week", "weekly"):
                if args and args[0].lower() in ("on", "off"):
                    s["weekly_report"] = args[0].lower() == "on"
                    save_settings(s)
                    self.say(f"Weekly Discord report (Sunday evening): {args[0].lower()}")
                else:
                    lines = week_report(LOG_DIR, goals=self.wiki_goal_list())
                    for ln in lines or ["No farming logged in the last 7 days."]:
                        print("  " + ln.replace("**", ""))
                    self.popup = ("Your week", [ln.replace("**", "") for ln in lines])
            elif cmd == "resetreminder":
                if args:
                    s["reset_reminder"] = 0 if args[0].lower() in ("off", "0") else max(1, int(args[0]))
                    save_settings(s)
                day, left = server_clock()
                self.say(f"Daily reset reminder: {str(s.get('reset_reminder')) + ' min before' if s.get('reset_reminder') else 'off'}"
                         f" - next reset in {fmt_time(left)} (midnight server time)  (resetreminder 15 | off)")
            elif cmd == "dropreactions":
                if args and args[0].lower() in ("on", "off"):
                    s["drop_reactions"] = args[0].lower() == "on"
                    save_settings(s)
                self.say(f"Drop box reactions in Discord: {'on' if s.get('drop_reactions', True) else 'off'}"
                         + ("" if self.reactions_on() or not s.get("drop_reactions", True)
                            else " (needs the bot + 'discordbot pair')") + "  (dropreactions on|off)")
            elif cmd == "dropadvice":
                mode = args[0].lower() if args else ""
                if mode in ("off", "on", "discord"):
                    s["drop_advice"] = mode
                    save_settings(s)
                self.say(f"Drop advice: {s.get('drop_advice', 'discord')}  (dropadvice off | on | discord)")
            elif cmd in ("need", "junk"):
                name = " ".join(args)
                if cmd == "need" and not name:
                    raise ValueError("need <item>, e.g. need Void Highlord (Class)")
                def show_need(n=name, c=cmd):
                    lines = self.need_lines(n) if c == "need" else self.junk_lines()
                    for ln in lines:
                        print("  " + ln)
                    self.popup = (f"Needed for {n}" if c == "need" else "Sellable items", lines)
                self.say(f"Building the merge list for '{name}' from the AQW Wiki..." if cmd == "need"
                         else "Checking your items against the AQW Wiki...")
                threading.Thread(target=show_need, daemon=True).start()
            elif cmd == "rates":
                days = int(args[0]) if args and args[0].isdigit() else 30
                item = " ".join(a for a in args if not (a.isdigit() and a is args[0]))
                lines = rate_lines(LOG_DIR, days, item)
                for ln in lines:
                    print(ln)
                self.popup = ("Drop rates", lines or ["No drops logged yet."])
                if not lines:
                    self.say("No drops logged" + (f" for '{item}'" if item else "") + f" in the last {days} days.")
            elif cmd == "compare":
                days = int(args[0]) if args else 14
                lines = compare_lines(LOG_DIR, days)
                for ln in lines:
                    print(ln)
                self.popup = (f"Class / room comparison - last {days} days", lines or ["No session logs yet."])
                # the table is printed above: the status line only (printing it again doubled a row)
                self.last_msg = lines[2].strip() if len(lines) > 2 else "No session logs yet."
                if not lines:
                    print(self.last_msg)
            elif cmd == "hotkey":
                action, key = args[0].lower(), args[1]
                if action not in DEFAULT_HOTKEYS or key_vk(key) is None:
                    raise ValueError(line)
                s["hotkeys"][action] = key.upper()
                set_hotkeys(s["hotkeys"])
                save_settings(s)
                self.say(f"Hotkey {action} = {key.upper()}")
            elif cmd == "hotkeys":
                self.say(" | ".join(f"{a} {hotkey_label(a, s['hotkeys'])}" for a in DEFAULT_HOTKEYS))
            elif cmd == "keymap":
                if args and args[0].lower() == "clear":
                    s["keymap"] = {}
                else:
                    for item in args:
                        logical, phys = item.split("=")
                        if logical not in SCAN_CODES or key_vk(phys) is None:
                            raise ValueError(item)
                        if phys.lower() == logical:
                            s["keymap"].pop(logical, None)
                        else:
                            s["keymap"][logical] = phys.lower()
                keymap.clear()
                keymap.update(s["keymap"])
                save_settings(s)
                self.say("Key map: " + (" ".join(f"{k}->{v}" for k, v in sorted(s["keymap"].items())) or "default (1-0)"))
            elif cmd == "window":
                w = s["window"]
                if args[0].lower() == "alpha":
                    w["alpha"] = max(0.3, min(1.0, float(args[1])))
                elif args[0].lower() in ("compact", "dark", "overlay", "topmost", "mini"):
                    w[args[0].lower()] = on_off[args[1].lower()]
                    self.say(f"Window: {args[0].lower()} {args[1].lower()}"
                             + (" (press 'Show tabs' at the top to get the tabs back)"
                                if args[0].lower() in ("compact", "overlay") and w[args[0].lower()] else "")
                             + (" (double-click the strip to go back)" if args[0].lower() == "mini"
                                and w["mini"] else ""))
                else:
                    raise ValueError(line)
                save_settings(s)
            elif cmd == "export":
                name = self.find(args[0]) if args else self.engine.name
                if not name:
                    raise ValueError(line)
                code = export_code(name, self.profiles[name])
                folder = HERE / "exports"
                folder.mkdir(exist_ok=True)
                path = folder / f"{name}.json"
                path.write_text(json.dumps({"name": name, "profile": self.profiles[name]}, indent=2), encoding="utf-8")
                self.export_code = code
                self.say(f"Exported {name} to exports\\{path.name}. Share code:\n{code}")
            elif cmd == "import":
                name, profile = import_payload(" ".join(args))
                self.profiles[name] = profile
                self.select(name)
                save_profiles(self.profiles, quiet=True)
                self.say(f"Imported profile {name}.")
                self.show()
            elif cmd == "autotune":
                self.start_autotune(float(args[0]) if args else 90)
            elif cmd == "report":
                path = build_report(live={"presses": dict(self.stats.presses), "downtime": self.downtime_text(),
                                          "hints": list(self.hints)})
                if path is None:
                    self.say("No session logs yet.")
                    return
                self.say(f"Report saved: {path}")
                try:
                    os.startfile(path)  # opens in your browser
                except OSError:
                    pass
            elif cmd == "stats":
                self.say(self.stats.summary() + (f" | log: {self.log.path.name}" if self.log.path else ""))
                extra = self.extra_stats()
                if extra:
                    print("  " + extra)
            elif cmd in ("doctor", "check"):
                self.run_doctor()
            elif cmd == "_checkdiscord":
                while not self.check_asks.empty():
                    ask = self.check_asks.get()
                    try:
                        ask["lines"] = self.doctor_discord(*self.doctor_lines())
                    finally:
                        ask["done"].set()
            elif cmd == "_firstcheck":
                # once per install, as soon as the game is up: a new player sees what works and what to fix
                s["setup_checked"] = time.strftime("%Y-%m-%d %H:%M") + f" (v{APP_VERSION})"
                save_settings(s)
                self.run_doctor(first=True)
            elif cmd == "ocr":
                sub = args[0].lower() if args else ""
                if sub == "forget":
                    with GLYPHS.lock:
                        GLYPHS.glyphs = []
                        GLYPHS.dirty = True
                    GLYPHS.save()
                    self.say("Forgot the learned digit shapes - they are learned again from the next reads.")
                elif sub == "undo":
                    got = GLYPHS.undo()
                    if got is None:
                        self.say("No number was changed by shape yet - nothing to undo.")
                        return
                    fix, n = got
                    GLYPHS.save()
                    self.say(f"Forgot {n} digit shape(s) behind '{fix['read']}' -> '{fix['used']}' ({fix['t']}); "
                             "they are learned again from the next reads.")
                elif sub == "samples" and len(args) > 1 and args[1].lower() in ("on", "off"):
                    s["ocr_samples"] = args[1].lower() == "on"
                    OCR_LOG.folder = (LOG_DIR / "ocr_samples") if s["ocr_samples"] else None
                    self.say(f"OCR sample pictures {'on' if s['ocr_samples'] else 'off'}.")
                else:
                    for ln in self.ocr_lines():
                        print("  " + ln)
            elif cmd == "trace":
                if args and args[0].lower() == "off":
                    self.trace_until = 0.0
                    self.say("Trace off.")
                    return
                secs = max(5.0, min(600.0, float(args[0]) if args else 60.0))
                LOG_DIR.mkdir(exist_ok=True)
                self.trace_t0 = time.monotonic()
                self.trace_until = self.trace_t0 + secs
                with open(LOG_DIR / "trace.txt", "w", encoding="utf-8") as f:
                    f.write(f"# trace {self.engine.name} {secs:g}s  {describe(self.engine.name, self.p)}\n"
                            "# key[icon(R ready/c cooldown) bright/ref, cd=cooldown not done, rule=blocked,"
                            " only=mana/safety limit, seconds since last use]\n")
                self.say(f"Tracing skill decisions for {secs:g}s -> logs/trace.txt")
            elif cmd == "why":
                st = self.bars.read(0)
                e, now = self.engine, time.monotonic()
                icons = (st or {}).get("ready") or {}
                print(f"[{e.name}] order {' '.join(e.p['rotation'])} | target {'yes' if (st or {}).get('target') else 'no'}"
                      f" | allowed keys {self.allowed_keys(st) or 'all'}")
                for key in e.p["rotation"]:
                    since = now - e.last_used.get(key, float("-inf"))
                    lv = self.bars.skills.levels.get(key)
                    ref = (self.bars.skills.ref_bright.get(key), self.bars.skills.ref_white.get(key))
                    print(f"  {key}: icon {'ready' if icons.get(key) else ('on cooldown' if key in icons else '?')}"
                          + (f" (bright {lv[0]:.1f}/{ref[0] or 0:.1f}, white {lv[1]:.2f}/{ref[1] or 0:.2f})" if lv else "")
                          + f" | cooldown done {'yes' if e._cooled(key, now, st) else 'no'}"
                          + f" | rules {'ok' if e._allowed(key, now, st) else 'block: ' + ' '.join(e.p.get('rules', {}).get(key, []))}"
                          + f" | last used {'never' if since == float('inf') else f'{since:.1f}s ago'}")
                self.say("why: see the lines above")
            elif cmd == "history":
                days = int(args[0]) if args else 7
                lines = history_lines(LOG_DIR, days)
                for ln in lines:
                    print(ln)
                self.popup = (f"History - last {days} days", lines or ["No session logs yet."])
                self.last_msg = lines[-1] if lines else "No session logs yet."
                if not lines:
                    print(self.last_msg)
            elif cmd == "want":
                wanted = s.setdefault("wanted", [])
                if not args or args[0].lower() == "list":
                    self.say("Wanted items: " + (", ".join(wanted) or "none (add one: want <item name>)"))
                    return
                if args[-1].lower() == "off":
                    name = " ".join(args[:-1])
                    if name.lower() in ("", "all"):
                        wanted.clear()
                    else:
                        wanted[:] = [w for w in wanted if w.lower() != name.lower()]
                    self.say("Wanted items: " + (", ".join(wanted) or "none"))
                else:
                    name = " ".join(args)
                    if name.lower() not in (w.lower() for w in wanted):
                        wanted.append(name)
                    self.say(f"Will beep + message when {name} drops. Wanted: {', '.join(wanted)}")
                save_settings(s)
            elif cmd == "mapprofile":
                maps = s.setdefault("map_profiles", {})
                if len(args) < 2:
                    raise ValueError("mapprofile <room> <setup> | mapprofile <room> off")
                room = args[0].lower().split("-")[0]
                if args[1].lower() == "off":
                    maps.pop(room, None)
                    self.say(f"Room {room}: no special setup")
                else:
                    name = self.find(args[1])
                    if not name:
                        raise ValueError(f"no setup called {args[1]}")
                    maps[room] = name
                    self.say(f"In room {room} the setup {name} is used")
                save_settings(s)
            elif cmd == "mapprofiles":
                maps = s.get("map_profiles", {})
                self.say("Room setups: " + (", ".join(f"{k} -> {v}" for k, v in maps.items()) or "none")
                         + f" | now in: {self.current_map or '?'}")
            elif cmd == "ondeath":
                if not args or args[0].lower() not in ("wait", "pause"):
                    raise ValueError("ondeath wait|pause")
                s["on_death"] = args[0].lower()
                save_settings(s)
                self.say("When you die: " + ("wait until you're back alive, then go on" if s["on_death"] == "wait"
                                             else "pause"))
            elif cmd == "noprogress":
                s["noprogress"] = 0 if args[0].lower() == "off" else max(0.0, float(args[0]))
                save_settings(s)
                self.say(f"Pause after {s['noprogress']:g} min without kills/drops" if s["noprogress"]
                         else "No-progress alarm off")
            elif cmd == "invmargin":
                s["invfull_margin"] = max(0, int(args[0]))
                save_settings(s)
                self.say(f"Warn when {s['invfull_margin']} or fewer inventory spaces are left")
            elif cmd == "quests":
                rows = self.quests.rows(self.stats.run_time())
                if not rows:
                    self.say("No quests seen yet - open the quest tracker in the game (it shows 'Current Quests').")
                for r in rows:
                    print(f"  {r['quest']}: {r['item']} {r['have']}/{r['need']}"
                          + (f" | {r['per_hour']:.0f}/h" if r["per_hour"] else "")
                          + (f" | done in ~{fmt_time(r['eta'])}" if r["eta"] else "")
                          + (" | READY to turn in" if r["ready"] else ""))
            elif cmd == "cds":
                print("Cooldowns, measured vs this setup:")
                for line in self.cdcheck_report():
                    print(line)
            elif cmd == "snap":
                frame = capture_game()
                if frame is None:
                    print("Couldn't take a picture of the game window (is it minimized?).")
                    return
                save_bmp(SNAPSHOT_FILE, frame)
                print(f"Saved {SNAPSHOT_FILE.name} ({frame.width}x{frame.height})")
            elif cmd == "rec":
                seconds = float(args[0]) if args else RECORD_SECONDS
                self.start_recording(seconds, RECORD_COUNTDOWN)
            elif cmd == "stop":
                if self.autotuner:
                    self.finish_autotune()
                else:
                    self.stop_recording()
            else:
                print(f"Unknown command '{cmd}'. Type 'help'.")
                return
            if cmd in PROFILE_COMMANDS:
                save_profiles(self.profiles, quiet=True)  # profile edits are kept automatically
        except (IndexError, ValueError, KeyError, OSError) as err:
            self.say(f"Couldn't do '{line[:60]}': {err}")

    def extra_stats(self) -> str:
        parts = []
        t = self.stats.run_time()
        if self.rates.xp:
            parts.append(f"XP {short_num(self.rates.xp)} ({short_num(self.stats.per_hour(self.rates.xp))}/h)")
        if self.rates.gold:
            parts.append(f"gold ~{short_num(self.rates.gold)} ({short_num(self.stats.per_hour(self.rates.gold))}/h)")
        if self.press_ok or self.press_missed:
            parts.append(f"presses landed {self.press_ok}/{self.press_ok + self.press_missed}")
        if self.map_deaths:
            parts.append("deaths by room: " + ", ".join(f"{k} {v}" for k, v in self.map_deaths.items()))
        if self.current_map:
            parts.append(f"room {self.current_map}")
        if self.downtime_text():
            parts.append(self.downtime_text())
        return " | ".join(parts) if t or parts else ""

    def strip_text(self) -> str:
        """One line for the info strip: kills, goal, gold, warnings."""
        parts = [f"Kills {self.stats.kills}" + (f" +{self.stats.aoe} AoE" if self.stats.aoe else "")
                 + f" ({self.stats.kills_per_hour():.0f}/h)"]
        waiting = [n for n in self.items.pending
                   if any(item_matches(w, n) for w in self.settings.get("wanted", []))]
        if waiting:
            parts.insert(0, f"WANTED in drop box: {waiting[0][:22]}")
        goals = self.settings.get("item_goals", {})
        if goals:
            goal, target = next(iter(goals.items()))
            name, have = self.items.progress(goal)
            rows = {r["name"]: r for r in self.items.rows(self.stats.run_time(), self.stats.kills, goals)}
            eta = rows.get(name or "", {}).get("eta")
            parts.append(f"{(name or goal)[:18]} {have}/{target}" + (f" ~{fmt_time(eta)}" if eta else ""))
        if self.rates.gold:
            parts.append(f"gold {short_num(self.stats.per_hour(self.rates.gold))}/h")
        ready = [r["quest"] for r in self.quests.rows(self.stats.run_time()) if r["ready"]]
        if ready:
            parts.append(f"quest ready: {ready[0][:16]}")
        if self.respawning:
            parts.append("DEAD - waiting")
        if self.pacer.extra:
            parts.append(f"slow +{self.pacer.extra:.1f}s")
        return " · ".join(parts)

    UPDATE_EVERY = 12 * 3600

    def update_loop(self) -> None:
        """Background: look for a newer release shortly after start, then every 12 hours."""
        for _ in range(300):              # 30 s: let the start settle first
            if self.quit:
                return
            time.sleep(0.1)
        while not self.quit:
            if self.settings.get("update_check", True):
                self.check_update(install=bool(self.settings.get("auto_update")), quiet=True)
            for _ in range(int(self.UPDATE_EVERY * 10)):
                if self.quit:
                    return
                time.sleep(0.1)

    def check_update(self, install: bool = False, quiet: bool = False) -> str:
        """Compare with the newest GitHub release; install it when asked (then restart). Returns what was said."""
        info = latest_release()
        if info is None:
            msg = "Couldn't reach GitHub to check for updates - try again later."
            if not quiet:
                self.say(msg)
            return msg
        if version_key(info["version"]) <= version_key(APP_VERSION):
            msg = f"You have the newest version ({APP_VERSION})."
            if not quiet:
                self.say(msg)
            return msg
        if not install:
            msg = (f"Update available: v{info['version']} (you have {APP_VERSION}). Type 'update' to install it"
                   + (" - or '!aqw update' on Discord." if self.settings.get("bot_token") else "."))
            self.say(msg)
            if getattr(self, "update_told", "") != info["version"]:
                self.update_told = info["version"]
                self.post(self.bot_text("\u2B06 Update available",
                                        [f"**v{info['version']}** is out (you have {APP_VERSION}).",
                                         "Type `update` in the helper or `!aqw update` here.",
                                         f"[What's new]({info['page']})" if info.get("page") else ""]))
            return msg
        if os.environ.get(CHILD_ENV) != "1":
            msg = ("Update found, but this copy wasn't started with a supervisor, so it can't restart "
                   "into the new version - start it normally and type 'update' again.")
            self.say(msg)
            return msg
        self.say(f"Installing v{info['version']} ...")
        ok, msg = install_update(info, HERE, FROZEN, Path(sys.executable) if FROZEN else None, say=self.say)
        self.say(msg)
        self.log.event("update", self.game_class, f"{APP_VERSION} -> {info['version']}: {msg}")
        if ok:
            self.restart = True
            self.quit = True
        return msg

    def ocr_lines(self, discord: bool = False) -> list[str]:
        """How well the screen reading does: OCR speed, digit shapes, corrections per area."""
        st = OCR.stats
        avg = st["ms"] / st["reads"] if st["reads"] else 0
        b = "**" if discord else ""
        out = [f"{b}OCR:{b} {st['reads']} reads, about {avg:.0f} ms each"
               + (f", {st['slow']} hung (restarted)" if st["slow"] else "")
               + (f", {st['errors']} errors" if st["errors"] else "")]
        known = GLYPHS.known()
        out.append(f"{b}Digit shapes:{b} " + (f"{known} learned ({len(GLYPHS.glyphs)} shapes)" if known
                                               else "still learning (needs a few drops / quest numbers)"))
        areas, recent = OCR_LOG.lines()
        out += [("\u2022 " if discord else "") + a for a in areas] or ["Nothing read yet."]
        if recent:
            out.append(f"{b}Latest corrections:{b}")
            out += [("\u2022 " if discord else "  ") + f"{t} {area}: '{r}' -> '{u}'"
                    + (f"  ({pic})" if pic and not discord else "") for t, area, r, u, pic in recent[-6:]]
        if GLYPHS.fixes:
            last = GLYPHS.fixes[-1]
            out.append(f"Last number fix '{last['read']}' -> '{last['used']}' wrong? "
                       + ("`!aqw ocr undo`" if discord else "'ocr undo'") + " forgets the shapes behind it.")
        if OCR_LOG.folder is not None and not discord:
            n = len(list(OCR_LOG.folder.glob("*.png"))) if OCR_LOG.folder.exists() else 0
            out.append(f"Pictures: {OCR_LOG.folder} ({n})")
        return out

    # -- skill info boxes: what each skill does -> order, rules, real cooldowns --
    def read_skills(self, apply: bool) -> bool:
        """Hover each skill icon, read its info box, save what was read in the setup. apply: also set the
        order / rules / cooldowns decided from it (made setups do this by themselves); else only show it."""
        got = hover_skill_tips()
        if isinstance(got, str):
            self.say(f"Couldn't read the skills: {got}.")
            return False
        infos = {k: i for k, lines in got.items() if (i := parse_skill_tip(lines or []))}
        if infos:   # a slot missed this time keeps what an earlier read found for it
            infos = {**(self.p.get("skill_info") or {}), **infos}
        if not any(k in infos for k in "2345"):
            self.say("Couldn't read the skills: no skill info box showed up (is the game showing your "
                     "skill bar?).")
            return False
        for i in infos.values():
            i["text"] = i.get("text", "")[:300]
        self.p["skill_info"] = infos
        self.log.event("skills_read", self.game_class,
                       "; ".join(f"{k} {i['name']} {i.get('cd') or '?'}s" for k, i in sorted(infos.items()))[:200])
        if apply:
            self.apply_skill_plan(infos)
        else:
            save_profiles(self.profiles, quiet=True)
            order, rules, cds, _ = plan_skills(infos)
            for ln in self.skills_lines():
                self.say("  " + ln)
            self.say(f"  Suggested from the info boxes: order {' '.join(order)}"
                     + (f", rules {' / '.join(k + ' ' + ' '.join(r) for k, r in rules.items())}" if rules else "")
                     + " - 'skills apply' uses it (this setup keeps its guide order until then).")
        return True

    def plan_is_ours(self) -> bool:
        """A made setup whose order is still the starting one or the last one decided from the skill info:
        safe to decide again. An order you changed yourself (or a built-in guide order) is kept."""
        p = self.p
        return bool(p.get("class_name")) and p.get("rotation") in (GENERIC_ORDER, p.get("skill_plan"))

    def apply_skill_plan(self, infos: dict) -> None:
        order, rules, cds, notes = plan_skills(infos)
        p = self.p
        unread = [k for k in p.get("rotation", []) if k in "2345" and k not in infos]
        if unread:
            # a skill whose box couldn't be read keeps being pressed (with the cooldown it had), never dropped
            order = order[:-1] + unread + order[-1:]
            notes = notes + [f"couldn't read skill {' '.join(unread)}: kept in the order with its old cooldown - "
                             "'skills read' tries again"]
        p["mode"] = "priority"
        p["rotation"] = order
        p["rules"] = rules
        p["cooldowns"].update(cds)
        for k in cds:
            p.get("cd_base", {}).pop(k, None)   # the game's own numbers replace any raised value
        p["skill_plan"] = order
        self.engine.reset()
        save_profiles(self.profiles, quiet=True)
        self.log.event("skills_plan", self.game_class, f"order {' '.join(order)} rules {rules}"[:200])
        for ln in self.skills_lines():
            self.say("  " + ln)
        self.say(f"{self.engine.name}: order {' '.join(order)} from the skill info, real cooldowns set. "
                 "Change it any time with 'rot' / 'if'.")
        for n in notes:
            self.say("  " + n)

    def skills_lines(self, discord: bool = False) -> list[str]:
        infos = self.p.get("skill_info") or {}
        if not infos:
            return ["No skill info for this setup yet - " + ("`!aqw skills read`" if discord else "'skills read'")
                    + " reads it from the game."]
        rules = self.p.get("rules", {})
        out = [("\u2022 " if discord else "") + skill_tip_line(k, infos[k], rules.get(k))
               for k in sorted(infos)]
        out.append(("**Order:** " if discord else "Order: ") + " ".join(self.p.get("rotation", [])))
        return out

    def doctor_lines(self) -> tuple[str, list[str]]:
        """One-shot check of everything the script needs -> (summary, lines starting 'OK' / '!!' with a
        fix for each problem / '..' for notes). Used by 'check' (terminal, window) and '!aqw check'."""
        out = []

        def line(ok: bool, text: str, fix: str = "") -> None:
            out.append(("  OK  " if ok else "  !!  ") + text + ("" if ok or not fix else f"  ->  {fix}"))

        hwnd = find_game_window()
        line(bool(hwnd), "Game window found" if hwnd else "Game window not found",
             f"open the game; its title must contain '{WINDOW_TITLE_CONTAINS}'")
        frame = None
        if hwnd:
            mini = bool(user32.IsIconic(hwnd))
            line(not mini, "Game is not minimized" if not mini else "Game is minimized",
                 "restore it (it may be behind other windows, just not minimized)")
            frame = capture_game()
            black = frame is None or not any(frame.pixel(x, y) != (0, 0, 0)
                                             for y in range(0, frame.height, max(1, frame.height // 16))
                                             for x in range(0, frame.width, max(1, frame.width // 16)))
            line(not black, f"Picture of the game OK ({frame.width}x{frame.height})" if not black
                 else "Picture of the game is black/empty", "don't minimize the game; turn off 'hardware "
                 "acceleration' in the launcher if it stays black")
        state = self.bars.read(0) if frame is not None else None
        hp_ok = bool(state) and state.get("hp") is not None and state.get("mp") is not None
        line(hp_ok, f"HP/MP bars read ({state.get('hp'):.0f}% / {state.get('mp'):.0f}%)" if hp_ok
             else "HP/MP bars not found", "be in the game (not on a loading/login screen); try 'calib show'")
        icons = (state or {}).get("ready")
        line(bool(icons), "Skill bar readable (ready: " + " ".join(k for k, v in (icons or {}).items() if v) + ")"
             if icons else "Skill bar not readable", "turn 'skillbar on'; in the game turn on the cooldown visualizer")
        if self.engine.icon_ignore:
            line(False, "Icon reading turned off for skill " + " ".join(sorted(self.engine.icon_ignore)),
                 "type 'skillbar off' then 'skillbar on' to try again")
        text = read_class_text(frame) if frame is not None else None
        abbr = match_class(text) if text else None
        made = None if abbr or not text else setup_for_class_name(text, self.profiles)
        if abbr or made:
            line(True, f"In-game class: {text} -> setup {abbr or made}"
                 + ("" if abbr else " (made for you" + (", from its skill info)"
                                                         if self.profiles[made].get("skill_info")
                                                         else "; 'skills read' decides its order)")))
        elif text and class_name_part(text):
            out.append(f"  ..  In-game class: {text} - no built-in setup; one is made for it in a few seconds"
                       + ("" if self.settings.get("autoclass", True) else " if 'autoclass on'"))
        else:
            line(False, f"Class name: {text or 'not read'}", "be in the game with your character on screen")
        t0 = time.monotonic()
        lines = OCR.read(frame, boxes=True) if frame is not None else None
        line(lines is not None, f"Text reading works ({len(lines or [])} lines in {time.monotonic() - t0:.1f}s)"
             if lines is not None else "Text reading (Windows OCR) not working",
             "needs Windows 10/11 with an English language pack; drops/quests can't be read without it")
        total = self.press_ok + self.press_missed
        if total >= 5:
            rate = self.press_ok / total
            line(rate >= 0.7, f"Key presses reach the game ({self.press_ok}/{total} showed up)",
                 "try 'send focus' with the game in front, or 'send bgchar'")
        else:
            out.append(f"  ..  Key presses: not enough data yet (fight for a minute, then type check again) "
                       f"- sending mode '{send_mode}'")
        p = self.p
        line(bool(p["rotation"]) or p["mode"] == "recorded", f"Setup {self.engine.name}: order "
             + " ".join(p["rotation"]), "set an order on the Order tab")
        if self.pacer.extra:
            out.append(f"  ..  Extra wait {self.pacer.extra:.1f}s because the game said 'slow down'")
        if self.inv_space:
            u, m = self.inv_space
            line(m - u > int(self.settings.get("invfull_margin", 3)), f"Inventory {u}/{m}", "make some space")
        problems = sum(1 for ln in out if ln.startswith("  !!"))
        summary = f"Setup check: {sum(1 for ln in out if ln.startswith('  OK'))} OK, {problems} problem(s)"
        return summary, out

    def run_doctor(self, first: bool = False) -> None:
        """'check' / 'doctor': print the setup check and show it in a window."""
        summary, out = self.doctor_lines()
        if first:
            print("First start: checking that everything works (type 'check' to run it again).")
        print(summary)
        for ln in out:
            print(ln)
        self.doctor_report = [summary] + out
        self.popup = ("Setup check", self.doctor_report)
        self.say(summary + ("" if not out or summary.endswith(" 0 problem(s)")
                            else " - see the lines above / the Setup check window"))

    @staticmethod
    def doctor_discord(summary: str, out: list[str]) -> list[str]:
        """The setup check as short phone lines: a mark, the text, and the fix on its own line."""
        lines = [f"**{summary}**"]
        for ln in out:
            mark, body = ln[:6].strip(), ln[6:]
            text, _, fix = body.partition("  ->  ")
            lines.append({"OK": "\u2705 ", "!!": "\u26A0\uFE0F "}.get(mark, "\u2022 ") + text)
            if fix:
                lines.append(f"\u2003\u21B3 {fix}")
        return lines

    # -- main loop --
    def wait(self, seconds: float) -> None:
        """Wait while still reacting to hotkeys, terminal commands, recording and auto-tune."""
        end = time.monotonic() + seconds
        while not self.quit:
            hit = check_hotkeys()
            if hit:
                self.on_hotkey(hit)
                return
            if not self.commands.empty():
                self.on_command(self.commands.get())
                return
            if self.recorder:
                self.recorder.poll()
                if self.recorder.expired():
                    self.say("Recording time is up.")
                    self.stop_recording()
                    return
            if self.autotuner:
                self.autotuner.recorder.poll()
                now = time.monotonic()
                if now - self.autotuner.last_sample >= 0.2:
                    self.autotuner.last_sample = now
                    self.autotuner.sample(self.bars.read(0.1))
                if self.autotuner.recorder.expired():
                    self.finish_autotune()
                    return
            if time.monotonic() >= end:
                return
            time.sleep(0.01)

    def tick(self) -> None:
        """One round of the main loop."""
        try:
            self.check_schedule()
        except Exception as err:   # a reminder must never stop the helper
            self.say(f"Reminder problem: {err!r}")
            self.schedule_next = time.monotonic() + 600
        busy = self.recorder or self.autotuner or self.calibrating
        if self.running and not busy and game_ready():
            state = self.bars.read() if self.bars.active() else None
            self.last_state = state
            self.track_target(state)
            self.verify_presses(state)
            if self.check_alarms(state) or self.check_limits() or self.safety(state) or self.check_buffs():
                return
            only = self.allowed_keys(state)
            if only == []:
                self.wait(0.3)
                return
            now = time.monotonic()
            if only == ["1"] and state and state.get("target") is False and self.no_target_since \
                    and now - self.no_target_since > 8:
                if now - self.last_idle_attack < 3.0:  # nothing around: don't spam (the game complains)
                    self.wait(0.3)
                    return
                self.last_idle_attack = now
            if now < self.trace_until:
                before = dict(self.engine.last_used)
                wait = self.engine.step(state, only)
                self.trace_step(state, only, before, wait)
                self.wait(wait)
            else:
                self.wait(self.engine.step(state, only))
            self.check_stuck(state, only)
            self.check_usage(state, only)
            return
        self._stuck_last = None
        now = time.monotonic()
        if self.bars.active() and not self.recorder and now - self._last_idle_read >= 2.0:
            self.last_state = self.bars.read(0.5)  # keep the window's display fresh while paused
            self._last_idle_read = now
        if self.running:
            self.check_limits()
        self.wait(0.2)

    def run(self) -> None:
        hk = self.settings["hotkeys"]
        print(f"Skill auto-presser {APP_VERSION}" + (" (exe)" if FROZEN else ""))
        print(f"  Profiles: {', '.join(self.profiles)}")
        print(f"  Game window: title contains '{WINDOW_TITLE_CONTAINS}' | send mode: {send_mode}"
              + (" (game can be in the background, not minimized)" if send_mode != "focus" else " (game must be active)"))
        print("  " + " | ".join(f"{hotkey_label(a, hk)} {a}" for a in DEFAULT_HOTKEYS))
        print(f"  New here? {hotkey_label('toggle', hk)} starts / pauses, 'check' tests your setup, "
              "'help' lists everything.\n")
        self.show()
        state = self.bars.read(0)
        self.last_state = state
        print("  " + self.state_text(state))
        print("  " + self.bars.describe())
        self.log.event("session", self.game_class, f"send={send_mode}")

        for vk in HOTKEYS:
            pressed(vk)  # clear stale key states
        threading.Thread(target=stdin_reader, args=(self.commands,), daemon=True).start()
        threading.Thread(target=self.reader_loop, daemon=True).start()
        threading.Thread(target=self.bot_loop, daemon=True).start()
        if os.environ.get("AQW_HELPER_OFFLINE") != "1":
            threading.Thread(target=self.update_loop, daemon=True).start()

        while not self.quit:
            self.tick()
        self.stats.set_running(False)
        self.items.save()
        GLYPHS.save()
        if self.downtime_text():
            self.log.event("downtime", self.game_class, self.downtime_text())
        summary = self.stats.summary()
        self.log.event("summary", self.game_class, summary)
        try:
            self.session_end_post(self.restart)
        except Exception:
            pass
        OCR.close()
        print("Session: " + summary + (f"\nLog: {self.log.path}" if self.log.path else ""))
        print("Quit.")


# ---------------- control window ----------------
MODE_LABELS = {"priority": "Smart - best ready skill first (recommended)",
               "rotation": "Fixed order - press keys in sequence",
               "recorded": "Replay my recording"}
SEND_LABELS = {"bg": "Background - game can be behind other windows",
               "bgchar": "Background, other method (if keys don't register)",
               "focus": "Only while the game window is in front"}
DEATH_LABELS = {"wait": "Wait until I'm back alive, then go on (recommended)",
                "pause": "Pause - I press Start again myself"}
NOTARGET_LABELS = {"attack": "Keep auto attacking", "wait": "Wait - press nothing",
                   "skills": "Keep using skills"}
RULE_HELP = """How rules work - leave the box empty to always allow the skill.
  hp<50   mp>30      your HP / MP in %
  thp<20             the enemy's HP in %
  after4             only right after skill 4
  every30            at most once every 30 seconds
  once               once per fight
  cycle8             only after 8 other skill presses (stacks)
  since4>15          15+ seconds after skill 4 was used
Several rules separated by spaces must all be true, e.g.  mp>40 every10"""


def run_gui(app: App, worker: threading.Thread) -> None:
    """Always-on-top control panel. Every change goes through the same commands as the terminal."""
    import tkinter as tk
    from tkinter import filedialog, ttk

    had_focus = user32.GetForegroundWindow()   # the game, usually: it gets the keyboard back below
    root = tk.Tk()
    root.title("AQW skills")
    opened = time.monotonic()
    # Keys you type in the game must never press a button here (space activates a focused button)
    root.bind_class("TButton", "<Key-space>", lambda _e: "break")
    root.bind_class("TButton", "<Key-Return>", lambda _e: "break")

    def give_focus_back() -> None:
        try:
            if had_focus and user32.IsWindow(had_focus) and had_focus != int(root.wm_frame(), 16):
                user32.SetForegroundWindow(had_focus)
        except (ValueError, tk.TclError):
            pass
    root.after(400, give_focus_back)

    def start_button() -> None:
        if time.monotonic() - opened < 2.0:
            return   # a click meant for the game, landing on the window as it appears
        post("toggle control window")
    style = ttk.Style(root)
    base_theme = style.theme_use()
    post = app.commands.put
    pad = {"padx": 4, "pady": 2}
    W = 260

    def win() -> dict:
        return app.settings["window"]  # looked up each time: 'reload' replaces the dict

    # ----- hover tips -----
    class Tip:
        def __init__(self, widget, text: str):
            self.widget, self.text, self.top, self.job = widget, text, None, None
            widget.bind("<Enter>", self.schedule, add="+")
            widget.bind("<Leave>", self.hide, add="+")
            widget.bind("<ButtonPress>", self.hide, add="+")

        def schedule(self, _e=None):
            self.hide()
            self.job = self.widget.after(450, self.show)

        def show(self):
            self.job = None
            x = self.widget.winfo_rootx() + 12
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 4
            self.top = tk.Toplevel(self.widget)
            self.top.wm_overrideredirect(True)
            self.top.attributes("-topmost", True)
            tk.Label(self.top, text=self.text, justify="left", background="#ffffe0", foreground="#000",
                     relief="solid", borderwidth=1, wraplength=340, font=("Segoe UI", 9),
                     padx=6, pady=4).pack()
            self.top.geometry(f"+{x}+{y}")

        def hide(self, _e=None):
            if self.job:
                self.widget.after_cancel(self.job)
                self.job = None
            if self.top:
                self.top.destroy()
                self.top = None

    def tip(widget, text: str):
        if text:
            Tip(widget, text)
        return widget

    # ----- unsaved-change tracking -----
    edit = {"loading": False, "dirty": set()}

    def mark(section: str):
        if not edit["loading"]:
            edit["dirty"].add(section)

    def tracked(var, section: str):
        var.trace_add("write", lambda *_a: mark(section))
        return var

    # ----- header (always visible) -----
    header = ttk.Frame(root)
    header.pack(fill="x", padx=6, pady=(6, 2))
    status = tk.StringVar()
    ttk.Label(header, textvariable=status, font=("Segoe UI", 11, "bold")).pack(anchor="w")
    strip_var = tk.StringVar()
    strip_label = ttk.Label(header, textvariable=strip_var, foreground="#2a6fdb")
    strip_label.pack(anchor="w")
    tip(strip_label, "Kills per hour, your first item goal, gold per hour and warnings. "
                     "Window tab -> 'Mini strip' shows only this line.")
    btns = ttk.Frame(header)
    btns.pack(fill="x", pady=2)
    start_text = tk.StringVar()
    tip(ttk.Button(btns, textvariable=start_text, command=start_button, width=12),
        "Start or pause pressing skills (same as the hotkey).").pack(side="left")
    tip(ttk.Button(btns, text="Record", command=lambda: post("rec"), width=8),
        "Record your own key presses for 60 seconds. Afterwards the mode switches to 'Replay my recording'."
        ).pack(side="left", padx=3)
    tip(ttk.Button(btns, text="Quit", command=lambda: post("quit"), width=6),
        "Save everything and close the script.").pack(side="left")
    tabs_text = tk.StringVar(value="Hide tabs")

    def toggle_tabs() -> None:
        w = win()
        if w.get("mini"):
            post("window mini off")
        if w.get("overlay"):
            post("window overlay off")
            post("window compact off")
        else:
            post(f"window compact {'off' if w.get('compact') else 'on'}")

    tip(ttk.Button(btns, textvariable=tabs_text, command=toggle_tabs, width=10),
        "Show or hide the settings tabs (compact view).").pack(side="left", padx=3)
    bars = tk.Canvas(header, width=W, height=66, highlightthickness=0, bg="#202020")
    bars.pack(pady=2)
    tip(bars, "Read live from the game screen: your HP, MP and the selected enemy's HP.")
    slots = tk.Canvas(header, width=W, height=34, highlightthickness=0, bg="#202020")
    slots.pack(pady=2)
    tip(slots, "Your skill bar: green = ready, grey = on cooldown, white border = last key pressed.")
    msg = tk.StringVar()
    msg_label = ttk.Label(header, textvariable=msg, wraplength=W + 120, foreground="#666")
    msg_label.pack(anchor="w")
    local_note = {"text": "", "until": 0.0}

    def note(text: str, seconds: float = 6.0) -> None:
        """A message from the window itself; shown instead of the script's last message for a few seconds."""
        local_note.update(text=text, until=time.monotonic() + seconds)
        msg.set(text)

    # ----- save bar (bottom) + tabs -----
    savebar = ttk.Frame(root)
    savebar.pack(side="bottom", fill="x", padx=6, pady=(0, 6))
    notebook = ttk.Notebook(root)
    notebook.pack(fill="both", expand=True, padx=6, pady=(2, 2))

    def tab(title: str, intro: str) -> ttk.Frame:
        frame = ttk.Frame(notebook, padding=6)
        notebook.add(frame, text=title)
        ttk.Label(frame, text=intro, wraplength=420, foreground="#777", justify="left").grid(
            row=0, column=0, columnspan=6, sticky="w", padx=4, pady=(0, 6))
        return frame

    def entry(parent, row, label, section, width=8, col=0, hint=""):
        tip(ttk.Label(parent, text=label), hint).grid(row=row, column=col, sticky="w", **pad)
        var = tracked(tk.StringVar(), section)
        tip(ttk.Entry(parent, textvariable=var, width=width), hint).grid(
            row=row, column=col + 1, sticky="w", **pad)
        return var

    def check(parent, row, label, section, col=0, hint=""):
        var = tracked(tk.BooleanVar(), section)
        tip(ttk.Checkbutton(parent, text=label, variable=var), hint).grid(
            row=row, column=col, columnspan=3, sticky="w", **pad)
        return var

    def choice(parent, row, label, labels: dict, width=40, hint="", section=None):
        """Drop-down that shows friendly text; .get_value() returns the internal value."""
        tip(ttk.Label(parent, text=label), hint).grid(row=row, column=0, sticky="w", **pad)
        var = tk.StringVar()
        if section:
            tracked(var, section)
        box = ttk.Combobox(parent, textvariable=var, values=list(labels.values()), state="readonly", width=width)
        tip(box, hint).grid(row=row, column=1, columnspan=5, sticky="w", **pad)
        reverse = {v: k for k, v in labels.items()}
        box.get_value = lambda: reverse.get(var.get(), var.get())
        box.set_value = lambda value: var.set(labels.get(value, value))
        return box

    def post_all(lines: list[str]) -> None:
        for line in lines:
            if line:
                post(line)

    # ===== Start tab =====
    t_start = tab("Start", "The everyday settings. Hover over anything for an explanation. "
                           "Drop-downs change right away; typed boxes are kept when you press Save changes.")
    tip(ttk.Label(t_start, text="Class"), "Which skill setup to use. 'Follow in-game class' (Safety tab) "
        "switches this automatically.").grid(row=1, column=0, sticky="w", **pad)
    class_var = tk.StringVar()
    class_box = ttk.Combobox(t_start, textvariable=class_var, state="readonly", width=40)
    class_box.grid(row=1, column=1, columnspan=5, sticky="w", **pad)
    tip(class_box, "Which skill setup to use. Variants like KE-DEF or DOT-AOE are other guide rotations.")
    class_names: dict[str, str] = {}

    def class_label(name: str) -> str:
        cls = app.profiles.get(name, {}).get("class") or ""
        full = CLASS_NAMES.get(cls)
        return f"{name}  -  {full}" if full and cls == name else (f"{name}  -  {full} variant" if full else name)

    class_box.bind("<<ComboboxSelected>>", lambda _e: post(f"class {class_names.get(class_var.get(), class_var.get())}"))
    guide_var = tk.StringVar()
    ttk.Label(t_start, textvariable=guide_var, wraplength=420, foreground="#2a6").grid(
        row=2, column=0, columnspan=6, sticky="w", **pad)
    mode_box = choice(t_start, 3, "How to pick skills", MODE_LABELS,
                      hint="Smart: presses the first skill in your order that is ready (uses the skill bar).\n"
                           "Fixed order: presses the keys in the exact sequence.\n"
                           "Replay my recording: repeats what you recorded with the Record button.")
    mode_box.bind("<<ComboboxSelected>>", lambda _e: post(f"mode {mode_box.get_value()}"))
    send_box = choice(t_start, 4, "Sending keys", SEND_LABELS,
                      hint="Background lets you use other windows while the game keeps fighting "
                           "(don't minimise the game). Use 'Only while in front' if background keys don't work.")
    send_box.bind("<<ComboboxSelected>>", lambda _e: post(f"send {send_box.get_value()}"))

    # shared with the Safety tab (same variables)
    hp_key = tracked(tk.StringVar(), "safety")
    hp_below = tracked(tk.StringVar(), "safety")
    hp_cd = tracked(tk.StringVar(), "safety")
    tip(ttk.Label(t_start, text="HP potion key"), "Key of your HP potion in the game (e.g. 6). Empty = no potions."
        ).grid(row=5, column=0, sticky="w", **pad)
    potrow = ttk.Frame(t_start)
    potrow.grid(row=5, column=1, columnspan=5, sticky="w", **pad)
    tip(ttk.Entry(potrow, textvariable=hp_key, width=4), "Key of your HP potion (empty = off).").pack(side="left")
    ttk.Label(potrow, text="  use when HP below").pack(side="left")
    tip(ttk.Entry(potrow, textvariable=hp_below, width=4), "Drink when your HP drops below this %.").pack(side="left", padx=2)
    ttk.Label(potrow, text="%").pack(side="left")

    tip(ttk.Label(t_start, text="Stop automatically"),
        "Pause by itself after a time (e.g. 30m, 1h30m) or a number of kills.").grid(row=6, column=0, sticky="w", **pad)
    lim = ttk.Frame(t_start)
    lim.grid(row=6, column=1, columnspan=5, sticky="w", **pad)
    timer_var, goal_var = tk.StringVar(value="30m"), tk.StringVar(value="200")
    ttk.Label(lim, text="after").pack(side="left")
    tip(ttk.Entry(lim, textvariable=timer_var, width=6), "Time, e.g. 45m or 1h30m.").pack(side="left", padx=2)
    ttk.Button(lim, text="Set", width=4, command=lambda: post(f"timer {timer_var.get()}")).pack(side="left")
    ttk.Label(lim, text="  or").pack(side="left")
    tip(ttk.Entry(lim, textvariable=goal_var, width=5), "Number of kills.").pack(side="left", padx=2)
    ttk.Label(lim, text="kills").pack(side="left")
    ttk.Button(lim, text="Set", width=4, command=lambda: post(f"killgoal {goal_var.get()}")).pack(side="left", padx=2)
    tip(ttk.Button(lim, text="Clear", width=5, command=lambda: (post("timer off"), post("killgoal off"))),
        "Remove both limits.").pack(side="left")
    # sounds: these act right away (no Save needed)
    tip(ttk.Label(t_start, text="Sounds"), "Beeps for goals, deaths, drops and alerts. Choose which events "
        "beep on the Safety tab.").grid(row=7, column=0, sticky="w", **pad)
    snd = ttk.Frame(t_start)
    snd.grid(row=7, column=1, columnspan=5, sticky="w", **pad)
    sound_on = tk.BooleanVar()
    tip(ttk.Checkbutton(snd, text="on", variable=sound_on,
                        command=lambda: post(f"sound {'on' if sound_on.get() else 'off'}")),
        "Switch all sounds on or off.").pack(side="left")
    ttk.Label(snd, text="  volume").pack(side="left")
    volume_var = tk.DoubleVar()
    volume_text = tk.StringVar()
    vol_scale = ttk.Scale(snd, from_=0, to=100, variable=volume_var, length=120,
                          command=lambda v: volume_text.set(f"{float(v):.0f}"))
    vol_scale.pack(side="left", padx=2)
    vol_drag = {"on": False}

    def vol_release(_e=None):
        vol_drag["on"] = False
        post(f"volume {volume_var.get():.0f}")

    vol_scale.bind("<ButtonPress-1>", lambda _e: vol_drag.update(on=True), add="+")
    vol_scale.bind("<ButtonRelease-1>", vol_release, add="+")
    tip(vol_scale, "Drag to change how loud the beeps are, then press Test.")
    ttk.Label(snd, textvariable=volume_text, width=3).pack(side="left")
    tip(ttk.Button(snd, text="Test", width=5, command=lambda: post("sound test")),
        "Play a test beep at this volume.").pack(side="left", padx=2)
    info = tk.StringVar()
    ttk.Label(t_start, textvariable=info, justify="left").grid(row=8, column=0, columnspan=6, sticky="w", **pad)

    # ===== Order tab =====
    t_rot = tab("Order", "Smart mode presses the first READY key from the top of this list. Fixed order presses "
                         "them top to bottom in sequence (a key can appear more than once).")
    rot_list = tk.Listbox(t_rot, height=7, width=8, exportselection=False)
    rot_list.grid(row=1, column=0, rowspan=4, sticky="n", **pad)
    tip(rot_list, "Click a key, then use Up / Down / Remove.")

    def move(delta: int) -> None:
        sel = rot_list.curselection()
        if not sel:
            return
        i, j = sel[0], sel[0] + delta
        if 0 <= j < rot_list.size():
            item = rot_list.get(i)
            rot_list.delete(i)
            rot_list.insert(j, item)
            rot_list.selection_set(j)
            mark("order")

    def remove_key() -> None:
        sel = rot_list.curselection()
        if sel:
            rot_list.delete(sel[0])
            mark("order")

    add_var = tk.StringVar(value="1")
    ttk.Button(t_rot, text="Up", width=7, command=lambda: move(-1)).grid(row=1, column=1, **pad)
    ttk.Button(t_rot, text="Down", width=7, command=lambda: move(1)).grid(row=2, column=1, **pad)
    ttk.Button(t_rot, text="Remove", width=7, command=remove_key).grid(row=3, column=1, **pad)
    add_row = ttk.Frame(t_rot)
    add_row.grid(row=4, column=1, columnspan=3, sticky="w", **pad)
    ttk.Combobox(add_row, textvariable=add_var, values=list(SCAN_CODES), width=3, state="readonly").pack(side="left")
    tip(ttk.Button(add_row, text="Add", width=5,
                   command=lambda: (rot_list.insert("end", add_var.get()), mark("order"))),
        "Add the chosen key to the end of the list.").pack(side="left", padx=2)
    gap_var = entry(t_rot, 5, "Wait between presses (s)", "order",
                    hint="Pause after each key. With 'Smart timing' on (Safety tab) and a readable skill bar, "
                         "the shorter smart wait is used instead.")
    opener_var = entry(t_rot, 6, "Start of each fight", "order", 12,
                       hint="Keys pressed first, in this order, when a new enemy is selected (e.g. 4 5). "
                            "Empty = none.")
    execute_var = entry(t_rot, 7, "Finisher keys", "order", 12,
                        hint="When the enemy is almost dead, only these keys are used (e.g. 2 1). Empty = off.")
    exbelow_var = entry(t_rot, 8, "...when enemy HP below %", "order",
                        hint="Enemy HP % at which the finisher keys take over.")
    boss_var = entry(t_rot, 9, "Long-fight keys (bosses)", "order", 12,
                     hint="When one enemy takes long to kill, only these keys are used, best first "
                          "(e.g. 3 4 5 2 1). Empty = off.")
    bossafter_var = entry(t_rot, 10, "...after a fight lasts (s)", "order",
                          hint="Seconds on the same enemy before the long-fight keys take over.")
    rbtn = ttk.Frame(t_rot)
    rbtn.grid(row=11, column=0, columnspan=4, sticky="w", **pad)
    tip(ttk.Button(rbtn, text="Auto-tune (watch me 90s)", command=lambda: post("autotune 90")),
        "Play normally for 90 seconds; the script measures the real cooldowns and the order you use, "
        "then saves them to this class.").pack(side="left")

    def guide_reset() -> None:
        post("guide reset")
        root.after(700, reload_profile_editors)

    tip(ttk.Button(rbtn, text="Reset to class guide", command=guide_reset),
        "Put back the built-in order, rules and cooldowns from the community class guide.").pack(side="left", padx=4)
    guide_var2 = tk.StringVar()
    ttk.Label(t_rot, textvariable=guide_var2, wraplength=420, foreground="#2a6").grid(
        row=12, column=0, columnspan=4, sticky="w", **pad)

    def load_rotation() -> None:
        p = app.p
        rot_list.delete(0, "end")
        for k in p["rotation"]:
            rot_list.insert("end", k)
        gap_var.set(f"{p['gap']:g}")
        opener_var.set(" ".join(p.get("opener", [])))
        execute_var.set(" ".join(p.get("execute", [])))
        exbelow_var.set(f"{p.get('execute_below', 20):g}")
        boss_var.set(" ".join(p.get("boss", [])))
        bossafter_var.set(f"{float(p.get('boss_after', 8)):g}")
        note = CLASS_NOTES.get(p.get("class") or "")
        guide_var.set(f"Guide: {note}" if note else "")
        guide_var2.set(guide_var.get())

    def apply_rotation() -> list[str]:
        keys = list(rot_list.get(0, "end"))
        return [f"rot {' '.join(keys)}" if keys else "",
                f"gap {gap_var.get()}",
                f"opener {opener_var.get().strip() or 'clear'}",
                f"execute {execute_var.get().strip() or 'clear'}",
                f"executebelow {exbelow_var.get()}",
                f"boss {boss_var.get().strip() or 'clear'}",
                f"bossafter {bossafter_var.get()}"]

    # ===== Rules tab =====
    t_sk = tab("Rules", "Cooldown = seconds before a skill can be used again (only needed when the skill bar "
                        "can't be read). Rules = when a skill is allowed.")
    for col, (text, hint) in enumerate([("Key", ""), ("Cooldown s", "Seconds between uses. Empty = 0."),
                                        ("Rules", "See the help below. Empty = always allowed.")]):
        tip(ttk.Label(t_sk, text=text, font=("Segoe UI", 9, "bold")), hint).grid(row=1, column=col, sticky="w", **pad)
    skill_rows = {}
    for r, key in enumerate(list(SCAN_CODES)[:6], start=2):
        ttk.Label(t_sk, text=key).grid(row=r, column=0, **pad)
        cd_v, rule_v = tracked(tk.StringVar(), "rules"), tracked(tk.StringVar(), "rules")
        ttk.Entry(t_sk, textvariable=cd_v, width=6).grid(row=r, column=1, **pad)
        tip(ttk.Entry(t_sk, textvariable=rule_v, width=24), "e.g. mp>40   hp>30   cycle8   since4>15"
            ).grid(row=r, column=2, sticky="w", **pad)
        ok_v = tk.StringVar()
        ok_label = ttk.Label(t_sk, textvariable=ok_v, width=22)
        ok_label.grid(row=r, column=3, sticky="w", **pad)

        def validate(*_a, rv=rule_v, ov=ok_v, lb=ok_label):
            bad = []
            for rule in rv.get().split():
                try:
                    parse_rule(rule)
                except ValueError:
                    bad.append(rule)
            ov.set(f"not understood: {' '.join(bad)}" if bad else ("ok" if rv.get().strip() else ""))
            lb.configure(foreground="#c22" if bad else "#2a6")

        rule_v.trace_add("write", validate)
        skill_rows[key] = (cd_v, rule_v, ok_v)
    ttk.Label(t_sk, text=RULE_HELP, justify="left", font=("Consolas", 9), foreground="#555").grid(
        row=9, column=0, columnspan=4, sticky="w", padx=4, pady=(8, 2))

    def load_skills() -> None:
        p = app.p
        for key, (cd_v, rule_v, _ok) in skill_rows.items():
            cd = p["cooldowns"].get(key)
            cd_v.set("" if cd is None else f"{cd:g}")
            rule_v.set(" ".join(p.get("rules", {}).get(key, [])))

    def bad_rules() -> list[str]:
        return [f"key {k}" for k, (_c, _r, ok_v) in skill_rows.items() if ok_v.get().startswith("not")]

    def apply_skills() -> list[str]:
        lines = []
        for key, (cd_v, rule_v, _ok) in skill_rows.items():
            lines.append(f"cd {key}={cd_v.get().strip() or 0}")
            rules = rule_v.get().strip()
            lines.append(f"if {key} {rules}" if rules else f"if {key} clear")
        return lines

    # ===== Safety tab =====
    t_sf = tab("Safety", "Potions, pausing and how the script reacts to the game.")
    tip(ttk.Label(t_sf, text="HP potion key"), "Key of your HP potion (empty = off).").grid(row=1, column=0, sticky="w", **pad)
    ttk.Entry(t_sf, textvariable=hp_key, width=4).grid(row=1, column=1, sticky="w", **pad)
    ttk.Label(t_sf, text="below %").grid(row=1, column=2, sticky="w", **pad)
    ttk.Entry(t_sf, textvariable=hp_below, width=4).grid(row=1, column=3, sticky="w", **pad)
    tip(ttk.Label(t_sf, text="at most every s"), "Potion cooldown in seconds.").grid(row=1, column=4, sticky="w", **pad)
    ttk.Entry(t_sf, textvariable=hp_cd, width=4).grid(row=1, column=5, sticky="w", **pad)
    mp_key = entry(t_sf, 2, "MP potion key", "safety", 4, hint="Key of your MP potion (empty = off).")
    mp_below = entry(t_sf, 2, "below %", "safety", 4, 2)
    mp_cd = entry(t_sf, 2, "at most every s", "safety", 4, 4)
    pause_hp = entry(t_sf, 3, "Pause if HP below %", "safety", 4,
                     hint="Stop pressing (and alert) when your HP gets this low. 0 = never.")
    ms_low = entry(t_sf, 4, "Save mana below MP %", "safety", 4,
                   hint="When MP drops below this, only auto attack until MP is back up. 0 = off.")
    ms_high = entry(t_sf, 4, "...until MP %", "safety", 4, 2)
    notarget_box = choice(t_sf, 5, "No enemy selected", NOTARGET_LABELS, width=26, section="safety",
                          hint="What to do when no enemy is targeted.")
    talert = entry(t_sf, 6, "Alert after no enemy for s", "safety", 4,
                   hint="Beep / Discord message if nothing is targeted this long. 0 = off.")
    smartgap = entry(t_sf, 7, "Smart timing wait (s)", "safety", 4,
                     hint="With smart timing: the short wait after each press when the skill bar is readable.")
    death_box = choice(t_sf, 8, "When you die", DEATH_LABELS, width=40, section="safety",
                       hint="Wait: press nothing while dead, go on by itself once your HP is back (walk back "
                            "to the fight yourself). Pause: stop until you press Start.")
    noprog = entry(t_sf, 9, "Pause if no kills/drops for min", "safety", 4,
                   hint="Pause + alert when nothing was killed or dropped for this many minutes "
                        "(stuck, lagged out, wrong room). 0 = off.")
    flag_info = [("smart", "Smart timing", "Press as soon as the skill bar shows a skill is ready."),
                 ("skillbar", "Read skill bar", "Look at the skill icons to see which skills are ready "
                                                "(turn on the cooldown visualizer in the game)."),
                 ("autoclass", "Follow in-game class", "Read your class name in the game and switch setups."),
                 ("drops", "Read item drops", "Read the drop pop-up and count items (for item goals)."),
                 ("learn_cd", "Learn real cooldowns", "Read the countdown numbers on the skill bar and keep "
                                                      "each skill's real cooldown (haste included) in the setup."),
                 ("verify_presses", "Check presses land", "Check each skill press shows up on the skill bar; "
                                                          "retry once and warn if keys get lost."),
                 ("disconnect_pause", "Pause on disconnect", "Pause + alert when the game shows a disconnect / "
                                                             "server screen or your HP bar is gone for a minute.")]
    flags = {name: check(t_sf, 10 + i // 2, label, "safety", (i % 2) * 3, hint)
             for i, (name, label, hint) in enumerate(flag_info)}
    tip(ttk.Label(t_sf, text="Beep for", font=("Segoe UI", 9, "bold")),
        "Which events make a sound (changes right away). Volume and the main switch are on the Start tab."
        ).grid(row=14, column=0, sticky="w", padx=4, pady=(8, 2))
    ev_frame = ttk.Frame(t_sf)
    ev_frame.grid(row=15, column=0, columnspan=6, sticky="w", **pad)
    event_vars = {}
    for i, (kind, label) in enumerate(SOUND_EVENTS.items()):
        var = tk.BooleanVar()
        ttk.Checkbutton(ev_frame, text=label, variable=var,
                        command=lambda k=kind, v=var: post(f"soundevent {k} {'on' if v.get() else 'off'}")
                        ).grid(row=i // 4, column=i % 4, sticky="w", padx=(0, 8))
        event_vars[kind] = var

    def load_safety() -> None:
        s = app.settings
        hp_key.set(s["potion_key"]), hp_below.set(f"{s['potion_below']:g}"), hp_cd.set(f"{s['potion_cd']:g}")
        mp_key.set(s["mp_potion_key"]), mp_below.set(f"{s['mp_potion_below']:g}"), mp_cd.set(f"{s['mp_potion_cd']:g}")
        pause_hp.set(f"{s['pause_below']:g}")
        ms_low.set(f"{s['manasave_low']:g}"), ms_high.set(f"{s['manasave_high']:g}")
        notarget_box.set_value(s["notarget"])
        talert.set(f"{s['target_alert']:g}"), smartgap.set(f"{s['smart_gap']:g}")
        death_box.set_value(s.get("on_death", "wait"))
        noprog.set(f"{float(s.get('noprogress') or 0):g}")
        for name, var in flags.items():
            var.set(bool(s[name]))

    def apply_safety() -> list[str]:
        low = ms_low.get().strip()
        return ([f"potion {hp_key.get()} {hp_below.get()} {hp_cd.get()}" if hp_key.get().strip() else "potion off",
                 f"mppotion {mp_key.get()} {mp_below.get()} {mp_cd.get()}" if mp_key.get().strip() else "mppotion off",
                 f"pausehp {pause_hp.get() or 0}",
                 f"manasave {low} {ms_high.get()}" if low and float(low or 0) > 0 else "manasave off",
                 f"notarget {notarget_box.get_value()}", f"targetalert {talert.get() or 0}",
                 f"smartgap {smartgap.get()}", f"ondeath {death_box.get_value()}",
                 f"noprogress {noprog.get().strip() or 0}"]
                + [f"{name} {'on' if var.get() else 'off'}" for name, var in flags.items()])

    # ===== Farming tab =====
    t_fm = tab("Farming", "Timed buffs and item goals are added right away. The Discord link is kept with Save changes.")
    tip(ttk.Label(t_fm, text="Timed buffs", font=("Segoe UI", 9, "bold")),
        "Press a key on a timer, e.g. an elixir every 10 minutes.").grid(row=1, column=0, columnspan=4, sticky="w", **pad)
    buff_list = tk.Listbox(t_fm, height=3, width=30)
    buff_list.grid(row=2, column=0, columnspan=4, sticky="w", **pad)
    bkey, bevery = tk.StringVar(value="7"), tk.StringVar(value="10m")
    brow = ttk.Frame(t_fm)
    brow.grid(row=3, column=0, columnspan=4, sticky="w", **pad)
    ttk.Label(brow, text="key").pack(side="left")
    ttk.Combobox(brow, textvariable=bkey, values=list(SCAN_CODES), width=3, state="readonly").pack(side="left", padx=2)
    ttk.Label(brow, text="every").pack(side="left")
    tip(ttk.Entry(brow, textvariable=bevery, width=6), "e.g. 10m, 30m, 1h").pack(side="left", padx=2)
    ttk.Button(brow, text="Add", width=5, command=lambda: post(f"buff {bkey.get()} {bevery.get()}")).pack(side="left")
    tip(ttk.Button(brow, text="Remove", width=7, command=lambda: post(f"buff {bkey.get()} off")),
        "Removes the buff for the chosen key.").pack(side="left", padx=2)
    tip(ttk.Label(t_fm, text="Item goals", font=("Segoe UI", 9, "bold")),
        "Pause when the drop pop-up shows this many of an item (needs 'Read item drops').").grid(
        row=4, column=0, columnspan=4, sticky="w", **pad)
    goal_list = tk.Listbox(t_fm, height=3, width=30)
    goal_list.grid(row=5, column=0, columnspan=4, sticky="w", **pad)
    gname, gqty = tk.StringVar(), tk.StringVar(value="50")
    grow = ttk.Frame(t_fm)
    grow.grid(row=6, column=0, columnspan=4, sticky="w", **pad)
    tip(ttk.Entry(grow, textvariable=gname, width=18), "Item name, e.g. Bonecastle Token").pack(side="left")
    ttk.Label(grow, text="x").pack(side="left")
    ttk.Entry(grow, textvariable=gqty, width=4).pack(side="left", padx=2)
    ttk.Button(grow, text="Add", width=5,
               command=lambda: gname.get().strip() and post(f"itemgoal {gname.get().strip()} {gqty.get()}")).pack(side="left")
    ttk.Button(grow, text="Remove", width=7,
               command=lambda: gname.get().strip() and post(f"itemgoal {gname.get().strip()} off")).pack(side="left", padx=2)

    def pick_goal(_e=None):
        sel = goal_list.curselection()
        if sel:
            name, _, qty = goal_list.get(sel[0]).rpartition(" x")
            gname.set(name), gqty.set(qty)

    goal_list.bind("<<ListboxSelect>>", pick_goal)
    tip(ttk.Label(t_fm, text="Items this session", font=("Segoe UI", 9, "bold")),
        "Got = received this session (drop notices + drop box). Box = waiting in the drop box. "
        "Have = what you hold (inventory + bank), updated whenever you open your inventory or bank "
        "in the game. Time left = until the goal at the current rate.").grid(
        row=7, column=0, columnspan=4, sticky="w", **pad)
    item_cols = [("item", "Item", 150), ("kind", "Type", 62), ("got", "Got", 40), ("rate", "/hour", 46),
                 ("box", "Box", 36), ("have", "Have", 62), ("goal", "Goal", 40), ("eta", "Time left", 62)]
    item_table = ttk.Treeview(t_fm, columns=[c for c, _, _ in item_cols], show="headings", height=5)
    for col, title, width in item_cols:
        item_table.heading(col, text=title)
        item_table.column(col, width=width, anchor="w" if col == "item" else "center", stretch=False)
    item_table.grid(row=8, column=0, columnspan=4, sticky="w", **pad)
    drops_text = tk.StringVar()
    ttk.Label(t_fm, textvariable=drops_text, justify="left", foreground="#777", wraplength=420).grid(
        row=11, column=0, columnspan=4, sticky="w", **pad)
    hook = entry(t_fm, 9, "Discord webhook link", "farming", 30,
                 hint="Paste a Discord channel webhook URL to get messages for goals, deaths and the timer. "
                      "Empty = off.")
    tip(ttk.Button(t_fm, text="Send test message", command=lambda: post("webhook test")),
        "Sends a test message to the saved webhook.").grid(row=10, column=1, sticky="w", **pad)
    ping_var = entry(t_fm, 12, "Ping on Discord", "farming", 22,
                     hint="Who each alert pings: a role ID (Discord: Developer Mode on, right-click the role > "
                          "Copy Role ID), @here, @everyone or user:<id>. Empty = no ping.")
    summary_var = entry(t_fm, 13, "Discord summary every (min)", "farming",
                        hint="A summary (kills, drops, goals) to Discord every this many minutes, without a ping. "
                             "Empty = off.")
    tip(ttk.Button(t_fm, text="Send summary now", command=lambda: post("summary now")),
        "Sends the current summary (since the last one) to Discord right away, without a ping.").grid(
        row=14, column=1, sticky="w", **pad)

    # ===== Loot & quests tab =====
    t_lq = tab("Loot", "Wanted items beep (and message Discord) the moment they drop. Quests are read from the "
                       "game's quest tracker - keep it open. These change right away.")
    tip(ttk.Label(t_lq, text="Wanted items", font=("Segoe UI", 9, "bold")),
        "Rare drops you don't want to miss: a loud beep + Discord message when one shows up in a pop-up "
        "or the drop box.").grid(row=1, column=0, columnspan=4, sticky="w", **pad)
    want_list = tk.Listbox(t_lq, height=3, width=30)
    want_list.grid(row=2, column=0, columnspan=4, sticky="w", **pad)
    want_name = tk.StringVar()
    wrow = ttk.Frame(t_lq)
    wrow.grid(row=3, column=0, columnspan=4, sticky="w", **pad)
    tip(ttk.Entry(wrow, textvariable=want_name, width=24), "Item name (part of the name is enough)").pack(side="left")
    ttk.Button(wrow, text="Add", width=5,
               command=lambda: want_name.get().strip() and post(f"want {want_name.get().strip()}")).pack(side="left", padx=2)
    ttk.Button(wrow, text="Remove", width=7,
               command=lambda: want_name.get().strip() and post(f"want {want_name.get().strip()} off")).pack(side="left")
    want_list.bind("<<ListboxSelect>>", lambda _e: want_list.curselection()
                   and want_name.set(want_list.get(want_list.curselection()[0])))
    bag_var = tk.StringVar()
    brow2 = ttk.Frame(t_lq)
    brow2.grid(row=4, column=0, columnspan=4, sticky="w", pady=(6, 2), padx=4)
    ttk.Label(brow2, textvariable=bag_var).pack(side="left")
    margin_var = tk.StringVar()
    ttk.Label(brow2, text="   warn at").pack(side="left")
    tip(ttk.Entry(brow2, textvariable=margin_var, width=3), "Warn when this few spaces are left.").pack(side="left", padx=2)
    ttk.Label(brow2, text="spaces left").pack(side="left")
    ttk.Button(brow2, text="Set", width=4, command=lambda: post(f"invmargin {margin_var.get() or 3}")).pack(side="left", padx=2)
    tip(ttk.Label(t_lq, text="Quests", font=("Segoe UI", 9, "bold")),
        "From the in-game quest tracker ('Current Quests'). A beep when a quest is ready to turn in "
        "(you turn it in yourself).").grid(row=5, column=0, columnspan=4, sticky="w", **pad)
    quest_cols = [("quest", "Quest", 120), ("item", "Needs", 150), ("have", "Have", 60), ("rate", "/hour", 46),
                  ("eta", "Time left", 62), ("ready", "", 50)]
    quest_table = ttk.Treeview(t_lq, columns=[c for c, _, _ in quest_cols], show="headings", height=4)
    for col, title, width in quest_cols:
        quest_table.heading(col, text=title)
        quest_table.column(col, width=width, anchor="w" if col in ("quest", "item") else "center", stretch=False)
    quest_table.grid(row=6, column=0, columnspan=4, sticky="w", **pad)
    rates_var = tk.StringVar()
    ttk.Label(t_lq, textvariable=rates_var, justify="left", foreground="#777", wraplength=480).grid(
        row=7, column=0, columnspan=4, sticky="w", **pad)

    # ===== Keys tab =====
    t_k = tab("Keys", "Keyboard shortcuts (work while the game is in front), and which game key each skill "
                      "number really presses - change those only if your game uses other keys.")
    ttk.Label(t_k, text="Shortcuts", font=("Segoe UI", 9, "bold")).grid(row=1, column=0, columnspan=2, sticky="w", **pad)
    hotkey_hints = {"toggle": "Start / pause", "quit": "Quit the script", "faster": "Shorter wait between presses",
                    "slower": "Longer wait between presses", "next_profile": "Switch to the next class setup",
                    "record": "Start / stop recording", "mark": "Mark the end of a recorded loop"}
    hk_vars = {act: entry(t_k, i + 2, act.replace("_", " "), "keys", 6, hint=hotkey_hints.get(act, "") +
                          " (e.g. F8, F5, Pause)") for i, act in enumerate(DEFAULT_HOTKEYS)}
    ttk.Label(t_k, text="Skill -> game key", font=("Segoe UI", 9, "bold")).grid(row=1, column=2, columnspan=2, sticky="w", **pad)
    km_vars = {k: entry(t_k, i + 2, f"skill {k}", "keys", 4, 2, hint=f"Game key pressed for skill {k}.")
               for i, k in enumerate(list(SCAN_CODES)[:7])}

    def load_keys() -> None:
        for act, var in hk_vars.items():
            var.set(hotkey_label(act, app.settings["hotkeys"]))
        for k, var in km_vars.items():
            var.set(app.settings["keymap"].get(k, k))

    def apply_keys() -> list[str]:
        return ([f"hotkey {act} {var.get().strip()}" for act, var in hk_vars.items() if var.get().strip()]
                + ["keymap " + " ".join(f"{k}={var.get().strip()}" for k, var in km_vars.items() if var.get().strip())])

    # ===== Profiles tab =====
    t_pf = tab("Profiles", "Copy a class setup under a new name, or share setups as a code or file.")
    new_name = tk.StringVar()
    tip(ttk.Label(t_pf, text="New setup name"), "Copies the current setup under this name, e.g. VHL-boss."
        ).grid(row=1, column=0, sticky="w", **pad)
    ttk.Entry(t_pf, textvariable=new_name, width=12).grid(row=1, column=1, sticky="w", **pad)
    ttk.Button(t_pf, text="Create copy", command=lambda: new_name.get().strip() and post(f"new {new_name.get().strip()}")
               ).grid(row=1, column=2, **pad)
    code_var = tk.StringVar()
    tip(ttk.Label(t_pf, text="Share code"), "Paste a code from someone else and press Import code.").grid(
        row=2, column=0, sticky="w", **pad)
    ttk.Entry(t_pf, textvariable=code_var, width=30).grid(row=2, column=1, columnspan=3, sticky="w", **pad)
    prow = ttk.Frame(t_pf)
    prow.grid(row=3, column=0, columnspan=4, sticky="w", **pad)

    def do_export() -> None:
        post("export")

        def copy_when_ready(tries=20):
            if app.export_code:
                code_var.set(app.export_code)
                root.clipboard_clear()
                root.clipboard_append(app.export_code)
                note("Share code copied to the clipboard (file in exports\\).")
                app.export_code = ""
            elif tries:
                root.after(100, copy_when_ready, tries - 1)
        app.export_code = ""
        root.after(100, copy_when_ready)

    def do_import_file() -> None:
        path = filedialog.askopenfilename(title="Import profile", filetypes=[("Profile", "*.json")])
        if path:
            post(f"import {path}")

    tip(ttk.Button(prow, text="Export current", command=do_export),
        "Makes a share code (copied to the clipboard) and a file in the exports folder.").pack(side="left")
    ttk.Button(prow, text="Import code", command=lambda: code_var.get().strip() and post(f"import {code_var.get().strip()}")
               ).pack(side="left", padx=4)
    ttk.Button(prow, text="Import file", command=do_import_file).pack(side="left")
    tip(ttk.Label(t_pf, text="Setup per room", font=("Segoe UI", 9, "bold")),
        "Use a setup automatically when you join a room (read from 'You joined \"room-1234\"' in chat). "
        "Use a setup of the same class, or 'Follow in-game class' switches it back.").grid(
        row=4, column=0, columnspan=4, sticky="w", pady=(10, 2), padx=4)
    room_now = tk.StringVar()
    ttk.Label(t_pf, textvariable=room_now, foreground="#777").grid(row=5, column=0, columnspan=4, sticky="w", **pad)
    map_list = tk.Listbox(t_pf, height=3, width=34)
    map_list.grid(row=6, column=0, columnspan=4, sticky="w", **pad)
    mrow = ttk.Frame(t_pf)
    mrow.grid(row=7, column=0, columnspan=4, sticky="w", **pad)
    room_var, room_setup = tk.StringVar(), tk.StringVar()
    ttk.Label(mrow, text="room").pack(side="left")
    tip(ttk.Entry(mrow, textvariable=room_var, width=14), "Room name without the number, e.g. ultradage").pack(side="left", padx=2)
    ttk.Label(mrow, text="setup").pack(side="left")
    room_box = ttk.Combobox(mrow, textvariable=room_setup, width=10, state="readonly")
    room_box.pack(side="left", padx=2)
    ttk.Button(mrow, text="Add", width=5, command=lambda: room_var.get().strip() and room_setup.get()
               and post(f"mapprofile {room_var.get().strip()} {room_setup.get()}")).pack(side="left")
    ttk.Button(mrow, text="Remove", width=7, command=lambda: room_var.get().strip()
               and post(f"mapprofile {room_var.get().strip()} off")).pack(side="left", padx=2)

    def pick_room(_e=None):
        sel = map_list.curselection()
        if sel:
            room, _, setup = map_list.get(sel[0]).partition(" -> ")
            room_var.set(room), room_setup.set(setup)

    map_list.bind("<<ListboxSelect>>", pick_room)

    # ===== Files tab =====
    t_files = tab("Files", "Everything is stored in plain files next to the script. Open one to read or edit it "
                           "(Notepad), save it, then press 'Reload from disk'.")

    def open_path(path: Path, notepad: bool = False) -> None:
        try:
            if notepad:
                if not path.exists():
                    post("save")
                    root.after(500, lambda: open_path(path, True))
                    return
                subprocess.Popen(["notepad.exe", str(path)])
            else:
                path.mkdir(parents=True, exist_ok=True)
                os.startfile(path)
        except OSError as err:
            note(f"Couldn't open {path}: {err}")

    file_rows = [("Class setups", lambda: PROFILES_FILE, True, "Orders, cooldowns, rules and recordings for every class."),
                 ("Settings", lambda: SETTINGS_FILE, True, "Potions, safety, keys, window, goals, webhook."),
                 ("Session logs", lambda: LOG_DIR, False, "One CSV per session: kills, drops, deaths, potions."),
                 ("Exports", lambda: HERE / "exports", False, "Shared setups (from Export current).")]
    for i, (label, get_path, notepad, hint) in enumerate(file_rows, start=1):
        tip(ttk.Label(t_files, text=label, font=("Segoe UI", 9, "bold")), hint).grid(row=i, column=0, sticky="w", **pad)
        ttk.Label(t_files, text=get_path().name, foreground="#777").grid(row=i, column=1, sticky="w", **pad)
        tip(ttk.Button(t_files, text="Open", width=7, command=lambda g=get_path, n=notepad: open_path(g(), n)),
            hint).grid(row=i, column=2, sticky="w", **pad)
    frow = ttk.Frame(t_files)
    frow.grid(row=6, column=0, columnspan=4, sticky="w", pady=(10, 2), padx=4)
    tip(ttk.Button(frow, text="Save everything now", command=lambda: post("save")),
        "Write the current setups and settings to the files.").pack(side="left")

    def reload_from_disk() -> None:
        post("reload")
        root.after(800, reload_all)

    tip(ttk.Button(frow, text="Reload from disk", command=reload_from_disk),
        "Read both files again after editing them by hand. If a file has a mistake nothing changes "
        "and the message line says what's wrong.").pack(side="left", padx=4)
    tip(ttk.Button(frow, text="Stats report", command=lambda: post("report")),
        "Builds an HTML page with kills per hour, classes and sessions, and opens it.").pack(side="left")
    frow2 = ttk.Frame(t_files)
    frow2.grid(row=8, column=0, columnspan=4, sticky="w", pady=(4, 2), padx=4)
    tip(ttk.Button(frow2, text="Check setup (doctor)", command=lambda: post("doctor")),
        "Checks the game window, picture, HP/MP bars, skill bar, text reading and key sending, "
        "and says how to fix anything that's wrong.").pack(side="left")
    tip(ttk.Button(frow2, text="History", command=lambda: post("history 14")),
        "Kills, running time, deaths and top drops per day (last 14 days).").pack(side="left", padx=4)
    ttk.Label(t_files, text=f"Folder: {HERE}", foreground="#777", wraplength=420).grid(
        row=7, column=0, columnspan=4, sticky="w", **pad)

    # ===== Window tab =====
    t_w = tab("Window", "How this control window looks. These change right away.")
    wflags = {}
    for i, (name, label, hint) in enumerate(
            [("dark", "Dark theme", ""),
             ("topmost", "Always on top", "Keep this window above the game."),
             ("compact", "Compact (hide tabs)", "Show only the bars and buttons. The 'Show tabs' button at "
                                                "the top brings the tabs back."),
             ("overlay", "Overlay (no frame)", "Borderless; drag to move, double-click to go back to normal."),
             ("mini", "Mini strip (only the info line)", "A tiny borderless line on top of the game: kills/hour, "
                                                         "item goal, gold, warnings. Double-click it to go back.")]):
        var = tk.BooleanVar()
        tip(ttk.Checkbutton(t_w, text=label, variable=var), hint).grid(row=i + 1, column=0, columnspan=2, sticky="w", **pad)
        wflags[name] = var
    ttk.Label(t_w, text="Opacity").grid(row=6, column=0, sticky="w", **pad)
    alpha_var = tk.DoubleVar()
    ttk.Scale(t_w, from_=0.3, to=1.0, variable=alpha_var, length=150,
              command=lambda v: post(f"window alpha {float(v):.2f}")).grid(row=6, column=1, sticky="w", **pad)
    for name, var in wflags.items():
        var.trace_add("write", lambda *_a, n=name, v=var: bool(v.get()) != bool(win().get(n))
                      and post(f"window {n} {'on' if v.get() else 'off'}"))

    # ===== save bar =====
    save_state = tk.StringVar()
    save_label = ttk.Label(savebar, textvariable=save_state)

    def reload_profile_editors() -> None:
        edit["loading"] = True
        try:
            load_rotation(), load_skills()
        finally:
            edit["loading"] = False
        edit["dirty"] -= {"order", "rules"}

    def reload_all() -> None:
        edit["loading"] = True
        try:
            load_rotation(), load_skills(), load_safety(), load_keys()
            hook.set(app.settings["webhook"])
            ping_var.set(app.settings.get("discord_ping", ""))
            mins = app.settings.get("discord_summary", 0)
            summary_var.set(f"{mins:g}" if mins else "")
        finally:
            edit["loading"] = False
        edit["dirty"].clear()

    def save_all() -> None:
        dirty = set(edit["dirty"])
        if not dirty:
            note("Nothing to save - no changes.")
            return
        if "rules" in dirty and bad_rules():
            notebook.select(t_sk)
            note("Fix the red rule first (" + ", ".join(bad_rules()) + ").")
            return
        lines = []
        if "order" in dirty:
            lines += apply_rotation()
        if "rules" in dirty:
            lines += apply_skills()
        if "safety" in dirty:
            lines += apply_safety()
        if "keys" in dirty:
            lines += apply_keys()
        if "farming" in dirty:
            lines.append(f"webhook {hook.get().strip() or 'off'}")
            lines.append(f"ping {ping_var.get().strip() or 'off'}")
            lines.append(f"summary {summary_var.get().strip() or 'off'}")
        post_all(["_quiet on"] + lines + ["_quiet off", "save"])
        edit["dirty"].clear()
        root.after(800, reload_all)  # show what was accepted

    tip(ttk.Button(savebar, text="Save changes", command=save_all),
        "Use and save everything you typed in the tabs.").pack(side="left")
    tip(ttk.Button(savebar, text="Undo changes", command=reload_all),
        "Throw away typed changes and show the current values again.").pack(side="left", padx=4)
    save_label.pack(side="left", padx=6)

    # ----- applying window settings -----
    applied: dict = {}
    drag = {"x": 0, "y": 0}

    def start_drag(e):
        drag["x"], drag["y"] = e.x, e.y

    def do_drag(e):
        if win().get("overlay") or win().get("mini"):
            root.geometry(f"+{root.winfo_x() + e.x - drag['x']}+{root.winfo_y() + e.y - drag['y']}")

    def back_to_normal(_e=None):
        if win().get("mini"):
            post("window mini off")
        elif win().get("overlay"):
            post("window overlay off")

    for widget in (root, header, bars, slots, strip_label):
        widget.bind("<ButtonPress-1>", start_drag, add="+")
        widget.bind("<B1-Motion>", do_drag, add="+")
        widget.bind("<Double-Button-1>", back_to_normal, add="+")

    listboxes = (rot_list, buff_list, goal_list, want_list, map_list)

    def apply_window() -> None:
        current = dict(win())
        if current == applied:
            return
        root.attributes("-topmost", bool(current.get("topmost", True)))
        root.attributes("-alpha", float(current.get("alpha", 1.0)))
        mini = bool(current.get("mini"))
        overlay = bool(current.get("overlay")) or mini
        root.overrideredirect(overlay)
        if mini and btns.winfo_ismapped():
            for widget in (btns, bars, slots, msg_label):
                widget.pack_forget()
            root.geometry("")
        elif not mini and not btns.winfo_ismapped():
            btns.pack(fill="x", pady=2, after=strip_label)
            bars.pack(pady=2, after=btns)
            slots.pack(pady=2, after=bars)
            msg_label.pack(anchor="w", after=slots)
            root.geometry("")
        compact = bool(current.get("compact")) or overlay
        if compact and notebook.winfo_ismapped():
            notebook.pack_forget()
            savebar.pack_forget()
            root.geometry("")  # shrink to fit
        elif not compact and not notebook.winfo_ismapped():
            savebar.pack(side="bottom", fill="x", padx=6, pady=(0, 6))
            notebook.pack(fill="both", expand=True, padx=6, pady=(2, 2))
            root.geometry("")
        tabs_text.set("Show tabs" if compact else "Hide tabs")
        strip_label.configure(font=("Segoe UI", 10, "bold") if mini else ("Segoe UI", 9))
        dark = bool(current.get("dark"))
        if dark:
            style.theme_use("clam")
            bg, fg = "#1e1e1e", "#e6e6e6"
            root.configure(bg=bg)
            # these settings live inside the "clam" theme only, so the normal theme stays untouched
            for el in ("TFrame", "TLabel", "TCheckbutton", "TNotebook", "TLabelframe", "TLabelframe.Label"):
                style.configure(el, background=bg, foreground=fg)
            style.configure("TNotebook.Tab", background="#2d2d2d", foreground=fg)
            style.map("TNotebook.Tab", background=[("selected", "#3c3c3c")])
            style.configure("TButton", background="#333333", foreground=fg, bordercolor="#444")
            style.map("TButton", background=[("active", "#444444"), ("pressed", "#555555")])
            style.configure("TEntry", fieldbackground="#2b2b2b", foreground=fg, insertcolor=fg)
            style.configure("TCombobox", fieldbackground="#2b2b2b", background="#333333",
                            foreground=fg, arrowcolor=fg)
            style.map("TCombobox", fieldbackground=[("readonly", "#2b2b2b")], foreground=[("readonly", fg)])
            style.map("TCheckbutton", background=[("active", bg)])
            style.configure("Horizontal.TScale", background=bg, troughcolor="#2b2b2b")
            style.configure("Treeview", background="#2b2b2b", fieldbackground="#2b2b2b", foreground=fg)
            style.configure("Treeview.Heading", background="#333333", foreground=fg)
            for lb in listboxes:
                lb.configure(bg="#2b2b2b", fg=fg, selectbackground="#555")
            msg_label.configure(foreground="#aaa")
        elif applied.get("dark"):
            # just switch back: never write empty colours into the normal theme (Windows draws them black)
            style.theme_use(base_theme)
            root.configure(bg="SystemButtonFace")
            for lb in listboxes:
                lb.configure(bg="white", fg="black", selectbackground="#0078d7")
            msg_label.configure(foreground="#666")
        for name, var in wflags.items():
            if var.get() != bool(current.get(name)):
                var.set(bool(current.get(name)))
        alpha_var.set(float(current.get("alpha", 1.0)))
        applied.clear()
        applied.update(current)

    def draw_bar(y: int, label: str, value, color: str) -> None:
        bars.create_rectangle(44, y, W - 40, y + 14, fill="#3a3a3a", outline="")
        if value is not None:
            bars.create_rectangle(44, y, 44 + (W - 84) * max(0.0, min(100.0, value)) / 100, y + 14,
                                  fill=color, outline="")
        bars.create_text(6, y + 7, text=label, anchor="w", fill="white", font=("Segoe UI", 8))
        bars.create_text(W - 6, y + 7, text="-" if value is None else f"{value:.0f}%", anchor="e",
                         fill="white", font=("Segoe UI", 8))

    loaded_for = {"profile": None, "names": None}

    def refresh() -> None:
        if app.quit and not worker.is_alive():
            w = win()
            w["x"], w["y"] = root.winfo_x(), root.winfo_y()
            save_settings(app.settings)
            root.destroy()
            return
        apply_window()
        st = app.last_state or {}
        if app.autotuner:
            word = "AUTO-TUNE"
        elif app.recorder:
            word = "RECORDING"
        else:
            word = "RUNNING" if app.running else "PAUSED"
        phase = app.engine.phase(st) if app.running else ""
        status.set(f"{word} · {app.engine.name}" + (f" · {phase}" if phase and phase != "main" else "")
                   + (" · MP save" if app.mana_saving else ""))
        start_text.set(f"{'Pause' if app.running else 'Start'} ({hotkey_label('toggle', app.settings['hotkeys'])})")

        bars.delete("all")
        draw_bar(4, "HP", st.get("hp"), "#d22")
        draw_bar(24, "MP", st.get("mp"), "#36d")
        draw_bar(44, "Target", st.get("thp") if st.get("target") else None, "#e80")
        slots.delete("all")
        ready = st.get("ready") or {}
        for i, key in enumerate(SKILL_SLOTS):
            x = 8 + i * 40
            fill = "#2a2" if ready.get(key) else ("#555" if ready else "#333")
            slots.create_rectangle(x, 4, x + 32, 30, fill=fill, outline="#fff" if key == app.last_key else "")
            slots.create_text(x + 16, 17, text=key, fill="white", font=("Segoe UI", 10, "bold"))
        msg.set(local_note["text"] if time.monotonic() < local_note["until"] else app.last_msg[-200:])
        strip_var.set(app.strip_text())

        # Start tab
        names = list(app.profiles)
        if names != loaded_for["names"]:
            loaded_for["names"] = names
            class_names.clear()
            class_names.update({class_label(n): n for n in names})
            class_box["values"] = list(class_names)
        focus = root.focus_get()
        if focus is not class_box:
            class_var.set(class_label(app.engine.name))
        if focus is not mode_box:
            mode_box.set_value(app.p["mode"])
        if focus is not send_box:
            send_box.set_value(send_mode)
        s = app.settings
        if sound_on.get() != bool(s["sound"]):
            sound_on.set(bool(s["sound"]))
        if not vol_drag["on"] and abs(volume_var.get() - float(s.get("volume", 60))) > 0.5:
            volume_var.set(float(s.get("volume", 60)))
        if not vol_drag["on"]:
            volume_text.set(f"{volume_var.get():.0f}")
        for kind, var in event_vars.items():
            want = bool(s.get("sound_events", {}).get(kind, True))
            if var.get() != want:
                var.set(want)
        lines = [f"Kills {app.stats.kills}" + (f" +{app.stats.aoe} AoE" if app.stats.aoe else "")
                 + f" ({app.stats.kills_per_hour():.0f}/h)   Deaths {app.stats.deaths}"
                 f"   Potions {app.stats.potions}   Running {fmt_time(app.stats.run_time())}"]
        limits = []
        if app.stop_at is not None:
            limits.append(f"in {fmt_time(max(0.0, app.stop_at - time.monotonic()))}")
        if app.kill_goal is not None:
            limits.append(f"at {app.kill_goal} kills ({app.stats.kills} now)")
        lines.append("Stops " + " or ".join(limits) if limits else "No auto-stop set")
        if app.class_text:
            lines.append(f"In game: {app.class_text}")
        hk = app.settings["hotkeys"]
        lines.append(f"Shortcuts: {hotkey_label('toggle', hk)} start/pause, {hotkey_label('quit', hk)} quit")
        info.set("\n".join(lines))

        # editor tabs follow the selected profile
        if loaded_for["profile"] != app.engine.name:
            loaded_for["profile"] = app.engine.name
            reload_profile_editors()
        buffs = [f"key {b['key']} every {fmt_time(b['every'])}" for b in app.settings["buffs"]]
        if list(buff_list.get(0, "end")) != buffs:
            buff_list.delete(0, "end")
            for b in buffs:
                buff_list.insert("end", b)
        goals = [f"{g} x{v}" for g, v in app.settings["item_goals"].items()]
        if list(goal_list.get(0, "end")) != goals:
            goal_list.delete(0, "end")
            for g in goals:
                goal_list.insert("end", g)
        rows = app.items.rows(app.stats.run_time(), app.stats.kills, app.settings["item_goals"])
        values = [(r["name"], r["kind"], r["got"], f"{r['per_hour']:.0f}" if r["per_hour"] else "-",
                   r["pending"] or "", "?" if r["held"] is None else
                   (f"{r['held']}/{r['max']}" if r["max"] else r["held"]),
                   r["goal"] or "", fmt_time(r["eta"]) if r["eta"] else "") for r in rows]
        if values != loaded_for.get("items"):
            loaded_for["items"] = values
            item_table.delete(*item_table.get_children())
            for v in values:
                item_table.insert("", "end", values=v)
        notes = []
        if not rows:
            notes.append("No items yet - drops are counted while the script runs.")
        if any(r["held"] is None for r in rows):
            notes.append("'?' = amount unknown: open your inventory or bank in the game for a moment.")
        if app.pacer.extra:
            notes.append(f"The game said 'slow down': +{app.pacer.extra:.1f}s between presses "
                         f"({app.pacer.warnings} warnings).")
        drops_text.set("\n".join(notes))
        # Loot & quests tab
        wanted = list(app.settings.get("wanted", []))
        if list(want_list.get(0, "end")) != wanted:
            want_list.delete(0, "end")
            for w_ in wanted:
                want_list.insert("end", w_)
        if app.inv_space:
            used, top = app.inv_space
            bag_var.set(f"Inventory {used}/{top} ({top - used} free)")
        else:
            bag_var.set("Inventory: open it in the game once to read the spaces")
        margin = str(app.settings.get("invfull_margin", 3))
        if margin != loaded_for.get("margin"):  # only when the saved value changes (don't fight typing)
            loaded_for["margin"] = margin
            margin_var.set(margin)
        qrows = [(r["quest"], r["item"], f"{r['have']}/{r['need']}", f"{r['per_hour']:.0f}" if r["per_hour"] else "-",
                  fmt_time(r["eta"]) if r["eta"] else "", "READY" if r["ready"] else "")
                 for r in app.quests.rows(app.stats.run_time())]
        if qrows != loaded_for.get("quests"):
            loaded_for["quests"] = qrows
            quest_table.delete(*quest_table.get_children())
            for v in qrows:
                quest_table.insert("", "end", values=v)
        extra = app.extra_stats()
        learned = app.cd_learner.learned()
        rates_var.set((extra or "XP / gold per hour show up after a few kills.")
                      + ("\nReal cooldowns seen: " + " ".join(f"{k}={v:g}s" for k, v in sorted(learned.items()))
                         if learned else "")
                      + ("" if qrows else "\nNo quests seen - keep the game's quest tracker open."))
        # Profiles tab: rooms
        maps = [f"{k} -> {v}" for k, v in app.settings.get("map_profiles", {}).items()]
        if list(map_list.get(0, "end")) != maps:
            map_list.delete(0, "end")
            for m_ in maps:
                map_list.insert("end", m_)
        room_box["values"] = names
        room_now.set(f"Current room: {app.current_map or '? (join a room or wait for the chat line)'}")
        # cooldowns learned from the skill bar: show them in the Rules tab if nothing is being typed there
        cds = json.dumps(app.p["cooldowns"], sort_keys=True)
        if cds != loaded_for.get("cds"):
            loaded_for["cds"] = cds
            if "rules" not in edit["dirty"]:
                edit["loading"] = True
                try:
                    load_skills()
                finally:
                    edit["loading"] = False
        # pop-up from 'doctor' / 'history'
        if app.popup:
            title, lines_ = app.popup
            app.popup = None
            show_popup(title, lines_)
        if edit["dirty"]:
            tabs = {"order": "Order", "rules": "Rules", "safety": "Safety/Start", "keys": "Keys", "farming": "Farming"}
            save_state.set("● Unsaved changes: " + ", ".join(tabs[d] for d in sorted(edit["dirty"])))
            save_label.configure(foreground="#d70")
        else:
            save_state.set("All changes saved")
            save_label.configure(foreground="#2a6")
        root.after(250, refresh)

    def show_popup(title: str, lines_: list[str]) -> None:
        before = user32.GetForegroundWindow()   # the game, when the pop-up opens by itself (first start)
        top = tk.Toplevel(root)

        def keep_game_focus() -> None:
            # a pop-up that opened while you were in the game must not take your typing
            try:
                ours = {int(root.wm_frame(), 16), int(top.wm_frame(), 16)}
                if before and before not in ours and user32.IsWindow(before) \
                        and user32.GetForegroundWindow() in ours:
                    user32.SetForegroundWindow(before)
            except (ValueError, tk.TclError):
                pass
        top.after(300, keep_game_focus)
        top.title(title)
        top.attributes("-topmost", True)
        text = tk.Text(top, width=max(60, min(110, max((len(x) for x in lines_), default=60) + 2)),
                       height=min(30, len(lines_) + 1), font=("Consolas", 9), wrap="none")
        for ln in lines_:
            tag = "bad" if ln.startswith("  !!") else ("good" if ln.startswith("  OK") else "")
            text.insert("end", ln + "\n", tag)
        text.tag_configure("bad", foreground="#c22")
        text.tag_configure("good", foreground="#2a6")
        text.configure(state="disabled")
        text.pack(fill="both", expand=True, padx=6, pady=6)
        ttk.Button(top, text="Close", command=top.destroy).pack(pady=(0, 6))

    def on_error(exc, val, tb):
        if exc is KeyboardInterrupt:
            post("quit")
        else:
            print(f"Window error: {val}")

    root.report_callback_exception = on_error
    root.protocol("WM_DELETE_WINDOW", lambda: post("quit"))
    if win().get("x") is not None and win().get("y") is not None:
        root.geometry(f"+{int(win()['x'])}+{int(win()['y'])}")
    reload_all()
    refresh()
    root.mainloop()


RISK_TITLE = "AQW helper - read this first"
RISK_TEXT = """This helper presses keys and clicks in AdventureQuest Worlds for you, reads the game screen,
and can be controlled from Discord.

Artix Entertainment's rules for AQW do not allow bots, macros or other third-party automation.
USING THIS HELPER CAN GET YOUR ACCOUNT PERMANENTLY BANNED - you could lose everything on it.

- It doesn't read game memory or change network traffic, but that does NOT make it allowed.
- It is not made, checked or approved by Artix Entertainment.
- You use it entirely at your own risk. Its authors are not responsible for bans or anything you lose."""
RISK_CHECK = "I understand my account can be permanently banned, and I accept that risk"


def ask_risk_terminal(read=input, write=print) -> bool:
    """The ban-risk notice in the terminal: True only when 'I AGREE' is typed."""
    write("\n" + "=" * 72 + f"\n{RISK_TITLE.upper()}\n" + "=" * 72 + "\n" + RISK_TEXT + "\n" + "=" * 72)
    write("Type  I AGREE  to accept and start, or anything else to quit.")
    try:
        answer = read("> ")
    except (EOFError, KeyboardInterrupt):
        return False
    return answer.strip().strip(".!").upper() == "I AGREE"


def ask_risk_window() -> bool | None:
    """The ban-risk notice as a window: a tick box, then 'I agree - start'. None if no window can open."""
    try:
        import tkinter as tk
        from tkinter import ttk
        root = tk.Tk()
    except Exception:
        return None
    result = {"ok": False}
    root.title(RISK_TITLE)
    root.resizable(False, False)
    root.attributes("-topmost", True)
    frame = ttk.Frame(root, padding=14)
    frame.pack(fill="both")
    ttk.Label(frame, text="\u26A0 Your account can be permanently banned", foreground="#b00020",
              font=("Segoe UI", 12, "bold")).pack(anchor="w", pady=(0, 8))
    ttk.Label(frame, text=RISK_TEXT, justify="left", wraplength=560).pack(anchor="w")
    agreed = tk.BooleanVar(value=False)
    buttons = ttk.Frame(frame)

    def done(ok: bool) -> None:
        result["ok"] = ok and agreed.get()
        root.destroy()
    go = ttk.Button(buttons, text="I agree - start", state="disabled", command=lambda: done(True))
    ttk.Checkbutton(frame, text=RISK_CHECK, variable=agreed,
                    command=lambda: go.configure(state="normal" if agreed.get() else "disabled")
                    ).pack(anchor="w", pady=(12, 8))
    buttons.pack(fill="x")
    ttk.Button(buttons, text="Quit", command=lambda: done(False)).pack(side="right")
    go.pack(side="right", padx=6)
    root.protocol("WM_DELETE_WINDOW", lambda: done(False))
    root.mainloop()
    return result["ok"]


def require_agreement(settings: dict, use_gui: bool = True, window=ask_risk_window, terminal=ask_risk_terminal) -> bool:
    """Nothing starts until the ban-risk notice was accepted once (kept in the settings)."""
    if settings.get("risk_accepted"):
        return True
    ok = window() if use_gui else None
    if ok is None:
        ok = terminal()
    if ok:
        settings["risk_accepted"] = time.strftime("%Y-%m-%d %H:%M") + f" (v{APP_VERSION})"
        save_settings(settings)
    return bool(ok)


def check_game_size() -> str | None:
    """A warning when the game window is too small to read well (any size from 960x550 up works)."""
    hwnd = find_game_window()
    if not hwnd:
        return None
    rect = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rect))
    w, h = rect.right - rect.left, rect.bottom - rect.top
    if 0 < w < 900 or 0 < h < 500:
        return (f"The game window is small ({w}x{h}). Reading works on any size, but best from 960x550 up - "
                "make the game window bigger if drops or chat are missed.")
    return None


def clean_old_exe() -> None:
    """After an update the previous exe is kept as AQW-Helper.old.exe until nothing runs it any more."""
    if FROZEN:
        try:
            Path(sys.executable).with_name(Path(sys.executable).stem + ".old.exe").unlink(missing_ok=True)
        except OSError:
            pass   # the supervisor still runs from it: removed next time


def main() -> None:
    global send_mode
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")   # a symbol the console can't show must never stop the helper
        except (AttributeError, ValueError):
            pass
    clean_old_exe()
    args = sys.argv[1:]
    use_gui = True
    for arg in list(args):
        if arg.lower() in SEND_MODES:
            send_mode = arg.lower()
            args.remove(arg)
        elif arg.lower() == "nogui":
            use_gui = False
            args.remove(arg)
    if FROZEN and not any(a.lower() in SEND_MODES for a in sys.argv[1:]):
        send_mode = "bg"   # double-clicked exe: keys reach the game while another window is in front
    if not require_agreement(load_settings(), use_gui):
        print("The notice wasn't accepted - nothing was started.")
        return
    small = check_game_size()
    if small:
        print(small)
    app = App(DEFAULT_PROFILE)
    if args:
        match = app.find(args[0])
        if match is None:
            print(f"Unknown profile '{args[0]}'. Available: {', '.join(app.profiles)}")
            sys.exit(1)
        app.engine.select(match)
    if not use_gui:
        app.run()
        if app.restart:
            sys.exit(RESTART_CODE)
        return
    def work() -> None:
        try:
            app.run()
        except Exception:
            app.crash = traceback.format_exc()
            app.quit = True        # closes the control window, then main() exits with CRASH_CODE

    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    try:
        run_gui(app, worker)
    except Exception as err:  # no display / tkinter missing -> keep going in the terminal
        print(f"Control window unavailable ({err}); terminal only.")
    finally:
        if worker.is_alive() and not app.quit:
            worker.join()
        app.quit = True
        worker.join(timeout=12)   # the session-end Discord post may take a few seconds
    if getattr(app, "crash", None):
        write_crash("main loop", app.crash)
        print("\n" + app.crash + "\nThe helper stopped with an error (saved to logs/crash.txt).")
        sys.exit(CRASH_CODE)
    if app.restart:
        sys.exit(RESTART_CODE)


# ---------------- long sessions: memory ----------------
class _MemCounters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]


def process_memory_mb(pid: int | None = None) -> float | None:
    """Memory in use (working set) of this process, or of process `pid` (the OCR reader), in MB."""
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        k32.K32GetProcessMemoryInfo.argtypes = (wintypes.HANDLE, ctypes.POINTER(_MemCounters), wintypes.DWORD)
        k32.CloseHandle.argtypes = (wintypes.HANDLE,)
        h = k32.GetCurrentProcess() if pid is None else k32.OpenProcess(0x1000 | 0x0010, False, pid)
        if not h:
            return None
        try:
            c = _MemCounters()
            c.cb = ctypes.sizeof(c)
            if not k32.K32GetProcessMemoryInfo(h, ctypes.byref(c), c.cb):
                return None
            return c.WorkingSetSize / 1048576
        finally:
            if pid is not None:
                k32.CloseHandle(h)
    except (OSError, AttributeError):
        return None


# ---------------- crashes ----------------
# An error that stops the helper is written to logs/crash.txt; the supervisor tells Discord and starts the
# helper again (paused), at most CRASH_RESTARTS times an hour. Errors in the screen reading thread are
# written there too, and reading carries on.
CRASH_CODE = 70
CRASH_RESTARTS = 3
CRASH_FILE_MAX = 200_000


def write_crash(where: str, text: str) -> None:
    """Add one error (with its traceback) to logs/crash.txt; the file keeps only its newest part."""
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        f = LOG_DIR / "crash.txt"
        old = f.read_text(encoding="utf-8", errors="replace") if f.exists() else ""
        if len(old) > CRASH_FILE_MAX:
            old = old[-CRASH_FILE_MAX // 2:]
        entry = f"==== {time.strftime('%Y-%m-%d %H:%M:%S')} | helper {APP_VERSION} | {where}\n{text.rstrip()}\n"
        f.write_text(old + entry, encoding="utf-8")
    except OSError:
        pass


def last_crash_line() -> str:
    """The error of the newest entry in logs/crash.txt, links taken out (it goes to Discord)."""
    try:
        text = (LOG_DIR / "crash.txt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    entry = text.rsplit("==== ", 1)[-1]
    lines = [ln.strip() for ln in entry.splitlines()[1:] if ln.strip()]
    return re.sub(r"https?://\S+", "<link>", lines[-1])[:300] if lines else ""


def crash_notice(gave_up: bool, crashes: int, wait: float = 15.0) -> bool:
    """Tell Discord the helper crashed (webhook, else the bot); waits for the post. True if it went out."""
    if os.environ.get("AQW_HELPER_OFFLINE") == "1":
        return False
    s = load_settings()
    err = last_crash_line()
    text = (f"The helper stopped with an error" + (f": `{err}`" if err else "") + ".\n"
            + (f"It crashed {crashes} times within an hour, so it was **not started again**. "
               "Details are in logs/crash.txt on the PC." if gave_up else
               "It was started again and is **paused** - `!aqw start` to go on."))
    body = discord_payload("crash", text, ping=s.get("discord_ping", ""))
    done = threading.Event()
    if s.get("webhook"):
        notify(s["webhook"], body, lambda ok, info: done.set())
    elif s.get("bot_token") and s.get("bot_channel"):
        bot_post(s["bot_token"], s["bot_channel"], body, done=lambda ok, info: done.set())
    else:
        return False
    return done.wait(wait)


# ---------------- updates (GitHub Releases) ----------------
# The helper looks at the newest release on GitHub. 'update' downloads it, checks it against the
# release's SHA256SUMS.txt and puts it in place, then restarts. Nothing is run that doesn't match.
UPDATE_REPO = "rahulsain/aqw-auto-click"
UPDATE_API = f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest"
SOURCE_FILES = ("auto_skills.py", "aqw_wiki.py")
UPDATE_DOCS = ("README.md", "CHANGELOG.md", "LICENSE", "screen_settings.example.json")


def version_key(v: str) -> tuple[int, ...]:
    """'v1.0.10' -> (1, 0, 10): compared as numbers, not text."""
    nums = [int(n) for n in re.findall(r"\d+", v or "")[:3]]
    return tuple(nums + [0] * (3 - len(nums)))


def http_bytes(url: str, timeout: float = 30, limit: int = 80_000_000) -> bytes | None:
    if os.environ.get("AQW_HELPER_OFFLINE") == "1":
        return None   # tests: never touch the network
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": f"aqw-helper/{APP_VERSION}", "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read(limit + 1)
        return data if len(data) <= limit else None
    except (urllib.error.URLError, OSError, ValueError):
        return None


def parse_sums(text: str) -> dict[str, str]:
    """SHA256SUMS.txt -> {file name: sha256}."""
    out = {}
    for line in (text or "").splitlines():
        m = re.match(r"^\s*([0-9a-fA-F]{64})\s+\*?(.+?)\s*$", line)
        if m:
            out[m.group(2)] = m.group(1).lower()
    return out


def latest_release(fetch=http_bytes) -> dict | None:
    """The newest GitHub release: {version, tag, zip, zip_url, sums_url, page}, or None if GitHub can't be reached."""
    raw = fetch(UPDATE_API)
    try:
        data = json.loads(raw.decode("utf-8")) if raw else None
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict) or not data.get("tag_name"):
        return None
    assets = {a.get("name", ""): a.get("browser_download_url", "") for a in data.get("assets") or []
              if isinstance(a, dict)}
    zip_name = next((n for n in assets if re.fullmatch(r"AQW-Helper-v[\d.]+-windows-x64\.zip", n)), "")
    return {"tag": str(data["tag_name"]), "version": str(data["tag_name"]).lstrip("vV"), "zip": zip_name,
            "zip_url": assets.get(zip_name, ""), "sums_url": assets.get("SHA256SUMS.txt", ""),
            "page": data.get("html_url", "")}


def is_dev_copy(folder: Path) -> bool:
    """The folder the helper is made in: never overwritten by an update (use git / copy by hand)."""
    return (folder / ".git").exists() or (folder / "make_github_folder.py").exists()


def install_update(info: dict, folder: Path, frozen: bool, exe: Path | None = None,
                   fetch=http_bytes, say=print) -> tuple[bool, str]:
    """Download the release, check every file against its SHA256 and put it in place.
    (True, message) when restarting will run the new version; (False, why not) otherwise."""
    import hashlib
    import io
    import shutil
    import zipfile
    if not info.get("sums_url"):
        return False, "The release has no SHA256SUMS.txt, so the download can't be checked - not installed."
    raw = fetch(info["sums_url"])
    sums = parse_sums(raw.decode("utf-8", "replace")) if raw else {}
    if not sums:
        return False, "Couldn't get the release's checksums - try again later."
    if frozen:
        if not info.get("zip_url") or exe is None:
            return False, "The release has no Windows zip - not installed."
        say(f"Downloading {info['zip']} ...")
        data = fetch(info["zip_url"])
        if not data:
            return False, "The download failed - try again later."
        if hashlib.sha256(data).hexdigest() != sums.get(info["zip"]):
            return False, "The download doesn't match the release's SHA256 - not installed."
        try:
            z = zipfile.ZipFile(io.BytesIO(data))
            names = {(n.split("/", 1)[1] if "/" in n else n): n for n in z.namelist() if not n.endswith("/")}
            new_exe = z.read(names["AQW-Helper.exe"])
        except (KeyError, zipfile.BadZipFile, ValueError, OSError):
            return False, "The zip doesn't hold AQW-Helper.exe - not installed."
        if "AQW-Helper.exe" in sums and hashlib.sha256(new_exe).hexdigest() != sums["AQW-Helper.exe"]:
            return False, "The exe in the zip doesn't match its SHA256 - not installed."
        new, old = exe.with_name(exe.stem + ".new.exe"), exe.with_name(exe.stem + ".old.exe")
        try:
            new.write_bytes(new_exe)
            if old.exists():
                old.unlink()
            exe.replace(old)          # a running exe can be renamed (not overwritten)
            new.replace(exe)
        except OSError as err:
            if not exe.exists() and old.exists():
                old.replace(exe)
            return False, f"Couldn't put the new exe in place ({err}) - not installed."
        for rel, full in names.items():   # the docs that come with it
            if rel in UPDATE_DOCS or (rel.startswith("docs/") and rel.endswith(".md")):
                try:
                    (folder / rel).parent.mkdir(parents=True, exist_ok=True)
                    (folder / rel).write_bytes(z.read(full))
                except OSError:
                    pass
        return True, f"Installed v{info['version']} - restarting into it."
    if is_dev_copy(folder):
        return False, "This is the development copy (make_github_folder.py / .git here): update it by hand."
    if any(f not in sums for f in SOURCE_FILES):
        return False, "This release has no checksums for the .py files - download it from GitHub yourself."
    got = {}
    for f in SOURCE_FILES:
        data = fetch(f"https://raw.githubusercontent.com/{UPDATE_REPO}/{info['tag']}/{f}")
        if not data or hashlib.sha256(data).hexdigest() != sums[f]:
            return False, f"{f} didn't download right (or doesn't match its SHA256) - not installed."
        got[f] = data
    backup = folder / "backups"
    try:
        backup.mkdir(exist_ok=True)
        for f, data in got.items():
            path = folder / f
            if path.exists():
                shutil.copy2(path, backup / f"{path.stem}_v{APP_VERSION}{path.suffix}")
            tmp = path.with_name(path.name + ".new")
            tmp.write_bytes(data)
            tmp.replace(path)
    except OSError as err:
        return False, f"Couldn't write the new files ({err}); the old ones are in backups/."
    return True, f"Installed v{info['version']} (old files in backups/) - restarting into it."


CHILD_ENV = "AQW_HELPER_CHILD"
RESTART_CODE = 75


def child_command() -> list[str]:
    """How the supervisor starts the helper: the .exe again, or python + this script."""
    if FROZEN:
        return [sys.executable, *sys.argv[1:]]
    return [sys.executable, str(Path(__file__).resolve()), *sys.argv[1:]]


def supervise() -> int:
    """Run the helper as a child process and start it again when it exits with RESTART_CODE
    ('restart' / '!aqw restart'): same terminal, the session's summary written first."""
    env = dict(os.environ, **{CHILD_ENV: "1"})
    crashes: list[float] = []
    while True:
        try:
            rc = subprocess.call(child_command(), env=env)
        except KeyboardInterrupt:
            return 0
        if rc == RESTART_CODE:
            print("\n--- restarting the helper ---\n")
            continue
        if rc != CRASH_CODE:
            return rc
        now = time.monotonic()
        crashes = [t for t in crashes if now - t < 3600] + [now]
        gave_up = len(crashes) > CRASH_RESTARTS
        crash_notice(gave_up, len(crashes))
        if gave_up:
            print(f"\n--- the helper crashed {len(crashes)} times within an hour - not starting it again. "
                  "Details: logs/crash.txt ---")
            return rc
        print("\n--- the helper crashed (details in logs/crash.txt) - starting it again, paused ---\n")
        time.sleep(3)


def hold_window(rc: int) -> int:
    """The .exe started by double-click: keep the window open after an error so it can be read."""
    if FROZEN and rc not in (0, RESTART_CODE):
        try:
            input(f"\nThe helper stopped (code {rc}). Press Enter to close this window...")
        except (EOFError, KeyboardInterrupt):
            pass
    return rc


if __name__ == "__main__":
    if any(a.lower() in ("--version", "-v", "version") for a in sys.argv[1:2]):
        print(f"AQW helper {APP_VERSION}" + (" (exe)" if FROZEN else ""))
        sys.exit(0)
    if os.environ.get(CHILD_ENV) != "1" and "nosupervisor" not in [a.lower() for a in sys.argv[1:]]:
        sys.exit(hold_window(supervise()))
    sys.argv = [a for a in sys.argv if a.lower() != "nosupervisor"]
    try:
        main()
    except KeyboardInterrupt:
        print("\nStopped.")
    except Exception:
        tb = traceback.format_exc()
        write_crash("start", tb)
        print("\n" + tb + "\nThe helper stopped with an error (saved to logs/crash.txt).")
        sys.exit(CRASH_CODE)
