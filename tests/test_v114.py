"""v1.1.4: skill info boxes (hover a skill icon -> the game's white box bottom right) are found, read and
parsed; what each skill does decides the order, the rules (heal / mana only when low, enough mana, HP cost
only while HP allows) and the real cooldowns; a made setup does this by itself; an order you changed is
kept. Offline: no keys, no clicks, the mouse never moves, no Discord."""
import json
import os
import shutil
import sys

sys.path.insert(0, sys.argv[1])
out = sys.argv[2]
os.environ["AQW_HELPER_OFFLINE"] = "1"
import auto_skills as a

P = a.Path(out)
a.HERE = P
a.PROFILES_FILE = P / "v114_profiles.json"
a.SETTINGS_FILE = P / "v114_settings.json"
a.LOG_DIR = P / "v114_logs"
for f in ("v114_profiles.json", "v114_settings.json", "v114_profiles.json.bak", "v114_settings.json.bak",
          "items.json", "digit_glyphs.json"):
    (P / f).unlink(missing_ok=True)
shutil.rmtree(a.LOG_DIR, ignore_errors=True)
a.LOG_DIR.mkdir(exist_ok=True)
os.environ.pop(a.CHILD_ENV, None)
a.OCR_LOG.folder = None
a.send_key = lambda key: None

# What the game's info boxes said for Arachnomancer (read live with the real OCR, Dec 2026)
ARACH = {
    "1": ["Spider Bite", "2 sec cooldown", "Physical", "A short range attack that deals damage", "to 1 target.",
          "Sink your fangs into your opponent,", "siphoning health from opponents", "affected by your Venom Fangs."],
    "2": ["Venom Fangs", "6 mana, 6 sec cooldown", "Physical", "A long range attack that deals damage to",
          "1 target.", "Bite your target with Venom Fangs,", "injecting them with a powerful toxin for 4",
          "seconds. Retreat with the grace of an", "arachnid, increasing your Dodge by 70%", "for 1 second."],
    "3": ["Slingshot Web", "6 mana, 6 sec cooldown", "Physical", "A long range attack that deals damage",
          "to 1 target.", "Constrict your opponent with steel-like", "spider thread coated in poison, causing",
          "damage over time for 10 seconds that", "increases the lower your health is",
          "Retreat with the grace of an arachnid,", "increasing your Dodge by 70% for 1", "second"],
    "4": ["Leaping Arachnid", "15 mana, 6 sec cooldown", "Physical", "A short range attack that deals damage",
          "to 1 target.", "A powerful strike of self-abandon that", "costs 10% of your max HP and tears",
          "away at their armor. Inflict your foe with", "Panic, increasing the DOT they take by",
          "100% for 12 seconds"],
    "5": ["Toxic Adrenaline", "21 mana, 6 sec cooldown", "Physical", "A short range attack that deals damage",
          "to 1 target.", "Toxic adrenaline flows through your", "veins and with your webbing, melting",
          "your body and your opponent's armor.", "Cocoon your foe with your toxic",
          "webbing, costing 20% of your max HP,", "increasing the damage they take by", "100% for 12 seconds"],
    "6": ["Potions", "60 sec cooldown", "A long range status skill that applies to 1", "target.",
          "Equip a potion or scroll from your", "inventory to use it here."],
}

# ---------- 1) parsing an info box ----------
infos = {k: a.parse_skill_tip(v) for k, v in ARACH.items()}
v = infos["2"]
assert (v["name"], v["mana"], v["cd"], v["kind"], v["targets"], v["hp_cost"]) == ("Venom Fangs", 6, 6.0, "Physical", 1, 0)
assert "damage" in v["tags"] and "dot" in v["tags"] and "heal" not in v["tags"]
assert "heal" not in infos["1"]["tags"] and "heal" not in infos["3"]["tags"]     # 'health' is not a heal
assert infos["1"]["mana"] == 0 and infos["1"]["cd"] == 2.0
assert infos["4"]["hp_cost"] == 10 and infos["5"]["hp_cost"] == 20
assert "amp" in infos["4"]["tags"] and "amp" in infos["5"]["tags"]
assert infos["6"]["name"] == "Potions" and infos["6"]["cd"] == 60.0
assert a.parse_skill_tip([]) is None
assert a.parse_skill_tip(["Chaos Lord Alteon x 77", "Shorn Chaos King Crown x 82"]) is None   # not a skill box
assert a.parse_skill_tip(["6 mana, 6 sec cooldown", "Physical"]) is None                    # no name above it
assert a.parse_skill_tip(["Zap", "10 mana, 2.5 sec cooldown"])["cd"] == 2.5
assert a.parse_skill_tip(["Zap", "10 mana, 4 seconds cooldown"])["cd"] == 4.0

