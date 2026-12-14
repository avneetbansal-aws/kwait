#!/bin/sh
# Usage: gate.sh <id> <title> <expected exit> <expected cause or none> <namespace> <timeout> <kwait arguments>
# The kwait arguments are a resource such as deployment/web, or an option such as --helm RELEASE.
# Runs kwait as a pipeline gate, records title, expected, actual, stderr and stdout in
# docs/e2e/dynamic-pipeline-v1.34.11/<id>.txt and exits with the gate's own exit code.
id=$1 title=$2 want_exit=$3 want_cause=$4 ns=$5 timeout=$6
shift 6
out=${GATE_OUT:-docs/e2e/dynamic-pipeline-v1.34.11}
mkdir -p "$out"
python -m kwait "$@" -n "$ns" --timeout "$timeout" --interval 2 --stall 10 --json >"$out/$id.stdout" 2>"$out/$id.stderr"
code=$?
cause=$(python -c 'import json,sys
try:
    d = json.load(open(sys.argv[1]))
    r = d.get("resources")
    c = d.get("causes") or ([x for y in r if y.get("outcome") == d.get("outcome") for x in y.get("causes") or []] if r else [])
except ValueError:
    c = []
print(c[0]["code"] if c else "none")' "$out/$id.stdout")
{
  echo "# $title"
  echo "# expected: exit $want_exit, first cause $want_cause"
  echo "# actual:   exit $code, first cause $cause"
  echo
  echo "## progress and explanations (stderr)"
  cat "$out/$id.stderr"
  echo "## result (stdout)"
  cat "$out/$id.stdout"
} >"$out/$id.txt"
rm -f "$out/$id.stdout" "$out/$id.stderr"
cat "$out/$id.txt"
echo "exit=$code" >>"$GITHUB_OUTPUT"
exit "$code"