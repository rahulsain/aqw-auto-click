# Drop advice from the AQW Wiki

When an item **you don't have yet** drops (not in your inventory or bank, never received before), the helper
looks it up on the AQW Wiki and prints, for example:

```
[drop check] Hollow Soul: KEEP - end-game use: Shadowrealm Merge, Undead Legion Merge (1 merge, 6 shops, 9 quests) - accept it in the drop box
[drop check] Brutal Battle Blades: SKIP - sells for 250 gold, no merge or quest use on the wiki - you can decline it in the drop box
```

With `dropadvice discord` (the default) the same goes to Discord, grouped, at most once a week per item.

| Verdict | Meaning |
|---|---|
| KEEP (goal) | on your wanted list, an item goal, or a material for a `wiki goal` |
| KEEP (end-game) | used in a merge / shop / quest whose name matches an end-game word (Legion, Nulgath, Ultra, Forge, ...) |
| KEEP | used in some merge, shop or quest |
| MAYBE | rare / seasonal / special offer; gear worth keeping (AC, rare drop, merged / bought / quest
reward); potions and scrolls; quest rewards you only get once |
| SKIP | a common item used nowhere on the wiki (and what it sells for) - `junk` and `decline skip` only use these |
| ? | no wiki page, or several pages share the name |
| ? | no wiki page found (misread name?) |

Commands: `wiki <item>`, `wiki goal add <item>`, `wiki endgame add|remove <words>`, `need <item>`, `junk`,
`rates [days] [item]`, `dropadvice off|on|discord`, `wiki on|off`. The same exist in Discord as `!aqw ...`.

The wiki does not list drop rates, so `rates` shows **your own** rates from your logs: per 100 kills,
1 in N kills and per hour, per room.

It only gives advice: it never clicks accept or decline for you.
