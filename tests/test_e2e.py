"""End-to-end features: screen readers, trackers, alarms, death recovery, press checks, learned
cooldowns, wanted items, quests, rates, room setups, doctor, history, report, YML. No game keys."""
import csv
import sys

sys.path.insert(0, sys.argv[1])
out = sys.argv[2]
import auto_skills as a

P = a.Path(out)
a.HERE = P
a.PROFILES_FILE = P / "e2e_profiles.json"
a.SETTINGS_FILE = P / "e2e_settings.json"
a.LOG_DIR = P / "e2e_logs"
for f in ("e2e_profiles.json", "e2e_settings.json", "items.json"):
    (P / f).unlink(missing_ok=True)
if a.LOG_DIR.exists():
    for f in a.LOG_DIR.glob("*"):
        f.unlink()


class Clock:
    t = 5000.0

    def __call__(self):
        return self.t


clock = Clock()
L = lambda t, x1, y1, x2, y2: (t, (x1, y1, x2, y2))  # noqa

# ---------- screen readers (text seen on the live game) ----------
lines = [L("Current Quests:", 714, 7, 812, 21), L("MiSsion2", 714, 25, 761, 35), L("Mission 2 Item 0/1", 728, 41, 822, 51),
         L("Awe Blast!", 711, 185, 772, 195), L("585 g", 646, 304, 702, 326), L("1225", 626, 59, 725, 95),
         L("86505809", 461, 536, 513, 544), L("0.2 2.0", 356, 500, 425, 513), L("6.0 io.9", 492, 495, 560, 513),
         L("120 1 120 Item spaces", 630, 470, 760, 480),
         L("11:33 AM", 6, 464, 43, 471), L('You joined "hbchallenge-l"i', 51, 463, 187, 474)]
r = a.parse_screen(lines)
assert r["quests"] == [{"quest": "MiSsion2", "item": "Mission 2 Item", "have": 0, "need": 1}], r["quests"]
assert r["xp"] == 86505809 and r["gold"] == [585] and r["inv_space"] == (120, 120)
assert r["cooldowns"] == {"1": 0.2, "2": 2.0, "4": 6.0}, r["cooldowns"]
assert r["joined"][1] == "hbchallenge" and not r["disconnect"] and not r["dead_text"]
# no quest header -> no quests (spell names aren't quests); disconnect / death texts
r = a.parse_screen([L("Awe Blast 1/3", 728, 41, 822, 51), L("Connection Lost!", 380, 240, 560, 260),
                    L("Respawning in 5", 400, 300, 520, 315), L("Bank spaces 300 / 300", 80, 470, 200, 480)])
assert r["quests"] is None and r["disconnect"] and r["dead_text"] and r["bank_space"] == (300, 300), r
# chat lines can't trigger a disconnect (somebody typing it)
r = a.parse_screen([L("9:01 AM", 6, 446, 43, 454), L("lol I got disconnected", 52, 446, 200, 454)])
assert not r["disconnect"]

# ---------- CooldownLearner ----------
cl = a.CooldownLearner(clock=clock)
for v in (6.0, 5.0, 4.0, 3.1, 2.0, 1.0):          # one countdown, read once a second
    cl.add({"3": v, "6": 30.0 - v}); clock.t += 1  # slot 6 (potion) is ignored
assert cl.learned() == {}                          # fewer than 6 confirmed readings isn't enough
cl.add({"3": 6.0}); clock.t += 1                   # next press
cl.add({"3": 5.0}); clock.t += 1                   # ...counts down: the 6.0 is confirmed
assert cl.learned() == {"3": 6.0}, cl.learned()
clock.t += 1000
assert cl.learned() == {}                          # old readings expire (gear / buffs change)
# the number flashing in after a press misread the same way each time ('20.0' -> '35.0'): never learned
cl = a.CooldownLearner(clock=clock)
for _ in range(3):
    cl.add({"5": 35.0}); clock.t += 2.0
    for v in (19.8, 18.8, 17.8, 16.9, 15.8):
        cl.add({"5": v}); clock.t += 1.0
    clock.t += 10
