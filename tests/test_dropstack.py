"""Drop box stack read top to bottom (layout measured on the live game)."""
import sys
sys.path.insert(0, sys.argv[1])
import auto_skills as a
L = lambda t, x1, y1, x2, y2: (t, (x1, y1, x2, y2))  # noqa
live = [L("Revealed!", 428.7, 246.3, 485.0, 255.9),
        L("Hollowborn Cleaver x 1", 383.0, 355.9, 493.1, 364.0), L("Hollowborn Blades x 1", 383.0, 377.1, 489.0, 385.1),
        L("Hollowborn Adept x 1", 383.0, 398.7, 484.0, 408.2), L("Hollowborn Shag x 2", 383.0, 420.3, 482.5, 429.8),
        L("Hollowborn Locks x 1", 383.0, 441.9, 484.0, 450.0), L("Hollow Soul x 18", 383.0, 463.0, 462.9, 471.1),
        L("3.2' 3.0", 446.8, 498.2, 515.2, 517.8), L("86534474", 460.9, 535.9, 513.7, 544.5)]
r = a.parse_screen(live)
assert r["dropbox"] == [("Hollowborn Cleaver", 1), ("Hollowborn Blades", 1), ("Hollowborn Adept", 1),
                        ("Hollowborn Shag", 2), ("Hollowborn Locks", 1), ("Hollow Soul", 18)], r["dropbox"]
# one short box (only the bottom row), as before
r = a.parse_screen([L("Bonecastle Token x 30", 383, 463, 480, 471)])
assert r["dropbox"] == [("Bonecastle Token", 30)], r["dropbox"]
# a row hidden behind an effect: the stack continues above the gap of one row (<= 34px)? no - stop at a big gap
r = a.parse_screen([L("Some Item x 2", 383, 300, 480, 308), L("Hollow Soul x 3", 383, 463, 460, 471),
                    L("Hollowborn Locks x 1", 383, 441.9, 484, 450)])
assert r["dropbox"] == [("Hollowborn Locks", 1), ("Hollow Soul", 3)], r["dropbox"]
# a "Name x N" text elsewhere in the middle (not in the column) isn't taken
r = a.parse_screen([L("Gold Coin x 5", 520, 400, 580, 408), L("Hollow Soul x 3", 383, 463, 460, 471)])
assert r["dropbox"] == [("Hollow Soul", 3)], r["dropbox"]
# nothing at the bottom -> no drop box (quest text up the screen isn't a drop)
assert a.parse_screen([L("Hollow Soul x 3", 383, 300, 460, 308)])["dropbox"] == []
# tracker: a new drop for an upper row is now counted
t = a.ItemTracker(None)
t.started -= 100
for _ in range(2):
    t.on_dropbox(a.parse_screen(live)["dropbox"])
live2 = [x if not x[0].startswith("Hollowborn Shag") else L("Hollowborn Shag x 3", *x[1]) for x in live]
t.on_dropbox(a.parse_screen(live2)["dropbox"])
assert t.on_dropbox(a.parse_screen(live2)["dropbox"]) == [("Hollowborn Shag", 1)]
assert len(t.pending) == 6, t.pending
print("DROP STACK TESTS PASSED")

# startup: x1 rows already waiting are not counted; a real x1 drop after that is
class C:
    t = 0.0
    def __call__(self): return self.t
c = C()
t = a.ItemTracker(None, clock=c)
start = [("Hollowborn Adept", 1), ("Hollowborn Blades", 2), ("Hollow Soul", 27)]
assert t.on_dropbox(start) == []; c.t += 1.1
assert t.on_dropbox(start) == [] and t.box_settled
assert t.baseline == {"Hollowborn Adept": 1, "Hollowborn Blades": 2, "Hollow Soul": 27}, t.baseline
c.t += 5
now = start + [("Hollowborn Locks", 1)]
assert t.on_dropbox(now) == []; c.t += 1.1
assert t.on_dropbox(now) == [("Hollowborn Locks", 1)]         # new single drop, within 15s: counted
# empty box at start: the first single drop counts
c2 = C(); t2 = a.ItemTracker(None, clock=c2)
t2.on_dropbox([]); c2.t += 1.1; t2.on_dropbox([]); c2.t += 3
t2.on_dropbox([("Hollow Soul", 1)]); c2.t += 1.1
assert t2.on_dropbox([("Hollow Soul", 1)]) == [("Hollow Soul", 1)]
print("STARTUP BASELINE TESTS PASSED")

