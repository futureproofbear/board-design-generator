"""The headless tool surface.

Everything a model needs to drive a board design, exposed as pure functions
that take and return JSON-serialisable dicts.  The contract is deliberately
narrow: a tool either mutates the session's design and reports what changed, or
it inspects and returns structured facts.  Nothing prints, nothing prompts.

The intended loop is:

    open_spec -> bind_device -> (read findings) -> adjust -> synthesize
      -> check -> (read violations, each with a machine-readable ``fix``)
      -> apply fix -> check -> ... -> export

``check`` is the fixed point.  A model iterates against it rather than against
prose, which is what makes the framework drivable without a human in the loop.
"""
from __future__ import annotations

import importlib
import json
import os
import sys
import traceback

from bdgen.library import standard_library
from bdgen.model import Design, IOStandard, Severity
from bdgen.rules import standard_ruleset
from bdgen import port as port_mod


class Session:
    """Holds the objects the tools operate on."""

    def __init__(self, workdir: str = "out"):
        self.workdir = workdir
        self.lib = standard_library()
        self.spec = None
        self.design: Design = None
        self.bind_result = None
        self.last_report = None
        #: set by the ``place`` tool. Until it runs, every ``layout.*`` rule
        #: -- courtyard overlap, keepouts, declared proximity, this session's
        #: own fabrication and calibration rules -- is a silent no-op in
        #: ``check()``, because those rules return immediately when there is
        #: no layout in the ruleset's context. Nothing enforced that before;
        #: the model-driven loop this module exists for could reach "check
        #: passes" without a single placement rule having run at all.
        self.layout = None
        self.layout_ctx = None
        #: set by the ``route`` tool. ``place`` alone leaves this None, and an
        #: export then writes footprints on an outline with no copper at all --
        #: a board that passes DRC because there is nothing on it to check.
        #: Cleared whenever ``place`` runs again, since copper routed against
        #: an old placement is worse than none.
        self.routes = None
        #: the module `open_design` built from, so the export can find that
        #: design's own stackup and outline rather than assuming one
        self.design_module = ""
        #: the last `.kicad_pcb` this session wrote, so `check` can run the
        #: `prov.*` rules over it. Without a path in hand those rules are
        #: dormant, and a dormant provenance check is precisely what let
        #: DECISIONS D-035's copper-free board pass for days.
        self.last_pcb = ""
        os.makedirs(workdir, exist_ok=True)


_TOOLS = {}


def tool(fn):
    _TOOLS[fn.__name__] = fn
    return fn


def tool_schema() -> list:
    """Describe the surface, for a model that wants to plan against it."""
    out = []
    for name, fn in sorted(_TOOLS.items()):
        doc = (fn.__doc__ or "").strip().splitlines()
        out.append({
            "name": name,
            "summary": doc[0] if doc else "",
            "description": "\n".join(doc),
        })
    return out


def call(session: Session, name: str, **kwargs) -> dict:
    """Dispatch a tool by name, never raising."""
    fn = _TOOLS.get(name)
    if fn is None:
        return {"ok": False, "error": "unknown tool %r" % name,
                "available": sorted(_TOOLS)}
    try:
        result = fn(session, **kwargs)
        if not isinstance(result, dict):
            result = {"result": result}
        result.setdefault("ok", True)
        return result
    except Exception as exc:
        return {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc),
                "traceback": traceback.format_exc(limit=4)}


# --------------------------------------------------------------------------
# Library inspection
# --------------------------------------------------------------------------

@tool
def list_parts(session, search: str = "") -> dict:
    """List library parts, optionally filtered by a search term."""
    parts = session.lib.search(search) if search else list(session.lib)
    return {"count": len(parts), "parts": [
        {"key": p.key, "mpn": p.mpn, "manufacturer": p.manufacturer,
         "pins": len(p.pins), "description": p.description,
         "provisional_pins": bool(p.attributes.get("provisional_pins")),
         "source": p.attributes.get("source", "native")}
        for p in sorted(parts, key=lambda x: x.key)]}


@tool
def describe_part(session, key: str) -> dict:
    """Full detail of one library part: banks, rails, pins, attributes."""
    p = session.lib.get(key)
    return {
        "key": p.key, "mpn": p.mpn, "manufacturer": p.manufacturer,
        "description": p.description, "footprint": p.footprint,
        "datasheet": p.datasheet,
        "pin_count": len(p.pins),
        "banks": {bid: {"kind": b.kind.value,
                        "allowed_voltages": list(b.allowed_voltages),
                        "supply_pin": b.supply_pin_name, "notes": b.notes}
                  for bid, b in p.banks.items()},
        "rails": p.rails,
        "attributes": p.attributes,
        "pins_sample": [{"number": x.number, "name": x.name,
                         "type": x.type.value, "bank": x.bank}
                        for x in p.pins[:24]],
    }


