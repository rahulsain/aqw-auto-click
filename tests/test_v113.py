"""v1.1.3: a class without a built-in setup gets one made for it (after two equal reads of its name) and
is switched to by its in-game name; 'check' (the setup check) runs once by itself on the first start, and
'!aqw check' answers on Discord from the main loop; the help starts with a quick start.
Offline: no keys, no clicks, no Discord."""
import json
import os
import shutil
import sys
import threading
import time as real_time

nap = real_time.sleep            # a.time is this same module: keep the real sleep before stubbing it

sys.path.insert(0, sys.argv[1])
out = sys.argv[2]
os.environ["AQW_HELPER_OFFLINE"] = "1"
import auto_skills as a

P = a.Path(out)
a.HERE = P
a.PROFILES_FILE = P / "v113_profiles.json"
a.SETTINGS_FILE = P / "v113_settings.json"
a.LOG_DIR = P / "v113_logs"
for f in ("v113_profiles.json", "v113_settings.json", "v113_profiles.json.bak", "v113_settings.json.bak",
          "items.json", "digit_glyphs.json"):
    (P / f).unlink(missing_ok=True)
shutil.rmtree(a.LOG_DIR, ignore_errors=True)
a.LOG_DIR.mkdir(exist_ok=True)
os.environ.pop(a.CHILD_ENV, None)
a.OCR_LOG.folder = None


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


clock = Clock()
a.time.monotonic = clock
a.send_key = lambda key: None

# ---------- 1) the pieces: class name, matching a made setup, its name, its starting setup ----------
assert a.class_name_part("Rustbucket, Rank 7") == "Rustbucket"
assert a.class_name_part("Blaze Binder") == "Blaze Binder"
assert a.class_name_part("Rustbucke1, Rank 7") is None          # digits: a misread, not a class
assert a.class_name_part("ab") is None and a.class_name_part("") is None and a.class_name_part(",,") is None
profs = {"RUSTBUCKET": {"class_name": "Rustbucket"}, "LOO": {"class": "LOO"}}
assert a.setup_for_class_name("Rustbucket, Rank 2", profs) == "RUSTBUCKET"
assert a.setup_for_class_name("Rustbuckat", profs) == "RUSTBUCKET"        # one misread letter
assert a.setup_for_class_name("Warrior", profs) is None
assert a.new_setup_name("Blaze Binder", {}) == "BLAZEBINDER"
assert a.new_setup_name("Rustbucket", profs) == "RUSTBUCKET2"            # never overwrites a setup
g = a.generic_profile("Warrior")
assert g["mode"] == "priority" and g["rotation"] == ["5", "4", "3", "2", "1"] and g["class_name"] == "Warrior"
assert g["class"] == "" and g["cooldowns"]["5"] > g["cooldowns"]["2"]

# Skill bar unreadable: the starting cooldowns spread the presses (not 5 over and over)
sent = []
c = Clock()
eng = a.Engine({"W": a.generic_profile("Warrior")}, "W", send=sent.append, clock=c)
while c.t < 1030:
    c.t += eng.step(None)
assert set(sent) >= {"5", "4", "3", "2"} and sent.count("5") <= 4, sent

# ---------- 2) first time on an unknown class: a setup is made after two equal reads ----------
app = a.App("LOO")
said = []
app.say = said.append
app.sound = lambda *_: None
reads = []
a.read_class_text = lambda frame=None: reads.pop(0) if reads else None


def drain():
    while not app.commands.empty():
        app.on_command(app.commands.get())


reads[:] = ["Rustbucket, Rank 3"]
app.check_class()
assert app.commands.empty() and app.unknown_class == "rustbucket"      # one read: wait for a second
reads[:] = ["Rustbucket, Rank 3"]
app.check_class()
assert list(app.commands.queue) == ["_classsetup Rustbucket"], list(app.commands.queue)
drain()
assert app.engine.name == "RUSTBUCKET" and app.p["class_name"] == "Rustbucket"
assert any("made setup RUSTBUCKET" in x for x in said) and any("skills are read" in x for x in said)
assert any("Couldn't read the skills: offline" in x for x in said)   # v1.1.4: tries to read them (never offline)
assert a.load_profiles()["RUSTBUCKET"]["class_name"] == "Rustbucket"   # saved
assert any("class_setup,RUSTBUCKET,Rustbucket" in f.read_text(encoding="utf-8")
           for f in a.LOG_DIR.glob("session_*.csv"))                    # logged
app.on_command("guide")
assert "no built-in guide for Rustbucket" in said[-1]

# the next checks: already on it, nothing to do; a misread letter still counts as the same class
for text in ("Rustbucket, Rank 3", "Rustbuckat, Rank 3"):
    reads[:] = [text]
    app.check_class()
    assert app.commands.empty(), text

# two different unknown reads in a row (a misread): no junk setup
app.unknown_class = ""
reads[:] = ["Warrior"]
app.check_class()
reads[:] = ["Wizard"]
app.check_class()
assert app.commands.empty() and "WARRIOR" not in app.profiles and "WIZARD" not in app.profiles

# a built-in class switches as before; back on the made one, it switches to it by its in-game name
reads[:] = ["Lord of Order, Rank 10"]
app.check_class()
assert list(app.commands.queue) == ["class LOO"]
drain()
assert app.engine.name == "LOO" and app.unknown_class == ""
reads[:] = ["Rustbucket, Rank 3"]
app.check_class()
assert list(app.commands.queue) == ["class RUSTBUCKET"]
drain()
assert app.engine.name == "RUSTBUCKET"