# ---------- damaged names (the item icon sits over the first letter) ----------
L2 = lambda t, x1, y1, x2, y2: (t, (x1, y1, x2, y2))  # noqa
def reset():
    a.DROP_NAME_FIXES.clear(); a.DROP_NAME_OK.clear(); a.DROP_NAME_TRIES.clear(); a.KNOWN_ITEM_NAMES.clear()
def stack(texts, x=383.0):
    out, y = [], 463.0 - 21.6 * (len(texts) - 1)
    for t in texts:
        xx = x + 6.5 if t.startswith(("ot ", "able ")) else x
        out.append(L2(t, xx, y, xx + 120, y + 8)); y += 21.6
    return out

# 1) the box spells the word right elsewhere: wafe / Oafe / Dafe -> Cafe, no re-read needed
reset()
rows = stack(["Cafe Drink Bar x 4", "wafe Stool For a Friend x 4", "Oafe Ceiling Light x 7", "Cafe Wall Light I x 4",
              "cafe wall TV x 5", "Snowy Scarbucks Shop x 3", "Doomatter x 8"])
r = a.parse_screen(rows); calls = []
a.fix_drop_names(r, None, reread=lambda b: calls.append(b) or "")
assert [n for n, _ in r["dropbox"]] == ["Cafe Drink Bar", "Cafe Stool For a Friend", "Cafe Ceiling Light",
                                         "Cafe Wall Light I", "Cafe Wall TV", "Snowy Scarbucks Shop", "Doomatter"], r["dropbox"]
assert all(b[0] >= 383.0 for b in calls)                # re-reads start at/just right of the text edge
# 'For' inside a name that started with a capital is left alone
reset()
r = a.parse_screen(stack(["Table for Two... to Go x 5", "Cafe Stool For a Friend x 4", "Doomatter x 8"]))
a.fix_drop_names(r, None, reread=lambda b: "")
assert r["dropbox"][0][0] in ("Table for Two... to Go",), r["dropbox"]
# a correct name is not 'fixed' from inventory words: 'Late' must not become 'Plate' (Ironhide Plate, ...)
reset(); a.KNOWN_ITEM_NAMES.update({"Ironhide Plate", "Cerulean Plate Wings", "Sapphire Dragon Plate Sword", "Gate Key"})
r = a.parse_screen(stack(["Cafe Menu x 12", "Late Night Scarbucks Shop x 11", "Doomatter x 8"]))
a.fix_drop_names(r, None, reread=lambda b: "Plate Night Scarbucks Shop x 11")
assert r["dropbox"][1] == ("Late Night Scarbucks Shop", 11), r["dropbox"]
# ...but a damaged row ('ot de Deux', shifted right) may still use known items
reset(); a.KNOWN_ITEM_NAMES.add("Pot de Deux")
r = a.parse_screen(stack(["ot de Deux x 3", "Doomatter x 8"])); a.fix_drop_names(r, None, reread=lambda b: "")
assert r["dropbox"][0] == ("Pot de Deux", 3), r["dropbox"]

# 2) nothing in the box to compare with: two of four row re-reads must agree
reset()
r = a.parse_screen(stack(["ot de Deux x 3", "Doomatter x 8"]))
reads = iter(["Pot de Deux x 3", "Rot de Deux x 3", "Pot de Deux x 3"])
a.fix_drop_names(r, None, reread=lambda b: next(reads, "") if b[1] < 440 else "Doomatter x 8")
assert r["dropbox"] == [("Pot de Deux", 3), ("Doomatter", 8)], r["dropbox"]
# a known item (seen right before) wins over a re-read
reset(); a.KNOWN_ITEM_NAMES.add("Pot de Deux")
r = a.parse_screen(stack(["ot de Deux x 3", "Doomatter x 8"]))
a.fix_drop_names(r, None, reread=lambda b: "Rot de Deux x 3")
assert r["dropbox"][0] == ("Pot de Deux", 3), r["dropbox"]
# no agreement: the damaged row is held back for 3 looks (not counted under a broken name), then used as read
reset()
for k in range(4):
    r = a.parse_screen(stack(["ot de Deux x 3", "Doomatter x 8"]))
    reads = iter(["Pot de Deux x 3", "Rot de Deux x 3", "Bot de Deux x 3", ""])
    a.fix_drop_names(r, None, reread=lambda b: next(reads, "") if b[1] < 440 else "")
    assert (len(r["dropbox"]) == 1) == (k < 3), (k, r["dropbox"])
