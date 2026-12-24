"""Discord reactions on drop box items: a fake Discord server, a fake drop box (no clicks reach the game,
nothing is posted to a real channel)."""
import os
import sys
import urllib.parse

sys.path.insert(0, sys.argv[1])
out = sys.argv[2]
os.environ["AQW_HELPER_OFFLINE"] = "1"
import auto_skills as a

P = a.Path(out)
a.HERE = P
a.PROFILES_FILE = P / "rx_profiles.json"
a.SETTINGS_FILE = P / "rx_settings.json"
a.LOG_DIR = P / "rx_logs"
for f in ("rx_profiles.json", "rx_settings.json", "items.json", "wiki_cache.json", "discord_reacts.json"):
    (P / f).unlink(missing_ok=True)
a.LOG_DIR.mkdir(exist_ok=True)
os.environ.pop(a.CHILD_ENV, None)

OWNER, BOT, OTHER = "42", "99", "7"


class FakeDiscord:
    def __init__(self):
        self.msgs: dict[str, dict] = {}       # id -> {"content", "embeds", "reactions": {emoji: [user ids]}}
        self.next = 1000
        self.calls = []

    def add_user_msg(self, text, user=OWNER):
        self.next += 1
        mid = str(self.next)
        self.msgs[mid] = {"id": mid, "content": text, "author": {"id": user, "username": "me"}, "reactions": {}}
        return mid

    def view(self, mid):
        m = self.msgs[mid]
        return {"id": mid, "content": m.get("content", ""), "author": m.get("author", {"id": BOT, "bot": True}),
                "reactions": [{"emoji": {"name": e}, "count": len(u), "me": BOT in u}
                              for e, u in m["reactions"].items() if u]}

    def __call__(self, method, path, token, body=None):
        self.calls.append((method, path))
        path, _, query = path.partition("?")
        parts = path.strip("/").split("/")
        q = dict(urllib.parse.parse_qsl(query))
        if method == "GET" and parts[-1] == "messages":
            ids = sorted(self.msgs, key=int)
            if "after" in q:
                ids = [i for i in ids if int(i) > int(q["after"])]
                return 200, [self.view(i) for i in ids[:int(q.get("limit", 50))]], {}
            return 200, [self.view(i) for i in reversed(ids[-int(q.get("limit", 50)):])], {}
        if method == "POST" and parts[-1] == "messages":
            self.next += 1
            mid = str(self.next)
            self.msgs[mid] = {"id": mid, "content": body.get("content", ""), "embeds": body.get("embeds", []),
                              "reactions": {}, "author": {"id": BOT, "bot": True}}
            return 200, {"id": mid}, {}
        if "reactions" in parts:
            mid = parts[parts.index("messages") + 1]
            emoji = urllib.parse.unquote(parts[parts.index("reactions") + 1])
            if mid not in self.msgs:
                return 404, None, {}
            if method == "PUT":
                self.msgs[mid]["reactions"].setdefault(emoji, []).append(BOT)
                return 204, None, {}
            if method == "GET":
                return 200, [{"id": u} for u in self.msgs[mid]["reactions"].get(emoji, [])], {}
        if parts[-2] == "messages":
            mid = parts[-1]
            if mid not in self.msgs:
                return 404, None, {}
            if method == "PATCH":
                self.msgs[mid]["content"] = body["content"]
                return 200, {"id": mid}, {}
            if method == "DELETE":
                del self.msgs[mid]
                return 204, None, {}
            if method == "GET":
                return 200, self.view(mid), {}
        return 400, None, {}

    def tap(self, mid, emoji, user=OWNER):
        self.msgs[mid]["reactions"].setdefault(emoji, []).append(user)

    def untap(self, mid, emoji, user=OWNER):
        self.msgs[mid]["reactions"][emoji].remove(user)


api = FakeDiscord()
app = a.App("LR")
app.settings.update({"sound": False, "bot_token": "t", "bot_channel": "c", "bot_owner": OWNER, "webhook": ""})
app.REACT_ITEMS = 3
box = {"Frigid Flame Sword": 8, "Brutal Battle Blades": 113, "Battleon Banners Clue": 100, "Evolved Frogzard": 19}
acted = []


def fake_drop_action(action, targets, limit=40):
    if targets is None:
        done = list(box.items())
        box.clear()
    else:
        done = []
        for t in targets:
            n = next((n for n in box if a.drop_row_match(t, n)), None)
            if n:
                done.append((n, box.pop(n)))
        if not done:
            return [], f"'{targets[0]}' isn't in the drop box"
    acted.append((action, [n for n, _ in done]))
    return done, None


app.drop_action = fake_drop_action
app.drop_rows_now = lambda: [(n, q, (383, 377 + 21 * i, 500, 386 + 21 * i)) for i, (n, q) in enumerate(box.items())]
app.time_sleep = None
a.time.sleep = lambda s: None          # no waiting between fake API calls
app.bot_after = "0"

