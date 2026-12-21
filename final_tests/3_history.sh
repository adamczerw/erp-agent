#!/usr/bin/env bash
# Full history and the actions only (no observation or reasoning). Skips the baseline runs already done.
# The no-history variant (no history at all) was run once as the lower bound and is not repeated.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
run_test hydrogen-medium actions-only
