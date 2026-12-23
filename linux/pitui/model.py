"""Domain state for pi-loop-tui: what the run is doing, parsed from pi-loop's output and the .pi-loop/PLAN.* files.
No curses and no drawing in here; every function that needs the time takes `now`."""
import atexit
import glob
import json
import os
import re
import sys
import urllib.request
from dataclasses import dataclass, field

HDR = re.compile(r"══ (.*?)\s+\(total (\d+)m(\d+)s\)")
FEED = re.compile(r"^\s*(\d+:\d\d) \[([^\]]+)\] (.*)$")
STAGE = re.compile(r"slice (\d+): (.+)$")
MAX_LINES = 20000                                   # ring buffer for the feed

# The four steps of a slice, in order, and which stage titles belong to each.
PIPELINE = [("plan", "plan"), ("review", "review"), ("exec", "exec"), ("code review", "code review")]

LOCAL_PROVIDERS = ("openrouter/", "qwen36iq3/", "inkling/", "qwen27/", "qwen4/", "strata/", "local/")


def step_of(stage):
    """Map a stage title ('plan again', 'review plan', 'finish-up exec', 'code review (retry...)') to a step."""
    s = stage.lower()
    if s.startswith("code review"):
        return "code review"
    if s.startswith("review"):
        return "review"
    if "exec" in s:
        return "exec"
    if s.startswith("plan"):
        return "plan"
    return ""


@dataclass
class Stage:
    slice: str
    name: str
    start: float
    dur: float = None


@dataclass
class Run:
    t0: float
    slice: str = "-"
    stage: str = "starting"
    stages: list = field(default_factory=list)
    lines: list = field(default_factory=list)
    last_tps: str = ""
    live: tuple = None               # (kind, rate, tokens, when, label)
    agent_model: str = ""
    ctx_tokens: int = 0              # latest prompt context tokens (input + cacheRead)
    kv_pct: int = -1                 # latest KV cache hit % (-1 = unknown)
    total_out: int = 0               # cumulative output tokens across the run
    done: str = ""                   # "DONE: ..." or "STOPPED: ..." headline from pi-loop
    exit_code: int = None
    first_output: float = None

    @property
    def status(self):
        """running | done | stopped | failed"""
        if self.done.startswith("DONE"):
            return "done"
        if self.done.startswith("STOPPED"):
            return "stopped"
        if self.exit_code is not None:
            return "done" if self.exit_code == 0 else "failed"
        return "running"


def on_line(run, raw, now):
    """Feed one line of pi-loop output into the run state."""
    s = raw.rstrip("\r\n")
    if run.first_output is None:
        run.first_output = now
    if s.startswith("\x1emodel "):                    # model the current agent calls (from pi-feed)
        p = s.split()
        if len(p) >= 3:
            run.agent_model = p[2]
        return
    if s.startswith("\x1eusage "):                    # context + KV cache stats from pi-feed turn_end
        p = s.split()
        if len(p) >= 5:
            try:
                ctx, cache, out = int(p[2]), int(p[3]), int(p[4])
                if ctx > 0:
                    run.ctx_tokens = ctx
                    run.kv_pct = round(100 * cache / ctx) if cache > 0 else 0
                run.total_out += out
            except ValueError:
                pass
        return
    if s.startswith("\x1elive "):                     # live rate / active tool from pi-feed, not shown in the feed
        p = s.split()
        if len(p) >= 5:
            try:
                run.live = (p[2], float(p[3]), int(p[4]), now, p[1])
            except ValueError:
                pass
        return
    m = HDR.search(s)
    if m:
        title = m.group(1)
        if run.stages and run.stages[-1].dur is None:
            run.stages[-1].dur = now - run.stages[-1].start
        sm = STAGE.match(title)
        if sm:
            run.slice = sm.group(1)
            run.stage = sm.group(2).split("  ")[0].split(" (")[0].strip()
            run.stages.append(Stage(run.slice, run.stage, now))
            run.agent_model = ""                      # set again by the next stage's first reply
            run.ctx_tokens = 0                        # fresh session per stage
            run.kv_pct = -1
        elif title.startswith(("DONE", "STOPPED")):
            run.stage = title.split(":")[0].lower()
            run.done = title
    f = FEED.match(s)
    if f:
        t = re.search(r"⚡\s*([\d.]+) tok/s", f.group(3))
        if t:
            run.last_tps = t.group(1)
    run.lines.append(s)
    if len(run.lines) > MAX_LINES:
        del run.lines[: len(run.lines) - MAX_LINES]


