# AGENTS.md

Guide for AI coding agents (and humans) working on this repository. Read it fully before changing code.

## What this is

A Windows helper for the game **AdventureQuest Worlds** (AQW), run next to the Artix Games Launcher.
It presses skill keys, reads the game window with screenshots + Windows OCR (HP/MP, target, cooldowns,
drops, drop box, quests, chat, room), keeps farming stats, gives keep/skip advice for drops from the
AQW Wiki, and talks to Discord (webhook alerts and a `!aqw` bot the owner controls from a phone).

It ships two ways: as Python source (`python auto_skills.py LR bg`) and as `AQW-Helper.exe`
(PyInstaller, attached to GitHub Releases).

## Hard rules (do not break these)

1. **Ban-risk notice first.** Nothing starts (no key presses, no screen reading, no Discord) until the
   user accepts the notice once (`require_agreement` in `main()`). Acceptance is stored as
   `risk_accepted` in `screen_settings.json` and is never asked again. Never remove, auto-accept or
   weaken it. Tests call `App` directly and don't go through it.
2. **No detection evasion.** No random delays or jitter meant to look human, no reading or writing game
   memory, no packet sniffing or injection, no multiple accounts.
3. **The helper never decides game actions by itself.** No automatic travel, questing, accepting /
   declining drops, or replies to chat. Wiki advice is advice only. Drop box clicks, chat typing
   (`say`, `g`, `w`, `r`, `join`) and start / pause happen only on an explicit user command
   (terminal, control window, or the paired Discord owner).
4. **Owner lock.** Every Discord command that changes something requires the paired owner
   (`bot_owner`). Read-only commands may answer anyone in the channel when no owner is set.
5. **Secrets.** `screen_settings.json` holds the webhook URL and bot token. Never print, log, copy or
   commit it. Only `screen_settings.example.json` (generated from `DEFAULT_SETTINGS`) is in the repo.
   The update check only ever downloads this repo's own GitHub release files, and installs nothing
   that doesn't match the release's `SHA256SUMS.txt`. Never weaken that check; never overwrite the
   development copy (`is_dev_copy`).
6. **Standard library only** for the helper itself (Python 3.12+, tested on 3.14). PyInstaller is a
   build-time tool only. Windows only (ctypes Win32 + PowerShell WinRT OCR).
7. **Discord text must read well on a phone**: short lines (tests check ≤ 70 characters in help),
   bullets, bold labels, no wide code blocks.

## Files

| Path | What |
|---|---|
| `auto_skills.py` | The whole helper (~9k lines, one file on purpose: easy to drop next to the game). |
| `aqw_wiki.py` | AQW Wiki fetch + parse + cache + keep/skip advice (`Wiki`, `parse_page`, `advise`). |
| `build_exe.py` | Builds `AQW-Helper.exe` and the release zip (see `docs/BUILDING.md`). |
| `tests/run_all.py` | Runs every `tests/test_*.py` in its own process; all must pass. |
| `docs/` | `COMMANDS.md` (generated from `HELP`), `DISCORD.md`, `DROP_ADVICE.md`, `BUILDING.md`. |
| `screen_settings.example.json` | Every setting with its default (generated from `DEFAULT_SETTINGS`). |
| `CHANGELOG.md` | Release notes, newest first. Bump `APP_VERSION` in `auto_skills.py` with it. |

Files the helper writes next to itself (or next to the .exe), never committed: `screen_settings.json`,
`skill_profiles.json`, `items.json`, `name_fixes.json`, `digit_glyphs.json`, `wiki_cache.json`,
`discord_reacts.json`, `commands.txt`, `logs/` (with `logs/ocr_samples/` and `logs/crash.txt`), `AQW-Helper.old.exe`.

## How `auto_skills.py` is laid out (top to bottom)

- **Saving user files**: always `write_atomic(path, text, backup=...)` (temp file + swap; `backup=True`
  keeps `<name>.bak`), and read settings / setups with `load_json` (a damaged file becomes `.broken` and
  the `.bak` is used). Never `write_text` straight over a user file.
- **Settings / constants**: `APP_VERSION`, `FROZEN` (running as exe), `HERE` (folder for user files:
  next to the script, or next to the exe), `DEFAULT_SETTINGS`, `DEFAULT_PROFILES` and class data.
- **Win32 via ctypes**: `SendInput` keys and mouse, `PostMessage` background keys (`bg` send mode),
  window lookup by title (`WINDOW_TITLE_CONTAINS = "AQWorlds"`). The process is DPI-aware.
- **Screen capture**: `capture_game()` → `Frame` (client area via PrintWindow, BGRA).
  **Any window size works**: everything is measured on AQW's 960×550 stage and mapped with
  `stage_transform(w, h)` → `(scale, offset_x, offset_y)`. Use stage coordinates for new screen features.
