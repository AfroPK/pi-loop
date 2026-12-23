"""The app: starts pi-loop, reads its output on a thread, polls side info off the UI thread, and runs the curses loop.

Terminal contract: alternate screen via curses.wrapper (restored on every exit, Ctrl-C included); colour only
when the terminal has it and NO_COLOR / TERM=dumb are not set, and every state also has a symbol or word, so
nothing depends on colour alone. curses.wrapper, subprocess.Popen and os.killpg are looked up at call time so
windows/pi-loop-tui-win.py can patch them."""
import base64
import curses
import locale
import os
import shutil
import signal
import subprocess
import sys
import threading
import time

from . import keys, model, view
from .text import clip

HERE = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))     # linux/
SWAP = os.environ.get("PI_SWAP_URL", "http://127.0.0.1:8080")
USAGE = """usage: pi-loop-tui [pi-loop args]          full-screen view of a pi-loop run
       pi-loop-tui --cmd "COMMAND"          show another command's output instead (testing)
       pi-loop-tui --dump WxH [--cmd ...]   run to the end, print one plain-text frame, exit (no terminal needed)"""


# ---------------------------------------------------------------- theme
def use_color():
    if os.environ.get("NO_COLOR") or os.environ.get("TERM") == "dumb":
        return False
    try:
        return curses.has_colors()
    except curses.error:
        return False


def theme(color):
    """role -> curses attribute. Clean 3-tone palette; without colour, falls back to bold / dim / reverse."""
    B, D, R = curses.A_BOLD, curses.A_DIM, curses.A_REVERSE
    mono = {"title": B, "base": 0, "muted": D, "accent": B, "active": B, "success": B, "warn": B,
            "error": B, "strong": B, "rule": D, "divider": B, "label": B, "think": D, "section": B | curses.A_UNDERLINE,
            "key": B, "match": R, "current": B | curses.A_UNDERLINE, "border": 0}
    if not color:
        return mono
    curses.start_color()
    try:
        curses.use_default_colors()
        bg = -1
    except curses.error:
        bg = curses.COLOR_BLACK
    grey = 8 if curses.COLORS >= 16 else curses.COLOR_WHITE
    pairs = {"cyan": curses.COLOR_CYAN, "green": curses.COLOR_GREEN, "yellow": curses.COLOR_YELLOW,
             "red": curses.COLOR_RED, "blue": curses.COLOR_BLUE, "grey": grey}
    cp = {}
    for i, (name, fg) in enumerate(pairs.items(), 1):
        try:
            curses.init_pair(i, fg, bg)
            cp[name] = curses.color_pair(i)
        except curses.error:
            cp[name] = 0
    dim = cp["grey"] if curses.COLORS >= 16 else D
    return {"title": B, "base": 0, "muted": dim, "accent": cp["cyan"], "active": B | cp["cyan"],
            "success": cp["green"], "warn": cp["yellow"], "error": B | cp["red"], "strong": B, "rule": dim,
            "divider": B | cp["cyan"], "label": cp["cyan"], "think": dim, "section": B | cp["cyan"],
            "key": B | cp["cyan"], "match": R | cp["yellow"], "current": B | curses.A_UNDERLINE, "border": dim}


