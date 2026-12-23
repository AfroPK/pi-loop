#!/usr/bin/env python3
"""pi-discord-rpc.py PARENT_PID PROJECT_DIR START_EPOCH: zero-dependency Discord Rich Presence for pi-loop.

Works with both plain `pi-loop` and `pi-loop --tui` on Windows (named pipe \\\\.\\pipe\\discord-ipc-0..9)
and Linux/macOS (UNIX domain socket). Silently idles if Discord is closed and reconnects automatically.
Reads live state from .pi-loop/PLAN.loop/.rpc.json + .pi-loop/PLAN.md checklist boxes; clears presence cleanly on exit.

Env vars:
  PI_DISCORD_CLIENT_ID  Discord Application Client ID (defaults to the public pi-loop app ID)
  PI_DISCORD_RPC=0      Disable Discord Rich Presence
"""
import json
import os
import re
import signal
import socket
import struct
import sys
import time
import uuid

# Public Discord Application ID for "pi-loop" (non-secret identifier; override via PI_DISCORD_CLIENT_ID).
DEFAULT_CLIENT_ID = "1585043891583975546"
LARGE_IMAGE_KEY = "pi-loop-bot"
LOCAL_PROVIDERS = ("openrouter/", "qwen36iq3/", "inkling/", "qwen27/", "qwen4/", "strata/", "local/")


def strip_provider(name):
    for pre in LOCAL_PROVIDERS:
        if name.startswith(pre):
            return name[len(pre):]
    return name


def pid_alive(pid):
    if pid <= 0:
        return True
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.windll.kernel32
            h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                return False
            code = wintypes.DWORD(0)
            ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
            k32.CloseHandle(h)
            return bool(ok and code.value == 259)        # STILL_ACTIVE
        except Exception:
            return True
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


class DiscordIPC:
    """Minimal stdlib-only Discord local IPC transport (Windows named pipe + POSIX UNIX socket)."""

    def __init__(self, client_id):
        self.client_id = str(client_id)
        self.connected = False
        self._sock = None
        self._handle = None
        self._k32 = None

    def connect(self):
        self.close()
        if sys.platform == "win32":
            return self._connect_win()
        return self._connect_posix()

    def _connect_win(self):
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        INVALID = wintypes.HANDLE(-1).value
        for i in range(10):
            path = f"\\\\.\\pipe\\discord-ipc-{i}"
            h = k32.CreateFileW(path, 0xC0000000, 0, None, 3, 0, None)
            if h not in (None, 0, -1, INVALID, 0xFFFFFFFF, 0xFFFFFFFFFFFFFFFF):
                self._k32 = k32
                self._handle = h
                if self._handshake():
                    self.connected = True
                    return True
                self.close()
        return False

    def _connect_posix(self):
        roots = []
        for k in ("XDG_RUNTIME_DIR", "TMPDIR", "TMP", "TEMP"):
            v = os.environ.get(k)
            if v and v not in roots:
                roots.append(v)
        if "/tmp" not in roots:
            roots.append("/tmp")
        for base in roots:
            for sub in ("", "app/com.discordapp.Discord", "snap.discord"):
                d = os.path.join(base, sub) if sub else base
                for i in range(10):
                    p = os.path.join(d, f"discord-ipc-{i}")
                    if not os.path.exists(p):
                        continue
                    try:
                        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                        s.settimeout(2.0)
                        s.connect(p)
                        self._sock = s
                        if self._handshake():
                            self.connected = True
                            return True
                        self.close()
                    except OSError:
                        self.close()
        return False

    def _write_raw(self, data):
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            written = wintypes.DWORD(0)
            ok = self._k32.WriteFile(
                wintypes.HANDLE(self._handle), ctypes.c_char_p(data), len(data), ctypes.byref(written), None
            )
            if not ok:
                raise OSError("WriteFile failed")
        else:
            self._sock.sendall(data)

    def _read_exact(self, n):
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            buf = ctypes.create_string_buffer(n)
            read = wintypes.DWORD(0)
            ok = self._k32.ReadFile(wintypes.HANDLE(self._handle), buf, n, ctypes.byref(read), None)
            if not ok or read.value < n:
                raise OSError("ReadFile failed")
            return buf.raw[: read.value]
        out = b""
        while len(out) < n:
            chunk = self._sock.recv(n - len(out))
            if not chunk:
                raise OSError("EOF")
            out += chunk
        return out

    def _drain_nonblocking(self):
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            avail = wintypes.DWORD(0)
            while self._k32.PeekNamedPipe(wintypes.HANDLE(self._handle), None, 0, None, ctypes.byref(avail), None) and avail.value >= 8:
                hdr = self._read_exact(8)
                _, length = struct.unpack("<II", hdr)
                if length > 0:
                    self._read_exact(length)
        else:
            self._sock.setblocking(False)
            try:
                while True:
                    hdr = self._sock.recv(8)
                    if len(hdr) < 8:
                        break
                    _, length = struct.unpack("<II", hdr)
                    if length > 0:
                        self._sock.recv(length)
            except OSError:
                pass
            finally:
                self._sock.settimeout(2.0)

    def _send(self, opcode, payload, expect_reply=False):
        raw = json.dumps(payload).encode("utf-8")
        frame = struct.pack("<II", opcode, len(raw)) + raw
        self._write_raw(frame)
        if expect_reply:
            hdr = self._read_exact(8)
            _, length = struct.unpack("<II", hdr)
            body = self._read_exact(length) if length > 0 else b"{}"
            return json.loads(body.decode("utf-8", errors="replace"))
        self._drain_nonblocking()
        return None

    def _handshake(self):
        try:
            resp = self._send(0, {"v": 1, "client_id": self.client_id}, expect_reply=True)
            return isinstance(resp, dict) and resp.get("evt") != "ERROR"
        except Exception:
            return False

    def set_activity(self, activity):
        if not self.connected:
            return False
        try:
            self._send(1, {
                "cmd": "SET_ACTIVITY",
                "args": {"pid": os.getpid(), "activity": activity},
                "nonce": str(uuid.uuid4()),
            })
            return True
        except Exception:
            self.close()
            return False

    def close(self):
        self.connected = False
        if self._handle is not None and self._k32 is not None:
            try:
                import ctypes
                from ctypes import wintypes
                self._k32.CloseHandle(wintypes.HANDLE(self._handle))
            except Exception:
                pass
            self._handle = None
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None


