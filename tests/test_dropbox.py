"""Drop box accept / decline (clicking is faked: no mouse moves, nothing reaches the game), chat mirror
channels, and the phone-friendly Discord layouts."""
import contextlib
import io
import os
import sys

sys.path.insert(0, sys.argv[1])
out = sys.argv[2]
os.environ["AQW_HELPER_OFFLINE"] = "1"
import auto_skills as a

P = a.Path(out)
a.HERE = P
a.PROFILES_FILE = P / "db_profiles.json"
a.SETTINGS_FILE = P / "db_settings.json"
a.LOG_DIR = P / "db_logs"
for f in ("db_profiles.json", "db_settings.json", "items.json", "wiki_cache.json"):
    (P / f).unlink(missing_ok=True)
a.LOG_DIR.mkdir(exist_ok=True)
for f in a.LOG_DIR.glob("*"):
    f.unlink()
os.environ.pop(a.CHILD_ENV, None)

# ---------- 1) chat mirror channels ----------
assert a.mirror_channels("all") == {"guild", "zone", "whisper"}
assert a.mirror_channels("off") == set()
assert a.mirror_channels("guild whispers") == {"guild", "whisper"}
assert a.mirror_channels("local") == {"zone"}
assert a.parse_mirror(["local"]) == "local" and a.parse_mirror(["whispers"]) == "whispers"
assert a.parse_mirror(["guild", "+", "local"]) == "guild local"
assert a.parse_mirror(["guild", "local", "whispers"]) == "all" and a.parse_mirror(["off"]) == "off"
assert a.parse_mirror(["banana"]) is None and a.parse_mirror([]) is None
assert a.mirror_text({"zone", "whisper"}) == "local + whispers"

# ---------- 2) finding the tick / cross on a picture ----------
W, H = 960, 550
px = bytearray(b"\x28\x2d\x30\xff" * (W * H))     # the drop box's dark brown


def paint(x1, y1, x2, y2, rgb):
    for y in range(y1, y2):
        for x in range(x1, x2):
            i = (y * W + x) * 4
            px[i], px[i + 1], px[i + 2] = rgb[2], rgb[1], rgb[0]


def frame_with_buttons(rows):
    px[:] = b"\x28\x2d\x30\xff" * (W * H)
    for y in rows:
        y = int(round(y))
        paint(546, y - 6, 561, y + 7, (0, 153, 0))
        paint(564, y - 6, 581, y + 7, (153, 0, 0))
    return a.Frame(W, H, bytes(px))


fr = frame_with_buttons([468])
tick = a.find_drop_button(fr, 468, "accept")
cross = a.find_drop_button(fr, 468, "decline")
assert tick and abs(tick[0] - 553) < 2 and abs(tick[1] - 468) < 2, tick
assert cross and abs(cross[0] - 572) < 2, cross
assert a.find_drop_button(fr, 446, "accept") is None         # the row above shows no buttons
assert a.drop_row_match("blades", "Brutal Battle Blades") and not a.drop_row_match("frog", "Brutal Battle Blades")

# ---------- 3) accept / decline with a fake game ----------
app = a.App("LR")
app.settings["sound"] = False


class FakeUser32:
    def __init__(self):
        self.cursor = []

    def GetForegroundWindow(self):
        return 111

    def GetCursorPos(self, p):
        return 1

    def IsIconic(self, h):
        return 0

    def IsWindow(self, h):
        return 1

    def SetCursorPos(self, x, y):
        self.cursor.append((x, y))

    def ClientToScreen(self, h, p):
        return 1

    def __getattr__(self, name):
        return getattr(real_user32, name)


real_user32 = a.user32
fake = FakeUser32()
a.user32 = fake
a.find_game_window = lambda: 222
a._bring_forward = lambda h: True
clicks = []
a._mouse_click = lambda: clicks.append(fake.cursor[-1])
box = {"Frigid Flame Sword": 8, "Brutal Battle Blades": 94, "Battleon Banners Clue": 79}


def rows_now():
    names = list(box)
    return [(n, box[n], (383, 377 + 21.6 * i, 500, 386 + 21.6 * i)) for i, n in enumerate(names)]


app.drop_rows_now = rows_now
last_row_ys = []


def fake_capture():
    return frame_with_buttons([(b[1] + b[3]) / 2 + 1 for _, _, b in rows_now()])


a.capture_game = fake_capture
real_click = a._mouse_click


def click_and_remove():
    clicks.append(fake.cursor[-1])
    # the click lands on a row's button: work out which row from the cursor's y, remove that row
    y = fake.cursor[-1][1]
    for n, q, b in rows_now():
        if abs((b[1] + b[3]) / 2 + 1 - y) < 8:
            box.pop(n)
            break


