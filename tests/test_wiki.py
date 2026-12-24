"""AQW Wiki drop advice (offline: pages below copy the wiki's layout), goal trees, junk, drop rates,
and chat misread fixes. Nothing is fetched from the internet and no keys are sent to the game."""
import contextlib
import io
import os
import sys

sys.path.insert(0, sys.argv[1])
out = sys.argv[2]
os.environ["AQW_HELPER_OFFLINE"] = "1"
import auto_skills as a
import aqw_wiki as w

P = a.Path(out)


def page(title, body, tags):
    return (f'<html><div id="page-title">{title}</div><div id="page-content">{body}</div>'
            f'<div class="page-tags"><span>' + "</span><span>".join(f'<a href="/system:page-tags/tag/{t}">{t}</a>'
                                                                   for t in tags) + "</span></div></html>")


ADS = "<script>window['nitroAds'].createAd('x', {});</script>"
PAGES = {
    "hollow-soul": page("Hollow Soul", """<p>Hollow Soul usually refers to:</p>
<p><strong>Misc. Items</strong></p><ul><li><a href="/hollow-soul-misc">Hollow Soul (Misc)</a></li></ul>
<p><strong>Monsters</strong></p><ul><li><a href="/hollow-soul-monster">Hollow Soul (Monster)</a></li></ul>""",
                        ["disambiguation"]),
    "hollow-soul-misc": page("Hollow Soul (Misc)", """<img src="https://x/local--files/image-tags/aclarge.png" />
<p><strong>Locations:</strong></p><ul><li><a href="/shadow-realm">Shadow Realm</a></li></ul>
<p><strong>Price:</strong> N/A</p>
<p><strong>Sellback:</strong> 0 AC<br /><strong>Type:</strong> Resource<br />
<strong>Description:</strong> Keep ahold of this to make items in the Shadowrealm Merge shop.<br />
<strong>Notes:</strong></p>
<ul><li>Stacks up to 6,000.</li>
<li>Used in the following quests:<ul><li>'<a href="/lae-s-quests#a">A Dark Knight</a>'</li>
<li>'<a href="/x-quests">Trial of the Vessel (Weekly Quest)</a>' <img src="https://x/local--files/image-tags/legendsmall.png" /></li></ul></li>
<li>Used to merge <a href="/hollowborn-shields-of-vindication">Hollowborn Shields of Vindication</a>.</li>
<li>Used to merge items in the following shops:<ul><li><a href="/shadowrealm-merge">Shadowrealm Merge</a></li>
<li><a href="/undead-legion-merge">Undead Legion Merge</a></li></ul></li></ul>
<p>Thanks to someone.</p><p>Get this item in our free web game at www.AQ.com!</p>""" + ADS,
                             ["0ac", "ac", "drop", "mergeitem", "misc", "questitem"]),
    "brutal-battle-blades": page("Brutal Battle Blades", """<p><strong>Locations:</strong></p>
<ul><li><a href="/battleon-town">Battleon Town</a></li></ul><p><strong>Price:</strong> N/A</p>
<p><strong>Dropped by:</strong></p><ul><li><a href="/frogzard">Frogzard</a></li>
<li><a href="/frostval-zard">Frostval Zard</a> <img src="https://x/local--files/image-tags/seasonalsmall.png" /></li></ul>
<p><strong>Sellback:</strong> 250 Gold<br /><strong>Rarity:</strong> Weird Rarity<br />
<strong>Description:</strong> Two swords.<br /><strong>Notes:</strong></p>
<ul><li>Also see:<ul><li><a href="/brutal-battle-blade">Brutal Battle Blade</a>.</li></ul></li></ul>""",
                                 ["drop", "sword"]),
    "void-highlord-class": page("Void Highlord (Class)", """<p><strong>Location:</strong>
<a href="/void-highlord-merge-shop">Void Highlord Merge Shop</a></p><p><strong>Price:</strong> N/A</p>
<p><strong>Merge the following:</strong></p><ul>
<li><a href="/roentgenium-of-nulgath">Roentgenium of Nulgath</a> x15</li>
<li><a href="/void-crystal-a">Void Crystal A</a> x1</li></ul>
<p><strong>Sellback:</strong> 0 AC<br /><strong>Description:</strong> Only the strongest.<br /></p>
<p><strong>Skills:</strong></p><p><strong>Description:</strong> a skill text</p>""", ["0ac", "class"]),
    "void-crystal-a": page("Void Crystal A", """<p><strong>Merge the following:</strong></p><ul>
<li><a href="/tainted-gem">Tainted Gem</a> x200</li><li><a href="/bag-of-dirt">Bag of Dirt</a> x200</li></ul>
<p><strong>Sellback:</strong> 0 AC</p>""", ["0ac"]),
    "roentgenium-of-nulgath": page("Roentgenium of Nulgath", "<p><strong>Sellback:</strong> 0 AC</p>"
                                   "<ul><li>Used to merge <a href='/void-highlord-class'>Void Highlord (Class)</a>.</li></ul>",
                                   ["0ac", "mergeitem"]),
    "tainted-gem": page("Tainted Gem", "<p><strong>Sellback:</strong> 0 AC<br /><strong>Type:</strong> Resource</p>",
                        ["0ac", "mergeitem"]),
    "bag-of-dirt": page("Bag of Dirt", "<p><strong>Sellback:</strong> 0 AC</p>", ["0ac"]),
    "evolved-frogzard": page("Evolved Frogzard", """<img src="https://x/local--files/image-tags/rarelarge.png" />
<p><strong>Sellback:</strong> 250 Gold</p>""", ["drop", "pet", "rare"]),
}

