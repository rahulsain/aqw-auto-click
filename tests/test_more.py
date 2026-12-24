"""Decline-SKIP broom, drop box value, chat pings + learning your name, whisper / reply from Discord,
shot / resume aliases, where <item>, the daily reset reminder and the weekly report.
Offline: fake wiki, fake drop box, fake typing - nothing reaches the game or Discord."""
import calendar
import os
import sys
import time

sys.path.insert(0, sys.argv[1])
out = sys.argv[2]
os.environ["AQW_HELPER_OFFLINE"] = "1"
import auto_skills as a

P = a.Path(out)
a.HERE = P
a.PROFILES_FILE = P / "mo_profiles.json"
a.SETTINGS_FILE = P / "mo_settings.json"
a.LOG_DIR = P / "mo_logs"
for f in ("mo_profiles.json", "mo_settings.json", "items.json", "wiki_cache.json", "discord_reacts.json"):
    (P / f).unlink(missing_ok=True)
a.LOG_DIR.mkdir(exist_ok=True)
for f in a.LOG_DIR.glob("*"):
    f.unlink()
os.environ.pop(a.CHILD_ENV, None)

# ---------- 1) server clock (US Eastern, summer time) ----------
utc = lambda *t: calendar.timegm(t + (0,) * (6 - len(t)))   # noqa: E731
assert a.us_eastern_offset(utc(2026, 12, 24, 12)) == -5
assert a.us_eastern_offset(utc(2026, 7, 1, 12)) == -4
assert a.us_eastern_offset(utc(2026, 3, 8, 6, 59)) == -5 and a.us_eastern_offset(utc(2026, 3, 8, 7, 0)) == -4
assert a.us_eastern_offset(utc(2026, 11, 1, 5, 59)) == -4 and a.us_eastern_offset(utc(2026, 11, 1, 6, 0)) == -5
day, left = a.server_clock(utc(2026, 12, 24, 6, 26))          # 11:56 in India = 1:26 AM on the server
assert day == "2026-12-24" and abs(left - (22 * 3600 + 34 * 60)) < 1, (day, left)
day, left = a.server_clock(utc(2026, 12, 25, 4, 50))          # 23:50 server time on the 24th
assert day == "2026-12-24" and abs(left - 600) < 1, (day, left)

# ---------- 2) whisper parsing ----------
assert a.parse_whisper("Bob hi there") == ("Bob", "hi there")
assert a.parse_whisper("super space alot > hi you") == ("super space alot", "hi you")
assert a.parse_whisper('"super space" hello') == ("super space", "hello")
assert a.parse_whisper("bad<name> hi")[0] == ""
assert a.whisper_line("Bob", "hi") == "/w Bob hi"
assert a.whisper_line("super space alot", "hi") == "super space alot> hi"

# ---------- 3) logs for the week report and where ----------
NOW = time.mktime((2026, 12, 27, 21, 0, 0, 0, 0, -1))         # a Sunday evening


def log(name, day_back, rows):
    t0 = NOW - day_back * 86400
    with (a.LOG_DIR / name).open("w", encoding="utf-8") as f:
        f.write("time,seconds,event,class,detail\n")
        for sec, ev, cls, detail in rows:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t0 + sec))},{sec},{ev},{cls},{detail}\n")


log("session_a.csv", 1, [(0, "start", "LR", ""), (1, "map", "LR", "battleontown"), (10, "kill", "LR", ""),
                         (20, "drop", "LR", "Brutal Battle Blades +1 (drop box x1)"), (30, "kill", "LR", ""),
                         (40, "aoe", "LR", "+8"), (1800, "drop", "LR", "Brutal Battle Blades +2 (drop box x3)"),
                         (3600, "pause", "LR", "")])
log("session_b.csv", 3, [(0, "start", "VHL", ""), (1, "map", "VHL", "battleontown"), (5, "kill", "VHL", ""),
                         (900, "drop", "VHL", "Hollow Soul +2 (drop box x2)"), (1800, "death", "VHL", ""),
                         (1800, "pause", "VHL", "")])