assert r["dropbox"][0] == ("ot de Deux", 3)
# fixes are remembered: no new reads next time
reset(); a.DROP_NAME_FIXES["wafe Stool"] = "Cafe Stool"
r = a.parse_screen(stack(["wafe Stool x 2", "Doomatter x 8"])); calls = []
a.DROP_NAME_OK.add("Doomatter")
a.fix_drop_names(r, None, reread=lambda b: calls.append(b) or "")
assert r["dropbox"][0] == ("Cafe Stool", 2) and not calls

# 3) the AC logo hid the amount ('Name x' / 'Name x 3 &'), and a full box reaching the top of the screen
reset()
assert a.DROP_RE.match("Scarbucks Cafe Shop x 4 &").groups() == ("Scarbucks Cafe Shop", "4")
assert a.DROP_RE.match("Creature Creation Essence x 157 Ac").groups() == ("Creature Creation Essence", "157")
texts = ["Cafe Decorated Shelves x 2", "Cafe Barrel II x", "DoomCoin x 37"] + \
        [f"Item Number {chr(65 + i)} x {i + 1}" for i in range(16)] + ["Cafe Hanging Lights Cluster x", "Doomatter x 8"]
rows = stack(texts)
assert rows[0][1][1] < 35 and rows[-1][1][1] >= 440
r = a.parse_screen(rows)
assert len(r["dropbox"]) == 19 and len(r["dropbox_rows"]) == 21     # 2 rows wait for their amount
def qty_reads(b):
    y = round(b[1] + 3, 1)
    if y == round(rows[1][1][1], 1):
        return "Cafe Barrel II x 3"
    if y == round(rows[-2][1][1], 1):
        return "Cafe Hanging Lights Cluster x 8"
    return ""
a.fix_drop_names(r, None, reread=qty_reads)
d = dict(r["dropbox"])
assert len(r["dropbox"]) == 21 and d["Cafe Barrel II"] == 3 and d["Cafe Hanging Lights Cluster"] == 8, r["dropbox"]
assert r["dropbox"][0] == ("Cafe Decorated Shelves", 2)
# an amount read only once (no second read agrees) is not trusted: the row waits
reset(); r = a.parse_screen(rows); seen = iter(["Cafe Barrel II x 3"])
a.fix_drop_names(r, None, reread=lambda b: next(seen, "") if abs(b[1] + 3 - rows[1][1][1]) < 0.1 else "")
assert "Cafe Barrel II" not in dict(r["dropbox"])
# one unreadable row doesn't end the stack
reset()
gap = stack(["Upper Item x 2", "Middle Item x 3", "Lower Item x 4"])
gap = [gap[0], gap[2]]            # the middle row not read at all
assert [n for n, _ in a.parse_screen(gap)["dropbox"]] == ["Upper Item", "Lower Item"]
reset()

# startup grace starts at the first look (game minimized / box unreadable at launch)
c3 = C(); t3 = a.ItemTracker(None, clock=c3)
c3.t += 120                                                  # nothing could be read for 2 minutes
full = [("Black Coffee", 4), ("Skull and Axe Armaments", 14), ("Cafe Stool", 5), ("Axe of Creation", 1)]
assert t3.on_dropbox(full) == []; c3.t += 3
assert t3.on_dropbox(full) == []                             # already there: not counted as drops
c3.t += 3; t3.on_dropbox(full + [("Doomatter", 1)]); c3.t += 3
assert t3.on_dropbox(full + [("Doomatter", 1)]) == [("Doomatter", 1)]


