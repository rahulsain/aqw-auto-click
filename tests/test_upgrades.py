"""Restart in place, checkpoints, session-end post, cooldowns from press timing, raise on misses,
shared screenshots, chat cache, drop box alert, status, cdcheck. No keys are sent to the game."""
import csv
import io
import os
import sys
import contextlib

sys.path.insert(0, sys.argv[1])
out = sys.argv[2]
import auto_skills as a

P = a.Path(out)
a.HERE = P
a.PROFILES_FILE = P / "up_profiles.json"
a.SETTINGS_FILE = P / "up_settings.json"
a.LOG_DIR = P / "up_logs"
for f in ("up_profiles.json", "up_settings.json", "items.json"):
    (P / f).unlink(missing_ok=True)
a.LOG_DIR.mkdir(exist_ok=True)
for f in a.LOG_DIR.glob("*"):
    f.unlink()
os.environ.pop(a.CHILD_ENV, None)


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


# ---------- 1) cooldowns from press time + countdown ----------
c = Clock()
L = a.CooldownLearner(clock=c)
for n in range(5):                       # 5 presses of key 5, real cooldown 6.0s, screen read ~1s apart
    press = 1000.0 + n * 20
    L.pressed("5", press)
    for t, v in ((press + 1.3, 4.7), (press + 2.3, 3.7), (press + 3.3, 2.7)):
        L.add({"5": v}, at=t)
c.t = 1100.0
assert L.learned()["5"] == 6.0, L.learned()           # the highest countdown alone would say 4.7
L2 = a.CooldownLearner(clock=c)                       # no press times: old method (highest countdown read twice)
for n in range(8):
    for t, v in ((1000 + n * 20 + 1.3, 4.7), (1000 + n * 20 + 2.3, 3.7)):
        L2.add({"5": v}, at=t)
assert L2.learned()["5"] == 4.7, L2.learned()
L3 = a.CooldownLearner(clock=c)                       # a misread among good reads changes nothing
for n in range(5):
    press = 1000.0 + n * 20
    L3.pressed("4", press)
    L3.add({"4": 9.9 if n == 2 else 4.0}, at=press + 2.0)
    L3.add({"4": 3.0}, at=press + 3.0)
assert L3.learned()["4"] == 6.0, L3.learned()
L3.reset()
assert not L3.learned() and not L3.presses

# ---------- app ----------
app = a.App("LR")
app.settings["sound"] = False
app.settings["autoclass"] = False
app.settings["webhook"] = "https://discord.invalid/hook"
app.wait = lambda seconds: None
posts, files = [], []
a.notify = lambda url, body, done=None: (posts.append(body), done and done(True, "ok"))
a.notify_file = lambda url, body, name, data, done=None: files.append(body)


def drain():
    while not app.commands.empty():
        app.on_command(app.commands.get())


def said():
    buf = io.StringIO()
    return buf


# ---------- 2) a key that keeps missing gets +0.5s, and the learner can't lower it for 15 minutes ----------
app.p["cooldowns"]["5"] = 3.2
for ok in (True, False, True, False, False):
    app._press_result(ok, "5")
drain()
assert app.p["cooldowns"]["5"] == 3.7, app.p["cooldowns"]
assert "keeps not going off" in app.last_msg and app.cd_floor["5"][0] == 3.7
saved = a.load_profiles()
assert saved["LR"]["cooldowns"]["5"] == 3.7
for ok in (True, True, True, False, True, True, True, True, False, True):   # 2 misses in 10: no raise
    app._press_result(ok, "4")
