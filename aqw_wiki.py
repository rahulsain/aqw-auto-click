"""
AQW Wiki look-ups for drops: what an item is, where it is used, and a keep / skip hint.

Reads the public item pages of http://aqwwiki.wikidot.com (one page at a time, at most one
request every couple of seconds, everything cached in wiki_cache.json for 30 days), so the
helper can say "keep this - it is used for Necrotic Sword of Doom" or "skip - sells for 250 gold,
used nowhere" when something new drops. It only gives advice: you still accept or decline
drops yourself in the game.

Standard library only. Wiki text is CC BY-SA (aqwwiki.wikidot.com).
"""

from __future__ import annotations

import html
import json
import queue
import re
import threading
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

WIKI = "https://aqwwiki.wikidot.com/"
USER_AGENT = "Mozilla/5.0 (compatible; aqw-drop-helper/1.0; item look-ups, cached)"
CACHE_DAYS = 30          # a page is fetched again after this long
MISSING_DAYS = 3         # a name with no page is tried again after this long
FETCH_GAP = 2.0          # seconds between two requests to the wiki
TREE_PAGES = 60          # most pages one goal tree may fetch
TREE_DEPTH = 3

# Merges / shops / quests whose names contain one of these count as end-game content.
# Edit with 'wiki endgame add|remove <words>' (saved in screen_settings.json).
DEFAULT_ENDGAME = [
    "Void Highlord", "Necrotic Sword of Doom", "Blood Star", "Archfiend", "Legion", "Ultra", "Forge",
    "Dage", "Hollowborn", "Shadowrealm", "Exalted", "Infinity", "Verus", "Arcana", "Lord of Order",
    "Dauntless", "Nulgath", "Termina", "Doom", "Revenant", "Sepulchure", "Drakath", "Chaos Avenger",
    "Dragon of Time", "Astral", "Champion Drakath", "Weekly", "Apostate", "Grimgaol",
]

NOT_ITEM_SECTIONS = ("monster", "npc", "location", "quest", "shop", "map", "house", "class-shop")
# the big badges at the top of an item page (small ones belong to the quests / monsters listed)
BADGE_IMAGES = {"aclarge": "ac", "legendlarge": "legend", "rarelarge": "rare", "seasonallarge": "seasonal",
                "specialofferlarge": "specialoffer", "speciallarge": "specialoffer"}


def slug(name: str) -> str:
    """'Lae's Wedding' -> 'lae-s-wedding'  ('Void Highlord (Class)' -> 'void-highlord-class')."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def clean_name(name: str) -> str:
    """A drop name as read from the screen: no quantity, no trailing dots."""
    name = re.sub(r"\s*[xX]\s*\d[\d,]*\s*$", "", name.strip())
    return name.rstrip(" .\u2026")


# ---------------- page parsing ----------------
class _Lines(HTMLParser):
    """Turns page HTML into lines: {"depth": list nesting, "text": ..., "links": [(href, text)]}."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines: list[dict] = []
        self.depth = 0
        self.cur: dict | None = None
        self.skip = 0
        self.link: list | None = None
        self.images: list[str] = []

    def _start_line(self) -> None:
        self._end_line()
        self.cur = {"depth": self.depth, "text": "", "links": []}

    def _end_line(self) -> None:
        if self.cur is not None:
            t = re.sub(r"\s+", " ", self.cur["text"].replace("\xa0", " ")).strip()
            t = re.sub(r"^[+-] (?=\S)", "", t)   # collapsible blocks: '+ Reward from ...'
            if t:
                self.cur["text"] = t
                self.lines.append(self.cur)
        self.cur = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style"):
            self.skip += 1
        elif tag == "ul" or tag == "ol":
            self._end_line()
            self.depth += 1
        elif tag in ("li", "p", "tr", "h1", "h2", "h3", "h4", "div"):
            self._start_line()
        elif tag == "br":
            self._start_line()
        elif tag == "a":
            self.link = [a.get("href") or "", ""]
        elif tag == "img":
            src = (a.get("src") or "").rsplit("/", 1)[-1].lower()
            self.images.append(src.rsplit(".", 1)[0])

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in ("ul", "ol"):
            self._end_line()
            self.depth = max(0, self.depth - 1)
        elif tag in ("li", "p", "tr", "h1", "h2", "h3", "h4"):
            self._end_line()
        elif tag == "a" and self.link is not None:
            if self.cur is None:
                self._start_line()
            href, text = self.link
            if href.startswith("/") and not href.startswith("//"):
                self.cur["links"].append((href[1:].split("#")[0], text.strip()))
            self.link = None

    def handle_data(self, data):
        if self.skip:
            return
        if self.cur is None:
            self._start_line()
        self.cur["text"] += data
        if self.link is not None:
            self.link[1] += data