assert cl.learned({"5": 20}) == {"5": 19.8}, cl.learned({"5": 20})

# ---------- QuestTracker ----------
qt = a.QuestTracker(clock=clock)
q = lambda have: [{"quest": "Q1", "item": "Token", "have": have, "need": 3}, {"quest": "Q1", "item": "Orb", "have": 1, "need": 1}]  # noqa
assert qt.on_quests(q(1)) == ([], [])             # first read: not trusted yet
assert qt.on_quests(q(1)) == ([], [])             # second read: baseline
assert qt.on_quests(q(2)) == ([], [])             # one read of a new value: wait
clock.t += 60
assert qt.on_quests(q(2)) == ([("Q1", "Token", 1)], [])
qt.on_quests(q(3))
prog, ready = qt.on_quests(q(3))
assert prog == [("Q1", "Token", 1)] and ready == ["Q1"], (prog, ready)
assert qt.on_quests(q(3)) == ([], [])             # announced once
qt.on_quests(q(0)), qt.on_quests(q(0))            # turned in: counts back to 0
assert "Q1" not in qt.done
rows = qt.rows(3600)
assert rows[0]["item"] == "Token" and rows[0]["have"] == 0

# ---------- RateTracker ----------
rt = a.RateTracker(clock=clock)
for xp in (1000, 1000, 1585, 1585, 9999999999, 2170, 2170):   # a misread jump in between is ignored
    rt.on_screen(xp, [], True)
assert rt.xp == 1170, rt.xp
rt.on_screen(None, [585], True)
rt.on_screen(None, [585], True)                     # same pop-up still floating
clock.t += 5
rt.on_screen(None, [585, 40], True)
rt.on_screen(None, [100], False)                    # paused: not counted
assert rt.gold == 585 + 585 + 40, rt.gold

# ---------- YML ----------
assert a.match_class("Yami no Ronin, Rank 10") == "YML"
c2 = Clock()
c2.t = 0.0
got = []
e = a.Engine(a.default_profiles(), "YML", send=lambda k: got.append((c2.t, k)), clock=c2)
while c2.t < 20:
    c2.t += max(e.step({"hp": 100, "mp": 100, "target": True, "thp": 80}), 0.1)
t3 = [t for t, k in got if k == "3"]
t5 = [t for t, k in got if k == "5"]
assert t3 and t5 and all(7 < x - max(y for y in t3 if y < x) < 10 for x in t5), got

# ---------- App flows ----------
a.time.monotonic = clock
sent, alerts = [], []
a.send_key = sent.append
app = a.App("VHL")
app.settings["sound"] = False
app.settings["autoclass"] = False
app.engine.clock = clock
app.wait = lambda seconds: None  # the fake clock doesn't move by itself
real_alert = app.alert
app.alert = lambda sound, text, kind=None: alerts.append((sound, text))


def drain():
    while not app.commands.empty():
        app.on_command(app.commands.get())


def scr(**kw):
    base = {"notices": [], "dropbox": [], "inventory": None, "bank": None, "info": None, "chat": [],
            "chat_slow": False, "quests": None, "xp": None, "gold": [], "cooldowns": {}, "inv_space": None,
            "bank_space": None, "joined": None, "disconnect": False, "dead_text": False}
    base.update(kw)
    return base


# learned cooldowns -> saved in the setup (VHL lists 2 as 4s)
app.cd_learner.clock = clock
for v in (6.0, 5.0, 4.0, 3.0, 6.0, 5.0, 4.0, 3.0):  # two countdowns, read once a second
    app.on_screen(scr(cooldowns={"2": v})); clock.t += 1