# ---------- 1) page parsing ----------
hs = w.parse_page(PAGES["hollow-soul-misc"], "hollow-soul-misc")
assert hs["type"] == "Resource" and hs["sell_ac"] and hs["stack"] == 6000, hs
assert hs["used_quests"] == ["A Dark Knight", "Trial of the Vessel (Weekly Quest)"], hs["used_quests"]
assert hs["used_merge"] == ["Hollowborn Shields of Vindication"], hs["used_merge"]
assert hs["used_shops"] == ["Shadowrealm Merge", "Undead Legion Merge"], hs["used_shops"]
assert hs["badges"] == ["ac"], hs["badges"]                  # the small legend icon is a quest's, not the item's
bb = w.parse_page(PAGES["brutal-battle-blades"], "brutal-battle-blades")
assert bb["sell_gold"] == 250 and bb["dropped_by"] == ["Frogzard", "Frostval Zard"], bb
assert not (bb["used_merge"] or bb["used_quests"] or bb["badges"]), bb   # 'Also see' is not a use
vh = w.parse_page(PAGES["void-highlord-class"], "void-highlord-class")
assert [(r["name"], r["qty"]) for r in vh["requires"]] == [("Roentgenium of Nulgath", 15), ("Void Crystal A", 1)]
assert vh["desc"] == "Only the strongest.", vh["desc"]       # the first description, not a skill's
dis = w.parse_page(PAGES["hollow-soul"], "hollow-soul")
assert dis["disambiguation"] and w.pick_option(dis) == "hollow-soul-misc", dis

# ---------- 2) advice ----------
adv = w.advise(hs)
assert adv["verdict"] == "KEEP" and adv["level"] == "endgame" and "Shadowrealm Merge" in adv["why"], adv
assert w.advise(bb)["verdict"] == "SKIP" and "250 gold" in w.advise(bb)["why"], w.advise(bb)
ef = w.parse_page(PAGES["evolved-frogzard"], "evolved-frogzard")
assert w.advise(ef)["verdict"] == "MAYBE", w.advise(ef)
assert w.advise(bb, wanted=["brutal battle"])["level"] == "goal"
assert w.advise(w.parse_page(PAGES["bag-of-dirt"], "bag-of-dirt"), goal_items={"Bag of Dirt"})["level"] == "goal"
assert w.advise({"missing": True})["verdict"] == "?"
# gear, AC items, consumables and one-time quest rewards are never SKIP (junk would tell you to sell them)
def page(**k):
    base = {"title": "X", "tags": [], "badges": [], "used_merge": [], "used_shops": [], "used_quests": [],
            "required_for": [], "sell_gold": None, "sell_ac": False, "rarity": "", "type": ""}
    base.update(k)
    return base
