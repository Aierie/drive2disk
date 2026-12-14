"""Host for test/tear/reader.tear.ts: the real reader (connect.py and drive2disk-cli.py) on one machine, against a
stand-in service at the HTTP boundary (a local server answering /r/status, /r/connect and /r/release as src/access.ts
does) and stand-in mounts (plain folders; Archil "deleting the user" makes one unreadable). Root only: the reader
writes in the person's home as the person (a home owned by nobody), as reader-cut.py does.

One JSON object per line on stdin, one answer per line on stdout. Actions:
  paste        the one command from the admin page (with the token)
  reconnect    `sudo drive2disk reconnect` (no token: the keys this machine holds)
  end          the admin Ends this machine's session (the one in its state)
  rmspace      the admin deletes the shared space
  revoke       the admin revokes the token
  reconcile    Archil catches up: credentials no row justifies stop working (their mounts become unreadable)
  guard        one check of the guard (guard_once), as the background guard does every 15 s
  observe      `drive2disk status` as root, ~/drive as it is, and the truth (facts, not expected words)

TEAR_BUG=keep-notice plants a bug: a connect that mounts everything again leaves an old ACCESS-ENDED.txt (finding 3
of results/journey.md). READER_DIR runs another copy of the reader (an older commit's)."""
import contextlib, hashlib, signal, http.server, importlib.machinery, importlib.util, io, json, os, re, shutil, sys, tempfile, threading

R = os.environ.get("READER_DIR") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "reader")
BUG = os.environ.get("TEAR_BUG", "")
NOBODY = 65534
TOKEN = "dsr_" + "m" * 43                 # the model's own token: not a secret, valid only against this stand-in
NEXT_REVOKED = "Ask the admin for a new reader token; this one cannot be turned back on."
FOLDERS = {"fa": {"title": "docs", "kind": "drive", "writable": False}, "sp": {"title": "team", "kind": "space", "writable": True}}


class Service:
    """What src/access.ts keeps, for one reader token: revoked or not, the granted folders, and each named session
    (its key hashes, the folders it was handed credentials for, why it ended)."""
    def __init__(self):
        self.revoked = False
        self.granted = dict(FOLDERS)
        self.sessions = {}                # name -> {kh, vh, creds: set, end: None | reason}
        self.last = None                  # the session the last connect handed out (whose folders native_mount mounts)

    def holds(self, s):
        """The folders session s holds a justified credential for now (sessionStatus: justified() on its rows)."""
        x = self.sessions.get(s)
        if self.revoked or not x or x["end"]:
            return set()
        return {k for k in x["creds"] if k in self.granted}

    def folder(self, k, s=None):
        f = self.granted[k]
        out = {"key": k, "title": f["title"], "ready": True, "state": "ready", "kind": f["kind"]}
        if s is None:
            return {**out, "writable": f["writable"]}
        mine = self.holds(s)
        return {**out, "live": k in mine, "writable": k in mine and f["writable"]}

    def by_keys(self, header, field):
        hs = [hashlib.sha256(k.strip().encode()).hexdigest() for k in header.split(",") if k.strip()]
        return [s for h in hs for s, x in self.sessions.items() if x[field] == h]


SVC = Service()


