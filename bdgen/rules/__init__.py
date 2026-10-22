"""The rule engine.

The point of the framework is that a design is *checkable*.  Every rule returns
structured violations -- rule id, severity, the exact refs and nets involved,
and a machine-readable ``fix`` hint -- so a model driving the framework can
close the loop without parsing prose.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from bdgen.model import Design, Severity


@dataclass
class Violation:
    rule: str
    severity: Severity
    message: str
    refs: tuple = ()
    nets: tuple = ()
    pins: tuple = ()
    fix: dict = field(default_factory=dict)
    data: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = {
            "rule": self.rule,
            "severity": self.severity.value,
            "message": self.message,
        }
        if self.refs:
            d["refs"] = list(self.refs)
        if self.nets:
            d["nets"] = list(self.nets)
        if self.pins:
            d["pins"] = list(self.pins)
        if self.fix:
            d["fix"] = self.fix
        if self.data:
            d["data"] = self.data
        return d

    def __str__(self) -> str:
        loc = ""
        if self.refs:
            loc = " [" + ",".join(self.refs[:4]) + "]"
        elif self.nets:
            loc = " <" + ",".join(self.nets[:4]) + ">"
        return "%-8s %-28s %s%s" % (
            self.severity.value.upper(), self.rule, self.message, loc)


class Rule:
    """Base class.  Subclasses set ``id``/``description`` and implement check."""
    id = "rule"
    description = ""
    severity = Severity.ERROR
    #: rules can be skipped by tag, e.g. when a design is still a sketch
    tags: tuple = ()

    def check(self, design: Design, ctx: dict):
        raise NotImplementedError

    # convenience constructors -------------------------------------------
    def err(self, msg, **kw):
        return Violation(self.id, Severity.ERROR, msg, **kw)

    def warn(self, msg, **kw):
        return Violation(self.id, Severity.WARNING, msg, **kw)

    def info(self, msg, **kw):
        return Violation(self.id, Severity.INFO, msg, **kw)


@dataclass
class Report:
    design: str
    violations: list = field(default_factory=list)
    checked_rules: list = field(default_factory=list)
    skipped_rules: list = field(default_factory=list)

    @property
    def errors(self) -> list:
        return [v for v in self.violations if v.severity is Severity.ERROR]

    @property
    def warnings(self) -> list:
        return [v for v in self.violations if v.severity is Severity.WARNING]

    @property
    def infos(self) -> list:
        return [v for v in self.violations if v.severity is Severity.INFO]

    @property
    def ok(self) -> bool:
        return not self.errors

    def by_rule(self) -> dict:
        out: dict = {}
        for v in self.violations:
            out.setdefault(v.rule, []).append(v)
        return out

    def summary(self) -> dict:
        return {
            "design": self.design,
            "rules_run": len(self.checked_rules),
            "errors": len(self.errors),
            "warnings": len(self.warnings),
            "info": len(self.infos),
            "clean": self.ok,
        }

    def to_dict(self) -> dict:
        return {
            "summary": self.summary(),
            "violations": [v.to_dict() for v in self.violations],
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent)

    def text(self, limit: int = 0, min_severity: Severity = Severity.INFO) -> str:
        rows = [v for v in self.violations
                if v.severity.rank >= min_severity.rank]
        rows.sort(key=lambda v: (-v.severity.rank, v.rule))
        if limit:
            rows = rows[:limit]
        s = self.summary()
        head = ("%s: %d error(s), %d warning(s), %d info across %d rules"
                % (s["design"], s["errors"], s["warnings"], s["info"],
                   s["rules_run"]))
        return "\n".join([head, "-" * len(head)] + [str(v) for v in rows])


class RuleSet:
    def __init__(self, rules=None):
        self.rules = list(rules or [])

    def add(self, rule: Rule) -> Rule:
        self.rules.append(rule)
        return rule

    def run(self, design: Design, ctx: dict = None,
            skip_tags: tuple = ()) -> Report:
        ctx = dict(ctx or {})
        rep = Report(design=design.name)
        for rule in self.rules:
            if any(t in skip_tags for t in rule.tags):
                rep.skipped_rules.append(rule.id)
                continue
            rep.checked_rules.append(rule.id)
            try:
                for v in rule.check(design, ctx) or ():
                    rep.violations.append(v)
            except Exception as exc:                       # a broken rule must
                rep.violations.append(Violation(            # not hide the rest
                    rule.id, Severity.WARNING,
                    "rule raised %s: %s" % (type(exc).__name__, exc)))
        return rep


def standard_ruleset() -> RuleSet:
    from bdgen.rules import (electrical, power, fpga_io, decoupling,
                             integrity, layout, fabrication, provenance, bom)

    rs = RuleSet()
    for mod in (electrical, power, fpga_io, decoupling, integrity, layout,
                fabrication, provenance, bom):
        for rule in mod.rules():
            rs.add(rule)
    return rs
