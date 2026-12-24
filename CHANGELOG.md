# Changelog

Newest first. The version is `APP_VERSION` in `auto_skills.py`; release tags are `v<version>`.

## v1.1.4 - reads what your skills do

Update with `update` (or `!aqw update`).

### New
- **The helper reads each skill's info box.** `skills read` points the mouse at the six skill icons
  for about 5 seconds (nothing is clicked; the game comes to the front, then your mouse and window are
  put back) and reads the white box the game shows: name, mana, the real cooldown, HP cost, targets and
  what the skill does. `skills` (or `!aqw skills`) shows it.
- **A new class decides by itself.** When the helper makes a setup for a class without a built-in one,
  it now reads the skills straight away and sets the order, the rules and the real cooldowns from them:
  skills that make the target take more damage first, then damage over time, then the rest (more
  targets, longer cooldown first), 1 last; a heal only below 70% HP, a mana skill only below 50% MP; a
  skill that costs mana only when there is enough; a skill that costs HP only while HP is well above
  it (e.g. Arachnomancer's 5, 20% of max HP: only above 50% HP). An order you changed yourself is kept
  (`skills apply` uses the decided one); built-in classes keep their guide order. `skills auto off`
  turns the automatic read off.

### Fixes
- **Made setups had guessed cooldowns.** The countdown numbers on the skill bar are not picked up by
  the whole-screen read, so the real cooldowns were never learned (e.g. Arachnomancer: every skill 6s,
  the starting setup guessed up to 12s). The info box gives the game's own numbers.

- **Missed boxes are tried again, never dropped.** Right after a class change the skill bar may still be
  loading: slots whose box didn't show are tried again after a moment; a skill that still can't be read
  stays in the order with its old cooldown, and a setup read only partly is read again next time.

### Checked for real
- Arachnomancer: all six boxes read correctly with the real cursor (slot 6, the potion slot, too).
  A background mouse move does not bring up the box, so the game comes to the front for the read.
- Changing class live: Dragonslayer General was recognised 6s after start, its setup made, all six skills
  read 11s later and the order decided (2 3 4 5 1, skill 5 only with 50+ mana); farming went on with no
  missed presses. Cryomancer, read 4s after a class change, missed three boxes - which led to the retry.

## v1.1.3 - easier for new players: setup check, any class, quick start

Update with `update` (or `!aqw update`).

### New
- **Setup check runs by itself the first time.** As soon as the game is open (once per install), the
  helper checks every part it needs (game window, picture, HP/MP bars, skill bar, class, text reading,
  key presses, setup) and shows one line each, with how to fix anything that doesn't work. Type `check`
  (same as `doctor`) to run it again, or `!aqw check` on Discord (short phone lines, a fix under each
  problem). The window it opens hands your keyboard straight back to the game.
- **Any class works.** Playing a class without a built-in setup used to leave the last class's order in
  use. Now, after its name is read twice, the helper makes a setup named after it (e.g. `RUSTBUCKET`):
  priority mode, 5 first then 4 3 2, each pressed when the skill bar shows it ready, with starting
  cooldowns that the real ones read from the skill bar replace. It switches to it by the in-game name
  from then on, your own variants of it (`new RUSTBUCKET-BOSS`) are kept, and `guide` / the message
  point to `autotune` for a better order. A setup made with `new` while playing a class now belongs to
  that class.
- **Quick start**: `help` (and `docs/COMMANDS.md`) starts with the four things you need (F8, `check`,
  `class`, `autotune`); the README has the same, plus the list of built-in classes. The start-up line
  says "New here? F8 starts / pauses, 'check' tests your setup".

## v1.1.2 - skill presses timed to the game, safe saves

Update with `update` (or `!aqw update`).

### Fixes
- **Skills pressed too soon after another one.** In smart mode a skill was pressed every ~0.6s, and the
  game ignores some skills pressed that soon after certain others (with LOO, skill 2 right after skill 5
  was dropped 8 times out of 9, while skill 4 right after skill 5 was fine). Those presses were taken
  for lost keys and kept raising skill 2's cooldown (8s -> 9.5s in 4 minutes). The helper now learns,
  per pair of skills, how long to wait between them (saved in the setup as `lock_after`, e.g.
  `5>2: 0.87`, shown in `status`; other skills can still go in between), and such a press is retried
  and never changes a cooldown.
- **Presses on a dying target:** a press while the target is at 0 HP (its death animation) or that dies
  within ~2.5s isn't counted as missed any more (v1.1.1 only covered deaths within ~1.8s).
- **Junk in front of drop names:** an item's icon read as a few characters (`e', King Alteon Pet`) made
  a second, fake item; the junk is now taken off when the rest is an item you know.
- **Damaged settings no longer wipe your setup.** Settings, setups and item counts are now saved
  safely (written to a temporary file, then swapped in), the last good copy is kept as `.bak`, and a
  damaged file (cut off by a power cut, or edited by hand) is set aside as `.broken` while the last good
  copy is used. Before, a damaged `screen_settings.json` fell back to the defaults and the next save
  overwrote it, losing the webhook, bot and pairing; one that wasn't a JSON object stopped the helper.

### Checked for real
- `update` from v1.1.0 to the published v1.1.1, both as exe and from source: downloaded, checked
  against SHA256SUMS.txt, installed, settings untouched, old version kept.
- The supervisor with a helper that crashes at start: restarted it 3 times, then stopped and kept all
  4 errors in `logs/crash.txt`.
- About 15 minutes of LOO farming: no missed presses, no cooldown raised.

## v1.1.1 - fixes from a day of real play, crash safety, any window size

From v1.1.0 on, update with `update` (or `!aqw update`); no unzipping needed.

### Fixes
- **Cooldowns crept up every session.** A skill pressed just as the target died doesn't go off (the
  game ignores it), and the helper counted that as a lost key press; after 3 of those it added 0.5s to
  the skill's cooldown and never took it back. In one 15-minute session that took LOO skill 2 from 8s
  to 10.5s. Now a press right before a kill or a target change isn't counted, a raised cooldown goes
  back down a step at a time while presses keep landing, and `cd reset` undoes the raises at once.
  At the first start, cooldowns older versions raised this way are put back (only where nothing else
  changed them since); the terminal lists what was put back.
- **A wrong number from shape reading.** The digit shapes were learned from every number on screen,
  damage pop-ups and chat included (other fonts), and once turned a `1` into a `2`. Shapes are now
  read and learned only for amounts (`x 12`), progress (`3/10`) and the XP counter, and a single digit
  is never swapped for another single digit. Shapes learned by v1.1.0 are dropped and learned again.
- **Small game windows.** At 1280x730 the drop box wasn't found at all (an item icon read as a letter
  put the first row off its column) and at 960x550 most of it was missed (text too small for OCR).
  The drop box column now goes by where most rows start, small windows are enlarged before OCR, the
  quest tracker header is found when OCR joins its words, and the room label falls back to the main
  read. Tested at 1920x1094, 1600x912, 1280x730 and 960x550.

### New
- **Crash safety:** an error that stops the helper is saved to `logs/crash.txt`; the supervisor
  posts "Helper crashed" to Discord (with the error line, links removed) and starts the helper again,
  paused, at most 3 times an hour. An error in the screen reading thread no longer stops screen
  reading for the rest of the session: it is saved there too and reading carries on.
- **Long sessions:** every 5 minutes the helper's memory, the OCR reader's memory and the OCR read
  time are logged; `status` shows them, and if they keep climbing (after an hour) you get one warning
  (terminal + Discord) suggesting a `restart`.
- **`ocr undo`** (`!aqw ocr undo`, owner): forgets the digit shapes behind the latest number fix, if
  it was wrong. `ocr` shows the picture file for each correction.
- Tests: `tests/test_v111.py`, and `tests/test_resize.py` (the drop box, quests and room label drawn
  by Windows at four window sizes and read with the real OCR).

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
