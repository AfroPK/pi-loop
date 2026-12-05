"""The app: starts pi-loop, reads its output on a thread, and runs the curses loop (render -> blit -> key).

Terminal contract: alternate screen via curses.wrapper (restored on every exit, Ctrl-C included); colour only
when the terminal has it and NO_COLOR / TERM=dumb are not set, and every state also has a symbol or word, so
nothing depends on colour alone. curses.wrapper, subprocess.Popen and os.killpg are looked up at call time so
windows/pi-loop-tui-win.py can patch them."""
import curses
import locale
import os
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
    """role -> curses attribute. Without colour, roles fall back to bold / dim / reverse."""
    B, D, R = curses.A_BOLD, curses.A_DIM, curses.A_REVERSE
    mono = {"title": B | R, "base": 0, "muted": D, "accent": B, "active": B, "success": B, "warn": B,
            "error": B, "strong": B, "rule": D, "divider": B, "label": 0, "think": D, "section": B | curses.A_UNDERLINE,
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
             "red": curses.COLOR_RED, "blue": curses.COLOR_BLUE, "magenta": curses.COLOR_MAGENTA, "grey": grey}
    cp = {}
    for i, (name, fg) in enumerate(pairs.items(), 1):
        try:
            curses.init_pair(i, fg, bg)
            cp[name] = curses.color_pair(i)
        except curses.error:
            cp[name] = 0
    dim = cp["grey"] if curses.COLORS >= 16 else D
    return {"title": B | R | cp["cyan"], "base": 0, "muted": dim, "accent": cp["cyan"], "active": B | cp["cyan"],
            "success": cp["green"], "warn": cp["yellow"], "error": B | cp["red"], "strong": B, "rule": dim,
            "divider": B | cp["cyan"], "label": cp["magenta"], "think": dim, "section": B | cp["cyan"],
            "key": B | cp["cyan"], "match": R | cp["yellow"], "current": B | curses.A_UNDERLINE, "border": cp["cyan"]}


# ---------------------------------------------------------------- the run
class Session:
    """The child process plus the shared run state (guarded by `lock`)."""

    def __init__(self, cmd):
        self.lock = threading.Lock()
        self.run = model.Run(t0=time.time())
        self.side = {"gpu": ("", True), "vram": ""}
        self.plan = model.PlanInfo()
        self._side_t = 0
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
                                     start_new_session=True,
                                     env=dict(os.environ, PYTHONUNBUFFERED="1", NO_COLOR="1", PI_FEED_LIVE="1"))
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        for raw in self.proc.stdout:
            with self.lock:
                model.on_line(self.run, raw, time.time())
        rc = self.proc.wait()
        with self.lock:
            model.on_exit(self.run, rc, time.time())
            self.run.lines.append(f"── pi-loop exited ({rc}) · press q to close ──")

    def refresh_side(self, force=False):
        """PLAN.* files, llama-swap and VRAM: at most once a second."""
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
        """Stop pi-loop and its agents cleanly (SIGINT to the group, then kill after 20 s)."""
        if self.proc.poll() is not None:
            return
        try:
            os.killpg(self.proc.pid, signal.SIGINT)
            self.proc.wait(20)
        except Exception:
            try:
                os.killpg(self.proc.pid, signal.SIGKILL)
            except Exception:
                pass


# ---------------------------------------------------------------- drawing
def blit(scr, cv, attrs):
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
        curses.mousemask(keys.WHEEL_UP | keys.WHEEL_DOWN)
    except (curses.error, AttributeError):
        pass
    ui = view.UI()
    while True:
        sess.refresh_side()
        h, w = scr.getmaxyx()
        blit(scr, sess.frame(ui, h, w), attrs)
        k = scr.getch()
        mouse = None
        if k == curses.KEY_MOUSE:
            try:
                mouse = curses.getmouse()[4]
            except curses.error:
                continue
        if k == curses.KEY_RESIZE:
            continue
        with sess.lock:
            status = sess.run.status
        if keys.handle(ui, k, status, mouse) == "quit":
            return


# ---------------------------------------------------------------- entry
def parse(args):
    """-> (cmd, dump_size or None)"""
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
    return [os.path.join(HERE, "pi-loop")] + [a for a in args if a != "--tui"], dump


def main(args):
    locale.setlocale(locale.LC_ALL, "")
    cmd, dump = parse(args)
    sess = Session(cmd)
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