drain()
assert app.p["cooldowns"]["4"] == a.load_profiles()["LR"]["cooldowns"]["4"]
# learned 3.2 again within 15 minutes: not applied
app.cd_learner.learned = lambda listed=None: {"5": 3.2}
app.settings["learn_cd"] = True
app.on_screen_extras({"cooldowns": {"5": 1.0}, "new_drops": []})
drain()
assert app.p["cooldowns"]["5"] == 3.7
app.cd_floor["5"] = (3.7, a.time.monotonic() - 1000)     # 15 minutes later: measured value wins
app.warned.pop("_cdlearn", None)
app.on_screen_extras({"cooldowns": {"5": 1.0}, "new_drops": []})
drain()
assert app.p["cooldowns"]["5"] == 3.2, app.p["cooldowns"]
del app.cd_learner.learned
# confirmed presses feed the learner with the time they went in
app.press_checks = [{"key": "3", "t": 500.0}]
app.verify_presses({"ready": {"3": False}, "target": True})
assert app.cd_learner.presses.get("3") == 500.0

# ---------- 3) checkpoints + read_sessions without a summary ----------
app.stats.presses = {"2": 7, "4": 12}
app.last_checkpoint = a.time.monotonic() - 400
app.check_checkpoint()
app.check_checkpoint()                                 # not again right away
rows = list(csv.DictReader(open(app.log.path, encoding="utf-8")))
cps = [r for r in rows if r["event"] == "checkpoint"]
assert len(cps) == 1 and "presses 2x7 4x12" in cps[0]["detail"], cps
with (a.LOG_DIR / "session_20261220_120000.csv").open("w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["time", "seconds", "event", "class", "detail"])
    for t, ev, d in (("0", "session", "send=bg"), ("1", "start", ""), ("50", "kill", ""),
                     ("300", "checkpoint", "ran 0:05:00 | kills 1 | presses 1x9 4x3 | no target 30% of the time"),
                     ("320", "kill", "")):                       # killed: no summary line
        w.writerow(["2026-12-20 12:00:00", t, ev, "LR", d])
sess = [x for x in a.read_sessions(a.LOG_DIR) if x.get("kills") == 2]
assert sess and sess[0]["presses"] == {"1": 9, "4": 3} and sess[0]["downtime"].startswith("no target 30%"), sess

# ---------- 4) session-end post ----------
posts.clear()
app.stats.run_since = None
app.stats.run_acc = 30.0
app.session_end_post(False)
assert not posts                                       # under a minute: nothing
app.stats.run_acc = 600.0
app.stats.kills = 42
app.session_end_post(False)
e = posts[-1]["embeds"][0]
assert "Session ended" in e["title"] and e["description"].startswith("\u23F1 **0:10:00**") and posts[-1]["content"] == ""
assert any(f["name"] == "Key presses" and "4\u00d712" in f["value"] for f in e["fields"]), e
app.session_end_post(True)
assert "Restarting" in posts[-1]["embeds"][0]["title"]
app.settings["discord_session_end"] = False
n = len(posts)
app.session_end_post(False)
assert len(posts) == n
app.settings["discord_session_end"] = True

# ---------- 5) restart command (needs the supervisor) ----------
app.on_command("restart")
assert not app.restart and not app.quit and "supervisor" in app.last_msg
os.environ[a.CHILD_ENV] = "1"
app.on_command("restart")
assert app.restart and app.quit
app.restart = app.quit = False
calls = []
real_call = a.subprocess.call
seq = [75, 75, 3]
a.subprocess.call = lambda cmd, env=None: (calls.append((cmd, env.get(a.CHILD_ENV))), seq.pop(0))[1]
with contextlib.redirect_stdout(io.StringIO()):
    assert a.supervise() == 3
assert len(calls) == 3 and all(e == "1" for _, e in calls) and calls[0][0][1].endswith("auto_skills.py")
a.subprocess.call = real_call
# Discord: owner only, replies first
app.settings["bot_owner"] = "555"
body, _ = app.bot_reply("!aqw restart", {"id": "555"})
assert "Restarting" in body["embeds"][0]["title"]
assert app.bot_reply("!aqw restart", {"id": "666"}) is None
a.time.sleep(3.3)
assert app.commands.get_nowait() == "restart"
os.environ.pop(a.CHILD_ENV)
assert "Can't restart" in app.bot_reply("!aqw restart", {"id": "555"})[0]["embeds"][0]["title"]

# ---------- 6) shared screenshot + chat cache ----------
fr = a.Frame(4, 4, bytes(64))
a._last_capture[0], a._last_capture[1] = a.time.monotonic(), fr
assert a.recent_frame(0.4) is fr
a._last_capture[0] = a.time.monotonic() - 2
assert a.recent_frame(0.4) is None
reads = []
real_read = a._read_chat
a._read_chat = lambda *x: (reads.append(1), [{"chan": "zone", "who": "A", "text": "hi"}])[1]
a._chat_cache[0] = None
big = a.Frame(960, 550, bytes(960 * 550 * 4))
m1 = a.read_chat(big)
m2 = a.read_chat(big)
assert len(reads) == 1 and m1 == m2 == [{"chan": "zone", "who": "A", "text": "hi"}]
m2[0]["text"] = "changed"                               # callers can't change the cache
assert a.read_chat(big)[0]["text"] == "hi"
data = bytearray(big.data)
data[(451 * 960 + 100) * 4] = 255                       # something changed in the chat area
a.read_chat(a.Frame(960, 550, bytes(data)))
assert len(reads) == 2
a._read_chat = real_read

# ---------- 7) drop box alert on Discord ----------
alerts = []
app.alert = lambda sound, text, kind=None: alerts.append((kind, text))
app.items.pending = {f"Item {i}": i + 1 for i in range(9)}
app.on_screen_extras({"new_drops": []})
assert alerts and alerts[-1][0] == "dropbox" and "9 different items" in alerts[-1][1] and "Item 8 \u00d79" in alerts[-1][1], alerts
assert "dropbox" in a.SCREEN_ALERTS and a.DISCORD_STYLE["dropbox"][0].endswith("Drop box filling up")
n = len(alerts)
app.on_screen_extras({"new_drops": []})
assert len(alerts) == n                                 # once per 10 minutes
app.warned.pop("dropbox")
app.settings["dropbox_alert"] = 0
app.on_screen_extras({"new_drops": []})
assert len(alerts) == n
app.settings["dropbox_alert"] = 8
app.items.pending = {}

# ---------- 8) status ----------
app.on_screen({"notices": [], "dropbox": [], "inventory": None, "bank": None, "info": None, "chat": [],
               "chat_slow": False, "quests": None, "xp": None, "gold": [], "cooldowns": {}, "inv_space": (20, 120),
               "bank_space": None, "joined": None, "disconnect": False, "dead_text": False, "chat_msgs": []})
app.cpu_samples = [(a.time.monotonic() - 60, a.time.process_time() - 3.0)]
lines = app.status_lines("zone")
text = "\n".join(lines)
assert "Paused" in text and "Screen reads: 1/min" in text and "CPU 5% of a core" in text, text
assert "Chat box sends to: zone" in text and "Bag 20/120" in text and "webhook \u2713" in text
assert "Cooldowns: 1=" in text
a.chat_channel = lambda frame=None: "guild"
body, _ = app.bot_reply("!aqw status", {"id": "555"})
assert "Helper status" in body["embeds"][0]["title"] and "sends to: guild" in body["embeds"][0]["description"]
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    app.on_command("status")
assert "Screen reads" in buf.getvalue() and "**" not in buf.getvalue()

# ---------- 9) cdcheck ----------
app.p["cooldowns"].update({"4": 6.0, "5": 3.2})
app.cd_learner = a.CooldownLearner(clock=c)
for n in range(5):
    press = 1000.0 + n * 20
    app.cd_learner.pressed("5", press)
    app.cd_learner.add({"5": 4.7}, at=press + 1.3)
    app.cd_learner.add({"5": 3.7}, at=press + 2.3)
c.t = 1100.0
rep = "\n".join(app.cdcheck_report())
assert "5: saved 3.2s | measured 6s (press timing, 5 timed presses) -> saved is too SHORT" in rep, rep
assert "4: saved 6s | not measured yet" in rep
app.on_command("cdcheck 30")
assert app.cdcheck_until > 0 and "Measuring cooldowns for 30s" in app.last_msg
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    app.check_cdcheck(now=app.cdcheck_until + 1)
assert "too SHORT" in buf.getvalue() and app.cdcheck_until == 0
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    app.on_command("cds")
assert "measured 6s" in buf.getvalue()
# ---------- 10) webhook optional: the bot posts when there's no webhook ----------
bot_calls = []
a.bot_post = lambda token, channel, body, png=None, done=None, reply_to=None: (
    bot_calls.append((token, channel, body, png, reply_to)), done and done(True, "HTTP 200"))
posts.clear(); files.clear()
app.settings.update({"webhook": "https://discord.invalid/hook", "bot_token": "t" * 70, "bot_channel": "123"})
assert app.post_route() == "webhook"
app.post({"embeds": [{}]})
assert len(posts) == 1 and not bot_calls                      # webhook set: webhook wins
app.settings["webhook"] = ""
assert app.can_post() and app.post_route() == "bot"
app.post({"username": "AQW Helper", "embeds": [{}]}, b"PNG", reply_to="999")
assert len(bot_calls) == 1 and bot_calls[0][1] == "123" and bot_calls[0][3] == b"PNG" and bot_calls[0][4] == "999"
# alerts, summaries, chat, session end and bot replies all reach the bot
a.capture_game = lambda: None
a.App.alert(app, "death", "You died", kind="death")
a.time.sleep(0.3)                                              # the screenshot thread
app.send_summary()
app.chat_mirror, app.chat_out, app.chat_sent_at = a.ChatMirror(), [], -100.0
app.check_chat([], now=0.0)
look = [{"chan": "zone", "who": "Bob", "text": "hi"}]
app.check_chat(look, now=1.0); app.check_chat(look, now=2.0)
app.stats.run_acc = 600.0
app.session_end_post(False)
titles = [c[2]["embeds"][0].get("title", "") for c in bot_calls[1:]]
assert any("You died" in t for t in titles) and any("Game chat" in t for t in titles), titles
assert any("Session ended" in t for t in titles) and len(bot_calls) >= 5, titles
assert not posts[1:], posts                                    # nothing went to a webhook
# a bot command gets its answer as a reply to the user's message
app.settings["bot_owner"] = ""
app.bot_after = "10"
inbox = [[{"id": "11", "content": "!aqw status", "author": {"id": "555"}}]]
n = len(bot_calls)
app.bot_check(lambda m, path, t, b=None: (200, inbox.pop(0), {}))
assert len(bot_calls) == n + 1 and bot_calls[-1][4] == "11" and "Helper status" in bot_calls[-1][2]["embeds"][0]["title"]
# status line + test command say where messages go
assert any("posting via the bot" in ln for ln in app.status_lines())
app.on_command("webhook test")
a.time.sleep(0.1)
assert "via the bot: sent" in app.last_msg, app.last_msg
# can't post (403): told once
app.bot_problem = ""
a.bot_post = lambda token, channel, body, png=None, done=None, reply_to=None: done and done(False, "HTTP 403")
app.post({"embeds": [{}]})
assert "Send Messages" in app.bot_problem
# nowhere to post
app.settings.update({"bot_token": "", "bot_channel": ""})
assert not app.can_post() and app.post_route() == ""
got = []
app.post({"embeds": [{}]}, done=lambda ok, info: got.append((ok, info)))
assert got == [(False, "no webhook or bot set")]
app.on_command("webhook test")
assert "Nowhere to post" in app.last_msg
print("UPGRADE TESTS PASSED")
