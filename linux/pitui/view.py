"""Layout and rendering: a pure function of (run, plan, side info, ui state, size, now) -> Canvas.

The canvas holds text with *roles* (base, muted, accent, success, warn, error, strong, ...); the app maps roles
to curses attributes (or to bold/dim only under NO_COLOR). Nothing here touches the terminal, so every frame
can be rendered and checked as plain text in tests."""
import re
from dataclasses import dataclass, field
from functools import lru_cache

from . import model
from .text import clip, pad, width, wrap

MIN_W, MIN_H = 60, 16
SIDE_MIN_W = 96            # below this the side panel collapses into the stats row
ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
THINK = ["full", "short", "off"]
LABEL_W = 7                # width of the agent label column in the feed


@dataclass
class UI:
    """Transient view state (not the run itself)."""
    think: int = 1                  # index into THINK
    scroll: int = 0                 # rows up from the bottom
    follow: bool = True
    side: bool = None               # None = automatic by width
    help: bool = False
    quitting: bool = False
    searching: bool = False         # typing a query in the footer
    query: str = ""                 # active search
    draft: str = ""                 # query being typed
    match: int = -1                 # index of the current match (in matches order)
    unseen: int = 0                 # feed rows that arrived while paused
    jump_newest: bool = False       # a search was just applied: show its newest match
    last_side_auto: bool = True     # whether the side panel shows at the current width
    last_rows: int = 0
    feed_h: int = 0
    matches: list = field(default_factory=list)   # filled by render: row index of each match line start


# ---------------------------------------------------------------- canvas
class Canvas:
    def __init__(self, h, w):
        self.h, self.w = h, w
        self.ops = []                                 # (y, x, text, role) in draw order
        self.cells = [[" "] * w for _ in range(h)]
        self.roles = [["base"] * w for _ in range(h)]

    def put(self, y, x, text, role="base", maxw=None):
        """Draw text at (y, x), clipped to maxw cells and to the canvas. Returns the x after the text."""
        if y < 0 or y >= self.h or x >= self.w:
            return x
        room = self.w - x if maxw is None else min(maxw, self.w - x)
        text = clip(text, room)
        if not text:
            return x
        self.ops.append((y, x, text, role))
        from .text import clusters
        cx = x
        for t, cw in clusters(text):
            if cw == 0:
                continue
            if cx + cw > self.w:
                break
            if cx > 0 and self.cells[y][cx] is None:          # overwriting the right half of a wide char
                self.cells[y][cx - 1] = " "
            self.cells[y][cx] = t
            self.roles[y][cx] = role
            if cw == 2:
                self.cells[y][cx + 1] = None
                self.roles[y][cx + 1] = role
            elif cx + 1 < self.w and self.cells[y][cx + 1] is None:
                self.cells[y][cx + 1] = " "
            cx += cw
        return cx

    def segs(self, y, x, segs, maxw=None):
        """Draw [(text, role), ...] left to right."""
        end = self.w if maxw is None else min(self.w, x + maxw)
        for text, role in segs:
            if x >= end:
                break
            x = self.put(y, x, text, role, end - x)
        return x

    def fill(self, y, x, w, role="base", ch=" "):
        self.put(y, x, ch * max(0, w), role, w)

    def lines(self):
        """Plain-text frame (for tests and --dump)."""
        return ["".join(c for c in row if c is not None) for row in self.cells]


# ---------------------------------------------------------------- pieces
def seg_width(segs):
    return sum(width(t) for t, _ in segs)


def header(run, ui, now, w):
    status = run.status
    mark = {"running": ("● running", "accent"), "done": ("✓ done", "success"),
            "stopped": ("■ stopped", "warn"), "failed": ("✗ failed", "error")}[status]
    left = [(" pi-loop ", "title"), ("  ", "base"), mark]
    if run.slice != "-":
        left += [("   slice ", "muted"), (run.slice, "strong")]
    steps = []
    for i, (name, st) in enumerate(model.step_states(run)):
        if i:
            steps.append(("  ›  ", "muted"))
        sym = {"done": "✓ ", "active": "● ", "todo": "○ "}[st]
        role = {"done": "success", "active": "accent", "todo": "muted"}[st]
        steps.append((sym + name, role if st != "active" else "active"))
    right = [(model.clock(now - run.t0) + " ", "muted")]
    row = left
    if run.slice != "-" and seg_width(left) + seg_width(steps) + seg_width(right) + 6 <= w:
        row = left + [("    ", "base")] + steps
    elif run.slice != "-" and status == "running":
        row = left + [("   ", "base"), ("● " + run.stage, "active")]
    return row, right