log("session_c.csv", 9, [(0, "start", "LR", ""), (1, "map", "LR", "battleontown"), (5, "kill", "LR", ""),
                         (900, "pause", "LR", "")])
lines = a.week_report(a.LOG_DIR, NOW, ["Hollow Soul"])
text = "\n".join(lines)
assert lines[0].startswith("\u23F1 **1:30:00** played") and "**11 kills**" in lines[0] and "\U0001F480 1" in lines[0], lines
assert "2 days \u00b7 2 sessions" in text and "vs last week: time +500%" in text, text
assert "Busiest day:" in text and "battleontown \u00b7 LR \u00b7 **10/h**" in text, text
assert "Brutal Battle Blades **\u00d73**" in text and "Hollow Soul: +2" in text, text
assert a.week_report(a.LOG_DIR, NOW + 30 * 86400) == []
rows = a.item_class_rows(a.LOG_DIR, "Brutal Battle Blades", 5)
assert rows and rows[0]["class"] == "LR" and rows[0]["qty"] == 3 and abs(rows[0]["per_hour"] - 3.0) < 0.01, rows

# ---------- 4) the app ----------
app = a.App("LR")
app.settings["sound"] = False
posts, said, typed = [], [], []
app.post = lambda body, png=None, done=None, reply_to=None: posts.append(body)
app.can_post = lambda: True
app.say = lambda m: said.append(m)
a.type_in_chat = lambda text, keep_end=False: typed.append(text)
app.zone_chat = lambda force=False: None
app.last_typed = -100.0


class FakeWiki:
    PAGES = {"brutal battle blades": {"title": "Brutal Battle Blades", "type": "Sword", "sell_gold": 250,
                                      "sell_ac": False, "slug": "brutal-battle-blades",
                                      "dropped_by": ["Frogzard", "Sneevil"], "locations": ["Battleon"], "rewards": []},
             "frigid flame sword": {"title": "Frigid Flame Sword", "sell_gold": None, "sell_ac": True},
             "clue": {"title": "Battleon Banners Clue", "sell_gold": 0, "sell_ac": False}}

    def __init__(self):
        self.asked = []
        self.pages, self.errors, self.names, self.trees, self.advised = {}, 0, {}, {}, {}

    def cached(self, name):
        return self.PAGES.get(name.lower())

    def lookup(self, name, kind=""):
        self.asked.append(name)

    def resolve(self, name, kind=""):
        return self.PAGES.get(name.lower())

    def save(self):
        pass


app.wiki = FakeWiki()
app.wiki_on = lambda: True
advice = {"Brutal Battle Blades": "skip", "Battleon Banners Clue": "skip", "Hollow Soul": "keep"}
app.short_advice = lambda n: advice.get(n, "")
BOX = [("Brutal Battle Blades", 3), ("Frigid Flame Sword", 1), ("Hollow Soul", 2), ("Battleon Banners Clue", 5)]
v = app.box_value(BOX)
# a sword stacks to 1: 'x3' in the drop box still sells as one
assert v["gold"] == 250 and v["ac"] == 1 and v["unknown"] == 2 and v["top"][0] == (250, "Brutal Battle Blades", 3), v
assert a.wiki_max_stack({"stack": 10}) == 10 and a.wiki_max_stack({"tags": ["drop", "misc"]}) is None
assert a.wiki_max_stack({"tags": ["dagger", "sword"], "type": ""}) == 1 and a.wiki_max_stack({"type": "Helm"}) == 1
assert "Hollow Soul" in app.wiki.asked and "Battleon Banners Clue" in app.wiki.asked
vl = app.value_lines(BOX, full=True)
assert vl[0] == "\U0001F4B0 Sells for about **250 gold** (1 AC item \u00b7 2 not looked up)", vl
assert "\u2022 Brutal Battle Blades x3: 250 gold (only 1 fits)" in vl, vl