v = lambda **k: w.advise(page(**k))["verdict"]
assert v(tags=["armor", "ac", "mergereward"], sell_ac=True, rarity="Artifact Rarity") == "MAYBE"   # a class's armor
assert v(tags=["armor", "drop"], sell_ac=True, rarity="1% Drop Rarity") == "MAYBE"                 # rare drop armor
assert v(tags=["helm", "mergereward", "shopitem"], sell_gold=2500, rarity="Awesome Rarity") == "MAYBE"
assert v(tags=["back", "wings", "mergereward"], sell_gold=625) == "MAYBE"
assert v(tags=["drop", "sword"], sell_gold=250, rarity="Awesome Rarity") == "SKIP"                 # a cheap common drop
assert v(tags=["drop", "pet"], sell_gold=250, rarity="Awesome Rarity") == "SKIP"
assert v(tags=["scroll", "useitem", "misc"], sell_gold=25, type="Item") == "MAYBE"                  # consumables
assert v(tags=["misc", "obtainedonce", "questreward"], sell_gold=2500, type="Note") == "MAYBE"      # map keys
assert v(tags=["misc", "questitem", "ac"], sell_ac=True, type="Resource") == "MAYBE"
assert v(tags=["disambiguation"]) == "?" and v(tags=["cutscene"]) == "?"
assert v(tags=["drop", "misc"], sell_gold=0, type="Note") == "SKIP"                                # a loose note
assert w.advise(hs, endgame=[])["level"] == "keep"          # no end-game words: still a merge resource
assert w.clean_name("Void Aura x 25") == "Void Aura" and w.slug("Lae's Wedding") == "lae-s-wedding"

# ---------- 3) cache, disambiguation, 404s, trees ----------
fetched = []


def fake_fetch(url):
    s = url.rsplit("/", 1)[-1]
    fetched.append(s)
    return (200, PAGES[s]) if s in PAGES else (404, "")


cache = P / "wiki_test_cache.json"
cache.unlink(missing_ok=True)
wk = w.Wiki(cache, fetch=fake_fetch, gap=0)
pg = wk.resolve("Hollow Soul", "resource")
assert pg["slug"] == "hollow-soul-misc" and fetched == ["hollow-soul-misc"], fetched   # resources try -misc first
pg = wk.resolve("Brutal Battle Blades")
assert pg["title"] == "Brutal Battle Blades"
fetched.clear()
assert wk.resolve("Nothing Like This")["missing"]
n_missing = len(fetched)
assert wk.resolve("Nothing Like This")["missing"] and len(fetched) == n_missing   # 404 remembered
t = wk.tree("Void Highlord (Class)")
assert t["found"] and t["items"]["Tainted Gem"] == 200 and t["items"]["Roentgenium of Nulgath"] == 15, t
assert (2, "Bag of Dirt", 200) in [tuple(x) for x in t["lines"]], t["lines"]
assert "Tainted Gem" in wk.goal_items(["Void Highlord (Class)"])
assert wk.should_post("Hollow Soul") and not wk.should_post("Hollow Soul x3")
wk.save()
wk2 = w.Wiki(cache, fetch=lambda u: (_ for _ in ()).throw(AssertionError("fetched again")), gap=0)
assert wk2.cached("Hollow Soul")["slug"] == "hollow-soul-misc"     # survives a restart, no fetching
assert wk2.resolve("Brutal Battle Blades")["sell_gold"] == 250
assert not wk2.should_post("Hollow Soul")
offline = w.Wiki(None, fetch=lambda u: (0, ""), gap=0)
assert offline.resolve("Void Aura") is None                        # wiki not reachable: no advice, no crash
summary = wk.summary(hs)
assert summary[0].startswith("Hollow Soul (Misc) (Resource)") and any("Merge shops (2)" in x for x in summary), summary

