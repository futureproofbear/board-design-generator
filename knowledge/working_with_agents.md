<!-- doc: title="Working together on a board (person and agent)" status=draft date=2026-12-01 owner=futureproofbear -->
# Working together on a board (person and agent)

- **Show, then route.** Before routing a group, show where its connections are, on which layer, and the
  planned order; after, show the result as a picture of that region. Reviews by picture find what
  metrics miss. *observed, a private design, 2026-10*
- **Hand-over files for hand routing**: the board, its project and rules file, a to-do list (each open
  connection: from, to, layer, what blocks it) and a picture of the open connections. Do not edit the
  board while the person has it.
- **The person's edits are constraints.** Space they cleared, routes they placed, a layer they chose: keep
  them, and route around them.
- **Do not chase a metric past the point the person cares about.** Ask what "good" means for the step
  (complete, short, few vias, matched) before optimising.
- **A refused action is a stop, not a puzzle.** When a permission check or classifier refuses an agent's
  edit, the agent reports it and waits. Making the same edit another way (one line at a time, another tool)
  defeats the person's control even when the content was approved. Say this in every agent brief.
  *observed, a private design, 2026-11*
- **Check each agent's claims before passing them on.** Re-run the DRC on a copy of a delivered board, and
  read the datasheet line behind a finding, before asking the person to approve. Agents were right most of the
  time, but one footprint generated from a misread land-pattern dimension shorted 20 pins to the thermal pad.
  *measured, same*
- **Watch long-running agents, and watch where they actually write.** A hang watchdog that checks one folder
  raises false alarms when the agent moves to another, or runs a solver that writes only at the end. Watch
  every folder it may write to, and check process CPU time before calling it hung. *observed, same*
- **A shared tool lock is only as good as its release.** With a directory lock (`mkdir LOCK` succeeds for
  one holder), an agent whose `mkdir` failed but whose command still ran `rmdir LOCK` at the end removed
  another agent's lock, and a later step ran the tool unguarded. Release only what you took:
  `if mkdir LOCK; then job; rmdir LOCK; else echo busy; fi`, and never chain the guarded step with `&&` in a
  way that lets later steps run when the lock was not obtained. *observed, a private design, 2026-11*
- **Agents running in parallel share files.** When two agents (or the person) may write the same register or
  table, the later writer must re-read it first, or one change is lost. *observed, same*
- **Let the person's review questions drive analyses.** Each question ("does the reset release while the
  rail is between X and Y?") is worth a written answer with numbers, a result line and a bench test, and
  often finds a gap the checklist missed. Add the gap to the checklist. *observed, same*
- **Text with backslash escapes**: write it with a file-edit tool or literal bytes. Shell heredocs and
  regex replacement turn `\n` and `\\` into control characters or drop them. *measured, repeatedly*
- **Check a part exists before quoting a saving.** An estimated saving from integrated eFuses (about 200
  parts and 1,000 mm2) became 20 parts and 20 mm2 once datasheets were read: no qualified part covered most
  of the channels. Survey candidate parts first, then estimate. *measured, a private design, 2026-11*
- **Verify a sub-agent's findings against the source before reporting them.** A delegated single-point
  inventory was right on its main items, but each was confirmed in the design source (and one earlier
  claim of the agent's own review corrected) before it went into a document. *observed, same*
- **Give a direct answer with numbers when asked "how".** A list of options without areas, owners and an
  order reads as no answer; a table of each step's measured or estimated effect against the gap does.
  *observed, same*
- **Every long job gets a watchdog and a progress check, built into the tool.** In one session a placement that normally takes minutes hung for 7 hours of CPU, a second for 35 minutes, and two autorouter runs spent their full 4 hours in a fan-out stage that had stopped improving after the first few passes; nobody looked until the end. Give each script a hard time limit that dumps the stack (`faulthandler.dump_traceback_later(..., exit=True)`), and stop an iterative run as soon as its own progress count goes flat. Do not leave a background job unwatched while doing other work. *measured, a private design, 2026-11*
