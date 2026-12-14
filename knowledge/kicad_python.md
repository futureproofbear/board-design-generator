<!-- doc: title="KiCad scripting (pcbnew, kicad-cli)" status=draft date=2026-12-01 owner=futureproofbear -->
# KiCad scripting (pcbnew, kicad-cli)

- **Use KiCad's bundled Python** for anything that imports `pcbnew`; the system Python has no pcbnew.
- **After `board.Delete()` / `Remove()`, save and reload** before further edits. The SWIG board object can
  be left inconsistent; calls such as getting nets, the bounding box or outlines then fail.
  *measured, KiCad 10, 2026-10*
- **Reloading in the same process is not always enough.** After `Remove()` of items held in Python, a later
  walk of `GetTracks()` failed ("SwigPyObject has no attribute Cast"), even on a board loaded fresh in the
  same process. A tool that edits in passes (one net after another) is safer as one child process per
  pass. *measured, KiCad 10, 2026-11*
- **`GetBoardEdgesBoundingBox()` includes the outline's line width**, and edge-cuts circles inside the
  outline (mounting holes) are board edge for the copper-to-edge rule. *measured, KiCad 10, 2026-11*
- **Zone fills are per zone.** To find a net's copper islands on a layer, `BooleanAdd` the
  `GetFilledPolysList(layer)` of every zone of the net on that layer, then take the outlines (with their
  holes); counted per zone, adjacent zones of one net read as separate islands. *measured, KiCad 10, 2026-11*
- **The editor's lock file** `~<project>.kicad_pro.lck` next to the project means the board is open. Check
  for it and for a running KiCad before writing a board a person edits, and compare the board's hash with
  the one recorded at the last write. *observed*
