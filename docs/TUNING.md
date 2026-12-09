# Tuning for 12 GB of VRAM

> Numbers below for Swift 27B and Ornith 9B are from the previous all-VRAM pair. The current setup's flags and numbers (Qwen4 with experts in RAM for every role; optional Inkling executor on RedStrata) are in `llama-swap/config.yaml` and docs/MODELS.md.

## Rule: no spill

With `--fit off --gpu-layers 99`, llama.cpp puts everything on the GPU. If the KV cache plus compute buffers don't fit,
Windows quietly pages into shared (system) memory, and decoding drops from ~40 tok/s to 1–9 tok/s. The model still
"works", just very slowly.

How to find your real limit:
1. Pick a context size and cache type and start the server.
2. Fill the context to ~85–90% (e.g. send a long file) and measure decode speed at that depth.
3. Watch Task Manager → GPU → **Shared GPU memory**. If it grows ~1 GB over its idle value, you spilled.
4. Near the edge, the same config can spill on one run and not on the next. Leave ~0.3 GB headroom.

Measured limits (desktop using ~0.6–1 GB of VRAM):

| Model | KV q8_0 | KV q4_0 |
|---|---|---|
| Swift / Qwen3.8 27B IQ2_XS (8.8 GB) | 40K | 64K (48K when the desktop held 1.4 GB) |
| Swift 27B IQ3_XXS (10.4 GB) | 16K | 22K |
| Ornith 9B Q8_0 (9.8 GB) | 80K (11.78 GB at 68K deep) | 96K |

On Linux (Lubuntu, desktop ~0.3 GB of VRAM; ROCm fails the allocation instead of spilling, so "fits" = loads and a
~90% fill shows no GTT growth in `/sys/class/drm/card*/device/mem_info_gtt_used`):

| Model | KV q8_0 | KV q4_0 |
|---|---|---|
| Swift 27B IQ2_XS | | 64K (11.0 GB at 52K deep) |
| Ornith 9B Q8_0 | 96K loads (12.0 GB, very tight) | 160K loads (12.2 GB, very tight) |
| Ornith 9B Q6_K (7.0 GB) | **160K** (11.6 GB at 138K deep, 23.9 tok/s) | **256K** (12.1 GB at 236K deep, 16.2 tok/s) |

Always use `--parallel 1`: llama-server's default 4 slots each get MTP draft and compute buffers.

## The desktop's share of VRAM

`dwm.exe` (the Windows compositor) holds VRAM for **every display Windows thinks is attached**, including virtual
ones. On the test PC, a Parsec virtual display at 4K pushed dwm to ~1.5 GB, and 64K of context on the 27B spilled.
After disabling the "Parsec Virtual Display Adapter" devices in Device Manager and rebooting, dwm used 0.64 GB.
dwm keeps its memory until you sign out or reboot.

Check per-process VRAM in PowerShell:

```powershell
(Get-Counter '\GPU Process Memory(*)\Dedicated Usage').CounterSamples | ? CookedValue -gt 50MB |
  % { '{0,-16} {1,6:N0} MB' -f (Get-Process -Id ($_.InstanceName -split '_')[1]).ProcessName, ($_.CookedValue/1MB) }
```

## Speed flags that mattered

- `--spec-type draft-mtp --spec-draft-n-max 2`: +40–60% decode on both models. n-max 3 was no faster. On the 27B,
  adding ngram lookup made it slower.
- ROCm vs Vulkan on gfx1031: prompt reading 157–162 vs 106–123 tok/s, decode 35–39 vs 22–24 tok/s.
- On the 27B, `-ub 1024` hurt prompt speed. Leave the defaults.
- `--chat-template-kwargs "{\"reasoning_effort\":\"medium\"}"` on the 27B. Its template defaults to xhigh for any
  client that sends no level. Pi sends its own level per request, which overrides this.

## Qwen4 35B-A3B under a 10.5 GB cap (2026-12-08)

Goal: the fastest setup and the most context while llama-server itself uses at most 10.5 GB, so other apps keep room.
Measured on an RX 6750 XT + Ryzen 7 5700X with the desktop and apps holding ~1.5-1.8 GB, ~35 runs, reading llama-server's
own dedicated VRAM from Windows' "GPU Process Memory" counter.

- **The real ceiling was ~9.9-10.2 GB.** Past that, allocations spill to shared memory and prompt reading collapses to
  ~180 tok/s. This is the same "no spill" rule as above, measured per process.
- **Fastest: 64K q8_0, ncmoe 26, 1 GB expert cache, MTP n3** = 45-54 tok/s writing, ~650 tok/s prompt reading, peak 9.87 GB.
  Nothing beat it: a 1.5 GB cache spills; 500 MB = 34-40 tok/s; no cache = 25-30; MTP n4 = 34-44 (n3 is +4-5 over n2 on this
  model); 7 threads and `-ub 1024` = same writing, `-ub 1024` reads ~580.
- **More context needs more experts on the CPU and q4_0 KV.** At ncmoe 26, 96K q8, 128K q8 and 128K q4_1 all spill.
  q4_1 has no flash-attention vector kernel in this llama.cpp build: it converts K/V to f16 on the fly, and 256K q4_1
  crashed with a ROCm launch failure. Use q4_0.

| Context, KV | ncmoe | Writing (tok/s) | Prompt reading at 4K | Deep check | Peak VRAM |
|---|---|---|---|---|---|
| 64K q8_0 | 26 | 45-54 | ~650 | 32K needle, 770 tok/s | 9.87 GB |
| 96K q8_0 | 28 | 38-44 | ~525 | 32K needle | 9.96 GB |
| **96K q4_0 (default)** | 27 | 45-54 | ~730 | 91K needle: read at 557 tok/s, writes 38 | 10.8 GB* |
| 128K q4_0 | 30 | 37-43 | ~680 | 119K needle: read at 444 tok/s, writes 29 | 9.90 GB |
| 192K q4_0 | 31 | 36-41 | ~645 | 32K needle | 10.11 GB |
| 256K q4_0 | 34 | 33-37 | ~610 | 241K needle: read at 259 tok/s (15.5 min), writes 12 | 10.15 GB |

256K q4_0 at ncmoe 32 still spilled. All needles passed. 96K q4_0 at ncmoe 26 writes the same but reads only ~556 tok/s;
ncmoe 28 writes 39-45. *96K was measured later with other apps holding less VRAM: llama-server then grows to ~10.8 GB in
every setting (64K q8 and 128K q4_0 too, re-measured the same day), so peaks are only comparable within one session.
96K q4_0's KV cache is smaller than 64K q8_0's, so it fits wherever 64K q8_0 fits.

## Pi settings that matter

- **Thinking levels.** Pi's `qwen` thinking format sends a top-level `enable_thinking` that llama-server ignores, so
  "off" still thinks. Use `thinkingFormat: "chat-template"` with `chatTemplateKwargs`, as in `pi-config/models.json`.
  Only the Qwen3.8-27B template has real effort levels. Ornith is on/off plus a token budget (`thinkingBudgets`).
- **`$var` is mandatory.** Every object value in `chatTemplateKwargs` needs a `$var`. Without it, Pi rejects the whole
  models.json and every local model disappears. Run `pi --list-models` after each edit.
- **Compaction for 48K.** Reserve 10240 and keep-recent 10000 start compaction at ~39K. Exec sessions start at 8–12K,
  and the largest single reply seen was ~6K tokens.