@tool
def find_kicad_symbols(session, library: str, pattern: str = "") -> dict:
    """Search the installed KiCad symbol libraries for real pin data."""
    from bdgen.library import kicad_symbols as ks
    if not library:
        return {"libraries": ks.available_libs()}
    return {"library": library, "symbols": ks.list_symbols(library, pattern)}


@tool
def import_kicad_symbol(session, library: str, symbol: str,
                        key: str = "") -> dict:
    """Add a stock KiCad symbol to the session library as a usable part."""
    from bdgen.library import kicad_symbols as ks
    p = ks.load_symbol(library, symbol, key=key)
    session.lib.add(p)
    return {"key": p.key, "mpn": p.mpn, "pins": len(p.pins),
            "footprint": p.footprint}


# --------------------------------------------------------------------------
# Spec and binding
# --------------------------------------------------------------------------

@tool
def open_spec(session, module: str, factory: str = "") -> dict:
    """Load a BoardSpec from a python module in the designs directory."""
    _ensure_designs_on_path()
    mod = importlib.import_module(module)
    fn = getattr(mod, factory or (module + "_spec"), None)
    if fn is None:
        cands = [n for n in dir(mod) if n.endswith("_spec")]
        if len(cands) == 1:
            fn = getattr(mod, cands[0])
        else:
            return {"ok": False, "error": "no spec factory in %s" % module,
                    "candidates": cands}
    session.spec = fn()
    return {"spec": session.spec.summary()}


@tool
def describe_spec(session) -> dict:
    """The loaded spec's signal groups, peripherals and rails."""
    s = session.spec
    if s is None:
        return {"ok": False, "error": "no spec loaded; call open_spec first"}
    return {
        "name": s.name, "description": s.description,
        "blocks": [{"name": b.name, "description": b.description,
                    "parts": b.parts,
                    "groups": [g.name for g in b.signal_groups],
                    "rails": [r.name for r in b.rails]} for b in s.blocks],
        "signal_groups": [
            {"name": g.name, "pins": g.pin_count,
             "io_standard": g.io_standard.value,
             "differential": g.differential, "direction": g.direction,
             "level_fixed": g.level_fixed,
             "level_fixed_reason": g.level_fixed_reason,
             "net_class": g.net_class, "notes": g.notes}
            for g in s.signal_groups()],
        "peripherals": [{"name": p.name, "kind": p.kind,
                         "required": p.required, "providers": p.providers,
                         "notes": p.notes} for p in s.peripherals],
        "fabric_pins_required": s.total_fabric_pins(),
    }


@tool
def bind_device(session, part_key: str) -> dict:
    """Solve bank assignment for the loaded spec against a device.

    Returns the bank plan, the peripheral mapping and, when the device cannot
    host the spec, the exact constraint that failed with escape options.
    """
    if session.spec is None:
        return {"ok": False, "error": "no spec loaded; call open_spec first"}
    part = session.lib.get(part_key)
    session.bind_result = port_mod.bind(session.spec, part)
    return session.bind_result.to_dict()


@tool
def compare_devices(session, part_keys: list) -> dict:
    """Bind the spec to several devices and summarise the trade-off."""
    if session.spec is None:
        return {"ok": False, "error": "no spec loaded"}
    rows = []
    for key in part_keys:
        part = session.lib.get(key)
        r = port_mod.bind(session.spec, part)
        rows.append({
            "part": key, "mpn": part.mpn, "feasible": r.feasible,
            "banks_used": len(r.bank_voltages),
            "unplaced": r.unplaced,
            "blocking": [f.to_dict() for f in r.errors()],
        })
    return {"comparison": rows}


@tool
def diff_bind(session, reference_part: str, target_part: str) -> dict:
    """What changes when the spec moves from one device to another."""
    if session.spec is None:
        return {"ok": False, "error": "no spec loaded"}
    ref = port_mod.bind(session.spec, session.lib.get(reference_part))
    tgt = port_mod.bind(session.spec, session.lib.get(target_part))
    return port_mod.diff_bindings(ref, tgt)


# --------------------------------------------------------------------------
# Design
# --------------------------------------------------------------------------

@tool
def open_design(session, module: str, factory: str = "build",
                **kwargs) -> dict:
    """Build a design from a python module in the designs directory."""
    _ensure_designs_on_path()
    mod = importlib.import_module(module)
    fn = getattr(mod, factory)
    result = fn(**kwargs)
    if isinstance(result, tuple):
        session.design, session.bind_result = result[0], result[1]
        if len(result) > 2:
            session.spec = result[2]
    else:
        session.design = result
    # Remembered so `_stackup_for` and `_board_for` can ask the design's own
    # module what stack and outline it wants.  Before this the export path
    # hardcoded `alpha15_stackup`, so a carrier or a mezzanine was emitted on
    # the monolithic board's ten-layer stack whatever it had declared.
    session.design_module = module
    return {"design": session.design.name, "stats": session.design.stats(),
            "metadata": session.design.metadata}


