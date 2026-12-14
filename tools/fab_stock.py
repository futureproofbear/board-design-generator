#!/usr/bin/env python3
"""Parts availability and price snapshot for a board-house order (standard library only).

    python3 tools/fab_stock.py BOM.csv OUTDIR [--boards 5] [--attrition 0.10] [--attrition-min 5]
        [--alternates ALT.csv] [--thin 2.0] [--max-lead-days 30] [--no-distributors] [--all-distributors]
        [--currency USD]

BOM.csv: a BOM from tools/fab_outputs.py (jlc: Comment, Designator, Footprint, LCSC Part #, Manufacturer, MPN;
generic: References, Qty, Value, Footprint, Manufacturer, Part number). One line per part number.

Lines with the same part number and LCSC code are merged. For every part it needs
ceil(qty_per_board x boards x (1 + attrition)), and for passives (--passive-prefixes) at least qty x boards +
attrition-min, and looks it up, recording the source and UTC time of every value:

  1. JLCPCB's parts library (the public parts search behind jlcpcb.com/parts, no sign-in): by the LCSC code when
     the line has one (and checks the code is the same part number), else by the part number. Gives library type
     (basic / extended), stock and price breaks in USD.
  2. DigiKey (env digikey_client_id, digikey_client_secret) and Mouser (env mouser_api_key) for every line JLC
     cannot fill (or every line with --all-distributors): stock, lead time, price breaks, lifecycle.

Each line lands in one bucket:
  jlc_stock         JLC stock >= need: the assembler can place it from its own stock
  global_sourcing   JLC short or absent, a distributor has stock >= need (JLC Global Sourcing, or consign)
  lead_time         nobody has the stock; a lead time is known (manufacturer lead or pre-order)
  no_source         found, but nobody has stock and no lead time is known
  not_found         the part number is found nowhere: usually a typo or an invented number

and gets flags: lcsc_mismatch (the LCSC code is a different part number), thin (best stock < thin x need),
single_source (only one place has stock), lifecycle (not active), long_lead (lead > --max-lead-days).

Result per line: FAIL for not_found, lcsc_mismatch, no_source, and lead_time beyond --max-lead-days, unless
--alternates (CSV: MPN or Ref, Alt MPN, Alt LCSC, Note) lists an approved alternate for it; WARN for thin,
single_source, lifecycle and global_sourcing; else PASS.

Writes OUTDIR/stock_price_<YYYY-MM-DD>.csv (one row per line) and .json (the same plus the run settings and
totals), and prints a summary. Exit 2 when any line FAILs, 0 otherwise. JLC's Open API has no Global Sourcing,
pre-order or lead-time calls, so those values come from the distributors and are marked as such. The snapshot
is evidence for a quote, not a reservation: stock moves, so re-run it within a day or two of ordering.
"""
import argparse
import concurrent.futures as cf
import csv
import datetime as dt
import json
import math
import os
import re
import sys
import time
import urllib.parse
import urllib.request

UA = {"User-Agent": "bdgen-fab-stock/1.0", "Content-Type": "application/json", "Accept": "application/json"}
JLC_SEARCH = "https://jlcpcb.com/api/overseas-pcb-order/v1/shoppingCart/smtGood/selectSmtComponentList"


def now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def norm(pn):
    return re.sub(r"[^A-Z0-9]", "", (pn or "").upper())


def same_pn(a, b):
    """Same part number, allowing packaging suffixes (#PBF/#TRPBF, -TR, /TR, ,115) on either side."""
    a, b = norm(a), norm(b)
    if not a or not b:
        return False
    if a == b:
        return True
    if len(b) >= 6 and a.startswith(b):  # a library model name that appends a description to the part number
        return True
    strip = re.compile(r"(TRPBF|PBF|TR|CT|ND|REEL|115|118|135)$")
    return strip.sub("", a) == strip.sub("", b)


def http(url, body=None, headers=None, timeout=30, tries=3):
    for i in range(tries):
        try:
            data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
            req = urllib.request.Request(url, data=data, headers={**UA, **(headers or {})},
                                         method="POST" if data is not None else "GET")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except Exception as e:  # rate limits and resets: back off and retry
            err = e
            time.sleep(1.5 * (i + 1))
    raise err


