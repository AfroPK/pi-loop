"""Input: map a key code to a change of UI state. Returns "quit" when the app should exit, else None."""
import curses

from .view import THINK

WHEEL_UP = getattr(curses, "BUTTON4_PRESSED", 0x80000)
WHEEL_DOWN = getattr(curses, "BUTTON5_PRESSED", 0x200000)


def page(ui):
    return max(1, ui.feed_h - 2)


def scroll_by(ui, n):
    ui.scroll = max(0, ui.scroll + n)
    if ui.scroll == 0:
        ui.follow, ui.unseen = True, 0
    else:
        ui.follow = False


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


def handle(ui, key, run_status, mouse=None):
    """Apply one key to ui. `mouse` is curses.getmouse()'s bstate for KEY_MOUSE."""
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
    elif key == 27:                                              # Esc clears an active search
        ui.query, ui.match = "", -1
    elif key in (ord("t"), ord("T")):
        ui.think = (ui.think + 1) % len(THINK)
    elif key in (ord("s"), ord("S")):
        ui.side = not (ui.side if ui.side is not None else ui.last_side_auto)
    elif key == ord("/"):
        ui.searching, ui.draft = True, ui.query
    elif key == ord("n"):
        jump_match(ui, -1)                                        # n = older match (feed reads bottom-up)
    elif key == ord("N"):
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
        ui.follow, ui.scroll, ui.unseen = True, 0, 0
    elif key == curses.KEY_MOUSE and mouse is not None:
        if mouse & WHEEL_UP:
            scroll_by(ui, 3)
        elif mouse & WHEEL_DOWN:
            scroll_by(ui, -3)
    return None
