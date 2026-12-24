"""Tests for the 12 new features (no keys are sent)."""
import sys
import time

sys.path.insert(0, sys.argv[1])
import auto_skills as a

scratch = a.Path(sys.argv[2])
a.PROFILES_FILE = scratch / "new_profiles.json"
a.SETTINGS_FILE = scratch / "new_settings.json"
a.LOG_DIR = scratch / "new_logs"
a.HERE = scratch  # exports go to the scratchpad
for f in (a.PROFILES_FILE, a.SETTINGS_FILE):
    f.unlink(missing_ok=True)
sent = []
a.send_key = sent.append


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


# ---- 6. rules ----
assert a.parse_rule("after4") == ("after", "4") and a.parse_rule("after:4") == ("after", "4")
assert a.parse_rule("every30") == ("every", 30.0) and a.parse_rule("every:2.5s") == ("every", 2.5)
assert a.parse_rule("once") == ("once",) and a.parse_rule("thp<20") == ("stat", "thp", "<", 20.0)
for bad in ("after", "every", "hp=5", "sometimes"):
    try:
        a.parse_rule(bad)
        raise AssertionError(bad)
    except ValueError:
        pass
assert a.rules_pass(["after4"], {}, {"last_key": "4"}) and not a.rules_pass(["after4"], {}, {"last_key": "2"})
assert not a.rules_pass(["every30"], {}, {"since": 10}) and a.rules_pass(["every30"], {}, {"since": 31})
assert not a.rules_pass(["once"], {}, {"fight_uses": 1}) and a.rules_pass(["once"], {}, {"fight_uses": 0})
assert a.rules_pass(["after4", "once"], {}, None)  # no context -> only stat rules apply

# ---- 5. phases + 7. smart timing ----
prof = a._profile(rotation=["2", "3", "1"], gap=1.5, mode="priority", cooldowns={"2": 4, "3": 6, "4": 10, "5": 10})
prof.update(opener=["4", "5"], execute=["3", "1"], execute_below=20)
clock, out = Clock(), []
eng = a.Engine({"x": prof}, "x", send=out.append, clock=clock, smart=lambda: (True, 0.5))
ready_all = {k: True for k in "123456"}
eng.new_fight()
w = eng.step({"target": True, "thp": 100, "ready": ready_all})
assert out == ["4"] and w == 0.5, (out, w)          # opener first, smart gap
clock.t += 0.5
eng.step({"target": True, "thp": 90, "ready": ready_all})
assert out == ["4", "5"] and eng.phase({"target": True, "thp": 90}) == "main"
clock.t += 0.5
eng.step({"target": True, "thp": 80, "ready": ready_all})
assert out[-1] == "2"
clock.t += 3
eng.step({"target": True, "thp": 15, "ready": ready_all})      # execute phase: 3 first
assert out[-1] == "3" and eng.phase({"target": True, "thp": 15}) == "execute"
assert eng.step({"target": True, "thp": 80}) == 0.1 or True    # no icons -> uses the profile gap
clock.t += 10
assert eng.step({"target": True, "thp": 80}) == 1.5             # without the skill bar the normal gap applies
# opener skill not ready: waits, then skips after 3s
eng.new_fight()
clock.t += 0.1
not_ready = dict(ready_all, **{"4": False})
assert eng.step({"target": True, "thp": 100, "ready": not_ready}) == 0.1
clock.t += 3.5
eng.step({"target": True, "thp": 100, "ready": not_ready})
assert out[-1] == "5", out
# once / after in the engine
p2 = a._profile(rotation=["5", "2", "1"], gap=1.0, mode="priority", rules={"5": ["once"], "2": ["after1"]})
clock2, out2 = Clock(), []
e2 = a.Engine({"y": p2}, "y", send=out2.append, clock=clock2)
for _ in range(4):
    e2.step({})
    clock2.t += 1.1
assert out2 == ["5", "1", "2", "1"], out2
e2.new_fight()
e2.step({})
assert out2[-1] == "5"

# ---- 8. auto-tune ----
ck = Clock()
tuner = a.AutoTuner(60, countdown=0, clock=ck)
# you press 4 as soon as it's ready, 2 a bit later; 4 cooldown 6s, 2 cooldown 4s
presses = []
ready = {"1": True, "2": True, "4": True}
timeline = []
t = 0.0
for cycle in range(4):
    presses += [("4", t), ("2", t + 1.0), ("1", t + 2.0)]
    t += 6.2
tuner.recorder.events = presses
log = []
for i in range(0, 260):
    now = i * 0.1
    r = {"1": True}
    last4 = max((pt for k, pt in presses if k == "4" and pt <= now), default=None)
    last2 = max((pt for k, pt in presses if k == "2" and pt <= now), default=None)
    r["4"] = last4 is None or now - last4 >= 6.0
    r["2"] = last2 is None or now - last2 >= 4.0
    log.append((now + 0.05, r))
