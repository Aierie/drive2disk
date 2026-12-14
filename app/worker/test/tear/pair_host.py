"""Host for test/tear/pair.tear.ts: one machine with no token, pairing. Its runs are real processes of the real
connect.py (pair_machine.py: mounting, installing and the guard stood in for, sleeps shortened), against a stand-in
service at the HTTP boundary that answers /r/pair, /r/status, /r/connect and /r/release as src/access.ts does for a
pairing: pending (401 pair-pending, with its ID), approved (the secret is a one-time code), used (401 enrol-used),
expired (401 pair-expired). Root only, as reader_host.py.

One JSON object per line on stdin, one answer per line on stdout. Actions:
  agent      the command run by an agent's tool: no terminal; the answer is its output and exit code, and what ran
             on the machine the moment it ended (the waiter, the pairing file)
  agent2     two such runs at once (an agent that retries, two tools)
  term       the command at a terminal (a real pty), left running; its output is read as it comes
  term2      two such runs at once
  trouble    the service's next four answers to the machine's pairing are trouble: 503, a proxy's page, a dropped
             connection, a 200 that is not JSON
  ctrlc      Ctrl-C at the newest terminal run still running
  approve    the person approves an ID they were shown (which: "newest" or "oldest" of those shown)
  expire     ten minutes pass at the service: every pairing still waiting expires
  reboot     the machine restarts: every process of it is killed (the files stay)
  wait       a little time passes (the waiter asks a few times); the IDs the service was asked about are recorded
  observe    the facts: waiter processes, terminal runs, the service's pairings and sessions, the machine's state

TEAR_BUG plants a bug (the model must fail): no-lock (waiter_running always says no waiter runs)."""
import contextlib, hashlib, http.server, importlib.machinery, importlib.util, io, json, os, pty, re, select, shutil, signal, subprocess, sys, tempfile, threading, time