@tool
def place(session, board: dict = None, algorithm: str = "auto",
         iterations: int = 120, ns_pairs: int = 800, seed: int = 0,
         constraints_module: str = "", constraints_factory: str = "",
         mechanical_module: str = "", mechanical_factory: str = "",
         stop_after: str = "constraints") -> dict:
    """Run the layout pipeline and store the result on the session.

    Nothing else in this module used to call :mod:`bdgen.layout.pipeline` at
    all -- ``export(formats=["pcb"])`` wrote footprints with no placement,
    and every ``layout.*`` rule in ``check()`` ran with no layout to check,
    which is a silent no-op rather than an error. This is the tool that
    closes that gap: after it runs, ``check()`` sees the placement and
    ``export()`` writes the real one instead of nothing.

    ``board`` is an optional mapping (``width_mm``, ``height_mm``,
    ``margin_mm``, ``layers``, ``enclosure_height_mm``); omitted fields keep
    ``Board``'s defaults, and omitting ``board`` entirely lets the pipeline
    infer one from the design the way it already does. ``constraints_module``/
    ``constraints_factory`` and ``mechanical_module``/``mechanical_factory``
    load a project's declared constraints and mechanical features the same
    way ``open_design`` loads a design -- e.g. ``"alpha15_layout"`` /
    ``"alpha15_constraints"`` and ``"alpha15_layout"`` / ``"alpha15_mechanical"``
    -- and both are optional: a design with no power tree and no declared
    constraints still gets clustering, legalisation and the unconditional
    overlap rescue, just not stage 5's declared-constraint repair, and a
    design with no mechanical features still places, just without shield-can
    or mounting-hole keepouts to avoid. Omitting ``mechanical_*`` when a board
    actually has shield cans is a real gap, not a neutral default -- it was
    caught only by comparing this tool's own output against a placement built
    the same way but with mechanical features attached, which moved from
    HPWL 15,260 to 16,647 once real keepouts were there to route around.
    """
    from bdgen.layout import pipeline as pipeline_mod
    from bdgen.layout.model import Board as _Board
    d = _need_design(session)

    b = None
    if board:
        b = _Board(**board)

    cons = None
    if constraints_module and constraints_factory:
        _ensure_designs_on_path()
        mod = importlib.import_module(constraints_module)
        cons = getattr(mod, constraints_factory)()

    mech = None
    if mechanical_module and mechanical_factory:
        _ensure_designs_on_path()
        mmod = importlib.import_module(mechanical_module)
        mech = getattr(mmod, mechanical_factory)()

    layout, ctx, graph, partition = pipeline_mod.run(
        d, board=b, algorithm=algorithm, iterations=iterations,
        ns_pairs=ns_pairs, seed=seed, constraints=cons, mechanical=mech,
        stop_after=stop_after)
    session.layout = layout
    session.layout_ctx = ctx
    session.routes = None          # a new placement invalidates any old copper
    return {"metrics": layout.metrics, "provenance": layout.provenance,
            "utilisation": round(ctx.utilisation(), 4)}


