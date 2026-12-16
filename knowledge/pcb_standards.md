<!-- doc: title="PCB build standards: IPC classes and ECSS design rules" status=draft date=2026-12-01 owner=futureproofbear -->
# PCB build standards: IPC classes and ECSS design rules

What the common build and design standards ask of a fine-pitch board, and how to choose one. The
standards themselves are sold, not published; the values here are as quoted by public sources (fab
guides, standard summaries) and the published ECSS document. Sources disagree in places, noted below.
Read the purchased standard before a value goes on a fab drawing. Collected for a private design,
2026-11. *reference*

## IPC-6012: Class 2 and Class 3

IPC-6012 is the qualification and performance specification for rigid boards; the class is what the fab
builds and inspects to. Class 2 is dedicated service (most industrial products), Class 3 high reliability
(life support, aerospace, military). Design rules come from IPC-2221 (generic) and IPC-2222 (rigid).

| item | Class 2 | Class 3 |
|---|---|---|
| hole wall copper, average | 20 um | 25 um |
| hole wall copper, thinnest area | 18 um | 20 um |
| wrap plating over a filled via | 5 um | 12 um |
| external annular ring | 90-degree breakout allowed | 50 um minimum |
| internal annular ring | 90-degree breakout allowed | 25 um minimum |

- **Annular ring: sources disagree.** Most public summaries quote the table above; some say Class 2
  allows breakout on external lands only with a minimum lateral spacing kept, others that a 90-degree
  breakout on internal lands needs a fillet or teardrop at the track junction. Plan for the stricter
  reading: teardrops on every via and pad where a track enters on a land that may break out.
- **Class 2 with small vias.** A small through via (for example a 0.15 mm drill in a 0.35 mm pad) in a
  fine-pitch BGA field leaves 0.1 mm of nominal ring before drill tolerance: it meets Class 2 only on the
  breakout allowance, and the fab must confirm it can hold that drill and ring. Fine tracks (0.09 mm and
  below) are marginal for a Class 2 fab too; widen outer-layer tracks to 0.10 mm or more where there is
  room, and ask for the fab's capability sheet.
- **Via-in-pad.** Filled and capped vias in pads are IPC-4761 Type VII; name it on the fab drawing.

## IPC-2221B: spacing and lands

**Conductor spacing, Table 6-1 (minimum, mm).** B1 internal; B2 external, uncoated, sea level to
3050 m; B4 external with permanent polymer coating; A5 external with conformal coating over the
assembly; A6 external component lead or termination, uncoated; A7 external component lead or
termination, with conformal coating.

| voltage (DC or AC peak) | B1 | B2 | B4 | A5 | A6 | A7 |
|---|---|---|---|---|---|---|
| 0-15 V | 0.05 | 0.1 | 0.05 | 0.13 | 0.13 | 0.13 |
| 16-30 V | 0.05 | 0.1 | 0.05 | 0.13 | 0.25 | 0.13 |

Rows up to 30 V as quoted by a public EDA vendor summary of Table 6-1 (EMA Design Automation, "PCB
clearance and creepage distance table"). Above 30 V, and for the B3 column (uncoated above 3050 m, the
case for a board in space), the values rise steeply: take them from the standard itself, not from memory.

**Land size, IPC-2221 clause 9.** Minimum land = a + 2b + c, where a is the largest finished hole
(nominal plus tolerance), b the minimum annular ring (0.05 mm external, 0.025 mm internal as commonly
quoted) and c the fabrication allowance for the producibility level (Table 9-1; one public summary quotes 0.4 mm for level
A, 0.25 mm for B, 0.2 mm for C, not checked against the standard). A fine-pitch BGA field rarely fits level A; state the level used.

## ECSS-Q-ST-70-12C Rev.1 (30 April 2025): design rules for printed circuit boards

The European space standard for PCB design. Published free at
https://ecss.nl/standard/ecss-q-st-70-12c-rev-1-design-rules-for-printed-circuit-boards-30-april-2025/
(the page links the document). Its procurement and qualification companion is ECSS-Q-ST-70-60.

Key limits for a fine-pitch board:

| clause | rule |
|---|---|
| 7.3.5a | via aspect ratio (board thickness over drilled diameter) at most 7 |
| 7.5.3f | external pad diameter = finished hole + 0.6 mm (+ 0.5 mm accepted only as a Review Item) |
| 7.5.3h | internal pad diameter = drilled hole + 0.3 mm or more (smaller only as a Review Item, 7.5.3i) |
| 7.4.3 | tracks should not be on external layers |
| Tables 7-4, 7-5, 13-7 | minimum track width and spacing (by copper thickness, layer, and for fine pitch) |
| via rules | tented vias are not permitted; teardrops are recommended |
| clause 11 | HDI (sequential build-up, microvias): the route for fine-pitch BGAs |

**Conclusion for a fine-pitch BGA on through vias:** a standard 1.6 mm board with a 0.15 mm drill has an aspect
ratio near 10:1, its via pads are far below hole + 0.6 mm, and 0.09 mm tracks and gaps fall below the
track and spacing tables. Such a board does not meet ECSS-Q-ST-70-12C and is marginal for IPC Class 2
(needs fab confirmation, teardrops for the 90-degree breakout allowance, IPC-4761 Type VII for via-in-pad).
Meeting ECSS needs HDI build-up (clause 11) under the BGA: microvias in the outer layers, through vias at a
coarser pitch. Record the non-compliance as a deviation if a customer asks for ECSS. *reference*

## How to choose a build standard

1. **Ask what the customer or programme requires.** A contract that names ECSS or IPC Class 3 settles it;
   design to it from the start, because the via and pad rules decide the BGA escape and the layer count.
2. **Check the finest part first.** The BGA pitch decides the via size, and the via size decides which
   standards are reachable with through vias. Work out the aspect ratio and pad size before the stackup.
3. **Keep the stack-up symmetric.** Copper weight and dielectric thickness mirror about the centre
   (L1 = Ln, L2 = Ln-1 ...). Check with `tools/stackup_check.py` as soon as the stack-up is drawn.
4. **Ask the fab.** Get its capability sheet for the class: smallest drill per board thickness, ring, track
   and gap, filled vias. A fab that builds Class 3 routinely may confirm values that public summaries call
   marginal.
5. **Write the choice down with the deviations.** The standard, the class, every point that needs the
   fab's confirmation, and the actions (teardrops, widened outer tracks, the via-in-pad type) belong in the
   design's decisions and on the fab drawing.
5. **Cheap insurance:** teardrops, the widest track and ring the space allows, no tented vias where ECSS
   may be asked for later, and coating or B3 spacing on anything that sees vacuum or altitude.
