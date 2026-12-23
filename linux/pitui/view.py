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
LABEL_W = 5                # width of the short stage tag column in the feed

SHORT_LABELS = {"code-review": "c-rev", "review": "rev", "plan": "plan", "exec": "exec"}
TOOL_GLYPHS = ("▸", "◇", "+", "±", "»", "≡", "◉", "↗", "◈", "•", "💻", "📖", "📝", "✏", "🔍", "🔎", "📂", "🌐", "🕸", "🔧")


def short_label(label):
    return SHORT_LABELS.get(label, label)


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
    feed_top: int = 3
    feed_bottom: int = 0
    div_x: int = None               # column of vertical divider when side panel is shown
    sel_start: tuple = None         # (y, x) anchor of mouse drag selection
    sel_end: tuple = None           # (y, x) active end of mouse drag selection
    sel_bounds: tuple = None        # (min_x, max_x) pane clamp for active selection
    dragging: bool = False
    toast: str = ""                 # brief status message in footer (e.g. "✓ copied 42 chars")
    toast_until: float = 0.0
    matches: list = field(default_factory=list)   # filled by render: row index of each match line start


def clear_selection(ui):
    ui.sel_start = ui.sel_end = ui.sel_bounds = None
    ui.dragging = False


def sel_ordered(ui):
    """Normalized ((y0, x0), (y1, x1), (min_x, max_x)) or None when no multi-cell selection exists."""
    if not ui.sel_start or not ui.sel_end or ui.sel_start == ui.sel_end:
        return None
    a, b = ui.sel_start, ui.sel_end
    if a > b:
        a, b = b, a
    return a, b, ui.sel_bounds


def selected_text(cv, ui):
    """Extract the plain text currently highlighted on `cv` (pane-clamped, wide-char safe)."""
    sel = sel_ordered(ui)
    if not sel or cv is None:
        return ""
    (y0, x0), (y1, x1), bounds = sel
    min_x, max_x = bounds if bounds else (0, cv.w - 1)
    min_x = max(0, min(min_x, cv.w - 1))
    max_x = max(min_x, min(max_x, cv.w - 1))
    y0 = max(0, min(y0, cv.h - 1))
    y1 = max(0, min(y1, cv.h - 1))
    lines = []
    for y in range(y0, y1 + 1):
        c0 = max(min_x, x0) if y == y0 else min_x
        c1 = min(max_x, x1) if y == y1 else max_x
        if c0 > c1:
            continue
        row = cv.cells[y]
        # Include the left half if selection starts on the trailing cell of a wide glyph.
        if c0 > min_x and row[c0] is None:
            c0 -= 1
        chars = [row[x] for x in range(c0, c1 + 1) if row[x] is not None]
        lines.append("".join(chars).rstrip())
    return "\n".join(lines).strip("\n")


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
    left = [(" ◆ ", "accent"), ("pi-loop", "title"), ("  ", "base"), mark]
    if run.slice != "-":
        left += [("   slice ", "muted"), (run.slice, "strong")]
    steps = []
    for i, (name, st) in enumerate(model.step_states(run)):
        if i:
            steps.append((" › ", "muted"))
        sym = {"done": "✓ ", "active": "● ", "todo": "○ "}[st]
        role = {"done": "success", "active": "active", "todo": "muted"}[st]
        steps.append((sym + name, role))

    tot = model.clock(now - run.t0)
    st_el = model.stage_elapsed(run, now)
    right_full = [("stage ", "muted"), (model.short_dur(st_el), "base"), (" · ", "muted"), (tot + " ", "muted")] if st_el is not None else [(tot + " ", "muted")]
    right_short = [(tot + " ", "muted")]

    if run.slice != "-" and seg_width(left) + seg_width(steps) + seg_width(right_full) + 6 <= w:
        return left + [("   ", "base")] + steps, right_full
    if run.slice != "-" and seg_width(left) + seg_width(steps) + seg_width(right_short) + 5 <= w:
        return left + [("   ", "base")] + steps, right_short
    if run.slice != "-" and status == "running":
        row = left + [("   ", "base"), ("● " + run.stage, "active")]
        return row, (right_full if seg_width(row) + seg_width(right_full) + 3 <= w else right_short)
    return left, right_short


