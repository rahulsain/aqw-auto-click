"""trace command + commands.txt channel. No game keys."""
import sys
sys.path.insert(0, sys.argv[1])
import auto_skills as a
P = a.Path(sys.argv[2])
a.HERE = P
a.PROFILES_FILE = P / "tr_profiles.json"
a.SETTINGS_FILE = P / "tr_settings.json"
a.LOG_DIR = P / "tr_logs"
for f in ("tr_profiles.json", "tr_settings.json"):
    (P / f).unlink(missing_ok=True)

class Clock:
    t = 100.0
    def __call__(self): return self.t
clock = Clock()
a.time.monotonic = clock
sent = []
a.send_key = sent.append
a.game_ready = lambda: True
app = a.App("YML")
app.settings["sound"] = False
app.settings["autoclass"] = False
app.engine.clock = clock
app.engine.send = sent.append
app.wait = lambda s: None
st = {"hp": 100, "mp": 100, "target": True, "thp": 80, "ready": {k: True for k in "12345"}}
app.bars.active = lambda: True
app.bars.read = lambda *x: dict(st)
app.check_alarms = lambda s: False
app.check_limits = lambda: False
app.safety = lambda s: False
app.check_buffs = lambda: False
app.running = True

# commands.txt channel
(P / "commands.txt").write_text("trace 20\n\n", encoding="utf-8")
app.read_command_file()
assert not (P / "commands.txt").exists()
while not app.commands.empty():
    app.on_command(app.commands.get())
assert "Tracing" in app.last_msg, app.last_msg
for _ in range(30):
    app.tick()
    clock.t += 1.0
txt = (a.LOG_DIR / "trace.txt").read_text(encoding="utf-8").splitlines()
assert txt[0].startswith("# trace YML 20s"), txt[0]
body = [l for l in txt if not l.startswith("#")]
assert 15 <= len(body) <= 21, len(body)   # stops after 20s
assert any("PRESS 3" in l for l in body) and any("PRESS 5" in l for l in body), body
assert any("5[R" in l and " rule" in l for l in body), body  # 5 blocked by its since3 window early on
print(body[0]); print(body[8])
app.on_command("trace off")
assert app.trace_until == 0.0 and "off" in app.last_msg
print("TRACE OK")