R = os.environ.get("READER_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "reader")
MACHINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pair_machine.py")
BUG = os.environ.get("TEAR_BUG", "")
NOBODY = 65534
FOLDERS = {"fa": {"title": "docs", "kind": "drive", "writable": False}}
WAIT_S = float(os.environ.get("TEAR_WAIT_S") or "1.2")
LOCK = threading.Lock()


class Service:
    def __init__(self):
        self.pairs = {}        # id -> {hash, state: pending|approved|used|expired, session}
        self.sessions = {}     # name -> {kh, vh, end}
        self.asked = set()     # pairing IDs asked about (any request with that pairing's secret) since the last wait
        self.answered = set()  # ...and given a real answer (not trouble) since the last wait
        self.n = 0
        self.trouble = 0
        self.key_connects = 0  # /r/connect by key (a renewal: only a run asked for it)
        self.runs_connected = 0  # runs started once the machine connected or a pairing of it was approved (each may renew by key)

    def pair_by_hash(self, h):
        return next((i for i, p in self.pairs.items() if p["hash"] == h), None)

    def folders(self, s=None):
        return [{"key": k, "title": f["title"], "ready": True, "state": "ready", "kind": f["kind"], "writable": False,
                 **({} if s is None else {"live": self.sessions[s]["end"] is None})} for k, f in FOLDERS.items()]


SVC = Service()


class Refused(Exception):
    def __init__(self, status, code, error, nxt, **extra):
        self.status, self.body = status, {"code": code, "error": error, "next": nxt, **extra}


BODY = {"kind": "reader", "name": "t", "token_id": "tid1", "ends_at": None, "keys": 1, "access": "grant", "renews": True}


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def answer(self, status, body):
        b = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def who(self):
        """("code", pairing id) for an approved pairing's secret; ("key", sessions) for a machine key. As access.ts who()."""
        t = self.headers.get("x-drive2disk-token")
        if t:
            pid = SVC.pair_by_hash(hashlib.sha256(t.encode()).hexdigest())
            if pid is None:
                raise Refused(401, "unknown", "This token is not recognised.", "Copy the whole command from the admin page.")
            SVC.asked.add(pid)
            SVC.answered.add(pid)
            p = SVC.pairs[pid]
            if p["state"] == "pending":
                raise Refused(401, "pair-pending", f"Pairing {pid} has not been approved yet.", "Approve it; the machine connects by itself once it is.", pairing=pid)
            if p["state"] == "expired":
                raise Refused(401, "pair-expired", f"Pairing {pid} expired before it was approved.", "Run the command again for a new pairing ID.")
            if p["state"] == "used":
                raise Refused(401, "enrol-used", "This one-time code was already used to connect a machine.", "Run `sudo drive2disk reconnect` here.", token_id="tid1")
            return "code", pid
        k = self.headers.get("x-drive2disk-key")
        if k:
            hs = [hashlib.sha256(x.strip().encode()).hexdigest() for x in k.split(",") if x.strip()]
            ss = [s for h in hs for s, x in SVC.sessions.items() if x["kh"] == h]
            if not ss:
                raise Refused(401, "key-unknown", "This machine's key is not recognised.", "Run the command again on this machine.")
            return "key", ss
        raise Refused(401, "missing", "No token was sent.", "Run the command again.")

    def trouble(self):
        """One answer of trouble, if the model asked for it (only to a pairing's secret: what the waiter asks with)."""
        t = self.headers.get("x-drive2disk-token")
        if not SVC.trouble or not t:
            return False
        pid = SVC.pair_by_hash(hashlib.sha256(t.encode()).hexdigest())
        if pid:                                   # asked about it, even if the answer was trouble
            SVC.asked.add(pid)
        SVC.trouble -= 1
        kind = SVC.trouble % 4
        if kind == 3:
            self.answer(503, {"code": "busy", "error": "The service is busy.", "next": "Try again in a minute."})
        elif kind == 2:
            b = b"<html>502 Bad Gateway</html>"
            self.send_response(502)
            self.send_header("content-length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        elif kind == 1:
            self.close_connection = True          # nothing answered: the client sees the connection dropped
        else:
            b = b"not json"
            self.send_response(200)
            self.send_header("content-length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        return True

    def do_GET(self):
        with LOCK:
            if self.trouble():
                return
            try:
                by, x = self.who()
                if by == "code":
                    return self.answer(200, {**BODY, "folders": SVC.folders()})
                s = x[0]
                over = SVC.sessions[s]["end"] is not None
                return self.answer(200, {**BODY, "session": "ended" if over else "live", "expires_at": "2026-12-20T00:00:00Z", "expires_in_s": 400000,
                                         **({"ended_reason": SVC.sessions[s]["end"]} if over else {}), "folders": SVC.folders(s)})
            except Refused as e:
                return self.answer(e.status, e.body)

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        with LOCK:
            try:
                if self.path == "/r/pair":
                    SVC.n += 1
                    pid = f"P{SVC.n}"
                    SVC.pairs[pid] = {"hash": body["hash"], "state": "pending", "session": None}
                    return self.answer(200, {"pairing": pid, "expires_in_s": 600})
                by, x = self.who()
                if self.path == "/r/release":
                    mine = set(x) if by == "key" else set()
                    ended = [s for s in body.get("sessions", []) if s in mine]
                    for s in ended:
                        SVC.sessions[s]["end"] = SVC.sessions[s]["end"] or "released"
                    return self.answer(200, {"ended": ended})
                if self.path != "/r/connect":
                    return self.answer(404, {})
                if by == "key" and not [s for s in x if SVC.sessions[s]["end"] is None]:
                    raise Refused(403, "session-ended", "This machine's access was ended.", "Run the command again on this machine.")
                s = body["session"]
                if s in SVC.sessions:
                    raise Refused(409, "session-used", "This session name was used before.", "Run the command again.")
                ended = [r for r in body.get("replaces", []) if r in SVC.sessions and SVC.sessions[r]["end"] is None]
                for r in ended:
                    SVC.sessions[r]["end"] = "replaced"
                SVC.sessions[s] = {"kh": body["key_hash"], "vh": body["view_hash"], "end": None}
                if by == "code":
                    SVC.pairs[x].update(state="used", session=s)
                else:
                    SVC.key_connects += 1
                return self.answer(200, {"kind": "reader", "name": "t", "token_id": "tid1", "route": "native", "region": "r", "session": s, "keyed": True,
                                         "ended": ended, "expires_at": "2026-12-20T00:00:00Z", "expires_in_s": 400000,
                                         "folders": [{**f, "disk": "d-" + f["key"], "mountToken": "mt"} for f in SVC.folders()]})
            except Refused as e:
                return self.answer(e.status, e.body)


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()

HOME = tempfile.mkdtemp(prefix="tear-pair-home-", dir="/var/tmp")
STORE = os.path.join(tempfile.mkdtemp(prefix="tear-pair-stores-", dir="/var/tmp"), "s")
os.makedirs(STORE, mode=0o711)
os.chmod(os.path.dirname(STORE), 0o711)
os.chown(HOME, NOBODY, NOBODY)
os.environ.pop("SUDO_UID", None)
ENV = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "DRIVE2DISK_HOME": HOME, "DRIVE2DISK_STORE": STORE,
       "DRIVE2DISK_BASE": f"http://127.0.0.1:{srv.server_address[1]}", "DRIVE2DISK_GUARD_EVERY": "1",
       "DRIVE2DISK_CLI": os.path.join(R, "drive2disk-cli.py"), "TEAR_TIME_SCALE": os.environ.get("TEAR_TIME_SCALE") or "0.05",
       **({"READER_DIR": os.environ["READER_DIR"]} if os.environ.get("READER_DIR") else {})}
if BUG == "no-lock":
    ENV["TEAR_BUG"] = BUG
os.environ.update(ENV)
loader = importlib.machinery.SourceFileLoader("drive2disk_cli", os.path.join(R, "drive2disk-cli.py"))
spec = importlib.util.spec_from_loader("drive2disk_cli", loader)
cli = importlib.util.module_from_spec(spec)
with contextlib.redirect_stdout(io.StringIO()):
    loader.exec_module(cli)
PAIRING = os.path.join(cli.CONF, "pairing.json")

SHOWN = []          # pairing IDs shown to the person, in order (from every run's output)
TERMS = []          # terminal runs: {proc, buf, code, stopped}


def note_shown(text):
    for pid in re.findall(r"Pairing ID: (P\d+)|waiting for pairing (P\d+)", text):
        pid = pid[0] or pid[1]
        if pid not in SHOWN:
            SHOWN.append(pid)


def procs():
    """This machine's processes of the model (pair_machine.py runs whose home is this one): (pid, waiter?)."""
    out = []
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            cmd = open(f"/proc/{d}/cmdline", "rb").read().split(b"\0")
            if not any(c.endswith(b"pair_machine.py") for c in cmd):
                continue
            env = dict(x.split(b"=", 1) for x in open(f"/proc/{d}/environ", "rb").read().split(b"\0") if b"=" in x)
            stat = open(f"/proc/{d}/stat").read().rsplit(")", 1)[1].split()
        except (OSError, ValueError):
            continue
        if env.get(b"DRIVE2DISK_HOME") == HOME.encode() and stat[0] != "Z":
            out.append((int(d), env.get(b"DRIVE2DISK_WAIT") == b"1", int(stat[1])))
    # A fork of a run (drive2disk-cli.py as_user writes in the person's home from a forked child) shows the same
    # command line and environment: it is part of that run, not a run or a waiter of its own. A waiter a run started
    # is that run's child too, but not a fork: the run is not a waiter, the child is.
    kind = {p: w for p, w, _ in out}
    return [(p, w) for p, w, pp in out if kind.get(pp) != w]


def waiters():
    return [p for p, w in procs() if w]


def pairing_file():
    try:
        return json.load(open(PAIRING)).get("pairing")
    except (OSError, ValueError):
        return None


def agent_run():
    with LOCK:
        SVC.trouble = 0                       # trouble is while the waiter waits; a new run is told what the service says
        SVC.runs_connected += connected() or any(p["state"] in ("approved", "used") for p in SVC.pairs.values())   # it may renew by key
    r = subprocess.run([sys.executable, "-I", MACHINE], env=ENV, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, timeout=60, cwd="/")
    text = r.stdout.decode(errors="replace")
    return {"code": r.returncode, "out": [l for l in text.splitlines() if l.strip()], "raw": text}


def after(run):
    """What was true the moment a run ended."""
    with LOCK:
        note_shown(run.pop("raw"))
        return {**run, "waiters": len(waiters()), "pairing_file": pairing_file(), "connected": connected(),
                "pending": [i for i, p in SVC.pairs.items() if p["state"] == "pending"]}


def term_run(settle=True):
    with LOCK:
        SVC.trouble = 0                       # trouble is while the waiter waits; a new run is told what the service says
        SVC.runs_connected += connected() or any(p["state"] in ("approved", "used") for p in SVC.pairs.values())   # it may renew by key
    master, slave = pty.openpty()
    p = subprocess.Popen([sys.executable, "-I", MACHINE], env=ENV, stdin=slave, stdout=slave, stderr=slave, cwd="/", start_new_session=True)
    os.close(slave)
    t = {"proc": p, "buf": b"", "code": None, "stopped": False, "fd": master}

    def pump():
        while True:
            try:
                r, _, _ = select.select([master], [], [], 0.2)
                if r:
                    b = os.read(master, 4096)
                    if not b:
                        break
                    t["buf"] += b
                elif p.poll() is not None:
                    break
            except OSError:
                break
        p.wait()
        t["code"] = p.returncode
        os.close(master)
    threading.Thread(target=pump, daemon=True).start()
    TERMS.append(t)
    end = time.time() + (3 if settle else 0)                    # the person reads what it shows first: its pairing ID, or its end
    while time.time() < end and t["code"] is None and b"Waiting for the approval" not in t["buf"]:
        time.sleep(0.05)
    return {"term": len(TERMS) - 1, "out": [l for l in t["buf"].decode(errors="replace").splitlines() if l.strip()][:30]}


def connected():
    try:                                     # not cli.read_state(): it waits 5 s for a state that is not there yet
        st = json.load(open(os.path.join(cli.CONF, "state.json")))
    except (OSError, ValueError):
        st = {}
    s = st.get("session")
    return bool(s and s in SVC.sessions and SVC.sessions[s]["end"] is None and st.get("folders"))


def observe():
    with LOCK:
        terms = []
        for i, t in enumerate(TERMS):
            text = t["buf"].decode(errors="replace")
            note_shown(text)
            terms.append({"i": i, "running": t["code"] is None, "code": t["code"], "stopped": t["stopped"],
                          "tail": [l for l in text.splitlines() if l.strip()][-4:]})
        try:
            exit_file = int(open(os.path.join(cli.CONF, "pairing.exit")).read().strip())
        except (OSError, ValueError):
            exit_file = None
        try:
            log = [l for l in open(os.path.join(cli.CONF, "pairing.log"), errors="replace").read().splitlines() if l.strip()][-3:]
        except OSError:
            log = []
        return {"waiters": len(waiters()), "procs": len(procs()), "terms": terms, "connected": connected(), "waiter_exit": exit_file, "waiter_log": log,
                "key_connects": SVC.key_connects, "runs_connected": SVC.runs_connected,
                "pairs": {i: p["state"] for i, p in SVC.pairs.items()}, "asked": sorted(SVC.asked), "answered": sorted(SVC.answered), "shown": list(SHOWN),
                "pairing_file": pairing_file()}


def act(a):
    op = a["op"]
    if op == "agent":
        return after(agent_run())
    if op == "agent2":
        res = [None, None]
        ts = [threading.Thread(target=lambda i=i: res.__setitem__(i, agent_run())) for i in (0, 1)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        return {"runs": [after(r) for r in res]}
    if op == "term":
        return term_run()
    if op == "term2":
        a, b = term_run(False), term_run(False)
        end = time.time() + 3
        while time.time() < end and any(t["code"] is None and b"Waiting for the approval" not in t["buf"] for t in TERMS[-2:]):
            time.sleep(0.05)
        return {"terms": [{"term": i, "out": [l for l in TERMS[i]["buf"].decode(errors="replace").splitlines() if l.strip()][:30]} for i in (a["term"], b["term"])]}
    if op == "trouble":
        with LOCK:
            SVC.trouble = 4
        return {}
    if op == "ctrlc":
        for t in reversed(TERMS):
            if t["code"] is None:
                t["stopped"] = True
                os.kill(t["proc"].pid, signal.SIGINT)
                break
        time.sleep(0.3)
        return {}
    if op == "approve":
        with LOCK:
            note_shown("".join(t["buf"].decode(errors="replace") for t in TERMS))
            if not SHOWN:
                return {"approved": None}
            pid = SHOWN[-1] if a.get("which") == "newest" else SHOWN[0]
            p = SVC.pairs.get(pid)
            if p and p["state"] == "pending":
                p["state"] = "approved"
                return {"approved": pid}
            return {"approved": None, "not_pending": pid}
    if op == "expire":
        with LOCK:
            for p in SVC.pairs.values():
                if p["state"] == "pending":
                    p["state"] = "expired"
        return {}
    if op == "reboot":
        for pid, _ in procs():
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)
        for t in TERMS:
            if t["code"] is None:
                t["stopped"] = True
                with contextlib.suppress(OSError):
                    t["proc"].kill()
        end = time.time() + 3
        while procs() and time.time() < end:
            time.sleep(0.05)
        return {"left": len(procs())}
    if op == "wait":
        with LOCK:
            SVC.asked.clear()
            SVC.answered.clear()
        time.sleep(WAIT_S)
        return {}
    if op == "observe":
        return observe()
    raise ValueError(op)


def cleanup():
    for pid, _ in procs():
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGKILL)
    for t in TERMS:
        with contextlib.suppress(OSError):
            t["proc"].kill()
    srv.shutdown()
    shutil.rmtree(HOME, ignore_errors=True)
    shutil.rmtree(os.path.dirname(STORE), ignore_errors=True)


signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
try:
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            out = act(json.loads(line))
        except Exception as e:
            out = {"error": f"{type(e).__name__}: {e}"}
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()
finally:
    cleanup()