def on_exit(run, rc, now):
    if run.stages and run.stages[-1].dur is None:
        run.stages[-1].dur = now - run.stages[-1].start
    run.exit_code = rc


def step_states(run):
    """[(step, 'done'|'active'|'todo')] for the current slice."""
    cur = [st for st in run.stages if st.slice == run.slice]
    seen = {step_of(st.name) for st in cur}
    active = step_of(run.stage) if run.status == "running" else ""
    out = []
    for name, _ in PIPELINE:
        if name == active:
            out.append((name, "active"))
        elif name in seen:
            out.append((name, "done"))
        else:
            out.append((name, "todo"))
    return out


def speed(run, now):
    """(text, kind) for the live speed: kind is 'gen' | 'busy' | 'idle'."""
    lv = run.live
    if lv and now - lv[3] < 3 and (lv[0] == "gen" or lv[0].startswith("call:")):
        extra = f" · {lv[0][5:]}" if lv[0].startswith("call:") else ""
        return f"{lv[1]:.1f} tok/s · {lv[2]} tok{extra}", "gen"
    if lv and now - lv[3] < 600 and lv[0] == "prompt":
        return "reading prompt…", "busy"
    if lv and now - lv[3] < 600 and (lv[0] == "tool" or lv[0].startswith("tool:")):
        tool = lv[0][5:] if lv[0].startswith("tool:") else "tool"
        return f"running {tool}…", "busy"
    return (f"last {run.last_tps} tok/s" if run.last_tps else "—"), "idle"


def strip_provider(name):
    for pre in LOCAL_PROVIDERS:
        if name.startswith(pre):
            return name[len(pre):]
    return name


def model_name(run, gpu):
    am = strip_provider(run.agent_model)
    if am and gpu and gpu not in am and not gpu.startswith(("no model", "llama-swap")):
        return f"{am} (gpu: {gpu})"
    return am or gpu


def ctx_limit(name):
    """Best-effort context window for known local models (0 if unknown)."""
    s = (name or "").lower()
    if not s:
        return 0
    if "64k" in s or "bonsai2.5-27b" in s:
        return 65536
    if "qwen4-35b" in s or "inkling2-mini" in s or "128k" in s:
        return 131072
    if "96k" in s:
        return 98304
    return 0


def fmt_limit(n):
    return f"{n // 1024}K" if n and n % 1024 == 0 else fmt_tok(n)


def fmt_tok(n):
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1000:
        return f"{n / 1000:.1f}K"
    return str(n)


def stage_elapsed(run, now):
    if run.stages and run.stages[-1].dur is None and run.status == "running":
        return max(0.0, now - run.stages[-1].start)
    return None


def clock(sec):
    sec = max(0, int(sec))
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}"


def short_dur(sec):
    sec = max(0, int(sec))
    return f"{sec // 60}m{sec % 60:02d}s"


# ---------------------------------------------------------------- .pi-loop/PLAN.* files (side panel)
@dataclass
class PlanInfo:
    title: str = ""
    boxes: list = field(default_factory=list)       # [(done, text)]
    plan_review: str = ""                            # "" | "corrections" | "clean"
    blocker: str = ""
    code_review: str = ""                            # first line of .pi-loop/PLAN.review.md
    queued: list = field(default_factory=list)
    finished: int = 0
    exists: bool = False


BLANK_BLOCKER = re.compile(
    r"(?i)^[\s*_-]*(\([^)]*\)|<!--.*-->|\((none|n/?a|no blockers?)\).*|(none|n/?a|no blockers?)[.:;\s—–-]+note:.*|(none|n/?a|no blockers?|nothing|empty|nil|tbd)\b.*?)[.\s]*$"
)