def price_at(breaks, qty):
    """Unit price for qty from [(min_qty, price)], or None."""
    best = None
    for q, p in sorted(breaks):
        if p is None:
            continue
        if qty >= q or best is None:
            best = p
    return best


# ---------------------------------------------------------------- sources
def jlc(pn, lcsc):
    out = {"source": "jlcpcb.com parts search", "checked": now()}
    key = lcsc or pn
    try:
        d = http(JLC_SEARCH, {"keyword": key, "currentPage": 1, "pageSize": 25})
    except Exception as e:
        out["error"] = "%s: %s" % (e.__class__.__name__, e)
        return out
    items = (((d or {}).get("data") or {}).get("componentPageInfo") or {}).get("list") or []
    hit = None
    if lcsc:
        hit = next((x for x in items if (x.get("componentCode") or "").upper() == lcsc.upper()), None)
    if hit is None:
        hit = next((x for x in items if same_pn(x.get("componentModelEn"), pn)), None)
    if hit is None:
        out["found"] = False
        return out
    breaks = [(p.get("startNumber") or 1, p.get("productPrice")) for p in hit.get("componentPrices") or []]
    out.update(found=True, code=hit.get("componentCode"), mpn=hit.get("componentModelEn"),
               maker=hit.get("componentBrandEn"), library=hit.get("componentLibraryType"),
               stock=int(hit.get("stockCount") or 0), breaks=breaks, currency="USD",
               lcsc_mismatch=bool(lcsc and pn and not same_pn(hit.get("componentModelEn"), pn)))
    return out


_dk_token = {}


def digikey(pn):
    out = {"source": "DigiKey API v4", "checked": now()}
    cid, sec = os.environ.get("digikey_client_id"), os.environ.get("digikey_client_secret")
    if not (cid and sec):
        out["error"] = "no DigiKey credentials (digikey_client_id, digikey_client_secret)"
        return out
    try:
        if not _dk_token.get("t"):
            body = urllib.parse.urlencode({"client_id": cid, "client_secret": sec,
                                           "grant_type": "client_credentials"}).encode()
            req = urllib.request.Request("https://api.digikey.com/v1/oauth2/token", data=body, method="POST")
            with urllib.request.urlopen(req, timeout=30) as r:
                _dk_token["t"] = json.loads(r.read())["access_token"]
        d = http("https://api.digikey.com/products/v4/search/%s/productdetails" % urllib.parse.quote(pn, safe=""),
                 headers={"Authorization": "Bearer " + _dk_token["t"], "X-DIGIKEY-Client-Id": cid,
                          "X-DIGIKEY-Locale-Currency": "USD"}, tries=2)
    except Exception as e:
        msg = str(e)
        out.update(found=False) if "404" in msg else out.update(error="%s: %s" % (e.__class__.__name__, msg))
        return out
    p = d.get("Product") or {}
    if not p or not same_pn(p.get("ManufacturerProductNumber"), pn):
        out["found"] = False
        return out
    breaks = []
    for v in p.get("ProductVariations") or []:
        breaks += [(b.get("BreakQuantity"), b.get("UnitPrice")) for b in v.get("StandardPricing") or []]
    lead = p.get("ManufacturerLeadWeeks")
    out.update(found=True, mpn=p.get("ManufacturerProductNumber"), stock=int(p.get("QuantityAvailable") or 0),
               lead_days=int(float(lead) * 7) if lead and str(lead).replace(".", "").isdigit() else None,
               lifecycle=(p.get("ProductStatus") or {}).get("Status"), breaks=breaks, currency="USD")
    return out


