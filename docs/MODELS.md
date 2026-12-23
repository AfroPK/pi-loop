# Model choice and benchmarks

All numbers were measured on an RX 6750 XT 12 GB (ROCm, llama.cpp b11869) in October 2026, mostly with 1–3 samples
per test. Treat them as directional.

## Current picks (since 2026-12-05)

| Role | Model | Quant / file | Context | Speed | Notes |
|---|---|---|---|---|---|
| Planner, reviewers | Qwen4 35B-A3B (MoE) | ISTA-DASLab GSQ-RCO IQ3_XXS (since 2026-12-08) + n-gram table via `--ple`, experts partly in RAM, MTP n3 | 96K q4_0 | 45-54 tok/s short, ~47 at 32K, 38 at 91K; prompts ~730 tok/s, ~825 at 36K, 557 at 91K | thinking high (medium caps it at ~4K thinking tokens per step) |
| Executor | Qwen4 35B-A3B, fresh session | the same server | 96K q4_0 | as above | thinking medium (~4K-token thinking budget per step) |
| Executor (alternative) | Inkling 2 Mini (MoE) | Q4_0 + DSpark drafter on RedStrata (WSL2) | 200K q8_0 | 44-46 tok/s short, 40 at 16K; prompts ~509 tok/s | thinking low; needs a model swap each way |

Why ISTA's file (2026-12-08): it needs ~14 GB on the GPU instead of ~19.5 GB, so ncmoe 27 instead of 29 and faster
writing; ISTA reports 100.2% of the BF16 model's five-benchmark average (at reasoning effort xhigh, two agent tests
run once). Measured with the desktop holding ~1.8 GB of VRAM, where Unsloth UD-IQ4_XS ran at 17-32 tok/s and ~175 tok/s
prompt reading; on a clean desktop IQ4_XS gave 32-37 tok/s and ~650-770. Both scored 8/8 on a small exact-answer check.
Context (2026-12-08): a sweep that kept llama-server under 10.5 GB of VRAM (so the PC stays usable) found 64K q8_0 at
ncmoe 26 the fastest (45-54 tok/s, kept as llama-swap id `qwen4-35b-iq3xxs-64k`). 96K q4_0 at ncmoe 27 writes just as
fast with 50% more context and is the default for every role; 128K q4_0 at ncmoe 30 was slower (39-45 tok/s) and was dropped. 256K q4_0 at ncmoe 34 also works (`qwen4-35b-iq3xxs-256k`) but takes
~15 minutes to read a full window. Details in docs/TUNING.md.

The llama-swap/Pi id is `qwen4-35b-iq3xxs-local` (renamed from `qwen4-35b-iq4xs-local`, which stays a llama-swap alias). The n-gram table is Unsloth's IQ4_NL shard 2 (ISTA's Q8_0/BF16 tables were not tested here). Previous file: Unsloth UD-IQ4_XS, ncmoe 29.

Qwen4 context (measured with IQ4_XS): 100K with a q4_1 KV cache measured the same speed; 100K q8 or 128K q4_1 fill the 12 GB card and prompt
reading drops to ~180 tok/s. The executor moved from Inkling to Qwen4 on 2026-12-05 because the swaps cost 35 s (to Inkling) + 68 s (back to
Qwen4, which reads its 20 GB of weights on every load) per slice, plus re-reading prompts after each swap. Qwen4 as
executor has not yet been through the executor benchmark below.

## Previous picks (2026-10 to 2026-12-05)

| Role | Model | Quant / file | Context | Decode | Why |
|---|---|---|---|---|---|
| Planner, reviewer | Swift 1.5 (post-train of Qwen3.8-27B) | ISTA GSQ-RCO IQ2_XS + MTP, 8.8 GB | 48K q4_0 | ~41 tok/s short, ~31 at 37K | Only all-VRAM model that reliably writes a plan instead of the code; real low/medium/xhigh thinking levels; fewest runaways on trap prompts |
| Executor | Ornith 1.5 9B (post-train of Qwen3.5-9B) | Q8_0 with built-in MTP head, 9.8 GB | 80K q8_0 | ~62 tok/s | Ran the planner's plans 2/2 in 51–60 s, vs 159 s for Swift |

## Planner candidates

Test: `pi-plan -p` in an empty folder with a small CLI + unittest task. The planner must write only `.pi-loop/PLAN.md`.

| Model | Result |
|---|---|
| Qwen3.8-27B ISTA IQ2_XS (dense) | `.pi-loop/PLAN.md` only, 0 loops. Medium planned as well as xhigh and ~30% faster |
| Swift 1.5 27B IQ2_XS (dense) | `.pi-loop/PLAN.md` only, 0 loops. Same quality as the ISTA 27B; on trap prompts 5/21 runaways vs 9/21, and ~half the tokens on ambiguous prompts |
| Ornith 1.5 9B Q8 | **Failed 2/2**: wrote the code itself; in one run a 202-call tool loop |
| Qwen3.6-35B-A3B (IQ3_XXS and AntiLoop) | **Failed**: ignored the `.pi-loop/PLAN.md`-only rule and looped. A later run on stricter prompts did plan, but both overthink 7–9x vs Swift on reasoning tasks, and they don't fit fully in 12 GB |

Swift's card claims "58.5% fewer thinking tokens". That wasn't reproduced at this quant: +28% on short tasks and
about equal on agent tasks. It was chosen for loop resistance, not speed.

## Executor benchmark

5 graded tasks × 2 runs each, thinking low, with planted traps: a wrong anchor, wrong test expectations, a missing
vendored library that must become a Blocker, and a do-not-touch file.

| Model | Passed | Median per run | Notes |
|---|---|---|---|
| Qwen3.6-35B-A3B IQ3_XXS (experts in RAM) | 10/10 | 120 s | Best overall, but not all-VRAM |
| Qwen3.6-35B-A3B Q4_K_M | 9/10 | 150 s | Renamed a function to match a wrong anchor |
| Swift 27B IQ2_XS | 9/10 | 218 s | Wrote the Blocker, but still applied the breaking import |
| **Ornith 9B Q8** | 9/10 | 145 s | One run did `find /` over the whole disk; `executor.md` now forbids it and bounds every command |
| Swift 27B IQ3_XXS | 10/10 | 602 s | Most careful, but only 22K context fits; spilled to RAM and crawled |

Swapping models between plan and exec costs ~35–40 s each way. For one small task that's about what Ornith saves. For
exec-heavy jobs (many steps, test loops) the split wins. If you mostly run tiny tasks, point `pi-exec` at the planner
model too, and there's no swap.

## Also tried, not used

- **Nemotron 3.5 Bolt 74B-A9B** (experts in RAM): 16/16 on the reasoning set, but ~20 tok/s and 2–3x the tokens of
  Swift. Also ran `find /` and hung for hours.
- **Kaggle 2x T4, Qwen3.8-27B Q6_K** over a Cloudflare tunnel: fast enough, but quick tunnels drop requests after 120 s
  without bytes (HTTP 524) while a long prompt is still being read. That kills agent sessions.
