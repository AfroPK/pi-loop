"""Input: map a key code to a change of UI state. Returns "quit" when the app should exit, else None."""
import curses

from .view import THINK, clear_selection, sel_ordered

BUTTON1_PRESSED = getattr(curses, "BUTTON1_PRESSED", 0x2)
BUTTON1_RELEASED = getattr(curses, "BUTTON1_RELEASED", 0x1)
BUTTON1_CLICKED = getattr(curses, "BUTTON1_CLICKED", 0x4)
BUTTON3_PRESSED = getattr(curses, "BUTTON3_PRESSED", 0x800)
REPORT_MOUSE_POSITION = getattr(curses, "REPORT_MOUSE_POSITION", 0x20000000)
WHEEL_UP = getattr(curses, "BUTTON4_PRESSED", 0x80000)
WHEEL_DOWN = getattr(curses, "BUTTON5_PRESSED", 0x200000)


def page(ui):
    return max(1, ui.feed_h - 2)


def scroll_by(ui, n):
    clear_selection(ui)
    ui.scroll = max(0, ui.scroll + n)
    if ui.scroll == 0:
        ui.follow, ui.unseen = True, 0
    else:
        ui.follow = False


def _pane_bounds(ui, y, x, width):
    """Clamp drag selection to the pane where the drag started (feed vs side panel vs full row)."""
    if ui.div_x is not None and ui.feed_top <= y < ui.feed_bottom:
        if x < ui.div_x:
            return (0, max(0, ui.div_x - 2))
        if x > ui.div_x:
            return (min(width - 1, ui.div_x + 2), max(0, width - 1))
    return (0, max(0, width - 1))


def _clamp_pos(ui, y, x, height, width):
    y = max(0, min(y, max(0, height - 1)))
    if ui.sel_bounds:
        lo, hi = ui.sel_bounds
        x = max(lo, min(x, hi))
    else:
        x = max(0, min(x, max(0, width - 1)))
    return (y, x)


def jump_match(ui, step):
    if not ui.matches:
        return
    if ui.match < 0:
        ui.match = len(ui.matches) - 1 if step < 0 else 0
    else:
        ui.match = (ui.match + step) % len(ui.matches)
    show_row(ui, ui.matches[ui.match])


def show_row(ui, row):
    """Scroll so feed row `row` sits two rows below the top of the feed."""
    ui.follow = False
    ui.scroll = max(0, ui.last_rows - ui.feed_h - row + 2)


def handle(ui, key, run_status, mouse=None, size=None):
    """Apply one key/mouse event to ui.
    `mouse` is either an int bstate (legacy/tests) or a (x, y, bstate) tuple from curses.getmouse().
    Returns "quit", "copy", or None."""
    if key == -1:
        return None
    if ui.quitting:
        ui.quitting = False
        return "quit" if key in (ord("y"), ord("Y")) else None
    if ui.help:
        ui.help = False
        return None
    if ui.searching:
        if key in (27,):                                         # Esc
            ui.searching, ui.draft = False, ""
        elif key in (10, 13, curses.KEY_ENTER):
            ui.searching, ui.query, ui.draft = False, ui.draft.strip(), ""
            ui.match = -1
            ui.jump_newest = bool(ui.query)                      # render jumps to the newest match
        elif key in (8, 127, curses.KEY_BACKSPACE):
            ui.draft = ui.draft[:-1]
        elif 32 <= key < 256 and key != 127:
            ui.draft += chr(key)
        return None

    if key in (ord("q"), ord("Q")):
        if run_status != "running":
            return "quit"
        ui.quitting = True
    elif key == ord("?"):
        ui.help = True
    elif key == 27:                                              # Esc clears selection, then active search
        if ui.sel_start or ui.sel_end:
            clear_selection(ui)
        else:
            ui.query, ui.match = "", -1
    elif key in (ord("c"), ord("C")) and sel_ordered(ui):
        return "copy"
    elif key in (ord("t"), ord("T")):
        clear_selection(ui)
        ui.think = (ui.think + 1) % len(THINK)
    elif key in (ord("s"), ord("S")):
        clear_selection(ui)
        ui.side = not (ui.side if ui.side is not None else ui.last_side_auto)
    elif key == ord("/"):
        clear_selection(ui)
        ui.searching, ui.draft = True, ui.query
    elif key == ord("n"):
        clear_selection(ui)
        jump_match(ui, -1)                                        # n = older match (feed reads bottom-up)
    elif key == ord("N"):
        clear_selection(ui)
        jump_match(ui, +1)
    elif key in (curses.KEY_UP, ord("k")):
        scroll_by(ui, 1)
    elif key in (curses.KEY_DOWN, ord("j")):
        scroll_by(ui, -1)
    elif key == curses.KEY_PPAGE:
        scroll_by(ui, page(ui))
    elif key in (curses.KEY_NPAGE, ord(" ")):
        scroll_by(ui, -page(ui))
    elif key in (curses.KEY_HOME, ord("g")):
        scroll_by(ui, 10 ** 9)
    elif key in (curses.KEY_END, ord("G"), ord("f"), ord("F")):
        clear_selection(ui)
        ui.follow, ui.scroll, ui.unseen = True, 0, 0
    elif key == curses.KEY_MOUSE and mouse is not None:
        if isinstance(mouse, tuple):
            mx, my, bstate = mouse
        else:
            mx, my, bstate = 0, 0, mouse
        if bstate & WHEEL_UP:
            scroll_by(ui, 3)
        elif bstate & WHEEL_DOWN:
            scroll_by(ui, -3)
        elif bstate & BUTTON3_PRESSED:
            if sel_ordered(ui):
                return "copy"
        elif isinstance(mouse, tuple):
            h, w = size if size else (max(1, ui.feed_bottom + 2), max(1, (ui.div_x or 80) * 2))
            if (bstate & BUTTON1_PRESSED) and not ui.dragging:
                ui.sel_bounds = _pane_bounds(ui, my, mx, w)
                pos = _clamp_pos(ui, my, mx, h, w)
                ui.sel_start = pos
                ui.sel_end = pos
                ui.dragging = True
            elif ui.dragging and (bstate == 0 or (bstate & (REPORT_MOUSE_POSITION | BUTTON1_PRESSED))):
                pos = _clamp_pos(ui, my, mx, h, w)
                ui.sel_end = pos
                if pos != ui.sel_start and ui.follow:
                    ui.follow = False                             # freeze feed so text stays under cursor while highlighting
            elif bstate & BUTTON1_RELEASED:
                if ui.dragging:
                    ui.sel_end = _clamp_pos(ui, my, mx, h, w)
                    ui.dragging = False
                    if sel_ordered(ui):
                        return "copy"
                    clear_selection(ui)
            elif bstate & BUTTON1_CLICKED:
                clear_selection(ui)
    return None