# decline skip: only SKIP items, never a wanted one
app.settings["wanted"] = ["Battleon Banners Clue"]
assert app.skip_names(BOX) == ["Brutal Battle Blades"]
app.settings["wanted"] = []
assert app.skip_names(BOX) == ["Brutal Battle Blades", "Battleon Banners Clue"]
clicked = []
app.drop_rows_now = lambda: [(n, q, (0, 0, 0, 0)) for n, q in BOX]
app.drop_action = lambda action, targets, limit=40: (clicked.append((action, targets)) or
                                                    ([(t, dict(BOX)[t]) for t in targets], None))
title, ls = app.drop_command("decline", ["skip"])
assert title == "Declined 2 SKIP items" and clicked[-1] == ("decline", ["Brutal Battle Blades", "Battleon Banners Clue"])
assert ls == ["\u274C Brutal Battle Blades x3", "\u274C Battleon Banners Clue x5"], ls
advice.clear()
assert app.drop_command("decline", ["skip"])[1] == ["No item in the drop box is marked SKIP by the wiki."]
advice.update({"Brutal Battle Blades": "skip", "Battleon Banners Clue": "skip", "Hollow Soul": "keep"})

# the broom reaction on the 'all' message
edits = []
app.bot_edit = lambda api, mid, text: edits.append((mid, text))
app.react_msgs = {"i1": {"kind": "item", "name": "Brutal Battle Blades", "qty": 3, "t": 0, "seen": {}},
                  "i2": {"kind": "item", "name": "Hollow Soul", "qty": 2, "t": 0, "seen": {}},
                  "all": {"kind": "all", "t": 0, "seen": {}, "confirm": 0.0, "skip": ["Brutal Battle Blades"]}}
app.on_reaction(None, "all", app.react_msgs["all"], app.REACT_SKIP)
assert clicked[-1] == ("decline", ["Brutal Battle Blades"])
assert edits[0] == ("all", "\U0001F9F9 Declined 1 SKIP item: Brutal Battle Blades \u00d73"), edits
assert edits[1][0] == "i1" and "declined (SKIP)" in edits[1][1] and app.react_msgs["i1"].get("done_at")
assert not app.react_msgs["i2"].get("done_at") and app.react_msgs["all"]["skip"] == []
n_click = len(clicked)
app.on_reaction(None, "all", app.react_msgs["all"], app.REACT_SKIP)   # already done: nothing again
assert len(clicked) == n_click

# where
wl = app.where_lines("Brutal Battle Blades")
assert wl[0] == "**Brutal Battle Blades** \u00b7 Sword" and "**Dropped by:** Frogzard, Sneevil" in wl, wl
assert "**Locations:** Battleon" in wl and "https://aqwwiki.wikidot.com/brutal-battle-blades" in wl, wl
assert any("battleontown \u00b7 LR: 3 in 1:14:58 = **2/h**" in x for x in wl), wl

# ---------- 5) Discord commands: whisper, reply, aliases, owner lock ----------
app.settings["bot_owner"] = "42"
ME = {"id": "42", "username": "me"}
body, _ = app.bot_reply("!aqw w Bob are you there?", ME)
assert typed[-1] == "/w Bob are you there?" and "Whisper sent" in body["embeds"][0]["title"], (typed, body)
app.bot_reply("!aqw tell super space alot > hi", ME)
assert typed[-1] == "super space alot> hi", typed
app.bot_reply("!aqw r on my way", ME)
assert typed[-1] == "/r on my way"
n = len(typed)
body, _ = app.bot_reply("!aqw w Bob", ME)
assert len(typed) == n and "Use `!aqw w" in body["embeds"][0]["description"]
assert app.bot_reply("!aqw w Bob hi", {"id": "7"}) is None          # not the owner: ignored
app.settings["bot_owner"] = ""
body, _ = app.bot_reply("!aqw w Bob hi", {"id": "7"})
assert "Owner only" in body["embeds"][0]["title"] and len(typed) == n
app.settings["bot_owner"] = "42"
app.running = False
cmds = []
app.commands.put = cmds.append
app.bot_reply("!aqw resume", ME)
assert cmds == ["start Discord"], cmds
app.screen_png = lambda: None
body, png = app.bot_reply("!aqw shot", ME)
assert "Game screen" in body["embeds"][0]["title"]
body, _ = app.bot_reply("!aqw value", ME)
assert "250 gold" in body["embeds"][0]["description"], body
body, _ = app.bot_reply("!aqw where Brutal Battle Blades", ME)
assert "Frogzard" in body["embeds"][0]["description"]
help_text = app.bot_reply("!aqw help", ME)[0]["embeds"][0]["description"]
for word in ("!aqw w <name>", "!aqw watch add", "!aqw where", "!aqw decline skip", "!aqw week", "!aqw shot"):
    assert word in help_text, word

