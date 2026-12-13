#!/bin/bash
# Route tidy pipeline: tidy_routes once, then three rounds of redraw45, angle_fix and octi_reroute, with the
# style metrics (route_metrics.py) and, if kicad-cli is found, KiCad's unconnected count after every step.
#
#   PY="<KiCad>/bin/python.exe" BDGEN_PYLIB=<folder with shapely, numpy> bash tools/tidy_pipeline.sh BOARD.kicad_pcb [WORKDIR]
#
# The board's .kicad_pro and .kicad_dru must sit beside it (the tools copy them to every step's output). Each step
# writes WORKDIR/s<n>.kicad_pcb; the input is never changed. The last line names the final board. Clearances default
# to JLCPCB's rules plus about 0.01 mm; override them with the environment variables below (mm). DRC refills the
# zones in memory first (stale fills read as clearance errors) and never saves the board. The tidy passes
# can open a near-T junction (knowledge/routing_practice.md): the "open" column must not rise; if it does, take the
# board from the step before and finish that net by hand.
#
#   CL (0.165)  PAD_CL (0.21)  HOLE_CL (0.34)  EDGE (0.33)  MIN_LEG (0.25)  SLACK (3)  REACH (6)  ROUNDS (3)
set -e
IN=${1:?usage: tidy_pipeline.sh BOARD.kicad_pcb [WORKDIR]}
D=${2:-$(dirname "$IN")/tidy}
T=$(cd "$(dirname "$0")" && pwd)
PY=${PY:-python}
CL=${CL:-0.165}; PAD_CL=${PAD_CL:-0.21}; HOLE_CL=${HOLE_CL:-0.34}; EDGE=${EDGE:-0.33}
MIN_LEG=${MIN_LEG:-0.25}; SLACK=${SLACK:-3}; REACH=${REACH:-6}; ROUNDS=${ROUNDS:-3}
CLI=${KICAD_CLI:-$(dirname "$PY")/kicad-cli}
mkdir -p "$D"
base=${IN%.kicad_pcb}
cp "$IN" "$D/s0.kicad_pcb"
for ext in kicad_pro kicad_dru; do [ -f "$base.$ext" ] && cp "$base.$ext" "$D/s0.$ext"; done
[ -f "$D/s0.kicad_pro" ] || { echo "no $base.kicad_pro beside the board: DRC would use KiCad's default rules"; exit 2; }
opens(){
  if [ -x "$CLI" ] || [ -x "$CLI.exe" ]; then
    "$CLI" pcb drc --severity-all --refill-zones --format json -o "$D/drc.json" "$1" >/dev/null 2>&1 || true
    "$PY" -X utf8 -c "import json,sys; d=json.load(open(sys.argv[1])); print(len(d['unconnected_items']), sum(v['severity']=='error' for v in d['violations']))" "$D/drc.json"
  else echo "- -"; fi
}
report(){ printf '%-3s %-14s open/errors %s | %s\n' "$1" "$2" "$(opens "$D/s$1.kicad_pcb")" \
  "$("$PY" -X utf8 "$T/route_metrics.py" "$D/s$1.kicad_pcb" 2>&1 | grep -v -i "swig\|assert" | tail -1)"; }
n=0; report 0 input
step(){ local tool=$1; shift; local nx=$((n+1))
  "$PY" -X utf8 "$T/$tool" "$D/s$n.kicad_pcb" "$D/s$nx.kicad_pcb" "$@" 2>&1 | grep -v -i "swig\|debug\|assert" \
    | grep -E "re-drew|rerouted|fixed|vertices removed|Error|error" || true
  [ -f "$D/s$nx.kicad_pcb" ] || { echo "$tool wrote no output"; exit 1; }
  n=$nx; report $n "${tool%.py}"; }
step tidy_routes.py --cl "$PAD_CL" --hole-cl "$HOLE_CL" --edge "$EDGE"
for r in $(seq 1 "$ROUNDS"); do
  step redraw45.py --pad-cl "$PAD_CL" --cu-cl "$CL" --hole-cl "$HOLE_CL" --edge "$EDGE" --slack "$SLACK" --reach "$REACH" --min-leg "$MIN_LEG"
  step angle_fix.py --cl "$CL" --pad-cl "$PAD_CL" --hole-cl "$HOLE_CL" --edge "$EDGE"
  step octi_reroute.py --cl "$CL" --pad-cl "$PAD_CL" --pad-hole-cl "$HOLE_CL" --edge "$EDGE" --min-leg "$MIN_LEG"
done
echo "FINAL $D/s$n.kicad_pcb"