def stats(run, plan, side, now, show_plan):
    gpu, ok = side.get("gpu", ("", True))
    sp, kind = model.speed(run, now)
    out = [(" model ", "muted"), (model.model_name(run, gpu) or "—", "base")]
    out += [("   speed ", "muted"), (sp, {"gen": "strong", "busy": "warn", "idle": "muted"}[kind])]
    if side.get("vram"):
        out += [("   vram ", "muted"), (side["vram"], "base")]
    if not ok:
        out += [("   ⚠ " + gpu, "warn")]
    if show_plan and plan.boxes:
        done = sum(1 for d, _ in plan.boxes if d)
        out += [("   plan ", "muted"), (f"{done}/{len(plan.boxes)}", "strong")]
    if show_plan and plan.blocker:
        out += [("   ⚠ blocker", "error")]
    return out


def classify(raw):
    """One feed line -> (time, label, kind, content). kind: think|reply|tool|ok|fail|rate|note|warn|header|loop."""
    s = ANSI.sub("", raw)
    if "══" in s:
        return "", "", "header", s.split("══", 1)[1].strip()
    f = model.FEED.match(s)
    if not f:
        if s.startswith("── pi-loop exited"):
            return "", "", "header", s.strip("─ ")
        return "", "", "loop", s.strip()
    t, label, c = f.group(1), f.group(2), f.group(3)
    cs = c.lstrip()
    if cs.startswith("💭"):
        return t, label, "think", cs[1:].lstrip()
    if cs.startswith("│"):
        return t, label, "reply", cs[1:].lstrip()
    if cs.startswith("✅"):
        return t, label, "ok", cs[1:].strip()
    if cs.startswith("❌"):
        return t, label, "fail", cs[1:].strip()
    if cs.startswith("⚡"):
        return t, label, "rate", cs[1:].strip()
    if cs.startswith(("✍", "done in")):
        return t, label, "note", cs
    if cs.startswith(("aborted", "(feed:")):
        return t, label, "warn", cs
    return t, label, "tool", cs


def header_row(text, w):
    """A slice/stage divider: '── slice 2 · exec ───────── 12m03s'."""
    m = model.HDR.search("══ " + text) if "(total" in text else None
    title = m.group(1) if m else text
    total = f"{m.group(2)}m{m.group(3)}s" if m else ""
    sm = model.STAGE.match(title)
    if sm:
        title = f"slice {sm.group(1)} · {sm.group(2)}"
        role = "divider"
        lead = "── "
    elif title.startswith("DONE"):
        role, lead = "success", "✓ "
    elif title.startswith("STOPPED"):
        role, lead = "warn", "■ "
    else:
        role, lead = "divider", "── "
    body = clip(lead + title + " ", max(1, w - width(total) - 2))
    fill = "─" * max(0, w - width(body) - width(total) - 1)
    return [(body, role), (fill, "rule"), ((" " + total) if total else "", "muted")]


def feed_rows(run, ui, w):
    """All feed lines as display rows [(segments, line_index, is_match)], honouring the thinking mode and search.
    Wrapping is cached per (line, width, match), so a frame only lays out lines it has not seen before."""
    mode = THINK[ui.think]
    rows, last_think = [], None
    q = ui.query.lower()
    for idx, raw in enumerate(run.lines[-4000:]):
        kind = classify(raw)[2]
        if kind == "think":
            if mode == "off":
                continue
            label = classify(raw)[1]
            if mode == "short":
                if last_think == label:
                    continue
                last_think = label
        else:
            last_think = None
        hit = bool(q) and q in raw.lower()
        if kind == "header" and rows:
            rows.append(([(" ", "base")], idx, False))
        for segs in line_rows(raw, w, hit):
            rows.append((segs, idx, hit))
    return rows