# ---------- 6) chat pings + learning your name ----------
app.settings["chat_mirror"] = "guild"
app.settings["discord_ping"] = "user:123456789012345678"
assert app.watch_command(["add", "desolich"])[1] == "**Words:** desolich"
app.watch_command(["add", "Desolich"])
assert app.settings["chat_watch"] == ["desolich"]
app.bot_reply("!aqw say anyone for desolich?", ME)                  # typed from Discord ...
assert typed[-1] == "anyone for desolich?"
app.chat_mirror.new([{"chan": "zone", "who": "x", "text": "prime", "server": "", "via": ""}], 0.0)   # first look
posts.clear()
app.chat_sent_at = -100.0
for t in (10.0, 11.0):                                              # a line counts once read the same twice
    app.check_chat([{"chan": "zone", "who": "Nova7", "text": "anyone for desolich?", "server": "", "via": ""}], now=t)
assert app.settings["my_name"] == "Nova7" and any("Nova7" in m for m in said), said      # ... and shows up in chat
assert not posts                                                   # your own line: no ping, zone isn't mirrored
for t in (20.0, 21.0):
    app.check_chat([{"chan": "zone", "who": "Nova7", "text": "anyone for desolich?", "server": "", "via": ""},
                    {"chan": "zone", "who": "Omnik knight", "text": "nova7 come to desolich-1", "server": "", "via": ""},
                    {"chan": "zone", "who": "Cephalus", "text": "cya man", "server": "", "via": ""}], now=t)
assert len(posts) == 1, posts
desc = posts[0]["embeds"][0]["description"]
assert desc == "\U0001F514 \U0001F535 **Omnik knight**: nova7 come to desolich-1", desc   # only the hit (zone is off)
assert posts[0]["content"] == "<@123456789012345678>" and "Whisper: !aqw w" in posts[0]["embeds"][0]["footer"]["text"], posts[0]
assert app.chat_hit({"who": "a", "text": "undesolichable"}) == ""                       # whole words only
app.watch_command(["off"])
app.settings["my_name"] = ""
assert app.chat_hit({"who": "a", "text": "desolich nova7"}) == ""
# the name is also read from the game's top left (twice the same), only while none is set
names = iter(["NOVA SEVEN", "NOVA SEVEN"])
real_read_name = a.read_name_text
a.read_name_text = lambda frame=None: next(names, None)
app.name_try = ""
app.check_name()
assert app.settings["my_name"] == ""                    # one read is not enough
app.check_name()
assert app.settings["my_name"] == "NOVA SEVEN"
a.read_name_text = lambda frame=None: "SOMEONE ELSE"
app.check_name()
assert app.settings["my_name"] == "NOVA SEVEN"          # never replaced once known
# '_' in a name reads as a space in chat: both count as the name
app.settings["my_name"] = "nova_seven"
assert app.chat_hit({"who": "Amy", "text": "hey Nova Seven come here"}) == "nova_seven"
assert app.chat_hit({"who": "nova seven", "text": "nova_seven here"}) == ""     # your own line
a.read_name_text = real_read_name
app.settings["my_name"] = ""