# ---------- 4) the helper: advice on new drops (owned items are skipped), commands ----------
a.HERE = P
a.PROFILES_FILE = P / "wk_profiles.json"
a.SETTINGS_FILE = P / "wk_settings.json"
a.LOG_DIR = P / "wk_logs"
for f in ("wk_profiles.json", "wk_settings.json", "items.json", "wiki_cache.json"):
    (P / f).unlink(missing_ok=True)
a.LOG_DIR.mkdir(exist_ok=True)
for f in a.LOG_DIR.glob("*"):
    f.unlink()
os.environ.pop(a.CHILD_ENV, None)
app = a.App("LR")
app.settings["sound"] = False
app.wiki = w.Wiki(P / "wiki_cache.json", fetch=fake_fetch, gap=0)
app.wiki.on_ready = app.advice_ready.put
posts = []
app.post = lambda body, png=None, done=None, reply_to=None: posts.append(body)
app.can_post = lambda: True
said = []
app.say = lambda m: said.append(m)
app.items.db["Tainted Gem"] = {"inv": None, "bank": 40, "max": None, "kind": "resource", "seen": "", "lifetime": 0}
app.items.session["Brutal Battle Blades"] = {"got": 0, "notices": 0, "dropped": 1, "kind": ""}
app.check_drop_advice([("Brutal Battle Blades", "box"), ("Tainted Gem", "box")], now=100.0)
import time as _t
for _ in range(100):                      # the page is fetched in the background
    if not app.advice_wait:
        break
    _t.sleep(0.02)
app.check_drop_advice([], now=105.0)
assert any("[drop check] Brutal Battle Blades: SKIP" in m and "decline" in m for m in said), said
assert not any("Tainted Gem" in m for m in said), said        # you already have 40 in the bank
assert len(posts) == 1 and "Brutal Battle Blades" in posts[0]["embeds"][0]["description"], posts
app.advice_out.append("x")
app.check_drop_advice([], now=110.0)
assert len(posts) == 1                                         # lines are grouped: one post per 10 s at most
app.advice_out.clear()
said.clear()
app.check_drop_advice([("Brutal Battle Blades", "box")], now=120.0)
assert not said                                                # once per session
app.settings["drop_advice"] = "on"                             # terminal only
app.items.session["Hollow Soul"] = {"got": 3, "notices": 1, "dropped": 0, "kind": "resource"}
app.items.db["Hollow Soul"] = {"inv": None, "bank": None, "max": None, "kind": "resource", "seen": "", "lifetime": 3}
app.check_drop_advice([("Hollow Soul", "popup")], now=130.0)  # received just now: not 'owned before'
for _ in range(100):
    if not app.advice_wait:
        break
    _t.sleep(0.02)
app.check_drop_advice([], now=150.0)
assert any("Hollow Soul: KEEP" in m for m in said) and len(posts) == 1, (said, posts)
assert app.short_advice("Brutal Battle Blades") == "skip"
assert "skip" in a.item_row_text({"name": "X", "kind": "", "got": 1, "per_hour": 0, "per_kill": 0, "pending": 0,
                                   "held": None, "max": None, "goal": None, "eta": None, "advice": "skip"})