@tool
def route(session, trace_mm: float = 0.0, clearance_mm: float = 0.0,
          via_pad_mm: float = 0.0, via_drill_mm: float = 0.0,
          impedance_widths: bool = True,
          plane_vias: bool = True,
          verbose: bool = False) -> dict:
    """Route the current placement and store the copper on the session.

    ``place`` had no counterpart, so this tool surface could reach ``export``
    with a placement and never any copper -- and it did. The monolithic
    board's ``.kicad_pcb`` sat in ``out/`` for days at 1.6 MB reporting **0
    DRC violations**, because an unrouted board trivially passes DRC: no
    copper, nothing to violate (DECISIONS D-035). ``place`` closed the half of
    that gap where placement rules never ran; this closes the half where the
    exported board never had traces.

    Geometry defaults come from the router, which takes them from the escape
    plan, so the copper matches the stackup the impedance was solved against.
    Pass a value only to override one deliberately.

    Routing this board takes minutes, not seconds, and it does not finish: see
    ``bdgen.layout.route``'s own module docstring for what it cannot do and
    D-035 for the measured completion. The result is reported honestly rather
    than as a success -- read ``completion`` before trusting the board.
    """
    from bdgen.layout import route as route_mod
    d = _need_design(session)
    if session.layout is None or session.layout_ctx is None:
        raise ValueError("no placement to route; call place() first")

    stack, rows, _escape = _stackup_for(
        d, getattr(session, "design_module", ""))
    kw = {}
    for name, val in (("trace_mm", trace_mm), ("clearance_mm", clearance_mm),
                      ("via_pad_mm", via_pad_mm),
                      ("via_drill_mm", via_drill_mm)):
        if val:
            kw[name] = val
    # The fabricator's hole rules, from the escape plan that names the fab
    # (D-083).  A design that declares none routes to the module defaults,
    # which are PCBWay's.
    for name in ("hole_clearance_mm", "hole_to_hole_mm"):
        if _escape and _escape.get(name):
            kw[name] = _escape[name]
    kw["neck_in_fields"] = route_mod.DEFAULT_NECK_IN_FIELDS
    kw["final_passes"] = route_mod.DEFAULT_FINAL_PASSES

    # The impedance plan is the reason the stackup has the heights it has, so
    # routing every class at the grid's own 0.10 mm would emit copper whose
    # width contradicts the document that sized the dielectrics.  Each class
    # width is wider than the lattice pitch was drawn for, so each costs its
    # nets a three-cell reservation instead of one -- the completion figure
    # falls, and it falls to the honest number.  ``impedance_widths=False``
    # gets the old behaviour back for a like-for-like comparison.
    if impedance_widths and rows:
        # Width and layer together, because neither alone is an impedance.
        # 0.1807 mm is 100 ohm differential *as an L3 stripline*; the same
        # copper on L1 over a 0.1 mm prepreg is something else entirely, and
        # routing to the plan's width while ignoring its layer produces a
        # board that documents an impedance it does not have.
        kw["class_widths"] = route_mod.widths_from_plan(rows)
        kw["class_layers"] = route_mod.layers_from_plan(rows, stack)
        kw["class_gaps"] = route_mod.gaps_from_plan(rows)
        # Current, not just impedance.  Rails a plane pours are skipped --
        # their copper is the plane.
        from bdgen.layout import planevia as _pv
        kw["net_widths"] = route_mod.widths_for_rails(
            d, poured=_pv.plane_nets(stack), minimum_mm=trace_mm or 0.10)
        kw["cost"] = route_mod.RouteCost(
            off_layer=route_mod.DEFAULT_OFF_LAYER,
            off_pair=route_mod.DEFAULT_OFF_PAIR)

    # Plane vias, after the search rather than before it.  A rail poured onto
    # an inner plane reaches nothing without them: its pads are on the outer
    # layers and the copper is four layers down, so the pour is a sheet the
    # board cannot touch.  Measured on the ALPHA15 (D-060), same placement and
    # the same 179 routed nets either way:
    #
    #     plane vias   completion   isolated_copper   via_dangling
    #     off            47.99%       199 (at cap)        199 (at cap)
    #     after          47.99%        49                   7
    #     first          34.58%        --                   --
    #
    # "after" is free -- a pad-to-plane via needs no routing channel, so it
    # takes whatever space is left. "first" reserves the sites before the
    # search and costs 50 nets, which is the trade D-051 measured in the
    # other direction on a smaller board.
    #
    # Reversed by D-083.  "After" was free only while nothing counted the
    # pads it left unconnected: 363 supply pads with no legal via site on
    # the 63.95% build, 164 of them FPGA balls under signal traces.  With
    # in-pad sites snapped to the lattice and the keepout sized to the rule,
    # "first" costs 7.4 points and connects 336 more supply pads; the
    # default is now first (`route_mod.DEFAULT_PLANE_VIAS_FIRST`).
    if plane_vias:
        kw["plane_vias"] = True
        kw["plane_vias_first"] = route_mod.DEFAULT_PLANE_VIAS_FIRST

    # Fine-pitch escape, staged.  The fanout stage commits escape vias and
    # their keepouts to the grid, so running it before the search costs the
    # top of CRITICALITY the empty board it would otherwise route across --
    # `ddr4_clk` 6/6 -> 1/6, measured on two seeds. Running it not at all
    # costs the fine-pitch packages, which is where 91 of 193 failures are.
    #
    # Neither is necessary. Measured at seed 3 (D-074):
    #
    #     when fanout runs   completion   ddr4_clk   impedance nets
    #     never                  55.53%        6/6           71/129
    #     upfront                53.42%        1/6           64/129
    #     after ddr4_clk         51.58%        6/6           64/129
    #     after sgmii            57.11%        6/6           70/129   <-
    #     after ddr4_addr        56.32%        6/6           71/129
    #
    # The critical classes route first on a clean grid; everything after gets
    # its escapes.
    # What the fabricator will drill, from the stackup.  Through-only leaves
    # the router exactly as it was; a declared blind via lets BGA escapes stop
    # at the first inner layer and leave the rest open (D-081).
    if getattr(stack, "via_technology", ()):
        kw["via_types"] = stack.via_types()

    if route_mod.DEFAULT_FANOUT_AFTER:
        from bdgen.layout import fanout as _fanout
        kw["fanout"] = _fanout.FanoutOptions(
            min_ring=route_mod.DEFAULT_FANOUT_MIN_RING,
            perimeter=route_mod.DEFAULT_FANOUT_PERIMETER)
        kw["fanout_after"] = route_mod.DEFAULT_FANOUT_AFTER

    res = route_mod.route(session.layout_ctx, session.layout, stack,
                          verbose=verbose, **kw)
    session.routes = res
    attempted = len(res.routed_nets) + len(res.failed_nets)
    return {"completion": round(res.completion, 4),
            "routed": len(res.routed_nets),
            "attempted": attempted,
            "failed": len(res.failed_nets),
            "failed_nets": sorted(res.failed_nets)[:40],
            "segments": len(res.segments),
            "vias": len(res.vias),
            "trace_mm": round(sum(s.length for s in res.segments), 1),
            "geometry": {k: v for k, v in kw.items()
                         if k != "class_widths"} or "router defaults",
            "class_widths": kw.get("class_widths") or "grid default only",
            "class_layers": kw.get("class_layers") or "no layer preference",
            "plane_vias": bool(kw.get("plane_vias")),
            "fanout_after": kw.get("fanout_after") or "not staged",
            "notes": res.notes[-6:]}


