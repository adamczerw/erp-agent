#!/usr/bin/env bash
# With and without the prompt section about Dolibarr. Skips the baseline runs already done.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
run_test hydrogen-medium no-dolibarr-prompt
