"""Headless command line.

    bdgen parts [--search TERM]
    bdgen describe PART
    bdgen bind SPEC_MODULE PART
    bdgen report SPEC_MODULE REF TARGET [--candidates a,b]
    bdgen build DESIGN_MODULE [--package FCVG784]
    bdgen check DESIGN_MODULE [--severity warning] [--json]
    bdgen export DESIGN_MODULE [--formats netlist,schematic,erc,bom,pdf]
    bdgen tool NAME [key=value ...]        # raw JSON tool surface
    bdgen tools                            # list the tool surface
"""
from __future__ import annotations

import argparse
import json
import sys

from bdgen import agent
from bdgen.model import Severity
from bdgen.report import text_report


def _kv(pairs):
    out = {}
    for p in pairs:
        k, _, v = p.partition("=")
        if not _:
            raise SystemExit("expected key=value, got %r" % p)
        try:
            out[k] = json.loads(v)
        except json.JSONDecodeError:
            out[k] = v
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="bdgen", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workdir", default="out")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("parts"); p.add_argument("--search", default="")
    p = sub.add_parser("describe"); p.add_argument("part")
    p = sub.add_parser("bind")
    p.add_argument("spec"); p.add_argument("part")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("report")
    p.add_argument("spec"); p.add_argument("reference"); p.add_argument("target")
    p.add_argument("--candidates", default="")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("build")
    p.add_argument("design"); p.add_argument("--package", default="")
    p = sub.add_parser("check")
    p.add_argument("design"); p.add_argument("--package", default="")
    p.add_argument("--severity", default="warning")
    p.add_argument("--rule", default="")
    p.add_argument("--json", action="store_true")
    # Without this the layout rules cannot run at all, and their silence is
    # indistinguishable from a pass -- see the note printed after the report.
    p.add_argument("--place", action="store_true",
                   help="run placement first so the layout.* and placement "
                        "rules have something to check (minutes, not seconds)")
    p.add_argument("--constraints-module", dest="constraints_module",
                   default="", help="module declaring the mechanical "
                                    "contract, e.g. alpha15_layout")
    p.add_argument("--constraints-factory", dest="constraints_factory",
                   default="", help="factory in that module, e.g. "
                                    "alpha15_constraints")
    p = sub.add_parser("export")
    p.add_argument("design"); p.add_argument("--package", default="")
    p.add_argument("--formats", default="netlist,schematic,project,json,erc")
    p = sub.add_parser("compare")
    p.add_argument("design"); p.add_argument("--package", default="")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("references")
    p.add_argument("design"); p.add_argument("--package", default="")
    p.add_argument("--json", action="store_true")
    p.add_argument("--markdown", action="store_true")
    p.add_argument("--update", default="",
                   help="rewrite the generated block in this Markdown file")
    p = sub.add_parser("tool")
    p.add_argument("name"); p.add_argument("args", nargs="*")
    sub.add_parser("tools")
    # `verify` answers "would a fabricator accept this board", from the board
    # file rather than from whatever produced it.  Separate from `check`, which
    # judges the *design*: a design can be clean and its board be a pile of
    # shorts, and for one afternoon it was.
    p = sub.add_parser("verify")
    p.add_argument("pcb")
    p.add_argument("--schematic", default="")
    p.add_argument("--waivers", default="alpha15",
                   help="'alpha15' for the documented D-035 set, "
                        "or 'none' to judge every violation")
    p.add_argument("--json", action="store_true")

    a = ap.parse_args(argv)

    if a.cmd == "verify":
        from bdgen import verify as verify_mod
        waivers = (verify_mod.ALPHA15_WAIVERS
                   if a.waivers == "alpha15" else ())
        v = verify_mod.verify_board(a.pcb, waivers, schematic=a.schematic)
        if a.json:
            import dataclasses
            print(json.dumps(dataclasses.asdict(v), indent=2, default=str))
        else:
            print(v.report())
        # Non-zero exit on an unacceptable board, so a build script cannot
        # carry on past it the way this project's own pipeline used to.
        return 0 if v.acceptable else 1

    s = agent.Session(a.workdir)

    def emit(obj):
        print(json.dumps(obj, indent=2, default=str))

    def load_design():
        kw = {"package": a.package} if getattr(a, "package", "") else {}
        r = agent.call(s, "open_design", module=a.design, **kw)
        if not r.get("ok"):
            emit(r)
            raise SystemExit(1)
        return r

    if a.cmd == "tools":
        emit(agent.tool_schema())
        return 0

    if a.cmd == "tool":
        emit(agent.call(s, a.name, **_kv(a.args)))
        return 0

    if a.cmd == "parts":
        r = agent.call(s, "list_parts", search=a.search)
        for row in r["parts"]:
            flag = "PROV" if row["provisional_pins"] else "    "
            print("%s %-26s %-24s %5d pins  %s"
                  % (flag, row["key"], row["mpn"], row["pins"],
                     row["description"][:52]))
        print("\n%d part(s).  PROV = pin numbers are placeholders." % r["count"])
        return 0

    if a.cmd == "describe":
        emit(agent.call(s, "describe_part", key=a.part))
        return 0

    if a.cmd == "bind":
        r = agent.call(s, "open_spec", module=a.spec)
        if not r.get("ok"):
            emit(r); return 1
        agent.call(s, "bind_device", part_key=a.part)
        if a.json:
            emit(s.bind_result.to_dict())
        else:
            print(s.bind_result.text())
        return 0 if s.bind_result.feasible else 2

    if a.cmd == "report":
        r = agent.call(s, "open_spec", module=a.spec)
        if not r.get("ok"):
            emit(r); return 1
        cands = [c for c in a.candidates.split(",") if c]
        data = agent.call(s, "port_report", reference_part=a.reference,
                          target_part=a.target, candidates=cands)
        if a.json:
            emit(data)
        else:
            print(text_report(data))
        return 0 if data["verdict"]["status"] == "feasible" else 2

    if a.cmd == "build":
        emit(load_design())
        return 0

    if a.cmd == "check":
        load_design()
        if a.place:
            # Constraints are passed, not guessed. A design's declared
            # mechanical contract lives in its own module, and placing without
            # it produces a layout the rules will judge against requirements it
            # was never given -- which is a worse answer than not placing.
            agent.call(s, "place",
                       constraints_module=a.constraints_module,
                       constraints_factory=a.constraints_factory)
        r = agent.call(s, "check", min_severity=a.severity, rule=a.rule)
        if not r.get("ok") or s.last_report is None:
            emit(r)
            return 1
        if a.json:
            emit(r)
        else:
            print(s.last_report.text(min_severity=Severity(a.severity)))
            # A rule that goes silent for want of input reads exactly like a
            # rule that passed. Every `layout.*` and placement rule returns
            # immediately when there is no layout, so a clean report here says
            # nothing whatsoever about the board -- on this design, placing
            # first turns "0 errors" into 26 errors and 102
            # `power.decap_distance` findings. Say so rather than let the
            # number be read as a verdict it has not earned.
            if not r.get("layout_checked"):
                print("\nNOTE: no placement in this session, so every "
                      "layout.* and placement rule was skipped, not passed.\n"
                      "      Re-run with --place to include them.")
        return 0 if r["summary"]["errors"] == 0 else 2

    if a.cmd == "compare":
        load_design()
        from bdgen import compare as cmp_mod
        res = cmp_mod.compare(s.design, s.lib)
        if a.json:
            emit(res)
        else:
            print(cmp_mod.text(res, "%s  vs  Koheron ALPHA15"
                               % s.design.metadata.get("target_device",
                                                       s.design.name)))
        return 0 if res["equal_or_better"] else 2

    if a.cmd == "references":
        load_design()
        from bdgen import references as ref_mod
        res = ref_mod.audit(s.design, s.lib)
        if a.update:
            changed = ref_mod.update_markdown_file(a.update, res)
            print("%s %s" % ("updated" if changed else "unchanged", a.update))
        elif a.markdown:
            print(ref_mod.markdown(res))
        elif a.json:
            emit(res)
        else:
            print(ref_mod.text(res))
        return 0 if res["release_ready"] else 2

    if a.cmd == "export":
        load_design()
        r = agent.call(s, "export", formats=a.formats.split(","))
        emit(r)
        return 0 if r.get("ok") else 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