- **Bars and skill bar**: `BarReader`, `SkillBar` (HP/MP %, cooldown overlays).
- **Engine**: `Engine` picks the next skill (priority / rotation / recorded modes, rules like `hp>30`).
- **Classes**: built-in setups come from `CLASS_DATA` / `CLASS_SEQUENCES` / `CLASS_VARIANTS`, matched to the
  in-game name by `match_class` (`CLASS_NAMES`). A class without one gets a setup made by `App.check_class`
  (after two equal reads, `unknown_class`) via the `_classsetup` command: `generic_profile` (priority 5 4 3 2,
  `GENERIC_CDS`), named by `new_setup_name`, remembered by the profile's `class_name` and found again by
  `setup_for_class_name` (the setup in use is checked first so a user's variant isn't switched away from).
- **Skill info boxes**: hovering a skill icon makes the game show a white box bottom right.
  `hover_skill_tips` (real cursor, game in front, mouse / window put back; refuses when
  `AQW_HELPER_OFFLINE=1` so tests never move the mouse) → `find_tip_box` / `read_skill_tip` →
  `parse_skill_tip` (name, mana, cd, hp_cost, targets, tags from `TIP_TAGS`) → `plan_skills` (order,
  rules, cooldowns, notes). `App.read_skills` / `apply_skill_plan` save `skill_info` and `skill_plan`
  in the setup; `plan_is_ours` decides whether an order may be replaced (a made setup still on
  `GENERIC_ORDER` or its last plan). A made setup without `skill_info` queues `_skillsauto` from
  `App.select` (once a session, `skills_tried`; setting `skills_auto`).
- **Setup check**: `doctor_lines()` → (summary, lines starting `OK` / `!!` (with `  ->  fix`) / `..`);
  `run_doctor` prints it and opens the window (`check` / `doctor`); `_firstcheck` runs it once per install
  (`setup_checked`) from `reader_loop` once the class was read; `!aqw check` asks the main loop
  (`check_asks`, `_checkdiscord`) because it reads the bars and skill bar, and formats with `doctor_discord`.
  The help starts with `QUICK_START`; keep it to the few things a new player needs.
- **OCR**: `OcrWorker` keeps one PowerShell process using `Windows.Media.Ocr` (English first), with a
  watchdog (`TIMEOUT`: a hung read kills the process; the next read starts a fresh one).
  `OCR.read(img, boxes="words")` also returns word boxes.
  - **Numbers by shape**: `fix_number_words` re-reads amount / progress words (`number_text`,
    `number_word_ok`; any number only in the XP counter; never in the chat area) with
    `GlyphReader` (`GLYPHS`, saved to `digit_glyphs.json`): `glyph_cuts` splits light marks at empty
    columns into 8x12 grey grids; shapes are learned from OCR's reads and a character is trusted after
    `CONFIRM` different contexts. A number is replaced only when every mark matches clearly (`SURE`, `GAP`),
    and never one single digit for another. `GLYPHS.fixes` + `undo()` back `ocr undo`. Bump
    `GlyphReader.VERSION` when what is learned changes (older files are then dropped).
  - **Small windows**: `read_screen` asks the OCR process to enlarge the picture (`ocr_upscale`,
    `OCR.read(..., up=)`); boxes come back in the picture's own pixels. `tests/test_resize.py` draws a
    scene with real fonts at four sizes and reads it with the real OCR.
  - **Corrections log**: `OCR_LOG` (`OcrLog`) counts reads / corrections per area and saves small pictures
    to `logs/ocr_samples/`; shown by `ocr` / `!aqw ocr`. Call `OCR_LOG.note(area, read, used, frame, box)`
    when a new reader corrects something, so it can be measured.
  - **Names**: `snap_name` matches a read with one lookalike letter (`OCR_LOOKALIKE`) to `KNOWN_ITEM_NAMES`
    (your items + wiki page titles).
  `read_screen(frame)` OCRs the frame once and returns a dict (`parse_screen`): drops, drop box rows,
  quests, gold/xp, cooldown numbers, chat (`read_chat`, colour masks per channel), room
  (`read_room_label`, the "N player(s) in room-1" label bottom right).
- **Chat**: `chat_rows_image` pulls the masked rows apart before OCR;
  `chat_messages` → `{chan, who, text, server, via}`; misread fixes in `fix_chat_text`,
  `fix_chat_name`, `remember_chat_names`; `ChatMirror` decides which lines are new (a line must read the
  same twice).
- **Trackers**: `ItemTracker` (drops, drop box, inventory/bank counts, goals), `QuestTracker`,
  `CooldownLearner`, `RateTracker`, `Pacer` ("slow down" handling), `Stats`, `SessionLog` (CSV per session
  in `logs/`).
