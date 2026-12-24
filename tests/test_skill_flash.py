import sys
sys.path.insert(0, sys.argv[1])
import auto_skills as a

class Clock:
    t = 0.0
    def __call__(self): return self.t

clock = Clock()
sb = a.SkillBar(clock=clock)
cur = {}
a.SkillBar.features = staticmethod(lambda frame, cx, cy, s: cur[round(cx)])
frame = a.Frame(960, 550, b"\0" * 960 * 550 * 4)
# slot 5 (YML Jigen Kogeki) as seen live: ready 31.9, GCD sweeps ~10-25, one flash 41.4
seq = [31.9, 31.9, 10.7, 31.9, 25.4, 31.9, 41.4, 31.9, 11.0, 31.9, 31.9, 24.1, 31.9, 31.9]
res = []
for b in seq:
    for k, x in a.SKILL_SLOTS.items():
        cur[round(x)] = (b, 0.0) if k == "5" else (40.0, 0.0)
    res.append(sb.read(frame)["5"])
    clock.t += 0.3
want = [b >= 31.9 for b in seq]
assert res == want, list(zip(seq, res))
# without the fix the flash would block it ~17s: check a long stretch right after a flash
for i in range(60):
    for k, x in a.SKILL_SLOTS.items():
        cur[round(x)] = ((41.4 if i % 10 == 0 else 31.9), 0.0) if k == "5" else (40.0, 0.0)
    r = sb.read(frame)["5"]
    clock.t += 0.3
    assert r, i
# a skill on cooldown with digits (dark + white) is still not ready
for k, x in a.SKILL_SLOTS.items():
    cur[round(x)] = (12.0, 0.17) if k == "5" else (40.0, 0.0)
assert not sb.read(frame)["5"]

# cooldown learner: the readings that taught '2 = 0.6s' must not count
cl = a.CooldownLearner(clock=clock)
for v in (0.6, 0.6, 0.5):
    cl.add({"2": v}); clock.t += 1
assert cl.learned({"2": 3}) == {}
for v in (3.0, 2.0, 1.0, 3.0, 2.1, 1.0, 3.0, 2.0, 0.9):
    cl.add({"2": v}); clock.t += 1
assert cl.learned({"2": 3}) == {"2": 3.0}, cl.learned({"2": 3})
print("SKILL FLASH + LEARNER TESTS PASSED")
