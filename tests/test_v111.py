"""v1.1.1: presses the game ignored because the target just died aren't 'missed'; raised cooldowns go back
down (and 'cd reset', and the one-time repair of older raises); numbers are read by shape only where the
learned font is (amounts, progress, XP) and one digit is never swapped for another; 'ocr undo'; crashes are
written down, told to Discord and restarted (paused); the screen reading thread survives an error; memory
and OCR speed are watched over long sessions. Offline: no keys, no clicks, no Discord."""
import json
import os
import shutil
import sys
import threading

sys.path.insert(0, sys.argv[1])
out = sys.argv[2]
os.environ["AQW_HELPER_OFFLINE"] = "1"
import auto_skills as a

P = a.Path(out)
a.HERE = P
a.PROFILES_FILE = P / "v111_profiles.json"
a.SETTINGS_FILE = P / "v111_settings.json"
a.LOG_DIR = P / "v111_logs"
for f in ("v111_profiles.json", "v111_settings.json", "items.json", "digit_glyphs.json"):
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

# ---------- 1) the one-time repair of cooldowns older versions raised by mistake ----------
(a.LOG_DIR / "session_20261224_160000.csv").write_text(
    "time,seconds,event,class,detail\n"
    "2026-12-24 16:30:17,276,cd_raise,LOO,3: 16 -> 16.5\n"
    "2026-12-24 16:31:09,328,cd_raise,LOO,2: 8 -> 8.5\n"
    "2026-12-24 16:33:46,485,cd_raise,LOO,2: 8.5 -> 9\n"
    "2026-12-24 16:34:36,535,cd_raise,LR,3: 6 -> 6.5\n", encoding="utf-8")
profs = {"LOO": {"cooldowns": {"2": 9, "3": 16.5}}, "LR": {"cooldowns": {"3": 7}}}
fixed = a.repair_cooldowns(profs, a.LOG_DIR)
assert fixed == ["LOO 2: 9s -> 8s", "LOO 3: 16.5s -> 16s"], fixed
assert profs["LR"]["cooldowns"]["3"] == 7                 # changed by hand since: left alone
assert a.repair_cooldowns({}, a.LOG_DIR) == []

base_profiles = a.load_profiles()
base_profiles["LOO"]["cooldowns"]["2"] = 9
a.save_profiles(base_profiles, quiet=True)
app = a.App("LOO")
assert app.profiles["LOO"]["cooldowns"]["2"] == 8 and app.settings["cd_fix_done"] is True
assert a.load_profiles()["LOO"]["cooldowns"]["2"] == 8
app2 = a.App("LOO")                                       # only once
assert app2.settings["cd_fix_done"] is True

app.settings["sound"] = False
app.settings["autoclass"] = False
app.settings["webhook"] = "https://discord.invalid/hook"
posts = []
a.notify = lambda url, body, done=None: (posts.append(body), done and done(True, "ok"))
a.notify_file = lambda url, body, name, data, done=None: posts.append(body)


def drain():
    while not app.commands.empty():
        app.on_command(app.commands.get())


# ---------- 2) a press the game ignored because the target died isn't a lost key ----------
app.running = True
fight = {"ready": {"2": True, "3": True, "4": True, "5": True}, "target": True, "thp": 60}
app.last_state = fight
app.track_target(fight)
clock.t += 5
app.press("2")
assert len(app.press_checks) == 1
clock.t += 0.4
app.track_target({"target": False})                       # the target died right after the press
clock.t += 0.4
app.track_target({"target": False})
clock.t += 0.6
app.track_target({"target": True, "thp": 100})            # the next one
clock.t += 1.3
app.verify_presses({"ready": {"2": True}, "target": True})
assert app.press_missed == 0 and not app.press_checks, (app.press_missed, app.press_checks)
clock.t += 5
app.press("3")                                            # same target all along: a real miss
clock.t += 2.7
app.verify_presses({"ready": {"3": True}, "target": True})
assert app.press_missed == 1
app.last_state = dict(fight, thp=3)                       # target nearly dead: not checked at all
app.press("4")
assert not app.press_checks
app.last_state = fight
clock.t += 5                                              # the target at 0 HP (death animation) when checked
app.press("5")
clock.t += 2.7
app.verify_presses({"ready": {"5": True}, "target": True, "thp": 0})
assert app.press_missed == 1 and not app.press_checks
clock.t += 5                                              # dies 2.3s after the press: still seen in time
app.press("2")
clock.t += 2.0
app.verify_presses({"ready": {"2": True}, "target": True, "thp": 0})
clock.t += 0.3
app.track_target({"target": False})
clock.t += 0.4
app.verify_presses({"ready": {"2": True}, "target": False})
assert app.press_missed == 1, app.press_missed
app.track_target(fight)