- **Reports from logs**: `read_sessions`, `compare_rows`, `rate_rows`, `item_class_rows`, `week_report`.
- **`App`**: everything wired together.
  - `run()` → `tick()` main loop; `reader_loop` (screen reads); `bot_loop` (Discord, every 10 s).
  - `on_command(line)`: every terminal command (also used by the control window, `commands.txt`,
    and the Discord bot, which put lines on `app.commands`).
  - `bot_reply(text, author)`: every `!aqw` command → `(embed payload, png or None)`.
  - Drop box: `box_lines`, `drop_action` (hover row → find ✓/✗ by colour → real click, game brought to
    the front briefly), `drop_command`, reactions (`post_box_items`, `check_reactions`, `on_reaction`).
  - Wiki advice: `check_drop_advice`, `wiki_lines`, `where_lines`, `value_lines`, `skip_names`.
  - Schedules: `check_schedule` (daily reset reminder in US Eastern server time, Sunday weekly report).
- **Control window**: `run_gui` (tkinter). It must never take input meant for the game: it hands focus
  back on open, ignores space/Enter on buttons, and ignores the Start button for 2 s after opening.
- **Updates**: `latest_release` (GitHub API), `install_update` (zip + exe or the `.py` files, each checked
  against `SHA256SUMS.txt`), `App.check_update` / `update_loop` (start + every 12 h). `build_exe.py` writes
  the `.py` hashes into `SHA256SUMS.txt` too.
- **Startup**: `main()` (agreement → `App` → GUI), `supervise()` restarts the child on exit code 75
  (`restart` command), `child_command()` handles script vs exe, `hold_window()` keeps an exe console open
  after an error.
- **Crashes**: an unhandled error in the child (start or main loop) → `write_crash` (`logs/crash.txt`) and
  exit `CRASH_CODE` (70); `supervise()` then calls `crash_notice` (Discord, links removed) and starts the
  child again (it starts paused), at most `CRASH_RESTARTS` times an hour. `reader_loop` catches its own
  errors (logged, carries on). Only `CRASH_CODE` restarts: other exit codes (agreement declined, bad
  profile name) end the supervisor as before.
- **Press checks and cooldowns**: `verify_presses` ignores a press when the target died / changed right
  after it (`target_change_at`) or was nearly dead / at 0 HP; a press ignored because another skill had
  just gone off is learned per pair by `_lock_check` (profile `lock_after`, e.g. `"5>2": 0.87`, used in
  `Engine._cooled`) and never raises a cooldown; `_cdmiss` keeps the old value in the profile's
  `cd_base`, `_maybe_lower_cd` / `_cdlower` walk it back, `cd reset` restores it. `repair_cooldowns` (once,
  `cd_fix_done`) undoes raises older versions logged as `cd_raise`.
- **Health**: `sample_health` (with each 5-minute checkpoint) logs `process_memory_mb()` for the helper
  and the OCR process plus the OCR read time; `health_problems` compares with the first 20 minutes after
  an hour; shown in `status`.

## Adding a feature (checklist)

1. Terminal command in `App.on_command` + a line in `HELP` (it becomes `docs/COMMANDS.md`).
2. Discord: a branch in `bot_reply`, the help embed at its end, and the owner-only list if it changes
   anything. Keep lines short.
3. New setting → `DEFAULT_SETTINGS` with a comment (it becomes the example settings file).
4. Screen work: stage coordinates, colour masks before OCR, cache by a fingerprint of the area so
   unchanged areas aren't OCRed again, and require two equal reads before acting on a change.
5. Tests in `tests/` (offline: set `AQW_HELPER_OFFLINE=1`, point `a.HERE`, `a.SETTINGS_FILE`,
   `a.PROFILES_FILE`, `a.LOG_DIR` at the `_out` folder passed as `sys.argv[2]`, stub `app.post`,
   `app.say`, `type_in_chat`, `drop_action`). Never send real keys or clicks, never call Discord.
6. Update `README.md` / `docs/*` and `CHANGELOG.md`.

## Commands

```powershell
python .\tests\run_all.py          # all tests (about a minute), must print N/N passed
python .\auto_skills.py --version  # quick import / syntax check
python .\auto_skills.py LR bg      # run from source (needs the game open)
pip install pyinstaller            # once, to build
python .\build_exe.py              # -> release\AQW-Helper-v<version>-windows-x64.zip
```

## Testing on a live game

Don't run a second copy while the user's helper runs: hotkeys (F8...) are global and both copies would
react. If you must, use a separate folder with its own `screen_settings.json` that remaps every hotkey to
unused keys (F13-F19) and keep it paused.

## Style

Plain, short names; comments say *why*. User-facing text is plain English, short sentences, no jargon.
Functions that touch Windows or the network are kept thin so the logic around them can be tested
offline.