# !aqw box -> the numbered list, then 3 item messages + the 'all' message, each with reactions
api.add_user_msg("!aqw box")
app.bot_check(api)
bot_msgs = [m for m in api.msgs.values() if m["author"].get("bot")]
assert len(bot_msgs) == 5, [m["content"] for m in bot_msgs]
assert bot_msgs[0]["embeds"] and "4 waiting" in bot_msgs[0]["embeds"][0]["title"]
assert "Tap" in bot_msgs[0]["embeds"][0]["footer"]["text"]
items = [mid for mid, m in app.react_msgs.items() if m["kind"] == "item"]
alls = [mid for mid, m in app.react_msgs.items() if m["kind"] == "all"]
assert len(items) == 3 and len(alls) == 1, app.react_msgs
assert api.msgs[items[1]]["content"] == "\U0001F4E6 **Brutal Battle Blades** \u00d7113", api.msgs[items[1]]["content"]
assert set(api.msgs[items[0]]["reactions"]) == {"\u2705", "\u274C"}
assert "4 items" in api.msgs[alls[0]]["content"] and "1 more not shown" in api.msgs[alls[0]]["content"]
assert set(api.msgs[alls[0]]["reactions"]) == {"\u2705", "\U0001F5D1\ufe0f"}
assert (P / "discord_reacts.json").exists()

# somebody else's tap does nothing
api.tap(items[1], "\u2705", OTHER)
app.bot_check(api)
assert not acted
# the owner taps the cross on Brutal Battle Blades -> declined, message edited
api.tap(items[1], "\u274C")
app.bot_check(api)
assert acted == [("decline", ["Brutal Battle Blades"])], acted
assert api.msgs[items[1]]["content"] == "\u274C Declined **Brutal Battle Blades** \u00d7113"
app.bot_check(api)
assert len(acted) == 1                                      # the same tap isn't used twice
# tick on the first item -> accepted
api.tap(items[0], "\u2705")
app.bot_check(api)
assert acted[-1] == ("accept", ["Frigid Flame Sword"]) and "Accepted" in api.msgs[items[0]]["content"]
# decline all: the bin asks first, then the cross does it
api.tap(alls[0], "\U0001F5D1\ufe0f")
app.bot_check(api)
assert len(acted) == 2 and "Decline everything?" in api.msgs[alls[0]]["content"]
assert "\u274C" in api.msgs[alls[0]]["reactions"]
api.tap(alls[0], "\u274C")
app.bot_check(api)
assert acted[-1][0] == "decline" and sorted(acted[-1][1]) == ["Battleon Banners Clue", "Evolved Frogzard"], acted
assert api.msgs[alls[0]]["content"].startswith("\u274C Declined 2 items")
assert api.msgs[items[2]]["content"].endswith("declined") and "~~" in api.msgs[items[2]]["content"]
# handled messages are removed after a while
for m in app.react_msgs.values():
    m["done_at"] -= 1000
app.bot_check(api)
assert not app.react_msgs and all(mid not in api.msgs for mid in items + alls)

# a new '!aqw box' removes the previous item messages
box.update({"A": 1, "B": 2})
api.add_user_msg("!aqw box")
app.bot_check(api)
first = [mid for mid, m in app.react_msgs.items() if m["kind"] == "item"]
api.add_user_msg("!aqw box")
app.bot_check(api)
assert all(mid not in api.msgs for mid in first) and len(app.react_msgs) == 3

# messages left by an earlier run are removed on the first look
app2 = a.App("LR")
app2.settings.update({"sound": False, "bot_token": "t", "bot_channel": "c", "bot_owner": OWNER})
left = list(app.react_msgs)
assert app2.react_old == left
app2.bot_after = "0"
app2.bot_check(api)
assert all(mid not in api.msgs for mid in left)

# new-drop advice: a drop box item gets its own message with reactions
app.react_msgs.clear()
app.wiki = None
page = {"title": "Hollow Soul", "url": "https://aqwwiki.wikidot.com/hollow-soul-misc", "used_merge": ["X"],
        "used_shops": [], "used_quests": [], "required_for": [], "tags": [], "badges": []}
import aqw_wiki
app.wiki = aqw_wiki.Wiki(None, fetch=lambda u: (0, ""), gap=0)
app.say = lambda m: None
app.give_advice("Hollow Soul", page, "box")
assert app.react_queue and "tap" in app.react_queue[0]["text"]
box.clear()
box["Hollow Soul"] = 5
app.bot_check(api)
adv = [mid for mid, m in app.react_msgs.items() if m["name"] == "Hollow Soul"]
assert adv and "KEEP" in api.msgs[adv[0]]["content"] and "\u2705" in api.msgs[adv[0]]["reactions"]
api.tap(adv[0], "\u2705")
app.bot_check(api)
assert acted[-1] == ("accept", ["Hollow Soul"]) and "Accepted **Hollow Soul** \u00d75" in api.msgs[adv[0]]["content"]
# a popup drop (already received) gets no reactions
app.give_advice("Void Aura", dict(page, title="Void Aura"), "popup")
assert not app.react_queue

# not paired / turned off: no item messages
app.settings["drop_reactions"] = False
box.update({"C": 3, "D": 4})
posted = []
app.post = lambda body, png=None, done=None, reply_to=None: posted.append(body)
n_before = len(api.msgs)
api.add_user_msg("!aqw box")
app.bot_check(api)
assert len(api.msgs) == n_before + 1 and len(posted) == 1   # only the list, no item messages
assert "Tap" not in posted[0]["embeds"][0]["footer"]["text"]

(P / "discord_reacts.json").unlink(missing_ok=True)   # other test files share this folder
print("REACTION TESTS PASSED")
