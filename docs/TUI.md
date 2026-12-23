# pi-loop --tui

A full-screen view of a pi-loop run: `pi-loop --tui "task"` (same arguments as plain `pi-loop`). On Windows it
needs `pip install windows-curses`; on Linux and macOS it uses Python's built-in `curses`. No other packages.

```
 ◆ pi-loop  ● running   slice 2   ✓ plan › ✓ review › ● exec › ○ code review             stage 0m46s · 0:02:53
 qwen4-35b-iq3xxs-local · 104.2 tok/s · 384 tok · VRAM 10.5 GB · CTX 24.1K/128K (18%) · KV 94%
────────────────────────────────────────────────────────────────────────────┬──────────────────────────────────
 ── slice 2 · exec ────────────────────────────────────────────────── 2m05s │ PLAN  5/10 · 50%
  0:12 exec  · Implementing Pick 2/3 stack reflection                       │ Slice 2: Action Cards & Pick Wars
  0:13       + write  src/core/actions.ts                                   │ ██████████████░░░░░░░░░░░░░░
  0:14       ▸ bash  npx vitest run                                         │ ○ Add War Spoils scoring trace
  0:15         ✗ 0.9s  FAIL tests/actions.test.ts:42                        │ ○ Add CALL CHECK UP! x2 hook
  0:18       ± edit  src/core/actions.ts                                    │   +3 more open · +5 done
  0:19       ▸ bash  npx vitest run                                         │
  0:20         ✓ 0.8s  PASS 31 FAIL 0                                       │ REVIEWS
  0:21       ◉ look  index.html check card fan alignment                    │ ! plan   corrections added
  0:23         ✓ 2.3s  Measured: ok (0 overflow)                            │ ✓ code   PASS
  0:24       ⚡ 106.7 tok/s · 2,180 tok · 0.9s pp · 24.1K ctx · 94% kv      │
                                                                            │ QUEUE  3 left · 1 done
                                                                            │ 1. Talisman 5-slot Passive Engine
                                                                            │ 2. Canvas Card Table + Springs
                                                                            │
                                                                            │ STAGES
                                                                            │  2 plan             0m18s  ✓
                                                                            │  2 review plan      0m09s  ✓
                                                                            │  2 exec             0m46s  ●
────────────────────────────────────────────────────────────────────────────┴──────────────────────────────────
 ? help   q quit   t think:short   / search   s panel   ↑↓ scroll                                       ● live
```

- **Header**: run status, slice, the slice's four steps (`✓` done, `●` now, `○` to do), current stage elapsed time and total run elapsed time.
- **Telemetry strip**: model name (local provider prefixes stripped), live tok/s or active tool (`running bash…`, `running look…`, `reading prompt…`), live Dedicated VRAM on both **Windows** (native Win32 PDH via `ctypes`, ~0.01 ms/poll) and **Linux** (`amdgpu` sysfs), live **context fill** (`CTX 24.1K/128K (18%)`, yellow ≥65%, red ≥85%), **KV cache hit %** (`KV 94%`), plus compact plan progress and blocker when the side panel is hidden.
- **Feed**: uniform 1-cell BMP glyphs (`·` thinking, `│` reply, `▸` bash, `◇` read, `+` write, `±` edit, `»` grep, `◉` look, `↗` web, `◈` mcp/codegraph, `✓` / `✗` results, `⚡` turn speed + context + KV%), short stage tags (`plan`, `rev`, `exec`, `c-rev`) deduplicated across consecutive lines, and one divider per stage.
- **Side panel** (from `.pi-loop/PLAN.md`, `.pi-loop/PLAN.review.md`, `.pi-loop/PLAN.next.md`, `.pi-loop/PLAN.done-*.md`): budgeted height so long checklists never push `REVIEWS`, `QUEUE`, and `STAGES` off-screen (shows open items first + summary of remaining items). Shown from 96 columns; `s` toggles it.
- **Responsive & flicker-free**: side polling (`.pi-loop/PLAN.*`, `llama-swap`, VRAM) runs on a background thread so scrolling/keys never stall on HTTP timeouts, and frames only redraw when changed.

## Keys

| Key | Does |
|---|---|
| ↑ ↓ / k j | scroll one line (scrolling up pauses the feed; shows how many new lines arrived) |
| PgUp PgDn / space | one page |
| Home g | oldest line |
| End G f | newest line, follow live output again |
| / | search the feed (Enter applies, Esc cancels); jumps to the newest match |
| n N | older / newer match |
| Esc | clear the search |
| t | thinking: full → short (one line per block) → off |
| s | show / hide the side panel |
| mouse wheel | scroll 3 lines (works alongside ↑ ↓) |
| mouse drag | highlight & auto-copy text (pane-aware: feed or side panel); `c` / right-click re-copies, `Esc` or click clears |
| ? | key help |
| q | stop the loop (asks first while it runs). Plain `pi-loop` in the same folder resumes it. |

Ctrl-C stops the loop without asking. Either way the terminal is restored and the last three lines are printed.

## Terminal

- Minimum 60×16; smaller windows show a message instead of a broken layout.
- Clean 3-tone palette only when the terminal supports colour. `NO_COLOR=1` or `TERM=dumb` gives bold/dim/reverse only. Every state also has a symbol or word, so nothing depends on colour.
- All feed glyphs are 1-cell BMP characters so alignment stays exact on Windows PDCurses, Windows Terminal, and Linux/macOS terminals (CJK/emoji width math is still handled by `pitui/text.py`).

## Code and tests

`linux/pi-loop-tui` is a thin entry point; the code is in `linux/pitui/`:

| File | What |
|---|---|
| `model.py` | run state parsed from pi-loop's output (stages, live rate/tool, CTX/KV%, model), `.pi-loop/PLAN.*` files, and Windows PDH / Linux sysfs VRAM; no curses |
| `text.py` | display-width helpers: `width`, `clip`, `pad`, `wrap` |
| `view.py` | `render(...)` → a canvas of text with roles; a pure function, so every frame can be checked as text |
| `keys.py` | key → change of view state |
| `app.py` | child process, reader thread, background side poller, theme (role → curses attribute), dirty-checked draw loop |

```
cd linux
python3 -m unittest discover -s pitui/tests                       # headless tests (23 tests)
python3 pi-loop-tui --dump 120x36 --cmd "cat some-feed.txt"       # print one frame, no terminal needed
python3 pi-loop-tui --cmd "bash my-fake-feed.sh"                  # live, with any command's output
```

On Windows, you can also run `pi-loop --tui --dump 120x36 --cmd "..."` directly through `pi-loop.cmd`.