def mouser(pn):
    out = {"source": "Mouser API v1", "checked": now()}
    key = os.environ.get("mouser_api_key")
    if not key:
        out["error"] = "no Mouser credentials (mouser_api_key)"
        return out
    try:
        d = http("https://api.mouser.com/api/v1/search/partnumber?apiKey=" + key,
                 {"SearchByPartRequest": {"mouserPartNumber": pn, "partSearchOptions": "Exact"}})
    except Exception as e:
        out["error"] = "%s" % e.__class__.__name__  # never print the URL: it carries the key
        return out
    parts = [x for x in ((d.get("SearchResults") or {}).get("Parts") or [])
             if same_pn(x.get("ManufacturerPartNumber"), pn)]
    if not parts:
        out["found"] = False
        return out
    x = max(parts, key=lambda x: int(re.sub(r"\D", "", x.get("AvailabilityInStock") or "0") or 0))
    lead = re.match(r"(\d+)\s*Day", x.get("LeadTime") or "")
    cur, breaks = None, []
    for b in x.get("PriceBreaks") or []:
        cur = b.get("Currency") or cur
        val = re.sub(r"[^\d.]", "", (b.get("Price") or "").replace(",", "."))
        breaks.append((b.get("Quantity"), float(val) if val else None))
    out.update(found=True, mpn=x.get("ManufacturerPartNumber"),
               stock=int(re.sub(r"\D", "", x.get("AvailabilityInStock") or "0") or 0),
               lead_days=int(lead.group(1)) if lead and int(lead.group(1)) > 0 else None,
               lifecycle=x.get("LifecycleStatus"), breaks=breaks, currency=cur)
    return out


# ---------------------------------------------------------------- BOM
def read_bom(path):
    rows = []
    for r in csv.DictReader(open(path, encoding="utf-8-sig")):
        refs = r.get("Designator") or r.get("References") or ""
        refs = [x for x in re.split(r"[\s,;]+", refs) if x]
        pn = (r.get("MPN") or r.get("Part number") or r.get("Manufacturer Part Number") or r.get("Comment") or "").strip()
        rows.append({"refs": refs, "qty": int(r.get("Qty") or len(refs) or 1), "mpn": pn,
                     "maker": (r.get("Manufacturer") or "").strip(),
                     "lcsc": (r.get("LCSC Part #") or r.get("LCSC") or "").strip(),
                     "value": (r.get("Value") or "").strip(), "footprint": (r.get("Footprint") or "").strip()})
    return rows


def read_alternates(path):
    alt = {}
    if path:
        for r in csv.DictReader(open(path, encoding="utf-8-sig")):
            k = (r.get("MPN") or r.get("Ref") or "").strip()
            if k:
                alt[norm(k)] = r
    return alt