def read_boxes(folder):
    try:
        p = os.path.join(folder, ".pi-loop", "PLAN.md")
        if not os.path.exists(p):
            p = os.path.join(folder, "PLAN.md")   # legacy root layout
        txt = open(p, encoding="utf-8", errors="replace").read()
    except OSError:
        return 0, 0
    boxes = re.findall(r"^- \[([ xX])\] ", txt, re.M)
    if not boxes:
        return 0, 0
    return sum(1 for b in boxes if b != " "), len(boxes)


def build_activity(folder, t0, rpc_state):
    proj = rpc_state.get("folder") or os.path.basename(os.path.abspath(folder)) or "project"
    sl = str(rpc_state.get("slice") or "").strip()
    stage = str(rpc_state.get("stage") or "starting").strip()
    turns = int(rpc_state.get("turns") or 0)
    action = str(rpc_state.get("action") or "").strip()
    model = strip_provider(str(rpc_state.get("model") or "").strip())
    tps = str(rpc_state.get("tps") or "").strip()

    # Line 1 (details): project folder + slice + active stage
    det_parts = [proj]
    if sl and sl != "-":
        det_parts.append(f"Slice {sl}")
    if stage:
        det_parts.append(stage)
    details = " · ".join(det_parts)[:128]

    # Line 2 (state): live turn counter + current action/tool + .pi-loop/PLAN.md checklist progress
    st_parts = []
    if turns > 0:
        st_parts.append(f"Turn {turns}")
    if action:
        st_parts.append(action)
    done, total = read_boxes(folder)
    if total > 0:
        st_parts.append(f"{done}/{total} boxes")
    state = (" · ".join(st_parts) if st_parts else "running local AI")[:128]

    tip_parts = []
    if model:
        tip_parts.append(model)
    if tps:
        tip_parts.append(f"{tps} tok/s")
    large_text = (" · ".join(tip_parts) if tip_parts else "pi-loop local AI")[:128]

    return {
        "details": details,
        "state": state,
        "timestamps": {"start": int(rpc_state.get("t0") or t0)},
        "assets": {
            "large_image": LARGE_IMAGE_KEY,
            "large_text": large_text,
        },
    }


def load_rpc_state(folder):
    p = os.path.join(folder, ".pi-loop", "PLAN.loop", ".rpc.json")
    if not os.path.exists(p):
        p = os.path.join(folder, "PLAN.loop", ".rpc.json")   # legacy root layout
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return {}


def main():
    if os.environ.get("PI_DISCORD_RPC", "1") in ("0", "false", "off", "no"):
        return 0
    client_id = os.environ.get("PI_DISCORD_CLIENT_ID") or DEFAULT_CLIENT_ID
    if not client_id:
        return 0

    ppid = os.getppid() if sys.platform == "win32" else (
        int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 0
    )
    folder = sys.argv[2] if len(sys.argv) > 2 else os.getcwd()
    t0 = int(float(sys.argv[3])) if len(sys.argv) > 3 else int(time.time())
    once = "--once" in sys.argv
    alive_file = os.path.join(folder, ".pi-loop", "PLAN.loop", ".rpc.alive")
    if not os.path.exists(alive_file):
        legacy_alive = os.path.join(folder, "PLAN.loop", ".rpc.alive")
        if os.path.exists(legacy_alive):
            alive_file = legacy_alive
    use_alive = os.path.exists(alive_file)

    stop = False

    def _on_sig(*_):
        nonlocal stop
        stop = True

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _on_sig)
        except Exception:
            pass

    ipc = DiscordIPC(client_id)
    last_payload = None
    last_send = 0.0
    last_try = 0.0

    try:
        while not stop:
            if use_alive and not os.path.exists(alive_file):
                break
            if ppid and not pid_alive(ppid):
                break
            now = time.time()
            if not ipc.connected and now - last_try >= 5.0:
                last_try = now
                if ipc.connect():
                    last_payload = None  # force fresh push after reconnect
            if ipc.connected:
                act = build_activity(folder, t0, load_rpc_state(folder))
                if act != last_payload and (now - last_send >= 4.0 or last_payload is None):
                    if ipc.set_activity(act):
                        last_payload = act
                        last_send = now
                if once:
                    time.sleep(1.0)
                    break
            elif once:
                return 1
            time.sleep(1.5)
    finally:
        if ipc.connected:
            ipc.set_activity(None)
        ipc.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
