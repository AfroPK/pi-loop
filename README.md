<p align="center">
  <img src=".github/assets/header.png" alt="pi-loop: local plan · review · exec" width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/%7B%20local%20ai%20%7D-D6246E?style=for-the-badge&labelColor=0B0608" alt="{ local ai }">
  <img src="https://img.shields.io/badge/llama.cpp-0B0608?style=for-the-badge&labelColor=0B0608" alt="llama.cpp">
  <img src="https://img.shields.io/badge/llama--swap-0B0608?style=for-the-badge&labelColor=0B0608" alt="llama-swap">
  <img src="https://img.shields.io/badge/status-working-D6246E?style=for-the-badge&labelColor=0B0608" alt="status: working">
</p>

<p><img src=".github/assets/section-about.png" alt="01 About" width="100%"></p>

**`{ pi-loop }`**: a plan → review → exec → code-review loop that runs entirely on local inference, on one 12 GB GPU.

No cloud API, no keys. Qwen4 35B-A3B does every role: it writes a verified plan, then fresh Qwen4 sessions review it, execute it slice by slice, and review the code. It is a mixture-of-experts model with its experts partly in system RAM. Because one model does all four roles, the loop never waits for llama-swap to swap models.

> [!NOTE]
> Needs a local OpenAI-compatible server behind `llama-swap` — either [RustingStrata](https://github.com/AfroPK/rdna2-qwen4) (Vulkan, 128K ctx, ~92–113 tok/s on a 12 GB RX 6750 XT) or a GPU `llama.cpp` `llama-server` build (b13002+ for Qwen4) — plus ~32 GB of system RAM. Works with `pi` or `pi-bolt` (`PI_BIN=pi-bolt`). NVIDIA 12 GB should work with a CUDA build as well.

<p><img src=".github/assets/section-how-it-works.png" alt="02 How it works" width="100%"></p>

```
 pi-loop --tui "task"
   │
   ├─ pi-plan         Qwen4 35B-A3B (IQ3_XXS + MTP, 128K ctx)  thinking xhigh → .pi-loop/PLAN.md, .pi-loop/PLAN.files/, .pi-loop/PLAN.notes.md
   ├─ pi-review       Qwen4 35B-A3B, fresh session             thinking xhigh → checks .pi-loop/PLAN.slice.md / .pi-loop/PLAN.task.md, appends ### REVIEW CORRECTIONS
   ├─ pi-exec         Qwen4 35B-A3B, fresh session             thinking high  → edits code, ticks boxes in .pi-loop/PLAN.md, runs Verify
   ├─ pi-code-review  Qwen4 35B-A3B, fresh session             thinking xhigh → .pi-loop/PLAN.review.md; proven bugs become a fix slice atop .pi-loop/PLAN.next.md
   └─ --post-slice    (optional hook)                                         → auto-log telemetry, git commit, tag & push per slice
                 ▲ one model for every role, so llama-swap never swaps mid-loop
```

The default model is ISTA-DASLab's GSQ-RCO IQ3_XXS of Qwen4 (with its `ngram-BF16` PLE table; ISTA reports 100.2% of the full model's benchmark average). On my 12 GB RX 6750 XT with RustingStrata Vulkan at 128K q4 KV it writes ~92–113 tok/s and reads prompts at ~1,000 tok/s (on llama.cpp ROCm b13019 with `draft-mtp` it runs 39–47 tok/s). Keeping every role on Qwen4 avoids swapping models mid-loop; Inkling 2 Mini is still supported as an alternative executor via `~/.config/pi-local/env`. The prompts enforce small slices, code written once into `.pi-loop/PLAN.files/`, a scratch rehearsal in `.pi-loop/PLAN.rehearsal/` (excluding `node_modules`/`.codegraph`/`dist` and linking `node_modules` instead of copying it), and a mandatory `--selftest` log proof. `pi-review` checks Slice 2+ against `.pi-loop/PLAN.slice.md` (the popped slice, not the whole original spec), and `pi-code-review` diffs against `.pi-loop/PLAN.base/` so every finding is backed by a real proof script. All tracking files live in one hidden `.pi-loop/` folder in the project, so the project root stays clean; legacy root-level `PLAN.*` files are moved there automatically on the first run, and `.pi-loop/` is added to `.git/info/exclude` when the repo does not ignore it yet.

<p><img src=".github/assets/section-quick-start.png" alt="03 Quick start" width="100%"></p>

**Needs:** Node.js 22+ · Git for Windows · a GPU llama.cpp build (b13002+) · llama-swap · the Qwen4 GGUF · ~32 GB RAM

```bash
npm i -g @earendil-works/pi-coding-agent
# llama-swap: unzip to C:\llama-swap
```

