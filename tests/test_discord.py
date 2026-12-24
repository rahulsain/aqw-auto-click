"""Discord payloads + ping command. Nothing is sent."""
import json, sys
sys.path.insert(0, sys.argv[1])
import auto_skills as a
P = a.Path(sys.argv[2])
a.HERE = P; a.PROFILES_FILE = P / "dc_profiles.json"; a.SETTINGS_FILE = P / "dc_settings.json"; a.LOG_DIR = P / "dc_logs"
for f in ("dc_profiles.json", "dc_settings.json"):
    (P / f).unlink(missing_ok=True)
m = a.discord_mention
assert m("123456789012345678") == ("<@&123456789012345678>", {"parse": [], "roles": ["123456789012345678"]})
assert m("<@&123456789012345678>")[0] == "<@&123456789012345678>"
assert m("user:42424242")[0] == "<@42424242>" and m("<@!42424242>")[0] == "<@42424242>"
assert m("@here") == ("@here", {"parse": ["everyone"]}) and m("everyone")[0] == "@everyone"
assert m("") == ("", {"parse": []}) and m("@admin") == ("", {"parse": []})   # a name can't ping
sent = []
a.notify = lambda url, body, done=None: sent.append(body)
app = a.App("YML")
app.settings["sound"] = False
app.settings["alert_screens"] = False   # screenshots are tested in test_features
a.notify_file = lambda *x, **k: None
app.settings["webhook"] = "https://example.invalid/hook"
app.stats.kills = 12
app.stats.drops = {"Hollow Soul": {"count": 5, "qty": 20}, "DoomCoin": {"count": 2, "qty": 3}}
app.current_map = "maul"
app.alert("wanted", "WANTED drop: Sword of Creation - accept it in the drop box!")
body = sent[-1]
assert body["content"] == "" and body["allowed_mentions"] == {"parse": []}        # no ping set: nobody pinged
e = body["embeds"][0]
assert e["title"].endswith("Wanted drop!") and e["color"] == 0xF1C40F and "Sword of Creation" in e["description"]
f = {x["name"]: x["value"] for x in e["fields"]}
assert f["Class"] == "Yami no Ronin" and f["Room"] == "maul" and "12 kills" in f["Run"], f
assert f["Top drops"].startswith("Hollow Soul x20") and "Deaths" not in f, f
app.on_command("ping 987654321098765432")
assert app.settings["discord_ping"] == "987654321098765432" and "<@&987654321098765432>" in app.last_msg
assert a.load_json(a.SETTINGS_FILE)["discord_ping"] == "987654321098765432"
app.alert("death", "You died. Paused.")
body = sent[-1]
assert body["content"] == "<@&987654321098765432>" and body["allowed_mentions"]["roles"] == ["987654321098765432"]
assert body["embeds"][0]["title"].endswith("You died")
app.on_command("ping @admin")                                    # rejected, setting kept
assert app.settings["discord_ping"] == "987654321098765432"
app.on_command("webhook test")
assert sent[-1]["embeds"][0]["title"].endswith("Test message")
app.on_command("ping off")
assert app.settings["discord_ping"] == ""
json.dumps(body)

# wanted: a new drop alerts (and pings); the same item just sitting in the drop box doesn't
def scr(box=(), notices=()):
    return {"notices": list(notices), "dropbox": list(box), "inventory": None, "bank": None, "info": None, "chat": [],
            "chat_slow": False, "quests": None, "xp": None, "gold": [], "cooldowns": {}, "inv_space": None,
            "bank_space": None, "joined": None, "disconnect": False, "dead_text": False}
app.on_command("ping 123456789012345678")
app.on_command("want DoomCoin")

n0 = len(sent)
for _ in range(2):
    app.on_screen(scr([("DoomCoin", 12)]))         # already there at start: no alert
app.items.box_settled = True
assert len(sent) == n0, sent[n0:]
for _ in range(6):
    app.wanted_seen.clear()
    app.on_screen(scr([("DoomCoin", 12)]))         # still sitting there: no alert, ever
assert len(sent) == n0
app.on_screen(scr([("DoomCoin", 13)])); app.on_screen(scr([("DoomCoin", 13)]))   # +1: alert
assert len(sent) == n0 + 1 and "DoomCoin" in sent[-1]["embeds"][0]["description"], sent[n0:]
assert sent[-1]["content"] == "<@&123456789012345678>" and "x13" in sent[-1]["embeds"][0]["description"]
app.on_screen(scr([("DoomCoin", 13)]))
assert len(sent) == n0 + 1
app.wanted_seen.clear()
app.on_screen(scr([("DoomCoin", 13)], [("DoomCoin", 13, "resource")]))   # accepted: pop-up = new item
assert len(sent) == n0 + 2 and "added to your items" in sent[-1]["embeds"][0]["description"]
print("DISCORD TESTS PASSED")
