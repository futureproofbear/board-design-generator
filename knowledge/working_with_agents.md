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
- **Text with backslash escapes**: write it with a file-edit tool or literal bytes. Shell heredocs and
  regex replacement turn `\n` and `\\` into control characters or drop them. *measured, repeatedly*