- **Use `board.FindNet(name)`**, not `GetNetsByName()`, which failed after deletions. *measured*
  Matching names through `GetNetsByName().values()` is not safe either: the net object taken from that
  map gave a new via the wrong net (a regulator's power-good net instead of an address line). Collect the
  full name as a `str`, take the object with `FindNet(full_name)`, and assert its name after
  `SetNet()`. *measured, KiCad 10, 2026-11*
- **A via saved without copper of its own net gets another net on reload.** When the file is loaded, a
  via that touches no track or pad of its net takes the net of the copper it sits in (a zone, another
  net's track). Add a via together with its connecting track in the same save, never one first and the
  other in a later pass. Then reload the saved file and check the net of every via and track the run
  added, and stop if one changed. `tools/board_edit.py` does this. *measured, KiCad 10, 2026-11*
- **Wrap every KiCad Python call in a timeout** (`timeout 120 python.exe ...`), the process-list query
  that checks the editor is closed included: a script that hits an assert, or a `tasklist` without a
  filter, has hung a session for minutes. *measured, 2026-11*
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
- **To try removing an item, move it far off the board and clear its net, instead of `Remove()`**; move it
  back and restore the net to undo. Clearing the net alone is not enough: `BuildConnectivity()` still
  joins the item to the copper it touches, so a via whose removal opens a net goes unnoticed (it did, in a
  cleanup run: the in-session count held, the reloaded board had one more open net). Moving it alone
  leaves an isolated item of the net that counts as unconnected. Keep the offset inside KiCad's 32-bit
  nanometre range (1 m is fine, 10 m overflows). Delete for real only at the end, through fresh wrappers
  found by UUID, then save, reload, refill the zones and save again: the stored zone fill keeps the
  clearance holes of deleted vias, and a track ending there reads as dangling. Then compare the reloaded
  board's unconnected count with the input's. *measured, KiCad 10, 2026-10*
- **A failed KiCad assert hangs a headless script** instead of raising: it waits on a dialog nobody sees,
  with the process idle. `PCB_VIA.GetWidth()` without a layer is one (use `GetWidth(layer)`). A script that
  sits at a few seconds of CPU and never ends is likely this; run the call in a child process with a
  timeout and read its stderr. *measured, KiCad 10, 2026-10*
- **KiCad joins two tracks whose round ends overlap**, even when neither end lies inside the other track
  (two 0.09 mm tracks with ends 0.07 mm apart count as connected). A checker that joins only at shared end
  points or T-junctions disagrees with KiCad there, and a cleanup checked by KiCad's count alone can leave
  such a pinched joint behind (it did, removing both copies of a duplicated jog). *measured, same*
- **A connectivity count cannot protect copper of nets that are still open.** Removing a fan-out via of a
  net not yet routed (a via in a ball pad, a dog-bone) leaves the unconnected count unchanged, the net
  being open before and after. A cleanup must only remove "single-layer" vias on nets that are complete;
  one that did not took out 186 fan-out vias, and KiCad's DRC lists such vias as dangling until their
  routes arrive, which is not debris. *measured, same*
- **A track joins a via where it reaches the via's pad, not only at the centre.** Routers end tracks
  off-centre (a via dropped into a passive's pad, an end 0.03 mm short). Test track-to-via contact by
  distance to the segment, not by matching end coordinates. *measured, same*
- **Read what you need into plain tuples before `Remove()`.** Wrappers of a board's items taken before a
  footprint was removed crashed the process when used after it, in the same pass. Read positions, nets,
  widths and fill hits first, remove, save, then work on the tuples (`tools/part_remove.py`). *measured,
  KiCad 10, 2026-11*
- **Net names from `GetNetsByName().keys()` are `wxString`**, without `split`: wrap them in `str()`.
  *measured, same*
- **`SHAPE_CIRCLE.Collide` takes only a `SEG` from Python.** Test hole-to-hole spacing with plain
  distances; a pad's effective shape does collide with a circle. *measured, same*
- **A library footprint must be added to a board before `Flip()`.** *measured, same*
- **KiCad's dangling-end test is not its connectivity test.** A short jog whose free end reaches back over
  the next piece of its own run is reported dangling, though the round ends overlap. A cleanup that joins
  ends by overlap must not count the piece a track already touches at its other end. *measured, same*
- **Load one library footprint per instance.** A copy made with `pcbnew.FOOTPRINT(lib_fp)` keeps the
  library footprint's UUIDs, and the copy's pads and graphics came back as bare `SwigPyObject`s that could
  not be used. Call `FootprintLoad` once per part instead (`tools/place_new.py`, `tools/sync_netlist.py`).
  *measured, KiCad 10, 2026-11*
- **`FootprintLoad` after board edits failed in KiCad 10.** Load every library footprint a run needs
  before the first `Add`, `Remove` or net change, or split the run into two processes (parts first, then
  nets: `tools/sync_netlist.py --phase`). *measured, KiCad 10, 2026-11*
- **Build the net map before adding footprints.** `GetNetsByName()` failed after footprints were added in
  the same session; read it into a dict of `str` names first and add new nets to that dict as you create
  them. *measured, KiCad 10, 2026-11*
- **Duplicate UUIDs make DRC reports name the wrong parts.** The JSON report's item descriptions are
  mapped to board items by UUID; two footprints that share one (a copied footprint, above) are reported
  under the other's reference. When a DRC finding names a part that is nowhere near its position, look
  for duplicate UUIDs. *measured, KiCad 10, 2026-11*
- **A track end inside a pad or a via ring counts as connected for KiCad, not for a strict tool.** KiCad
  joins by overlap; tools that follow exact end points (chain finders, loop pruning, length measurement
  pad to pad) see a gap there. Snap ends onto the pad or via centre before running such tools
  (`tools/tidy_routes.py --passes snap`, check with `tools/overlap_joints.py`). *measured, 2026-11*
- **A session import shows a message box when it skips items**, and a headless script then waits on it with
  the process idle (no CPU, a window titled "Message"): "N session item(s) were skipped due to unresolved
  reference, layer, or padstack". The copper is imported; only the box blocks. Watch the child process for a
  window of that title, log its text and close it (WM_CLOSE on Windows), rather than waiting for a timeout:
  it cost 12 minutes on a board whose routing had finished. *measured, KiCad 10, 2026-11*
- **pcbnew 10 writes the net of a track, via, pad or zone by name, not by code.** A file parser that takes
  `int()` of the `(net ...)` field breaks on every board pcbnew 10 has saved (after a session import, for
  example); `fill_zones` did, until it keyed nets by the field's text. Key by the text, which is consistent
  within one file whichever version wrote it. *measured, KiCad 10, 2026-11*
- **KiCad 10 silently drops a footprint that carries both `fp_text reference` and a `property "Reference"`.** A
  hand-made library footprint in the old style (`fp_text reference/value`), copied into a board by a writer that
  also adds the properties, loaded with no message and no part: all 8 GaN transistors of a power board were
  missing, through two autorouter trials. After every board write, compare the footprints pcbnew loads with the
  references in the file. *measured, KiCad 10, 2026-11*
- **A board writer can leave a bottom footprint flagged as front.** pcbnew reported `IsFlipped() == False` and layer
  F.Cu for parts whose pads are on B.Cu. Take a part's side from its pads' copper layers, not from the flag.
  *measured, same*
- **`GetDrawings()` fails the same way as `GetTracks()` (above)** once a zone or track has been removed in the
  run: read the outline and holes before removing anything. A tool re-run on its own output (replacing earlier
  keep-outs) hit it. *measured, KiCad 10, 2026-12*
- **UUIDs in a DRC JSON go stale after a zone refill re-saves the board**: deleting the reported items by UUID
  then misses. Match by net, layer, length and position instead. *measured, KiCad 10, 2026-12*
- **Saving a board writes its project file.** A board loaded without its `.kicad_pro` carries KiCad's default
  rules, and `SaveBoard` writes them into the output's `.kicad_pro`: 15-16 false clearance errors on the next DRC.
  Copy the source's `.kicad_pro` and `.kicad_dru` beside the output (`tools/_boardgeo.save`); `tidy_routes.py`
  refuses an input without one. *measured, KiCad 10, 2026-12*
- **shapely in KiCad's Python.** It is not bundled and PYTHONPATH is ignored: install it into a folder with that
  Python's version and put the folder on `sys.path` (`--pylib` / `BDGEN_PYLIB`, `tools/_boardgeo.py`). *measured*
- **Do not call `board.BuildConnectivity()` between adding vias and `ZONE_FILLER(board).Fill()`.** On a board with
  a GND plane on an inner layer, every via added by script (with its net set) came back as a GND via: connectivity
  ran before the zones were refilled, saw each via inside the old GND fill and gave it that net. Set the nets, fill,
  save; let the reload build connectivity. 178 pour vias of six nets turned into GND before this was found.
  *measured, KiCad 10, 2026-12 (a 4-layer power prototype, scripted pours with via arrays)*
- **A script that resizes every zone to a new outline must skip rule areas** (`zone.GetIsRuleArea()`). The
  emitter's "no pour" keep-outs round fine-pitch pins, resized to the whole board, emptied every fill with no
  error. *measured, same*
- **`zone.SetOutline(poly)` with a `SHAPE_POLY_SET` built in Python crashed pcbnew (segfault).** Edit the zone's
  own outline instead: `zone.Outline().RemoveAllContours()`, then `zone.Outline().AddOutline(chain)` per contour.
  *measured, same*
- **Zones of one net, layer and priority that overlap are a DRC error** (`zones_intersect`), even with the same
  settings. Union them first (`SHAPE_POLY_SET.BooleanAdd`) and write one zone. *measured, same*
- **A router, or a DRC gate inside one, sees only the board's own design settings, not the fabricator's
  `.kicad_dru`.** A scripted finish gated by DRC on the project rules reported 0 errors; the same board under the
  fabricator's rule file had 17 `hole_to_hole` (0.4 mm against 0.5 mm, different nets), 8 pad-to-track clearance
  faults at through-hole test points and 5 dangling tracks (a warning by default). Copy the `.kicad_dru` beside
  every board the gate checks, raise `hole_to_hole` and `track_dangling` to errors in `rule_severities`, and give
  the router's copy of the project the fabricator's different-net `min_hole_to_hole` (the router's grid reads only
  that). Keep it out of the delivered project: as a board minimum it also applies to holes with no net, and failed
  every mouse-bite hole (0.5 mm at 0.8 mm pitch). Likewise a board `min_hole_clearance` above the fabricator's
  via-to-track figure overrides the rule file's looser via rule and failed 77 items. *measured, same*
- **`footprint.SetField(name, value)` creates a new field visible on the front silk at the footprint origin.**
  Copying part numbers and makers onto every footprint this way printed two 1.27 mm text lines over each part,
  top side even for bottom parts: hundreds of silk-over-copper and silk-overlap warnings, and unreadable silk if
  ordered. After `SetField`, take the field (`footprint.GetField(name)`), `SetVisible(False)` and put it on the fab
  layer of the part's side. *measured, KiCad 10, 2026-12*
- **When deciding a footprint's side from its pads, ignore pads with no copper layer.** Paste-only apertures of
  an exposed pad have only a paste layer; a check that required every pad to be on the bottom copper left three
  bottom QFN/SON parts flagged as front, which puts them on the wrong side of the placement file.
  *measured, same*
- **KiCad DRC can report pair-gap and isolated-copper findings, or not, depending on copper elsewhere on the board.**
  On a 14-layer board, re-laying only DDR tracks made DRC report two pair-gap findings on an untouched clock pair,
  and an isolated-copper warning moved from one net's inner-layer island to another's with no copper changed there.
  The same file always gives the same report. Compare DRC runs by type, rule and net counts, not by positions, and
  when a finding appears away from the edits, bisect the edit groups to find the one that brings it. *observed,
  KiCad 10, 2026-12*
- **An analysis that refills zones needs the project's `.kicad_dru` beside the board.** A current check that
  refilled a reversed copy without the custom rules found a false over-current (1.71 against 1.31 A/mm on one pour
  neck); a refill in KiCad's Python without the rules gave about 9 % less GND copper to a thermal model; a ground
  dump that refilled in memory did not finish in 20 min under a 1 GB cap. Save the board refilled with its project
  rules (`kicad-cli pcb drc --refill-zones --save-board` beside the `.kicad_pro` and `.kicad_dru`), check that a
  second refill changes nothing, and let the analyses read the stored fills (no refill). A tool that must refill
  copies both project files beside its copy first. *measured, KiCad 10, 2026-12*