def _read(p):
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def read_plan(folder="."):
    info = PlanInfo()
    state = os.path.join(folder, ".pi-loop")
    if not os.path.isdir(state):
        state = folder   # legacy root layout (or no state yet)
    plan = _read(os.path.join(state, "PLAN.md"))
    if plan:
        info.exists = True
        info.title = (plan.splitlines() or [""])[0].lstrip("# ").replace("Plan: ", "").strip()
        info.boxes = [(b != " ", t.strip()) for b, t in re.findall(r"^- \[([ xX])\] (.*)$", plan, re.M)]
        if "### REVIEW CORRECTIONS" in plan:
            info.plan_review = "corrections"
        elif "Reviewed: no corrections" in plan:
            info.plan_review = "clean"
        blk = re.search(r"^## Blockers\n(.*?)(?=^## |\Z)", plan, re.M | re.S)
        if blk:
            real = [l.strip() for l in blk.group(1).splitlines() if l.strip() and not BLANK_BLOCKER.match(l)]
            info.blocker = real[0] if real else ""
    rev = _read(os.path.join(state, "PLAN.review.md"))
    vm = re.search(r"^VERDICT:.*$", rev, re.M)
    info.code_review = vm.group(0).strip() if vm else (rev.splitlines() or [""])[0].strip()
    info.queued = [q.strip() for q in re.findall(r"^#{1,4} *Slice:? *(.*)$", _read(os.path.join(state, "PLAN.next.md")), re.M)]
    info.finished = len(glob.glob(os.path.join(state, "PLAN.done-*.md")))
    return info


def read_gpu(swap_url):
    """(model text, ok) from llama-swap's /running."""
    try:
        r = json.load(urllib.request.urlopen(f"{swap_url}/running", timeout=1))
        names = ", ".join(m["model"] for m in r.get("running", []))
        return (names or "no model loaded"), True
    except Exception:
        return "llama-swap unreachable", False


# Persistent Windows PDH GPU Dedicated VRAM reader (~0.01 ms per poll after one-time init, zero dependencies).
class _WinVRAM:
    def __init__(self):
        self._ready = False
        self._failed = False
        self._pdh = None
        self._q = None
        self._counters = []
        self._val_cls = None

    def _init(self):
        if self._ready or self._failed:
            return
        try:
            import ctypes
            from ctypes import wintypes
            pdh = ctypes.windll.pdh
            q = wintypes.HANDLE()
            if pdh.PdhOpenQueryW(None, 0, ctypes.byref(q)) != 0:
                self._failed = True
                return
            buf_len = wintypes.DWORD(0)
            pdh.PdhExpandWildCardPathW(None, r"\GPU Adapter Memory(*)\Dedicated Usage", None, ctypes.byref(buf_len), 0)
            if buf_len.value == 0:
                pdh.PdhCloseQuery(q)
                self._failed = True
                return
            buf = ctypes.create_unicode_buffer(buf_len.value)
            pdh.PdhExpandWildCardPathW(None, r"\GPU Adapter Memory(*)\Dedicated Usage", buf, ctypes.byref(buf_len), 0)
            counters = []
            for p in buf[:buf_len.value].split("\0"):
                if not p:
                    continue
                ch = wintypes.HANDLE()
                if pdh.PdhAddEnglishCounterW(q, p, 0, ctypes.byref(ch)) == 0:
                    counters.append(ch)
            if not counters:
                pdh.PdhCloseQuery(q)
                self._failed = True
                return

            class _Val(ctypes.Structure):
                _fields_ = [("CStatus", wintypes.DWORD), ("_pad", wintypes.DWORD), ("largeValue", ctypes.c_longlong)]

            self._pdh, self._q, self._counters, self._val_cls = pdh, q, counters, _Val
            self._ready = True
            atexit.register(self.close)
        except Exception:
            self._failed = True

    def close(self):
        if self._ready and self._pdh and self._q:
            try:
                self._pdh.PdhCloseQuery(self._q)
            except Exception:
                pass
            self._ready = False

    def read(self):
        self._init()
        if not self._ready:
            return ""
        try:
            import ctypes
            if self._pdh.PdhCollectQueryData(self._q) != 0:
                return ""
            mx = 0
            for ch in self._counters:
                v = self._val_cls()
                if self._pdh.PdhGetFormattedCounterValue(ch, 0x00000400, None, ctypes.byref(v)) == 0:
                    if v.largeValue > mx:
                        mx = v.largeValue
            return f"{mx / 2**30:.1f} GB" if mx > 0 else ""
        except Exception:
            return ""


_WIN_VRAM = _WinVRAM() if sys.platform == "win32" else None


def read_vram():
    """VRAM in use (GB) on Windows (PDH) or Linux (amdgpu); '' elsewhere."""
    if _WIN_VRAM is not None:
        return _WIN_VRAM.read()
    v = glob.glob("/sys/class/drm/card*/device/mem_info_vram_used")
    try:
        return f"{int(open(v[0]).read()) / 2**30:.1f} GB" if v else ""
    except (OSError, ValueError):
        return ""
