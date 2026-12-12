#!/bin/sh
# Compact connector list: part, gender, start, axis direction. Usage: ports.sh part...
B="$(dirname "$0")/../../native/build/tools/bm/bm"
for p in "$@"; do
  printf "%s: " "$p"
  "$B" connectors "$p.dat" | awk 'NR>1 && $1=="cyl" {d=($9=="1.00")?"+x":($9=="-1.00")?"-x":($10=="-1.00")?"up":($10=="1.00")?"dn":($11=="1.00")?"+z":"-z"; printf "%s(%s,%s,%s)%s%s ", $2, $5+0,$6+0,$7+0, d, ($13>8.5?"L":"")}'
  echo
done
