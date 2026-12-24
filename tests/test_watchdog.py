import sys, time
sys.path.insert(0, sys.argv[1])
import auto_skills as a
from pathlib import Path
out = Path(sys.argv[2])
a.HERE = out
a.PROFILES_FILE = out / "wd_profiles.json"
a.SETTINGS_FILE = out / "wd_settings.json"
a.LOG_DIR = out / "wd_logs"
for f in ("wd_profiles.json", "wd_settings.json", "items.json"):
    (out / f).unlink(missing_ok=True)

# ---- item names: misread letters and trailing specks merge, real differences stay apart
t = a.ItemTracker(None)
t.on_notice("Undead Energy", 1, "quest")
assert t.canon("Undead Energv") == "Undead Energy"
assert t.canon("Undead Energy_") == "Undead Energy"
t.on_notice("Fortitude's Blade Shards_", 1, "item")
assert "Fortitude's Blade Shards" in t.session, t.session
assert t.canon("Fortitude's Blade Shards") == "Fortitude's Blade Shards"
t.on_notice("Gold Voucher 100k", 1, "item")
assert t.canon("Gold Voucher 500k") == "Gold Voucher 500k"   # a digit differs: a different item
t.on_notice("Dark Crystal Shard", 1, "item")
assert t.canon("Dark Crystal Shards") == "Dark Crystal Shard"
assert t.canon("Diamond of Nul...") == "Diamond of Nul..."    # unknown short name stays as is
# same pop-up read twice with a typo counts once
c = [t.on_notice("Undead Energy", 2, "quest"), t.on_notice("Undead Energv", 2, "quest")]
assert c == [2, 0], c

# ---- stuck skill watchdog
class Clock:
    t = 1000.0
    def __call__(self): return self.t
clock = Clock()
a.time.monotonic = clock
sent = []
a.send_key = sent.append
app = a.App("VHL")
app.settings["sound"] = False
app.engine.clock = clock
reset_calls = []
orig = app.bars.skills.reset_slot
app.bars.skills.reset_slot = lambda k: (reset_calls.append(k), orig(k))
st = {"target": True, "thp": 50, "hp": 100, "mp": 100,
      "ready": {"1": True, "2": True, "3": True, "4": False, "5": True, "6": True}}

def run(seconds, state=st, only=None):
    for _ in range(int(seconds / 0.5)):
        clock.t += 0.5
        app.check_stuck(state, only)

app._stuck_last = None
run(15)
assert reset_calls == [], reset_calls
run(6)
assert reset_calls == ["4"] and "re-learning" in app.last_msg, (reset_calls, app.last_msg)
run(21)
assert reset_calls == ["4", "4"]
run(21)
assert "4" in app.engine.icon_ignore and "listed cooldown" in app.last_msg, app.last_msg
# now key 4 goes by its listed cooldown even though the icon says no
assert app.engine._cooled("4", clock.t, st)
# kept over pause/resume, cleared by a class change
app.engine.reset()
assert "4" in app.engine.icon_ignore
app.engine.select("LR")
assert not app.engine.icon_ignore
app.engine.select("VHL")
# not suspicious: low mana, no target, or recently used
reset_calls.clear(); app.stuck.clear(); app.stuck_resets.clear()
run(60, dict(st, mp=20))
run(60, dict(st, target=False))
app.engine.last_used["4"] = clock.t
run(5)
assert reset_calls == [] and not app.engine.icon_ignore, reset_calls
# a key the rules/mana-saving don't allow right now isn't suspicious either
run(60, st, only=["1", "2", "3"])
assert reset_calls == []
print("keys sent:", sent)
assert not sent
print("WATCHDOG + NAME TESTS PASSED")
