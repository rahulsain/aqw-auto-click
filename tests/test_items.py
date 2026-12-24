"""Item tracking tests built from text seen on the live game (stage coordinates). No keys sent."""
import json
import sys

sys.path.insert(0, sys.argv[1])
out = sys.argv[2]
import auto_skills as a

a.HERE = a.Path(out)
a.PROFILES_FILE = a.Path(out) / "it_profiles.json"
a.SETTINGS_FILE = a.Path(out) / "it_settings.json"
a.LOG_DIR = a.Path(out) / "it_logs"
for f in ("it_profiles.json", "it_settings.json", "items.json", "it_items.json"):
    (a.Path(out) / f).unlink(missing_ok=True)


class Clock:
    t = 100.0

    def __call__(self):
        return self.t


# ---- parse_screen: drop notices
item_notice = [("Vaden Helm Token", (451, 404, 534, 413)), ("Item", (451, 417, 469, 424))]
res_notice = [("Bonecastle Token", (437, 434, 514, 443)), ("x30", (520, 429, 548, 444)),
              ("Resource added to Bank", (437, 447, 546, 454))]  # stacked below the first notice
box = [("Bonecastle Token x 1", (383, 463, 485, 471))]
r = a.parse_screen(item_notice + res_notice + box)
assert ("Vaden Helm Token", 1, "item") in r["notices"], r
assert ("Bonecastle Token", 30, "resource") in r["notices"], r
assert r["dropbox"] == [("Bonecastle Token", 1)], r
assert a.parse_screen([("Soul Gem", (440, 400, 500, 410)), ("Temporary Item", (440, 413, 520, 421))])["notices"] \
    == [("Soul Gem", 1, "temp")]
assert a.parse_screen([("Bone Dust x3", (440, 400, 500, 410)), ("Quest Item", (440, 413, 520, 421))])["notices"] \
    == [("Bone Dust", 3, "quest")]
# combat text in the middle is not a drop
assert a.parse_screen([("Kneel Before the Nation!!", (294, 346, 437, 356)), ("Depravity!", (380, 346, 437, 358))]
                      )["notices"] == []

# ---- inventory panel
inv_lines = [("Item Name", (585, 50, 641, 59)), ("Items (119) Class (54)", (667, 81, 790, 91)),
             ("Void Creature Essence x3", (649, 113, 796, 122)), ("Adeptus Relic x20", (649, 143, 751, 154)),
             ("Diamond of Nulgath x142", (650, 233, 792, 244)), ("Gold Voucher 500k", (649, 353, 758, 362)),
             ("Item spaces", (768, 477, 830, 488))]
r = a.parse_screen(inv_lines)
assert r["inventory"] == {"Void Creature Essence": 3, "Adeptus Relic": 20, "Diamond of Nulgath": 142,
                          "Gold Voucher 500k": 1}, r["inventory"]
assert r["bank"] is None
# ---- bank window (bank left, inventory right, names cut short)
bank_lines = [("Bank (492)", (47, 122, 106, 134)), ("Search bank & inventory", (55, 67, 184, 78)),
              ("A Revelation x186", (84, 388, 186, 397)), ("Void Energy x1000", (84, 172, 190, 184)),
              ("Bonecastle Token x56", (85, 200, 200, 210)),
              ("Inventory (308)", (619, 122, 703, 134)), ("Diamond of Nul... x142", (657, 268, 786, 277)),
              ("Bank spaces", (199, 470, 266, 482)), ("Item spaces", (704, 471, 767, 482))]
r = a.parse_screen(bank_lines)
assert r["bank"] == {"A Revelation": 186, "Void Energy": 1000, "Bonecastle Token": 56}, r["bank"]
assert r["inventory"] == {"Diamond of Nul...": 142}, r["inventory"]
assert r["chat"] == []  # the bank list covers the chat
# ---- item details
r = a.parse_screen([("Vaden Helm Token", (261, 262, 368, 271)), ("Item - 290/333", (262, 277, 340, 286))])
assert r["info"] == ("Vaden Helm Token", 290, 333), r["info"]
# ---- chat: time stamp + message on one row
chat = [("9:30 AM", (10, 446, 43, 454)), ("Please slow down. Last action was too soon!", (52, 446, 268, 454)),
        ("9:32 AM", (10, 463, 43, 471)), ("Please slow down. Last action was too soon!", (52, 463, 267, 471)),
        ("Chat", (92, 513, 117, 522))]