# ---------- 2) deciding the order / rules / cooldowns ----------
order, rules, cds, notes = a.plan_skills(infos)
assert order == ["4", "5", "2", "3", "1"], order            # damage boosters first, then damage over time
assert rules == {"4": ["mp>14", "hp>40"], "5": ["mp>20", "hp>50"]}, rules   # mana + HP cost guards
assert cds == {"1": 2.0, "2": 6.0, "3": 6.0, "4": 6.0, "5": 6.0} and notes == []
line = a.skill_tip_line("5", infos["5"], rules["5"])
assert line == "5 Toxic Adrenaline: 21 mana, 6s, costs 20% HP - damage, amp  [mp>20 hp>50]", line

other = {
    "2": a.parse_skill_tip(["Mend", "20 mana, 10 sec cooldown", "Magical",
                            "A status skill that heals you for 30% of your max HP."]),
    "3": a.parse_skill_tip(["Meditate", "0 mana, 15 sec cooldown", "Magical", "Restores 25% of your mana."]),
    "4": a.parse_skill_tip(["Battle Cry", "10 mana, 30 sec cooldown", "Physical",
                            "Shout, increasing your damage by 20% for 10 seconds."]),
    "5": a.parse_skill_tip(["Whirl", "25 mana, 12 sec cooldown", "Physical",
                            "A short range attack that deals damage to 3 targets."]),
    "6": a.parse_skill_tip(["Health Potion", "60 sec cooldown", "Heals 50% of your max HP."]),
}
assert [a.skill_role(other[k]) for k in "2345"] == ["heal", "mana", "buff", "damage"]
assert other["5"]["targets"] == 3
order, rules, cds, notes = a.plan_skills(other)
assert order == ["2", "3", "4", "5", "1"], order
assert rules["2"] == ["hp<70", "mp>19"] and rules["3"] == ["mp<50"] and rules["4"] == ["mp>9"]
assert rules["5"] == ["mp>24"] and "6" not in cds and "1" not in cds
assert notes and "'potion 6 40'" in notes[0]

# ---------- 3) finding the white box on the screen (any window size) ----------
def scene(w, h, box=(740, 300, 957, 476)):
    s, ox, oy = a.stage_transform(w, h)
    data = bytearray(bytes([30, 40, 50, 255]) * (w * h))
    x1, y1, x2, y2 = (int(ox + box[0] * s), int(oy + box[1] * s), int(ox + box[2] * s), int(oy + box[3] * s))
    for y in range(y1, y2):
        text_row = (y - y1) % int(14 * s) in range(int(3 * s), int(9 * s))
        for x in range(x1, x2):
            dark = text_row and (x - x1) % 7 < 3 and x < x2 - int(20 * s)   # lines of 'letters'
            i = (y * w + x) * 4
            data[i:i + 4] = bytes([20, 20, 20, 255]) if dark else bytes([250, 250, 250, 255])
    return a.Frame(w, h, bytes(data))


for w, h in ((960, 550), (1920, 1094), (1280, 730)):
    got = a.find_tip_box(scene(w, h))
    assert got is not None, (w, h)
    assert all(abs(g - e) <= 3 for g, e in zip(got, (740, 300, 957, 476))), (w, h, got)
assert a.find_tip_box(a.Frame(960, 550, bytes([30, 40, 50, 255]) * (960 * 550))) is None   # no box
small = scene(960, 550, box=(900, 300, 957, 476))      # too narrow for an info box (a white glow, ...)
assert a.find_tip_box(small) is None

# the mouse never moves in tests
assert a.hover_skill_tips().startswith("offline")

# ---------- 4) the helper: a made setup decides by itself; your own order is kept ----------
app = a.App("LOO")
said = []
app.say = said.append
app.sound = lambda *_: None
reads = {"tips": ARACH}
a.hover_skill_tips = lambda keys=None: reads["tips"]


def drain():
    while not app.commands.empty():
        app.on_command(app.commands.get())


app.on_command("_classsetup Arachnomancer")
assert app.engine.name == "ARACHNOMANCER"
assert list(app.commands.queue) == ["_skillsauto"]          # skills never read: read them now
drain()
p = app.p
assert p["rotation"] == ["4", "5", "2", "3", "1"] and p["skill_plan"] == p["rotation"] and p["mode"] == "priority"
assert p["rules"] == {"4": ["mp>14", "hp>40"], "5": ["mp>20", "hp>50"]}
assert p["cooldowns"] == {"1": 2.0, "2": 6.0, "3": 6.0, "4": 6.0, "5": 6.0}
assert set(p["skill_info"]) == set("123456") and len(p["skill_info"]["3"]["text"]) <= 300
assert any("Reading your skills" in x for x in said) and any("order 4 5 2 3 1" in x for x in said)
saved = a.load_profiles()["ARACHNOMANCER"]
assert saved["rotation"] == ["4", "5", "2", "3", "1"] and saved["skill_info"]["5"]["hp_cost"] == 20
logs = "".join(f.read_text(encoding="utf-8") for f in a.LOG_DIR.glob("session_*.csv"))
assert "skills_read" in logs and "skills_plan" in logs