# ---------- 7) daily reset reminder + weekly report ----------
posts.clear()
app.settings["reset_reminder"] = 15
app.check_schedule(utc(2026, 12, 24, 12))                           # 7 AM server time: nothing
assert not posts
app.check_schedule(utc(2026, 12, 25, 4, 50))                        # 10 min before midnight server time
assert len(posts) == 1 and "reset in **10 min**" in posts[0]["embeds"][0]["description"], posts
app.check_schedule(utc(2026, 12, 25, 4, 55))                        # once per server day
assert len(posts) == 1
app.settings["reset_reminder"] = 0
app.settings["weekly_sent"] = ""
app.check_schedule(NOW)                                             # Sunday 21:00 local: the weekly report
assert len(posts) == 2 and posts[1]["embeds"][0]["title"].endswith("Your week in AQW"), posts
assert "**1:30:00** played" in posts[1]["embeds"][0]["description"]
app.check_schedule(NOW + 3600)
assert len(posts) == 2                                              # once per week
app.settings["weekly_sent"] = ""
app.check_schedule(NOW - 3 * 86400)                                 # a Thursday: nothing
assert len(posts) == 2
app.settings["weekly_report"] = False
app.check_schedule(NOW)
assert len(posts) == 2
body, _ = app.bot_reply("!aqw week", ME)
assert body["embeds"][0]["title"].endswith("Your week in AQW")

# ---------- 8) room from the label at the bottom right ----------
assert a.room_label_text("16 player(s) in battleontown-l") == ("battleontown", "battleontown-1", 16)
assert a.room_label_text("1 player(s) in ultradage-12O9") == ("ultradage", "ultradage-1209", 1)
assert a.room_label_text("3 players in Yulgar-2") == ("yulgar", "yulgar-2", 3)
assert a.room_label_text("Battleon Banners Clue x 22") is None
events = []
app.log.event = lambda ev, cls, detail="": events.append((ev, detail))
app.current_map, app.room_full, app.room_seen = "", "", None
said.clear()



def look(room):
    app.update_room(room)


look(("battleontown", "battleontown-1", 16))
assert app.current_map == "" and not events                 # one read is not enough (could be a misread)
look(("battleontown", "battleontown-1", 17))
assert app.current_map == "battleontown" and app.room_full == "battleontown-1" and app.room_players == 17
assert events == [("map", "battleontown")] and not said     # the first room is quiet
look(("battleontown", "battleontown-5", 9))
look(("battleontown", "battleontown-5", 9))                 # another instance: same farm, nothing logged
assert app.room_full == "battleontown-5" and events == [("map", "battleontown")] and said == ["Room: battleontown-5"]
app.settings["map_profiles"] = {"ultradage": "VHL"}
cmds.clear()
look(("ultradage", "ultradage-1209", 2))
look(("ultradage", "ultradage-1209", 2))
assert events[-1] == ("map", "ultradage") and cmds == ["class VHL"], (events, cmds)
assert "room ultradage-1209 (2 players)" in app.status_lines("zone")[0], app.status_lines("zone")[0]

# ---------- 9) ban-risk notice: nothing starts until it's accepted ----------
shown = []
assert a.ask_risk_terminal(read=lambda _p: "i agree", write=shown.append) is True
assert "PERMANENTLY BANNED" in shown[0] and "I AGREE" in shown[1]
assert a.ask_risk_terminal(read=lambda _p: "yes", write=shown.append) is False
assert a.ask_risk_terminal(read=lambda _p: (_ for _ in ()).throw(EOFError()), write=shown.append) is False
st = a.load_settings()
st["risk_accepted"] = ""
assert a.require_agreement(st, True, window=lambda: False, terminal=lambda: True) is False   # window said no
assert not st["risk_accepted"]
assert a.require_agreement(st, True, window=lambda: None, terminal=lambda: True) is True     # no window: terminal
assert st["risk_accepted"].endswith(f"(v{a.APP_VERSION})") and a.load_settings()["risk_accepted"]
assert a.require_agreement(st, True, window=lambda: 1 / 0, terminal=lambda: 1 / 0) is True   # asked only once
assert a.child_command()[-1] != "" and a.FROZEN is False

# ---------- 10) every start / pause says where it came from ----------
said.clear()
app.running = False
app.on_command("start Discord")
assert said[-1] == "RUNNING - from Discord", said
app.on_command("toggle control window")
assert said[-1] == "PAUSED - from control window", said
app.on_hotkey("toggle")
assert said[-1] == "RUNNING - F8 key", said
app.on_command("pause")
assert said[-1] == "PAUSED", said

print("MORE FEATURE TESTS PASSED")