# more logo / digit misreads
for text, want in [("able for Two... to Stay x 2 It'", ("able for Two... to Stay", 2)), ("Cafe Lantern I x 4 AD", ("Cafe Lantern I", 4)),
                   ("afe Stool x IO", ("afe Stool", 10)), ("Axe of Creation x 13", ("Axe of Creation", 13))]:
    m = a.DROP_RE.match(text)
    assert m and (m.group(1), a.drop_qty(m.group(2))) == want, (text, m and m.groups())
assert a.DROP_PARTIAL_RE.match("wafe Stool For a Friend x") and not a.DROP_RE.match("wafe Stool For a Friend x")
# odd capitals; inner words left alone when only the first letter was lost
reset()
r = a.parse_screen(stack(["Scarbucks GRound Logo x 2", "able for Two... to Stay x 2", "Cafe Stool For a Friend x 6",
                          "Table for Two... to Go x 5", "Doomatter x 8"]))
a.fix_drop_names(r, None, reread=lambda b: "")
names = [n for n, _ in r["dropbox"]]
assert names[0] == "Scarbucks Ground Logo" and names[1] == "Table for Two... to Stay", names
# saved name fixes survive a restart
reset(); a.DROP_NAME_FIXES["ot de Deux"] = "Pot de Deux"
f = a.Path(sys.argv[2]) / "nf_test.json"; a.save_name_fixes(f); reset(); a.load_name_fixes(f)
assert a.DROP_NAME_FIXES == {"ot de Deux": "Pot de Deux"} and "Pot de Deux" in a.KNOWN_ITEM_NAMES
f.unlink(); reset()

# a name that looks right is never changed by a re-read (icon pixels: 'PoomCoin', 'Plate Night')
reset()
r = a.parse_screen(stack(["DoomCoin x 50", "Late Night Scarbucks Shop x 7", "Doomatter x 8"]))
a.fix_drop_names(r, None, reread=lambda b: "PoomCoin x 50" if b[1] < 420 else "Plate Night Scarbucks Shop x 7")
assert [n for n, _ in r["dropbox"]] == ["DoomCoin", "Late Night Scarbucks Shop", "Doomatter"], r["dropbox"]
# bad saved fixes for right-looking names are ignored when loading
reset(); f = a.Path(sys.argv[2]) / "nf_bad.json"
f.write_text('{"DoomCoin": "PoomCoin", "ot de Deux": "Pot de Deux"}', encoding="utf-8"); a.load_name_fixes(f)
assert a.DROP_NAME_FIXES == {"ot de Deux": "Pot de Deux"}; f.unlink(); reset()

# tracker: a row on screen for a while but unreadable until now was already there (not a +112 drop)
c4 = C(); t4 = a.ItemTracker(None, clock=c4)
box4 = [("Doomatter", 8)]
for _ in range(3):
    t4.on_dropbox(box4, glimpsed=["Doomatter", "Creature Creation Essence"]); c4.t += 1.1
c4.t += 30                                                   # past the startup grace
for _ in range(10):
    t4.on_dropbox(box4, glimpsed=["Doomatter", "Creature Creation Essence"]); c4.t += 1.1
got = []
for _ in range(2):
    got += t4.on_dropbox(box4 + [("Creature Creation Essence", 112)]); c4.t += 1.1
assert got == [], got
got = []
for _ in range(2):
    got += t4.on_dropbox(box4 + [("Creature Creation Essence", 113)]); c4.t += 1.1
assert got == [("Creature Creation Essence", 1)], got        # the next real drop counts
# a brand new row (never seen) is a real drop
got = []
for _ in range(2):
    got += t4.on_dropbox(box4 + [("Creature Creation Essence", 113), ("Black Coffee", 1)]); c4.t += 1.1
assert got == [("Black Coffee", 1)], got
# a row scrolling into view at the top of an overflowing box is not a drop
got = []
for _ in range(2):
    got += t4.on_dropbox([("Pot de Deux", 3)] + box4 + [("Creature Creation Essence", 113), ("Black Coffee", 1)],
                         scrolled_in="Pot de Deux"); c4.t += 1.1
assert got == [], got

# amounts don't go down while the row stays on screen: 'x 10' misread as 'x 1' counts nothing
c5 = C(); t5 = a.ItemTracker(None, clock=c5)
def look(rows, n=1):
    got = []
    for _ in range(n):
        got += t5.on_dropbox(rows); c5.t += 1.1
    return got
