"""Tests for guide orders, cycle/since rules, strict rotation, migration. No keys sent to the game."""
import json
import sys

sys.path.insert(0, sys.argv[1])
out = sys.argv[2]
import auto_skills as a

a.PROFILES_FILE = a.Path(out) / "logic_profiles.json"


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


# --- rule parsing
assert a.parse_rule("cycle8") == ("cycle", 8)
assert a.parse_rule("since4>15") == ("since", "4", ">", 15.0)
assert a.parse_rule("since:2<3s") == ("since", "2", "<", 3.0)
for bad in ("cycle", "since4=3", "sincex>3"):
    try:
        a.parse_rule(bad)
        raise AssertionError(bad)
    except ValueError:
        pass

# --- cycle rule: VDK 5 only after 7 other skill presses (key 1 doesn't count)
clock = Clock()
sent = []
profiles = a.default_profiles()
e = a.Engine(profiles, "VDK", send=sent.append, clock=clock)
all_ready = {"ready": {k: True for k in "123456"}}
for _ in range(30):
    e.step(all_ready)
    clock.t += 1.1
fives = [i for i, k in enumerate(sent) if k == "5"]
skills_between = [sum(1 for k in sent[x + 1:y] if k != "1") for x, y in zip(fives, fives[1:])]
print("VDK presses:", " ".join(sent))
assert sent[0] == "5" and all(n >= 7 for n in skills_between), skills_between

# --- since rule: AP 5 only 15s+ after 4
clock.t = 5000.0
sent.clear()
e = a.Engine(profiles, "AP", send=sent.append, clock=clock)
times = {}
for _ in range(40):
    before = len(sent)
    e.step(None)  # listed cooldowns (4 = 25s) instead of fake always-ready icons
    if len(sent) > before:
        times.setdefault(sent[-1], []).append(clock.t)
    clock.t += 1.0
print("AP first presses:", " ".join(sent[:12]))
assert sent[0] == "4"
first5 = times["5"][0]
assert first5 - times["4"][0] >= 15 - 1e-9, (times["4"], times["5"])

# --- strict rotation: DOT 3 2 3 5 4 1 keeps order; waits for 3 instead of jumping
clock.t = 9000.0
sent.clear()
e = a.Engine(profiles, "DOT", send=sent.append, clock=clock)
ready = {k: True for k in "123456"}
e.step({"ready": dict(ready)})            # 3
clock.t += 0.6
e.step({"ready": dict(ready)})            # 2
clock.t += 0.6
r = dict(ready, **{"3": False})           # 3 still on cooldown -> wait, don't press 5
w = e.step({"ready": r})
assert sent == ["3", "2"] and w <= 0.1, (sent, w)
clock.t += 0.8
e.step({"ready": dict(ready)})            # now 3
assert sent == ["3", "2", "3"], sent
# key that never comes ready is skipped after the patience time
clock.t += 1.1
r = dict(ready, **{"5": False})
e.step({"ready": r})
clock.t += 3.0
e.step({"ready": r})
assert sent[-1] == "4", sent
print("DOT presses:", " ".join(sent))

# --- VHL guide order
assert profiles["VHL"]["rotation"] == ["4", "5", "3", "2", "1"]
assert profiles["VHL"]["rules"] == {"2": ["hp>30"]}
for name in ("SOS", "AI", "SHAMAN", "DOT", "KE-DEF", "CAV-DEF", "DOT-AOE", "DOT-SURV"):
    assert name in profiles, name
assert a.match_class("Dragon of Time, Rank 10") == "DOT"
assert a.match_class("Sovereign of Storms, Rank 10") == "SOS"
assert a.match_class("Void Highlord, Rank 10") == "VHL"

# --- migration of an old saved profile (no "rules" key, old order) keeps the recording + mode
saved = {"VHL": {"mode": "recorded", "rotation": ["2", "3", "5", "4", "1"], "gap": 1.0, "cooldowns": {},
                 "recorded": [["2", 1.0], ["3", 1.0]], "speed": 1.0},
         "LR": {"mode": "priority", "rotation": ["2", "3", "4", "5", "1"], "gap": 1.0, "cooldowns": {},
                "recorded": [], "speed": 1.0}}
a.PROFILES_FILE.write_text(json.dumps(saved), encoding="utf-8")
loaded = a.load_profiles()
assert loaded["VHL"]["rotation"] == ["4", "5", "3", "2", "1"], loaded["VHL"]["rotation"]
assert loaded["VHL"]["mode"] == "recorded" and len(loaded["VHL"]["recorded"]) == 2
assert loaded["LR"]["rotation"] == ["2", "3", "4", "5", "1"]  # user's own order is left alone
print("LOGIC TESTS PASSED")
