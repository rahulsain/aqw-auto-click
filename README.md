# AQW Farming Helper

A Windows helper for **AdventureQuest Worlds**. It presses your class's skills in a smart order, reads
the game screen (HP/MP, target, skill cooldowns, drops, quests, chat), keeps farming stats, gives
keep/skip advice for new drops from the **AQW Wiki**, and can talk to **Discord** (alerts, summaries,
and a `!aqw` bot you can control from your phone).

> **Use at your own risk.** AQW's rules do not allow bots, macros or third-party automation. Using a helper
> like this can get your account **permanently banned**. It sends key presses and reads screenshots only
> (no game memory, no packets), but that does not make it allowed. The first start shows this notice and
> nothing runs until you accept it (asked once).

## Install (no Python needed)

1. Download `AQW-Helper-v<version>-windows-x64.zip` from the [Releases](../../releases) page.
2. Unzip it into its own folder (the helper keeps its settings and logs next to the exe).
3. Open the game, then double-click **`Start AQW Helper.bat`** (edit it to change the start class), or run
   `AQW-Helper.exe LR bg` in a terminal.
4. Accept the ban-risk notice (first time only). The helper starts **paused**: press **F8** to start / pause,
   **F9** to quit, or use the control window.

Windows may warn about an unsigned exe. Compare the file's SHA256 with the release notes, or run from source
(below) instead.

## Quick start

You only need these; everything else is optional.

| | |
|---|---|
| **F8** | start / pause pressing skills (**F9** quits) |
| `check` | is everything working? One line per part, with a fix for each problem. It also runs by itself the first time the game is open. |
| `class NAME` / `list` | pick a setup by hand (it follows your in-game class by itself) |
| `skills read` | points at each skill icon and reads the game's info box: real cooldowns, mana, HP cost, and when to press each |
| `autotune` | or fight yourself for a minute: it builds the skill order from how you play |

**Your class isn't one of the built-in ones?** The first time you play it, the helper makes a setup for it
(named after the class) and reads what each skill does: it moves the mouse over the six skill icons for
about 5 seconds (nothing is clicked) and reads the info box the game shows. From that it decides the order
and when to press each skill: skills that make the target take more damage first, then damage over time,
then the rest; a heal only when HP is low; a skill that costs HP only while you can afford it; the real
cooldowns from the game. `skills` shows what it read, `rot` / `if` change it. Built in:
Lord of Order, Legion Revenant, Void Highlord, Verus DoomKnight, ArchPaladin, Chaos Avenger, StoneCrusher,
King's Echo, Lich, ArchFiend, Sovereign of Storms, Arcana Invoker, Shaman, Dragon of Time, Yami no Ronin.

Something not working? `check` (or `!aqw check` on Discord) says what and how to fix it.

## What it does

- **Skills**: rotation / priority / recorded modes, per-class profiles, switches profile when you change class
  (and makes one for a class it doesn't know yet),
  learns real cooldowns from the skill bar, HP/MP rules, potions, timed buffs, pause on low HP or death.
- **Screen reading** (screenshots + Windows OCR, no memory reading): HP/MP bars, target HP, kills (+AoE
  estimate), drop pop-ups and the drop box, inventory/bank counts, quest tracker, chat (zone / guild / whispers).
- **Drops**: per-hour and per-kill rates, item goals with time left, wanted-item alerts, first-ever drops,
  drop box filling up, **your own observed drop rates** per room (`rates`).
- **AQW Wiki** (`aqw_wiki.py`): when an item you don't have yet drops, it looks the item up and says
  **KEEP** (needed for your goals / end-game merges / quests) or **SKIP** (sells for gold, used nowhere).
  `wiki <item>`, `need <item>` (merge tree with what you have), `junk` (held items used nowhere).
  It only advises: you accept or decline drops yourself.
- **Discord**: webhook or bot alerts (death, disconnect, bag full, goals, wanted drops) with screenshots,
  summaries, a chat mirror (guild / local / whispers), and owner-only remote control (`!aqw start`, `pause`,
  `say`, `g`, `join`, `accept 2`, `decline all`, ...). Messages are short lines that read well on a phone.
- **Drop box**: `box`, `accept <item|number|all>`, `decline <item|number|all>` click the row's tick or cross
  for you - only when you ask.
- **Stats**: CSV log per session, `history`, `compare` (best class per room), skill-use hints.
- **Reading you can check**: numbers (drop amounts, quest progress) are read by each digit's shape,
  learned from your own game; `ocr` shows what was corrected, with pictures in `logs/ocr_samples/`,
  and `ocr undo` forgets the shapes behind a wrong fix.
- **Runs for hours**: a crash is written to `logs/crash.txt`, told on Discord and the helper starts again
  (paused, at most 3 times an hour); `status` shows its memory and OCR speed, with a warning if they climb.
- Runs under a small supervisor so `restart` reloads the code in the same window.

## Updating

The helper tells you when a new release is out (also on Discord). Type `update` (or `!aqw update`):
it downloads the release, checks it against the release's `SHA256SUMS.txt`, installs it and restarts.
Your settings and logs stay as they are. `update auto on` does it by itself at start.

## Requirements

- Windows 10 / 11, the AQW desktop launcher (Artix Games Launcher)
- Any screen size and Windows display scaling: the game window can be any size from 960x550 up (small
  windows are enlarged before OCR; tested at 1920x1094, 1600x912, 1280x730 and 960x550); everything is
  measured on the game's own 960x550 stage and scaled.
- Only to run from source: Python 3.12 or newer (tested on 3.14). Standard library only - nothing to
  `pip install`.

## Run from source

1. Put `auto_skills.py` and `aqw_wiki.py` in one folder.
2. Open the game, then in that folder run:

   ```powershell
   python .\auto_skills.py LR bg
   ```

   `LR` = the profile to start with (it switches to your in-game class anyway), `bg` = send keys while the game
   is in the background, `nogui` = no control window.
3. Press **F8** to start / pause, **F9** to quit. Type `help` in the terminal for every command
   (also in [docs/COMMANDS.md](docs/COMMANDS.md)).

Your settings are saved in `screen_settings.json` next to the script (see `screen_settings.example.json`
for all options). That file holds your Discord webhook / bot token: **never upload it** (it is in `.gitignore`).

## Discord

See [docs/DISCORD.md](docs/DISCORD.md). Short version: `webhook <url>` for alerts, or
`discordbot <bot token> <channel id>` and then `discordbot pair` so only you can control it.

## Drop advice

See [docs/DROP_ADVICE.md](docs/DROP_ADVICE.md).

## For developers and AI agents

Read [AGENTS.md](AGENTS.md): how the code is laid out, the rules that must not be broken (ban-risk notice,
no detection evasion, nothing decided by the helper on its own, owner-only Discord control, no secrets),
and how to add a feature. Building the exe and releasing: [docs/BUILDING.md](docs/BUILDING.md).
Changes per version: [CHANGELOG.md](CHANGELOG.md).

## Tests

```powershell
python .\tests\run_all.py
```

No keys are sent and nothing is fetched from the internet while testing.

## Files it creates (not in this repo)

`screen_settings.json`, `skill_profiles.json`, `items.json`, `name_fixes.json`, `digit_glyphs.json`,
`wiki_cache.json`, `logs\`, `commands.txt`. All are ignored by `.gitignore`.

## Credits

Item data comes from the [AQW Wiki](http://aqwwiki.wikidot.com) (CC BY-SA). Pages are cached for 30 days and
fetched at most one every 2 seconds. AdventureQuest Worlds is a game by Artix Entertainment. This project is
not affiliated with them.
