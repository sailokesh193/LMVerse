"""Spend Analyst: put every spend line into a UNSPSC category by walking the code tree, and learn how *this*
company files its spend.

How a line gets its category
  1. company memory  a person already confirmed a near-identical line from the same supplier -> reuse that code
                     (deterministic, no model call). Only human-confirmed lines become memory, so the co-worker's
                     own unreviewed guesses can never reinforce themselves.
  2. the co-worker   walks the tree segment -> family -> class -> commodity (unspsc_browse), sees similar confirmed
                     lines as precedents, and records a code with a confidence. Only real leaf codes are accepted.
  3. a person        checks lines below the confidence bar; every check (confirm or correct) becomes memory.

Evidence: each import ("period") is measured: right first time, settled from memory, needed a person. That is
the weekly "proof it improves" line on the co-worker's page.

The code list is a sample of the UNSPSC code set (about 120 codes, titles shortened) so the demo runs offline;
`load_codes()` takes the official code set (code, title rows) for production use.
"""

from __future__ import annotations

import csv
import re
import threading
import time

from .store import new_id
from .tools import CATALOG, Tool, ToolContext, _obj

EVENT = "spend_imported"
REVIEW_BELOW = 0.8          # co-worker confidence under this goes to a person
MEMORY_MATCH = 0.6          # word overlap (same supplier) needed to reuse a confirmed code
SCRIPT_ACTOR = "replay-reviewer"
CURRENCY = "EUR"

# ---- the code tree (sample of UNSPSC) -------------------------------------------------------------------
SAMPLE_CODES = [
    ("14000000", "Paper Materials and Products"),
    ("14110000", "Paper products"),
    ("14111500", "Printing and writing paper"), ("14111507", "Printer or copier paper"),
    ("14111700", "Personal paper products"), ("14111703", "Paper towels"), ("14111704", "Toilet tissue"),
    ("15000000", "Fuels and Fuel Additives and Lubricants"),
    ("15100000", "Fuels"), ("15101500", "Petroleum and distillates"),
    ("27000000", "Tools and General Machinery"),
    ("27110000", "Hand tools"), ("27111700", "Wrenches and drivers"),
    ("31000000", "Manufacturing Components and Supplies"),
    ("31160000", "Hardware"), ("31161500", "Screws"),
    ("40000000", "Distribution and Conditioning Systems and Equipment"),
    ("40140000", "Fluid and gas distribution"), ("40142000", "Hoses"),
    ("43000000", "Information Technology Broadcasting and Telecommunications"),
    ("43190000", "Communications devices and accessories"),
    ("43191500", "Personal communication devices"), ("43191501", "Mobile phones"),
    ("43210000", "Computer equipment and accessories"),
    ("43211500", "Computers"), ("43211503", "Notebook computers"), ("43211507", "Desktop computers"),
    ("43211509", "Tablet computers"),
    ("43211700", "Computer data input devices"), ("43211706", "Keyboards"), ("43211708", "Mouse or trackballs"),
    ("43211900", "Computer displays"), ("43211902", "Liquid crystal display (LCD) monitors"),
    ("43230000", "Software"),
    ("43231500", "Business function specific software"), ("43232300", "Data management and query software"),
    ("43233200", "Security and protection software"),
    ("44000000", "Office Equipment and Accessories and Supplies"),
    ("44100000", "Office machines and their supplies"),
    ("44103100", "Printer and photocopier supplies"), ("44103103", "Toner"),
    ("44120000", "Office supplies"),
    ("44121600", "Desk supplies"), ("44121615", "Staplers"),
    ("44121700", "Writing instruments"), ("44121704", "Ball point pens"),
    ("44122000", "Folders and binders and indexes"),
    ("47000000", "Cleaning Equipment and Supplies"),
    ("47130000", "Cleaning and janitorial supplies"),
    ("47131700", "Restroom supplies"), ("47131800", "Cleaning and disinfecting solutions"),
    ("50000000", "Food Beverage and Tobacco Products"),
    ("50200000", "Beverages"), ("50201700", "Coffee and tea"), ("50202300", "Non alcoholic beverages"),
    ("56000000", "Furniture and Furnishings"),
    ("56100000", "Accommodation furniture"), ("56101500", "Furniture"),
    ("56110000", "Commercial and industrial furniture"), ("56112100", "Seating"),
    ("72000000", "Building and Facility Construction and Maintenance Services"),
    ("72100000", "Building and facility maintenance and repair services"),
    ("72101500", "Building support services"), ("72102900", "Facility maintenance and repair services"),
    ("76000000", "Industrial Cleaning Services"),
    ("76110000", "Cleaning and janitorial services"),
    ("76111500", "General building and office cleaning and maintenance services"),
    ("78000000", "Transportation and Storage and Mail Services"),
    ("78100000", "Mail and cargo transport"), ("78102200", "Postal and small parcel and courier services"),
    ("78110000", "Passenger transport"), ("78111500", "Passenger air transportation"),
    ("78111800", "Passenger road transportation"),
    ("80000000", "Management and Business Professionals and Administrative Services"),
    ("80100000", "Management advisory services"),
    ("80101500", "Business and corporate management consultation services"), ("80101600", "Project management"),
    ("80110000", "Human resources services"), ("80111600", "Temporary personnel services"),
    ("80140000", "Marketing and distribution"), ("80141600", "Sales and business promotion activities"),
    ("81000000", "Engineering and Research and Technology Based Services"),
    ("81110000", "Computer services"),
    ("81111500", "Software or hardware engineering"), ("81111800", "System and system component administration services"),
    ("81112000", "Data services"), ("81112100", "Internet services"), ("81112200", "Software maintenance and support"),
    ("83000000", "Public Utilities and Public Sector Related Services"),
    ("83100000", "Utilities"), ("83101500", "Water and sewer utilities"), ("83101800", "Electric utilities"),
    ("83110000", "Telecommunications media services"), ("83111600", "Mobile communications services"),
    ("86000000", "Education and Training Services"),
    ("86100000", "Vocational training"), ("86101700", "Non scientific vocational training services"),
    ("90000000", "Travel and Food and Lodging and Entertainment Services"),
    ("90100000", "Restaurants and catering"), ("90101600", "Banquet and catering services"),
    ("90110000", "Hotels and lodging and meeting facilities"), ("90111500", "Hotels and motels and inns"),
    ("90111600", "Meeting facilities"),
    ("90120000", "Travel facilitation"), ("90121500", "Travel agents"),
]