# the game ignores skill 2 pressed right after skill 5 (4 right after 5 is fine): learn that pair's wait
cd2 = app.p["cooldowns"].get("2")
missed = app.press_missed
app.press_hist.clear()
for i in range(3):
    t0 = clock.t
    app._press_result(True, "5", t0)
    app._press_result(False, "2", t0 + 0.62)
    app._press_result(True, "4", t0 + 1.24)               # 4 right after 5's lock: fine, doesn't dilute 5>2
    t1 = clock.t + 3
    app._press_result(True, "5", t1)
    app._press_result(True, "4", t1 + 0.62)
    clock.t += 10
drain()
assert app.p["lock_after"] == {"5>2": 0.87}, app.p.get("lock_after")
assert app.p["cooldowns"].get("2") == cd2 and app.press_missed == missed      # not a lost key, not a cooldown
assert "ignores skill 2 right after skill 5" in app.last_msg and "0.87s" in app.last_msg
assert a.load_profiles()["LOO"]["lock_after"] == {"5>2": 0.87}
e = app.engine
now = clock.t
e.last_used["5"] = now - 0.6
e.last_used.pop("2", None)
e.last_used.pop("4", None)
icons = {"ready": {"2": True, "4": True}}
assert not e._cooled("2", now, icons) and e._cooled("4", now, icons)   # 2 waits after 5, 4 doesn't
assert e._cooled("2", now + 0.3, icons)
assert any("wait after: 5>2 0.87s" in ln for ln in app.status_lines())
for i in range(app.LOCK_LOWER_AFTER):                     # 2 after 5 keeps landing: tried shorter
    t0 = clock.t
    app._press_result(True, "5", t0)
    app._press_result(True, "2", t0 + 0.9)
    clock.t += 10
drain()
assert app.p["lock_after"] == {"5>2": 0.77}, app.p["lock_after"]
app.on_command("_lock 5>2 0.5")                           # as short as the normal gap: not needed any more
assert "lock_after" not in app.p
app.press_hist.clear()
app.key_checks.clear()

# icon junk in front of a drop name is taken off when the rest is a known item
known = {"King Alteon Pet", "Fine Hat"}
assert a.snap_name("e', King Alteon Pet", known) == "King Alteon Pet"
assert a.snap_name("\u2022 King Alteon Pet", known) == "King Alteon Pet"
assert a.snap_name("A Fine Hat", known) is None           # a real word in front stays

# ---------- 3) raised cooldowns come back down; 'cd reset'; set by hand wins ----------
app.p["cooldowns"]["5"] = 8.0
app.key_checks.clear()
for ok in (False, False, False):
    app._press_result(ok, "5")
drain()
assert app.p["cooldowns"]["5"] == 8.5 and app.p["cd_base"]["5"] == 8.0, app.p
for _ in range(10):                                       # within 15 minutes of the raise: stays
    app._press_result(True, "5")
drain()
assert app.p["cooldowns"]["5"] == 8.5
clock.t += 1000
for _ in range(10):                                       # later, presses keep landing: a step down
    app._press_result(True, "5")
drain()
assert app.p["cooldowns"]["5"] == 8.0 and "5" not in app.p.get("cd_base", {}), app.p
assert "goes off fine again" in app.last_msg
assert a.load_profiles()["LOO"]["cooldowns"]["5"] == 8.0
for _ in range(2):                                        # raised twice, then 'cd reset'
    app.key_checks.clear()
    for ok in (False, False, False):
        app._press_result(ok, "5")
    drain()
assert app.p["cooldowns"]["5"] == 9.0
app.on_command("cd reset")
assert app.p["cooldowns"]["5"] == 8.0 and "cd_base" not in app.p and "back to before" in app.last_msg
app.on_command("cd reset")                                # nothing left to reset: no error
app.key_checks.clear()
for ok in (False, False, False):
    app._press_result(ok, "5")
drain()
app.on_command("cd 5=7")                                  # set by hand: not lowered / reset to the old value
assert app.p["cooldowns"]["5"] == 7.0 and "5" not in app.p.get("cd_base", {})
events = (a.LOG_DIR / app.log.path.name).read_text(encoding="utf-8") if getattr(app.log, "path", None) else ""
assert not events or ("cd_lower" in events and "cd_raise" in events)

