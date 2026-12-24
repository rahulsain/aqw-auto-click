import sys
sys.path.insert(0, sys.argv[1])
import auto_skills as a

class Clock:
    t = 0.0
    def __call__(self): return self.t

# slot 4 (VHL white skull) readings from the live game: (bright, white); ready = no countdown digits
seq = [(35.9, .14), (32.6, .05), (35.9, .14), (35.9, .14), (36.4, .12), (35.9, .14), (35.9, .14), (36.5, .08),
       (15.8, .04), (35.9, .14), (35.9, .14), (28.5, .05), (35.9, .14), (37.0, .11), (18.6, .04), (35.9, .14)]
clock = Clock()
sb = a.SkillBar(clock=clock)
cur = {}
a.SkillBar.features = staticmethod(lambda frame, cx, cy, s: cur[round(cx)])
frame = a.Frame(960, 550, b"\0" * 960 * 550 * 4)
res = []
for b, w in seq:
    for k, x in a.SKILL_SLOTS.items():
        cur[round(x)] = (b, w) if k == "4" else (40.0, 0.0)
    res.append(sb.read(frame)["4"])
    clock.t += 0.7
# every plain ready look (35.9/0.14) must read as ready, after the first sweep too
plain = [r for (b, w), r in zip(seq, res) if (b, w) == (35.9, .14)]
assert all(plain), res
# a dark (pressed) icon is never ready
assert not res[8] and not res[14], res
# countdown digits on a dark-ish icon: more white than its ready look -> not ready
for k, x in a.SKILL_SLOTS.items():
    cur[round(x)] = (34.0, 0.30) if k == "4" else (40.0, 0.0)
assert not sb.read(frame)["4"]
# a plain icon with no white of its own: digits still caught
sb2 = a.SkillBar(clock=clock)
for b, w in [(55.2, 0.0)] * 5 + [(54.0, 0.12)]:
    for k, x in a.SKILL_SLOTS.items():
        cur[round(x)] = (b, w)
    r = sb2.read(frame)
    clock.t += 0.5
assert not r["2"]
print("SKILLBAR WHITE TESTS PASSED")