@lru_cache(maxsize=30000)
def line_rows(raw, w, hit):
    """One feed line laid out as display rows (a tuple of segment lists)."""
    t, label, kind, content = classify(raw)
    gutter = ("▌", "match") if hit else (" ", "base")
    if kind == "header":
        return ([gutter] + header_row(content, w - 1),)
    if kind == "loop":
        return tuple([gutter, (part, "muted")] for part in (wrap(content, w - 2, 2) or [""]))
    prefix = [gutter, (f"{t:>5} ", "muted"), (pad(label, LABEL_W) + " ", "label")]
    pw = seg_width(prefix)
    sym, role = {"think": ("💭 ", "think"), "reply": ("│ ", "base"), "ok": ("  ✓ ", "muted"),
                 "fail": ("  ✗ ", "muted"), "rate": ("⚡ ", "muted"), "note": ("", "muted"),
                 "warn": ("⚠ ", "warn")}.get(kind, ("", "base"))
    sym_role = {"ok": "success", "fail": "error", "reply": "accent", "think": "think", "rate": "muted",
                "warn": "warn"}.get(kind, "base")
    avail = max(8, w - pw - width(sym))
    out = []
    for i, part in enumerate(wrap(content, avail) or [""]):
        if i == 0:
            out.append(prefix + ([(sym, sym_role)] if sym else []) + [(part, role)])
        else:
            out.append([gutter, (" " * (pw - 1 + width(sym)), "base"), (part, role)])
    return tuple(out)


def side_rows(run, plan, now, w):
    """Side panel as rows of segments."""
    out = []

    def head(text, extra=None):
        if out:
            out.append([])
        out.append([(text, "section")] + ([("  " + extra, "muted")] if extra else []))

    head("PLAN")
    if not plan.exists:
        out.append([("No PLAN.md yet: the planner", "muted")])
        out.append([("writes it in the first stage.", "muted")])
    else:
        for part in wrap(plan.title or "(untitled)", w, 0)[:2]:
            out.append([(part, "strong")])
        if plan.boxes:
            done = sum(1 for d, _ in plan.boxes if d)
            n = len(plan.boxes)
            label = f"  {done}/{n}"
            bar_w = max(6, min(24, w - width(label)))
            fillc = round(bar_w * done / n) if n else 0
            out.append([("█" * fillc, "success" if done == n else "accent"), ("░" * (bar_w - fillc), "rule"),
                        (label, "strong")])
            for d, txt in plan.boxes:
                parts = wrap(txt, w - 2, 2)[:2]
                for i, part in enumerate(parts):
                    if i == 0:
                        out.append([("✓ " if d else "○ ", "success" if d else "muted"), (part, "muted" if d else "base")])
                    else:
                        out.append([(part, "muted" if d else "base")])
        else:
            out.append([("no checklist boxes yet", "muted")])
        if plan.blocker:
            out.append([])
            for i, part in enumerate(wrap("⚠ BLOCKER  " + plan.blocker, w, 2)[:3]):
                out.append([(part, "error")])

    head("REVIEWS")
    pr = {"corrections": [("! ", "warn"), ("plan review   corrections added", "base")],
          "clean": [("✓ ", "success"), ("plan review   no corrections", "base")]}.get(
        plan.plan_review, [("○ ", "muted"), ("plan review   not yet", "muted")])
    out.append(pr)
    cr = plan.code_review
    if cr:
        good = "PASS" in cr
        bad = "FAIL" in cr
        mark = ("✓ ", "success") if good else ("✗ ", "error") if bad else ("· ", "muted")
        text = cr.replace("VERDICT:", "").strip()
        out.append([mark, ("code review   ", "base"), (text, "error" if bad else "base")])
    else:
        out.append([("○ ", "muted"), ("code review   not yet", "muted")])

    head("QUEUE", f"{len(plan.queued)} slice{'s' if len(plan.queued) != 1 else ''}" +
         (f" · {plan.finished} finished" if plan.finished else ""))
    if plan.queued:
        for q in plan.queued[:6]:
            out.append([("· ", "muted"), (clip(q, w - 2), "base")])
        if len(plan.queued) > 6:
            out.append([(f"  … {len(plan.queued) - 6} more", "muted")])
    else:
        out.append([("nothing queued after this slice", "muted")])

    if run.stages:
        head("STAGES")
        name_w = max(8, min(16, w - 12))
        for st in run.stages[-8:]:
            d = (now - st.start) if st.dur is None else st.dur
            live = st.dur is None and run.status == "running"
            out.append([(f"{st.slice:>2} ", "muted"), (pad(st.name, name_w), "active" if live else "base"),
                        (f"{model.short_dur(d):>7}", "muted"), ("  ●" if live else "  ✓", "accent" if live else "success")])
    return out