@tool
def design_summary(session) -> dict:
    """Instances, nets, rails and bank voltages of the current design."""
    d = _need_design(session)
    fpgas = {ref: {"part": i.part.mpn,
                   "bank_voltages": i.bank_voltages,
                   "mss_peripherals": i.attributes.get("mss_peripherals", [])}
             for ref, i in d.instances.items() if i.part.banks}
    return {"name": d.name, "description": d.description,
            "stats": d.stats(), "metadata": d.metadata,
            "programmable_devices": fpgas,
            "rails": [{"name": r.name, "v": r.voltage, "source": r.source_ref,
                       "parent": r.parent, "budget_ma": r.budget_ma,
                       "kind": r.kind, "sequence_group": r.sequence_group}
                      for r in d.rails.values()]}


@tool
def list_nets(session, prefix: str = "", net_class: str = "",
              limit: int = 100) -> dict:
    """List nets, optionally filtered by name prefix or net class."""
    d = _need_design(session)
    nets = [n for n in d.nets.values()
            if (not prefix or n.name.startswith(prefix))
            and (not net_class or n.net_class == net_class)]
    nets.sort(key=lambda n: n.name)
    return {"count": len(nets), "nets": [
        {"name": n.name, "class": n.net_class, "voltage": n.voltage,
         "diff_pair": n.diff_pair or None,
         "nodes": ["%s.%s" % (c.ref, c.pin) for c in n.connections]}
        for n in nets[:limit]]}


@tool
def inspect_instance(session, ref: str) -> dict:
    """Everything about one placed part, including what each pin connects to."""
    d = _need_design(session)
    inst = d.instances[ref]
    conns = {}
    for n in d.nets.values():
        for c in n.connections:
            if c.ref == ref:
                conns.setdefault(c.pin, n.name)
    return {
        # The placement's own ordering code, not the library part's: asking
        # about R14 and being told "RES" is the shape of the gap D-035 found.
        "ref": ref, "part": inst.part.key, "mpn": inst.bom_mpn,
        "mpn_source": inst.bom_mpn_source,
        "value": inst.display_value, "footprint": inst.footprint,
        "bank_voltages": inst.bank_voltages,
        "attributes": inst.attributes,
        "connections": [
            {"pin": p.number, "name": p.name, "type": p.type.value,
             "bank": p.bank or None, "net": conns.get(p.number)}
            for p in inst.part.pins if p.number in conns],
        "unconnected": [p.number for p in d.unconnected_pins(ref)][:40],
    }


@tool
def connect(session, net: str, endpoints: list, net_class: str = "",
            **kw) -> dict:
    """Add nodes to a net. ``endpoints`` is a list of "REF.PIN" strings."""
    d = _need_design(session)
    pins = []
    for e in endpoints:
        ref, _, pin = e.partition(".")
        inst = d.instances.get(ref)
        if inst is None:
            return {"ok": False, "error": "no instance %r" % ref}
        if not inst.part.has_pin(pin):
            return {"ok": False, "error": "%s has no pin %r" % (ref, pin)}
        pins.append((ref, inst.part.pin(pin).number))
    if net_class:
        kw["net_class"] = net_class
    n = d.connect(net, *pins, **kw)
    return {"net": n.name, "nodes": len(n.connections)}