# ---------- 4) numbers by shape: only amounts / progress / XP; one digit never swapped for another ----------
assert a.number_word_ok([("x", ()), ("12", ())], 1, "12") and a.number_word_ok([("x12", ())], 0, "x12")
assert a.number_word_ok([("3/10", ())], 0, "3/10")
assert not a.number_word_ok([("1234", ())], 0, "1234") and not a.number_word_ok([("Hit", ()), ("12", ())], 1, "12")


class FakeGlyphs:
    def __init__(self, answer):
        self.answer, self.reads, self.fixes = answer, 0, []

    def read(self, cuts):
        self.reads += 1
        return self.answer

    def learn(self, cuts, text, ctx):
        return False

    def note_fix(self, read, used, pic=""):
        self.fixes.append((read, used))


real_glyphs, real_cuts = a.GLYPHS, a.word_cuts
a.word_cuts = lambda frame, box, last: [(box[0], box[1], box[2], box[3], "", 0.5, (255, 255, 255))]
fr = a.Frame(200, 40, bytes(200 * 40 * 4))
box = (10, 10, 40, 24)
a.GLYPHS = FakeGlyphs("2")
assert a.fix_number_words(fr, "1234", [("1234", box)]) == "1234" and a.GLYPHS.reads == 0   # damage number
assert a.fix_number_words(fr, "x 1", [("x", box), ("1", box)]) == "x 1"                    # 1 -> 2: refused
assert a.GLYPHS.fixes == []
a.GLYPHS = FakeGlyphs("11")
assert a.fix_number_words(fr, "Bone Dust x 1", [("Bone", box), ("Dust", box), ("x", box), ("1", box)]) == "Bone Dust x 11"
assert a.GLYPHS.fixes == [("1", "11")]
a.GLYPHS = FakeGlyphs("86771564")
assert a.fix_number_words(fr, "8677154", [("8677154", box)], any_number=True) == "86771564"   # XP counter
a.GLYPHS, a.word_cuts = real_glyphs, real_cuts
assert "not changed" in a.OCR_LOG.counts.get("numbers", {})

# chat lines are never read by shape (other fonts)
calls = []
real_fix, real_read, real_chat, real_room = a.fix_number_words, a.OCR.read, a.read_chat, a.read_room_label
a.fix_number_words = lambda frame, text, words, any_number=False: (calls.append((text, any_number)), text)[1]
a.read_chat = lambda frame: []
a.read_room_label = lambda frame: None
a.OCR.read = lambda image, boxes=False, up=1.0: [("x 5", (60, 420, 90, 430), [("x", (60, 420, 70, 430)), ("5", (75, 420, 90, 430))]),
                                                  ("Gem x 5", (400, 300, 470, 310), [("Gem", (400, 300, 430, 310)), ("x", (435, 300, 445, 310)), ("5", (450, 300, 470, 310))]),
                                                  ("86771564", (450, 530, 520, 540), [("86771564", (450, 530, 520, 540))])]
a.read_screen(a.Frame(960, 550, bytes(960 * 550 * 4)))
assert calls == [("Gem x 5", False), ("86771564", True)], calls
a.fix_number_words, a.OCR.read, a.read_chat, a.read_room_label = real_fix, real_read, real_chat, real_room

# ---------- 5) 'ocr undo' forgets the shapes behind the last change; old shape files start again ----------
g = a.GlyphReader(P / "digit_glyphs.json")
shape = {"c": "2", "h": 12, "b": "0" * (a.GLYPH_W * a.GLYPH_H), "a": 0.5, "r": 1.0, "ctx": ["a", "b", "c"]}
other = dict(shape, c="1")
g.glyphs = [shape, other]
g.last_used = [shape]
g.note_fix("1", "2", "pic.png")
fix, n = g.undo()
assert n == 1 and g.glyphs == [other] and fix["used"] == "2" and g.undo() is None
g.dirty = True
g.save()
assert json.loads((P / "digit_glyphs.json").read_text())["v"] == a.GlyphReader.VERSION
g.load()
assert len(g.glyphs) == 1
(P / "digit_glyphs.json").write_text(json.dumps({"v": 1, "glyphs": [other]}), encoding="utf-8")
g.load()
assert g.glyphs == []                                     # learned from every number on screen: dropped

