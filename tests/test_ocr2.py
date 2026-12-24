"""Reading numbers by their shape, the OCR corrections log, snapping names to known items, chat rows
pulled apart before OCR, quest numbers that lose a digit, the OCR watchdog and the GitHub updater.
Offline: digits are drawn into fake game pictures, GitHub answers are faked - nothing reaches the
network, the game or Discord."""
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile

sys.path.insert(0, sys.argv[1])
out = sys.argv[2]
os.environ["AQW_HELPER_OFFLINE"] = "1"
import auto_skills as a

P = a.Path(out)
a.HERE = P
a.PROFILES_FILE = P / "o2_profiles.json"
a.SETTINGS_FILE = P / "o2_settings.json"
a.LOG_DIR = P / "o2_logs"
for f in ("o2_profiles.json", "o2_settings.json", "items.json", "wiki_cache.json", "digit_glyphs.json"):
    (P / f).unlink(missing_ok=True)
for d in ("o2_src", "o2_exe", "o2_samples", "o2_ocr", "o2_logs"):
    shutil.rmtree(P / d, ignore_errors=True)
os.environ.pop(a.CHILD_ENV, None)

# ---------- a tiny font, drawn like the game draws text (light on dark, soft edges) ----------
FONT = {
    "0": [" ### ", "#   #", "#  ##", "# # #", "##  #", "#   #", " ### "],
    "1": ["  #  ", " ##  ", "  #  ", "  #  ", "  #  ", "  #  ", " ### "],
    "2": [" ### ", "#   #", "    #", "   # ", "  #  ", " #   ", "#####"],
    "3": ["#####", "   # ", "  #  ", "   # ", "    #", "#   #", " ### "],
    "4": ["   # ", "  ## ", " # # ", "#  # ", "#####", "   # ", "   # "],
    "5": ["#####", "#    ", "#### ", "    #", "    #", "#   #", " ### "],
    "6": ["  ## ", " #   ", "#    ", "#### ", "#   #", "#   #", " ### "],
    "7": ["#####", "    #", "   # ", "  #  ", " #   ", " #   ", " #   "],
    "8": [" ### ", "#   #", "#   #", " ### ", "#   #", "#   #", " ### "],
    "9": [" ### ", "#   #", "#   #", " ####", "    #", "   # ", " ##  "],
    "x": ["     ", "     ", "#   #", " # # ", "  #  ", " # # ", "#   #"],
    "/": ["    #", "    #", "   # ", "  #  ", " #   ", "#    ", "#    "],
    "B": ["#### ", "#   #", "#   #", "#### ", "#   #", "#   #", "#### "],
}
K = 2          # one font dot = 2x2 pixels
BG = (20, 20, 30)


class Canvas:
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.px = [[BG for _ in range(w)] for _ in range(h)]

    def text(self, x0, y0, words, colour=(255, 255, 255), shift=0.0):
        """Draw words (a space of 3 dots between them); returns OCR-like word boxes [(word, box)]."""
        ss = 4
        boxes, x = [], x0
        for word in words:
            wx = x
            for ch in word:
                rows = FONT[ch]
                for ry, row in enumerate(rows):
                    for rx, c in enumerate(row):
                        if c == "#":
                            self.dot(x + rx * K + shift, y0 + ry * K, colour, ss)
                x += 6 * K
            boxes.append((word, (int(wx), int(y0), int(x - K), int(y0 + 7 * K))))
            x += 3 * K
        return boxes

    def dot(self, fx, fy, colour, ss):
        # soft edges: cover a K x K square that starts at a fractional x
        for py in range(int(fy), int(fy + K + 1)):
            for px in range(int(fx), int(fx + K + 1)):
                cov = max(0.0, min(px + 1, fx + K) - max(px, fx)) * max(0.0, min(py + 1, fy + K) - max(py, fy))
                if cov <= 0 or not (0 <= px < self.w and 0 <= py < self.h):
                    continue
                old = self.px[py][px]
                self.px[py][px] = tuple(min(255, round(o + (c - BG[i]) * cov)) for i, (o, c) in enumerate(zip(old, colour)))

    def square(self, x, y, size, colour):
        for py in range(y, y + size):
            for px in range(x, x + size):
                self.px[py][px] = colour

    def frame(self):
        data = bytearray()
        for row in self.px:
            for r, g, b in row:
                data += bytes((b, g, r, 255))
        return a.Frame(self.w, self.h, bytes(data))


