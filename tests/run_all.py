"""Run every test file: python tests\\run_all.py   (no keys are sent to the game; tests write only to tests\\_out).
Each file runs in its own Python, with the game folder and tests\\_out as arguments."""
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
GAME = HERE.parent
OUT = HERE / "_out"
OUT.mkdir(exist_ok=True)
ENV = dict(os.environ, AQW_HELPER_OFFLINE="1")
sys.stdout.reconfigure(errors="replace")   # test output can hold characters the console can't show   # no wiki look-ups over the network while testing

files = sorted(p for p in HERE.glob("test_*.py"))
only = [a for a in sys.argv[1:] if not a.startswith("-")]
if only:
    files = [p for p in files if any(o in p.name for o in only)]
failed = []
start = time.time()
for f in files:
    t = time.time()
    r = subprocess.run([sys.executable, str(f), str(GAME), str(OUT)], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", cwd=str(OUT), env=ENV)
    last = (r.stdout.strip().splitlines() or [""])[-1]
    ok = r.returncode == 0
    if not ok:
        # one retry: a few tests depend on timing and can fail on a busy PC
        r = subprocess.run([sys.executable, str(f), str(GAME), str(OUT)], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", cwd=str(OUT), env=ENV)
        ok = r.returncode == 0
        last = (r.stdout.strip().splitlines() or [""])[-1] + ("  (passed on retry)" if ok else "")
    print(f"{'ok  ' if ok else 'FAIL'} {f.name:28} {time.time() - t:5.1f}s  {last[:70]}")
    if not ok:
        failed.append(f.name)
        print("     " + "\n     ".join((r.stderr or r.stdout).strip().splitlines()[-8:]))
print(f"\n{len(files) - len(failed)}/{len(files)} passed in {time.time() - start:.0f}s"
      + (f" - failed: {', '.join(failed)}" if failed else ""))
sys.exit(1 if failed else 0)