class Refused(Exception):
    def __init__(self, status, code, error, nxt):
        self.status, self.body = status, {"code": code, "error": error, "next": nxt}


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
        """(by, session): by "token", or by "key"/"view" with that key's session. Refused as access.ts refuses."""
        if SVC.revoked:
            raise Refused(403, "revoked", 'This reader token ("t") was revoked by the admin on 2026-12-12.', NEXT_REVOKED)
        if self.headers.get("x-drive2disk-token") == TOKEN:
            return "token", None
        for h, field in (("x-drive2disk-key", "kh"), ("x-drive2disk-view", "vh")):
            if self.headers.get(h):
                ss = SVC.by_keys(self.headers[h], field)
                if not ss:
                    raise Refused(401, "key-unknown", "This machine's key is not recognised.", "Run the one command from the admin page again on this machine.")
                return field, ss
        raise Refused(401, "unknown", "This token is not recognised.", "Copy the whole command from the admin page.")

    def do_GET(self):
        try:
            by, ss = self.who()
            body = {"kind": "reader", "name": "t", "token_id": "tid1", "ends_at": None, "keys": 1}
            if by == "token":
                return self.answer(200, {**body, "folders": [SVC.folder(k) for k in SVC.granted]})
            s = ss[0]
            x = SVC.sessions[s]
            over = x["end"] is not None
            return self.answer(200, {**body, "session": "ended" if over else "live", "expires_at": "2026-12-15T00:00:00Z", "expires_in_s": 172800,
                                     **({"ended_reason": x["end"]} if over else {}), "folders": [SVC.folder(k, s) for k in SVC.granted]})
        except Refused as e:
            return self.answer(e.status, e.body)

    def do_POST(self):
        n = int(self.headers.get("content-length") or 0)
        body = json.loads(self.rfile.read(n) or b"{}")
        try:
            by, ss = self.who()
            if self.path == "/r/release":
                mine = set(ss) if by != "token" else set(SVC.sessions)
                ended = [s for s in body.get("sessions", []) if s in mine]
                for s in ended:
                    SVC.sessions[s]["end"] = SVC.sessions[s]["end"] or "released"
                return self.answer(200, {"ended": ended})
            if self.path != "/r/connect":
                return self.answer(404, {})
            if by == "kh":                  # a reconnect by key: renews a live session of these keys, else refused for good
                live = [s for s in ss if SVC.sessions[s]["end"] is None]
                if not live:
                    raise Refused(403, "session-ended", "This machine's access was ended (by the admin, or by a newer run of the command), so its key no longer renews it.",
                                  "Run the one command from the admin page again on this machine: the token still works.")
            if not SVC.granted:
                raise Refused(403, "no-folders", "This token has no folders (they were removed).", "Ask the admin to create a token with the folders you need.")
            s = body["session"]
            if s in SVC.sessions:
                raise Refused(409, "session-used", "This session name was used before.", "Run the command again.")
            ended = [r for r in body.get("replaces", []) if r in SVC.sessions and SVC.sessions[r]["end"] is None]
            for r in ended:
                SVC.sessions[r]["end"] = "replaced"
            SVC.sessions[s] = {"kh": body["key_hash"], "vh": body["view_hash"], "creds": set(SVC.granted), "end": None}
            SVC.last = s
            return self.answer(200, {"kind": "reader", "name": "t", "token_id": "tid1", "route": "native", "region": "r", "session": s, "keyed": True,
                                     "ended": ended, "expires_at": "2026-12-15T00:00:00Z", "expires_in_s": 172800,
                                     "folders": [{**SVC.folder(k), "disk": "d-" + k, "mountToken": "mt"} for k in SVC.granted]})
        except Refused as e:
            return self.answer(e.status, e.body)


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()

# A fresh machine: the person's home (nobody's), root's store, as reader-cut.py's fresh().
HOME = tempfile.mkdtemp(prefix="tear-home-", dir="/var/tmp")
STORE = os.path.join(tempfile.mkdtemp(prefix="tear-stores-", dir="/var/tmp"), "s")
os.makedirs(STORE, mode=0o711)
os.chmod(os.path.dirname(STORE), 0o711)
os.chown(HOME, NOBODY, NOBODY)
os.environ.pop("SUDO_UID", None)
os.environ.update({"DRIVE2DISK_HOME": HOME, "DRIVE2DISK_STORE": STORE, "DRIVE2DISK_BASE": f"http://127.0.0.1:{srv.server_address[1]}",
                   "DRIVE2DISK_GUARD_EVERY": "1", "DRIVE2DISK_CLI": os.path.join(R, "drive2disk-cli.py")})
loader = importlib.machinery.SourceFileLoader("con", os.path.join(R, "connect.py"))
spec = importlib.util.spec_from_loader("con", loader)
con = importlib.util.module_from_spec(spec)
with contextlib.redirect_stdout(io.StringIO()):
    loader.exec_module(con)
cli = con.ds
os.makedirs(cli.MNT, mode=0o711, exist_ok=True)

# Only what has no stand-in here: the routes (native: plain folders as mounts), installing programs, guard processes.
MOUNTS = {}                               # mount point -> (session, folder key)


def native_mount(f, region, mnt):
    os.makedirs(mnt, exist_ok=True)
    with open(os.path.join(mnt, "a.txt"), "w") as fh:
        fh.write("synthetic\n")
    MOUNTS[mnt] = (SVC.last, f["key"])
    return True, None


con.native_ready, con.s3_ready, con.native_mount = (lambda: True), (lambda: False), native_mount
con.install_program = con.install_connect = lambda dest: None
con.legacy_found = lambda: []
con.time.sleep = lambda s: None
cli.stop_guards = lambda: None
cli.start_guard = lambda store_held=False: True
if BUG == "keep-notice":
    _rm = cli._remove_note
    cli._remove_note = lambda p: True if p.endswith("ACCESS-ENDED.txt") else _rm(p)