# ---------- 1) words that are numbers ----------
assert a.number_text("112") == "112" and a.number_text("xl1") == "x11" and a.number_text("O/1") == "0/1"
assert a.number_text("x") is None and a.number_text("Item") is None and a.number_text("1/") is None
assert a.number_text("\u00d73") == "x3" and a.number_text("10/10") == "10/10"

# ---------- 2) shapes are learned from OCR's reads, then numbers are read by shape ----------
g = a.GLYPHS
g.glyphs = []
lines = [["x1234567890"], ["x9876543210"], ["x5678901234"], ["x12", "3/4"], ["x56", "7/8"], ["x90", "1/2"]]
for shift in (0.0, 0.5):
    cv = Canvas(400, 30 * len(lines))
    taught = []
    for i, words in enumerate(lines):
        taught.append(cv.text(10, 5 + 30 * i, words, shift=shift))
    fr = cv.frame()
    for boxes in taught:   # OCR read them right: nothing to correct, the shapes are learned
        text = " ".join(w for w, _ in boxes)
        assert a.fix_number_words(fr, text, boxes) == text
assert g.known() == "/0123456789x", g.known()

# OCR lost a digit: the box of 'x 11' covers only the first '1' -> read by shape: 11
cv = Canvas(400, 40)
boxes = cv.text(10, 10, ["B", "x", "11"])
word, (x1, y1, x2, y2) = boxes[2]
short = boxes[:2] + [("1", (x1, y1, x1 + 5 * K, y2))]
fr = cv.frame()
assert a.fix_number_words(fr, "B x 1", short) == "B x 11", a.fix_number_words(fr, "B x 1", short)
# '112' read as '12' (a digit in the middle lost): the shapes say 112
cv = Canvas(400, 40)
boxes = cv.text(10, 10, ["x112"])
fr = cv.frame()
assert a.fix_number_words(fr, "x12", [("x12", boxes[0][1])]) == "x112"
# drawn half a pixel over, in gold (rare items, XP): still read
cv = Canvas(400, 40)
boxes = cv.text(10, 10, ["x", "3075"], colour=(224, 192, 64), shift=0.5)
fr = cv.frame()
assert a.fix_number_words(fr, "x 3O75", boxes) == "x 3O75"     # same number: the line stays as OCR read it
assert a.fix_number_words(fr, "x 3875", [boxes[0], ("3875", boxes[1][1])]) == "x 3075"
# the gold AC logo right after a white amount isn't taken for a digit
cv = Canvas(400, 40)
boxes = cv.text(10, 10, ["x", "7"])
cv.square(boxes[1][1][2] + 4, 10, 14, (230, 180, 40))
fr = cv.frame()
assert a.GLYPHS.read(a.word_cuts(fr, boxes[1][1], True)) == "7"
# a shape that looks like another trusted digit is never learned under the wrong name
cv = Canvas(200, 40)
boxes = cv.text(10, 10, ["8"])
fr = cv.frame()
cuts = a.word_cuts(fr, boxes[0][1], True)
assert g.learn(cuts, "3", "test@1") is False
# a number it can't read clearly stays as OCR read it
g2 = a.GlyphReader()
assert g2.read(cuts) is None
# learned shapes are saved and loaded
g.path = P / "digit_glyphs.json"
g.dirty = True
g.save()
g3 = a.GlyphReader(P / "digit_glyphs.json")
g3.load()
assert g3.known() == g.known() and len(g3.glyphs) == len(g.glyphs)
(P / "digit_glyphs.json").write_text("{broken", encoding="utf-8")
g3.load()
assert g3.glyphs == []

# ---------- 3) the corrections log ----------
log = a.OcrLog()
log.folder = P / "o2_samples"
log.KEEP = 3
log.count("numbers", n=10)
for i in range(5):
    log.note("numbers", "1", "11", fr, (10, 10, 40, 24))
    time.sleep(1.05) if i == 3 else None
