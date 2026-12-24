"""New features: boss order, unused-skill hints, AoE kills from XP, downtime, class/room compare,
first-ever drops, Discord summary, report charts. No game keys."""
import csv
import sys

sys.path.insert(0, sys.argv[1])
out = sys.argv[2]
import auto_skills as a

P = a.Path(out)
a.HERE = P
a.PROFILES_FILE = P / "feat_profiles.json"
a.SETTINGS_FILE = P / "feat_settings.json"
a.LOG_DIR = P / "feat_logs"
for f in ("feat_profiles.json", "feat_settings.json", "items.json"):
    (P / f).unlink(missing_ok=True)
a.LOG_DIR.mkdir(exist_ok=True)
for f in a.LOG_DIR.glob("*"):
    f.unlink()


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


# ---------- 1) boss order ----------
c = Clock()
sent = []
profiles = a.default_profiles()
lr = profiles["LR"]
lr["boss"], lr["boss_after"] = ["3", "4", "5", "2", "1"], 8.0
e = a.Engine(profiles, "LR", send=sent.append, clock=c)
ready = {k: True for k in "123456"}
st = {"target": True, "thp": 80.0, "hp": 100.0, "mp": 100.0, "ready": ready}
e.new_fight()
assert e.phase(st) == "main"
e.step(st)
assert sent[-1] == "4", sent                     # normal order first
c.t += 9
assert e.phase(st) == "boss"
e.step(st)
assert sent[-1] == "3", sent                     # long fight: the boss order (3 first)
e.new_fight()                                    # next enemy: back to the farm order
assert e.phase(st) == "main"
assert e.phase({"target": False, "ready": ready}) == "main"
assert e.phase({**st, "thp": 10.0}) == "boss" or not e.p.get("execute")
assert "boss>8s: 3 4 5 2 1" in a.describe("LR", lr)
lr["boss"] = []
c.t += 20
assert e.phase(st) == "main"                     # no boss order set: nothing changes
print("boss order ok")

# ---------- 2) unused-skill hints ----------
p = {"rotation": ["4", "5", "2", "3", "1"], "rules": {}}
hints = a.usage_hints("LR", p, {"3": {"ready": 280.0, "blocked": 0.0, "mp": 0.0},
                                "4": {"ready": 10.0, "blocked": 0.0, "mp": 0.0}},
                      300.0, {"4": 11, "5": 8, "2": 8, "3": 1, "1": 43})
assert len(hints) == 1 and hints[0][:2] == ("3", "unused"), hints
assert "'rot 4 3 5 2 1'" in hints[0][2] and "'boss 3 4 5 2 1'" in hints[0][2], hints[0][2]
p = {"rotation": ["5", "3", "2", "4", "1"], "rules": {"4": ["mp>50"]}}
hints = a.usage_hints("CAV", p, {"4": {"ready": 0.0, "blocked": 200.0, "mp": 200.0 * 45}}, 300.0,
                      {"5": 14, "3": 20, "2": 30, "4": 0})
assert hints and hints[0][:2] == ("4", "blocked") and "'if 4 mp>35'" in hints[0][2], hints
assert a.usage_hints("X", p, {"4": {"ready": 30.0, "blocked": 10.0, "mp": 0.0}}, 300.0, {"4": 9, "5": 10}) == []
print("hints ok")

# ---------- 3) kills from XP ----------
xk = a.XpKillEstimator()
for g in [100] * 6:
    xk.add(g)
assert xk.kills() is None                        # not enough gains yet
for g in [100, 100, 200, 300, 5000, 0]:
    xk.add(g)
assert xk.per_kill() == 100 and xk.kills() == 8 + 2 + 3, (xk.per_kill(), xk.kills())   # 5000 = quest turn-in, left out
print("xp kills ok")