@tool
def set_bank_voltage(session, ref: str, bank: str, voltage: float) -> dict:
    """Set an FPGA bank's supply voltage, then re-validate that bank."""
    d = _need_design(session)
    inst = d.instances[ref]
    bank_obj = inst.part.banks.get(bank)
    if bank_obj is None:
        return {"ok": False, "error": "%s has no bank %r" % (ref, bank),
                "banks": sorted(inst.part.banks)}
    inst.bank_voltages[bank] = voltage
    return {"ref": ref, "bank": bank, "voltage": voltage,
            "legal": bank_obj.permits(voltage),
            "allowed": list(bank_obj.allowed_voltages)}


# --------------------------------------------------------------------------
# Checking -- the loop's fixed point
# --------------------------------------------------------------------------

@tool
def check(session, min_severity: str = "info", rule: str = "",
          limit: int = 0) -> dict:
    """Run every rule and return structured violations with fix hints.

    Includes every ``layout.*``/``fabrication.*`` rule once :func:`place` has
    run in this session -- before that they are registered but silently
    check nothing, because they return immediately with no layout in
    context. Nothing announced that distinction previously; a model could
    call ``check`` and read a clean report that had never looked at the
    board at all.
    """
    d = _need_design(session)
    ctx = {}
    if session.layout is not None:
        ctx = {"layout": session.layout, "layout_ctx": session.layout_ctx,
              "constraints": getattr(session.layout_ctx, "constraints", None)}
    # The stackup and the outline are properties of the design, not of a
    # placement, so `fab.layer_count` must see them whether or not `place` has
    # run. Without this the one rule that compares a declared layer count
    # against the design was dormant in exactly the case it exists for: a
    # `check` on a freshly opened design.
    module = getattr(session, "design_module", "")
    try:
        stack, _rows, _esc = _stackup_for(d, module)
        ctx["stackup"] = stack
    except Exception:
        pass
    if "layout_ctx" not in ctx and module:
        _ensure_designs_on_path()
        try:
            mod = importlib.import_module(module)
        except ImportError:
            mod = None
        if mod is not None and hasattr(mod, "board"):
            ctx["board"] = mod.board()
    # The `prov.*` rules read the emitted artefact rather than the design, so
    # they need a path. Prefer the board this session wrote; otherwise fall
    # back to where `export` would have put it, because the artefact that
    # misleads somebody is the one already sitting on disk from an earlier run
    # -- that is the whole of DECISIONS D-035 finding 1.
    pcb = getattr(session, "last_pcb", "") or os.path.join(
        session.workdir, d.name, d.name + ".kicad_pcb")
    if os.path.isfile(pcb):
        ctx["pcb"] = pcb
    rep = standard_ruleset().run(d, ctx)
    session.last_report = rep
    sev = Severity(min_severity)
    rows = [v for v in rep.violations if v.severity.rank >= sev.rank
            and (not rule or v.rule == rule)]
    rows.sort(key=lambda v: (-v.severity.rank, v.rule))
    if limit:
        rows = rows[:limit]
    return {"summary": rep.summary(),
            "by_rule": {k: len(v) for k, v in sorted(rep.by_rule().items())},
            "violations": [v.to_dict() for v in rows],
            "layout_checked": session.layout is not None,
            "pcb_checked": ctx.get("pcb", "")}


@tool
def explain_rule(session, rule: str = "") -> dict:
    """What each rule checks, and why."""
    rs = standard_ruleset()
    if rule:
        for r in rs.rules:
            if r.id == rule:
                return {"id": r.id, "description": r.description,
                        "default_severity": r.severity.value,
                        "doc": (type(r).__doc__ or "").strip()}
        return {"ok": False, "error": "no rule %r" % rule,
                "rules": [r.id for r in rs.rules]}
    return {"rules": [{"id": r.id, "description": r.description,
                       "severity": r.severity.value} for r in rs.rules]}


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------