# switching away and back: already read, nothing queued
app.on_command("class LOO")
app.on_command("class ARACHNOMANCER")
assert app.commands.empty()

# read again with the order unchanged: decided again (the game's numbers may have changed)
reads["tips"] = dict(ARACH, **{"2": [x.replace("6 sec", "5 sec") for x in ARACH["2"]]})
app.on_command("skills read")
assert app.p["cooldowns"]["2"] == 5.0 and app.p["rotation"] == ["4", "5", "3", "2", "1"]   # longer cooldown first
# you change the order: reading again keeps it, saves the info and suggests; 'skills apply' uses it
app.on_command("rot 2 3 4 5 1")
said.clear()
app.on_command("skills read")
assert app.p["rotation"] == ["2", "3", "4", "5", "1"] and any("'skills apply'" in x for x in said)
app.on_command("skills apply")
assert app.p["rotation"] == ["4", "5", "3", "2", "1"]

# a built-in class keeps its guide order (only shows what the boxes say)
app.on_command("class LOO")
guide = list(app.p["rotation"])
app.on_command("skills read")
assert app.p["rotation"] == guide and app.p["skill_info"] and any("'skills apply'" in x for x in said)

# reading fails: told why, nothing changed
reads["tips"] = "the game window isn't open"
said.clear()
app.on_command("skills read")
assert said[-1] == "Couldn't read the skills: the game window isn't open."
reads["tips"] = {k: ["junk"] for k in "123456"}
app.on_command("skills read")
assert "no skill info box showed up" in said[-1]

# 'skills auto off': a new class gets the starting setup only
app.on_command("skills auto off")
assert app.settings["skills_auto"] is False
app.on_command("_classsetup Necromancer")
assert app.engine.name == "NECROMANCER" and app.commands.empty() and app.p["rotation"] == a.GENERIC_ORDER
app.on_command("skills auto on")

# 'skills' shows what was read
said.clear()
app.on_command("class ARACHNOMANCER")
app.on_command("skills")

# ---------- 5) Discord ----------
owner = {"id": "42", "username": "me"}
app.settings["bot_owner"] = ""
body = json.dumps(app.bot_reply("!aqw skills", owner)[0])
assert "Toxic Adrenaline" in body and "Order:" in body                 # reading it: anyone
assert "Owner only" in json.dumps(app.bot_reply("!aqw skills read", owner)[0])
app.settings["bot_owner"] = "42"
app.commands.queue.clear()
assert "Reading each skill" in json.dumps(app.bot_reply("!aqw skills read", owner)[0])
assert list(app.commands.queue) == ["skills read"]
desc = app.bot_reply("!aqw help", owner)[0]["embeds"][0]["description"]
assert "`!aqw skills`" in desc
for ln in desc.splitlines():
    assert len(ln) <= 70, ln

# ---------- 6) help ----------
assert "skills read" in a.QUICK_START
for ln in a.HELP.splitlines():
    if "skills" in ln:
        assert len(ln) <= 110, ln

print("v114 tests passed")

# ---------- 7) a read that misses slots: they stay in the order, and are read again next time ----------
app2 = a.App("LOO")
app2.say = lambda m: None
app2.sound = lambda *_: None
part = {k: v for k, v in ARACH.items() if k in "456"}
a.hover_skill_tips = lambda keys=None: dict(part, **{"1": None, "2": None, "3": None})
app2.on_command("_classsetup Spiderlord")
while not app2.commands.empty():
    app2.on_command(app2.commands.get())
p2 = app2.p
assert p2["rotation"] == ["4", "5", "3", "2", "1"], p2["rotation"]     # 2 and 3 kept (never dropped)
assert p2["cooldowns"]["3"] == a.GENERIC_CDS["3"] and p2["cooldowns"]["4"] == 6.0, (p2["cooldowns"], app2.engine.name)
assert set(p2["skill_info"]) == {"4", "5", "6"}
app2.skills_tried.clear()
app2.on_command("class LOO")
app2.on_command("class SPIDERLORD")
assert list(app2.commands.queue) == ["_skillsauto"]                    # only partly read: tried again
a.hover_skill_tips = lambda keys=None: dict(ARACH, **{"6": None})
app2.on_command(app2.commands.get())
assert app2.p["rotation"] == ["4", "5", "2", "3", "1"] and set(app2.p["skill_info"]) == set("123456")  # 6 kept
print("v114 partial-read tests passed")