def _strip_item(text: str) -> str:
    t = text.strip().strip(".").strip()
    t = re.sub(r"^Both\s+", "", t)
    t = re.sub(r"\s+quests?$", "", t)
    return t.strip().strip("'\u2018\u2019").strip()


def parse_page(page: str, page_slug: str = "") -> dict:
    """The useful facts of one wiki page."""
    title = ""
    m = re.search(r'<div id="page-title">(.*?)</div>', page, re.S)
    if m:
        title = html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()
    tags: list[str] = []
    m = re.search(r'<div class="page-tags">(.*?)</div>', page, re.S)
    if m:
        tags = re.sub(r"<[^>]+>", " ", m.group(1)).split()
    m = re.search(r'<div id="page-content">(.*?)(?:<div class="page-tags">|<div id="page-info"|$)', page, re.S)
    body = m.group(1) if m else page
    body = body.split("Get this item in our free web game")[0]
    p = _Lines()
    p.feed(body)
    p.close()
    lines = p.lines
    info = {"title": title, "slug": page_slug, "url": WIKI + page_slug, "tags": tags,
            "badges": sorted({BADGE_IMAGES[i] for i in p.images if i in BADGE_IMAGES}),
            "type": "", "sellback": "", "sell_gold": None, "sell_ac": False, "rarity": "", "desc": "",
            "price": "", "stack": None, "requires": [], "used_merge": [], "used_shops": [],
            "used_quests": [], "required_for": [], "dropped_by": [], "locations": [], "rewards": [],
            "options": [], "disambiguation": "disambiguation" in tags}
    if info["disambiguation"]:
        section = ""
        for ln in lines:
            if not ln["links"] and ln["depth"] == 0 and not ln["text"].endswith("to:"):
                section = ln["text"]
            for href, text in ln["links"]:
                info["options"].append({"slug": href, "title": text, "section": section})
        return info

    field_re = re.compile(r"^(Sellback|Type|Rarity|Description|Price|Item Type|Base Damage|Location)s?:\s*(.*)$")
    i = 0
    while i < len(lines):
        ln = lines[i]
        text = ln["text"]
        fm = field_re.match(text)
        if fm:
            key, val = fm.group(1).lower(), fm.group(2).strip()
            if key == "sellback":
                info["sellback"] = val
                g = re.match(r"([\d,]+)\s*Gold", val, re.I)
                info["sell_gold"] = int(g.group(1).replace(",", "")) if g else None
                info["sell_ac"] = bool(re.search(r"\bAC\b", val))
            elif key in ("type", "item type"):
                info["type"] = val
            elif key == "rarity":
                info["rarity"] = val
            elif key == "description" and not info["desc"]:
                info["desc"] = val
            elif key == "price":
                info["price"] = val
            elif key == "location":
                info["locations"] += [t for _, t in ln["links"][:1]]
        st = re.search(r"Stacks up to ([\d,]+)", text)
        if st:
            info["stack"] = int(st.group(1).replace(",", ""))
        # 'Used to merge [X].' / "Used in the '[Q]' quest." / "Required to accept the '[Q]' quest." on one line
        low = text.lower()
        known_heads = ("merge the following", "used", "required", "dropped by", "locations", "reward from")
        if text.endswith(":") and low.startswith(known_heads):
            head = low
            kids = []
            j = i + 1
            while j < len(lines) and (lines[j]["depth"] > ln["depth"] or
                                      (lines[j]["depth"] == ln["depth"] and ln["depth"] == 0
                                       and head.startswith(("merge the following", "locations"))
                                       and lines[j]["links"] and not lines[j]["text"].endswith(":")
                                       and not field_re.match(lines[j]["text"]))):
                if lines[j]["depth"] > ln["depth"] + 1:
                    j += 1
                    continue
                kids.append(lines[j])
                j += 1
            if head.startswith("merge the following"):
                for k in kids:
                    qm = re.search(r"x\s*([\d,]+)\s*$", k["text"])
                    name = k["links"][0][1] if k["links"] else re.sub(r"\s*x\s*[\d,]+\s*$", "", k["text"])
                    href = k["links"][0][0] if k["links"] else slug(name)
                    info["requires"].append({"name": name, "slug": href,
                                             "qty": int(qm.group(1).replace(",", "")) if qm else 1})
            elif head.startswith("used to merge items in") or ("used" in head and "shop" in head):
                info["used_shops"] += [_strip_item(k["links"][0][1] if k["links"] else k["text"]) for k in kids]
            elif head.startswith("used to merge") or head.startswith("used to create"):
                info["used_merge"] += [_strip_item(k["links"][0][1] if k["links"] else k["text"]) for k in kids]
            elif head.startswith("used in") or head.startswith("required"):
                target = info["used_quests"] if "quest" in head else info["required_for"]
                target += [_strip_item(k["links"][0][1] if k["links"] else k["text"]) for k in kids]
            elif head.startswith("dropped by"):
                if "maps" in head:
                    info["dropped_by"] += ["all monsters in " + (k["links"][0][1] if k["links"] else k["text"])
                                           for k in kids]
                else:
                    info["dropped_by"] += [k["links"][0][1] if k["links"] else k["text"] for k in kids]
            elif head.startswith("locations"):
                info["locations"] += [k["links"][0][1] if k["links"] else k["text"] for k in kids]
            elif head.startswith("reward from"):
                info["rewards"] += [_strip_item(k["links"][0][1] if k["links"] else k["text"]) for k in kids]
            i = j
            continue
        if low.startswith(("used to merge", "used to create")) and ln["links"]:
            info["used_merge"] += [t for _, t in ln["links"]]
        elif low.startswith("used in") and ln["links"]:
            (info["used_shops"] if "shop" in low else info["used_quests"]).extend(t for _, t in ln["links"])
        elif low.startswith("required to") and ln["links"]:
            info["required_for"] += [t for _, t in ln["links"]]
        elif low.startswith("dropped by") and ln["links"]:
            info["dropped_by"] += [t for _, t in ln["links"]]
        elif low.startswith("reward from") and ln["links"]:
            info["rewards"] += [t for _, t in ln["links"]]
        i += 1
    for k in ("used_merge", "used_shops", "used_quests", "required_for", "dropped_by", "locations", "rewards"):
        seen, out = set(), []
        for v in info[k]:
            if v and v not in seen:
                seen.add(v)
                out.append(v)
        info[k] = out
    return info