def footer(ui, run, w):
    if ui.searching:
        return [(" / ", "key"), (ui.draft + "▏", "strong"), ("   Enter search · Esc cancel", "muted")], []
    hints = [("?", "help"), ("q", "close" if run.status != "running" else "quit"), ("t", "thinking " + THINK[ui.think]),
             ("/", "search"), ("s", "panel"), ("↑↓", "scroll")]
    if ui.query:
        hints.insert(4, ("n/N", "next/prev"))
    right = []
    if ui.query:
        total = len(ui.matches)
        cur = ui.match + 1 if total and ui.match >= 0 else 0
        right += [(f"“{clip(ui.query, 16)}” {cur}/{total}", "match" if total else "muted"), ("   ", "base")]
    if ui.follow:
        right += [("● live ", "success")]
    else:
        right += [("⏸ paused", "warn"), (f" · {ui.unseen} new" if ui.unseen else "", "warn"), (" · End resumes ", "muted")]
    left, used = [(" ", "base")], 1 + seg_width(right)
    for k, desc in hints:
        piece = [(k, "key"), (" " + desc + "   ", "muted")]
        if used + seg_width(piece) > w:
            break
        left += piece
        used += seg_width(piece)
    return left, right


def box(cv, title, rows, role="base"):
    """A centred rounded box with a title; rows are lists of segments."""
    inner_w = min(cv.w - 6, max([seg_width(r) for r in rows] + [width(title) + 4]) + 2)
    h = min(cv.h - 2, len(rows) + 4)
    x = (cv.w - inner_w - 2) // 2
    y = (cv.h - h) // 2
    cv.put(y, x, "╭" + "─" * inner_w + "╮", "border")
    cv.put(y, x + 2, f" {title} ", "section")
    for i in range(1, h - 1):
        cv.put(y + i, x, "│", "border")
        cv.fill(y + i, x + 1, inner_w)
        cv.put(y + i, x + inner_w + 1, "│", "border")
    for i, r in enumerate(rows[: h - 4]):
        cv.segs(y + 2 + i, x + 2, r, inner_w - 2)
    cv.put(y + h - 1, x, "╰" + "─" * inner_w + "╯", "border")


HELP = [
    ("↑ ↓  k j", "scroll one line"), ("PgUp PgDn", "scroll one page"), ("Home  g", "oldest line"),
    ("End  G  f", "newest line, follow live output"), ("/", "search the feed, Enter to apply"),
    ("n  N", "next / previous match"), ("Esc", "clear search, close this help"),
    ("t", "thinking: full → short → off"), ("s", "show / hide the side panel"), ("mouse wheel", "scroll"),
    ("?", "this help"), ("q", "stop the loop (asks first); plain pi-loop resumes it"),
]