app.settings["wiki_goals"] = ["Void Highlord (Class)"]
app.wiki.tree("Void Highlord (Class)")
assert app.wiki_advice("Bag of Dirt", app.wiki.resolve("Bag of Dirt"))["level"] == "goal"
lines = app.need_lines("Void Highlord (Class)")
assert lines[0].startswith("Void Highlord (Class)") and any("Tainted Gem x200 (have 40)" in x for x in lines), lines
lines = app.wiki_lines("Brutal Battle Blades")
assert lines[1].startswith("Advice: SKIP"), lines
app.items.db["Brutal Battle Blades"] = {"inv": 2, "bank": None, "max": None, "kind": "", "seen": "", "lifetime": 0}
assert any("Brutal Battle Blades x2 - sells for 250 gold" in x for x in app.junk_lines()), app.junk_lines()
assert "pages cached" in app.wiki_status() and any("Wiki:" in x for x in app.status_lines())
body, _ = app.bot_reply("!aqw wiki Brutal Battle Blades", {"id": "1"})
assert "SKIP" in body["embeds"][0]["description"], body
body, _ = app.bot_reply("!aqw need Void Highlord (Class)", {"id": "1"})
assert "Tainted Gem" in body["embeds"][0]["description"]
body, _ = app.bot_reply("!aqw advice off", {"id": "1"})       # no owner paired: refused
assert "Owner only" in body["embeds"][0]["title"] and app.settings["drop_advice"] == "on"
with contextlib.redirect_stdout(io.StringIO()):
    app.on_command("dropadvice off")
    app.on_command("wiki goal add Necrotic Sword of Doom")
    app.on_command("wiki endgame add Grim Lich")
assert app.settings["drop_advice"] == "off" and "Necrotic Sword of Doom" in app.settings["wiki_goals"]
assert "Grim Lich" in app.endgame_words()
said.clear()
app.check_drop_advice([("Evolved Frogzard", "box")], now=200.0)
assert not said                                                # advice off

# ---------- 5) drop rates from the logs ----------
log = a.LOG_DIR / "session_20261224_100000.csv"
rows = ["time,seconds,class,event,detail", "2026-12-24 10:00:00,0,LR,start,", "2026-12-24 10:00:00,0,LR,map,battleon"]
for i in range(1, 41):
    rows.append(f"2026-12-24 10:00:{i:02d},{i * 30},LR,kill,")
    if i % 10 == 0:
        rows.append(f"2026-12-24 10:00:{i:02d},{i * 30},LR,drop,Brutal Battle Blades +1 (drop box x1)")
rows.append("2026-12-24 10:20:00,1200,LR,summary,ran 0:20:00")
log.write_text("\n".join(rows) + "\n", encoding="utf-8")
rr = a.rate_rows(a.LOG_DIR, 30, "brutal")
assert len(rr) == 1 and rr[0]["qty"] == 4 and rr[0]["kills"] == 40 and abs(rr[0]["per100"] - 10.0) < 0.01, rr
assert abs(rr[0]["one_in"] - 10.0) < 0.01 and abs(rr[0]["per_hour"] - 12.0) < 0.01, rr
assert a.rate_lines(a.LOG_DIR, 30)[2].startswith("Brutal Battle Blades")
assert a.compare_rows(a.LOG_DIR, 30)                           # the compare table still works with item counts

# ---------- 6) chat misreads ----------
assert a.fix_chat_text("' can anyone help me in desolich-l, thank you") == "can anyone help me in desolich-1, thank you"
assert a.fix_chat_text("join desolich-I") == "join desolich-1"
assert a.fix_chat_text("ultradage-12O9 pls") == "ultradage-1209 pls"
for keep in ("haha chat-lol", "re-do it", "follow-up", "desolich-1234", "...anyone?"):
    assert a.fix_chat_text(keep) == keep, keep
m = a.chat_messages([("[Guild] [Safiria] cameron the legend: <alex murser>' can anyone help me in desolich-l, "
                      "thank you", 46, 400, "g", "g")])
assert m and m[0]["who"] == "alex murser" and m[0]["via"] == "cameron the legend" and m[0]["server"] == "Safiria", m
assert m[0]["text"] == "can anyone help me in desolich-1, thank you", m
assert app.chat_plain(m[0]) == "alex murser ([Safiria] via cameron the legend): can anyone help me in desolich-1, thank you"
# the Secret123 zone message: digits in the name, '/join' read as '{join', a stray dot symbol
m = a.chat_messages([("Secretl 23: type {join nightmarewar and look up the \ufffd", 46, 424, "w", "b"),
                     ("\u2022names of the medal turn-in buttons", 46, 438, "b", "b")])