r = a.parse_screen(chat)
assert r["chat_slow"] and r["chat"][-1].startswith("9:32 AM Please slow down"), r["chat"]
r = a.parse_screen(chat + [("9:36 AM", (10, 480, 43, 487)), ('You joined "bank-2"', (51, 479, 147, 490))])
assert not r["chat_slow"]

# ---- ItemTracker: drop box baseline, notices, repeats, lists, held, goals, saving
clock = Clock()
path = a.Path(out) / "it_items.json"
t = a.ItemTracker(path, clock=clock)
def box(rows):  # every amount is read twice before it counts
    first = t.on_dropbox(rows)
    clock.t += 1.1
    return first + t.on_dropbox(rows)
assert t.on_dropbox([("Bonecastle Token", 21)]) == []          # one read only: not trusted yet
clock.t += 1.1
assert t.on_dropbox([("Bonecastle Token", 21)]) == []          # was already waiting: baseline, not counted
assert box([("Bonecastle Token", 24)]) == [("Bonecastle Token", 3)]
assert box([("Bonecastle Token", 24)]) == []
assert t.on_dropbox([("Bonecastle Token", 2)]) == []           # a one-off misread is ignored
clock.t += 1.1
assert box([]) == []                                             # covered for a moment: not "gone"
assert box([("Bonecastle Token", 30)]) == [("Bonecastle Token", 6)]
assert t.pending == {"Bonecastle Token": 30}
assert t.on_notice("Bonecastle Token", 30, "resource") == 9     # tick: 30 minus the 21 from before
assert t.pending == {}
assert box([("Bonecastle Token", 30)]) == []                    # old box still showing a moment
assert t.on_notice("Bonecastle Token", 30, "resource") == 0     # same notice still showing
assert box([]) == []
clock.t += 10
assert box([("Bonecastle Token", 1)]) == [("Bonecastle Token", 1)]  # a new drop after accepting
clock.t += 3
assert t.on_notice("Vaden Helm Token", 1, "item") == 1
clock.t += 2
assert t.on_notice("Vaden Helm Token", 1, "item") == 0          # still on screen
clock.t += 10
assert t.on_notice("Vaden Helm Token", 1, "item") == 1          # a new one later
# lists: inventory + bank, short names resolved
t.on_list("inv", {"Diamond of Nulgath": 142, "Vaden Helm Token": 290})
t.on_list("bank", {"Diamond of Nul...": 10, "Bonecastle Token": 56})
assert t.db["Diamond of Nulgath"]["bank"] == 10 and "Diamond of Nul..." not in t.db
assert t.held("Diamond of Nulgath") == 152
t.on_info("Vaden Helm Token", 290, 333)
assert t.on_notice("Vaden Helm Token", 2, "item") == 2 and t.held("Vaden Helm Token") == 292
clock.t += 10
t.on_notice("Bonecastle Token", 4, "resource")                    # resource goes to the bank
assert t.held("Bonecastle Token") == 60
assert t.progress("vaden helm") == ("Vaden Helm Token", 292)
rows = {r["name"]: r for r in t.rows(3600, 20, {"Vaden Helm Token": 333})}
assert rows["Vaden Helm Token"]["got"] == 4 and rows["Vaden Helm Token"]["max"] == 333
assert rows["Vaden Helm Token"]["eta"] and abs(rows["Vaden Helm Token"]["eta"] - (333 - 292) / 4 * 3600) < 1
assert rows["Bonecastle Token"]["got"] == 13 and rows["Bonecastle Token"]["pending"] == 0, rows["Bonecastle Token"]
print("rows:", *[a.item_row_text(r) for r in rows.values()], sep="\n  ")
t.save()
again = a.ItemTracker(path)
assert again.held("Vaden Helm Token") == 292 and again.db["Vaden Helm Token"]["max"] == 333
assert again.session == {}  # session counts start fresh, what you hold is remembered

clock2 = Clock()
v = a.ItemTracker(None, clock=clock2)
got = []
for rows in ([("Vaden Helm Token", 3)],) * 2 + ([("Vaden Helm Token", 4)],) * 3 + ([("Vaden Helm Token", 5)],) * 3 \
        + ([],) + ([("Vaden Helm Token", 6)],) * 3 + ([("Vaden Helm Token", 7)],) * 3 + ([],) * 5 \
        + ([("Vaden Helm Token", 1)],) * 2 + ([("Vaden Helm Token", 2)],) * 2:
    got += v.on_dropbox(rows)
    clock2.t += 1.1
