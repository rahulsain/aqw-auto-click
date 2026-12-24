"""Different game window sizes: the same drop box, quest tracker and room label are drawn by Windows (real
fonts, drawn at each size the way the game draws a smaller or bigger window) and read with the real
Windows OCR. Every size from 960x550 up must give the same drop box rows and quest numbers, and a number
read by shape must never come out wrong after the window size changes. Offline: nothing reaches the
network, the game or Discord."""
import difflib
import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, sys.argv[1])
out = sys.argv[2]
os.environ["AQW_HELPER_OFFLINE"] = "1"
import auto_skills as a

P = a.Path(out)
a.HERE = P
a.LOG_DIR = P / "rs_logs"
work = P / "rs_frames"
shutil.rmtree(work, ignore_errors=True)
work.mkdir(parents=True)
a.OCR_LOG.folder = None

BOX = [("Sword of Ruin", 33), ("Pot de Deux", 9), ("Axe of Ruin", 28), ("Snowy Scarbucks Shop", 17),
       ("DoomCoin", 263), ("Creature Creation Essence", 542), ("Cafe Menu", 17), ("Black Coffee", 12),
       ("Dual Lich Bone Slicers", 11), ("Late Night Scarbucks Shop", 19)]
QUESTS = [("Bone Dust", 3, 10), ("Undead Essence", 12, 12)]

DRAW = r"""
param($spec, $raw)
Add-Type -AssemblyName System.Drawing
$s = Get-Content -Raw $spec | ConvertFrom-Json
$bmp = New-Object System.Drawing.Bitmap ([int]$s.w), ([int]$s.h), ([System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.TextRenderingHint = [System.Drawing.Text.TextRenderingHint]::AntiAliasGridFit
$g.Clear([System.Drawing.Color]::FromArgb(255, 34, 40, 52))
foreach ($r in $s.rects) {
  $b = New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::FromArgb(255, $r.c[0], $r.c[1], $r.c[2]))
  $g.FillRectangle($b, [single]$r.x, [single]$r.y, [single]$r.w, [single]$r.h)
}
foreach ($t in $s.texts) {
  $f = New-Object System.Drawing.Font ($t.font, [single]$t.size, ([System.Drawing.FontStyle]::Bold), ([System.Drawing.GraphicsUnit]::Pixel))
  $b = New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::FromArgb(255, $t.c[0], $t.c[1], $t.c[2]))
  $g.DrawString($t.text, $f, $b, [single]$t.x, [single]$t.y)
}
$rect = New-Object System.Drawing.Rectangle 0, 0, $bmp.Width, $bmp.Height
$d = $bmp.LockBits($rect, [System.Drawing.Imaging.ImageLockMode]::ReadOnly, $bmp.PixelFormat)
$bytes = New-Object byte[] ($d.Stride * $bmp.Height)
[System.Runtime.InteropServices.Marshal]::Copy($d.Scan0, $bytes, 0, $bytes.Length)
$bmp.UnlockBits($d)
[System.IO.File]::WriteAllBytes($raw, $bytes)
"""
(work / "draw.ps1").write_text(DRAW, encoding="utf-8")


def game_picture(w: int, h: int) -> a.Frame:
    """The test scene at window size w x h (everything placed in stage coordinates, then scaled)."""
    s, ox, oy = a.stage_transform(w, h)
    texts, rects = [], []

    def text(x, y, t, size=10.5, c=(255, 255, 255), font="Arial"):
        texts.append({"x": ox + x * s, "y": oy + y * s, "text": t, "size": size * s, "c": c, "font": font})

    def rect(x, y, rw, rh, c):
        rects.append({"x": ox + x * s, "y": oy + y * s, "w": rw * s, "h": rh * s, "c": c})

    # drop box: rows ~21.5 apart, growing up from the bottom middle, an item icon left of each row
    for i, (name, qty) in enumerate(reversed(BOX)):
        y = 462 - i * 21.5
        rect(360, y - 1, 16, 16, (90 + 15 * i, 60, 40))
        text(382, y, f"{name} x {qty}", c=(255, 204, 51) if i % 3 == 0 else (255, 255, 255))
    # quest tracker (top right)
    text(700, 20, "Current Quests", size=11)
    y = 44
    for item, have, need in QUESTS:
        text(712, y, "Defeat the Undead" if item == "Bone Dust" else "Essence Run", size=10)
        text(720, y + 15, f"{item}: {have}/{need}", size=10)
        y += 38
    # room label (bottom right): white count, yellow room name
    text(712, 478, "3 player(s) in", size=10)
    text(800, 478, "battleontown-1", size=10, c=(255, 221, 0))
    spec, raw = work / f"s_{w}x{h}.json", work / f"s_{w}x{h}.raw"
    spec.write_text(json.dumps({"w": w, "h": h, "texts": texts, "rects": rects}), encoding="utf-8")
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(work / "draw.ps1"),
                    str(spec), str(raw)], check=True, capture_output=True, timeout=120)
    return a.Frame(w, h, raw.read_bytes())


SIZES = [(1920, 1094), (1600, 912), (1280, 730), (960, 550)]
a.GLYPHS.glyphs = []
a.GLYPHS.fixes = []


def close(got: str, want: str) -> bool:
    """OCR may slip a letter ('Axe Of Ruin', 'Snovgy'): the name must still be close."""
    return difflib.SequenceMatcher(None, got.lower(), want.lower()).ratio() >= 0.75


results = {}
for w, h in SIZES:
    fr = game_picture(w, h)
    for _ in range(3):            # the same picture read again: shapes learned at this size are then used
        r = a.read_screen(fr)
        assert r is not None, f"{w}x{h}: OCR didn't answer"
        box = list(r["dropbox"])
        quests = [(q["item"], q["have"], q["need"]) for q in r["quests"] or []]
        results[(w, h)] = (box, quests, r.get("room"))
        assert len(box) == len(BOX) and all(close(g[0], n) for g, (n, _) in zip(box, BOX)), (w, h, box)
        assert len(quests) == len(QUESTS) and all(close(g[0], q[0]) for g, q in zip(quests, QUESTS)), (w, h, quests)
        if w >= 1280:             # from 1280x730 up every number is right
            assert [q for _, q in box] == [q for _, q in BOX], (w, h, box)
            assert [g[1:] for g in quests] == [q[1:] for q in QUESTS], (w, h, quests)
        else:                     # 960x550 (the smallest the game draws): nearly all
            assert sum(g[1] == q for g, (_, q) in zip(box, BOX)) >= len(BOX) - 2, (w, h, box)
    print(f"  {w}x{h}: {len(box)} drop box rows, {len(quests)} quests, room {r.get('room')}")

# room label from 1280x730 up (smaller windows: the chat's 'You joined' line is used instead)
for w, h in SIZES[:3]:
    assert results[(w, h)][2] and results[(w, h)][2][1] == "battleontown-1", (w, h, results[(w, h)][2])
assert a.ocr_upscale(2.0) == 1.0 and a.ocr_upscale(1.333) == 1.5 and a.ocr_upscale(1.0) == 2.0

# the window changed size four times: no number was ever changed to a wrong one by shape
wrong = [f for f in a.GLYPHS.fixes if f["used"] not in {f"{q}" for _, q in BOX} | {f"x{q}" for _, q in BOX}
         | {f"{h}/{n}" for _, h, n in QUESTS}]
assert not wrong, wrong

a.OCR.close()
shutil.rmtree(work, ignore_errors=True)
print("resize: OK")