# ---------------------------------------------------------------- the run
class Session:
    """The child process plus the shared run state (guarded by `lock`)."""

    def __init__(self, cmd, poll=True):
        self.lock = threading.Lock()
        self.run = model.Run(t0=time.time())
        self.side = {"gpu": ("", True), "vram": ""}
        self.plan = model.PlanInfo()
        self._side_t = 0
        self._stop_poll = threading.Event()
        self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, bufsize=1, start_new_session=True,
                                     env=dict(os.environ, PYTHONUNBUFFERED="1", NO_COLOR="1", PI_FEED_LIVE="1"))
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()
        self._poller = None
        if poll:
            self._poller = threading.Thread(target=self._poll_loop, daemon=True)
            self._poller.start()

    def _read(self):
        for raw in self.proc.stdout:
            with self.lock:
                model.on_line(self.run, raw, time.time())
        rc = self.proc.wait()
        with self.lock:
            model.on_exit(self.run, rc, time.time())
            self.run.lines.append(f"── pi-loop exited ({rc}) · press q to close ──")

    def _poll_loop(self):
        """Poll .pi-loop/PLAN.* files, llama-swap and VRAM off the curses UI thread so scrolling/keys never stall."""
        while not self._stop_poll.is_set():
            self.refresh_side(force=True)
            self._stop_poll.wait(1.0)

    def refresh_side(self, force=False):
        """.pi-loop/PLAN.* files, llama-swap and VRAM: at most once a second unless forced."""
        now = time.time()
        if not force and now - self._side_t < 1:
            return
        self._side_t = now
        plan, gpu, vram = model.read_plan("."), model.read_gpu(SWAP), model.read_vram()
        with self.lock:
            self.plan, self.side = plan, {"gpu": gpu, "vram": vram}

    def frame(self, ui, h, w):
        with self.lock:
            return view.render(self.run, self.plan, self.side, ui, h, w, time.time())

    def stop(self):
        """Stop pi-loop and its agents cleanly (SIGINT to the group, then kill after 5 s)."""
        self._stop_poll.set()
        if self.proc.poll() is not None:
            return
        try:
            os.killpg(self.proc.pid, signal.SIGINT)
            self.proc.wait(5)
        except Exception:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except Exception:
                pass


# ---------------------------------------------------------------- clipboard
def copy_clipboard(text):
    """Copy `text` to the OS clipboard (native Win32 Unicode API on Windows; pbcopy/wl-copy/xclip/OSC52 elsewhere)."""
    if not text:
        return False
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            u32, k32 = ctypes.windll.user32, ctypes.windll.kernel32
            k32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
            k32.GlobalAlloc.restype = wintypes.HGLOBAL
            k32.GlobalLock.argtypes = [wintypes.HGLOBAL]
            k32.GlobalLock.restype = ctypes.c_void_p
            k32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
            u32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
            u32.SetClipboardData.restype = wintypes.HANDLE
            raw = (text + "\x00").encode("utf-16-le")
            if u32.OpenClipboard(None):
                try:
                    u32.EmptyClipboard()
                    hmem = k32.GlobalAlloc(0x0002, len(raw))
                    if hmem:
                        ptr = k32.GlobalLock(hmem)
                        if ptr:
                            ctypes.memmove(ptr, raw, len(raw))
                            k32.GlobalUnlock(hmem)
                            if u32.SetClipboardData(13, hmem):     # CF_UNICODETEXT
                                return True
                finally:
                    u32.CloseClipboard()
        except Exception:
            pass
        try:
            subprocess.run(["clip.exe"], input=text.encode("utf-16-le"), check=True)
            return True
        except Exception:
            return False
    for cmd in (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, input=text.encode("utf-8"), check=True)
                return True
            except Exception:
                pass
    try:                                                           # OSC 52 fallback (works over SSH/modern terminals)
        b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
        sys.stdout.write(f"\x1b]52;c;{b64}\x07")
        sys.stdout.flush()
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- drawing
def blit(scr, cv, attrs, ui=None):
    scr.erase()
    for y, x, text, role in cv.ops:
        if y == cv.h - 1:                                  # never write the bottom-right cell (it scrolls)
            text = clip(text, cv.w - 1 - x, ellipsis=False)
        if not text:
            continue
        try:
            scr.addstr(y, x, text, attrs.get(role, 0))
        except curses.error:
            pass
    sel = view.sel_ordered(ui) if ui is not None else None
    if sel:
        (y0, x0), (y1, x1), bounds = sel
        min_x, max_x = bounds if bounds else (0, cv.w - 1)
        min_x = max(0, min(min_x, cv.w - 1))
        max_x = max(min_x, min(max_x, cv.w - 1))
        for y in range(max(0, y0), min(cv.h - 1, y1) + 1):
            c0 = max(min_x, x0) if y == y0 else min_x
            c1 = min(max_x, x1) if y == y1 else max_x
            if y == cv.h - 1:
                c1 = min(c1, cv.w - 2)
            if c0 > c1:
                continue
            row, rroles = cv.cells[y], cv.roles[y]
            if c0 > min_x and row[c0] is None:
                c0 -= 1
            x = c0
            while x <= c1:
                ch = row[x]
                if ch is None:
                    x += 1
                    continue
                role = rroles[x]
                start_x = x
                buf = []
                while x <= c1 and rroles[x] == role:
                    if row[x] is not None:
                        buf.append(row[x])
                    x += 1
                if buf:
                    try:
                        scr.addstr(y, start_x, "".join(buf), attrs.get(role, 0) | curses.A_REVERSE)
                    except curses.error:
                        pass
    scr.refresh()