LEVELS = ("segment", "family", "class", "commodity")


def _level(code: str) -> str:
    if code[2:] == "000000":
        return "segment"
    if code[4:] == "0000":
        return "family"
    return "class" if code[6:] == "00" else "commodity"


def _parent(code: str) -> str | None:
    lv = _level(code)
    return {"segment": None, "family": code[:2] + "000000", "class": code[:4] + "0000", "commodity": code[:6] + "00"}[lv]


class Tree:
    def __init__(self, rows):
        self.nodes: dict[str, dict] = {}
        for code, title in rows:
            code = str(code).strip()
            if re.fullmatch(r"\d{8}", code):
                self.nodes[code] = {"code": code, "title": str(title).strip(), "level": _level(code), "children": []}
        for c, n in sorted(self.nodes.items()):
            p = _parent(c)
            n["parent"] = p if p in self.nodes else None
            if n["parent"]:
                self.nodes[p]["children"].append(c)
        self.roots = sorted(c for c, n in self.nodes.items() if n["parent"] is None)

    def leaf(self, code: str) -> bool:
        n = self.nodes.get(code)
        return bool(n and not n["children"] and n["level"] in ("class", "commodity"))

    def path(self, code: str) -> list[dict]:
        out = []
        while code and code in self.nodes:
            out.append({"code": code, "title": self.nodes[code]["title"]})
            code = self.nodes[code]["parent"]
        return out[::-1]

    def title(self, code: str | None) -> str:
        return (self.nodes.get(code or "") or {}).get("title", "")


TREE = Tree(SAMPLE_CODES)


def load_codes(path: str) -> int:
    """Replace the sample with the official UNSPSC code set (CSV with a code and a title column)."""
    global TREE
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for r in csv.reader(fh):
            code = next((x for x in r if re.fullmatch(r"\s*\d{8}\s*", x or "")), None)
            title = next((x for x in r if x and not re.fullmatch(r"\s*\d+\s*", x)), None)
            if code and title:
                rows.append((code.strip(), title))
    if len(rows) < 50:
        raise ValueError("that file does not look like a UNSPSC code set")
    TREE = Tree(rows)
    return len(TREE.nodes)


# ---- words ----------------------------------------------------------------------------------------------
_MONTHS = ("january february march april may june july august september october november december jan feb mar apr "
           "jun jul aug sep sept oct nov dec januar februar märz maerz juni juli oktober dezember")
_STOP = set(_MONTHS.split()) | {"and", "for", "the", "of", "to", "on", "per", "with", "from", "in", "a", "an",
                                "x", "pcs", "und", "für", "der", "die", "das"}


def words(s: str) -> set[str]:
    out = set()
    for w in re.split(r"[^0-9a-zäöüß]+", (s or "").lower()):
        if len(w) < 2 or any(ch.isdigit() for ch in w) or w in _STOP:
            continue
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.add(w)
    return out


