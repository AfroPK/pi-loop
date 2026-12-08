# pi-loop --tui

A full-screen view of a pi-loop run: `pi-loop --tui "task"` (same arguments as plain `pi-loop`). On Windows it
needs `pip install windows-curses`; on Linux and macOS it uses Python's built-in `curses`. No other packages.

```
 pi-loop   ● running   slice 2    ✓ plan  ›  ✓ review  ›  ● exec  ›  ○ code review          0:14:02
 model qwen4-35b-iq3xxs-local   speed 34.2 tok/s · 384 tok
──────────────────────────────────────────────────────────────┬──────────────────────────────────
 ── slice 2 · exec ─────────────────────────────────── 9m51s │ PLAN
  0:16 exec    💭 reasoning about tile snapping                │ Snap tiles to the board grid
  0:17 exec    edit src/board.lua                              │ ██████████░░░░░░░░░░  3/6
  0:17 exec      ✓ 12 lines changed                            │ ✓ grid constants
  0:18 exec    bash love . --test                              │ ○ snap on release
  0:18 exec      ✗ exit 1: board_spec.lua:42                   │
                                                               │ REVIEWS
                                                               │ ✓ plan review   no corrections
──────────────────────────────────────────────────────────────┴──────────────────────────────────
 ? help   q quit   t thinking short   / search   s panel   ↑↓ scroll                      ● live
```

- **Header**: run status, slice, the slice's four steps (✓ done, ● now, ○ to do), elapsed time.
- **Stats**: the model the agent calls (and what llama-swap has loaded, if different), live tok/s or what the
  model is doing (reading the prompt, running a tool), VRAM on Linux amdgpu, and the plan progress and blocker
  when the side panel is hidden.
- **Feed**: thinking 💭, replies │, tool calls, results ✓ / ✗, rates ⚡, one divider per stage.
- **Side panel** (from `PLAN.md`, `PLAN.review.md`, `PLAN.next.md`, `PLAN.done-*.md`): plan title and checklist
  with a progress bar, blocker, review verdicts, queued slices, stage times. Shown from 96 columns; `s` toggles it.

## Keys

| Key | Does |
|---|---|
| ↑ ↓ / k j | scroll one line (scrolling up pauses the feed; it shows how many new lines arrived) |
| PgUp PgDn / space | one page |
| Home g | oldest line |
| End G f | newest line, follow live output again |
| / | search the feed (Enter applies, Esc cancels); jumps to the newest match |
| n N | older / newer match |
| Esc | clear the search |
| t | thinking: full → short (one line per block) → off |
| s | show / hide the side panel |
| mouse wheel | scroll (where the terminal sends wheel events) |
| ? | key help |
| q | stop the loop (asks first while it runs). Plain `pi-loop` in the same folder resumes it. |

Ctrl-C stops the loop without asking. Either way the terminal is restored and the last three lines are printed.

## Terminal

- Minimum 60×16; smaller windows show a message instead of a broken layout.
- Colour only when the terminal supports it. `NO_COLOR=1` or `TERM=dumb` gives bold/dim/reverse only. Every state
  also has a symbol or word, so nothing depends on colour.
- Widths are measured in terminal cells (CJK, emoji, skin tones and ZWJ sequences count as 2). Some Windows console
  fonts draw 💭 as a box; Windows Terminal draws it properly.

## Code and tests

`linux/pi-loop-tui` is a thin entry point; the code is in `linux/pitui/`:

| File | What |
|---|---|
| `model.py` | run state parsed from pi-loop's output (stages, live rate, model) and the PLAN.* files; no curses |
| `text.py` | display-width helpers: `width`, `clip`, `pad`, `wrap` |
| `view.py` | `render(...)` → a canvas of text with roles; a pure function, so every frame can be checked as text |
| `keys.py` | key → change of view state |
| `app.py` | the child process and reader thread, theme (role → curses attribute), main loop |

```
cd linux
python3 -m unittest discover -s pitui/tests                       # headless tests
python3 pi-loop-tui --dump 120x36 --cmd "cat some-feed.txt"       # print one frame, no terminal needed
python3 pi-loop-tui --cmd "bash my-fake-feed.sh"                   # live, with any command's output
```

On Windows, run the last two through `python windows\pi-loop-tui-win.py ...` (it starts `--cmd` with Git Bash).