# ---------- App flows ----------
clock = Clock()
a.time.monotonic = clock
a.send_key = lambda k: None
# an old log: CAV and LR in ultraphedra, LR is faster; 'Old Sword' dropped before
with (a.LOG_DIR / "session_20261220_100000.csv").open("w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(a.SessionLog.HEADER)
    rows = [("0", "session", "CAV", ""), ("1", "map", "CAV", "ultraphedra"), ("2", "start", "CAV", "")]
    rows += [(str(10 + i * 10), "kill", "CAV", str(i + 1)) for i in range(30)]            # 30 kills / ~5 min
    rows += [("300", "drop", "CAV", "Old Sword +1 (drop box x1)"), ("302", "pause", "CAV", ""),
             ("303", "class", "LR", ""), ("304", "start", "LR", "")]
    rows += [(str(310 + i * 5), "kill", "LR", str(i + 1)) for i in range(60)]             # 60 kills / ~5 min
    rows += [("400", "death", "LR", ""), ("450", "aoe", "LR", "+20 (XP: 100 per kill)"),
             ("604", "pause", "LR", "The game shows a disconnect / server screen"),
             ("605", "summary", "LR", "ran 0:10:00 | kills 90 | presses 1x43 2x8 3x1 4x11 5x8")]
    for t, ev, cls, d in rows:
        w.writerow(["2026-12-20 10:00:00", t, ev, cls, d])
sess = a.read_sessions(a.LOG_DIR)[0]
assert sess["aoe"] == 20 and sess["presses"]["4"] == 11 and len(sess["deaths_t"]) == 1 and len(sess["disc_t"]) == 1
assert sess["per_room"][("LR", "ultraphedra")]["kills"] == 60
lines = a.compare_lines(a.LOG_DIR, 3650)
assert any("ultraphedra" in ln and "LR" in ln and "<- best" in ln for ln in lines), lines
assert not any("CAV" in ln and "<- best" in ln for ln in lines), lines
assert "oldsword" in a.known_drop_keys(a.LOG_DIR)

app = a.App("LR")
app.settings["sound"] = False
app.settings["autoclass"] = False
app.engine.clock = clock
app.wait = lambda seconds: None
alerts, posts = [], []
app.alert = lambda sound, text, kind=None: alerts.append((kind or sound, text))
a.notify = lambda url, body, done=None: posts.append(body)


def drain():
    while not app.commands.empty():
        app.on_command(app.commands.get())


def scr(**kw):
    base = {"notices": [], "dropbox": [], "inventory": None, "bank": None, "info": None, "chat": [],
            "chat_slow": False, "quests": None, "xp": None, "gold": [], "cooldowns": {}, "inv_space": None,
            "bank_space": None, "joined": None, "disconnect": False, "dead_text": False}
    base.update(kw)
    return base


app.set_running(True)
# 4) first-ever drop: 'Old Sword' is in the logs, 'Vileture Fledgling' is new
app.on_screen_extras(scr(new_drops=[("Old Sword", "popup"), ("Vileture Fledgling", "box")]))
assert [k for k, _ in alerts] == ["first"] and "Vileture Fledgling" in alerts[0][1], alerts
app.on_screen_extras(scr(new_drops=[("Vileture Fledgling", "box")]))
assert len(alerts) == 1                            # only the first time
app.on_command("firstdrop off")
app.on_screen_extras(scr(new_drops=[("Brand New Thing", "popup")]))
assert len(alerts) == 1 and app.settings["first_drop"] is False
app.on_command("firstdrop on")
print("first drop ok")

# 5) AoE kills from XP: 10 single kills, then gains worth 2 and 3 kills
xp = 1_000_000
for g in [100] * 10 + [200, 300]:
    for _ in range(2):                             # each XP value is read twice before it counts
        app.on_screen_extras(scr(xp=xp))
    xp += g
    app.on_screen_extras(scr(xp=xp))
    app.on_screen_extras(scr(xp=xp))               # XP shows the kill first...
    app.stats.kills += 1                           # ...the target counter one look later (one death seen)
for _ in range(4):
    app.on_screen_extras(scr(xp=xp))
assert app.stats.aoe == 3, (app.stats.aoe, app.xpk.kills())  # 15 kills' worth of XP - 12 counted
assert "+~3 AoE" in app.stats.summary() and "+3 AoE" in app.strip_text()
# max level: XP never moves - the gold pop-ups (one per enemy) count instead
app.rates.clock = clock                            # pop-up timing on the test clock
app.new_room_estimate()
base_aoe = app.stats.aoe
# each look: [(gold, x)] - pop-ups float over the enemy that died
looks = []
for i in range(8):                                  # 8 single kills of the same mob type: always 585 g
    looks += [[(585, 450.0)], [(585, 452.0)], [], []]   # seen on two looks, then gone
looks += [[(585, 300.0), (585, 450.0), (585, 600.0)], [(585, 301.0), (586, 451.0), (585, 600.0)], [], []]
looks += [[(585, 450.0)], [(586, 450.0)], [], []]  # one kill, misread on the second look
counted = None
for pops in looks:
    clock.t += 1.2
    app.on_screen_extras(scr(xp=99_999_999, gold=[g for g, _ in pops], gold_at=pops))
    if pops and counted is None:                    # the target counter sees one death per wave
        app.stats.kills += 1
    counted = pops[0] if pops else None
for _ in range(4):
    app.on_screen_extras(scr(xp=99_999_999))
assert app.rates.gold_pops - app.gold0 == 12, app.rates.gold_pops - app.gold0
assert app.stats.aoe - base_aoe == 2, (app.stats.aoe, base_aoe)   # 12 enemies, 10 counted on the target
print("aoe ok")

# 6) downtime: 30s with a target, 30s without, waits measured
for i in range(80):
    clock.t += 1
    app.track_target({"target": i % 10 < 5, "thp": 50.0, "hp": 100, "mp": 100})
txt = app.downtime_text()
assert a.re.search(r"no target (4|5)\d%", txt) and "waiting for the next enemy" in txt, txt
assert "no target" in app.extra_stats()
app.dt_target, app.dt_none = 300.0, 400.0          # 10+ min, mostly no target: one hint per room
app.current_map = "ultraphedra"
app.check_downtime()
app.check_downtime()
assert sum("crowded" in h for h in app.hints) == 1, app.hints
print("downtime ok")

# 7) unused-skill hints from live fighting
app.hinted.clear()
app.hints.clear()
st = {"target": True, "thp": 80.0, "hp": 100.0, "mp": 100.0, "ready": {k: True for k in "123456"}}
app.check_usage(st, None)                          # first look at this class: counters start
app.usage_presses.update({"4": 11, "5": 8, "2": 8, "3": 0})
app.engine.last_used.clear()
for _ in range(160):
    clock.t += 2.0
    app.check_usage(st, None)
assert any("skill 3" in h and "rot 4 3 5 2 1" in h for h in app.hints), app.hints
app.on_command("hints")
assert app.popup and app.popup[0] == "Skill use"
print("usage hints ok")

# 8) Discord summary: no ping, only while running, every N minutes
app.settings["webhook"] = "https://discord.invalid/hook"
app.settings["discord_ping"] = "123456789012345678"
app.stats.clock = clock                             # running time on the test clock
app.stats.run_since, app.stats.run_acc = clock.t, 0.0
app.on_command("summary 30")
assert app.settings["discord_summary"] == 30
app.check_summary()                                 # first call: takes the starting point
posts.clear()
app.stats.drops["DoomCoin"] = {"count": 5, "qty": 5}
app.stats.kills += 7
clock.t += 31 * 60
app.check_summary()
assert len(posts) == 1, posts
body = posts[0]
assert body["content"] == "" and body["allowed_mentions"] == {"parse": []}, body   # never pings
assert body["embeds"][0]["title"].endswith("Farming summary") and "DoomCoin **+5**" in body["embeds"][0]["description"]
assert "7 kills" in body["embeds"][0]["description"], body["embeds"][0]["description"]
app.check_summary()
assert len(posts) == 1                               # not again until 30 more minutes
app.on_command("summary off")
assert app.settings["discord_summary"] == 0
print("summary ok")

# 9) boss commands + report with the new charts
app.on_command("boss 3 4 5 2 1")
app.on_command("bossafter 10")
assert app.p["boss"] == ["3", "4", "5", "2", "1"] and app.p["boss_after"] == 10.0
app.on_command("boss clear")
assert app.p["boss"] == []
app.stats.presses.update({"4": 11, "3": 1})
path = a.build_report(a.LOG_DIR, live={"presses": dict(app.stats.presses), "downtime": app.downtime_text(),
                                        "hints": app.hints})
page = path.read_text(encoding="utf-8")
for part in ("kills and drops every 5 minutes", "skill presses", "Which class farms each room best",
             "Downtime:", "Hints"):
    assert part in page, part
old_only = P / "feat_logs_old"
old_only.mkdir(exist_ok=True)
for f in old_only.glob("*"):
    f.unlink()
(old_only / "session_20261220_100000.csv").write_bytes((a.LOG_DIR / "session_20261220_100000.csv").read_bytes())
page = a.build_report(old_only).read_text(encoding="utf-8")
assert "| death" in page and page.count('stroke-dasharray="4 3"') == 2, "death + disconnect markers"
assert "+20" in page and "key 4" in page        # AoE kills and presses from the log's summary line
app.on_command("compare 3650")
assert app.popup and "comparison" in app.popup[0]
# 10) Discord bot: '!aqw' in the channel -> summary through the webhook (read-only)
calls = []
inbox = [[{"id": "100", "content": "old message"}],
         [{"id": "102", "content": "!aqw drops", "author": {"bot": False}},
          {"id": "101", "content": "!AQW", "author": {"bot": False}},
          {"id": "103", "content": "!aqw", "author": {"bot": True}},           # our own / other bots
          {"id": "104", "content": "!aqw", "author": {}, "webhook_id": "9"},
          {"id": "105", "content": "hello", "author": {"bot": False}},
          {"id": "106", "content": "!aqw pause", "author": {"bot": False}}],  # not a control command
         []]


def fake_api(method, path, token, body=None):
    calls.append(path)
    return 200, inbox.pop(0), {}


try:
    app.on_command("discordbot short 123")
except Exception:
    pass
assert not app.settings.get("bot_token")
app.settings["webhook"] = "https://discord.invalid/hook"
app.on_command("discordbot " + "x" * 70 + " 123456789012345678")
assert app.settings["bot_channel"] == "123456789012345678" and "x" * 70 not in app.last_msg   # token never shown
posts.clear()
app.bot_check(fake_api)                              # first look: remember the newest message, answer nothing
assert posts == [] and app.bot_after == "100" and calls[0].endswith("?limit=1")
app.bot_check(fake_api)
assert "after=100" in calls[1] and app.bot_after == "106"
titles = [b["embeds"][0]["title"] for b in posts]
assert len(posts) == 3 and "Session so far" in titles[0], titles  # 101 summary, 102 drops, 106 help
assert "DoomCoin" in posts[1]["embeds"][0]["description"], posts[1]
assert "Owner only" in titles[2], titles           # control needs pairing first
assert all(b["allowed_mentions"] == {"parse": []} and b["content"] == "" for b in posts)   # replies never ping
assert app.running                                   # '!aqw pause' did nothing
app.bot_check(fake_api)
assert len(posts) == 3
for code, word in ((401, "token"), (403, "access"), (404, "channel ID")):
    app.bot_problem = ""
    app.bot_check(lambda m, pth, t, b=None, c=code: (c, {"message": "x"}, {}))
    assert word in app.last_msg, (code, app.last_msg)
# 11) screenshots, read-only commands, pairing, owner lock, remote pause/quit/want/goal
files = []
a.notify_file = lambda url, body, name, data, done=None: files.append((body, name, data))
W, H = 8, 6
px = bytearray()
for y in range(H):
    for x in range(W):
        px += bytes((10 * x, 20 * y, 200, 255))      # BGRA
frame = a.Frame(W, H, bytes(px))
png = a.frame_png(frame)
assert png[:8] == b"\x89PNG\r\n\x1a\n"
import struct, zlib
w2, h2 = struct.unpack(">II", png[16:24])
assert (w2, h2) == (4, 3)
idat = png[png.index(b"IDAT") + 4:png.index(b"IEND") - 8]
raw = zlib.decompress(idat)
assert len(raw) == 3 * (1 + 3 * 4) and raw[1:4] == bytes((200, 0, 0))     # first pixel RGB
assert raw[1 + 13 + 3:1 + 13 + 6] == bytes((200, 40, 20))                  # row y=2, x=2 -> B=20, G=40
a.capture_game = lambda: frame


def ask(text, uid="555", name="me"):
    posts.clear(); files.clear()
    r = app.bot_reply(text, {"id": uid, "username": name})
    return r


body, pic = ask("!aqw screen")
assert pic and pic[:4] == b"\x89PNG" and body["embeds"][0]["image"]["url"] == "attachment://screen.png"
body, _ = ask("!aqw")
assert "Session so far" in body["embeds"][0]["title"] and "\u23F1" in body["embeds"][0]["description"]
for cmd, word in (("box", "Drop box"), ("quests", "Quests"), ("goals", "Item goals"), ("hints", "Skill use"),
                  ("compare", "Best class"), ("history", "History"), ("want", "Wanted"), ("help", "Commands")):
    body, _ = ask("!aqw " + cmd)
    assert word in body["embeds"][0]["title"], (cmd, body["embeds"][0]["title"])
app.settings["wanted"] = ["Void Gem"]
assert "Void Gem" in ask("!aqw want")[0]["embeds"][0]["description"]
# not paired yet: control refused, pairing refused unless started at the PC
assert "Owner only" in ask("!aqw pause")[0]["embeds"][0]["title"]
assert "Not pairing" in ask("!aqw pair")[0]["embeds"][0]["title"]
app.on_command("discordbot pair")
assert "Paired" in ask("!aqw pair", "555", "me")[0]["embeds"][0]["title"]
assert app.settings["bot_owner"] == "555"
assert ask("!aqw", "666", "stranger") is None           # somebody else: ignored
assert ask("!aqw pair", "666", "stranger") is not None and app.settings["bot_owner"] == "555"   # pairing closed
while not app.commands.empty():
    app.commands.get()
app.running = True
assert "Paused" in ask("!aqw pause")[0]["embeds"][0]["title"]
assert app.commands.get_nowait() == "pause Discord"
ask("!aqw want Void Aura")
assert app.commands.get_nowait() == "want Void Aura"
ask("!aqw goal Void Aura 50")
assert app.commands.get_nowait() == "itemgoal Void Aura 50"
assert "Use" in ask("!aqw goal Void Aura")[0]["embeds"][0]["description"] and app.commands.empty()
app.running = False
assert "Started" in ask("!aqw start")[0]["embeds"][0]["title"] and app.commands.get_nowait() == "start Discord"
app.running = True
assert "Already running" in ask("!aqw start")[0]["embeds"][0]["title"] and app.commands.empty()
typed = []
a.type_in_chat = lambda text, keep_end=False: typed.append(text)
a.chat_channel = lambda frame=None: "zone"
app.last_typed = -10
assert "Typed" in ask("!aqw say hello Guys  :)")[0]["embeds"][0]["title"] and typed[-1] == "hello Guys :)"
app.last_typed = -10
ask("!aqw join battleon-1234")
assert typed[-1] == "/join battleon-1234"
assert "Join" in ask("!aqw join bad room!")[0]["embeds"][0]["title"] and len(typed) == 2
a.type_in_chat = lambda text, keep_end=False: "the game is minimized"
app.last_typed = -10
assert "Not typed" in ask("!aqw say hi")[0]["embeds"][0]["title"]
assert ask("!aqw say hi", "666", "stranger") is None
assert "**guild**" in ask("!aqw mirror guild")[0]["embeds"][0]["description"] and app.settings["chat_mirror"] == "guild"
ask("!aqw mirror all")
app.on_command("discordbot owner off")
assert app.settings["bot_owner"] == ""
app.on_command("discordbot owner 123456789")
assert app.settings["bot_owner"] == "123456789"
app.settings["bot_owner"] = ""
# screenshot goes through bot_check as a file upload
inbox[:] = [[{"id": "300", "content": "!aqw screen", "author": {"id": "555"}}]]
app.bot_after = "200"
app.settings["bot_token"], app.settings["bot_channel"] = "t" * 70, "1"
posts.clear(); files.clear()
app.bot_check(fake_api)
assert len(files) == 1 and files[0][1] == "screen.png" and not posts
# alerts: deaths get a screenshot, others don't; the setting turns it off
import threading
files.clear(); posts.clear()
app.send_with_screen(app.discord_message("death", "You died"))
assert len(files) == 1 and files[0][0]["embeds"][0]["image"]["url"] == "attachment://screen.png"
a.capture_game = lambda: None
files.clear(); posts.clear()
app.send_with_screen(app.discord_message("death", "You died"))
assert not files and len(posts) == 1                  # minimized: plain message
app.on_command("alertscreens off")
assert app.settings["alert_screens"] is False
posts.clear()
app.sound = lambda s: None
a.App.alert(app, "death", "You died", kind="death")
assert len(posts) == 1
app.on_command("alertscreens on")
# 12) chat: colour rows -> messages, new-line detection, Discord batching, typing lock
assert a.chat_px(248, 248, 248) == "w" and a.chat_px(152, 200, 248) == "b" and a.chat_px(0, 248, 248) == "c"
assert a.chat_px(192, 192, 216) == "" and a.chat_px(128, 255, 0) == "g" and a.chat_px(255, 120, 255) == "p"
R = [("Raizel 7: u taunt when u see the boss recharge", 52, 418, "w", "b"),
     ("animation", 52, 430, "b", "b"),                           # wrapped row
     ("Prav: k", 52, 446, "w", "b"),
     ("Your status is now Away From Keyboard (AFK).", 51, 463, "c", "c"),
     ("more text", 52, 470, "b", "b"),                           # after a game line: not joined
     ("[Guild] [Safiria] relay keeper: <sam rivers>", 52, 385, "w", "g"),
     ("desolich-l", 61, 397, "g", "g"),
     ("Bob whispers: you there?", 52, 480, "w", "p"),
     ("no colon here", 52, 490, "w", "b")]
msgs = a.chat_messages(R)
assert [(m["chan"], m["who"]) for m in msgs] == [("guild", "sam rivers"), ("zone", "Raizel 7"),
                                                 ("zone", "Prav"), ("whisper", "Bob whispers")], msgs
assert msgs[0]["text"] == "desolich-1" and msgs[0]["via"] == "relay keeper" and msgs[1]["text"].endswith("boss recharge animation")
mir = a.ChatMirror()
assert mir.new(msgs, now=0) == []                              # already on screen: not new
again = [dict(m) for m in msgs]
again[1]["text"] = "u taunt when u see the boss recharg animation"    # OCR noise
again.append({"chan": "guild", "who": "[Safiria] sam", "text": "anyone ultra?"})
assert mir.new(again, now=3) == []                             # new line: wait for a second read
assert [m["text"] for m in mir.new(again, now=6)] == ["anyone ultra?"]
assert mir.new(again, now=60) == []                            # still on screen
# stack: a misread old line above known lines is never new; only lines below the lowest known one
odd = [{"chan": "zone", "who": "Raizel", "text": "u tant whn u se the bos"}] + again
assert mir.new(odd, now=61) == [] and mir.new(odd, now=64) == []
# a line read once and then never again (a misread) is dropped
assert mir.new(again + [{"chan": "zone", "who": "Xq", "text": "zzkq"}], now=65) == []
assert mir.new(again, now=68) == [] and mir.new(again, now=71) == []
k = [{"chan": "zone", "who": "Prav", "text": "k"}]
assert mir.new(k, now=300) == [] and [m["text"] for m in mir.new(k, now=303)] == ["k"]   # said again later
app.settings["discord_ping"] = "987654321098765432"
app.chat_mirror, app.chat_out, app.chat_sent_at = a.ChatMirror(), [], -100.0
app.chat_recent.clear()
posts.clear()
app.check_chat(msgs, now=0.0)                                  # first look primes
assert not posts
look2 = again[1:] + [{"chan": "zone", "who": "Cool_Guy", "text": "hi @everyone *bold*"}]
app.check_chat(look2, now=1.0)
assert not posts                                               # read once so far
app.check_chat(look2, now=2.0)
assert len(posts) == 1 and posts[0]["content"] == ""           # no whisper: no ping
d = posts[0]["embeds"][0]["description"]
assert "**Cool\\_Guy**: hi @\u200beveryone \\*bold\\*" in d and "**[Safiria] sam**: anyone ultra?" in d, d
assert d.index("anyone ultra") < d.index("Cool")              # top to bottom, like the game
assert posts[0]["embeds"][0]["title"].endswith("Game chat")
look3 = look2 + [{"chan": "whisper", "who": "From Bob", "text": "hey"}]
app.check_chat(look3, now=3.0)
app.check_chat(look3, now=4.0)
assert len(posts) == 1                                         # grouped: waits 5s
app.check_chat(look3, now=8.0)
assert len(posts) == 2 and posts[1]["content"] == "<@&987654321098765432>"    # whispers ping
app.settings["chat_mirror"] = "guild"
look4 = look3 + [{"chan": "zone", "who": "Other", "text": "zone talk"}]
app.check_chat(look4, now=20.0)
app.check_chat(look4, now=21.0)
assert len(posts) == 2
app.check_chat(None, now=30.0)                                 # bank open: nothing read
assert [m["who"] for m in app.chat_recent][-1] == "Other"      # remembered for '!aqw chat' anyway
body, _ = ask("!aqw chat")
assert "Other" in body["embeds"][0]["description"] and "From Bob" in body["embeds"][0]["description"]
app.on_command("chatlog")
# guild lines: green '[Guild]' tag, white '[Safiria] name:', green message; wrapped rows indented
G = [("can you help me in desolich", 62, 377, "g", "g"),                 # header scrolled away
     ("[Guild] [Safiria] relay keeper: <jo bean> what", 52, 393, "g", "g"),
     ("ser", 62, 407, "g", "g"),
     ("[GuildHSafiria] relay keeper: <sam rivers>", 52, 422, "g", "g"),
     ("artix", 61, 434, "g", "g"),
     ("Please slow down. Last action was too soon!", 52, 479, "", "w")]
gm = a.chat_messages(G)
two = a.chat_messages([("[Guild] [Safiria] relay keeper: <MayIa with an E> Donde esta [Guild] [Safiria] "
                        "relay keeper: <tobi> man,", 52, 410, "g", "g"), ("the new naval is sick", 61, 450, "g", "g")])
assert [(m["who"], m["text"]) for m in two] == [("MayIa with an E", "Donde esta"),
                                                ("tobi", "man, the new naval is sick")], two
assert [(m["chan"], m["who"], m["server"], m["via"], m["text"]) for m in gm] == [
    ("guild", "jo bean", "Safiria", "relay keeper", "what ser"),
    ("guild", "sam rivers", "Safiria", "relay keeper", "artix")], gm
same = a.chat_messages([("[Guild] Bob: hi all", 52, 400, "g", "g"), ("[Guild] [Yorumi] Amy: <3 ty", 52, 420, "g", "g"),
                        ("Prav: <b> hi", 52, 440, "w", "b")])
assert [(m["who"], m["server"], m["via"], m["text"]) for m in same] == [
    ("Bob", "", "", "hi all"), ("Amy", "Yorumi", "", "<3 ty"), ("Prav", "", "", "<b> hi")], same   # no tag = your server
assert app.chat_line(gm[0]) == "\U0001F7E2 **jo bean** *([Safiria] via relay keeper)*: what ser"
assert app.chat_line(same[0]) == "\U0001F7E2 **Bob**: hi all"
# '!aqw g' types '/g <text>' then '/say'
app.settings["bot_owner"] = "555"
typed = []
chan = ["guild"]


def fake_type(text, keep_end=False):
    typed.append(text + (" " if keep_end else ""))
    if text.startswith("/g "):
        chan[0] = "guild"
    elif text == "/say" and keep_end:
        chan[0] = "zone"            # '/say ' with the space switches back


a.type_in_chat = fake_type
a.chat_channel = lambda frame=None: chan[0]
real_sleep = a.time.sleep
a.time.sleep = lambda x: None
app.last_typed = -10
body, _ = ask("!aqw g anyone for ultra?")
assert typed == ["/g anyone for ultra?", "/say "] and "Sent to guild" in body["embeds"][0]["title"], typed
assert chan[0] == "zone"
# stuck on guild (e.g. switched in game): '!aqw say' switches back before typing
typed.clear(); chan[0] = "guild"
ask("!aqw say banterr party")
assert typed == ["/say ", "banterr party"], typed
typed.clear()
ask("!aqw say hi again")                                       # already normal: no switch
assert typed == ["hi again"], typed
# the switch never takes: told, and the message isn't sent to guild
typed.clear(); chan[0] = "guild"
a.type_in_chat = lambda text, keep_end=False: typed.append(text)
body, _ = ask("!aqw say oops")
assert "stayed on guild" in body["embeds"][0]["description"] and "oops" not in typed, typed
a.type_in_chat = lambda text, keep_end=False: None if text.startswith("/g") else "the game is minimized"
assert "switch chat back" in ask("!aqw g hi")[0]["embeds"][0]["description"]
assert ask("!aqw g hi", "666", "stranger") is None
a.time.sleep = real_sleep
app.settings["bot_owner"] = ""
app.on_command("chatmirror off")
assert app.settings["chat_mirror"] == "off"
app.on_command("chatmirror all")
assert a.clean_chat_text("  hi\n there\x07 ") == "hi there" and len(a.clean_chat_text("x" * 400)) == a.CHAT_MAX
pressed = []
real_send = a.send_key
a.send_key = lambda k: pressed.append(k)
import threading, time as _t
a.KEY_LOCK.acquire()
th = threading.Thread(target=app.press, args=("2",)); th.start()
_t.sleep(0.2)
assert pressed == []                                          # waits while a chat line is typed
a.KEY_LOCK.release(); th.join(2)
assert pressed == ["2"]
a.send_key = real_send
app.on_command("discordbot off")
assert app.settings["bot_token"] == "" and app.settings["bot_channel"] == ""
print("FEATURE TESTS PASSED")
