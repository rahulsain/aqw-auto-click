"""Build AQW-Helper.exe and the zip to attach to a GitHub release.

    pip install pyinstaller          (once - only needed to build, the helper itself needs nothing)
    python build_exe.py              -> release\\AQW-Helper-v<version>-windows-x64.zip
    python build_exe.py --out D:\\x   -> put the zip somewhere else

The version comes from APP_VERSION in auto_skills.py. The zip holds the .exe, a start script, the
README, the docs and the example settings - never your own settings, logs or caches.
"""
import argparse
import hashlib
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = "AQW-Helper"

START_BAT = r"""@echo off
rem Starts the helper. Change LR to the class profile you start with (it follows your in-game class anyway).
rem bg = keys reach the game while another window is in front (don't minimize the game).
cd /d "%~dp0"
"AQW-Helper.exe" LR bg
"""

VERSION_INFO = """# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1,
                    subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('FileDescription', 'AQW farming helper'),
      StringStruct('FileVersion', '{v}'),
      StringStruct('InternalName', '{n}'),
      StringStruct('OriginalFilename', '{n}.exe'),
      StringStruct('ProductName', 'AQW Helper'),
      StringStruct('ProductVersion', '{v}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""

# copied into the zip when present next to this script
EXTRA_FILES = ["README.md", "CHANGELOG.md", "LICENSE", "screen_settings.example.json"]


def app_version() -> str:
    m = re.search(r'^APP_VERSION = "([^"]+)"', (HERE / "auto_skills.py").read_text(encoding="utf-8"), re.M)
    if not m:
        sys.exit("APP_VERSION not found in auto_skills.py")
    return m.group(1)


def main() -> int:
    ap = argparse.ArgumentParser(description="Build AQW-Helper.exe and its release zip")
    ap.add_argument("--out", default=str(HERE / "release"), help="folder for the zip (default: .\\release)")
    ap.add_argument("--keep-build", action="store_true", help="keep PyInstaller's work folder")
    args = ap.parse_args()
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("PyInstaller is missing: pip install pyinstaller")
        return 1
    version = app_version()
    nums = tuple(int(x) for x in (re.findall(r"\d+", version) + ["0"] * 4)[:4])
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="aqw_build_"))
    try:
        (work / "version_info.txt").write_text(VERSION_INFO.format(t=nums, v=version, n=NAME), encoding="utf-8")
        cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--console",
               "--name", NAME, "--version-file", str(work / "version_info.txt"),
               "--distpath", str(work / "dist"), "--workpath", str(work / "build"), "--specpath", str(work),
               "--hidden-import", "aqw_wiki", "--paths", str(HERE), str(HERE / "auto_skills.py")]
        print(f"Building {NAME}.exe {version} ...")
        r = subprocess.run(cmd, capture_output=True, text=True)
        exe = work / "dist" / f"{NAME}.exe"
        if r.returncode != 0 or not exe.exists():
            print(r.stdout[-3000:], r.stderr[-3000:], sep="\n")
            print("Build failed.")
            return 1
        check = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=120)
        if version not in check.stdout:
            print(f"The built exe doesn't start right: {check.stdout!r} {check.stderr[-500:]!r}")
            return 1
        print("  " + check.stdout.strip())
        zip_path = out / f"{NAME}-v{version}-windows-x64.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
            top = f"{NAME}-v{version}/"
            z.write(exe, top + f"{NAME}.exe")
            z.writestr(top + "Start AQW Helper.bat", START_BAT.replace("\n", "\r\n"))
            for f in EXTRA_FILES:
                if (HERE / f).exists():
                    z.write(HERE / f, top + f)
            for f in sorted((HERE / "docs").glob("*.md")) if (HERE / "docs").exists() else []:
                z.write(f, top + "docs/" + f.name)
        shutil.copy2(exe, out / f"{NAME}.exe")
        sums = []
        # the .py files too: a copy run from source updates itself only with files that match these
        for f in (zip_path, out / f"{NAME}.exe", HERE / "auto_skills.py", HERE / "aqw_wiki.py"):
            sums.append(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}")
        (out / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8")
        mb = zip_path.stat().st_size / 1e6
        print(f"\nRelease files in {out}:\n  {zip_path.name} ({mb:.1f} MB)\n  {NAME}.exe\n  SHA256SUMS.txt")
        print(f"\nOn GitHub: Releases -> Draft a new release -> tag v{version} -> attach the zip "
              "(and SHA256SUMS.txt) -> paste this version's notes from CHANGELOG.md.")
        return 0
    finally:
        if args.keep_build:
            print(f"Build folder kept: {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