@tool
def export(session, out_dir: str = "", formats: list = None) -> dict:
    """Write KiCad outputs and run headless KiCad ERC over the result."""
    from bdgen.backends import kicad
    d = _need_design(session)
    out_dir = out_dir or os.path.join(session.workdir, d.name)
    os.makedirs(out_dir, exist_ok=True)
    formats = formats or ["netlist", "schematic", "project", "erc"]
    written, steps = {}, {}

    base = os.path.join(out_dir, d.name)
    if "netlist" in formats:
        written["netlist"] = kicad.write_netlist(d, base + ".net")
    if "schematic" in formats or "erc" in formats:
        written["schematic"] = kicad.write_schematic(d, base + ".kicad_sch")
        written["symbol_lib"] = kicad.write_bdgen_symbol_lib(
            d, os.path.join(out_dir, "bdgen.kicad_sym"))
        for pth in kicad.write_lib_tables(out_dir):
            written[os.path.basename(pth)] = pth
    if "pcb" in formats:
        from bdgen.backends import kicad_pcb
        stack, rows, escape = _stackup_for(d, getattr(session, "design_module", ""))
        # Without a session layout this falls back to write_pcb's own coarse
        # grid -- every part visible and movable, but not a placement. Once
        # `place` has run, write the layout it actually produced instead of
        # silently discarding it at the last step.
        placement = None
        if session.layout is not None:
            # `pipeline.to_placement`, not a dict comprehension over
            # `layout.placements`: the placer works board-relative and the
            # emitter writes page coordinates, and that conversion is the
            # whole reason to_placement exists.  Building the dict here
            # instead skipped the +BOARD_ORIGIN_MM and wrote every placed
            # footprint 25 mm off its own outline while the outline, the
            # copper and the pours all had it -- pads at 1.4..98.5 mm inside
            # an Edge.Cuts of 25..127 mm.  DRC then measured correct copper
            # against parts that were not underneath it, which is where the
            # `shorting_items` and most of the unconnected count came from.
            from bdgen.layout import pipeline as _pipeline
            placement = _pipeline.to_placement(session.layout)
        outline, outline_src = _board_for(session)
        # And the copper, if `route` has run. Passing the placement but not the
        # routes was the last place the board could silently lose its traces.
        rep = kicad_pcb.write_pcb(d, stack, base + ".kicad_pcb",
                                  placement=placement,
                                  routes=getattr(session, "routes", None),
                                  outline_mm=outline)
        rep["outline_mm"] = list(outline)
        rep["outline_source"] = outline_src
        written["pcb"] = rep["path"]
        session.last_pcb = rep["path"]
        steps["pcb"] = {k: v for k, v in rep.items() if k != "path"}
        written["project"] = kicad_pcb.write_project(
            d, stack, base + ".kicad_pro", rows, escape)
        # The fabricator's own rule file, beside the project, so KiCad's DRC
        # -- ours in `verify`, or anyone's in the GUI -- checks the board
        # against the rules it was routed to.  Without it the shipped board
        # was checked only against the project's global minimums (D-083).
        dru = (escape or {}).get("dru")
        if dru:
            import shutil
            src = dru if os.path.isabs(dru) else os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                dru)
            if os.path.isfile(src):
                shutil.copy(src, base + ".kicad_dru")
                written["dru"] = base + ".kicad_dru"
    elif "project" in formats:
        written["project"] = kicad.write_project(d, base + ".kicad_pro")
    if "json" in formats:
        p = base + ".json"
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(d.to_json())
        written["json"] = p

    # `erc`, `bom` and `pdf` are all produced by kicad-cli *from the
    # schematic*, so each needs one on disk. Asking for them alone used to
    # raise `KeyError: 'schematic'` from inside the export -- a traceback that
    # says nothing about the actual requirement. Name it instead.
    needs_sch = [f for f in ("erc", "bom", "pdf") if f in formats]
    if needs_sch and "schematic" not in written:
        raise ValueError(
            "%s %s produced from the schematic by kicad-cli, so it must be "
            "written in the same call: add \"schematic\" to formats"
            % (", ".join(needs_sch), "is" if len(needs_sch) == 1 else "are"))

    if "erc" in formats:
        steps["erc"] = _erc_summary(kicad, written["schematic"])
    if "drc" in formats and written.get("pcb"):
        from bdgen.backends import kicad_pcb
        steps["drc"] = _drc_summary(kicad_pcb, written["pcb"],
                                    written.get("schematic", ""))
    if "bom" in formats:
        r = kicad.export_bom(written["schematic"], base + ".csv")
        steps["bom"] = {"returncode": r["returncode"],
                        "stderr": r["stderr"][-400:]}
        written["bom"] = base + ".csv"
    if "pdf" in formats:
        r = kicad.export_pdf(written["schematic"], base + ".pdf")
        steps["pdf"] = {"returncode": r["returncode"],
                        "stderr": r["stderr"][-400:]}
        written["pdf"] = base + ".pdf"

    return {"out_dir": out_dir, "written": written, "steps": steps,
            "kicad": kicad.version()}


