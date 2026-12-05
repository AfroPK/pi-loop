"""Domain state for pi-loop-tui: what the run is doing, parsed from pi-loop's output and the PLAN.* files.
No curses and no drawing in here; every function that needs the time takes `now`."""
import glob
import json
import os
import re
import urllib.request
from dataclasses import dataclass, field

HDR = re.compile(r"══ (.*?)\s+\(total (\d+)m(\d+)s\)")
FEED = re.compile(r"^\s*(\d+:\d\d) \[([^\]]+)\] (.*)$")
STAGE = re.compile(r"slice (\d+): (.+)$")
MAX_LINES = 20000                                   # ring buffer for the feed

# The four steps of a slice, in order, and which stage titles belong to each.
PIPELINE = [("plan", "plan"), ("review", "review"), ("exec", "exec"), ("code review", "code review")]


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
    s = raw.rstrip("\n")
    if run.first_output is None:
        run.first_output = now
    if s.startswith("\x1emodel "):                    # model the current agent calls (from pi-feed)
        p = s.split()
        if len(p) >= 3:
            run.agent_model = p[2]
        return
    if s.startswith("\x1elive "):                     # live rate from pi-feed, not shown in the feed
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
        extra = f" · writing {lv[0][5:]} call" if lv[0].startswith("call:") else ""
        return f"{lv[1]:.1f} tok/s · {lv[2]} tok{extra}", "gen"
    if lv and now - lv[3] < 600 and lv[0] == "prompt":
        return "reading prompt…", "busy"
    if lv and now - lv[3] < 600 and lv[0] == "tool":
        return "running a tool…", "busy"
    return (f"last {run.last_tps} tok/s" if run.last_tps else "—"), "idle"


def model_name(run, gpu):
    am = run.agent_model
    if am.startswith("openrouter/"):
        am = am.split("/", 1)[1]
    if am and gpu and gpu not in am and not gpu.startswith(("no model", "llama-swap")):
        return f"{am} (gpu: {gpu})"
    return am or gpu


def clock(sec):
    sec = max(0, int(sec))
    return f"{sec // 3600}:{sec // 60 % 60:02d}:{sec % 60:02d}"


def short_dur(sec):
    sec = max(0, int(sec))
    return f"{sec // 60}m{sec % 60:02d}s"


# ---------------------------------------------------------------- PLAN.* files (side panel)
@dataclass
class PlanInfo:
    title: str = ""
    boxes: list = field(default_factory=list)       # [(done, text)]
    plan_review: str = ""                            # "" | "corrections" | "clean"
    blocker: str = ""
    code_review: str = ""                            # first line of PLAN.review.md
    queued: list = field(default_factory=list)
    finished: int = 0
    exists: bool = False


BLANK_BLOCKER = re.compile(r"(?i)^[\s*_-]*(\([^)]*\)|<!--.*-->|(none|n/?a|no blockers?|nothing|empty|nil|tbd)\b.*?)[.\s]*$")


def _read(p):
    try:
        return open(p, encoding="utf-8", errors="replace").read()
    except OSError:
        return ""


def read_plan(folder="."):
    info = PlanInfo()
    plan = _read(os.path.join(folder, "PLAN.md"))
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
    info.code_review = (_read(os.path.join(folder, "PLAN.review.md")).splitlines() or [""])[0].strip()
    info.queued = [q.strip() for q in re.findall(r"^#{1,4} *Slice:? *(.*)$", _read(os.path.join(folder, "PLAN.next.md")), re.M)]
    info.finished = len(glob.glob(os.path.join(folder, "PLAN.done-*.md")))
    return info


def read_gpu(swap_url):
    """(model text, ok) from llama-swap's /running."""
    try:
        r = json.load(urllib.request.urlopen(f"{swap_url}/running", timeout=1))
        names = ", ".join(m["model"] for m in r.get("running", []))
        return (names or "no model loaded"), True
    except Exception:
        return "llama-swap unreachable", False


def read_vram():
    """VRAM in use (GB) on Linux amdgpu; '' elsewhere."""
    v = glob.glob("/sys/class/drm/card*/device/mem_info_vram_used")
    try:
        return f"{int(open(v[0]).read()) / 2**30:.1f} GB" if v else ""
    except (OSError, ValueError):
        return ""
