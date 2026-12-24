# Terminal commands

Type these in the helper's terminal (or write them into `commands.txt`).

```
Quick start (all you need to play):
  F8                       start / pause pressing skills (F9 quits)
  check                    is everything working? one line per part, with a fix for each problem
  class NAME | list        pick a setup by hand (it follows your in-game class by itself)
  skills read              reads each skill's info box in the game: real cooldowns + when to press each
                           (a class without a built-in setup does this by itself)
  autotune                 or fight yourself for a minute: it builds the order from how you play
Everything below is optional.

Commands (everything is also in the control window's tabs):
 Fighting
  rot 5 4 2 3 1            skill order              gap 1.2          seconds between presses
  mode rotation|priority|recorded                   speed 1.2        replay speed (recorded mode)
  opener 4 5 | opener clear       keys used in order when a new target appears
  execute 2 1 | execute clear     priority list once the target's HP is low;  executebelow 20
  boss 3 4 5 2 1 | boss clear     priority list once a fight lasts long (bosses);  bossafter 8 (seconds)
  cd 2=6 4=12 | cd clear | cd learned               cooldowns (used when the skill bar can't be read)
  cd reset                 undo cooldowns raised after missed presses (they also drift back by themselves)
  if 5 mp>50 thp>30 | if 3 after4 | if 2 every30 | if 5 once | if 3 clear | if clear
  if 5 cycle8 (after 8 other skill presses)  | if 5 since4>15 (15s+ after skill 4)
  guide | guide reset      show the class guide note / reset this class to the guide order
  skills | skills read | skills apply | skills auto on|off   what each skill does (from its info box in
                           the game: mana, real cooldown, HP cost, targets) and the order / rules decided from it
  smart on|off | smartgap 0.5     press as soon as the skill bar shows a skill ready
  autotune [seconds]       watch you play, then build the order + real cooldowns for this class
  rec [seconds] | stop     record your rotation for replay
 Reading the game
  hp | calib show          HP, MP, target, which skills are ready / where the bars were found
  skillbar on|off   notarget attack|wait|skills   targetalert 30   autoclass on|off   whatclass
  drops on|off | drops     read item pop-ups / list what dropped
 Safety, consumables, limits
  potion 6 40 [30] | potion off       HP potion        mppotion 7 25 [30] | mppotion off
  buff 8 10m | buff 8 off | buff list  press a key on a timer (elixirs, scrolls)
  pausehp 20   manasave 20 60 | manasave off   timer 30m | timer off   killgoal 200 | killgoal off
  itemgoal Bonecastle Token 50 | itemgoal Bonecastle Token off | itemgoal off
  drops                    this session: got, per hour, per kill, drop box, have, goal + time left
  items [name]             what you have (read when your inventory / bank is open in the game)
  pace | pace reset        extra wait added when the game says 'slow down'
  want Blinding Light of Destiny | want <name> off | want list     beep + message when it drops
  box                      the drop box as a numbered list (with keep/skip from the wiki)
  dropreactions on|off     '!aqw box' also posts one message per item: tap ✅ accept / ❌ decline
  accept <item> | accept 2 | accept 1,3 | accept all      click the tick on those drop box rows
  decline <item> | decline 2 | decline all (then: decline all yes)   click the cross (can't be undone)
  decline skip             decline only the items the wiki marks SKIP (Discord: tap 🧹 under '!aqw box')
  value                    what the drop box sells for (wiki sellback)
  where <item>             where it drops (AQW Wiki) + the room/class that got it fastest for you
                           (the game comes to the front while clicking, then your window gets focus back)
  quests                   quest tracker progress, rate, time left (open the tracker in the game)
  invmargin 3              warn when this few bag spaces are left
  ondeath wait|pause       wait until you're back alive (default) or pause
  noprogress 10 | noprogress off     pause + alert after 10 min without kills/drops
  disconnectpause on|off   pause + alert on a disconnect / server screen
  cds | learncd on|off     real cooldowns read from the skill bar (kept in the setup automatically)
  verifypress on|off       check each press shows up on the skill bar (retry once, warn if keys get lost)
  mapprofile ultradage LR-ULTRA | mapprofile ultradage off | mapprofiles     setup per room
 Alerts & info
  sound on|off | sound test   volume 0-100   soundevent drop|kill|goal|death|lowhp|notarget|class on|off   sounds
  webhook <discord url> | webhook off | webhook test   stats   report   history [days]
  ping <role id> | @here | @everyone | user:<id> | off   who Discord alerts ping
  summary 60 | summary off | summary now    Discord summary every 60 min (kills, drops, goals - no ping)
  discordbot <bot token> <channel id> | discordbot off   answer '!aqw ...' typed in that channel ('!aqw help')
  (no webhook? the bot posts everything itself - it needs Send Messages, Embed Links, Attach Files)
  discordbot pair | discordbot owner <user id>|off   only your Discord account may use '!aqw' (needed for pause/quit)
  alertscreens on|off      attach a game screenshot to death / disconnect / bag full / goal alerts
  chatmirror off|all|guild|local|whispers   game chat to Discord; mix them: chatmirror guild whispers
  chatlog                  the last chat lines read (who said what, which channel)
  watch | watch add <word> | watch remove <word> | watch off | watch name <you>   chat lines with your
                           name or a word ping you on Discord (even with the mirror off)
  resetreminder 15 | off   Discord note before the daily reset (midnight server time, US Eastern)
  week | week on|off       your last 7 days; posted to Discord every Sunday evening
  restart                  close cleanly (summary saved, Discord told) and start again in this window
  version | update check   your version / is a newer one on GitHub?
  update | update auto on|off   download the newest release (checked against its SHA256), install, restart
  status                   running/paused, reads per minute, CPU, memory, presses seen, bag, chat, Discord
  cdcheck [seconds]        measure every skill's real cooldown while you fight (default 120s), then compare
  cds                      cooldowns measured so far vs this setup
  (stuck on guild chat? '!aqw say' switches back first; in game type '/say ' with a space)
  firstdrop on|off         alert when an item drops that you never had before
 Drops & the AQW Wiki (advice only - you accept / decline drops yourself)
  wiki <item>              what it is, where it's used, keep/skip advice, your drop rate
  wiki | wiki on|off       status / look-ups on or off (pages cached 30 days in wiki_cache.json)
  dropadvice off|on|discord  keep/skip hint when an item you don't have yet drops (discord = also post)
  wiki goal add <item> | wiki goal remove <item> | wiki goals   e.g. wiki goal add Void Highlord (Class)
  wiki endgame add|remove <words> | wiki endgame reset           words that mark end-game merges / shops
  need <item>              merge materials for an item (from the wiki), with what you have
  junk                     held items the wiki says are used nowhere (sell them yourself)
  rates [days] [item]      your own drop rates per room: per 100 kills, 1 in N kills, per hour
  hints                    skills that sit unused (order / rule advice)   downtime   time without a target
  compare [days]           which class farms each room best (kills incl. AoE, drops per hour)
  check | doctor           check everything the script needs, with a fix for each problem
  ocr | ocr forget | ocr samples on|off   how well the screen is read: corrections per area, learned
                           digit shapes, pictures of corrected spots in logs/ocr_samples
  ocr undo                 a number was changed wrongly: forget the digit shapes behind the last change
  why                      for each skill: icon ready?, cooldown done?, rules ok?, last used
  trace [seconds] | off    log every skill decision (and why) to logs/trace.txt (default 60s)
                           (any command can also be written to commands.txt next to the script)
 Profiles & keys
  class NAME   new NAME   list   show   save   export [NAME]   import <file or code>
  send focus|bg|bgchar     hotkey toggle F5 | hotkeys     keymap 1=q 2=w | keymap clear
  window compact|dark|overlay|topmost|mini on|off | window alpha 0.85   (mini = small info strip)
  start | pause | toggle | help | quit
```
