# Building the exe and making a release

## Build

```powershell
pip install pyinstaller      # once
python .\tests\run_all.py    # everything must pass first
python .\build_exe.py        # -> release\AQW-Helper-v<version>-windows-x64.zip
```

`build_exe.py` reads the version from `APP_VERSION` in `auto_skills.py`, builds a one-file console exe
with PyInstaller (in a temp folder), checks that `AQW-Helper.exe --version` runs, and writes to `release\`:

| File | What |
|---|---|
| `AQW-Helper-v<version>-windows-x64.zip` | `AQW-Helper.exe`, `Start AQW Helper.bat`, README, CHANGELOG, docs, example settings |
| `AQW-Helper.exe` | the exe on its own |
| `SHA256SUMS.txt` | checksums to paste into the release notes |

`release\` is in `.gitignore`: it is never part of the source upload.

## Release on GitHub (manual)

1. Bump `APP_VERSION` in `auto_skills.py` and add a section to `CHANGELOG.md`.
2. Upload the changed source files to the repo (or push them).
3. Build as above.
4. GitHub -> **Releases** -> **Draft a new release** -> tag `v<version>` -> title `v<version>` ->
   paste the CHANGELOG section and the SHA256 lines -> attach the zip (and `SHA256SUMS.txt`) -> **Publish**.

## Notes

- Windows SmartScreen or antivirus may warn about an unsigned exe built with PyInstaller. Users can
  check the SHA256, or run from source instead (`python auto_skills.py LR bg`, no installs needed).
- The exe stores everything next to itself, so keep it in its own folder (not in Downloads root).
- To test a build without disturbing a helper that's already running, run it in another folder whose
  `screen_settings.json` maps all hotkeys to F13-F19 (hotkeys are global).
