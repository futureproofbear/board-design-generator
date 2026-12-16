# Open items

Open decisions, actions, change requests to other units, findings to check and Confluence master updates for this repo, while Jira is paused. Rules: AGENTS.md, "OPEN.md". The daily brief reads this file.

IDs: `BDG-O-nnn`, never reused. Seeded 2026-12-12 from the process scan; add a row whenever a document says "pending", "to be filed" or "owner to decide".

## Open

| ID | Since | Type | Item | Owner | Link |
|---|---|---|---|---|---|
| BDG-O-002 | 2026-12-13 | action | tidy_routes.py (snap, pull) and redraw45.py can open a near-T junction: an end close to, but not exactly on, another track of its net is not taken as an anchor. Treat an end within the host track's half width as a T (split the host there) before pulling, and add a regression case; until then run DRC with opens after every pass (knowledge/routing_practice.md) | futureproofbear | [routing_practice](knowledge/routing_practice.md) |
| BDG-O-003 | 2026-12-16 | finding to check | The ALPHA15 carrier example's 8-layer stack-up (`examples/alpha15/alpha15_carrier.py` `stackup()`) is not symmetric: the dielectrics below L2 and L6, and below L3 and L5, are 0.2 against 0.1 mm. Found by the new symmetry check. Rebalance the dielectrics and re-solve its impedance plan, then drop the exception in `tests/test_bdgen.py` `test_a_plane_with_no_pour_net_is_reported`. | owner | #16 |

## Closed

| ID | Closed | Item | Closed by |
|---|---|---|---|
| BDG-O-001 | 2026-12-12 | pcb-router and parity lessons from a prototype place and route (locked copper, net-class patterns, tracks through pours, parity without the schematic, lost REF**, high-current returns on thermal spokes), merged into PR #4's board-layout skill and tidy_routes rather than forked | PR #4 |
