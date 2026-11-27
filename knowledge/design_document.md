# The design document

- **One document describes the baseline design: what will be built, as decided.** No history, no superseded
  options, no board revision names, no "was / now". The reasons behind a decision may stay where they explain
  the design. History lives in the change log, the deviations register and version control. *Owner requirement, a
  private design, 2026-11: three earlier documents described intermediate boards and old options, and reviewers
  could not tell which design was meant.*
- **Structure.**
  1. Document control and a one-page summary.
  2. Specification summary: the key numbers from the agreed requirements, the interfaces and connectors, the
     variants.
  3. Design description, by function, each section tracing to its requirement numbers: architecture and block
     diagram; power tree, protection and reset chain; memory and clocks; every interface; mechanics with a
     dimensioned drawing (outline, holes, connectors and their envelopes, heights per side against the limits,
     mass); the PCB stack-up and the routing rules per net class; the parts list (every IC and connector with
     manufacturer, grade and second source; passive counts); build standard; software and gateware summary;
     operations where they set hardware needs.
  4. Analysis and simulation, one chapter per discipline: electrical (budget, stability, sequencing, worst-case,
     reset coverage), protection and latch-up response, signal integrity, power integrity, thermal, structural,
     radiation, EMC, reliability (derating, prediction, FMECA), copper current, DFM, firmware fault tests. Each
     chapter: method, assumptions, results with margins against the requirement, status. A chapter that does
     not apply says "not applicable: reason". Items in `analysis_checklist.md` (1-25).
  5. Stage status (the ten stages, gate by gate) and the open items.
  6. Annex: the deviations register, one line per entry.
- **Results come only from the design that will be built.** Before layout, the signal- and power-integrity
  chapters show the pre-layout analysis (planned topology, the routing rules it sets); after layout, the results
  on the real copper replace them. Never show results from an earlier board as the design's results.
- **Generated from sources, not hand-edited.** Markdown source with figures beside it, built to HTML and PDF
  (a headless browser print is enough), regenerated whenever a chapter's source changes, and published where the
  project keeps its documents. Render the PDF and look at the pages before sending it.
- **Gate.** Stages 4 and 8 carry a signoff gate on the design document: every applicable checklist item has a
  chapter with a result. *Added 2026-11.*
- **Never quote a gate's pass string anywhere else in a signed file.** Signoff gates match a substring, so a
  sentence such as 'the gate needs "Result: pass"' passes the gate by itself. Refer to "the coverage line" or
  "the verdict line" instead. *Observed, a private design, 2026-11: the design document's gate passed on a
  quotation while its coverage was incomplete.*