a.GLYPHS.glyphs = [dict(shape)]
a.GLYPHS.last_used = list(a.GLYPHS.glyphs)
a.GLYPHS.fixes = []
a.GLYPHS.path = P / "digit_glyphs.json"
app.on_command("ocr undo")
assert "nothing to undo" in app.last_msg
a.GLYPHS.note_fix("1", "2", "")
assert any("ocr undo" in ln for ln in app.ocr_lines())
app.on_command("ocr undo")
assert "Forgot 1 digit shape" in app.last_msg and a.GLYPHS.glyphs == []
owner = {"id": "42", "username": "me"}
app.settings["bot_owner"] = ""
assert "Owner only" in json.dumps(app.bot_reply("!aqw ocr undo", owner)[0])
assert "Screen reading" in json.dumps(app.bot_reply("!aqw ocr", owner)[0])      # reading it: anyone
app.settings["bot_owner"] = "42"
app.bot_reply("!aqw ocr undo", owner)
assert app.commands.get_nowait() == "ocr undo"

# ---------- 6) crashes: written down, told to Discord, restarted paused (at most 3 times an hour) ----------
a.write_crash("main loop", "Traceback (most recent call last):\n  File x\nValueError: bad url https://discord.com/api/webhooks/1/abc")
assert a.last_crash_line() == "ValueError: bad url <link>", a.last_crash_line()
text = (a.LOG_DIR / "crash.txt").read_text(encoding="utf-8")
assert "| main loop" in text and a.APP_VERSION in text
for i in range(30):
    a.write_crash("big", "x" * 20000 + f"\nError{i}")
assert (a.LOG_DIR / "crash.txt").stat().st_size < a.CRASH_FILE_MAX + 30000
assert a.last_crash_line() == "Error29"

assert a.crash_notice(False, 1) is False                  # offline (tests): never posts
sent = []
os.environ.pop("AQW_HELPER_OFFLINE")
real_load = a.load_settings
a.load_settings = lambda: {"webhook": "https://discord.invalid/x", "discord_ping": ""}
a.notify = lambda url, body, done=None: (sent.append(body), done and done(True, "ok"))
assert a.crash_notice(False, 1) is True and "paused" in json.dumps(sent[-1]) and "Helper crashed" in json.dumps(sent[-1])
assert a.crash_notice(True, 4) and "not started again" in json.dumps(sent[-1])
a.load_settings = lambda: {}
assert a.crash_notice(False, 1) is False                  # nowhere to post
a.load_settings = real_load
os.environ["AQW_HELPER_OFFLINE"] = "1"
a.notify = lambda url, body, done=None: (posts.append(body), done and done(True, "ok"))

told, codes = [], []
real_call, real_sleep, real_notice = a.subprocess.call, a.time.sleep, a.crash_notice
a.time.sleep = lambda s: None
a.crash_notice = lambda gave_up, n, wait=15.0: told.append((gave_up, n))
seq = iter([a.CRASH_CODE, a.RESTART_CODE, a.CRASH_CODE, 0])
a.subprocess.call = lambda cmd, env=None: next(seq)
assert a.supervise() == 0 and told == [(False, 1), (False, 2)], told
told.clear()
a.subprocess.call = lambda cmd, env=None: a.CRASH_CODE
assert a.supervise() == a.CRASH_CODE and told[-1] == (True, 4) and len(told) == 4, told
told.clear()
a.subprocess.call = lambda cmd, env=None: 1                # a plain error exit (not a crash): no restart
assert a.supervise() == 1 and told == []
a.subprocess.call, a.time.sleep, a.crash_notice = real_call, real_sleep, real_notice

# the screen reading thread carries on after an error
calls = {"n": 0}


def bad_command_file():
    calls["n"] += 1
    if calls["n"] == 1:
        raise RuntimeError("boom")
    app.quit = True


real_find = a.find_game_window
a.find_game_window = lambda: None
app.read_command_file = bad_command_file
app.quit = False
t = threading.Thread(target=app.reader_loop)
t.start()
t.join(10)
assert not t.is_alive() and calls["n"] == 2 and app.reader_errors == 1
assert "carrying on" in app.last_msg and "screen reading (carried on)" in (a.LOG_DIR / "crash.txt").read_text(encoding="utf-8")
assert any("screen reading errors" in ln for ln in app.status_lines())
a.find_game_window = real_find
app.quit = False

# the main loop dying closes the control window and exits with CRASH_CODE (so the supervisor restarts it)
class Boom:
    quit = False
    restart = False
    crash = None

    def __init__(self, name):
        pass

    def run(self):
        raise KeyError("lost")


