"""Runs linux/pi-loop-tui on Windows (needs: pip install windows-curses). Patches the POSIX-only parts it uses:
it starts the bash pi-loop script (and --cmd's /bin/sh) through Git Bash, decodes the feed as UTF-8, and stops
the run with Ctrl-Break to its process group instead of os.killpg. Git Bash: PI_BASH, else Git for Windows' default location."""
import os, runpy, signal, subprocess, sys

HERE = os.path.dirname(os.path.realpath(__file__))
TUI = os.path.join(HERE, "..", "linux", "pi-loop-tui")
BASH = os.environ.get("PI_BASH") or os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Git", "bin", "bash.exe")

_Popen = subprocess.Popen
class Popen(_Popen):
    def __init__(self, cmd, *a, **k):
        if isinstance(cmd, list) and cmd:
            if cmd[0] == "/bin/sh": cmd = [BASH] + cmd[1:]
            elif os.path.basename(cmd[0]) == "pi-loop": cmd = [BASH, cmd[0].replace("\\", "/")] + cmd[1:]
        if k.pop("start_new_session", None):   # own console process group, so killpg can Ctrl-Break all of it
            k["creationflags"] = k.get("creationflags", 0) | subprocess.CREATE_NEW_PROCESS_GROUP
        if k.get("text") or k.get("universal_newlines"):
            k.setdefault("encoding", "utf-8"); k.setdefault("errors", "replace")
        super().__init__(cmd, *a, **k)
subprocess.Popen = Popen

def killpg(pid, sig):
    # Git Bash's children don't show up as Windows child processes, so taskkill /T misses pi and its tools.
    # Ctrl-Break reaches every process in the group (bash pi-loop -> pi/node -> tools), like Ctrl-C in a terminal.
    if sig == signal.SIGINT:
        os.kill(pid, signal.CTRL_BREAK_EVENT)
    else:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)
os.killpg = killpg
if not hasattr(signal, "SIGKILL"): signal.SIGKILL = signal.SIGTERM

# windows-curses delivers Ctrl-C as key 3 instead of SIGINT; raise it like Linux does, so the TUI's exit path stops the run.
# PDCurses also doesn't follow window resizes on its own (ncurses does on SIGWINCH), and the terminal's reflowed
# leftovers stay on screen until a full clear() repaint. It draws into its own active screen buffer, so stdout
# (os.get_terminal_size) keeps reporting the old size: ask CONOUT$, the active buffer. resize_term(0, 0) doesn't
# re-read the size either, so pass it.
import atexit, ctypes, curses
from ctypes import wintypes
_k32 = ctypes.windll.kernel32
_k32.CreateFileW.restype = wintypes.HANDLE
class _CSBI(ctypes.Structure):
    _fields_ = [("size", wintypes._COORD), ("cursor", wintypes._COORD), ("attr", wintypes.WORD),
                ("win", wintypes.SMALL_RECT), ("maxwin", wintypes._COORD)]
