# Changelog

Newest first. The version is `APP_VERSION` in `auto_skills.py`; release tags are `v<version>`.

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
