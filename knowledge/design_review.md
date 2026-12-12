<!-- doc: title="Design review: reliability and redundancy" status=draft date=2026-12-01 owner=futureproofbear -->
# Design review: reliability and redundancy

- **Part count says little about failure rate.** On a 2,000-part power board, resistors and capacitors
  were 72 % of the parts and about 12 % of the failure rate (generic handbook rates); ICs were 50 % and
  transistors 26 %. Argue reliability from where the failure rate sits and from what each failure cuts,
  not from the count. *measured with assumed generic rates, a private design, 2026-11*
- **Check where the redundancy sits, not only that there is some.** The same board had every rail 1+1
  (each about 19 x less likely to be lost) while the two critical feeds were single switches and the
  battery reached the bus through series stages with no bypass. Redundancy tends to go where it is cheap to
  add. For each function that must never be lost, list the parts whose single failure cuts it, before
  claiming a single-failure requirement is met. *measured, same*
- **Handbook rates are a floor in space.** For automotive parts in orbit, radiation effects (latch-up,
  burnout of power FETs) and workmanship dominate and are not in the handbook numbers; the case for a
  redundancy rests on them. Report the random-failure figure as a floor and add the radiation exposure of
  each single point. *reference: common practice; observed in the same review*
