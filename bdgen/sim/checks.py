"""Pass/fail checks on simulation results and the report a design repo commits next to its test cases."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field


@dataclass
class Check:
    """One measured quantity against its limits. ``lo``/``hi`` may be None (one-sided)."""
    case: str
    name: str
    value: float
    lo: float = None
    hi: float = None
    unit: str = ""
    basis: str = ""          # where the limit comes from (requirement, datasheet, design note)

    @property
    def passed(self) -> bool:
        if self.value is None:
            return False
        return (self.lo is None or self.value >= self.lo) and (self.hi is None or self.value <= self.hi)

    def limits(self) -> str:
        u = (" " + self.unit) if self.unit else ""
        if self.lo is not None and self.hi is not None:
            return "%g to %g%s" % (self.lo, self.hi, u)
        if self.lo is not None:
            return ">= %g%s" % (self.lo, u)
        if self.hi is not None:
            return "<= %g%s" % (self.hi, u)
        return "-"


@dataclass
class Report:
    title: str
    intro: str = ""
    checks: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    figures: list = field(default_factory=list)      # (case, file name)
    models: list = field(default_factory=list)       # lines describing the models used

    def add(self, *checks):
        self.checks.extend(checks)

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks)

    def to_markdown(self) -> str:
        out = ["# %s" % self.title, ""]
        if self.intro:
            out += [self.intro, ""]
        n_fail = sum(not c.passed for c in self.checks)
        out += ["**Result: %s** (%d checks, %d failed)" % ("PASS" if self.passed else "FAIL", len(self.checks),
                                                           n_fail), ""]
        out += ["| Case | Check | Value | Limits | Result | Basis |", "|---|---|---|---|---|---|"]
        for c in self.checks:
            v = "-" if c.value is None else ("%.4g %s" % (c.value, c.unit)).strip()
            out.append("| %s | %s | %s | %s | %s | %s |" % (c.case, c.name, v, c.limits(),
                                                              "pass" if c.passed else "**FAIL**", c.basis))
        if self.models:
            out += ["", "## Models", ""] + ["- " + m for m in self.models]
        if self.notes:
            out += ["", "## Notes", ""] + ["- " + n for n in self.notes]
        if self.figures:
            out += ["", "## Plots", ""] + ["- %s: [%s](%s)" % (case, f, f) for case, f in self.figures]
        return "\n".join(out) + "\n"

    def to_json(self) -> str:
        return json.dumps({"title": self.title, "passed": self.passed,
                           "checks": [dict(asdict(c), passed=c.passed) for c in self.checks]}, indent=1)

    def write(self, md_path: str, json_path: str = None):
        with open(md_path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(self.to_markdown())
        if json_path:
            with open(json_path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(self.to_json() + "\n")