def reconcile():
    """Archil catches up with the rows: a mount whose credential no row justifies stops working."""
    for mnt, (s, k) in MOUNTS.items():
        if k not in SVC.holds(s) and os.path.isdir(mnt) and not os.path.islink(mnt):
            shutil.rmtree(mnt)
            os.symlink("/nonexistent/archil-user-deleted", mnt)


SESS = {}


def norm(text):
    """Stable text for replay: session names in order of first sight, times, temporary paths."""
    text = text.replace(HOME, "~").replace(STORE, "<store>")
    text = re.sub(r"\d{4}-\d\d-\d\d \d\d:\d\d(:\d\d)? UTC", "<time>", text)
    for s in SVC.sessions:
        SESS.setdefault(s, f"S{len(SESS) + 1}")
        text = text.replace(s, SESS[s])
    return [l for l in text.splitlines() if l.strip()]


def run(fn):
    buf = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        try:
            r = fn()
            code = r if isinstance(r, int) else 0
        except SystemExit as e:
            code = e.code if isinstance(e.code, int) else 1
    return {"code": code, "out": norm(buf.getvalue())}


def connect(token):
    con.TOKEN, con.RENEW, con.TID, con.FALLBACK, con.LIVE_KEY = token, False, None, None, None
    return run(con.main)


def guard():
    def once():
        with cli.store_locked():
            cur = cli.read_state()
            if not cli.guarded(cur):
                return 0
            cli.guard_once(cur)
        return 0
    return run(once)


def observe():
    st = cli.read_state()
    status = run(lambda: cli.cmd_status(cli.state()))
    drive = {}
    d = cli.DRIVE
    for n in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        p = os.path.join(d, n)
        if os.path.islink(p):
            drive[n] = "link:" + ("readable" if cli.readable(p)[0] else "unreadable")
        elif os.path.isfile(p):
            drive[n] = "notice" if cli.is_notice(p) else "file"
        else:
            drive[n] = "other"
    s = (st or {}).get("session")
    x = SVC.sessions.get(s) if s else None
    holds = SVC.holds(s) if s else set()
    folders = (st or {}).get("folders", [])
    usable = [f["title"] for f in folders if not f.get("cut") and f["key"] in holds and os.path.isdir(f["mnt"]) and not os.path.islink(f["mnt"])
              and os.path.islink(f["dir"]) and cli.readable(f["dir"])[0]]
    readme = open(os.path.join(d, "README.md")).read() if os.path.isfile(os.path.join(d, "README.md")) else ""
    return {"status": status, "drive": drive, "readme_names": [t["title"] for t in FOLDERS.values() if f'"{t["title"]}"' in readme or f"Here: " in readme],
            "truth": {"revoked": SVC.revoked, "granted": [SVC.granted[k]["title"] for k in SVC.granted],
                      "session": None if not s else ("ended:" + x["end"]) if x and x["end"] else "live" if x else "unknown",
                      "holds": sorted(FOLDERS[k]["title"] for k in holds), "usable": usable,
                      "state_folders": [f["title"] for f in folders], "cut": [f["title"] for f in folders if f.get("cut")],
                      "writable_unjustified": [f["title"] for f in folders if f.get("kind") == "space" and f.get("writable") and not f.get("cut")
                                               and f["key"] not in holds]}}


def act(a):
    op = a["op"]
    if op == "paste":
        return connect(TOKEN)
    if op == "reconnect":
        return connect("")
    if op == "end":
        s = (cli.read_state() or {}).get("session")
        if s in SVC.sessions and SVC.sessions[s]["end"] is None:
            SVC.sessions[s]["end"] = "admin"
            return {"ended": True}
        return {"ended": False}
    if op == "rmspace":
        SVC.granted.pop("sp", None)
        return {}
    if op == "revoke":
        SVC.revoked = True
        return {}
    if op == "reconcile":
        reconcile()
        return {}
    if op == "guard":
        return guard()
    if op == "observe":
        return observe()
    raise ValueError(op)


signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))      # killed by the runner: still clean up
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
    srv.shutdown()
    shutil.rmtree(HOME, ignore_errors=True)
    shutil.rmtree(os.path.dirname(STORE), ignore_errors=True)