def stats(run, plan, side, now, show_plan):
    gpu, ok = side.get("gpu", ("", True))
    sp, kind = model.speed(run, now)
    mname = model.model_name(run, gpu) or "—"
    out = [(" ", "base")]
    if ok:
        out.append((mname, "strong"))
    else:
        out.append(("⚠ " + gpu, "warn"))
    out += [(" · ", "rule"), (sp, {"gen": "active", "busy": "warn", "idle": "muted"}[kind])]
    if side.get("vram"):
        out += [(" · ", "rule"), ("VRAM ", "muted"), (side["vram"], "base")]
    if run.ctx_tokens > 0:
        lim = model.ctx_limit(mname)
        if lim:
            pct = min(999, round(100 * run.ctx_tokens / lim))
            ctx_role = "error" if pct >= 85 else "warn" if pct >= 65 else "base"
            ctx_txt = f"{model.fmt_tok(run.ctx_tokens)}/{model.fmt_limit(lim)} ({pct}%)"
        else:
            ctx_role = "base"
            ctx_txt = model.fmt_tok(run.ctx_tokens)
        out += [(" · ", "rule"), ("CTX ", "muted"), (ctx_txt, ctx_role)]
        if run.kv_pct >= 0:
            kv_role = "success" if run.kv_pct >= 70 else "muted"
            out += [(" · ", "rule"), ("KV ", "muted"), (f"{run.kv_pct}%", kv_role)]
    if show_plan and plan.boxes:
        done = sum(1 for d, _ in plan.boxes if d)
        out += [(" · ", "rule"), ("plan ", "muted"), (f"{done}/{len(plan.boxes)}", "strong")]
    if show_plan and plan.blocker:
        out += [(" · ", "rule"), ("⚠ blocker", "error")]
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
    if cs.startswith("· "):
        return t, label, "think", cs[2:].lstrip()
    if cs.startswith("│"):
        return t, label, "reply", cs[1:].lstrip()
    if cs.startswith("✅") or cs.startswith("✓ "):
        return t, label, "ok", cs[1:].strip()
    if cs.startswith("❌") or cs.startswith("✗ "):
        return t, label, "fail", cs[1:].strip()
    if cs.startswith("⚡"):
        return t, label, "rate", cs[1:].strip()
    if cs.startswith(("✍", "… ", "done in")):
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
    Wrapping is cached per (line, width, match, show_lbl), so a frame only lays out lines it has not seen before."""
    mode = THINK[ui.think]
    rows, last_think, last_label = [], None, None
    q = ui.query.lower()
    for idx, raw in enumerate(run.lines[-4000:]):
        _, label, kind, _ = classify(raw)
        if kind == "think":
            if mode == "off":
                continue
            if mode == "short":
                if last_think == label:
                    continue
                last_think = label
        else:
            last_think = None
        if kind == "header":
            last_label = None
        show_lbl = bool(label) and label != last_label
        if label:
            last_label = label
        hit = bool(q) and q in raw.lower()
        if kind == "header" and rows:
            rows.append(([(" ", "base")], idx, False))
        for segs in line_rows(raw, w, hit, show_lbl):
            rows.append((segs, idx, hit))
    return rows


def _tool_segs(content):
    """Split '▸ bash  npm test' into styled [(glyph, 'accent'), (name, 'strong'), (args, 'base')]."""
    for g in TOOL_GLYPHS:
        if content.startswith(g):
            rest = content[len(g):].lstrip()
            parts = rest.split(None, 1)
            if parts:
                name = parts[0]
                args = ("  " + parts[1]) if len(parts) > 1 else ""
                return g + " ", name, args
    parts = content.split(None, 1)
    if len(parts) == 2:
        return "", parts[0], "  " + parts[1]
    return "", content, ""


@lru_cache(maxsize=30000)
def line_rows(raw, w, hit, show_lbl=True):
    """One feed line laid out as display rows (a tuple of segment lists)."""
    t, label, kind, content = classify(raw)
    gutter = ("▌", "match") if hit else (" ", "base")
    if kind == "header":
        return ([gutter] + header_row(content, w - 1),)
    if kind == "loop":
        return tuple([gutter, (part, "muted")] for part in (wrap(content, w - 2, 2) or [""]))
    lbl_text = pad(short_label(label), LABEL_W) + " " if show_lbl else " " * (LABEL_W + 1)
    prefix = [gutter, (f"{t:>5} ", "muted"), (lbl_text, "label")]
    pw = seg_width(prefix)

    if kind == "tool":
        glyph, tname, targs = _tool_segs(content)
        lead_w = width(glyph) + width(tname) + (2 if targs else 0)
        avail_first = max(8, w - pw - lead_w)
        avail_cont = max(8, w - pw - width(glyph))
        arg_str = targs.lstrip()
        if not arg_str:
            return (prefix + ([(glyph, "accent")] if glyph else []) + [(tname, "strong")],)
        first_line = clip(arg_str, avail_first, ellipsis=False)
        if width(arg_str) <= avail_first:
            return (prefix + ([(glyph, "accent")] if glyph else []) + [(tname, "strong"), ("  " + arg_str, "base")],)
        wrapped = wrap(arg_str, avail_cont)
        out = [prefix + ([(glyph, "accent")] if glyph else []) + [(tname, "strong"), ("  " + clip(wrapped[0], avail_first), "base")]]
        for part in wrapped[1:]:
            out.append([gutter, (" " * (pw - 1 + width(glyph)), "base"), (part, "base")])
        return tuple(out)

    sym, role = {"think": ("· ", "think"), "reply": ("│ ", "base"), "ok": ("  ✓ ", "muted"),
                 "fail": ("  ✗ ", "error"), "rate": ("⚡ ", "muted"), "note": ("", "muted"),
                 "warn": ("⚠ ", "warn")}.get(kind, ("", "base"))
    sym_role = {"ok": "success", "fail": "error", "reply": "accent", "think": "think", "rate": "warn",
                "warn": "warn"}.get(kind, "base")
    avail = max(8, w - pw - width(sym))
    out = []
    for i, part in enumerate(wrap(content, avail) or [""]):
        if i == 0:
            out.append(prefix + ([(sym, sym_role)] if sym else []) + [(part, role)])
        else:
            out.append([gutter, (" " * (pw - 1 + width(sym)), "base"), (part, role)])
    return tuple(out)


def side_rows(run, plan, now, w, max_h=40):
    """Side panel as rows of segments. Smartly budgets checklist space so REVIEWS, QUEUE & STAGES stay visible."""
    out = []

    def head(text, extra=None):
        if out:
            out.append([])
        out.append([(text, "section")] + ([("  " + extra, "muted")] if extra else []))

    # Reserve space for the bottom sections so long PLAN checklists never push them off-screen.
    reviews_h = 4
    queue_items = min(4, len(plan.queued)) if plan.queued else 1
    queue_h = 2 + queue_items + (1 if len(plan.queued) > 4 else 0)
    stages_n = min(6, len(run.stages)) if run.stages else 0
    stages_h = (2 + stages_n) if stages_n else 0
    plan_budget = max(5, max_h - reviews_h - queue_h - stages_h)

    if not plan.exists:
        head("PLAN")
        out.append([("No .pi-loop/PLAN.md — planner", "muted")])
        out.append([("writes it in stage 1.", "muted")])
    else:
        done = sum(1 for d, _ in plan.boxes if d)
        n = len(plan.boxes)
        if n:
            pct = round(100 * done / n)
            pct_txt = f"  {done}/{n} ({pct}%)"
            head("PLAN", f"{done}/{n} · {pct}%")
        else:
            head("PLAN")
        for part in wrap(plan.title or "(untitled)", w, 0)[:2]:
            out.append([(part, "strong")])
        if n:
            bar_w = max(8, min(w, 28))
            fillc = round(bar_w * done / n)
            out.append([("█" * fillc, "success" if done == n else "accent"),
                        ("░" * (bar_w - fillc), "rule")])
            box_rows_avail = max(2, plan_budget - len(out) - (3 if plan.blocker else 0))
            open_boxes = [(False, t) for d, t in plan.boxes if not d]
            done_boxes = [(True, t) for d, t in plan.boxes if d]
            shown = []
            # Show open boxes first (highest signal), then recent done box(es) if room allows.
            if len(open_boxes) + len(done_boxes) <= box_rows_avail:
                shown = plan.boxes
                hidden_open = hidden_done = 0
            else:
                cap = max(1, box_rows_avail - 1)   # reserve 1 row for "+N more" summary
                take_open = open_boxes[:cap]
                rem = cap - len(take_open)
                take_done = done_boxes[-rem:] if rem > 0 else []
                shown = take_open + take_done
                hidden_open = len(open_boxes) - len(take_open)
                hidden_done = len(done_boxes) - len(take_done)
            for d, txt in shown:
                out.append([("✓ " if d else "○ ", "success" if d else "accent"),
                            (clip(txt, w - 2), "muted" if d else "base")])
            if hidden_open or hidden_done:
                bits = []
                if hidden_open:
                    bits.append(f"+{hidden_open} more open")
                if hidden_done:
                    bits.append(f"+{hidden_done} done")
                out.append([("  " + " · ".join(bits), "muted")])
        else:
            out.append([("no checklist boxes yet", "muted")])
        if plan.blocker:
            out.append([])
            for part in wrap("⚠ BLOCKER  " + plan.blocker, w, 2)[:2]:
                out.append([(part, "error")])

    head("REVIEWS")
    pr = {"corrections": [("! ", "warn"), ("plan   ", "muted"), ("corrections added", "base")],
          "clean": [("✓ ", "success"), ("plan   ", "muted"), ("clean", "base")]}.get(
        plan.plan_review, [("○ ", "muted"), ("plan   ", "muted"), ("pending", "muted")])
    out.append(pr)
    cr = plan.code_review
    if cr:
        good = "PASS" in cr
        bad = "FAIL" in cr
        mark = ("✓ ", "success") if good else ("✗ ", "error") if bad else ("· ", "muted")
        text = cr.replace("VERDICT:", "").strip()
        out.append([mark, ("code   ", "muted"), (clip(text, w - 9), "error" if bad else "base")])
    else:
        out.append([("○ ", "muted"), ("code   ", "muted"), ("pending", "muted")])

    q_extra = f"{len(plan.queued)} left" + (f" · {plan.finished} done" if plan.finished else "")
    head("QUEUE", q_extra)
    if plan.queued:
        for i, q in enumerate(plan.queued[:4], 1):
            clean_q = re.sub(r"^(?:Slice\s*)?\d*[:.\s-]+", "", q, flags=re.I).strip() or q
            out.append([(f"{i}. ", "muted"), (clip(clean_q, w - 3), "base")])
        if len(plan.queued) > 4:
            out.append([(f"   +{len(plan.queued) - 4} more slices", "muted")])
    else:
        out.append([("none queued after this slice", "muted")])

    if run.stages:
        head("STAGES")
        name_w = max(8, min(16, w - 12))
        room_left = max(2, max_h - len(out))
        for st in run.stages[-min(6, room_left):]:
            d = (now - st.start) if st.dur is None else st.dur
            live = st.dur is None and run.status == "running"
            out.append([(f"{st.slice:>2} ", "muted"), (pad(st.name, name_w), "active" if live else "base"),
                        (f"{model.short_dur(d):>7}", "muted"), ("  ●" if live else "  ✓", "accent" if live else "success")])
    return out


def footer(ui, run, w, now=0.0):
    if ui.searching:
        return [(" / ", "key"), (ui.draft + "▏", "strong"), ("   Enter search · Esc cancel", "muted")], []
    hints = [("?", "help"), ("q", "close" if run.status != "running" else "quit"), ("t", "think:" + THINK[ui.think]),
             ("/", "search"), ("s", "panel"), ("↑↓/wheel", "scroll"), ("drag", "copy")]
    if ui.query:
        hints.insert(4, ("n/N", "next/prev"))
    right = []
    if ui.toast and now < ui.toast_until:
        right += [(ui.toast, "success"), ("   ", "base")]
    if ui.query:
        total = len(ui.matches)
        cur = ui.match + 1 if total and ui.match >= 0 else 0
        right += [(f"“{clip(ui.query, 16)}” {cur}/{total}", "match" if total else "muted"), ("   ", "base")]
    if ui.follow:
        right += [("● live ", "success")]
    else:
        right += [("⏸ paused", "warn"), (f" · {ui.unseen} new" if ui.unseen else "", "warn"), (" · End ", "muted")]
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
    ("t", "thinking: full → short → off"), ("s", "show / hide the side panel"),
    ("mouse wheel", "scroll (works alongside ↑ ↓)"), ("mouse drag", "highlight & auto-copy text (c / right-click re-copies)"),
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
    sw = min(max(34, w // 3), 52) if show_side else 0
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
    ui.feed_top, ui.feed_bottom = top, bottom
    ui.div_x = div if show_side else None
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
        srows = side_rows(run, plan, now, sw - 1, max_h=view_h)
        for i, segs in enumerate(srows[: view_h]):
            cv.segs(top + i, div + 2, segs, sw - 1)
        if len(srows) > view_h:
            cv.put(bottom - 1, div + 2, pad(f"… {len(srows) - view_h + 1} more (s hides panel)", sw - 1), "muted")
    cv.put(bottom, 0, "─" * w, "rule")
    if show_side:
        cv.put(bottom, div, "┴", "rule")

    # footer
    fl, fr = footer(ui, run, w, now)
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
