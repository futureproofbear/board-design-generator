# KiCad scripting (pcbnew, kicad-cli)

- **Use KiCad's bundled Python** for anything that imports `pcbnew`; the system Python has no pcbnew.
- **After `board.Delete()` / `Remove()`, save and reload** before further edits. The SWIG board object can
  be left inconsistent; calls such as getting nets, the bounding box or outlines then fail.
  *measured, KiCad 10, 2026-10*
- **Use `board.FindNet(name)`**, not `GetNetsByName()`, which failed after deletions. *measured*
- **KiCad items compare equal by geometry.** `list.remove(track)` can remove a different track with the same
  shape; keep and compare items by identity (`id()` or a dict keyed by the Python object) when taking
  routes up and putting them back. *measured*
- **The custom rules file is `<project>.kicad_dru` next to the board**; copy it with every derived board
  (study and hand-routing boards) or DRC on those boards runs without the rules.
- **Router-only clearances must not leak into the saved project.** Set them for the router run, restore
  the project's rules before saving.
- **Run DRC and render from the command line** (`kicad-cli pcb drc --format json`, `kicad-cli sch erc`,
  SVG/PDF export) after every scripted step; parse the JSON, do not read the report text.
- **Before writing to a board a person is editing**, check its modification time against the last known
  save, back it up, and ask them to File > Revert afterwards.
- **Coordinates**: write endpoints exactly as read from the pads or vias; rounding breaks connectivity
  silently (the track looks connected but is not).