drain()
assert app.p["cooldowns"]["2"] == 6.0 and "Real cooldowns" in app.last_msg, (app.p["cooldowns"], app.last_msg)
assert a.load_json(a.PROFILES_FILE)["VHL"]["cooldowns"]["2"] == 6.0
app.on_screen(scr(cooldowns={"2": 6.0}))
drain()
assert "Real cooldowns" in app.last_msg            # no change -> nothing new queued
import contextlib, io
_buf = io.StringIO()
with contextlib.redirect_stdout(_buf):
    app.on_command("cds")
assert "2: saved 6s | measured 6s" in _buf.getvalue(), _buf.getvalue()

# press checks
app.running = True
app.last_state = {"ready": {"1": True, "2": True, "3": True, "4": True, "5": True}, "target": True}
app.press("3")
clock.t += 0.3
app.verify_presses({"ready": {"3": False}, "target": True})
assert app.press_ok == 1 and not app.press_checks
clock.t += 1.5                       # well after skill 3 went off: a miss now is a lost key, not the game busy
app.engine.last_used["4"] = clock.t
app.press("4")
clock.t += 2.7
app.verify_presses({"ready": {"4": True}, "target": True})
assert app.press_missed == 1 and "4" not in app.engine.last_used    # retry allowed right away
app.press("4")
clock.t += 2.7
app.verify_presses({"ready": {"4": True}, "target": False})          # target gone: no verdict
assert app.press_missed == 1 and not app.press_checks
for _ in range(10):
    app.press("5")
    clock.t += 2.7
    app.verify_presses({"ready": {"5": True}, "target": True})
assert "didn't show up" in app.last_msg, app.last_msg
sent.clear()

# death recovery (wait mode)
app.set_running(True)
app.current_map = "ultradage"
assert app.safety({"hp": 0, "mp": 50})
clock.t += 3
assert app.safety({"hp": 0, "mp": 50}) and app.running and app.respawning
assert app.stats.deaths == 1 and app.map_deaths == {"ultradage": 1}
assert app.safety({"hp": 0}) and app.stats.deaths == 1             # counted once
assert app.safety({"hp": 30})                                       # respawning, not full yet
assert not app.safety({"hp": 90}) and not app.respawning and "Back alive" in app.last_msg
assert app.running
# pause mode still works
app.on_command("ondeath pause")
assert app.settings["on_death"] == "pause"
app.safety({"hp": 0})
clock.t += 3
app.safety({"hp": 0})
assert not app.running
app.on_command("ondeath wait")

# alarms: HP bar gone for a minute, nothing happening for N minutes
app.set_running(True)
assert not app.check_alarms(None)
clock.t += 61
assert app.check_alarms(None) and not app.running and alerts[-1][0] == "disconnect"
app.set_running(True)
app.on_command("noprogress 1")
assert not app.check_alarms({"hp": 80})
clock.t += 30
app.count_kill()                                                     # a kill resets the clock
clock.t += 40
assert not app.check_alarms({"hp": 80})
clock.t += 30
assert app.check_alarms({"hp": 80}) and not app.running and "No kills" in alerts[-1][1]
app.on_command("noprogress off")
assert app.settings["noprogress"] == 0

# disconnect screen
app.set_running(True)
app.on_screen(scr(disconnect=True))
drain()
assert not app.running and alerts[-1][0] == "disconnect"
app.on_command("disconnectpause off")
app.set_running(True)
app.on_screen(scr(disconnect=True))
drain()
assert app.running
app.on_command("disconnectpause on")

# wanted items
app.on_command("want Blinding Light")
app.on_command("want Blinding Light")                                  # no duplicate
assert app.settings["wanted"] == ["Blinding Light"]
app.on_screen(scr(dropbox=[("Blinding Light of Destiny", 1)]))
app.on_screen(scr(dropbox=[("Blinding Light of Destiny", 1)]))
assert any(k == "wanted" for k, _ in alerts) and app.strip_text().startswith("WANTED in drop box")
n = len(alerts)
app.on_screen(scr(dropbox=[("Blinding Light of Destiny", 1)]))
assert len(alerts) == n                                                # not every read
app.on_command("want list")
assert "Blinding Light" in app.last_msg
app.on_command("want Blinding Light off")
assert app.settings["wanted"] == []