assert sum(n for _, n in got) == 6, got     # 4 while the box was open, then 2 in a new box after the cross
assert v.session["Vaden Helm Token"]["dropped"] == 6
assert v.pending == {"Vaden Helm Token": 2}, v.pending

# a big stack out of sight for a moment (the list moved after an accept) and read back with digits lost:
# 111 -> 'x1' -> 'x11' -> 112 is one drop, not 1 + 10 + 101 (seen live on 2026-12-24)
clock3 = Clock()
w = a.ItemTracker(None, clock=clock3)
def look(rows, n=2):
    out = []
    for _ in range(n):
        out += w.on_dropbox(rows)
        clock3.t += 1.1
    return out
look([("Swordhaven Banners Clue", 111)])
clock3.t += 20                                   # past the start grace: 111 was already waiting
assert look([("Swordhaven Banners Clue", 111)]) == []
assert look([], 4) == []                          # out of sight for a few seconds
got = look([("Swordhaven Banners Clue", 1)], 3) + look([("Swordhaven Banners Clue", 11)], 3)
got += look([("Swordhaven Banners Clue", 112)], 3)
assert got == [("Swordhaven Banners Clue", 1)], got
assert w.session["Swordhaven Banners Clue"]["dropped"] == 1 and w.pending == {"Swordhaven Banners Clue": 112}
# really emptied in the game (accepted there) and dropped again: counted once the low amount holds
assert look([], 4) == []
got = look([("Swordhaven Banners Clue", 1)], 3)
assert got == [], got                             # '1' could still be '112' with digits lost: wait
got = look([("Swordhaven Banners Clue", 3)], 3)   # not digits of 112: it was emptied and refilled
assert got == [("Swordhaven Banners Clue", 3)], got
assert look([], 4) == []
got = look([("Swordhaven Banners Clue", 1)], 25)  # stays at 1 past the wait: a new drop after all
assert got == [("Swordhaven Banners Clue", 1)], got

# ---- Pacer
clock.t = 1000.0
p = a.Pacer(clock=clock)
assert p.on_chat(["9:30 AM Please slow down"], True) and p.extra == 0.2
clock.t += 1
assert not p.on_chat(["9:30 AM Please slow down"], True)          # same chat, nothing new
clock.t += 3
assert p.on_chat(["9:30 AM Please slow down", "9:31 AM Please slow down"], True) and p.extra == 0.4
clock.t += 50
p.on_chat(["9:31 AM Please slow down", 'You joined "x"'], False)
assert p.extra == 0.3, p.extra                                     # quiet for a while: speeds back up
for _ in range(30):
    clock.t += 50
    p.on_chat(['You joined "x"'], False)
assert p.extra == 0.0

# ---- App: screen -> counts, goal pause, pacer slows the engine, idle attack throttle
sent = []
a.send_key = sent.append
app = a.App("VHL")
app.settings["sound"] = False
app.running = True


def scr(notices=(), box=(), inv=None, bank=None, info=None, chat=(), slow=False):
    return {"notices": list(notices), "dropbox": list(box), "inventory": inv, "bank": bank, "info": info,
            "chat": list(chat), "chat_slow": slow}


app.on_command("itemgoal Vaden Helm Token 300")
app.on_screen(scr(inv={"Vaden Helm Token": 298}))
app.on_screen(scr(notices=[("Vaden Helm Token", 1, "item")]))
assert app.commands.empty()
app.items.recent.clear()
app.on_screen(scr(notices=[("Vaden Helm Token", 1, "item")]))
assert app.items.held("Vaden Helm Token") == 300 and app.commands.qsize() == 1
app.on_command(app.commands.get())
assert not app.running and "300/300" in app.last_msg, app.last_msg
app.running = True
app.on_screen(scr(chat=["9:40 AM Please slow down. Last action was too soon!"], slow=True))
assert app.pacer.extra == 0.2 and "slow down" in app.last_msg
assert abs(app.engine._gap({"ready": {"1": True}}) - (app.settings["smart_gap"] + 0.2)) < 1e-9
app.on_command("pace reset")
assert app.pacer.extra == 0.0
app.on_command("drops")
app.on_command("items vaden")
app.items.save()
assert json.loads((a.Path(out) / "items.json").read_text(encoding="utf-8"))["Vaden Helm Token"]["inv"] == 300
print("keys sent:", sent)
assert not sent
print("ITEM TESTS PASSED")
