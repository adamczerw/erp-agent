#!/usr/bin/env bash
# Models, all with medium thinking. Skips the hydrogen runs already done by 1_thinking.sh.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
run_test flash-lite-medium hydrogen-medium carbon-medium
