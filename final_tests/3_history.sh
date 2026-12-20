#!/usr/bin/env bash
# Full history and no history at all. Skips the baseline runs already done.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
run_test hydrogen-medium no-history
