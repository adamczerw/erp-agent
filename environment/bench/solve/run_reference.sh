#!/usr/bin/env bash
# For each task: reset to baseline -> reference solution (solve.php) -> snapshot diff -> SQL checks.
# Ends with a reset, so the database is back at baseline. Snapshots go to bench/results/ref-<task>/.
#
#   ./run_reference.sh            # all tasks in checks.tsv
#   ./run_reference.sh E1 H2      # selected tasks
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BENCH="$HERE/.."
source "$BENCH/config.sh"

tasks=("$@")
[[ ${#tasks[@]} -gt 0 ]] || mapfile -t tasks < <(cut -f1 "$HERE/checks.tsv" | uniq)

docker cp "$HERE/solve.php" "$WEB_CONTAINER:/tmp/solve.php"
for task in "${tasks[@]}"; do
    echo "=================== $task"
    "$BENCH/reset.sh" > /dev/null
    docker exec -u www-data -w /var/www/html "$WEB_CONTAINER" php /tmp/solve.php "$task"
    "$BENCH/snapshot.sh" "ref-$task" | sed -n '/^## Table/,$p'
    echo "## Checks"
    while IFS=$'\t' read -r t name sql expected; do
        [[ $t == "$task" ]] || continue
        got=$(docker exec "$DB_CONTAINER" mariadb -u"$DB_ROOT_USER" -p"$DB_ROOT_PASS" -N -B "$DB_NAME" -e "$sql" 2>&1)
        [[ $got == "$expected" ]] && status=PASS || status=FAIL
        printf '  %-4s %-22s got=%-6s expected=%s\n' "$status" "$name" "$got" "$expected"
    done < "$HERE/checks.tsv"
done
echo "=================== reset to baseline"
"$BENCH/reset.sh" > /dev/null
echo "done"