pics = sorted((P / "o2_samples").glob("*.png"))
assert 1 <= len(pics) <= 3 and pics[0].read_bytes()[:4] == b"\x89PNG", pics
areas, recent = log.lines()
assert areas == ["numbers: 10 read, 5 corrected (50.0%)"], areas
assert recent[-1][1:4] == ("numbers", "1", "11") and recent[-1][4].endswith(".png")

# ---------- 4) names snapped to a known item when OCR swapped a lookalike letter ----------
known = {"Diamond Forever", "Sword of Ruin", "Axe of Ruin", "Lich Bone Slicers", "Bone Dust", "Bane Dust"}
assert a.snap_name("Diemond Forever", known) == "Diamond Forever"
assert a.snap_name("Lich Bone S1icers", known) == "Lich Bone Slicers"
assert a.snap_name("Sword of Rain", known) is None          # u / a: not letters OCR mixes up
assert a.snap_name("Bone Dust", known) is None               # already a real name
assert a.snap_name("Bcne Dust", known) is None               # two names fit (Bone / Bane): can't tell
assert a.snap_name("Axe", known) is None                     # too short to be sure
tracker = a.ItemTracker(P / "items.json")
a.KNOWN_ITEM_NAMES.add("Vileture Fledgling Wing")
assert tracker.canon("Vileture Fledgllng Wing") == "Vileture Fledgling Wing"

# class names with a misread letter still switch the profile (seen live: 'Lord of Oraer')
assert a.match_class("Lord of Oraer, Rank 10") == "LOO" and a.match_class("Leqion Revenant, Rank 10") == "LR"
assert a.match_class("Vold Highlord, Rank 1O") == "VHL" and a.match_class("Lord Of Order, Rank 10") == "LOO"
assert a.match_class("Healer, Rank 10") is None and a.match_class("Warrior") is None

# ---------- 5) chat rows pulled apart, specks left out ----------
w, h, k = 60, 30, 3
mask = bytearray(b"\xff" * (w * k * h * k * 4))


def ink(x, y):
    for dy in range(k):
        for dx in range(k):
            i = ((y * k + dy) * w * k + x * k + dx) * 4
            mask[i:i + 4] = b"\x00\x00\x00\xff"


for y in range(2, 9):          # row 1
    for x in range(5, 50, 2):
        ink(x, y)
ink(30, 12)                    # a speck between the rows
for y in range(16, 23):        # row 2
    for x in range(5, 40, 2):
        ink(x, y)
pic, where = a.chat_rows_image(a.Frame(w * k, h * k, bytes(mask)), k)
assert len(where) == 2, where
assert where[0][1] == 1 * k and where[1][1] == 15 * k, where          # where each row was in the chat
assert where[1][0] > where[0][0] + where[0][2], where                 # a blank strip between them
assert pic.width == w * k and pic.height == where[-1][0] + where[-1][2] + 8 * k

# ---------- 6) quest numbers that lose a digit ----------
clock = [0.0]
q = a.QuestTracker(clock=lambda: clock[0])


def look(have, need=10):
    return q.on_quests([{"quest": "Q", "item": "Bone", "have": have, "need": need}])


look(9), look(9)
clock[0] = 1
look(10), look(10)
assert q.reqs[("Q", "Bone")]["have"] == 10
clock[0] = 2
assert look(1) == ([], []) and look(1) == ([], [])      # '10/10' read as '1/10': held
assert q.reqs[("Q", "Bone")]["have"] == 10
clock[0] = 3
look(10, 1), look(10, 1)                                # '10/10' read as '10/1': held too
assert q.reqs[("Q", "Bone")]["need"] == 10
clock[0] = 4
prog, _ = look(10)
prog2, _ = look(10)
assert prog == [] and prog2 == [] and q.reqs[("Q", "Bone")]["gained"] == 1   # no fake +9
clock[0] = 5
look(0), look(0)                                        # a real turn-in: counts after the wait
assert q.reqs[("Q", "Bone")]["have"] == 10
clock[0] = 30
look(0)
assert q.reqs[("Q", "Bone")]["have"] == 0

