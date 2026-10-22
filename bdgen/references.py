"""Provenance report: what every claim in a design rests on.

A board is only as trustworthy as its sources.  This walks a finished design
and reports, per part, where its pin data came from and how far that source can
be trusted -- so the gap between "transcribed from the datasheet" and "inferred"
and "still a placeholder" is visible rather than buried in an attribute.
"""
from __future__ import annotations

#: how much weight each class of pin source carries
TRUST = {
    "vendor-symbol": ("verified",
                      "vendor-generated symbol for this ordering part number"),
    "datasheet": ("verified", "transcribed from the manufacturer datasheet"),
    "kicad": ("verified", "stock KiCad library symbol"),
    "connector": ("verified", "connector, positions numbered 1..N"),
    "generic": ("verified", "generic two-terminal passive"),
    # A part whose pins *are* the footprint's pads cannot disagree with its
    # footprint -- there is one list, read once. That makes it the most direct
    # source there is, not a weaker one. Card-edge sockets and board artwork
    # are declared this way; before this entry existed they fell through to
    # "placeholder", which read as invented data when the opposite is true.
    "footprint": ("verified", "pad set of the footprint itself"),
    "derived": ("inferred", "inferred from a sibling part in the same package"),
    "generated": ("placeholder", "invented; needs the vendor pin table"),
}

ORDER = {"placeholder": 0, "inferred": 1, "verified": 2}


def classify(pin_source: str) -> tuple:
    if not pin_source or pin_source == "?":
        return "placeholder", "no source recorded"
    head = pin_source.split(":")[0].split()[0].lower()
    for key, val in TRUST.items():
        if head.startswith(key):
            return val
    return "placeholder", pin_source


def audit(design, lib) -> dict:
    rows, counts = [], {"verified": 0, "inferred": 0, "placeholder": 0}
    seen = set()
    for inst in design.instances.values():
        if inst.part.key in seen:
            continue
        seen.add(inst.part.key)
        part = inst.part
        src = part.attributes.get("pin_source", "?")
        level, why = classify(src)
        counts[level] += 1
        rows.append({
            "key": part.key, "mpn": part.mpn, "level": level,
            "source": src, "why": why,
            "refs": sorted(r for r, i in design.instances.items()
                           if i.part.key == part.key),
            "datasheet": part.datasheet
                         or part.attributes.get("datasheet", ""),
            "pins": len(part.pins),
        })
    rows.sort(key=lambda r: (ORDER[r["level"]], r["key"]))
    return {"rows": rows, "counts": counts,
            "release_ready": counts["placeholder"] == 0
                             and counts["inferred"] == 0}


def text(result: dict) -> str:
    out = ["PIN DATA PROVENANCE", "=" * 78,
           "%-22s %-24s %-12s %s"
           % ("PART", "MPN", "TRUST", "SOURCE")]
    for r in result["rows"]:
        out.append("%-22s %-24s %-12s %s"
                   % (r["key"][:22], r["mpn"][:24], r["level"],
                      r["source"][:34]))
    c = result["counts"]
    out += ["-" * 78,
            "%d verified, %d inferred, %d placeholder"
            % (c["verified"], c["inferred"], c["placeholder"])]
    if not result["release_ready"]:
        out.append("NOT release ready: every part must be verified before "
                   "fabrication.")
    return "\n".join(out)


def markdown(result: dict) -> str:
    """The provenance table as Markdown, for embedding in REFERENCES.md.

    Generated rather than hand-maintained: a provenance list that drifts from
    the design is worse than none, because it reads as a guarantee.
    """
    c = result["counts"]
    out = ["<!-- BEGIN GENERATED: bdgen references --markdown -->",
           "**%d verified, %d inferred, %d placeholder.** %s"
           % (c["verified"], c["inferred"], c["placeholder"],
              "Release-ready." if result["release_ready"]
              else "Not release-ready."),
           "",
           "| Part | MPN | Trust | Source |",
           "|---|---|---|---|"]
    for r in result["rows"]:
        mark = {"verified": "verified", "inferred": "**inferred**",
                "placeholder": "**placeholder**"}[r["level"]]
        out.append("| `%s` | %s | %s | `%s` |"
                   % (r["key"], r["mpn"], mark, r["source"]))
    out.append("<!-- END GENERATED -->")
    return chr(10).join(out)


def update_markdown_file(path: str, result: dict) -> bool:
    """Replace the generated block in a Markdown file.  True if it changed."""
    import io
    begin = "<!-- BEGIN GENERATED: bdgen references --markdown -->"
    end = "<!-- END GENERATED -->"
    with io.open(path, encoding="utf-8") as fh:
        text = fh.read()
    block = markdown(result)
    if begin in text and end in text:
        head = text[: text.index(begin)]
        tail = text[text.index(end) + len(end):]
        new = head + block + tail
    else:
        new = text.rstrip() + chr(10)*2 + block + chr(10)
    if new == text:
        return False
    with io.open(path, "w", encoding="utf-8") as fh:
        fh.write(new)
    return True