look([("Cafe Menu", 10), ("Doomatter", 5)], 28)               # past the startup grace, seen all along
assert look([("Cafe Menu", 1), ("Doomatter", 5)], 2) == []            # misread low
assert look([("Cafe Menu", 10), ("Doomatter", 5)], 2) == []           # back to the real amount: no +9
assert look([("Cafe Menu", 11), ("Doomatter", 5)], 2) == [("Cafe Menu", 1)]   # a real drop still counts
# 'x 11' read as 'x 1' for many looks (digit lost): never taken, so the next real drop is +1, not +11
assert look([("Cafe Menu", 1), ("Doomatter", 5)], 6) == []
assert t5.box_last["Cafe Menu"] == 11
assert look([("Cafe Menu", 12), ("Doomatter", 5)], 2) == [("Cafe Menu", 1)]
assert look([("Cafe Menu", 3), ("Doomatter", 5)], 5) == []            # a lower amount (not a lost digit) that holds is taken quietly
assert t5.box_last["Cafe Menu"] == 3
assert look([("Cafe Menu", 4), ("Doomatter", 5)], 2) == [("Cafe Menu", 1)]
# OCR splits narrow digits: 'x 1 1' is 11, logo junk after the amount still ignored
m = a.DROP_RE.match("Snowy Scarbucks Shop x 1 1"); assert (m.group(1), a.drop_qty(m.group(2))) == ("Snowy Scarbucks Shop", 11)
m = a.DROP_RE.match("Cafe Ceiling Light x 7 AC"); assert a.drop_qty(m.group(2)) == 7
assert a.parse_drops("Snowy Scarbucks Shop x 1 1") == [("Snowy Scarbucks Shop", 11)]
# accepted (row gone for a while), then dropped again: the new small amount counts
look([("Doomatter", 5)], 4)
assert look([("Cafe Menu", 1), ("Doomatter", 5)], 2) == [("Cafe Menu", 1)]
# a brand-new row with a big stack was already there (scrolled in / unreadable before)
assert look([("Cafe Menu", 1), ("Doomatter", 5), ("DoomCoin", 112)], 2) == []
assert look([("Cafe Menu", 1), ("Doomatter", 5), ("DoomCoin", 113)], 2) == [("DoomCoin", 1)]
# a row that changes every look (a drop each kill, faster than two looks) is counted look by look, not in a batch
c6 = C(); t6 = a.ItemTracker(None, clock=c6)
def look6(q):
    got = t6.on_dropbox([("Creature Creation Essence", q), ("Doomatter", 5)]); c6.t += 3.0
    return got
for _ in range(8):
    look6(471)                                          # past the startup grace, steady
assert look6(472) == []                                  # read once: wait
assert look6(473) == [("Creature Creation Essence", 1)]  # still rising: the 472 is confirmed
assert look6(474) == [("Creature Creation Essence", 1)]
assert look6(474) == [("Creature Creation Essence", 1)]  # the 474 read twice
assert look6(574) == [] and look6(475) == []            # a one-off misread jump is skipped (and doesn't confirm 475)
assert look6(476) == [("Creature Creation Essence", 1)]  # rising again: the 475 is confirmed
assert look6(47) == [] and look6(476) == []              # digit lost once: nothing; 476 read once after it: wait
assert look6(476) == [("Creature Creation Essence", 1)]
assert t6.box_last["Creature Creation Essence"] == 476
# hidden amounts: re-reading stops once two reads agree
reset()
r = a.parse_screen(stack(["Cafe Menu x", "Doomatter x 8"])); calls = []
a.fix_drop_names(r, None, reread=lambda b: calls.append(b) or "Cafe Menu x 13")
assert dict(r["dropbox"])["Cafe Menu"] == 13 and len(calls) == 2, (r["dropbox"], len(calls))
reset()
r = a.parse_screen(stack(["Cafe Menu x", "Doomatter x 8"]))
a.fix_drop_names(r, None, reread=lambda b: "Cafe Menu x 1 1")
assert dict(r["dropbox"])["Cafe Menu"] == 11, r["dropbox"]
print("DROP NAME FIX TESTS PASSED")