saved = (a.require_agreement, a.check_game_size, a.App, a.run_gui, a.clean_old_exe, sys.argv)
a.require_agreement = lambda settings, gui: True
a.check_game_size = lambda: None
a.App = Boom
a.run_gui = lambda app, worker: worker.join(5)
a.clean_old_exe = lambda: None
sys.argv = ["auto_skills.py"]
try:
    a.main()
    raise AssertionError("main() should have exited")
except SystemExit as e:
    assert e.code == a.CRASH_CODE, e.code
assert "KeyError: 'lost'" in (a.LOG_DIR / "crash.txt").read_text(encoding="utf-8")
a.require_agreement, a.check_game_size, a.App, a.run_gui, a.clean_old_exe, sys.argv = saved

# ---------- 7) long sessions: memory and OCR speed watched, warned once when they keep climbing ----------
mem = {"v": 100.0}
real_mem = a.process_memory_mb
a.process_memory_mb = lambda pid=None: mem["v"]
a.OCR.proc = None
app.health.clear()
app.warned.pop("health", None)
posts.clear()
start = clock.t
for i in range(13):                                       # an hour of 5-minute samples
    clock.t = start + i * 300
    a.OCR.stats["reads"] += 10
    a.OCR.stats["ms"] += 10 * 100
    mem["v"] = 100.0 if i < 5 else 100.0 + (i - 4) * 50
    app.sample_health(clock.t)
    if i < 12:
        assert "slowing down" not in (app.last_msg or ""), (i, app.last_msg)
assert "slowing down" in app.last_msg and "helper memory 100 -> 500 MB" in app.last_msg, app.last_msg
assert any("slowing down" in json.dumps(p) for p in posts)
n = len(posts)
clock.t += 300
a.OCR.stats["reads"] += 10
a.OCR.stats["ms"] += 10 * 100
app.sample_health(clock.t)
assert len(posts) == n                                    # told once (every 2 hours at most)
assert any(ln.startswith("Health: helper 500 MB") and "OCR read ~100 ms" in ln for ln in app.status_lines())
assert a.App.health_text({"mem": None, "ocr_mem": None, "ocr_ms": None}) == "not measured"
a.process_memory_mb = real_mem
assert real_mem() is not None and real_mem() > 1            # this process, really measured

# the session log with health lines still reads
assert isinstance(a.read_sessions(a.LOG_DIR), list)

# ---------- 8) safe saves: never half-written; a damaged file falls back to the last good copy ----------
sf = a.SETTINGS_FILE
for ext in ("", ".bak", ".broken", ".tmp"):
    sf.with_name(sf.name + ext).unlink(missing_ok=True)
a.save_settings({"webhook": "first"})
a.save_settings({"webhook": "second", "bot_owner": "42"})
assert json.loads(sf.read_text())["webhook"] == "second" and json.loads(sf.with_name(sf.name + ".bak").read_text())["webhook"] == "first"
assert not sf.with_name(sf.name + ".tmp").exists()
sf.write_text('{"webhook": "sec', encoding="utf-8")          # cut off mid-write (old versions could)
got = a.load_settings()
assert got["webhook"] == "first", got["webhook"]               # the last good copy, not the defaults
assert sf.with_name(sf.name + ".broken").read_text().startswith('{"webhook": "sec')
assert json.loads(sf.read_text())["webhook"] == "first"
sf.write_text("[1]", encoding="utf-8")                         # valid JSON but not settings: no crash
sf.with_name(sf.name + ".bak").unlink()
got = a.load_settings()
assert got["webhook"] == "" and isinstance(got, dict)
a.save_settings({"webhook": "x"})
a.save_settings({"webhook": "y"})
sf.with_name(sf.name + ".bak").write_text("{broken", encoding="utf-8")
a.save_settings({"webhook": "z"})                               # a damaged .bak isn't kept over a good file
assert json.loads(sf.with_name(sf.name + ".bak").read_text())["webhook"] == "y"
for ext in ("", ".bak", ".broken"):
    sf.with_name(sf.name + ext).unlink(missing_ok=True)

# ---------- 9) help text ----------
for ln in a.HELP.splitlines():
    if any(w in ln for w in ("cd reset", "ocr undo")):
        assert len(ln) <= 110, ln
help_text = json.dumps(app.bot_reply("!aqw help", owner)[0])
assert "ocr undo" in help_text
print("V1.1.1 TESTS PASSED")
