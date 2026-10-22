"""The device-swap report.

Answers the question a board engineer actually asks when handed a new part:
can this device host this board, and if not, what is the cheapest way through?
"""
from __future__ import annotations

from bdgen.model import Severity
from bdgen import port as port_mod


def port_report(spec, lib, reference_part: str, target_part: str,
                candidates: list = None) -> dict:
    ref_part = lib.get(reference_part)
    tgt_part = lib.get(target_part)
    ref = port_mod.bind(spec, ref_part)
    tgt = port_mod.bind(spec, tgt_part)

    out = {
        "spec": spec.summary(),
        "reference": {"part": reference_part, "mpn": ref_part.mpn,
                      **ref.to_dict()},
        "target": {"part": target_part, "mpn": tgt_part.mpn, **tgt.to_dict()},
        "diff": port_mod.diff_bindings(ref, tgt),
        "device_delta": _device_delta(ref_part, tgt_part),
    }

    if candidates:
        alts = []
        for key in candidates:
            if key == target_part:
                continue
            p = lib.get(key)
            r = port_mod.bind(spec, p)
            alts.append({
                "part": key, "mpn": p.mpn, "feasible": r.feasible,
                "bank_plan": r.bank_voltages,
                "blocking": [f.message for f in r.errors()],
            })
        out["alternatives"] = alts

    out["verdict"] = _verdict(tgt, out.get("alternatives"))
    return out


def _device_delta(a, b) -> dict:
    """Structural differences between two programmable devices."""
    def prof(p):
        return {
            "mpn": p.mpn,
            "family": p.attributes.get("family"),
            "vendor": p.attributes.get("vendor"),
            "toolchain": p.attributes.get("toolchain"),
            "processor": (p.attributes.get("mss", {}) or {}).get("app_core")
                         or p.attributes.get("ps_core"),
            "cores": (p.attributes.get("mss", {}) or {}).get("app_cores")
                     or p.attributes.get("ps_cores"),
            "logic": p.attributes.get("logic_elements")
                     or p.attributes.get("logic_cells"),
            "xcvr_lanes": p.attributes.get("xcvr_lanes"),
            "nonvolatile_config": p.attributes.get("nonvolatile_config"),
            "fabric_banks": {bid: bank.kind.value
                             for bid, bank in p.banks.items()
                             if bank.kind.value in ("hsio", "gpio", "pl_io")},
            "fabric_io": p.attributes.get("fabric_io"),
            "rails": {k: v.get("nominal") for k, v in p.rails.items()},
        }

    pa, pb = prof(a), prof(b)
    changed = {k: {"from": pa[k], "to": pb[k]} for k in pa if pa[k] != pb[k]}
    return {"reference": pa, "target": pb, "changed": changed,
            "rails_added": sorted(set(pb["rails"]) - set(pa["rails"])),
            "rails_removed": sorted(set(pa["rails"]) - set(pb["rails"]))}


def _verdict(tgt, alternatives) -> dict:
    if tgt.feasible:
        return {"status": "feasible",
                "summary": "%s can host the spec as written." % tgt.device}

    blockers = [f.to_dict() for f in tgt.errors()]
    workable = [a for a in (alternatives or []) if a["feasible"]]
    return {
        "status": "infeasible",
        "summary": "%s cannot host the spec as written: %d blocking "
                   "constraint(s)." % (tgt.device, len(blockers)),
        "blockers": blockers,
        "recommended": workable[0] if workable else None,
        "alternatives_that_work": [a["mpn"] for a in workable],
    }


def text_report(data: dict) -> str:
    """Render the report for a terminal."""
    L = []
    spec = data["spec"]
    L.append("PORT REPORT  %s" % spec["name"])
    L.append("=" * 72)
    L.append("spec: %d signal groups, %d fabric pins, %d rails"
             % (spec["signal_groups"], spec["fabric_pins_required"],
                spec["rails"]))
    L.append("")

    for side in ("reference", "target"):
        d = data[side]
        L.append("%-10s %s  ->  %s"
                 % (side.upper(), d["mpn"],
                    "FEASIBLE" if d["feasible"] else "INFEASIBLE"))
        for bank, v in sorted(d["bank_voltages"].items()):
            groups = [p["group"] for p in d["placements"] if p["bank"] == bank]
            pins = sum(p["pins"] for p in d["placements"] if p["bank"] == bank)
            L.append("           bank %-3s %.4g V  %3d pins  %s"
                     % (bank, v, pins, ", ".join(groups[:6])
                        + (" ..." if len(groups) > 6 else "")))
        if d["unplaced"]:
            L.append("           UNPLACED: " + ", ".join(d["unplaced"]))
        L.append("")

    delta = data["device_delta"]
    L.append("DEVICE DELTA")
    L.append("-" * 72)
    for k, ch in sorted(delta["changed"].items()):
        L.append("  %-20s %s  ->  %s" % (k, ch["from"], ch["to"]))
    if delta["rails_added"]:
        L.append("  rails added          " + ", ".join(delta["rails_added"]))
    if delta["rails_removed"]:
        L.append("  rails removed        " + ", ".join(delta["rails_removed"]))
    L.append("")

    diff = data["diff"]
    if diff["peripheral_changes"]:
        L.append("PERIPHERAL REMAP")
        L.append("-" * 72)
        for name, ch in sorted(diff["peripheral_changes"].items()):
            L.append("  %-8s %s" % (name, ch["from"]))
            L.append("  %-8s %s" % ("", "-> " + str(ch["to"])))
        L.append("")

    v = data["verdict"]
    L.append("VERDICT: " + v["status"].upper())
    L.append("-" * 72)
    L.append("  " + v["summary"])
    for b in v.get("blockers", []):
        L.append("  * [%s] %s" % (b["code"], b["message"]))
        for opt in b.get("options", []):
            L.append("      - " + opt)
    if v.get("alternatives_that_work"):
        L.append("  works instead: " + ", ".join(v["alternatives_that_work"]))
    return "\n".join(L)
