# Sourced by the test scripts: the variants and how one is run.
# A run is one variant on all tasks, saved in data/runs/final/<variant>/<repetition>/.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

REPETITIONS=3
PYTHON=../.venv/bin/python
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
        no-dolibarr-prompt)  ARGS=(--model gemini-4-hydrogen     --thinking-level medium "${FULL_HISTORY[@]}" --no-dolibarr-prompt) ;;
        *) echo "unknown variant: $1" >&2; exit 1 ;;
    esac
}

run_once() {  # <variant> <repetition>
    local name="final/$1/$2" dir="data/runs/final/$1/$2"
    if [[ -f $dir/summary.json ]]; then
        echo "== $name: already done, skipped"
        return
    fi
    if [[ -d $dir ]]; then  # no summary: the run was interrupted
        mv "$dir" "$dir.interrupted-$(date +%Y%m%d_%H%M%S)"
        echo "== $name: interrupted earlier, kept under a new name and started again"
    fi
    variant_args "$1"
    mkdir -p "data/runs/final/$1"
    echo "== $name: started $(date +%H:%M)"
    if ! "$PYTHON" run.py --agent erp --all --name "$name" "${ARGS[@]}" > "$dir.log" 2>&1; then
        echo "== $name: FAILED, see $dir.log" >&2
        tail -5 "$dir.log" >&2
        exit 1
    fi
    "$PYTHON" - "$dir" <<'PY'
import json, sys
from pathlib import Path
run = Path(sys.argv[1])
summary = json.loads((run / "summary.json").read_text())
cost = sum(json.loads(p.read_text())["cost_usd"] for p in run.glob("tasks/*/usage.json"))
print(f"   {summary['num_success']}/{summary['num_tasks']} tasks succeeded, {cost:.2f} USD")
broken = [t["task_id"] for t in summary["tasks"] if t["error_type"] in ("infrastructure", "evaluation")]
if broken:
    print(f"   WARNING: repeat these, the environment or the API failed: {', '.join(broken)}")
PY
}

# Every variant once, then the second and third repetition: a change on Google's side affects all alike.
run_test() {  # <variant>...
    if [[ -n $(git status --porcelain) ]]; then
        echo "Commit first: the saved commit must be the exact code." >&2
        exit 1
    fi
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
}
