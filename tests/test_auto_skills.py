import sys

sys.path.insert(0, sys.argv[1])
import auto_skills as a

# Point all files at the scratchpad so the test never touches the real ones
scratch = a.Path(sys.argv[2])
a.PROFILES_FILE = scratch / "test_profiles.json"
a.SETTINGS_FILE = scratch / "test_settings.json"
a.SNAPSHOT_FILE = scratch / "test_snapshot.bmp"
a.LOG_DIR = scratch / "test_logs"
for f in (a.PROFILES_FILE, a.SETTINGS_FILE):
    f.unlink(missing_ok=True)


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def run(profile, steps, state=None):
    clock, sent = Clock(), []
    eng = a.Engine({"x": profile}, "x", send=sent.append, clock=clock)
    for _ in range(steps):
        clock.t += eng.step(state)
    return sent


# --- engine modes ---
assert run(a._profile(), 7) == list("1234512")
assert run(a._profile(gap=1.0, cooldowns={"4": 100}), 9) == list("123451235")
assert run(a._profile(rotation=["3", "1"], gap=1.0, cooldowns={"3": 4}, mode="priority"), 9) == list("311131113")
p = a._profile(mode="recorded")
p["recorded"], p["speed"] = [["2", 1.0], ["4", 3.0]], 2.0
clock, sent = Clock(), []
eng = a.Engine({"x": p}, "x", send=sent.append, clock=clock)
waits = [eng.step() for _ in range(4)]
assert sent == list("2424") and waits == [0.5, 1.5, 0.5, 1.5]

# --- spam merging (the "2 2 2 3 3 3" recordings) ---
mashed = [("2", 0.0), ("2", 0.2), ("2", 0.4), ("3", 1.5), ("3", 1.7), ("3", 1.9),
          ("2", 6.0), ("2", 6.2), ("3", 7.5)]
assert a.merge_spam(mashed) == [("2", 0.0), ("3", 1.5), ("2", 6.0), ("3", 7.5)]
assert a.learned_cooldowns(a.merge_spam(mashed)) == {"2": 6.0, "3": 6.0}
# slow deliberate repeats (> 0.6s apart) are kept
assert a.merge_spam([("1", 0.0), ("1", 2.0)]) == [("1", 0.0), ("1", 2.0)]
old = [["2", 0.2], ["2", 0.2], ["2", 1.1], ["3", 0.2], ["3", 0.2], ["3", 4.1], ["4", 1.0]]
cleaned = a.clean_replay(old)
assert [k for k, _ in cleaned] == ["2", "3", "4"], cleaned
assert cleaned[0][1] == 1.5 and cleaned[1][1] == 4.5, cleaned

# --- HP/MP rules ---
assert a.rules_pass(["mp>50"], {"mp": 60}) and not a.rules_pass(["mp>50"], {"mp": 40})
assert a.rules_pass(["hp<70", "mp>20"], {"hp": 50, "mp": 30})
assert a.rules_pass(["mp>50"], None) and a.rules_pass(["mp>50"], {"hp": 10})  # unreadable -> ignored
cav = a.default_profiles()["CAV"]
assert run(cav, 2, {"hp": 100, "mp": 30}) == ["5", "1"]     # low mana -> buff 5 (no mana rule), then auto attack
assert run(cav, 1, {"hp": 100, "mp": 90}) == ["5"]          # enough mana -> top skill
ap = a.default_profiles()["AP"]
assert "3" in run(ap, 6, {"hp": 100})  # guide: spam 2 and 3 at any HP


# --- bar reader on a synthetic picture ---
def fake_frame(w, h, hp_fill, mp_fill):
    data = bytearray(w * h * 4)
    for x in range(w):
        for y, fill, color in ((10, hp_fill, (200, 30, 30)), (20, mp_fill, (30, 60, 220))):
            r, g, b = color if x < w * fill else (40, 40, 40)
            i = (y * w + x) * 4
            data[i:i + 4] = bytes((b, g, r, 255))
    return a.Frame(w, h, bytes(data))


settings = dict(a.DEFAULT_SETTINGS, bars={})
frames = {"now": fake_frame(200, 30, 1.0, 1.0)}
reader = a.BarReader(settings, capture=lambda: frames["now"])
print(reader.calibrate("hp", (0, 10), (199, 10), frames["now"]))
print(reader.calibrate("mp", (0, 20), (199, 20), frames["now"]))
frames["now"] = fake_frame(200, 30, 0.5, 0.25)
s = reader.read(0)
assert 45 <= s["hp"] <= 55 and 20 <= s["mp"] <= 30, s
frames["now"] = fake_frame(400, 60, 0.75, 1.0)  # window resized -> points scale
frames["now"] = fake_frame(200, 30, 0.75, 1.0)
s = reader.read(0)
assert 70 <= s["hp"] <= 80 and s["mp"] >= 95, s
frames["now"] = a.Frame(200, 30, bytes(200 * 30 * 4))   # all black
assert reader.read(0) is None