# bag nearly full, crowded drop box
app.on_screen(scr(inv_space=(118, 120)))
assert alerts[-1][0] == "invfull" and "118/120" in app.last_msg
n = len(alerts)
app.on_screen(scr(inv_space=(119, 120)))
assert len(alerts) == n                                                # once per 10 min
app.on_command("invmargin 5")
assert app.settings["invfull_margin"] == 5
app.items.pending = {f"Item {i}": 1 for i in range(8)}
app.on_screen_extras(scr())
assert "drop box" in app.last_msg
app.items.pending = {}

# quests from the screen
qs = [{"quest": "Daily", "item": "Shards", "have": 5, "need": 5}]
app.on_screen(scr(quests=qs))
app.on_screen(scr(quests=qs))
assert alerts[-1] == ("quest", "Quest ready to turn in: Daily"), alerts[-1]
app.on_command("quests")

# XP / gold
app.running = True
app.on_screen(scr(xp=1000)), app.on_screen(scr(xp=1000)), app.on_screen(scr(xp=1600)), app.on_screen(scr(xp=1600))
app.on_screen(scr(gold=[585]))
assert app.rates.xp == 600 and app.rates.gold == 585
assert "XP 600" in app.extra_stats() and "gold" in app.extra_stats()

# per-room setups
app.on_command("mapprofile hbchallenge-1 LR")
assert app.settings["map_profiles"] == {"hbchallenge": "LR"}
app.on_screen(scr(joined=('11:33 AM You joined "hbchallenge-l"', "hbchallenge")))
drain()
assert app.engine.name == "LR" and app.current_map == "hbchallenge"
app.on_screen(scr(joined=('11:33 AM You joined "hbchallenge-l"', "hbchallenge")))
assert app.commands.empty()                                            # same chat line: nothing again
app.on_command("mapprofiles")
assert "hbchallenge -> LR" in app.last_msg
app.on_command("mapprofile hbchallenge off")
app.on_command("mapprofile x NOPE")
assert "no setup called" in app.last_msg
app.on_command("class VHL")

# strip text, stats, doctor (works whether or not the game can be read)
assert app.strip_text().startswith("Kills ")
app.on_command("stats")
app.on_command("doctor")
assert app.doctor_report and app.doctor_report[0].startswith("Setup check:") and app.popup[0].startswith("Setup check")
print("\n".join(app.doctor_report))

# history + report from logs
a.LOG_DIR.mkdir(exist_ok=True)
with (a.LOG_DIR / "session_20261220_100000.csv").open("w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(a.SessionLog.HEADER)
    w.writerow(["2026-12-20 10:00:00", "0", "start", "VHL", ""])
    w.writerow(["2026-12-20 10:10:00", "600", "kill", "VHL", "1"])
    w.writerow(["2026-12-20 10:20:00", "1200", "drop", "VHL", "Bonecastle Token x30 (resource)"])
    w.writerow(["2026-12-20 10:20:00", "1200", "drop", "VHL", "Vaden Helm Token +2 (drop box x2)"])
    w.writerow(["2026-12-20 11:00:00", "3600", "pause", "VHL", ""])
hist = a.history_lines(a.LOG_DIR, 7)
assert any(h.startswith("2026-12-20") and "Bonecastle Token x30" in h for h in hist), hist
app.on_command("history 30")
assert app.popup[0].startswith("History")
report = a.build_report(a.LOG_DIR)
html = report.read_text(encoding="utf-8")
assert "Kills per day" in html and "drops per hour" in html
print("\n".join(hist))
print("keys sent:", sent)
assert not sent
print("E2E TESTS PASSED")