def loop(scr, sess):
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    scr.keypad(True)
    scr.timeout(200)
    attrs = theme(use_color())
    try:
        mask = curses.ALL_MOUSE_EVENTS | getattr(curses, "REPORT_MOUSE_POSITION", 0)
        curses.mousemask(mask)
        curses.mouseinterval(0)
        if hasattr(scr, "_enable_mouse"):
            scr._enable_mouse()
    except (curses.error, AttributeError):
        pass
    ui = view.UI()
    last_sig = None
    while True:
        h, w = scr.getmaxyx()
        cv = sess.frame(ui, h, w)
        sig = (h, w, tuple(cv.ops), ui.sel_start, ui.sel_end, ui.sel_bounds)
        if sig != last_sig:
            blit(scr, cv, attrs, ui)
            last_sig = sig
        k = scr.getch()
        mouse = None
        if k == curses.KEY_MOUSE:
            try:
                _, mx, my, _, bstate = curses.getmouse()
                mouse = (mx, my, bstate)
            except curses.error:
                continue
        if k == curses.KEY_RESIZE:
            last_sig = None
            continue
        with sess.lock:
            status = sess.run.status
        action = keys.handle(ui, k, status, mouse, (h, w))
        if action == "quit":
            return
        if action == "copy":
            txt = view.selected_text(cv, ui)
            if txt and copy_clipboard(txt):
                nlines = txt.count("\n") + 1
                ui.toast = f"✓ copied {nlines} lines ({len(txt)} chars)" if nlines > 1 else f"✓ copied {len(txt)} chars"
                ui.toast_until = time.time() + 2.5
                last_sig = None


# ---------------------------------------------------------------- entry
def parse(args):
    """-> (cmd, dump_size or None)"""
    args = [a for a in args if a != "--tui"]
    dump = None
    if args[:1] in (["-h"], ["--help"]):
        print(USAGE)
        sys.exit(0)
    if args[:1] == ["--dump"]:
        try:
            w, h = (int(n) for n in args[1].lower().split("x"))
        except (IndexError, ValueError):
            sys.exit("--dump needs a size like 120x36\n" + USAGE)
        dump, args = (h, w), args[2:]
    if args[:1] == ["--cmd"]:
        if len(args) < 2:
            sys.exit("--cmd needs a command\n" + USAGE)
        return ["/bin/sh", "-c", args[1]], dump
    return [os.path.join(HERE, "pi-loop")] + args, dump


def main(args):
    locale.setlocale(locale.LC_ALL, "")
    cmd, dump = parse(args)
    sess = Session(cmd, poll=not bool(dump))
    if dump:                                               # headless: wait for the end, print one frame
        sess.thread.join()
        sess.refresh_side(force=True)
        for line in sess.frame(view.UI(), *dump).lines():
            print(line.rstrip())
        return sess.run.exit_code or 0
    try:
        curses.wrapper(loop, sess)
    except KeyboardInterrupt:
        pass
    finally:
        with sess.lock:
            status = sess.run.status                       # before stopping, which ends the run
        sess.stop()
    with sess.lock:
        tail = [l for l in sess.run.lines if l.strip()][-3:]
    for l in tail:
        print(l)
    if status == "running":
        print("pi-loop stopped. Resume with: pi-loop")
    return 0