assert m and m[0]["who"] == "Secret123" and m[0]["chan"] == "zone", m
assert m[0]["text"] == "type /join nightmarewar and look up the names of the medal turn-in buttons", m
for bad, good in (("go |goto Alex", "go /goto Alex"), ("ljoin battleon", "/join battleon"), ("(join ultra", "/join ultra")):
    assert a.fix_chat_text(bad) == good, (bad, a.fix_chat_text(bad))
for keep in ("I join later", "(friends) hi", "a/join b", "Bill 2"):
    assert a.fix_chat_text(keep) == keep, keep
for bad, good in (("Secretl 23", "Secret123"), ("Kid12l", "Kid121"), ("Bill 2", "Bill 2"), ("Omnik knight", "Omnik knight"),
                  ("Raizel 7", "Raizel 7"), ("Carl 2", "Carl 2"), ("SecretI 23", "Secret123")):
    assert a.fix_chat_name(bad) == good, (bad, a.fix_chat_name(bad))
# a name a monster covered is taken as the name read right next to it / before it; numbered players stay apart
a._chat_names.clear()
ns = a.remember_chat_names([{"who": "Omnik knight"}, {"who": "em6ik knight"}, {"who": "Player12"}, {"who": "Player13"},
                            {"who": "Cephalus"}], now=1000.0)
assert [x["who"] for x in ns] == ["Omnik knight", "Omnik knight", "Player12", "Player13", "Cephalus"], ns
assert a.remember_chat_names([{"who": "Cephalu5"}, {"who": "Bob"}], now=1010.0)[0]["who"] == "Cephalus"
assert a.remember_chat_names([{"who": "Bob"}], now=1020.0)[0]["who"] == "Bob"             # short names are left alone
assert a.remember_chat_names([{"who": "Cephalux"}], now=9000.0)[0]["who"] == "Cephalux"   # forgotten after 30 min
a._chat_names.clear()
# read live on 2026-12-24: a stray quote before the name, '123' split as 'l 23', and a monster covering 'Secret1'
m = a.chat_messages([("'Secretl 23: xD", 2, 65, "w", "b"),
                     ("23: best silly outfit in-game i've seen so far", 87, 97, "w", "b"),
                     ("genvergwapol 23: : )", 11, 130, "w", "b"), ("Nevergiveup123: Pogi", 12, 162, "w", "b")])
m = a.remember_chat_names(m, now=2000.0)
assert [x["who"] for x in m] == ["Secret123", "Secret123", "genvergwapo123", "Nevergiveup123"], m
assert m[0]["text"] == "xD", m
assert a.fix_chat_name("Raizel 7") == "Raizel 7" and a.fix_chat_name("Kara 12") == "Kara 12"
a._chat_names.clear()
assert a.remember_chat_names([{"who": "23"}], now=3000.0)[0]["who"] == "23"   # nobody known ends in 23: left alone
# real AQW whispers (read live 2026-12-24): one pink row 'To name: text' / 'From name: text', OCR mangles
# 'From' and can drop 'To'; a long whisper wraps onto a second pink row
m = a.chat_messages([("nova seven: helper test", 10, 190, "p", "p"),
                     ("Frot-II nova seven: helper test", 10, 206, "p", "p"),
                     ("From Amy: a long whisper that", 10, 238, "p", "p"), ("wraps here: ok", 10, 254, "p", "p")])
assert [(x["chan"], x["who"], x["dir"], x["text"]) for x in m] == [
    ("whisper", "nova seven", "to", "helper test"), ("whisper", "nova seven", "from", "helper test"),
    ("whisper", "Amy", "from", "a long whisper that wraps here: ok")], m
assert app.chat_plain(m[0]) == "you -> nova seven: helper test" and "you \u2192 **nova seven**" in app.chat_line(m[0])
assert a.ChatMirror.key(m[0]) != a.ChatMirror.key(m[1])   # your own copy and the received one are two lines
a._chat_names.clear()
assert app.CHAT_ICONS["zone"] == "\U0001F535"

print("wiki tests passed")