# your own variant of the made setup is kept (not switched back every check)
app.class_text = "Rustbucket, Rank 3"
app.on_command("new RUSTBUCKET-BOSS")
assert app.engine.name == "RUSTBUCKET-BOSS" and app.p["class_name"] == "Rustbucket" and app.p["class"] == ""
assert list(app.commands.queue) == ["_skillsauto"]   # v1.1.4: its skills weren't read yet (offline: no-op)
app.commands.queue.clear()
reads[:] = ["Rustbucket, Rank 3"]
app.check_class()
assert app.commands.empty()

# 'new' while playing a built-in class (setup in use was another class): it belongs to the class played
app.on_command("class VHL")
app.class_text = "Lord of Order, Rank 10"
app.on_command("new LOO-BOSS")
assert app.p["class"] == "LOO" and "class_name" not in app.p

# whatclass on an unknown class tells you
reads[:] = ["Paladin, Rank 4"]
app.check_class(force=True)
assert any("'Paladin, Rank 4' -> no setup yet" in x for x in said[-3:]), said[-3:]
app.unknown_class = ""
app.commands.queue.clear()

# ---------- 3) the setup check: lines, terminal, window, first start, Discord ----------
a.find_game_window = lambda: None
summary, lines = app.doctor_lines()
assert summary.startswith("Setup check:") and any(ln.startswith("  !!  Game window not found") for ln in lines)
phone = app.doctor_discord(summary, lines)
assert phone[0] == f"**{summary}**"
assert any(x.startswith("\u26A0\uFE0F Game window not found") for x in phone)
assert any(x.startswith("\u2003\u21B3 open the game") for x in phone)    # the fix on its own line

# with a game: class read, unknown class not made yet -> a note, not a problem
W, H = 960, 550
frame = a.Frame(W, H, bytes([40, 60, 80, 255]) * (W * H))
a.find_game_window = lambda: 0
a.capture_game = lambda: frame
app.bars.read = lambda *_a, **_k: {"hp": 90.0, "mp": 80.0, "ready": {"2": True, "3": False}}
a.OCR.read = lambda *_a, **_k: [("x", (0, 0, 1, 1))]
a.find_game_window = lambda: 12345
a.user32.IsIconic = lambda h: 0
reads[:] = ["Necromancer, Rank 2"]
summary, lines = app.doctor_lines()
assert any(ln.startswith("  ..  In-game class: Necromancer") for ln in lines), lines
reads[:] = ["Rustbucket, Rank 2"]
summary, lines = app.doctor_lines()
assert any("setup RUSTBUCKET (made for you" in ln for ln in lines), lines
reads[:] = ["Lord of Order, Rank 2"]
summary, lines = app.doctor_lines()
assert any(ln.startswith("  OK  In-game class: Lord of Order, Rank 2 -> setup LOO") for ln in lines)
assert any(ln.startswith("  OK  HP/MP bars read") for ln in lines)

# 'check' = 'doctor': printed + window; '_firstcheck' runs it once and remembers
app.popup = None
reads[:] = ["Lord of Order"]
app.on_command("check")
assert app.popup and app.popup[0] == "Setup check" and app.doctor_report[0].startswith("Setup check:")
assert not app.settings.get("setup_checked")
reads[:] = ["Lord of Order"]
app.on_command("_firstcheck")
assert app.settings["setup_checked"] and json.loads(a.SETTINGS_FILE.read_text())["setup_checked"]

# the reader loop asks for the first check once the class is read (or after 90 s without it)
app2 = a.App("LOO")
app2.say = lambda m: None
app2.settings.update({"setup_checked": "", "drops": False, "autoclass": True})
app2.check_class = lambda force=False: setattr(app2, "class_text", "Lord of Order")
a.time.sleep = lambda s: nap(0.001)
th = threading.Thread(target=app2.reader_loop, daemon=True)
th.start()
nap(0.2)
assert "_firstcheck" not in list(app2.commands.queue)          # too soon: the game may still be loading
clock.t += 25
nap(0.3)
app2.quit = True
th.join(2)
assert list(app2.commands.queue).count("_firstcheck") == 1, list(app2.commands.queue)

app3 = a.App("LOO")                                          # already done: never again
app3.say = lambda m: None
app3.settings.update({"setup_checked": "2026-12-24", "drops": False, "autoclass": False})
th = threading.Thread(target=app3.reader_loop, daemon=True)
th.start()
clock.t += 200
nap(0.3)
app3.quit = True
th.join(2)
assert "_firstcheck" not in list(app3.commands.queue)

# '!aqw check': answered by the main loop (it reads the bars there); anyone may read it when no owner
owner = {"id": "42", "username": "me"}
app.settings["bot_owner"] = ""


def main_loop_once():
    for _ in range(200):
        if not app.commands.empty():
            app.on_command(app.commands.get())
            return
        nap(0.01)


reads[:] = ["Lord of Order"]
t = threading.Thread(target=main_loop_once)
t.start()
body = json.dumps(app.bot_reply("!aqw check", owner)[0])
t.join()
assert "Setup check" in body and "\\u2705" in body, body          # json escapes the tick
app.CHECK_WAIT = 0.2                                         # the main loop is busy: a short answer
assert "busy" in json.dumps(app.bot_reply("!aqw check", owner)[0])
app.commands.queue.clear()

# ---------- 4) help: quick start first; Discord lists check; lines fit ----------
assert a.HELP.startswith("Quick start") and "check" in a.QUICK_START and "autotune" in a.QUICK_START
assert a.HELP.index("Quick start") < a.HELP.index(" Fighting")
for ln in a.QUICK_START.splitlines():
    assert len(ln) <= 110, ln
help_body = app.bot_reply("!aqw help", owner)[0]
desc = help_body["embeds"][0]["description"]
assert "`!aqw check`" in desc
for ln in desc.splitlines():
    assert len(ln) <= 70, ln

print("v113 tests passed")
