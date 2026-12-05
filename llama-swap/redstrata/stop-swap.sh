#!/bin/bash
# cmdStop for llama-swap: stop the RedStrata server and its strata-poly engine inside WSL.
pkill -f "serve.server --engine strata --config strata-inkling-2-mini-dspark.json"
for i in 1 2 3 4 5 6 7 8 9 10; do pgrep -f build-inkling/strata-poly >/dev/null || exit 0; sleep 1; done
pkill -9 -f build-inkling/strata-poly; exit 0
