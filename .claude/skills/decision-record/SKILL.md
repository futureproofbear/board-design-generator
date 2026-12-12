<!-- doc: title="Recording a decision" status=draft date=2026-12-01 owner=futureproofbear -->
---
name: decision-record
description: Record a load-bearing design decision in the design's DECISIONS.md (in the design repo; examples/alpha15/DECISIONS.md for the bundled example), or retract one that new evidence has overturned. Use when choosing a part, package, topology or rail structure, and whenever a previously recorded decision turns out to be wrong.
---

# Recording a decision

A design's `DECISIONS.md` exists because decisions on this project kept being
overturned by data that arrived later. Eight of the thirty-five records so far
supersede or correct an earlier one. That is not a failure of the process — it
*is* the process, and it only works if the retractions are written down as
plainly as the decisions.

## When to write one

A decision earns a record when reversing it later would cost real work:
part or package selection, an interface topology, the power-tree shape, a
deliberate deviation from a reference design or vendor recommendation.

Not for routine choices with an obvious default.

## Shape

```markdown
## D-00N — <the decision, as a statement not a question>

**Status:** accepted | accepted, supersedes D-00M | superseded by D-00K
**Date:** YYYY-MM-DD

### Context
What forced the choice. Include the numbers, and cite the document they came
from — a decision whose evidence is not written down cannot be re-examined.

### Options considered
Every option, including the rejected ones, with why each failed. The rejected
options are the most valuable part: they stop the same ground being re-covered.

### Decision
The choice, stated plainly.

### Consequences
What follows — including the things that get worse. A record that lists only
benefits is marketing.
```

## Retracting

When evidence overturns a record, **write a new one that supersedes it**. Do
not edit the original: the reasoning that led to a wrong answer is worth
keeping, because the same reasoning will be tempting again.

Mark the old record `superseded by D-00K`, and in the new one state:

- what changed — the specific number or document
- a table of *assumed* against *actual*
- why the original reasoning was defensible but wrong

D-007 is the model. D-005 inferred a ball map from a sibling part, on the
evidence that all three FCVG484 transcriptions agreed on every one of 484
balls. Sound reasoning, wrong answer — bank 9 has 60 I/O, not 84. The
retraction says exactly that.

D-034 is the model for a *measurement* retraction, and adds one thing worth
copying: it names what the wrong answer cost. D-033 read a pad pitch off sorted
X coordinates without noticing the two rows were 2 mm apart in Y, reported
0.3 mm for a real per-row 0.6 mm, and concluded J14 was a hard geometric
ceiling — which closed off the fix that a margin-of-zero corridor actually
calls for. A retraction that says only "the number was wrong" leaves the next
reader with the wrong mental model of what to do about it.

## Keep a regression guard

Where possible, add a test that fails if the decision's premise stops holding.
`test_fcvg484_rejects_the_baseline_signal_chain` asserts the constraint behind
D-001 is still real; if it ever passes, the decision needs re-reading.

## Write the numbers from the data, every time the record is touched

A record, or a document generated from one, goes stale the moment its prose is
written around a *remembered* result. D-035's fifth finding: a generated
document asserted that every DRC violation fell into three deliberate
categories and that "unexplained / accidental" was **0**, while a real
net-to-net short sat in the same data. The three categories had been analysed
on an earlier run; when a fourth appeared the sentence did not know. Recompute
the count and the category list from the data at the moment you write the
sentence, and state which run they came from.

The same applies to a number quoted from another record: D-027 corrected
D-025's and D-026's headline completion figure from 56.3 % to 44.6 % because
the earlier figure was measured against rules the board does not have to obey.
When you cite a number from an older record, check it has not been superseded.

## The pattern worth knowing

On this project, **structural reasoning held up and quantities did not** —
three separate times. Bank topology from the packaging tables was right every
time; I/O counts, fabric resources and pin numbers were wrong until the
part's own data arrived. When recording a decision, be explicit about which
kind of claim each part of the argument rests on.