class _Screen:
    _con = None
    _cin = None
    _cin_orig = None
    _vt_mouse = False
    def __init__(self, scr):
        self._scr = scr
        self._enable_mouse()
    def _write_vt(self, seq):
        """Send a VT control sequence directly to CONOUT$ with ENABLE_VIRTUAL_TERMINAL_PROCESSING (0x0004)."""
        try:
            h = _k32.CreateFileW("CONOUT$", 0xC0000000, 3, None, 3, 0, None)
            if h in (None, 0, -1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF): return False
            try:
                mode = wintypes.DWORD(0)
                had = _k32.GetConsoleMode(wintypes.HANDLE(h), ctypes.byref(mode))
                if had and not (mode.value & 0x0004):
                    _k32.SetConsoleMode(wintypes.HANDLE(h), mode.value | 0x0004)
                written = wintypes.DWORD(0)
                _k32.WriteConsoleW(wintypes.HANDLE(h), ctypes.c_wchar_p(seq), len(seq), ctypes.byref(written), None)
                if had and not (mode.value & 0x0004):
                    _k32.SetConsoleMode(wintypes.HANDLE(h), mode.value)
                return True
            finally:
                _k32.CloseHandle(wintypes.HANDLE(h))
        except Exception:
            return False
    def _enable_mouse(self):
        # Windows Terminal (ConPTY) only forwards mouse wheel & drag events instead of scrolling its own
        # scrollback buffer when it receives VT mouse-tracking DECSET (?1000h/?1002h/?1006h) on CONOUT$;
        # ConPTY then translates those SGR mouse events into Win32 MOUSE_EVENT records on CONIN$ for PDCurses
        # (requiring ENABLE_MOUSE_INPUT 0x0010, QuickEdit 0x0040 off, and VT_INPUT 0x0200 off).
        try:
            if self._cin is None:
                h = _k32.CreateFileW("CONIN$", 0xC0000000, 3, None, 3, 0, None)
                if h in (None, 0, -1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF): return
                mode = wintypes.DWORD(0)
                if not _k32.GetConsoleMode(wintypes.HANDLE(h), ctypes.byref(mode)):
                    _k32.CloseHandle(wintypes.HANDLE(h)); return
                self._cin, self._cin_orig = h, mode.value
                atexit.register(self._restore_mouse)
            cur = wintypes.DWORD(self._cin_orig)
            _k32.GetConsoleMode(wintypes.HANDLE(self._cin), ctypes.byref(cur))
            new_mode = (cur.value | 0x0010 | 0x0080) & ~0x0040 & ~0x0200
            _k32.SetConsoleMode(wintypes.HANDLE(self._cin), new_mode)
            if self._write_vt("\x1b[?1049h\x1b[?1000h\x1b[?1002h\x1b[?1006h"):
                self._vt_mouse = True
        except Exception:
            pass
    def _restore_mouse(self):
        if self._vt_mouse:
            self._write_vt("\x1b[?1006l\x1b[?1002l\x1b[?1000l\x1b[?1049l")
            self._vt_mouse = False
        if self._cin is not None:
            try:
                if self._cin_orig is not None:
                    _k32.SetConsoleMode(wintypes.HANDLE(self._cin), self._cin_orig)
                _k32.CloseHandle(wintypes.HANDLE(self._cin))
            except Exception:
                pass
            self._cin = None
    def __getattr__(self, name): return getattr(self._scr, name)
    def _console_size(self):
        if self._con is None:   # after initscr, so CONOUT$ is curses' buffer
            h = _k32.CreateFileW("CONOUT$", 0xC0000000, 3, None, 3, 0, None)
            if h not in (None, 0, -1, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
                self._con = h
                atexit.register(_k32.CloseHandle, wintypes.HANDLE(h))
        if self._con is None: return None
        c = _CSBI()
        if not _k32.GetConsoleScreenBufferInfo(wintypes.HANDLE(self._con), ctypes.byref(c)): return None
        return c.win.Bottom - c.win.Top + 1, c.win.Right - c.win.Left + 1
    def getmaxyx(self):
        size = self._console_size()
        if size and size != self._scr.getmaxyx():
            try: curses.resize_term(*size); self._scr.clear()
            except curses.error: pass
        return self._scr.getmaxyx()
    def _ensure_mouse(self):
        # Child processes in the same Windows console (e.g. Git Bash / node / pi-bolt) can reset CONIN$
        # back to QuickEdit (0x0040) or drop ENABLE_MOUSE_INPUT (0x0010); self-heal immediately if drifted.
        if self._cin is None:
            return
        try:
            cur = wintypes.DWORD(0)
            if _k32.GetConsoleMode(wintypes.HANDLE(self._cin), ctypes.byref(cur)):
                if (cur.value & 0x0040) or (cur.value & 0x0200) or not (cur.value & 0x0010):
                    new_mode = (cur.value | 0x0010 | 0x0080) & ~0x0040 & ~0x0200
                    _k32.SetConsoleMode(wintypes.HANDLE(self._cin), new_mode)
                    self._write_vt("\x1b[?1000h\x1b[?1002h\x1b[?1006h")
        except Exception:
            pass
    def getch(self, *a):
        self._ensure_mouse()
        k = self._scr.getch(*a)
        if k == 3: raise KeyboardInterrupt
        if k == curses.KEY_RESIZE: self.getmaxyx(); return -1
        return k
_wrapper = curses.wrapper
def _win_wrapper(fn, *a, **k):
    def _run(scr, *a2, **k2):
        w = _Screen(scr)
        try:
            return fn(w, *a2, **k2)
        finally:
            w._restore_mouse()
    return _wrapper(_run, *a, **k)
curses.wrapper = _win_wrapper

sys.argv = [TUI] + sys.argv[1:]
runpy.run_path(TUI, run_name="__main__")