# white numbers drawn over the middle of the bar must not count as "filled"
def with_text(frame):
    data = bytearray(frame.data)
    for x in range(90, 110):
        i = (10 * frame.width + x) * 4
        data[i:i + 4] = bytes((255, 255, 255, 255))
    return a.Frame(frame.width, frame.height, bytes(data))


s2 = dict(a.DEFAULT_SETTINGS, bars={})
frames["now"] = with_text(fake_frame(200, 30, 1.0, 1.0))
r2 = a.BarReader(s2, capture=lambda: frames["now"])
print(r2.calibrate("hp", (0, 10), (199, 10), frames["now"]))
assert r2.read(0)["hp"] == 100
frames["now"] = with_text(fake_frame(200, 30, 0.3, 1.0))
hp_text = r2.read(0)["hp"]
assert 25 <= hp_text <= 35, hp_text

# --- safety: death, potion, low-HP pause ---
app = a.App("LOO")
pots = []
a.send_key = pots.append
app.wait = lambda s: None
app.settings.update(potion_key="6", potion_below=40, potion_cd=30, pause_below=0)
app.running = True
assert app.safety({"hp": 30}) and pots == ["6"]           # potion used
assert not app.safety({"hp": 30}) and pots == ["6"]       # potion on its cooldown
assert not app.safety({"hp": 90})
app.settings["pause_below"] = 20
assert app.safety({"hp": 15}) and not app.running          # low-HP pause
app.running = True
app.settings["on_death"] = "pause"  # the old behaviour (default is now "wait")
assert app.safety({"hp": 0}) and app.running               # first 0% reading: wait, don't pause yet
app.dead_since -= 3
assert app.safety({"hp": 0}) and not app.running           # 0% for 2s+ -> paused as dead
assert not app.safety(None)                                # no reading -> nothing happens

# --- commands ---
for line in ["rot 1 3 2 3 4 5", "gap 1.2", "cd clear", "cd 2=6 4=12", "mode priority",
             "if 5 mp>50", "if 3 hp<70 mp>20", "new TEST", "cd 4=0", "if 5 clear",
             "mode recorded", "bogus", "gap x", "if 5 xx>3", "potion 7 35 20", "pausehp 25",
             "calib tol 80", "send bg", "send nope"]:
    app.on_command(line)
assert app.engine.name == "TEST"
assert app.p["rotation"] == list("132345") and app.p["gap"] == 1.2
assert app.p["cooldowns"] == {"2": 6.0} and app.p["mode"] == "priority"
assert app.p["rules"] == {"3": ["hp<70", "mp>20"]}
assert app.profiles["LOO"]["rules"] == {"5": ["mp>50"], "3": ["hp<70", "mp>20"]}
assert app.settings["potion_key"] == "7" and app.settings["potion_cd"] == 20
assert app.settings["pause_below"] == 25 and app.settings["tol"] == 80
assert a.send_mode == "bg"
app.on_command("save")
assert a.PROFILES_FILE.exists() and a.SETTINGS_FILE.exists()

# saved profiles without "rules" pick up the class defaults
a.PROFILES_FILE.write_text('{"CAV": {"mode": "priority", "rotation": ["1"], "gap": 1.0, '
                           '"cooldowns": {}, "recorded": [["2",0.2],["2",0.2],["3",1.0]], "speed": 1.0}}')
loaded = a.load_profiles()
assert loaded["CAV"]["rules"]["2"] == ["mp>50"] and loaded["CAV"]["rotation"] == ["1"]
assert [k for k, _ in loaded["CAV"]["recorded"]] == ["2", "3"]

# --- real game window: picture only (read-only, no keys sent) ---
frame = a.capture_game()
if frame:
    nonblack = sum(1 for i in range(0, len(frame.data), 4 * 997) if any(frame.data[i:i + 3]))
    a.save_bmp(a.SNAPSHOT_FILE, frame)
    print(f"real capture: {frame.width}x{frame.height}, non-black samples: {nonblack}, saved {a.SNAPSHOT_FILE}")
    # try the real HP/MP bars at their approximate on-screen spots (top-left panel)
    real = a.BarReader(dict(a.DEFAULT_SETTINGS, bars={}), capture=lambda: frame)
    print("real HP:", real.calibrate("hp", (190, 104), (396, 104), frame))
    print("real MP:", real.calibrate("mp", (190, 127), (396, 127), frame))
    print("real colours HP left/mid/right:", [frame.pixel(x, 104) for x in (192, 290, 394)])
else:
    print("real capture: game window not available")
print("ALL TESTS PASSED")