def _board_for(session):
    """The outline to emit, in mm, preferring what the design itself declares.

    ``write_pcb`` defaults to ``DEFAULT_OUTLINE_MM`` -- the monolithic board's
    102 x 99 -- and nothing was overriding it. That was invisible while the
    only board exported *was* 102 x 99, and wrong the moment a second one
    existed: the mezzanine is a 67.6 x 30 mm SO-DIMM card, and its first export
    put pads at x = 254 mm, four board-widths off the end of a card that has to
    fit a socket.

    A session layout wins, because that is the outline the placement was
    actually optimised against; then the design module's own ``board()``; then
    the default.
    """
    lctx = getattr(session, "layout_ctx", None)
    board = getattr(lctx, "board", None) if lctx is not None else None
    if board is None:
        module = getattr(session, "design_module", "")
        if module:
            _ensure_designs_on_path()
            import importlib
            try:
                mod = importlib.import_module(module)
            except ImportError:
                mod = None
            if mod is not None and hasattr(mod, "board"):
                board = mod.board()
    if board is None:
        from bdgen.backends.kicad_pcb import DEFAULT_OUTLINE_MM
        return DEFAULT_OUTLINE_MM, "emitter default"
    return ((float(board.width_mm), float(board.height_mm)),
            "declared by the design")


def _stackup_for(design, module: str = ""):
    """The stackup, impedance plan and escape geometry for a design.

    A design module may declare its own by defining ``stackup()``; failing
    that, the monolithic board's stack is used. The fallback is what this
    function used to do unconditionally, which meant an eight-layer carrier
    and a ten-layer monolith were emitted with byte-identical stackups and
    nothing anywhere reported the mismatch.
    """
    _ensure_designs_on_path()
    import importlib
    if module:
        try:
            own = importlib.import_module(module)
        except ImportError:
            own = None
        if own is not None and hasattr(own, "stackup"):
            stack = own.stackup()
            rows = (own.impedance_plan(stack)
                    if hasattr(own, "impedance_plan") else [])
            escape = getattr(own, "ESCAPE", None)
            if escape is None:
                escape = importlib.import_module("alpha15_stackup").ESCAPE
            return stack, rows, escape
    mod = importlib.import_module("alpha15_stackup")
    stack = mod.alpha15_stackup()
    return stack, mod.impedance_plan(stack), mod.ESCAPE


def _drc_summary(kicad_pcb, pcb_path: str, sch_path: str) -> dict:
    import json as _json
    res = kicad_pcb.drc(pcb_path, schematic=sch_path)
    out = {"returncode": res["returncode"],
           "stdout": res["stdout"].strip()[-300:]}
    if res.get("report") and os.path.isfile(res["report"]):
        with open(res["report"], encoding="utf-8") as fh:
            data = _json.load(fh)
        counts = {}
        for key in ("violations", "unconnected_items", "schematic_parity"):
            for v in data.get(key) or []:
                k = "%s/%s" % (key, v.get("type"))
                counts[k] = counts.get(k, 0) + 1
        out["counts"] = counts
        out["report"] = res["report"]
    return out


def _erc_summary(kicad, sch_path: str) -> dict:
    res = kicad.erc(sch_path)
    out = {"returncode": res["returncode"],
           "stdout": res["stdout"].strip()[-400:],
           "stderr": res["stderr"].strip()[-400:]}
    if res.get("report") and os.path.isfile(res["report"]):
        with open(res["report"], encoding="utf-8") as fh:
            data = json.load(fh)
        counts, samples = {}, []
        for sheet in data.get("sheets", []):
            for v in sheet.get("violations", []):
                k = "%s/%s" % (v.get("severity"), v.get("type"))
                counts[k] = counts.get(k, 0) + 1
                if len(samples) < 12:
                    samples.append({
                        "severity": v.get("severity"), "type": v.get("type"),
                        "description": v.get("description"),
                        "items": [i.get("description")
                                  for i in v.get("items", [])][:2]})
        out["report"] = res["report"]
        out["counts"] = counts
        out["samples"] = samples
    return out


@tool
def port_report(session, reference_part: str = "xc7z020_clg400",
                target_part: str = "mpfs095t_fcvg484",
                candidates: list = None) -> dict:
    """The full device-swap analysis: feasibility, diff and recommendation."""
    from bdgen.report import port_report as _pr
    if session.spec is None:
        return {"ok": False, "error": "no spec loaded"}
    return _pr(session.spec, session.lib, reference_part, target_part,
               candidates)


# --------------------------------------------------------------------------

def _need_design(session) -> Design:
    if session.design is None:
        raise RuntimeError("no design loaded; call open_design first")
    return session.design


def _ensure_designs_on_path() -> None:
    """The framework, the bundled example, and the design folders of the repo using the framework:
    BDGEN_DESIGN_PATH (os.pathsep-separated) and the current directory."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    extra = [p for p in os.environ.get("BDGEN_DESIGN_PATH", "").split(os.pathsep) if p]
    for p in (root, os.path.join(root, "examples", "alpha15"), os.getcwd(), *extra):
        if p not in sys.path:
            sys.path.insert(0, p)