def overlap(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


# ---- sandbox spend: four weeks of lines from the same suppliers, with the company's own filing rules ---------
HOUSE = {  # how this (fictional) company files spend where a general answer would differ
    "cloud": "We file cloud hosting and usage under Data services (81112000), not under software.",
    "sap": "We file SAP and other IT implementation consultancy under Software or hardware engineering (81111500), not management consulting.",
    "fee": "We file travel agency booking fees under Travel agents (90121500), not under the trip itself.",
    "plans": "We file mobile plans and SIMs under Mobile communications services (83111600); only handsets are Mobile phones.",
    "labour": "Call-outs that are mainly labour go under Facility maintenance and repair services (72102900), not under the part.",
}
# (supplier, description, amount, correct code, house rule or None)
REPLAY_WEEKS = [
    [("Brightline Office Supply", "A4 copy paper 80g, 10 boxes", 245.00, "14111507", None),
     ("Brightline Office Supply", "Toner cartridge TN-2420 black x4", 300.00, "44103103", None),
     ("Nimbus Cloud Services", "Compute & storage usage October", 3120.00, "81112000", "cloud"),
     ("Orbis Consulting", "SAP S/4 rollout support, 6 consultant days", 7800.00, "81111500", "sap"),
     ("Kestrel Travel", "Flight MUC-AMS return, J. Weber", 412.00, "78111500", None),
     ("Kestrel Travel", "Booking service fee", 25.00, "90121500", "fee"),
     ("Mobilink", "Mobile plans 12 SIMs, October", 540.00, "83111600", "plans"),
     ("Clearview Facility Services", "Büroreinigung Oktober", 1850.00, "76111500", None),
     ("Skillwell Training GmbH", "Excel advanced course, 3 participants", 1350.00, "86101700", None),
     ("Talentbridge Staffing", "Temporary AP clerk, weeks 42-43", 3360.00, "80111600", None)],
    [("Brightline Office Supply", "A4 copy paper 80g, 6 boxes", 147.00, "14111507", None),
     ("Nimbus Cloud Services", "Compute & storage usage November", 3290.00, "81112000", "cloud"),
     ("Orbis Consulting", "SAP S/4 rollout support, 4 consultant days", 5200.00, "81111500", "sap"),
     ("Kestrel Travel", "Flight MUC-CDG return, A. Novak", 388.00, "78111500", None),
     ("Kestrel Travel", "Booking service fee", 25.00, "90121500", "fee"),
     ("Mobilink", "Mobile plans 12 SIMs, November", 540.00, "83111600", "plans"),
     ("Brightline Office Supply", "Coffee beans 1kg x6, kitchen", 96.00, "50201700", None),
     ("Ferrocraft Industrial Parts", "Hydraulic hose DN25, 10 m", 236.00, "40142000", None),
     ("Clearview Facility Services", "Büroreinigung November", 1850.00, "76111500", None),
     ("Ferrocraft Industrial Parts", "Call-out: replace leaking hose on press 3 (labour 3h)", 390.00, "72102900", "labour")],
    [("Brightline Office Supply", "Toner TN-2420 black x2", 150.00, "44103103", None),
     ("Nimbus Cloud Services", "Compute & storage usage December", 3405.00, "81112000", "cloud"),
     ("Orbis Consulting", "Process review workshop, 2 days", 2600.00, "80101500", None),
     ("Kestrel Travel", "Hotel Amsterdam 2 nights, J. Weber", 310.00, "90111500", None),
     ("Kestrel Travel", "Booking service fee", 25.00, "90121500", "fee"),
     ("Mobilink", "Mobile plans 14 SIMs, December", 630.00, "83111600", "plans"),
     ("Ferrocraft Industrial Parts", "Call-out: hose replacement press 1 (labour 2h)", 260.00, "72102900", "labour"),
     ("Talentbridge Staffing", "Temporary AP clerk, week 44", 1680.00, "80111600", None),
     ("Polar Courier", "Express documents to Lyon", 48.00, "78102200", None),
     ("Stadtwerke Nordheim", "Strom Abschlag Dezember", 2100.00, "83101800", None)],
    [("Brightline Office Supply", "A4 copy paper 80g, 8 boxes", 196.00, "14111507", None),
     ("Brightline Office Supply", "Coffee beans 1kg x4", 64.00, "50201700", None),
     ("Nimbus Cloud Services", "Compute & storage usage January", 3380.00, "81112000", "cloud"),
     ("Orbis Consulting", "SAP S/4 rollout support, 5 consultant days", 6500.00, "81111500", "sap"),
     ("Kestrel Travel", "Flight MUC-AMS return, A. Novak", 405.00, "78111500", None),
     ("Kestrel Travel", "Hotel Lyon 1 night", 140.00, "90111500", None),
     ("Mobilink", "Mobile plans 14 SIMs, January", 630.00, "83111600", "plans"),
     ("Clearview Facility Services", "Büroreinigung Januar", 1850.00, "76111500", None),
     ("Polar Courier", "Express parcel to Milan", 61.00, "78102200", None),
     ("Mobilink", "Smartphone replacement, 2 devices", 780.00, "43191501", None)],
]


class Spend:
    def __init__(self, svc):
        self.svc, self.store = svc, svc.store
        self.lock = threading.RLock()
        self.replaying = False

    # ---- who does the work ---------------------------------------------------------------------------------
    def analysts(self) -> list[dict]:
        return [w for w in self.store.list("worker", status="active") if EVENT in (w.get("triggers") or [])]

    def _owners(self) -> set[str]:
        return {w["id"] for w in self.analysts()} | {"team"}

    # ---- memory: human-confirmed lines -------------------------------------------------------------------------
    def memory(self, owners: set[str] | None = None) -> list[dict]:
        ms = self.store.list("spend_memory", limit=20000)  # newest first
        return [m for m in ms if owners is None or m["parent"] in owners]

    def recall(self, supplier: str, desc: str, owners: set[str]) -> dict | None:
        """A confirmed line from the same supplier that says (almost) the same thing."""
        ws = words(desc)
        best, score = None, 0.0
        for m in self.memory(owners):
            if m["supplier"].lower() != supplier.lower():
                continue
            s = overlap(ws, set(m["words"]))
            if s > score + 1e-9:  # newest first: a later correction wins a tie
                best, score = m, s
        return {**best, "score": round(score, 2)} if best and score >= MEMORY_MATCH else None

    def precedents(self, supplier: str, desc: str, owners: set[str], k: int = 2) -> list[dict]:
        ws = words(desc)
        scored = []
        seen = set()
        for m in self.memory(owners):
            key = (m["supplier"].lower(), m["desc"].lower())
            if key in seen:
                continue
            seen.add(key)
            s = overlap(ws, set(m["words"])) + (0.25 if m["supplier"].lower() == supplier.lower() else 0)
            if s >= 0.3:
                scored.append((s, m))
        scored.sort(key=lambda x: -x[0])
        return [m for _, m in scored[:k]]

    def _remember(self, line: dict, code: str, by: str, note: str) -> None:
        owner = line.get("worker") or next(iter(sorted(self._owners() - {"team"})), "team")
        self.store.put("spend_memory", {"id": new_id("sm"), "parent": owner, "supplier": line["supplier"],
                                        "desc": line["desc"], "words": sorted(words(line["desc"])), "code": code,
                                        "by": by, "note": note[:300], "line": line["id"]})

    # ---- import -----------------------------------------------------------------------------------------------
    def next_week(self) -> int:
        used = {b.get("week") for b in self.store.list("spend_batch", limit=500) if b.get("sandbox")}
        return next((i for i in range(1, len(REPLAY_WEEKS) + 1) if i not in used), 0)

    def import_lines(self, rows: list[dict], actor: str, period: str | None = None, week: int | None = None,
                     replay: bool = False) -> dict:
        rows = [r for r in rows if str(r.get("description", "")).strip()]
        if not rows:
            raise ValueError("no spend lines to import")
        with self.lock:
            n = len(self.store.list("spend_batch", limit=100000)) + 1
            bid = f"SPEND-{n}"
            while self.store.get("spend_batch", bid):
                n += 1
                bid = f"SPEND-{n}"
            iso = time.strftime("%G-W%V")
            b = self.store.put("spend_batch", {
                "id": bid, "status": "classifying", "period": period or iso, "week": week, "sandbox": week is not None,
                "replay": replay, "actor": actor, "lines": len(rows), "stats": None})
            owners = self._owners()
            pending = 0
            for i, r in enumerate(rows):
                sup, desc = str(r.get("supplier") or "Unknown supplier").strip()[:120], str(r["description"]).strip()[:300]
                lid = f"{bid}-{i + 1}"
                line = {"id": lid, "parent": bid, "status": "new", "supplier": sup, "desc": desc,
                        "amount": round(float(r.get("amount") or 0), 2), "currency": r.get("currency") or CURRENCY,
                        "code": None, "first_code": None, "first_by": None, "confidence": None, "why": "",
                        "worker": None, "final_code": None, "reviewed_by": None, "truth": r.get("truth"),
                        "house": r.get("house"), "history": []}
                m = self.recall(sup, desc, owners)
                if m:
                    line.update(status="classified", code=m["code"], first_code=m["code"], first_by="memory",
                                confidence=1.0, why=f"same as confirmed line '{m['desc']}'",
                                worker=m["parent"] if m["parent"] != "team" else None,
                                history=[{"t": time.time(), "by": "memory", "what": f"{m['code']} from '{m['desc']}'"}])
                else:
                    pending += 1
                self.store.put("spend_line", line)
        if pending and not self.analysts():  # nobody to classify them: a person does
            for l in self.store.list("spend_line", parent=bid, status="new", limit=1000):
                self.store.update("spend_line", l["id"], status="to_review", asked=True)
        if pending and self.analysts():
            self.svc.trigger(EVENT, bid, f"New spend import {bid} ({b['period']}): {pending} of {len(rows)} lines need a "
                             "UNSPSC category (the rest were settled from company memory). Read them with spend_lines, "
                             "walk the code tree with unspsc_browse, and record codes with spend_classify.")
        else:
            self.finish(bid)
        return self.batch(bid)

    def import_week(self, actor: str, week: int | None = None, replay: bool = False) -> dict:
        week = week or self.next_week()
        if not week:
            raise ValueError("all sandbox weeks are imported; reset spend to start again")
        rows = [{"supplier": s, "description": d, "amount": a, "truth": c, "house": h} for s, d, a, c, h in REPLAY_WEEKS[week - 1]]
        return self.import_lines(rows, actor, period=f"Sandbox week {week}", week=week, replay=replay)

    # ---- the co-worker's work ---------------------------------------------------------------------------------
    def classify(self, lid: str, code: str, confidence: float, why: str, by: str) -> dict:
        line = self.store.get("spend_line", lid)
        if line is None:
            raise KeyError(f"no spend line {lid}")
        code = re.sub(r"\D", "", str(code or ""))
        node = TREE.nodes.get(code)
        if node is None:
            raise ValueError(f"{code or '(empty)'} is not in the code tree; browse with unspsc_browse")
        if not TREE.leaf(code):
            kids = ", ".join(f"{c} {TREE.title(c)}" for c in node["children"][:6])
            raise ValueError(f"{code} is a {node['level']} ({node['title']}); go one level down: {kids}")
        if line["status"] not in ("new", "classified", "to_review"):
            raise ValueError(f"{lid} was already checked by a person")
        conf = max(0.0, min(1.0, float(confidence)))
        wid = (self.store.get("worker", by) or {}).get("id")
        upd = {"code": code, "confidence": conf, "why": str(why or "")[:300],
               "status": "classified" if conf >= REVIEW_BELOW else "to_review", "asked": line.get("asked") or conf < REVIEW_BELOW,
               "history": line["history"] + [{"t": time.time(), "by": (self.store.get("worker", by) or {}).get("name", by),
                                              "what": f"{code} ({conf:.0%}): {str(why or '')[:120]}"}]}
        if not line.get("first_code"):
            upd.update(first_code=code, first_by="co-worker", worker=wid)
        return self.store.update("spend_line", lid, **upd)

    def after_run(self, run: dict) -> None:
        """The co-worker finished a batch: whatever it did not settle goes to a person; the replay reviewer acts now."""
        bid = run.get("task_ref")
        if not self.store.get("spend_batch", bid or ""):
            return
        if any(r["status"] in ("running", "waiting_approval") for r in self.store.list("run", limit=200)
               if r.get("task_ref") == bid and r["id"] != run["id"]):
            return
        for l in self.store.list("spend_line", parent=bid, limit=1000):
            if l["status"] == "new":
                self.store.update("spend_line", l["id"], status="to_review", worker=run["parent"], asked=True,
                                  history=l["history"] + [{"t": time.time(), "by": "platform", "what": "not classified by the co-worker"}])
        self.finish(bid)

    def finish(self, bid: str) -> None:
        b = self.store.get("spend_batch", bid)
        if b.get("replay"):
            self.play_reviewer(bid)
        lines = self.store.list("spend_line", parent=bid, limit=1000)
        done = all(l["status"] in ("classified", "confirmed", "corrected") for l in lines)
        self.store.update("spend_batch", bid, status="done" if done else "reviewing", stats=self.batch_stats(lines))

    # ---- people -----------------------------------------------------------------------------------------------
    def review(self, lid: str, code: str, actor: str, note: str = "") -> dict:
        line = self.store.get("spend_line", lid)
        if line is None:
            raise KeyError(f"no spend line {lid}")
        code = re.sub(r"\D", "", str(code or ""))
        if not TREE.leaf(code):
            raise ValueError("choose a class or commodity code from the tree")
        corrected = bool(line.get("code")) and code != line["code"]
        changed_first = bool(line.get("first_code")) and code != line["first_code"]
        status = "corrected" if (corrected or not line.get("code")) else "confirmed"
        line = self.store.update("spend_line", lid, status=status, final_code=code, code=code, reviewed_by=actor, note=note[:300],
                                 history=line["history"] + [{"t": time.time(), "by": actor, "what": f"{status} {code}"
                                                             + (f": {note[:160]}" if note else "")}])
        self._remember(line, code, actor, note)
        if changed_first and line.get("first_by") == "co-worker" and line.get("worker"):
            m = self.svc.learning.capture(line["worker"], "correction",
                                          f"Spend line '{line['desc']}' ({line['supplier']}) was filed under "
                                          f"{line['first_code']} {TREE.title(line['first_code'])}. The person changed it to "
                                          f"{code} {TREE.title(code)}" + (f": {note}" if note else "."), ref=lid, diagnose=False)
            if m:  # the fix is already in place: the corrected line is company memory now
                self.store.update("mistake", m["id"], status="fixed", fixed_by=actor, fixed_at=time.time(),
                                  diagnosis={"category": "fact", "summary": "category filed differently by this company"},
                                  fix={"kind": "memory", "ref": lid, "text": f"'{line['desc']}' -> {code} {TREE.title(code)}"})
        b = self.store.get("spend_batch", line["parent"])
        if b and not b.get("replay"):
            lines = self.store.list("spend_line", parent=b["id"], limit=1000)
            done = all(l["status"] in ("classified", "confirmed", "corrected") for l in lines)
            self.store.update("spend_batch", b["id"], status="done" if done else "reviewing", stats=self.batch_stats(lines))
        return line

    def play_reviewer(self, bid: str) -> None:
        """Replay only: a scripted reviewer checks every line against the answer key, like a careful buyer would."""
        for l in self.store.list("spend_line", parent=bid, limit=1000):
            if l["status"] in ("confirmed", "corrected") or not l.get("truth"):
                continue
            note = HOUSE.get(l.get("house") or "", "") if l.get("code") != l["truth"] else ""
            self.review(l["id"], l["truth"], SCRIPT_ACTOR, note)

    # ---- measures ----------------------------------------------------------------------------------------------
    @staticmethod
    def batch_stats(lines: list[dict]) -> dict:
        n = len(lines)
        checked = [l for l in lines if l.get("final_code")]
        right = [l for l in checked if l.get("first_code") == l["final_code"]]
        mem = [l for l in lines if l.get("first_by") == "memory"]
        person = [l for l in lines if l.get("asked") or l["status"] == "to_review"
                  or (l.get("final_code") and l.get("first_code") != l["final_code"])]
        pct = lambda a, b: round(100 * a / b, 1) if b else None  # noqa: E731
        return {"lines": n, "checked": len(checked), "right_first_time": pct(len(right), len(checked)),
                "from_memory": pct(len(mem), n), "needed_person": pct(len(person), n),
                "amount": round(sum(l["amount"] for l in lines), 2), "to_review": sum(l["status"] == "to_review" for l in lines)}

    def evidence(self, wid: str) -> dict | None:
        owned = {l["parent"] for l in self.store.list("spend_line", limit=20000) if l.get("worker") == wid}
        if not owned and EVENT not in ((self.store.get("worker", wid) or {}).get("triggers") or []):
            return None
        pts = []
        for b in sorted(self.store.list("spend_batch", limit=500), key=lambda b: b["created"]):
            s = self.batch_stats(self.store.list("spend_line", parent=b["id"], limit=1000))
            if b["status"] == "classifying":
                continue  # still being worked on: measured once the co-worker is done
            pts.append({"period": b["period"], "id": b["id"], "n": s["lines"], "checked": s["checked"],
                        "values": {"right_first_time": s["right_first_time"], "from_memory": s["from_memory"],
                                   "needed_person": s["needed_person"]}})
        return {"kind": "spend", "unit": "%", "points": pts,
                "series": [{"key": "right_first_time", "label": "Right first time", "better": "up"},
                           {"key": "from_memory", "label": "Settled from company memory", "better": "up"},
                           {"key": "needed_person", "label": "Needed a person", "better": "down"}],
                "note": "Each point is one spend import. Right first time counts lines a person checked."
                        + (" Sandbox weeks are replayed imports, not calendar weeks." if any(b.get("sandbox") for b in
                                                                                             self.store.list("spend_batch", limit=500)) else "")}

    # ---- views -------------------------------------------------------------------------------------------------
    def _view(self, l: dict) -> dict:
        v = {k: l.get(k) for k in ("id", "parent", "status", "supplier", "desc", "amount", "currency", "code", "first_code",
                                     "first_by", "confidence", "why", "final_code", "reviewed_by", "note", "history")}
        v["path"] = TREE.path(l["code"]) if l.get("code") else []
        v["first_title"] = TREE.title(l.get("first_code"))
        return v

    def batch(self, bid: str) -> dict:
        b = self.store.get("spend_batch", bid)
        if b is None:
            raise KeyError(f"no spend import {bid}")
        lines = self.store.list("spend_line", parent=bid, limit=1000, newest_first=False)
        return {**b, "items": [self._view(l) for l in lines], "stats": self.batch_stats(lines)}

    def human_queue(self) -> list[dict]:
        todo = [l for l in self.store.list("spend_line", status="to_review", limit=2000)
                if not (self.store.get("spend_batch", l["parent"]) or {}).get("replay")]
        if not todo:
            return []
        return [{"kind": "spend_review", "id": "spend_review", "count": len(todo),
                 "amount": round(sum(l["amount"] for l in todo), 2), "batches": sorted({l["parent"] for l in todo})}]

    def overview(self) -> dict:
        batches = sorted(self.store.list("spend_batch", limit=200), key=lambda b: -b["created"])
        lines = self.store.list("spend_line", limit=20000)
        settled = [l for l in lines if l.get("code") and l["status"] != "to_review"]
        by_seg: dict[str, dict] = {}
        for l in settled:
            p = TREE.path(l["code"])
            seg = p[0] if p else {"code": "?", "title": "Other"}
            d = by_seg.setdefault(seg["code"], {"code": seg["code"], "title": seg["title"], "amount": 0.0, "lines": 0})
            d["amount"] = round(d["amount"] + l["amount"], 2)
            d["lines"] += 1
        names = {w["id"]: w["name"] for w in self.store.list("worker")}
        return {
            "batches": [{**b, "stats": self.batch_stats([l for l in lines if l["parent"] == b["id"]])} for b in batches],
            "to_review": [self._view(l) for l in sorted((l for l in lines if l["status"] == "to_review"), key=lambda l: l["id"])],
            "recent": [self._view(l) for l in sorted(lines, key=lambda l: -l["updated"])[:40]],
            "by_category": sorted(by_seg.values(), key=lambda d: -d["amount"]),
            "analysts": [{"id": w["id"], "name": w["name"]} for w in self.analysts()],
            "memory": len(self.memory()), "next_week": self.next_week(), "weeks": len(REPLAY_WEEKS),
            "replaying": self.replaying, "codes": len(TREE.nodes), "review_below": REVIEW_BELOW,
            "stats": {"lines": len(lines), "settled": len(settled), "to_review": sum(l["status"] == "to_review" for l in lines),
                      "amount": round(sum(l["amount"] for l in settled), 2),
                      "from_memory": sum(l.get("first_by") == "memory" for l in lines)},
            "names": names,
        }

    def search(self, text: str, limit: int = 8) -> list[dict]:
        q = words(text)
        out = []
        for c, n in TREE.nodes.items():
            if not TREE.leaf(c):
                continue
            own = words(n["title"])
            up = set().union(*(words(p["title"]) for p in TREE.path(c)[:-1])) if TREE.path(c)[:-1] else set()
            s = 2 * len(q & own) + len(q & up)
            if s:
                out.append((s, c))
        out.sort(key=lambda x: (-x[0], x[1]))
        return [{"code": c, "title": TREE.title(c), "path": " > ".join(p["title"] for p in TREE.path(c))} for _, c in out[:limit]]

    # ---- replay: four sandbox weeks with a scripted reviewer --------------------------------------------------
    def replay(self, actor: str, timeout_s: float = 3600) -> None:
        if not self.analysts():
            raise ValueError("hire the Spend Analyst first")
        if self.replaying:
            raise ValueError("a replay is already running")
        self.reset()
        self.replaying = True

        def go():
            try:
                for wk in range(1, len(REPLAY_WEEKS) + 1):
                    b = self.import_week(actor, wk, replay=True)
                    t0 = time.time()
                    while time.time() - t0 < timeout_s and self.store.get("spend_batch", b["id"])["status"] == "classifying":
                        time.sleep(1)
            finally:
                self.replaying = False
        threading.Thread(target=go, daemon=True, name="spend-replay").start()

    def reset(self) -> None:
        for k in ("spend_line", "spend_batch", "spend_memory"):
            for d in self.store.list(k, limit=100000):
                self.store.delete(k, d["id"])
        for m in self.store.list("mistake", limit=5000):
            if str(m.get("ref") or "").startswith("SPEND-"):
                self.store.delete("mistake", m["id"])


# ---- tools ---------------------------------------------------------------------------------------------------

def _sp(ctx: ToolContext) -> Spend:
    s = ctx.extra.get("spend")
    if s is None:
        raise RuntimeError("spend analysis is not available")
    return s


def t_lines(ctx, args):
    sp = _sp(ctx)
    bid = str(args.get("import_id") or ctx.run.get("task_ref") or "").strip()
    lines = [l for l in ctx.store.list("spend_line", parent=bid, limit=500, newest_first=False) if l["status"] in ("new", "to_review")] \
        if bid else [l for l in ctx.store.list("spend_line", status="new", limit=200)]
    if not lines:
        return "No lines need a category."
    owners = {ctx.worker["id"], "team"}
    out = []
    for l in lines[:40]:
        s = f"{l['id']} | {l['supplier']} | '{l['desc']}' | {l['amount']:,.2f} {l['currency']}"
        for m in sp.precedents(l["supplier"], l["desc"], owners):
            s += f"\n    similar line a person confirmed: '{m['desc']}' ({m['supplier']}) -> {m['code']} {TREE.title(m['code'])}" \
                 + (f" [{m['note']}]" if m.get("note") else "")
        out.append(s)
    return "\n".join(out)


def t_browse(ctx, args):
    codes = [re.sub(r"\D", "", str(c)) for c in (args.get("codes") or []) if str(c).strip()] or [""]
    out = []
    for c in codes[:8]:
        if not c:
            out.append("Segments:\n" + "\n".join(f"  {r} {TREE.title(r)}" for r in TREE.roots))
            continue
        n = TREE.nodes.get(c)
        if n is None:
            out.append(f"{c}: not in the code tree")
            continue
        head = " > ".join(f"{p['code']} {p['title']}" for p in TREE.path(c))
        if not n["children"]:
            out.append(f"{head}\n  (leaf: a line can be classified here)")
            continue
        kids = []
        for k in n["children"]:
            kn = TREE.nodes[k]
            kids.append(f"  {k} {kn['title']}" + (f"  [{len(kn['children'])} below]" if kn["children"] else "  (leaf)"))
        out.append(head + "\n" + "\n".join(kids))
    return "\n\n".join(out)


def t_search(ctx, args):
    hits = _sp(ctx).search(str(args.get("text", "")))
    return "\n".join(f"{h['code']} {h['title']}   ({h['path']})" for h in hits) or "No match: browse from the segments instead."


def t_classify(ctx, args):
    sp = _sp(ctx)
    out = []
    for it in (args.get("items") or [])[:60]:
        lid = str(it.get("line_id", "")).strip()
        try:
            l = sp.classify(lid, str(it.get("code", "")), float(it.get("confidence", 0.5)), str(it.get("why", "")), ctx.worker["id"])
            out.append(f"{lid}: {l['code']} {TREE.title(l['code'])}" + (" (a person will check it)" if l["status"] == "to_review" else ""))
        except Exception as e:  # noqa: BLE001  (report per line, keep the rest)
            out.append(f"{lid}: NOT recorded: {e}")
    return "\n".join(out) or "No items given."


TOOLS = [
    Tool("spend_lines", "The spend lines of an import that still need a UNSPSC category, with similar lines a person already "
         "confirmed (follow the company's choice for the same kind of purchase).",
         _obj({"import_id": {"type": "string"}}, []), "read", t_lines),
    Tool("unspsc_browse", "Walk the UNSPSC code tree: give no code for the segments, or one or more codes to see what is "
         "below them (segment > family > class > commodity). Leaves are where lines are classified.",
         _obj({"codes": {"type": "array", "items": {"type": "string"}}}, []), "read", t_browse),
    Tool("unspsc_search", "Suggest leaf codes whose titles match some words (a starting point; confirm by browsing).",
         _obj({"text": {"type": "string"}}, ["text"]), "read", t_search),
    Tool("spend_classify", "Record UNSPSC codes for spend lines (several at once). Only leaf codes are accepted. Confidence "
         "0-1; below 0.8 a person checks the line.",
         _obj({"items": {"type": "array", "items": {"type": "object", "properties": {
             "line_id": {"type": "string"}, "code": {"type": "string"}, "confidence": {"type": "number"},
             "why": {"type": "string"}}, "required": ["line_id", "code", "confidence"]}}}, ["items"]), "write", t_classify),
]
for _t in TOOLS:
    CATALOG[_t.name] = _t
