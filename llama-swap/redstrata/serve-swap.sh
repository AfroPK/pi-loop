#!/bin/bash
# llama-swap entry inkling2-mini-redstrata: RedStrata strata-poly + DSpark on the port llama-swap gives ($1).
# Run with bash -l so the RDNA2 WSL ROCm fix in /etc/profile.d is on LD_LIBRARY_PATH (docs/HARDWARE.md).
cd "$HOME/RedStrata" && . .venv/bin/activate
exec python -m serve.server --engine strata --config strata-inkling-2-mini-dspark.json --host 127.0.0.1 --port "${1:?port}" >> server-swap.log 2>&1