def assess(row, a, js, dk, mo):
    need = row["need"]
    flags, notes = [], []
    srcs = []
    if js.get("found"):
        srcs.append(("JLC", js))
    for name, s in (("DigiKey", dk), ("Mouser", mo)):
        if s and s.get("found"):
            srcs.append((name, s))
    stocked = [(n, s) for n, s in srcs if (s.get("stock") or 0) >= need]
    leads = [s.get("lead_days") for _, s in srcs if s.get("lead_days")]
    errs = [s.get("error") for s in (js, dk or {}, mo or {}) if s.get("error")]

    if js.get("found") and js.get("stock", 0) >= need:
        bucket = "jlc_stock"
    elif stocked:
        bucket = "global_sourcing"
    elif not srcs:
        bucket = "unknown" if errs else "not_found"
    elif leads:
        bucket = "lead_time"
    else:
        bucket = "no_source"

    if js.get("lcsc_mismatch"):
        flags.append("lcsc_mismatch")
        notes.append("LCSC %s is %s, not %s" % (row["lcsc"], js.get("mpn"), row["mpn"]))
    best = max([s.get("stock") or 0 for _, s in srcs] or [0])
    if srcs and best < a.thin * need:
        flags.append("thin")
    if (dk or mo) and len([1 for _, s in srcs if (s.get("stock") or 0) >= need]) == 1:
        flags.append("single_source")
    life = [s.get("lifecycle") for _, s in srcs if s.get("lifecycle")]
    if life and not any(re.search(r"active|new", l or "", re.I) for l in life):
        flags.append("lifecycle")
        notes.append("lifecycle: " + "; ".join(sorted(set(life))))
    lead = min(leads) if leads else None
    if bucket == "lead_time" and lead and lead > a.max_lead_days:
        flags.append("long_lead")

    fail = bucket in ("not_found", "no_source") or "lcsc_mismatch" in flags or "long_lead" in flags
    if bucket == "unknown":
        result = "WARN"
        notes.append("lookup failed: " + "; ".join(errs))
    elif fail:
        alt = a.alt.get(norm(row["mpn"])) or next((a.alt[norm(r)] for r in row["refs"] if norm(r) in a.alt), None)
        if alt:
            result = "WARN"
            notes.append("approved alternate %s %s %s" % (alt.get("Alt MPN", ""), alt.get("Alt LCSC", ""), alt.get("Note", "")))
        else:
            result = "FAIL"
    elif bucket == "global_sourcing" or set(flags) & {"thin", "single_source", "lifecycle"}:
        result = "WARN"
    else:
        result = "PASS"

    # the price of the source that would fill the line: JLC when it has the stock, else the cheapest stocked distributor
    pick = ("JLC", js) if bucket == "jlc_stock" else None
    if pick is None and stocked:  # cheapest, comparing only like currencies (USD first: Mouser prices in the account's)
        usd = [ns for ns in stocked if ns[1].get("currency") == "USD"] or stocked
        pick = min(usd, key=lambda ns: price_at(ns[1].get("breaks") or [], need) or 1e9)
    unit = price_at(pick[1].get("breaks") or [], need) if pick else None
    cur = pick[1].get("currency") if pick else None
    return {
        "refs": " ".join(row["refs"]), "mpn": row["mpn"], "maker": row["maker"], "value": row["value"],
        "footprint": row["footprint"], "qty_per_board": row["qty"], "need": need, "lcsc": row["lcsc"],
        "bucket": bucket, "result": result, "flags": " ".join(flags), "notes": "; ".join(notes),
        "jlc_code": js.get("code") or "", "jlc_library": js.get("library") or "", "jlc_stock": js.get("stock"),
        "jlc_unit": price_at(js.get("breaks") or [], need) if js.get("found") else None,
        "digikey_stock": (dk or {}).get("stock"), "digikey_lead_days": (dk or {}).get("lead_days"),
        "digikey_unit": price_at((dk or {}).get("breaks") or [], need) if (dk or {}).get("found") else None,
        "mouser_stock": (mo or {}).get("stock"), "mouser_lead_days": (mo or {}).get("lead_days"),
        "mouser_unit": price_at((mo or {}).get("breaks") or [], need) if (mo or {}).get("found") else None,
        "mouser_currency": (mo or {}).get("currency"), "alt_stock": None,
        "source_used": pick[0] if pick else "", "unit_price": unit, "currency": cur,
        "line_cost": round(unit * need, 2) if unit is not None else None,
        "checked_utc": js.get("checked"), "sources": "; ".join(
            "%s %s" % (s["source"], s["checked"]) for s in (js, dk or {}, mo or {}) if s.get("source")),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bom"); ap.add_argument("out")
    ap.add_argument("--boards", type=int, default=5)
    ap.add_argument("--attrition", type=float, default=0.10)
    ap.add_argument("--attrition-min", type=int, default=5, help="extra parts per passive line at least")
    ap.add_argument("--passive-prefixes", default="R,C,L,FB", help="reference prefixes that get --attrition-min")
    ap.add_argument("--alternates")
    ap.add_argument("--thin", type=float, default=2.0)
    ap.add_argument("--max-lead-days", type=int, default=30)
    ap.add_argument("--no-distributors", action="store_true")
    ap.add_argument("--all-distributors", action="store_true")
    ap.add_argument("--workers", type=int, default=3, help="parallel lookups (Mouser limits at about 3)")
    a = ap.parse_args()
    a.alt = read_alternates(a.alternates)
    rows = {}
    for r in read_bom(a.bom):  # one lookup per part: vendor BOMs can split one part over several lines
        if not (r["mpn"] or r["lcsc"]):
            continue
        k = (norm(r["mpn"]), r["lcsc"].upper())
        if k in rows:
            rows[k]["refs"] += r["refs"]; rows[k]["qty"] += r["qty"]
        else:
            rows[k] = r
    rows = list(rows.values())
    pre = tuple(x.strip().upper() for x in a.passive_prefixes.split(",") if x.strip())
    for r in rows:
        base = r["qty"] * a.boards
        passive = all(re.match(r"^(%s)\d" % "|".join(pre), x.upper()) for x in r["refs"]) if r["refs"] and pre else False
        r["need"] = max(math.ceil(base * (1 + a.attrition)), base + (a.attrition_min if passive else 0))

    def one(r):
        js = jlc(r["mpn"], r["lcsc"])
        dk = mo = None
        if not a.no_distributors and (a.all_distributors or not js.get("found") or js.get("stock", 0) < r["need"]):
            dk, mo = digikey(r["mpn"]), mouser(r["mpn"])
        res = assess(r, a, js, dk, mo)
        if "approved alternate" in res["notes"]:  # the alternate must itself be available
            alt = a.alt.get(norm(r["mpn"])) or next((a.alt[norm(x)] for x in r["refs"] if norm(x) in a.alt), {})
            am, al = (alt.get("Alt MPN") or "").strip(), (alt.get("Alt LCSC") or "").strip()
            got = [("JLC", jlc(am, al))] + ([] if a.no_distributors else [("DigiKey", digikey(am)), ("Mouser", mouser(am))])
            have = ["%s %s" % (n, x.get("stock")) for n, x in got if x.get("found")]
            res["notes"] += "; alternate stock: " + (", ".join(have) or "not found")
            res["alt_stock"] = max([x.get("stock") or 0 for _, x in got if x.get("found")] or [0])
            if res["alt_stock"] < r["need"]:
                res["result"] = "FAIL"
                res["notes"] += " (below need)"
        return res

    with cf.ThreadPoolExecutor(a.workers) as ex:
        res = list(ex.map(one, rows))

    os.makedirs(a.out, exist_ok=True)
    day = dt.date.today().isoformat()
    base = os.path.join(a.out, "stock_price_%s" % day)
    with open(base + ".csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(res[0].keys()) if res else ["mpn"])
        w.writeheader(); w.writerows(res)
    totals = {}
    for r in res:
        if r["line_cost"] is not None:
            totals[r["currency"] or "?"] = round(totals.get(r["currency"] or "?", 0) + r["line_cost"], 2)
    buckets = {}
    for r in res:
        buckets[r["bucket"]] = buckets.get(r["bucket"], 0) + 1
    summary = {"bom": a.bom, "created_utc": now(), "boards": a.boards, "attrition": a.attrition,
               "attrition_min": a.attrition_min, "thin": a.thin, "max_lead_days": a.max_lead_days,
               "lines": len(res), "buckets": buckets,
               "results": {k: sum(1 for r in res if r["result"] == k) for k in ("PASS", "WARN", "FAIL")},
               "jlc_extended_lines": sum(1 for r in res if r["jlc_library"] == "expand" and r["bucket"] == "jlc_stock"),
               "parts_cost": totals, "no_price_lines": sum(1 for r in res if r["line_cost"] is None)}
    json.dump({"summary": summary, "lines": res}, open(base + ".json", "w", encoding="utf-8"), indent=1)

    print("%d lines for %d boards: %s" % (len(res), a.boards, ", ".join("%s %d" % kv for kv in sorted(buckets.items()))))
    print("results: %(PASS)d PASS, %(WARN)d WARN, %(FAIL)d FAIL" % summary["results"])
    print("parts cost: %s (%d line(s) without a price)" % (
        ", ".join("%s %.2f" % kv for kv in totals.items()) or "-", summary["no_price_lines"]))
    for r in res:
        if r["result"] != "PASS":
            print("%-4s %-15s %-28s %-24s %s %s" % (r["result"], r["bucket"], r["mpn"][:28], r["refs"][:24],
                                                  r["flags"], r["notes"]))
    print("wrote", base + ".csv", "and .json")
    return 2 if summary["results"]["FAIL"] else 0


if __name__ == "__main__":
    sys.exit(main())