# ---------- 7) the OCR watchdog: a hung OCR process is stopped, not waited on forever ----------
class HungOcr(a.OcrWorker):
    TIMEOUT = 0.5

    def _start(self):
        import queue
        self.proc = subprocess.Popen([sys.executable, "-c", "import time; print('READY', flush=True); time.sleep(60)"],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.answers = queue.Queue()
        proc = self.proc

        def pump():
            for line in proc.stdout:
                self.answers.put(line)
            self.answers.put(None)
        import threading
        threading.Thread(target=pump, daemon=True).start()
        return (self._answer(10) or "").strip() == "READY"


a.OCR_DIR = P / "o2_ocr"
a.OCR_DIR.mkdir(exist_ok=True)
hung = HungOcr()
t0 = time.monotonic()
assert hung.read(fr) is None
assert time.monotonic() - t0 < 5 and hung.stats["slow"] == 1 and hung.proc is None
assert hung.read(fr) is None and hung.stats["restarts"] == 1 and hung.stats["slow"] == 2

# ---------- 8) updates from GitHub ----------
assert a.version_key("v1.0.10") > a.version_key("1.0.9") > a.version_key("1.0") == (1, 0, 0)
assert a.parse_sums("ab" * 32 + "  AQW-Helper.exe\n" + "cd" * 32 + " *a.zip\njunk") == \
    {"AQW-Helper.exe": "ab" * 32, "a.zip": "cd" * 32}
new_exe = b"MZ new helper"
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("AQW-Helper-v9.9.9/AQW-Helper.exe", new_exe)
    z.writestr("AQW-Helper-v9.9.9/README.md", "new readme")
    z.writestr("AQW-Helper-v9.9.9/docs/COMMANDS.md", "new commands")
    z.writestr("AQW-Helper-v9.9.9/screen_settings.json", "must never be copied")
zip_bytes = buf.getvalue()
src = {"auto_skills.py": b"# new helper\n", "aqw_wiki.py": b"# new wiki\n"}
sha = lambda b: hashlib.sha256(b).hexdigest()   # noqa: E731
SUMS = (f"{sha(zip_bytes)}  AQW-Helper-v9.9.9-windows-x64.zip\n{sha(new_exe)}  AQW-Helper.exe\n"
        + "".join(f"{sha(v)}  {k}\n" for k, v in src.items()))
API = json.dumps({"tag_name": "v9.9.9", "html_url": "https://example.invalid/r", "assets": [
    {"name": "AQW-Helper-v9.9.9-windows-x64.zip", "browser_download_url": "zip"},
    {"name": "SHA256SUMS.txt", "browser_download_url": "sums"}]}).encode()
web = {a.UPDATE_API: API, "zip": zip_bytes, "sums": SUMS.encode()}
for name, data in src.items():
    web[f"https://raw.githubusercontent.com/{a.UPDATE_REPO}/v9.9.9/{name}"] = data
fetch = web.get
info = a.latest_release(fetch)
assert info["version"] == "9.9.9" and info["zip"] == "AQW-Helper-v9.9.9-windows-x64.zip", info
assert a.latest_release(lambda url: None) is None and a.latest_release(lambda url: b"<html>") is None

exe_dir = P / "o2_exe"
exe_dir.mkdir(exist_ok=True)
(exe_dir / "AQW-Helper.exe").write_bytes(b"MZ old helper")
(exe_dir / "screen_settings.json").write_text("{}", encoding="utf-8")
ok, msg = a.install_update(info, exe_dir, True, exe_dir / "AQW-Helper.exe", fetch=fetch, say=lambda m: None)
assert ok, msg
assert (exe_dir / "AQW-Helper.exe").read_bytes() == new_exe
assert (exe_dir / "AQW-Helper.old.exe").read_bytes() == b"MZ old helper"
assert (exe_dir / "docs" / "COMMANDS.md").read_text() == "new commands"
assert (exe_dir / "screen_settings.json").read_text() == "{}"      # your settings are never touched
# a download that doesn't match its SHA256 is refused, the exe stays as it was
bad = dict(web, zip=zip_bytes[:-3] + b"xyz")
ok, msg = a.install_update(info, exe_dir, True, exe_dir / "AQW-Helper.exe", fetch=bad.get, say=lambda m: None)
assert not ok and "SHA256" in msg and (exe_dir / "AQW-Helper.exe").read_bytes() == new_exe
nosums = dict(info, sums_url="")
assert not a.install_update(nosums, exe_dir, True, exe_dir / "AQW-Helper.exe", fetch=fetch)[0]
# from source: the .py files, each checked; old ones kept in backups/
src_dir = P / "o2_src"
src_dir.mkdir(exist_ok=True)
(src_dir / "auto_skills.py").write_bytes(b"# old\n")
ok, msg = a.install_update(info, src_dir, False, fetch=fetch)
assert ok, msg
assert (src_dir / "auto_skills.py").read_bytes() == src["auto_skills.py"]
assert (src_dir / "backups" / f"auto_skills_v{a.APP_VERSION}.py").read_bytes() == b"# old\n"
tampered = dict(web)
tampered[f"https://raw.githubusercontent.com/{a.UPDATE_REPO}/v9.9.9/aqw_wiki.py"] = b"# evil\n"
(src_dir / "aqw_wiki.py").write_bytes(b"# mine\n")
ok, msg = a.install_update(info, src_dir, False, fetch=tampered.get)
assert not ok and (src_dir / "aqw_wiki.py").read_bytes() == b"# mine\n"
# the folder the helper is developed in is never overwritten
(src_dir / "make_github_folder.py").write_text("", encoding="utf-8")
ok, msg = a.install_update(info, src_dir, False, fetch=fetch)
assert not ok and "development copy" in msg

# ---------- 9) the app: ocr / version / update commands ----------
app = a.App("LR")
posts, said = [], []
app.post = lambda body, png=None, done=None, reply_to=None: posts.append(body)
app.say = lambda m: said.append(m)
app.settings["bot_owner"] = "42"
owner = {"id": "42", "username": "me"}
body, _ = app.bot_reply("!aqw ocr", owner)
text = json.dumps(body)
assert "Screen reading" in text and "Digit shapes" in text, text
body, _ = app.bot_reply("!aqw version", owner)
assert a.APP_VERSION in json.dumps(body) and "reach GitHub" in json.dumps(body)
body, _ = app.bot_reply("!aqw update", owner)
assert app.commands.get_nowait() == "update"
app.settings["bot_owner"] = ""
body, _ = app.bot_reply("!aqw update", {"id": "7"})
assert "Owner only" in json.dumps(body)
lines = app.ocr_lines()
assert lines[0].startswith("OCR:") and lines[1].startswith("Digit shapes:"), lines
# an update found while running without a supervisor isn't installed (it couldn't restart into it)
a.latest_release = lambda fetch=None: dict(info)
said.clear()
assert "can't restart" in app.check_update(install=True)
said.clear()
app.check_update()
assert said and "Update available: v9.9.9" in said[-1] and posts and "Update available" in json.dumps(posts[-1])
n = len(posts)
app.check_update()
assert len(posts) == n                     # Discord is told once per new version
help_text = json.dumps(app.bot_reply("!aqw help", owner)[0])
assert "!aqw ocr" in help_text and "!aqw update" in help_text
for ln in a.HELP.splitlines():          # the new help lines fit the terminal
    if any(w in ln for w in ("ocr", "update", "version", "digit shapes")):
        assert len(ln) <= 110, ln

# ---------- 10) low HP: potion first, then pause + alert below the limit ----------
alerts, pressed = [], []
app.alert = lambda sound, text, kind=None: alerts.append((sound, text))
app.press = lambda key, *x, **k: pressed.append(key)
app.settings.update({"potion_key": "6", "potion_below": 40, "potion_cd": 30, "pause_below": 25})
app.potion_last = -1000.0
app.running = True
app.safety({"hp": 35.0})
assert pressed == ["6"] and app.running and not alerts, (pressed, alerts)
app.safety({"hp": 33.0})
assert pressed == ["6"]                    # potion cooldown: not pressed again
assert app.safety({"hp": 20.0}) is True
assert alerts and alerts[-1][0] == "lowhp" and "below 25%" in alerts[-1][1] and not app.running, alerts

print("OCR2 + UPDATE TESTS PASSED")
