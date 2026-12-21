# Sourced by the test scripts: the variants and how one is run.
# A run is one variant on all tasks, saved in data/runs/final/<variant>/<repetition>/.
#
#   final_tests/1_thinking.sh      each variant once
#   final_tests/1_thinking.sh 3    up to 3 runs of each variant: finished ones are skipped, never overwritten
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

REPETITIONS=${1:-1}  # the argument of the script that sources this file
if [[ ! $REPETITIONS =~ ^[1-9][0-9]*$ ]]; then
    echo "usage: $0 [number of runs of each variant, default 1]" >&2
    exit 1
fi
PYTHON=../.venv/bin/python
# An outage breaks every remaining task: such a run is repeated after a pause. One or two broken tasks only give a warning.
ATTEMPTS=3
MAX_BROKEN=3
RETRY_PAUSE_S=${RETRY_PAUSE_S:-600}
# Per run (one process), overrides .env: a carbon run could reach the 10 USD set there.
export LLM_BUDGET_USD=30

FULL_HISTORY=(--history observation,reasoning,action --max-history 70)  # 70: the longest step limit

# The baseline is hydrogen-medium; every other variant changes one thing.
variant_args() {
    case $1 in
        hydrogen-medium)     ARGS=(--model gemini-4-hydrogen     --thinking-level medium "${FULL_HISTORY[@]}") ;;
        hydrogen-low)        ARGS=(--model gemini-4-hydrogen     --thinking-level low    "${FULL_HISTORY[@]}") ;;
        hydrogen-high)       ARGS=(--model gemini-4-hydrogen     --thinking-level high   "${FULL_HISTORY[@]}") ;;
        flash-lite-medium)   ARGS=(--model gemini-3.5-flash-lite --thinking-level medium "${FULL_HISTORY[@]}") ;;
        carbon-medium)       ARGS=(--model gemini-4-carbon       --thinking-level medium "${FULL_HISTORY[@]}") ;;
        no-history)          ARGS=(--model gemini-4-hydrogen     --thinking-level medium --history none) ;;
        actions-only)        ARGS=(--model gemini-4-hydrogen     --thinking-level medium --history action --max-history 70) ;;
        no-dolibarr-prompt)  ARGS=(--model gemini-4-hydrogen     --thinking-level medium "${FULL_HISTORY[@]}" --no-dolibarr-prompt) ;;
        *) echo "unknown variant: $1" >&2; exit 1 ;;
    esac
}

run_once() {  # <variant> <repetition>
    local name="final/$1/$2" dir="data/runs/final/$1/$2" attempt
    if [[ -f $dir/summary.json ]]; then
        echo "== $name: already done, skipped"
        return
    fi
    variant_args "$1"
    mkdir -p "data/runs/final/$1"
    for attempt in $(seq "$ATTEMPTS"); do
        set_aside "$dir"
        require_commit
        echo "== $name: started $(date '+%d.%m %H:%M')"
        if "$PYTHON" run.py --agent erp --all --name "$name" "${ARGS[@]}" 2>&1 \
            | tee -a "$dir.log" | progress && report "$dir"; then
            return
        fi
        echo "== $name: FAILED (attempt $attempt of $ATTEMPTS), see $dir.log" >&2
        tail -3 "$dir.log" >&2
        set_aside "$dir"
        if grep -q BudgetExceeded "$dir.log"; then
            echo "LLM_BUDGET_USD reached" >&2
            exit 1
        fi
        [[ $attempt == "$ATTEMPTS" ]] || sleep "$RETRY_PAUSE_S"
    done
    exit 1
}

# Reads the log of a run, prints one line per task: "   17:02  3/13 create-product-orange: SUCCESS (11 steps)".
progress() {
    local line
    while IFS= read -r line; do
        if [[ $line =~ runner:Task\ ([0-9]+/[0-9]+):\ (.*) ]]; then
            printf '   %(%H:%M)T  %s %s: ' -1 "${BASH_REMATCH[1]}" "${BASH_REMATCH[2]}"
        elif [[ $line =~ Saved\ execution\ trace\ for\ task\ [^:]+:\ ([A-Z]+\ \([0-9]+\ steps) ]]; then
            echo "${BASH_REMATCH[1]})"
        fi
    done
}

# Keep the data of an interrupted or broken run under another name, so that the run can start again.
set_aside() {  # <run directory>
    if [[ -d $1 ]]; then
        mv "$1" "$1.interrupted-$(date +%Y%m%d_%H%M%S)"
        echo "== $1: incomplete, set aside"
    fi
}

require_commit() {
    if [[ -n $(git status --porcelain) ]]; then
        echo "Commit first: the saved commit must be the exact code." >&2
        exit 1
    fi
}

# Result and cost of a run. Fails when the environment or the API broke in MAX_BROKEN tasks or more.
report() {  # <run directory>
    "$PYTHON" - "$1" "$MAX_BROKEN" <<'PY'
import json, sys
from pathlib import Path
run, max_broken = Path(sys.argv[1]), int(sys.argv[2])
summary = json.loads((run / "summary.json").read_text())
cost = sum(json.loads(p.read_text())["cost_usd"] for p in run.glob("tasks/*/usage.json"))
print(f"   {summary['num_success']}/{summary['num_tasks']} tasks succeeded, {cost:.2f} USD")
broken = [t["task_id"] for t in summary["tasks"] if t["error_type"] in ("infrastructure", "evaluation")]
if broken:
    print(f"   WARNING: the environment or the API failed in: {', '.join(broken)}")
sys.exit(len(broken) >= max_broken)
PY
}

# Every variant once, then the second repetition and so on: a change on Google's side affects all alike.
run_test() {  # <variant>...
    trap 'echo; echo "Stopped. The same command skips the finished runs and starts the interrupted one again."; exit 130' INT
    require_commit
    if pgrep -f "run\.py .*--agent" > /dev/null; then
        echo "Another run.py is working: runs share the desktop and the database." >&2
        exit 1
    fi
    local repetition variant
    for repetition in $(seq "$REPETITIONS"); do
        for variant in "$@"; do
            run_once "$variant" "$repetition"
        done
    done
    echo "== $REPETITIONS of each variant done. For more, give a higher number, e.g. $0 $((REPETITIONS + 1))"
}
