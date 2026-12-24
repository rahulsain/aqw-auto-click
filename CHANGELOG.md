# Changelog

Newest first. The version is `APP_VERSION` in `auto_skills.py`; release tags are `v<version>`.

## v1.1.0 - better screen reading, updates from GitHub

This is the last update you install by hand: unzip into the same folder as before (your settings,
logs and the accepted notice carry over). From now on type `update` (or `!aqw update`).

### Reading the screen
- **Numbers by shape:** drop box amounts, drop notices, quest progress (`3/10`) and the like are now
  read by matching each digit's shape, learned from your own game while you play (saved in
  `digit_glyphs.json`). OCR loses or adds digits (`x 11` read as `x 1`); shapes don't. A number is
  only read by shape when every digit matches clearly; otherwise OCR's reading is used as before.
  Checked on 423 real digits: 422 right, 1 unsure, none wrong.
- **Item names:** a name with one letter OCR typically mixes up (`Diemond Forever`, `S1icers`) is
  matched to the real name from your items or the wiki pages already looked up.
- **Class switch:** a class name read with a wrong letter (`Lord of Oraer`, `Leqion Revenant`) still
  switches to its setup (before, the switch silently didn't happen).
- **Chat:** the chat rows are pulled apart before reading, so two rows can't run together and specks
  of the scene between rows aren't read as letters.
- **Quest numbers:** `10/10` read as `1/10` or `10/1` is held back for 20 seconds instead of
  counting as progress later (the same guard the drop box got in v1.0.1).
- **`ocr` / `!aqw ocr`:** how well the screen is read - corrections per area (numbers, drop names,
  item names, chat lines and names), learned digit shapes, the latest corrections. Small pictures of
  corrected spots go to `logs/ocr_samples/` (the newest 200; `ocr samples off` to stop them).
  `ocr forget` clears the learned digit shapes.
- **OCR watchdog:** an OCR read that hangs is stopped after 10 seconds and OCR starts fresh, instead
  of freezing drop tracking.

### Updates
- At start (and every 12 hours) the helper looks for a newer release on GitHub and tells you, also
  on Discord once per version.
- `update` / `!aqw update` (owner) downloads it, checks the zip and the exe against the release's
  SHA256SUMS.txt, swaps the exe (the old one is kept as `AQW-Helper.old.exe` until the next start)
  and restarts into it. Anything that doesn't match is not installed. Your settings and logs are
  never touched. `update auto on` installs new versions by itself at start.
- Run from source: the `.py` files are updated the same way (checked against SHA256SUMS.txt, old
  files kept in `backups/`).
- `version` / `!aqw version`, `update check`.

### Other
- Tests for low HP (potion, then pause + alert).
- The release zip includes the GPL-3.0 `LICENSE`.

## v1.0.1 - fixes from live testing

Same install as v1.0.0: unzip, double-click `Start AQW Helper.bat`. Your settings, logs and the accepted
notice carry over if you unzip into the same folder.

### Drop box and drops
- **Drop counts:** a big stack read back with digits lost after it was out of sight (`112` -> `x1` ->
  `x11`) no longer counts as new drops (it was adding 1 + 10 + 101). A row really emptied in the game
  counts again once the low amount holds for 20 seconds or reads a different number.
- **Box value:** gear (weapons, armor, helms, capes, pets) counts once - `Brutal Battle Blades x122`
  is still one sword, not 122 x 250 gold. Shown as "(only 1 fits)".
- **Drop advice / `junk`:** valuable things are no longer SKIP. AC gear, rare drops, gear you merged or
  bought, potions / scrolls and one-time quest rewards are MAYBE; a name with several wiki pages
  (a class like Legion Revenant) is `?`. Before, `junk` listed classes and AC armors to sell.
  `decline skip` only uses SKIP items, so it got safer too.

### Chat and Discord
- **Whispers:** the real AQW rows (`From name: text` / `To name: text`, all pink) are read, so whispers
  reach Discord and ping you; the ones you send show as `you -> name`. Before, real whispers were
  never mirrored.
- **Your name** is read from the top left of the game (no `!aqw say` needed first); `_` and space count
  the same when chat says it.
- **Names:** a stray quote before a name no longer hides the line; `lunarwavol 23` reads as
  `lunarwavo123`; a name half covered by a monster (`23`) is taken from the line next to it.
- `chatlog` / `!aqw chat` show the lines on screen when nothing new was said since the start.
- Discord `accept` / `decline` and ✅ ❌ 🧹 taps also print a line in the helper's window.

### Numbers and text
- Kills per hour include AoE kills everywhere (the window showed 19/h for ~640/h).
- Terminal `history` counts AoE kills like Discord; `compare` / `history` no longer print a line twice;
  `compare` doesn't mark a "best" among sessions without a room.
- Sessions logged before rooms were read show `room not read` instead of `?`.
- "about 7s waiting" instead of "~7s" (read as a minus sign on Discord).
- The helper no longer crashes printing emoji on a console that can't show them.

## v1.0.0 - first release

**Download `AQW-Helper-v1.0.0-windows-x64.zip`, unzip it anywhere, double-click `Start AQW Helper.bat`.**
No Python needed. The first start shows a ban-risk notice; nothing runs until you accept it (once).

> AQW's rules don't allow bots or macros. Using this can get your account **permanently banned**.

### Skills and screen reading
- Priority / rotation / recorded modes per class, switches setup when you change class in the game.
- Reads HP/MP, target, skill cooldowns (and learns the real ones), drops, the drop box, quests, chat
  and the room (`battleontown-1`, with the player count) from screenshots. Works with any window size.
- Pauses on low HP, death (or waits until you're back), disconnects, or no progress.

### Drops and the AQW Wiki
- Keep / skip advice for new drops (items you already have are skipped), merge trees (`need`),
  items used nowhere (`junk`), your own drop rates (`rates`), where to farm (`where`).
- Drop box from the terminal or Discord: `box`, `accept 2`, `decline skip`, `accept all`, `value`.

### Discord
- Alerts with screenshots, summaries, the weekly report, a reminder before the daily reset.
- `!aqw` bot controlled by your paired account: start/pause, say/guild/whisper/reply, join,
  drop box with ✅ ❌ 🧹 reactions, chat mirror (🟢 guild 🔵 local 🟣 whisper), pings when chat says
  your name or a watched word.

### Exe
- `AQW-Helper.exe` keeps its settings, logs and caches next to itself. `restart` works in the same window.
