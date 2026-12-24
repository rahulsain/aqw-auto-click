# Discord

## Alerts with a webhook (simplest)

1. Discord channel -> Edit Channel -> Integrations -> Webhooks -> New Webhook -> Copy Webhook URL.
2. In the helper: `webhook <url>`, then `webhook test`.
3. `ping <role id>` (or `@here`, `user:<id>`, `off`) chooses who alerts ping.

## The `!aqw` bot (alerts + commands from your phone)

1. https://discord.com/developers/applications -> New Application -> Bot -> Reset Token (copy it).
   Turn on **Message Content Intent**.
2. OAuth2 -> URL Generator: scope `bot`; permissions **View Channel, Send Messages, Embed Links,
   Attach Files, Read Message History, Add Reactions**. Open the URL and add the bot to your server.
3. Discord settings -> Advanced -> Developer Mode on. Right-click the channel -> Copy Channel ID.
4. In the helper: `discordbot <token> <channel id>`, then `discordbot pair` and type `!aqw pair` in the channel.
   Only the paired account can control the helper.

With a bot set up the webhook is optional: the bot posts everything itself.

`!aqw help` lists everything: summary, drops, box, value, quests, goals, status, shot, hints, compare,
history, week, wiki, where, need, junk, rates, chat, ocr, check, skills, version; owner only: start (resume), pause, restart,
quit, update, ocr undo, skills read, want, goal, say, g, join, w, r, watch, mirror, advice, accept, decline.

## Updates

When a new release is out the bot says so once. `!aqw update` (owner) downloads it, checks it against the
release's SHA256SUMS.txt, installs it and restarts the helper. `!aqw version` shows what you have.

## Crashes and long sessions

If the helper stops with an error, the bot posts "Helper crashed" with the error line; the helper starts
again by itself, **paused** (`!aqw start` to go on). After 3 crashes in an hour it stays off. If memory or
OCR read time keeps climbing over a long session, the bot says so once; `!aqw restart` clears it.

## Drop box from your phone

`!aqw box` shows the drop box as a numbered list (with keep/skip from the wiki). Then:

- `!aqw accept 2`, `!aqw accept 1,3`, `!aqw accept Hollow Soul`, `!aqw accept all`
- `!aqw decline 3`, `!aqw decline all` (asks first: confirm with `!aqw decline all yes`)
- `!aqw decline skip` declines only the items the wiki marks SKIP (never a wanted item)
- `!aqw value` shows what the box sells for (wiki sellback) and the items worth the most

Or just tap: after the list, the bot posts one small message per item (up to 10) with ✅ and ❌ under it,
and one more for everything (✅ accept all, 🗑️ decline all - it asks you to tap ❌ to confirm,
🧹 decline only the SKIP items). Only your
paired account's taps count; the bot checks every 10 seconds, edits the message to say what happened and removes
it a minute and a half later. New drops that the wiki advice covers get the same ✅ / ❌ message.
`dropreactions off` turns the item messages off.

The helper hovers the row, finds its tick or cross and clicks it. The game comes to the front for a moment
(background clicks don't reach it), then your window gets focus back. It only clicks when you ask.

## Chat mirror

`!aqw mirror all`, `off`, `guild`, `local`, `whispers`, or a mix: `!aqw mirror guild whispers`.
Colours as in the game: 🟢 guild, 🔵 local, 🟣 whisper.

- `!aqw w <name> <text>` whispers (a name with spaces: `!aqw w super space alot > hi`), `!aqw r <text>` replies
  to the last whisper.
- `!aqw watch add desolich` pings you when a chat line says that word, even with the mirror off. Your
  character's name always pings; it's read from the top left of the game (or `watch name <you>`).

## Reminders

- `resetreminder 15` posts a note 15 minutes before the daily reset (midnight server time, US Eastern).
- Every Sunday evening the bot posts your week: time played, kills, best farms, top drops, goal items
  (`!aqw week` any time, `week off` to stop it).
- `!aqw where <item>` shows where an item drops (AQW Wiki) and which room and class got it fastest for you.

Keep your token private. If it ever leaks, reset it in the developer portal.