def pick_option(info: dict, kind: str = "") -> str | None:
    """A disambiguation page: the item page to follow (misc items first, then any non-monster page)."""
    opts = info.get("options") or []
    def bad(o):
        return any(w in (o["section"] + " " + o["slug"]).lower() for w in NOT_ITEM_SECTIONS)
    for o in opts:
        if "misc" in o["section"].lower() or o["slug"].endswith("-misc"):
            return o["slug"]
    for o in opts:
        if not bad(o):
            return o["slug"]
    return None


# ---------------- keep / skip advice ----------------
def _matches(words: list[str], names: list[str]) -> list[str]:
    hits = []
    for n in names:
        for w in words:
            if w and re.search(r"(?<![A-Za-z])" + re.escape(w) + r"(?![a-z])", n, re.I):
                hits.append(n)
                break
    return hits


GEAR_TAGS = {"armor", "class", "helm", "helmet", "cape", "pet", "sword", "dagger", "axe", "mace", "staff", "wand",
             "polearm", "gun", "bow", "gauntlet", "whip", "scythe", "ground", "necklace", "back", "wings"}


def advise(info: dict | None, goal_items: set[str] | None = None, wanted: list[str] | None = None,
           endgame: list[str] | None = None, name: str = "") -> dict:
    """{"level": goal|endgame|keep|rare|skip|unknown, "verdict": KEEP/SKIP/..., "why": short reason,
    "uses": [...]} for one item page."""
    goal_items = {g.lower() for g in (goal_items or set())}
    wanted = [w.lower() for w in (wanted or [])]
    endgame = DEFAULT_ENDGAME if endgame is None else endgame
    title = (info or {}).get("title") or name
    base = re.sub(r"\s*\((misc|item|resource|quest item)\)\s*$", "", title, flags=re.I)
    if any(w and w in base.lower() for w in wanted):
        return {"level": "goal", "verdict": "KEEP", "why": "on your wanted list", "uses": []}
    if base.lower() in goal_items or title.lower() in goal_items:
        return {"level": "goal", "verdict": "KEEP", "why": "needed for one of your goals", "uses": []}
    if not info or info.get("missing"):
        return {"level": "unknown", "verdict": "?", "why": "no AQW Wiki page found", "uses": []}
    if info.get("disambiguation") or {"disambiguation", "cutscene"} & set(info.get("tags", [])):
        return {"level": "unknown", "verdict": "?", "why": "several wiki pages share this name", "uses": []}
    uses = info["used_merge"] + info["used_shops"] + info["used_quests"] + info["required_for"]
    eg = _matches(endgame, uses)
    tags = set(info.get("tags", [])) | set(info.get("badges", []))
    rare = sorted(tags & {"rare", "seasonal", "specialoffer"})
    counts = []
    if info["used_merge"]:
        counts.append(f"{len(info['used_merge'])} merge{'s' if len(info['used_merge']) != 1 else ''}")
    if info["used_shops"]:
        counts.append(f"{len(info['used_shops'])} shop{'s' if len(info['used_shops']) != 1 else ''}")
    if info["used_quests"] or info["required_for"]:
        n = len(info["used_quests"]) + len(info["required_for"])
        counts.append(f"{n} quest{'s' if n != 1 else ''}")
    if eg:
        shown = ", ".join(eg[:3]) + (f" +{len(eg) - 3} more" if len(eg) > 3 else "")
        return {"level": "endgame", "verdict": "KEEP", "why": f"end-game use: {shown} ({', '.join(counts)})",
                "uses": eg}
    if uses or {"mergeitem", "itemreq"} & tags:
        what = ", ".join(uses[:2]) if uses else "merges"
        return {"level": "keep", "verdict": "KEEP", "why": f"used for {what}" + (f" ({', '.join(counts)})"
                                                                                 if counts else ""), "uses": uses}
    if rare:
        return {"level": "rare", "verdict": "MAYBE", "why": f"{'/'.join(rare)} item - keep it if you collect",
                "uses": []}
    # gear isn't used in merges but isn't junk: AC gear, rare drops and things you merged / bought / got
    # from a quest are worth keeping if you wear or collect them (a classes' armor, a 1% drop armor...)
    gear = sorted(tags & GEAR_TAGS)
    if gear:
        rarity = (info.get("rarity") or "").lower()
        earned = tags & {"mergereward", "questreward", "shopitem", "aegift"}
        if (info.get("sell_ac") or not info.get("sell_gold") or earned
                or any(w in rarity for w in ("1%", "rare", "epic", "legendary", "artifact", "seasonal"))):
            what = "AC " if info.get("sell_ac") else ""
            return {"level": "rare", "verdict": "MAYBE", "why": f"{what}{gear[0]} - keep it if you wear or collect it",
                    "uses": []}
    if {"useitem", "potion", "scroll"} & tags:
        return {"level": "rare", "verdict": "MAYBE", "why": "consumable (potion / scroll) - use it or keep it", "uses": []}
    if {"obtainedonce", "questreward"} & tags:
        return {"level": "rare", "verdict": "MAYBE", "why": "quest reward"
                + (" you can only get once" if "obtainedonce" in tags else "") + " - keep it", "uses": []}
    if info.get("sell_ac") or "questitem" in tags:
        return {"level": "rare", "verdict": "MAYBE", "why": ("AC item" if info.get("sell_ac") else "quest item")
                + ", no use listed on the wiki - keep it unless you're sure", "uses": []}
    if info.get("sell_gold"):
        return {"level": "skip", "verdict": "SKIP",
                "why": f"sells for {info['sell_gold']:,} gold, no merge or quest use on the wiki", "uses": []}
    kind = (info.get("type") or "item").lower()
    return {"level": "skip", "verdict": "SKIP", "why": f"no merge or quest use on the wiki ({kind})", "uses": []}