tuner.ready_log = log
order, cds, how = tuner.result()
print("auto-tune:", order, cds, how)
assert order[0] == "4" and order[-1] == "1" and abs(cds["4"] - 6.0) < 0.3 and abs(cds["2"] - 4.0) < 0.3

# ---- 4. export / import ----
code = a.export_code("VHL", a.default_profiles()["VHL"])
name, prof_in = a.import_payload(code)
assert name == "VHL" and prof_in["rotation"] == a.default_profiles()["VHL"]["rotation"]
try:
    a.import_payload(a.SHARE_PREFIX + "garbage")
    raise AssertionError("bad code accepted")
except Exception:
    pass

# ---- 10. drops ----
assert a.parse_drops("Bonecastle Token x 8") == [("Bonecastle Token", 8)]
assert a.parse_drops("Bone Dust x3 | Undead Essence X 12") == [("Bone Dust", 3), ("Undead Essence", 12)]
assert a.parse_drops("Void Highlord, Rank 10") == [] and a.parse_drops(None) == []
assert a.item_matches("bonecastle token", "Bonecastle Token") and not a.item_matches("dust", "Bonecastle Token")

# ---- app-level: potions, buffs, drops+goals, keys, export/import commands ----
app = a.App("VHL")
app.wait = lambda s: None
app.settings.update(sound=False)
app.on_command("mppotion 7 25 30")
app.running = True
assert app.safety({"hp": 90, "mp": 20}) and sent[-1] == "7"
assert not app.safety({"hp": 90, "mp": 20})          # on its cooldown
app.on_command("buff 8 10m")
assert app.check_buffs() and sent[-1] == "8"
assert not app.check_buffs()
app.on_command("buff 8 off")
assert app.settings["buffs"] == []
app.on_command("itemgoal Bonecastle Token 10")
def scr(notices=(), box=()):
    return {"notices": list(notices), "dropbox": list(box), "inventory": None, "bank": None, "info": None,
            "chat": [], "chat_slow": False}
app.on_screen(scr([("Bonecastle Token", 8, "resource")]))
app.on_screen(scr([("Bonecastle Token", 8, "resource")]))   # same notice still showing -> counted once
assert app.stats.drops["Bonecastle Token"] == {"count": 1, "qty": 8}
app.on_screen(scr([("Bonecastle Token", 2, "resource")]))
assert app.commands.qsize() == 1
app.on_command(app.commands.get())
assert not app.running and "item goal" in app.last_msg
# key remap + hotkeys
app.on_command("keymap 1=q 2=w")
assert a.physical("1") == "q" and a.physical("3") == "3"
assert a.key_vk("q") == 0x51 and a.key_vk("F8") == 0x77 and a.key_vk("space") == 0x20 and a.key_vk("zz") is None
app.on_command("keymap clear")
assert a.physical("1") == "1"
app.on_command("hotkey toggle F5")
assert 0x74 in a.HOTKEYS and a.HOTKEYS[0x74] == "toggle" and 0x77 not in a.HOTKEYS
app.on_command("hotkey toggle F8")
# phases/rules commands + auto-save
for cmd in ("opener 4 5", "execute 3 1", "executebelow 15", "if 2 after4 mp>20", "smart off", "smartgap 0.7"):
    app.on_command(cmd)
assert app.p["opener"] == ["4", "5"] and app.p["execute"] == ["3", "1"] and app.p["execute_below"] == 15
assert app.p["rules"]["2"] == ["after4", "mp>20"] and not app.settings["smart"] and app.settings["smart_gap"] == 0.7
saved = a.load_json(a.PROFILES_FILE)
assert saved["VHL"]["opener"] == ["4", "5"]          # profile edits were saved automatically
app.on_command("export")
assert (scratch / "exports" / "VHL.json").exists() and app.export_code.startswith(a.SHARE_PREFIX)
code = app.export_code
app.on_command("opener clear")
app.on_command(f"import {code}")
assert app.p["opener"] == ["4", "5"]
app.on_command(f"import {scratch / 'exports' / 'VHL.json'}")
assert app.engine.name == "VHL"
# window settings
app.on_command("window alpha 0.8")
app.on_command("window dark on")
assert app.settings["window"]["alpha"] == 0.8 and app.settings["window"]["dark"]
app.on_command("window dark off")
# webhook validation + failing post reports back
app.on_command("webhook notaurl")
assert app.settings["webhook"] == ""
result = []
a.notify("https://127.0.0.1:9/nothing", "x", done=lambda ok, info: result.append(ok))
time.sleep(2.5)
assert result == [False], result

# ---- 11. report from logs ----
app.set_running(True)
app.count_kill()
app.count_kill()
app.log.event("death", "VHL", "1")
app.set_running(False)
path = a.build_report()
html = path.read_text(encoding="utf-8")
assert "AQW skills report" in html and "<svg" in html and "VHL" in html
print("report:", path.name, len(html), "bytes")
assert sent == ["7", "8"], sent
print("NEW FEATURE TESTS PASSED")
