# Changelog

Newest first. The version is `APP_VERSION` in `auto_skills.py`; release tags are `v<version>`.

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