# ---------------------------------------------------------------- the frame
def render(run, plan, side, ui, h, w, now):
    cv = Canvas(h, w)
    if h < MIN_H or w < MIN_W:
        msg = [f"pi-loop needs at least {MIN_W}×{MIN_H}", f"this window is {w}×{h}", "make it bigger, or press q"]
        for i, m in enumerate(msg):
            cv.put(max(0, h // 2 - 1 + i), max(0, (w - width(m)) // 2), m, "strong" if i == 0 else "muted")
        return cv

    ui.last_side_auto = w >= SIDE_MIN_W
    show_side = ui.last_side_auto if ui.side is None else ui.side
    sw = min(max(34, w // 3), 56) if show_side else 0
    fw = w - sw - (3 if show_side else 1)

    # header + stats
    left, right = header(run, ui, now, w)
    cv.segs(0, 0, left, w - seg_width(right))
    cv.segs(0, w - seg_width(right), right)
    cv.segs(1, 0, stats(run, plan, side, now, not show_side), w)
    div = fw + 1
    cv.put(2, 0, "─" * w, "rule")
    if show_side:
        cv.put(2, div, "┬", "rule")

    # feed
    top, bottom = 3, h - 2
    view_h = bottom - top
    rows = feed_rows(run, ui, fw)
    ui.matches = [i for i, r in enumerate(rows) if r[2] and (i == 0 or rows[i - 1][1] != r[1])]
    if ui.follow:
        ui.scroll = 0
    elif len(rows) > ui.last_rows:                  # paused: keep the same lines on screen as output arrives
        ui.unseen += len(rows) - ui.last_rows
        ui.scroll += len(rows) - ui.last_rows
    ui.last_rows = len(rows)
    ui.feed_h = view_h
    if ui.jump_newest:
        ui.jump_newest = False
        if ui.matches:
            ui.match = len(ui.matches) - 1
            ui.follow = False
            ui.scroll = max(0, len(rows) - view_h - ui.matches[ui.match] + 2)
    ui.scroll = max(0, min(ui.scroll, max(0, len(rows) - view_h)))
    start = max(0, len(rows) - view_h - ui.scroll)
    vis = rows[start: start + view_h]
    cur_match = ui.matches[ui.match] if 0 <= ui.match < len(ui.matches) else -1
    cur_line = rows[cur_match][1] if cur_match >= 0 else None
    if not rows:
        if run.status == "running":
            msg = [("Starting pi-loop…", "strong"),
                   ("Waiting for the first agent output. Loading a model can take a minute.", "muted")]
        else:
            msg = [(f"pi-loop exited ({run.exit_code}) with no output.", "strong"), ("Press q to close.", "muted")]
        for i, (m, role) in enumerate(msg):
            for j, part in enumerate(wrap(m, fw - 4)):
                cv.put(top + view_h // 2 - 1 + i * 2 + j, 2, part, role)
    for i, (segs, idx, hit) in enumerate(vis):
        if cur_line is not None and idx == cur_line:
            segs = [(t, "current" if r not in ("match",) else "match") for t, r in segs]
        cv.segs(top + i, 0, segs, fw)
    if not ui.follow and len(rows) > view_h:        # scroll position on the divider/right edge of the feed
        pos = 1 - (ui.scroll / max(1, len(rows) - view_h))
        y = top + int(round(pos * (view_h - 1)))
        cv.put(y, fw, "▐", "accent")

    # side panel
    if show_side:
        for y in range(top, bottom):
            cv.put(y, div, "│", "rule")
        srows = side_rows(run, plan, now, sw - 1)
        for i, segs in enumerate(srows[: view_h]):
            cv.segs(top + i, div + 2, segs, sw - 1)
        if len(srows) > view_h:
            cv.put(bottom - 1, div + 2, pad(f"… {len(srows) - view_h + 1} more rows (s hides panel)", sw - 1), "muted")
    cv.put(bottom, 0, "─" * w, "rule")
    if show_side:
        cv.put(bottom, div, "┴", "rule")

    # footer
    fl, fr = footer(ui, run, w)
    cv.segs(h - 1, 0, fl, w - seg_width(fr))
    cv.segs(h - 1, w - seg_width(fr), fr)

    # overlays
    if ui.help:
        kw = max(width(k) for k, _ in HELP)
        box(cv, "keys", [[(pad(k, kw + 2), "key"), (d, "base")] for k, d in HELP] +
            [[], [("NO_COLOR=1 for monochrome · min size ", "muted"), (f"{MIN_W}×{MIN_H}", "muted")]])
    elif ui.quitting:
        box(cv, "stop the loop?", [
            [("The current agent is stopped; files on disk stay.", "base")],
            [("Resume later with ", "muted"), ("pi-loop", "strong"), (" in this folder.", "muted")],
            [],
            [("y", "key"), (" stop    ", "base"), ("any other key", "key"), (" keep running", "base")],
        ])
    return cv
