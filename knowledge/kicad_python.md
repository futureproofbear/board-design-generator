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
- **Never identify a board item by its Python wrapper.** Every `GetTracks()` returns new wrappers for the
  same items, so `id()` or `is` between two listings never matches, and `==` matches different items of
  the same geometry. Key items by `item.m_Uuid.AsString()`. Getting this wrong made a cleanup tool see
  every track as touching itself (no stub ever removed) and detach the same vias in every round.
  *measured, KiCad 10, 2026-10*
- **To try removing an item, clear its net instead of `Remove()`** (`SetNetCode(0)`: connectivity stops
  counting it; restore the net code to undo). Delete for real only at the end, through fresh wrappers
  found by UUID, then save, reload, refill the zones and save again: the stored zone fill keeps the
  clearance holes of deleted vias, and a track ending there reads as dangling. *measured, same*