a._mouse_click = click_and_remove
app.DROP_CLICK_GAP = 0
done, problem = app.drop_action("accept", ["blades"])
assert done == [("Brutal Battle Blades", 94)] and problem is None, (done, problem)
assert "Brutal Battle Blades" not in box and len(box) == 2
assert abs(clicks[-1][0] - 553) <= 2, clicks                    # on the tick (fake screen = stage pixels)
title, lines = app.drop_command("accept", ["nothing here"], [])
assert "isn't in the drop box" in lines[-1], lines
app.box_numbered = ["Frigid Flame Sword", "Battleon Banners Clue"]
title, lines = app.drop_command("decline", ["2"], app.box_numbered)
assert "Battleon Banners Clue" not in box and title.startswith("Declined 1"), (title, lines, box)
assert abs(clicks[-1][0] - 572) <= 2, clicks                    # on the cross
title, lines = app.drop_command("decline", ["9"], app.box_numbered)
assert "no number 9" in lines[0], lines
box.update({"A Thing": 3, "B Thing": 4})
title, lines = app.drop_command("decline", ["all"], [])
assert title.startswith("\u26A0") and any("A Thing" in ln for ln in lines) and len(box) == 3   # asks first
title, lines = app.drop_command("decline", ["all", "yes"], [])
assert not box and title.startswith("Declined 3"), (title, lines, box)
title, lines = app.drop_command("decline", ["all", "yes"], [])
assert "Nothing" in title and "empty" in lines[-1], (title, lines)
box.update({"Stuck Item": 5})
a._mouse_click = lambda: clicks.append(fake.cursor[-1])      # click does nothing (bag full)
done, problem = app.drop_action("accept", None)
assert not done and "stayed in the drop box" in problem and "bag full" in problem, problem
a._mouse_click = click_and_remove
box.update({"X One": 1, "Y Two": 2})
title, lines = app.drop_command("accept", ["all"], [])
assert title.startswith("Accepted 3") and not box, (title, lines, box)
lines = app.box_lines()
assert lines == [] and app.box_numbered == []
box.update({"Brutal Battle Blades": 7, "Hollow Soul": 2})
lines = app.box_lines()
assert lines[0] == "`1` **Brutal Battle Blades** x7" and app.box_numbered == ["Brutal Battle Blades", "Hollow Soul"], lines
# Discord: owner only
body, _ = app.bot_reply("!aqw accept 1", {"id": "5"})
assert "Owner only" in body["embeds"][0]["title"]
app.settings["bot_owner"] = "5"
body, _ = app.bot_reply("!aqw box", {"id": "5"})
assert "2 waiting" in body["embeds"][0]["title"] and "accept 2" in body["embeds"][0]["footer"]["text"], body
body, _ = app.bot_reply("!aqw accept 1", {"id": "5"})
assert "Accepted 1" in body["embeds"][0]["title"] and "Brutal Battle Blades" not in box, body
body, _ = app.bot_reply("!aqw reject hollow", {"id": "5"})
assert "Declined 1" in body["embeds"][0]["title"] and not box, body
body, _ = app.bot_reply("!aqw mirror guild whispers", {"id": "5"})
assert app.settings["chat_mirror"] == "guild whispers" and "guild + whispers" in body["embeds"][0]["description"]
with contextlib.redirect_stdout(io.StringIO()):
    app.on_command("chatmirror local")
assert app.settings["chat_mirror"] == "local"

# the mirror sends only the chosen channels
posts = []
app.post = lambda body, png=None, done=None, reply_to=None: posts.append(body)
app.can_post = lambda: True
app.settings["chat_mirror"] = "whispers"
app.chat_mirror = a.ChatMirror()
msgs = [{"chan": "zone", "who": "Amy", "text": "hi"}, {"chan": "whisper", "who": "Bob", "text": "psst"},
        {"chan": "guild", "who": "Cat", "text": "yo"}]
app.chat_out, app.chat_sent_at = [], -100.0
app.check_chat([], now=99.0)                       # first look: what's on screen is old
for t in (100.0, 101.0, 110.0):
    app.check_chat([dict(m, server="", via="") for m in msgs], now=t)
assert posts and all("Bob" in p["embeds"][0]["description"] for p in posts), posts
assert not any("Amy" in p["embeds"][0]["description"] or "Cat" in p["embeds"][0]["description"] for p in posts)

# ---------- 4) phone-friendly layouts ----------
a.user32 = real_user32
body, _ = app.bot_reply("!aqw help", {"id": "5"})
d = body["embeds"][0]["description"]
assert "```" not in d and max(len(ln) for ln in d.splitlines()) <= 70, d     # short lines, no wide code blocks
log = a.LOG_DIR / "session_20261224_100000.csv"
rows = ["time,seconds,class,event,detail", "2026-12-24 10:00:00,0,LR,start,", "2026-12-24 10:00:00,0,LR,map,battleon"]
for i in range(1, 41):
    rows.append(f"2026-12-24 10:00:{i:02d},{i * 30},LR,kill,")
    if i % 10 == 0:
        rows.append(f"2026-12-24 10:00:{i:02d},{i * 30},LR,drop,Brutal Battle Blades +1 (drop box x1)")
rows.append("2026-12-24 10:20:00,1200,LR,summary,ran 0:20:00")
log.write_text("\n".join(rows) + "\n", encoding="utf-8")
for cmd in ("compare 30", "history 30", "rates", "hints", "drops", "goals"):
    body, _ = app.bot_reply("!aqw " + cmd, {"id": "5"})
    d = body["embeds"][0]["description"]
    assert "```" not in d, (cmd, d)
r = a.rates_discord(a.LOG_DIR, 30)
assert r[0] == "\U0001F3B2 **Brutal Battle Blades** \u00b7 battleon" and "1 in 10 kills" in r[1], r
h = a.history_discord(a.LOG_DIR, 30)
assert h[0].startswith("\U0001F4C5 **Thu 24 Dec**") and "40 kills" in h[0] and "Brutal Battle Blades" in h[1], h
c = a.compare_discord(a.LOG_DIR, 30)
assert c[0] == "\U0001F5FA **battleon**" and c[1].startswith("\u2022 **LR**"), c
assert a.md_labels(["Used to merge (2): a, b", "https://x", "plain"]) == ["**Used to merge (2):** a, b", "https://x", "plain"]
app.stats.kills = 7
body = app.summary_payload({"run": 0.0, "kills": 0, "aoe": 0, "deaths": 0, "xp": 0, "drops": {}})
assert "\u2694\ufe0f **7 kills**" in body["embeds"][0]["description"], body

print("DROPBOX + MIRROR + LAYOUT TESTS PASSED")