1. Download the model: `ISTA-DASLab/Qwen4-35B-A3B-GSQ-RCO-GGUF` file `Qwen4-35B-A3B-GSQ-RCO-IQ3_XXS-00001-of-00002.gguf` (15.5 GB), plus an n-gram table for `--ple`: `unsloth/Qwen4-35B-A3B-GGUF` file `Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf` (11.5 GB, what was measured here) or ISTA's `ngram/` Q8_0 (21.8 GB) and change the path. Optional alternative executor: inside WSL, Inkling 2 Mini `Q4_0` plus its DSpark drafter for RedStrata (see `llama-swap/redstrata/`). `HF_XET_HIGH_PERFORMANCE=1 hf download ...` is much faster than plain downloads.
2. Copy `llama-swap/config.yaml` and `start-llama-swap.bat` to `C:\llama-swap`, set the `server` and `models` macros to yours (and the WSL distro/user, and copy `llama-swap/redstrata/*` into `~/RedStrata` in WSL, only for Inkling).
3. Merge `pi-config/models.json` into `%USERPROFILE%\.pi\agent\models.json` and the relevant keys of `settings.example.json` into `settings.json`. Set `"shellPath"` to Git's `bash.exe`. `pi --list-models` must show `qwen4-35b-iq3xxs-local` and `inkling2-mini-redstrata`.
4. Copy `launchers/` and `prompts/` into one folder on your PATH, rename `environment.example.md` to `environment.md` and edit it for your PC.
5. Recommended: install `pi-loop-police@1.14.1` and apply `patches/pi-loop-police-1.14.1-recovery.patch`.
6. In a project folder: `pi-pe "Add a --json flag to report.py that prints the summary as JSON, with a unittest"`.

Or run the steps yourself so you can read the plan first: `pi-plan "task"` → `pi-review` → `pi-exec` → `pi-code-review` → `pi-stop`.

<p><img src=".github/assets/section-dependencies.png" alt="04 Dependencies" width="100%"></p>

| Needed for | Linux | Windows 10/11 |
|---|---|---|
| Pi | Node.js 22+, `pi` (or `pi-bolt`) on PATH | the same (`pi` in `%APPDATA%\npm`, or `PI_BIN=pi-bolt`) |
| Models | RustingStrata Vulkan or GPU `llama-server`, llama-swap, Qwen4 GGUF + n-gram table | the same; llama-swap in `C:\llama-swap` |
| Shell for agents | bash 4+ with coreutils and `curl` | Git for Windows (Git Bash), set Pi's `shellPath` |
| Feed and checks | Python 3 (stdlib) as `python3` | Python 3 as `python`; `windows\bin\python3` maps it |
| `--tui` (optional, [TUI](docs/TUI.md)) | built-in `curses` + `/sys/class/drm` VRAM | `pip install windows-curses` + native PDH VRAM |
| Discord Rich Presence (optional) | stdlib Python UNIX socket (`PI_DISCORD_RPC=0` disables) | stdlib Python named pipe (`PI_DISCORD_RPC=0` disables) |
| `--tmux` (optional) | `tmux` | not available |
| Web / vision (optional) | `web_search`, `web_fetch`, `look` (or Firecrawl MCP) | the same |

`linux/` has the bash launchers, a Linux llama-swap config (same flags, not re-measured on Linux) and a systemd user unit. Every role's model can be changed per machine in `~/.config/pi-local/env` without touching the scripts.

<p><img src=".github/assets/section-repo-layout.png" alt="05 Repo layout" width="100%"></p>

| Path | What |
|---|---|
| `linux/` | bash launchers, `pi-feed.py`, `pi-discord-rpc.py` (Discord Rich Presence), `pi-loop-tui` + `pitui/` (full-screen view, with tests), Linux environment example, llama-swap config + systemd unit |
| `windows/` | `pi-loop.cmd` (runs the bash scripts under Git Bash), `bin/` shims, Windows TUI |
| `launchers/` | Windows `pi-plan`, `pi-review`, `pi-exec`, `pi-pe`, `pi-stop`, `ensure-server.ps1` |
| `prompts/` | planner, reviewer, executor and code-reviewer role rules, plus `environment.example.md` |
| `llama-swap/` | `config.yaml` with both models' tuned flags; `redstrata/` serve/stop scripts and engine config for Inkling |
| `pi-config/` | Pi provider/model definitions and compaction settings |
| `patches/` | fix for pi-loop-police's loop recovery silently ending the session |
| `docs/` | [WORKFLOW](docs/WORKFLOW.md) · [MODELS](docs/MODELS.md) · [TUNING](docs/TUNING.md) · [HARDWARE](docs/HARDWARE.md) · [TROUBLESHOOTING](docs/TROUBLESHOOTING.md) · [TUI](docs/TUI.md) |

<p><img src=".github/assets/section-notes.png" alt="06 Notes" width="100%"></p>

- llama-swap holds one model at a time for everyone using it — don't run two jobs at once.
- Model IDs live in three places and must match: the launchers, llama-swap's `config.yaml`, and Pi's `models.json`.
- A plain `pi-loop` resumes wherever the files on disk say, after a stop or Ctrl-C. Pass `--post-slice "<cmd>"` (or set `PI_POST_SLICE_HOOK`) to run a devlog/commit/tag hook automatically after each slice's code review. `--tmux` doesn't work on Windows.
- 2026-12-22: upgraded `pi-loop` for 128K Qwen4 + Vite/TS/Rust projects (`pi-bolt` backend support, `bash-guard` auto-allow in headless runs, `.pi-loop/PLAN.slice.md` per-slice plan reviews, `node_modules`/`.codegraph`/`dist` snapshot excludes, `--post-slice` hook, automatic Discord Rich Presence with or without `--tui`, and an async zero-flicker TUI with live Windows VRAM and CTX/KV% telemetry).
- First run (previous Swift + Ornith pair) on a two-slice todo CLI: 8/8 tests, every command and error path correct. The first code review found a real pass-counter bug and missed a ko-rule bug, with no false findings.
- MIT for the scripts and prompts. The models have their own licences.

<p align="center">
  <img src=".github/assets/footer.png" alt="play games · make games" width="100%">
</p>