def advice_text(name: str, adv: dict) -> str:
    return f"{name}: {adv['verdict']} - {adv['why']}"


# ---------------- cache + fetching ----------------
def http_get(url: str, timeout: float = 15.0) -> tuple[int, str]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, ""
    except (urllib.error.URLError, OSError, ValueError):
        return 0, ""


class Wiki:
    """Cached wiki look-ups. lookup() never blocks (unknown names are fetched in the background);
    get() blocks up to a timeout (for commands)."""

    def __init__(self, path: Path | None = None, fetch=http_get, clock=time.time, gap: float = FETCH_GAP):
        self.path = path
        self.fetch = fetch
        self.clock = clock
        self.gap = gap
        self.lock = threading.Lock()
        self.pages: dict[str, dict] = {}     # slug -> parsed page (+ "t" fetched at)
        self.names: dict[str, str] = {}      # name key -> slug of the item page ('' = no page)
        self.trees: dict[str, dict] = {}     # goal name -> {"t", "items": {name: qty}}
        self.advised: dict[str, float] = {}  # name key -> when its drop advice last went to Discord
        self.q: "queue.Queue[tuple]" = queue.Queue()
        self.busy: set[str] = set()
        self.last_fetch = 0.0
        self.errors = 0
        self.dirty = False
        self.worker: threading.Thread | None = None
        self.on_ready = None                 # called with (name) when a background look-up finishes
        if path is not None and path.exists():
            try:
                d = json.loads(path.read_text(encoding="utf-8"))
                self.pages, self.names, self.trees = d.get("pages", {}), d.get("names", {}), d.get("trees", {})
                self.advised = d.get("advised", {})
            except (OSError, ValueError):
                pass

    @staticmethod
    def key(name: str) -> str:
        return re.sub(r"[^a-z0-9]", "", name.lower())

    def titles(self) -> list[str]:
        """Names of the item pages in the cache (not the 'several pages share this name' ones)."""
        return [p["title"] for p in list(self.pages.values()) if isinstance(p, dict) and p.get("title")
                and "disambiguation" not in (p.get("tags") or [])]

    def save(self) -> None:
        with self.lock:
            if self.path is None or not self.dirty:
                return
            data = json.dumps({"pages": self.pages, "names": self.names, "trees": self.trees,
                               "advised": self.advised},
                              ensure_ascii=False, separators=(",", ":"))
            self.dirty = False
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(data, encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass

    def should_post(self, name: str, days: float = 7.0) -> bool:
        """True (and remembered) if this item's advice wasn't sent to Discord in the last `days` days."""
        k = self.key(clean_name(name))
        now = self.clock()
        with self.lock:
            if now - self.advised.get(k, 0) < days * 86400:
                return False
            self.advised[k] = now
            self.dirty = True
        return True

    def _fresh(self, page: dict | None) -> bool:
        if not page:
            return False
        days = MISSING_DAYS if page.get("missing") else CACHE_DAYS
        return self.clock() - page.get("t", 0) < days * 86400

    def _get_page(self, page_slug: str) -> dict | None:
        """One page, from the cache or the wiki (rate limited). None = wiki not reachable."""
        with self.lock:
            page = self.pages.get(page_slug)
        if self._fresh(page):
            return page
        wait = self.gap - (time.monotonic() - self.last_fetch)
        if wait > 0:
            time.sleep(wait)
        self.last_fetch = time.monotonic()
        status, body = self.fetch(WIKI + page_slug)
        if status == 404:
            page = {"missing": True, "slug": page_slug, "title": "", "t": self.clock()}
        elif status == 200 and body:
            page = parse_page(body, page_slug)
            page["t"] = self.clock()
        else:
            self.errors += 1
            return page  # an old copy is better than nothing
        with self.lock:
            self.pages[page_slug] = page
            self.dirty = True
        return page

    def resolve(self, name: str, kind: str = "") -> dict | None:
        """The item page for a drop name (following a disambiguation page). Blocks while fetching."""
        name = clean_name(name)
        k = self.key(name)
        if not k:
            return None
        with self.lock:
            known = self.names.get(k)
        if known is not None:
            if known == "":
                with self.lock:
                    miss = self.pages.get("__missing__" + k)
                if self._fresh(miss):
                    return {"missing": True, "title": name, "slug": ""}
            else:
                page = self._get_page(known)
                if page and not page.get("missing"):
                    return page
        tries = [slug(name)]
        if kind in ("resource", "item", "quest"):
            tries.insert(0, slug(name) + "-misc")
        tries += [slug(name) + s for s in ("-misc", "-class", "-0") if slug(name) + s not in tries]
        page = None
        reached = False
        for s in tries[:3]:
            page = self._get_page(s)
            if page is None:
                continue
            reached = True
            if page.get("missing"):
                continue
            if page.get("disambiguation"):
                follow = pick_option(page, kind)
                if not follow:
                    continue
                page = self._get_page(follow)
                if not page or page.get("missing"):
                    continue
            with self.lock:
                self.names[k] = page["slug"]
                self.dirty = True
            return page
        if reached:
            with self.lock:
                self.names[k] = ""
                self.pages["__missing__" + k] = {"missing": True, "t": self.clock()}
                self.dirty = True
            return {"missing": True, "title": name, "slug": ""}
        return None

    def cached(self, name: str) -> dict | None:
        """The page if it's already known (no fetching)."""
        k = self.key(clean_name(name))
        with self.lock:
            s = self.names.get(k)
            if s is None:
                return None
            if s == "":
                return {"missing": True, "title": name, "slug": ""}
            return self.pages.get(s)

    # background worker
    def start(self) -> None:
        if self.worker is None or not self.worker.is_alive():
            self.worker = threading.Thread(target=self._work, daemon=True)
            self.worker.start()

    def _work(self) -> None:
        while True:
            job = self.q.get()
            try:
                if job[0] == "item":
                    _, name, kind = job
                    self.resolve(name, kind)
                    if self.on_ready:
                        self.on_ready(name)
                elif job[0] == "tree":
                    self.tree(job[1])
                self.save()
            except Exception:   # a bad page must never stop the helper
                self.errors += 1
            finally:
                with self.lock:
                    self.busy.discard(job[1])

    def lookup(self, name: str, kind: str = "") -> dict | None:
        """Cached page now, or None and fetch it in the background."""
        name = clean_name(name)
        page = self.cached(name)
        if page is not None and (page.get("missing") or self._fresh(page)):
            return page
        with self.lock:
            if name in self.busy:
                return page
            self.busy.add(name)
        self.start()
        self.q.put(("item", name, kind))
        return page

    def queue_tree(self, goal: str) -> None:
        with self.lock:
            if goal in self.busy:
                return
            self.busy.add(goal)
        self.start()
        self.q.put(("tree", goal))

    def tree(self, goal: str, depth: int = TREE_DEPTH) -> dict:
        """Everything a goal needs, all the way down: {"items": {name: total qty}, "lines": [(depth, name, qty)]}.
        Blocks while fetching (at most TREE_PAGES pages)."""
        with self.lock:
            old = self.trees.get(goal)
        if old and self.clock() - old.get("t", 0) < CACHE_DAYS * 86400:
            return old
        items: dict[str, int] = {}
        lines: list[tuple[int, str, int]] = []
        budget = [TREE_PAGES]
        seen: set[str] = set()

        def walk(page: dict | None, mult: int, d: int) -> None:
            if not page or page.get("missing") or d > depth or budget[0] <= 0:
                return
            for r in page.get("requires", []):
                qty = r["qty"] * mult
                items[r["name"]] = items.get(r["name"], 0) + qty
                lines.append((d, r["name"], qty))
                if r["slug"] in seen:
                    continue
                seen.add(r["slug"])
                budget[0] -= 1
                walk(self._get_page(r["slug"]), qty, d + 1)

        root = self.resolve(goal)
        walk(root, 1, 1)
        out = {"t": self.clock(), "title": (root or {}).get("title", goal), "items": items, "lines": lines,
               "found": bool(root and not root.get("missing"))}
        with self.lock:
            self.trees[goal] = out
            self.dirty = True
        return out

    def goal_items(self, goals: list[str]) -> set[str]:
        """Names of everything the goals need (from trees already built; missing trees are queued)."""
        out: set[str] = set()
        for g in goals:
            with self.lock:
                t = self.trees.get(g)
            if t is None:
                self.queue_tree(g)
                continue
            out.update(t.get("items", {}))
        return out

    def summary(self, page: dict) -> list[str]:
        """A few lines about one item page."""
        if not page or page.get("missing"):
            return ["No AQW Wiki page found."]
        out = [f"{page['title']}" + (f" ({page['type']})" if page.get("type") else "")
               + (f" - sellback {page['sellback']}" if page.get("sellback") else "")]
        if page.get("desc"):
            out.append(page["desc"][:200])
        badges = sorted(set(page.get("badges", [])) | (set(page.get("tags", [])) &
                                                         {"rare", "seasonal", "legend", "specialoffer"}))
        if badges:
            out.append("Tags: " + ", ".join(badges))
        if page.get("dropped_by"):
            out.append("Dropped by: " + ", ".join(page["dropped_by"][:6]) +
                       (" ..." if len(page["dropped_by"]) > 6 else ""))
        if page.get("requires"):
            out.append("Merge needs: " + ", ".join(f"{r['name']} x{r['qty']}" for r in page["requires"][:8]))
        for label, k in (("Used to merge", "used_merge"), ("Merge shops", "used_shops"),
                         ("Quests", "used_quests"), ("Required for", "required_for")):
            if page.get(k):
                out.append(f"{label} ({len(page[k])}): " + ", ".join(page[k][:6]) + (" ..." if len(page[k]) > 6 else ""))
        if page.get("stack"):
            out.append(f"Stacks up to {page['stack']:,}")
        out.append(page.get("url") or WIKI + page.get("slug", ""))
        return out
