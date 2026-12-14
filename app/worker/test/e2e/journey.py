"""Journey audit on the deployed Worker.

Walks real machines through every moment a person or the admin acts, and at each moment captures everything the
product shows (command output, `drive2disk status` as the person and with sudo, the files in ~/drive, notices,
README, search results, the admin page's rows and dialogs). Every line shown is then checked against ground truth:
the service's own state and ledger, the machine's process table and mounts, and actually listing, reading and
saving in each folder. A line that no rule recognises is reported as UNCHECKED, so what is not covered is visible.

Machines (fresh Archil sandboxes):
  A  laptop:  person u, the pasted command (sudo inside), token T1          (rclone route)
  B  station: root, the pasted command, token T1                            (Archil client)
              person v, the pasted command, token T2                        (rclone route)
Moments: connect; space traffic; search; admin Ends A; A runs `sudo drive2disk reconnect`, then the command again;
admin revokes T1 (A and B root); admin removes a Drive folder T2 has; admin deletes the space T2 has.

Usage: python3 test/e2e/journey.py <out-dir>     (from app/worker; ARCHIL_* from the environment or proxy)
Token values live only in mode-600 files under <out-dir>/.cmd and in process memory; every saved file is scrubbed.
"""
import base64, json, os, re, shlex, subprocess, sys, threading, time, urllib.request
import archil

D = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BASE = os.environ.get("BASE", "https://archil-spike-d.example.workers.dev")
ADMIN_FILE = os.environ.get("ADMIN_TOKEN_FILE", f"{D}/.secrets/ds-admin-token")
OUT = os.path.abspath(sys.argv[1])
CMD = f"{OUT}/.cmd"
os.makedirs(CMD, mode=0o700, exist_ok=True)
os.makedirs(f"{OUT}/caps", exist_ok=True)
PFX = os.environ.get("PFX", "jy" + base64.b32encode(os.urandom(2)).decode().lower()[:3])
SPACE = f"{PFX}-space"
RO1, RO2 = os.environ.get("RO1", "ds-demo-b"), os.environ.get("RO2", "ds-demo-c")   # small synthetic Drive folders
MARK = "JOURNEY-" + base64.b32encode(os.urandom(5)).decode().lower()
T0 = time.time()
archil.configure(api_key=os.environ.get("ARCHIL_API_KEY", "key-dummy-proxy-injected"), region=os.environ.get("ARCHIL_REGION", "aws-us-east-1"), timeout=120)


# ---------------------------------------------------------------- plumbing
def admin_tok(): return open(ADMIN_FILE).read().strip()
def secrets():
    out = [admin_tok()]
    for f in os.listdir(CMD): out += re.findall(r"DRIVE2DISK_TOKEN='([^']+)'", open(f"{CMD}/{f}").read())
    return [s for s in out if s]
def scrub(t):
    for s in secrets(): t = t.replace(s, "<token>")
    t = re.sub(r"ds[rkv]_[A-Za-z0-9_-]{12,}", "<key>", t)
    t = re.sub(r"dsk-[0-9a-f]{12,}", "dsk-…", t)
    t = re.sub(r"https://drive\.google\.com/[^\s\"'<>]+", "<folder link>", t)
    t = re.sub(r"\bid=[A-Za-z0-9_-]{20,}", "id=…", t)
    t = re.sub(r"\bid [A-Za-z0-9_-]{6,}\.\.\.", "id …", t)                  # a Drive file ID's first characters
    t = re.sub(r"Drive folder ID [A-Za-z0-9_-]{20,}", "Drive folder ID …", t)
    return re.sub(r"\b[A-Za-z0-9_-]{28,}\b", "…", t)
LOCK = threading.Lock()
def log(*a):
    line = scrub(f"[{time.time() - T0:7.1f}s] " + " ".join(str(x) for x in a))
    with LOCK:
        print(line, flush=True)
        with open(f"{OUT}/run.log", "a") as f: f.write(line + "\n")
def scrub_obj(o):
    """Every string in it scrubbed, then encoded: a pattern can never cut through the JSON around a string."""
    if isinstance(o, str): return scrub(o)
    if isinstance(o, dict): return {scrub(str(k)): scrub_obj(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)): return [scrub_obj(v) for v in o]
    return o
def save(name, obj):
    with open(f"{OUT}/{name}", "w") as f: f.write(scrub(obj) if isinstance(obj, str) else json.dumps(scrub_obj(obj), indent=1))

def api(method, path, body=None):
    req = urllib.request.Request(BASE + path, data=None if body is None else json.dumps(body).encode(), method=method,
        headers={"x-drive2disk-token": admin_tok(), "content-type": "application/json", "user-agent": "e2e-journey/1"})
    with urllib.request.urlopen(req, timeout=60) as r: return json.loads(r.read())
def truth():
    return {"state": api("GET", "/admin/api/state"), "ledger": api("GET", "/admin/api/ledger"), "at": time.time()}

def page(task, *args):
    env = {**os.environ, "ADMIN_TOKEN_FILE": ADMIN_FILE, "OUT": f"{OUT}/page", "BASE": BASE}
    r = subprocess.run(["node", "test/access-e2e.mjs", task, *args], cwd=D, env=env, capture_output=True, text=True, timeout=900)
    last = (r.stdout.strip().splitlines() or ["{}"])[-1]
    try: rec = json.loads(last)
    except ValueError: rec = {"ok": False, "raw": last[-300:], "stderr": r.stderr[-300:]}
    log(f"page {task}: ok={rec.get('ok')}", json.dumps({k: rec.get(k) for k in ("secondsToGone", "secondsToRevoked", "said", "error") if rec.get(k) is not None}))
    if not rec.get("ok"): raise SystemExit(f"page task {task} failed: {scrub(str(rec.get('error') or rec.get('raw')))}")
    return rec

def sh(sb, script, env=None, timeout=280):
    b = base64.b64encode(script.encode()).decode()
    for i in range(2):
        try:
            r = sb.exec(f"echo {b} | base64 -d > /tmp/s-$$.sh && bash /tmp/s-$$.sh", env=env or {}, timeout_seconds=timeout)
            return (r.stdout or "") + (r.stderr or "")
        except ConnectionError as e:          # the sandbox agent has closed a process channel before: retry once, logged
            if i: raise
            log(f"sandbox exec: {str(e)[:120]}; retrying once"); time.sleep(2)
def as_person(sb, person, cmd, env=None, timeout=280):
    if person == "root": return sh(sb, f"cd /root; {cmd} 2>&1", env, timeout)
    return sh(sb, f"su {person} -s /bin/bash -c {shlex.quote('cd ~; ' + cmd)} 2>&1", env, timeout)
def paste(sb, person, tokfile):
    """The admin page's command, pasted into the person's own shell."""
    t = time.time()
    out = as_person(sb, person, 'bash -c "$PASTE"; echo "exit=$?"', {"PASTE": open(f"{CMD}/{tokfile}").read().strip()}, timeout=290)
    return out, round(time.time() - t, 1)

CAP = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "cap.py")).read()
def capture(sb, person):
    out = sh(sb, f"python3 /opt/journey/cap.py {person}", timeout=280)
    try: return json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError): return {"error": out[-600:], "at": time.time(), "entries": {}}


# ---------------------------------------------------------------- claims
CLAIMS = []      # {moment, machine, surface, line, verdict, why}
def claim(ctx, surface, line, verdict, why=""):
    CLAIMS.append({"moment": ctx["moment"], "machine": ctx["machine"], "surface": surface, "line": line, "verdict": verdict, "why": why})
    if verdict == "FALSE": log(f"FALSE [{ctx['moment']}/{ctx['machine']}/{surface}] {line!r}: {why}")

ENDED_WHY = {
    "admin": "the admin ended this machine's access",
    "limit": "the token was used on too many machines",
    "replaced": "a newer run on this machine replaced this session",
    "released": "this machine gave this session back",
}

def iso(t):
    return time.mktime(time.strptime(t[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone if t else None
def iso_ms(t):
    return iso(t) + float("0." + t[20:23]) if t else None
def span_s(txt):
    n = 0
    for v, u in re.findall(r"(\d+) ?(d|h|min|s)\b", txt): n += int(v) * {"d": 86400, "h": 3600, "min": 60, "s": 1}[u]
    return n

class Ctx(dict):
    """One capture with the truth taken right after it, and lookups between the two."""
    def store(self):
        c = self["cap"]
        st = [s for s in c.get("stores", {}).values() if s.get("state")]
        return st[0] if st else {}
    def sstate(self): return self.store().get("state") or {}
    def token(self):
        n = self.sstate().get("name") or self.get("token_name")
        return next((t for t in self["truth"]["state"]["tokens"] if t["name"] == n), None)
    def sess_row(self, s=None):
        t = self.token(); s = s or self.sstate().get("session")
        return next((m for m in (t or {}).get("sessions", []) if m.get("session") == s), None)
    def creds(self, s=None):
        s = s or self.sstate().get("session")
        return [c for c in self["truth"]["ledger"]["creds"] if c.get("session") == s]
    def folder_by_title(self, title):
        f = next((f for f in self.sstate().get("folders", []) if f.get("title") == title), None)
        if not f: return None, None
        return f, next((a for a in self["truth"]["state"]["folders"] if a["key"] == f["key"]), None)
    def entry(self, title): return self["cap"]["entries"].get(title)
    def guard_alive(self):
        stores = list(self["cap"].get("stores", {}))
        return any(g[1] == "root" and not g[2].startswith("Z") and any(s in g[3] for s in stores) for g in self["cap"].get("guards", []))
    def readable(self, e): return bool(e and e.get("kind") == "link" and e["probe"]["ls"]["rc"] == 0 and e["probe"]["read"]["rc"] in (0, "no-file"))
    def writes(self, e): return bool(e and e.get("kind") == "link" and e["probe"]["write"]["rc"] == 0)
    def causes(self):
        """Why this machine's access ended, from the test's own actions (KNOWN_ENDED) and the service (token status)."""
        out = set(); tok = self.token()
        if tok and tok.get("status") != "active": out.add("revoked")
        for s in SEEN.get(self["machine"], ()):
            if s in KNOWN_ENDED: out.add(KNOWN_ENDED[s])
        return out


def check_status(ctx, surface, out):
    cur = None
    for ln in out.splitlines():
        l = ln.rstrip()
        if not l.strip(): continue
        def C(v, why=""): claim(ctx, surface, l, v, why)
        m = re.match(r"Guard for writable spaces: (running\.|NOT running)", l)
        if m:
            alive = ctx.guard_alive()
            C("true" if alive == (m.group(1) == "running.") else "FALSE", f"root guard process for this store alive: {alive}"); continue
        m = re.match(r"ACCESS ENDED: (.*)", l)
        if m:
            causes = ctx.causes(); txt = m.group(1)
            ok = bool(causes) and any((c == "revoked" and "revoked" in txt.lower()) or (c in ENDED_WHY and ENDED_WHY[c] in txt) for c in causes)
            C("true" if ok else "FALSE", f"service: causes {sorted(causes) or 'none: access is live'}"); continue
        m = re.match(r'Access: (?:reader token "(.+)"|the admin token|admin token), (active|not checked \((.*)\))\.(?: Ends (.+)\.)?$', l)
        if m:
            tok = ctx.token()
            if m.group(2) == "active":
                ok = tok is not None and tok["name"] == m.group(1) and tok["status"] == "active"
                C("true" if ok else "FALSE", f"token {tok and tok['name']} status {tok and tok['status']}")
            else:
                C("info", "the service was not reached")
            continue
        m = re.match(r"Renewal: by `sudo drive2disk reconnect`; this machine's access runs out in (.+) \(automatic renewal: (.+)\)\.$", l)
        if m:
            row = ctx.sess_row(); why = []
            exp = iso(row.get("expires_at")) if row else None
            left = span_s(m.group(1))
            ok1 = exp is not None and abs((exp - ctx["cap"]["at"]) - left) <= (3600 if " d " in f" {m.group(1)} " else 120) + 60
            why.append(f"service says it runs out in {round((exp - ctx['cap']['at']) / 3600, 2) if exp else None} h")
            ws = any(f.get("kind") == "space" and f.get("writable") and (ctx.entry(f["title"]) or {}).get("kind") == "link" for f in ctx.sstate().get("folders", []))
            mode = m.group(2)
            cutw = any(f.get("kind") == "space" and f.get("writable") and f.get("cut") for f in ctx.sstate().get("folders", []))
            ok2 = ((mode.startswith("off, because a space you write to") and ws) or (mode.startswith("off, because a space you wrote to was taken away") and cutw and not ws)
                   or (mode == "on" and not ws and not cutw and ctx.guard_alive()) or (mode.startswith("off for now") and not ctx.guard_alive()))
            why.append(f"writable space mounted: {ws}; guard alive: {ctx.guard_alive()}")
            C("true" if ok1 and ok2 else "FALSE", "; ".join(why)); continue
        m = re.match(r"This machine's session: (\S+) \(the admin page lists it under the token\)\.$", l)
        if m:
            s = m.group(1); row = ctx.sess_row(s)
            ok = s == ctx.sstate().get("session") and row is not None
            C("true" if ok else "FALSE", f"machine's state names {ctx.sstate().get('session')}; admin page row for it: {'yes' if row else 'NO'}"); continue
        m = re.match(r"No longer granted \(removed by the admin\): (.+)\.$", l)
        if m:
            granted = {f["title"] for f in (ctx.token() or {}).get("folders", [])}
            bad = [t for t in m.group(1).split(", ") if t in granted]
            C("FALSE" if bad else "true", f"still granted: {bad}" if bad else "none of them is granted"); continue
        m = re.match(r"(.+): unmounted on this machine because access ended: (.*) Files saved there (?:after that were not saved to the space|since then may not have reached the space)\.$", l)
        if m:
            e = ctx.entry(m.group(1))
            ok = e is not None and e["kind"] == "file"
            C("true" if ok else "FALSE", f"~/drive/{m.group(1)} is {e and e['kind']}"); cur = None; continue
        m = re.match(r"(.+): this machine's access to it was ended\. Run the one command", l)
        if m:
            row = ctx.sess_row(); granted = {f["title"] for f in (ctx.token() or {}).get("folders", [])}
            ok = m.group(1) in granted and row is not None and m.group(1) not in (row.get("folders") or [])
            C("true" if ok else "FALSE", f"granted {m.group(1) in granted}; the admin page's row for this machine lists {row and row.get('folders')}"); cur = None; continue
        if l.startswith("Nothing is mounted on this machine"):
            links = [k for k, e in ctx["cap"]["entries"].items() if e["kind"] == "link"]
            C("true" if not links else "FALSE", f"links: {links}"); continue
        if l.startswith("No folder is available on this machine now"):
            usable = [k for k, e in ctx["cap"]["entries"].items() if ctx.readable(e)]
            C("true" if not usable else "FALSE", f"readable folders: {usable}"); continue
        m = re.match(r"(.+): removed by the admin, no longer available(?: \(being taken away here\))?\.$", l)
        if m:
            granted = {f["title"] for f in (ctx.token() or {}).get("folders", [])}
            C("true" if m.group(1) not in granted else "FALSE", f"granted now: {m.group(1) in granted}"); cur = None; continue
        m = re.match(r"(.+): cannot be read \((.*)\)\. Run the one command", l)
        if m:
            e = ctx.entry(m.group(1))
            C("true" if not ctx.readable(e) else "FALSE", f"person's own listing/reading works: {ctx.readable(e)}"); cur = None; continue
        m = re.match(r"(\S.*)  \((/.+)\)$", l)
        if m:
            cur = m.group(1); e = ctx.entry(cur)
            ok = e is not None and e["kind"] == "link" and m.group(2).endswith("/drive/" + cur) and ctx.readable(e)
            C("true" if ok else "FALSE", "shown as a working folder; the person's listing/reading: " + (json.dumps({k: e["probe"][k]["rc"] for k in ("ls", "read")}) if e and e.get("kind") == "link" else str(e and e["kind"])))
            continue
        m = re.match(r"  Shared space \((you can write here|read-only for this token)\), (\S+) files\. Not from Drive: no sync\.$", l)
        if m:
            e = ctx.entry(cur); w = ctx.writes(e)
            C("true" if w == (m.group(1) == "you can write here") else "FALSE", f"the person's save: rc {e and e.get('probe', {}).get('write', {}).get('rc')}"); continue
        if l.startswith("  First sync not finished yet"):
            f, a = ctx.folder_by_title(cur); C("true" if a and a["state"] != "ready" else "FALSE", f"service state {a and a['state']}"); continue
        m = re.match(r"  store: (.+)$", l)
        if m:
            e = ctx.entry(cur); C("true" if e and e.get("target") == m.group(1) else "FALSE", "the folder's link points there"); continue
        m = re.match(r"  synced from: (.+?)  \(Drive folder ID", l)
        if m:
            f, a = ctx.folder_by_title(cur); C("true" if a and a["title"] == m.group(1) else "FALSE", f"service title {a and a['title']}"); continue
        m = re.match(r"  in sync with Drive as of (\S+) \((.+?) ago\); last check (\S+) \((.+?) ago\); state: (\S+)$", l)
        if m:
            f, a = ctx.folder_by_title(cur)
            if not a: C("FALSE", "the service has no such folder"); continue
            t_rd, t_sv = iso(m.group(1)), iso(a.get("inSyncAsOf"))
            ago_ok = abs((ctx["cap"]["at"] - t_rd) - span_s(m.group(2))) <= 90 if t_rd else False
            ok = t_rd is not None and t_sv is not None and t_rd <= t_sv + 1 and m.group(5) == a["state"] and ago_ok
            C("true" if ok else "FALSE", f"service: in sync as of {a.get('inSyncAsOf')} (shown is {round(t_sv - t_rd) if t_rd and t_sv else '?'} s older), state {a['state']}; 'ago' consistent: {ago_ok}"); continue
        m = re.match(r"  (\d+) records; text obtained by: (.+); state: (.+)$", l)
        if m:
            f, a = ctx.folder_by_title(cur); s = (a or {}).get("summary") or {}
            by = dict((k, int(v)) for k, v in re.findall(r"(\w+) (\d+)", m.group(2)))
            ok = s.get("files") == int(m.group(1)) and all((s.get("by") or {}).get(k, 0) == v for k, v in by.items())
            C("true" if ok else "FALSE", f"service: {s.get('files')} files, by {s.get('by')}"); continue
        m = re.match(r"  Drive folder holds (\d+) files: (\d+) (?:readable here|on the disk), (\d+) skipped", l)
        if m:
            f, a = ctx.folder_by_title(cur); s = (a or {}).get("summary") or {}
            ok = s.get("driveFiles") == int(m.group(1)) and (s.get("skipped") if isinstance(s.get("skipped"), int) else len(s.get("skippedList") or [])) == int(m.group(3))
            C("true" if ok else "FALSE", f"service: driveFiles {s.get('driveFiles')}, skipped {s.get('skipped')}"); continue
        m = re.match(r"  with a Drive ID: (\d+)", l)
        if m:
            f, a = ctx.folder_by_title(cur); C("true" if ((a or {}).get("summary") or {}).get("files") == int(m.group(1)) else "FALSE", "every record is from Drive"); continue
        m = re.match(r"  last sync: (\S+)   last extraction: (\S+)   Drive listed: (\S+)$", l)
        if m:
            f, a = ctx.folder_by_title(cur); ls_sv = iso((a or {}).get("lastSyncedAt"))
            t = iso(m.group(1))
            C("true" if t and ls_sv and t <= ls_sv + 1 and t <= ctx["cap"]["at"] else "FALSE", f"service last synced {(a or {}).get('lastSyncedAt')}"); continue
        m = re.match(r"  extraction tools in this shell .*?: (.+)$", l)
        if m:
            tools = dict(x.rsplit(" ", 1) for x in m.group(1).split(", "))
            have = ctx["cap"].get("tools", {})
            ok = all((have.get(k) is True) == (v != "missing") for k, v in tools.items()) if have else None
            C("unchecked" if ok is None else "true" if ok else "FALSE", f"on this machine: {have}"); continue
        m = re.match(r"  read by OCR .*: (\d+)$", l)
        if m:
            f, a = ctx.folder_by_title(cur); C("true" if ((a or {}).get("summary") or {}).get("by", {}).get("ocr", 0) == int(m.group(1)) else "FALSE", "service OCR count"); continue
        C("unchecked")


def check_connect(ctx, out):
    lines = [l.rstrip() for l in out.splitlines() if l.strip()]
    listed = []
    for l in lines:
        def C(v, why=""): claim(ctx, "connect", l, v, why)
        if re.match(r"Installing .+ \.\.\.$", l) or l.startswith("real") or l.startswith("user\t") or l.startswith("sys\t"): C("info"); continue
        m = re.match(r"exit=(\d+)$", l)
        if m: C("info", "exit status"); continue
        m = re.match(r'(?:Token|Access): reader token "(.+)"\. Folders: (.+)\.$', l)
        if m:
            tok = ctx.token(); want = sorted(f["title"] for f in (tok or {}).get("folders", []))
            C("true" if tok and tok["name"] == m.group(1) and sorted(m.group(2).split(", ")) == want else "FALSE", f"service grants {want}"); continue
        m = re.match(r"Mounted (\d+) folders? under (\S+) \((rclone over S3|Archil client)\):$", l)
        if m:
            n = int(m.group(1)); links = [k for k, e in ctx["cap"]["entries"].items() if e["kind"] == "link"]
            types = {t for _, t in ctx["cap"].get("mounts", [])}
            route_ok = ("fuse.rclone" in types) if m.group(3) == "rclone over S3" else any("rclone" not in t for t in types)
            C("true" if n == len(links) and route_ok else "FALSE", f"{len(links)} folder links in ~/drive; mount types {sorted(types)}"); continue
        m = re.match(r"  (\S+)  \((read-only|shared space: you can write here|shared space, read-only|read-only; first sync not finished yet: empty for now)\)$", l)
        if m:
            title = os.path.basename(m.group(1)); e = ctx.entry(title); listed.append(title)
            kind = m.group(2)
            rd, wr = ctx.readable(e), ctx.writes(e)
            err = (e or {}).get("probe", {}).get("write", {}).get("out", "") + (e or {}).get("probe", {}).get("write", {}).get("err", "")
            ok = rd and (wr if kind == "shared space: you can write here" else not wr)
            C("true" if ok else "FALSE", f"the person lists/reads: {rd}; saves: {wr}" + ("" if wr else f" ({err.strip()[-80:]})")); continue
        m = re.match(r"Search: (\S+) search <words>    Status: (\S+) status    Notes: (\S+)$", l)
        if m:
            e = ctx.entry("README.md")
            C("true" if e and e["kind"] == "file" else "FALSE", "README.md is there"); continue
        C("unchecked")


EXPECT = {"end": ("the admin ended this machine's access",), "revoke": ("revoked",),
          "delete": ("removed it from your token or deleted it",), "remove": ("removed it from your token or deleted it",)}
LATE = {"delete": False}   # event -> whether a file saved right after it reached the space (None: not tried); a deleted space holds nothing

def check_notice(ctx, name, text, ev_t=None):
    """Each notice is two or three lines: the reason, when it was noticed, what to do. The reason is checked against
    the admin action that came last before the time it gives; the time against that action."""
    paras = re.findall(r'(Your access to the shared space "(.+?)" on this machine ended: (.*)\n(?:Noticed|Taken away) at (\S+ \S+) UTC\.(.*)\n)', text)
    rest = text
    for whole, title, why, when, tail in paras:
        rest = rest.replace(whole, "", 1)
        t = time.mktime(time.strptime(when, "%Y-%m-%d %H:%M:%S")) - time.timezone
        prior = sorted(((v, k) for k, v in EV.items() if v <= t + 1), reverse=True)
        ev, evt = (prior[0][1], prior[0][0]) if prior else (None, None)
        ok = ev is not None and any(x in why for x in EXPECT.get(ev, ())) and title in (name, ctx.get("space"))
        claim(ctx, f"notice {name}", f'Your access to the shared space "{title}" on this machine ended: {why}', "true" if ok else "FALSE",
              f"the admin action before it: {ev}; expected a reason with {EXPECT.get(ev)}")
        lag = round(t - evt, 1) if evt else None
        late = LATE.get((ev, ctx["machine"]), LATE.get(ev))
        line = f"Noticed at {when} UTC.{tail}"
        if "may not have reached the space" in tail:
            # A hedge, true whatever happened; whether a late save got through is measured and reported beside it.
            claim(ctx, f"notice {name}", line, "true" if lag is not None and -1 <= lag <= 30 else "FALSE", f"noticed {lag} s after the {ev}; a file saved here right after it reached the space: {late}")
        elif "did not reach the space" in tail:
            v = "FALSE" if (lag is None or lag < -1 or lag > 30 or late is True) else ("true" if late is False else "unchecked")
            claim(ctx, f"notice {name}", line, v, f"noticed {lag} s after the {ev}; a file saved right after it reached the space: {late}")
        else:
            claim(ctx, f"notice {name}", line, "true" if lag is not None and -1 <= lag <= 30 else "FALSE", f"{lag} s after the {ev}")
    for l in rest.splitlines():
        l = l.rstrip()
        if not l: continue
        def C(v, why=""): claim(ctx, f"notice {name}", l, v, why)
        if l.startswith("Run `drive2disk status` for details"):
            st = ctx["cap"].get("status_person", {}).get("out", "")
            C("true" if "unmounted on this machine because access ended" in st or "ACCESS ENDED" in st or "Nothing is mounted on this machine:" in st else "FALSE", "the person's status at this moment says why"); continue
        if l.startswith("the service cut access off may have): check the space from another machine"): C("info", "advice"); continue
        C("unchecked")


def check_readme(ctx, text):
    links = sorted(k for k, e in ctx["cap"]["entries"].items() if e["kind"] == "link")
    for l in text.splitlines():
        l = l.rstrip()
        if not l or l.startswith("#"): continue
        def C(v, why=""): claim(ctx, "README", l, v, why)
        m = re.search(r"Here: (.+)\.$", l)
        if m:
            C("true" if sorted(m.group(1).split(", ")) == links else "FALSE", f"links now: {links}"); continue
        if "Drive folders are read-only:" in l and "a write fails with" in l:
            ro = [e for k, e in ctx["cap"]["entries"].items() if e["kind"] == "link" and ctx.readable(e) and not any(f.get("kind") == "space" and f["title"] == k for f in ctx.sstate().get("folders", []))]
            errs = [(e["probe"]["write"]["out"] + e["probe"]["write"]["err"]) for e in ro]
            if not ro: C("info", "no readable Drive folder here now: not exercised"); continue
            C("true" if all("Read-only file system" in x for x in errs) else "FALSE", f"errors seen: {[x.strip()[-60:] for x in errs]}"); continue
        m = re.search(r'You have the folders of the reader token "(.+)":$', l)
        if m:
            C("true" if (ctx.token() or {}).get("name") == m.group(1) else "FALSE", "the token this machine connected with"); continue
        m = re.match(r'You have exactly these folders, through the reader token "(.+)"\.$', l)
        if m:
            tok = ctx.token(); want = sorted(f["title"] for f in (tok or {}).get("folders", []))
            C("true" if tok and tok["name"] == m.group(1) and want == links else "FALSE", f"granted {want}; links {links}"); continue
        m = re.match(r"- Each folder here is a link to where it is mounted \((\S+)\);", l)
        if m:
            tg = [e["target"] for e in ctx["cap"]["entries"].values() if e["kind"] == "link"]
            C("true" if tg and all(t.startswith(m.group(1) + "/") for t in tg) else ("info" if not tg else "FALSE"), f"link targets under it: {len(tg)}"); continue
        m = re.match(r"  A background check \(`drive2disk guard`, every (\d+) seconds\)", l)
        if m:
            gs = [s.get("guard_status") for s in ctx["cap"].get("stores", {}).values() if s.get("guard_status")]
            C("true" if gs and all(int(float(g.get("every", -1))) == int(m.group(1)) for g in gs) else "unchecked", f"guard records every {[g.get('every') for g in gs]}"); continue
        if l.startswith('- If reading fails with "Permission denied" or "Input/output error"'):
            bad = [k for k, e in ctx["cap"]["entries"].items() if e["kind"] == "link" and re.search("Permission denied|Input/output error", e["probe"]["ls"]["out"] + e["probe"]["ls"]["err"])]
            st = ctx["cap"]["status_person"]["out"]
            if not bad: C("info", "no read failed here now: not exercised"); continue
            said = "ACCESS ENDED" in st or all(re.search(re.escape(k) + r": (removed by the admin|cannot be read|unmounted)", st) for k in bad)
            C("true" if said else "FALSE", f"reads fail in {bad}; the person's status says why: {said}"); continue
        m = re.match(r"- Shared spaces: (.+)\.$", l)
        if m:
            ok = True
            for t, how in re.findall(r"(\S+) \((you can write|read-only)\)", m.group(1)):
                e = ctx.entry(t); ok = ok and e is not None and ctx.writes(e) == (how == "you can write")
            C("true" if ok else "FALSE", "the person's saves match"); continue
        C("unchecked", "documentation")


def check_search(ctx, out, exists, words=()):
    blocks, cur = {}, None
    for l in out.splitlines():
        l = l.rstrip()
        if not l: continue
        def C(v, why=""): claim(ctx, "search", l, v, why)
        m = re.match(r"=== (.+?) \((/[^)]+)\): shared space, plain text search \((\d+) files? match; searched (\d+) text files\)$", l)
        if m:
            cur = m.group(1); blocks[cur] = int(m.group(4)); C("true" if ctx.readable(ctx.entry(cur)) else "FALSE", "space readable"); continue
        m = re.match(r"=== (.+?) \((/[^)]+)\)$", l)
        if m:
            cur = m.group(1); C("true" if ctx.readable(ctx.entry(cur)) else "FALSE", "folder readable"); continue
        m = re.match(r"=== (.+?): taken away on this machine: ", l)
        if m:
            C("true" if (ctx.entry(m.group(1)) or {}).get("kind") == "file" else "FALSE", "a notice is in its place"); continue
        m = re.match(r"(\d+) files? match; searched (\d+) files \((\d+) read by OCR, (\d+) with no text\)\.", l)
        if m:
            f, a = ctx.folder_by_title(cur); s = (a or {}).get("summary") or {}; by = s.get("by") or {}
            blocks[cur] = int(m.group(2))
            ok = s.get("files") == int(m.group(2)) and by.get("ocr", 0) == int(m.group(3)) and by.get("none", 0) == int(m.group(4))
            C("true" if ok else "FALSE", f"service: {s.get('files')} files, ocr {by.get('ocr', 0)}, none {by.get('none', 0)}"); continue
        m = re.match(r"\[\w+\] (.+?)  \[", l) or re.match(r"  ([^:]+\.\w+): ", l)
        if m and cur:
            ok = exists.get((cur, m.group(1)))
            C("true" if ok else ("FALSE" if ok is False else "unchecked"), "the file is there"); continue
        m = re.match(r"No match in (?:these|the other) (\d+) folders?: (.+)\.$", l)
        if m:
            quiet = m.group(2).split(", ")
            for q in quiet:
                f, a = ctx.folder_by_title(q)
                blocks[q] = ((a or {}).get("summary") or {}).get("files") if a and a.get("kind") != "space" else None
            C("true" if int(m.group(1)) == len(quiet) else "FALSE", "count matches the list"); continue
        m = re.match(r"Searched (\d+) files in (\d+) folders?\.$", l)
        if m:
            if any(v is None for v in blocks.values()): C("unchecked", f"a space with no match: its count is not shown ({blocks})"); continue
            C("true" if int(m.group(1)) == sum(blocks.values()) and int(m.group(2)) == len(blocks) else "FALSE", f"per folder {blocks}"); continue
        m = re.match(r"    \d+: (.*)$", l)
        if m and words:
            C("true" if all(w.lower() in m.group(1).lower() for w in words) else "FALSE", "the shown line holds the words searched"); continue
        if re.match(r"    id=\S+  modified=\S+  text=\w+$", l): C("info"); continue
        C("unchecked")


def check_rows(ctx, rows, live):
    """The admin page's token rows: each machine row names a session the service holds live for that token."""
    for r in rows:
        m = re.match(r"Machine (\S+)(?: \(.+?\))? · connected .+? · last checked .+? · (.+?)(?: End)?$", r)
        if not m: continue
        ok = m.group(1) in live
        claim(ctx, "admin rows", r, "true" if ok else "FALSE", f"machines holding this token's sessions now: {sorted(live)}")


# ---------------------------------------------------------------- moments
EV = {}          # event name -> time of the admin's click
KNOWN_ENDED = {} # session -> why the test ended it ("admin")
SEEN = {}        # machine label -> sessions its store has named
CAPS = {}        # (moment, machine) -> Ctx

def snap(moment, machines, extra=None):
    """Capture each machine (in parallel), then the service's truth, then check every surface."""
    res = {}
    def one(label, sb, person):
        res[label] = capture(sb, person)
    th = [threading.Thread(target=one, args=m) for m in machines]
    for t in th: t.start()
    for t in th: t.join()
    tr = truth()
    save(f"caps/{moment}-truth.json", {"state": {"folders": [{k: f.get(k) for k in ("key", "kind", "title", "state", "inSyncAsOf", "lastCheckAt", "lastSyncedAt")} | {"summary": {k: (f.get("summary") or {}).get(k) for k in ("files", "by", "driveFiles", "skipped")}} for f in tr["state"]["folders"]],
                                                 "tokens": [t for t in tr["state"]["tokens"] if t["name"].startswith(PFX + "-")]}, "at": tr["at"]})
    for label, _, _ in machines:
        c = res[label]
        ctx = Ctx(moment=moment, machine=label, cap=c, truth=tr, space=SPACE, **(extra or {}))
        CAPS[(moment, label)] = ctx
        if ctx.sstate().get("session"): SEEN.setdefault(label, set()).add(ctx.sstate()["session"])
        save(f"caps/{moment}-{label}.json", c)
        if c.get("error"): claim(ctx, "capture", "capture failed", "FALSE", c["error"][-200:]); continue
        check_status(ctx, "status (person)", c["status_person"]["out"])
        if "status_sudo" in c:
            # Checked against ~/drive as it was after the statuses ran: the guard may have cut a space meanwhile.
            later = {k: (e if c.get("entries_after", {}).get(k, e["kind"]) == e["kind"] else {"kind": c["entries_after"][k]}) for k, e in c["entries"].items()}
            check_status(Ctx(ctx, cap={**c, "entries": later}), "status (sudo)", c["status_sudo"]["out"])
            key = lambda o: [l for l in o.splitlines() if l.startswith(("Access:", "ACCESS ENDED", "Nothing is mounted", "No folder is available"))]
            same = c["status_person"]["rc"] == c["status_sudo"]["rc"] and key(c["status_person"]["out"]) == key(c["status_sudo"]["out"])
            claim(ctx, "status agreement", "the person and root are told the same about this machine's access", "true" if same else "FALSE",
                  f"exit {c['status_person']['rc']} vs {c['status_sudo']['rc']}; {key(c['status_person']['out'])} vs {key(c['status_sudo']['out'])}")
        for name, e in c["entries"].items():
            if e["kind"] == "file" and name == "README.md": check_readme(ctx, e["text"])
            elif e["kind"] == "file": check_notice(ctx, name, e["text"])
        log(f"{moment}/{label}: " + ", ".join(f"{k}: {e['kind']}" + (f" ls {e['probe']['ls']['rc']} read {e['probe']['read']['rc']} write {e['probe']['write']['rc']}" if e['kind'] == 'link' else "") for k, e in c["entries"].items()) + f" (took {c.get('took')} s)")
    return {l: CAPS[(moment, l)] for l, _, _ in machines}

def at(event, offset):
    d = EV[event] + offset - time.time()
    if d > 0: time.sleep(d)

def recheck_notices(prefix):
    """Check the notices captured at these moments again, now that whether a late file reached the space is known."""
    for (mo, label), c in CAPS.items():
        if not mo.startswith(prefix): continue
        for name, e in c["cap"]["entries"].items():
            if e["kind"] == "file" and name != "README.md":
                CLAIMS[:] = [x for x in CLAIMS if not (x["moment"] == mo and x["machine"] == label and x["surface"] == f"notice {name}")]
                check_notice(c, name, e["text"])

PROMISES = []
MEASURES = {}
def promise(name, ok, why):
    PROMISES.append({"promise": name, "verdict": "kept" if ok else "BROKEN", "why": why})
    log(f"promise {'kept' if ok else 'BROKEN'}: {name}: {why}")


def main():
    sbs = []
    try:
        sp = api("POST", "/admin/api/spaces", {"name": SPACE}); KEY = sp["key"]
        st = api("GET", "/admin/api/state")
        fk = {f["title"]: f["key"] for f in st["folders"] if f["title"] in (RO1, RO2)}
        T = {}
        for n, folders, write in (("t1", [fk[RO1], fk[RO2], KEY], [KEY]), ("t2", [fk[RO2], KEY], [KEY])):
            r = api("POST", "/admin/api/tokens", {"name": f"{PFX}-{n}", "folders": folders, "write": write})
            fd = os.open(f"{CMD}/{n}", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600); os.write(fd, r["command"].encode()); os.close(fd)
            T[n] = r["id"]
        log(f"space {SPACE}; tokens {PFX}-t1 ({RO1}, {RO2}, {SPACE}:w), {PFX}-t2 ({RO2}, {SPACE}:w)")

        def setup(name):
            sb = archil.create_sandbox(name=f"{PFX}-{name}", base_image="ubuntu:24.04", idle_ttl_seconds=3600, max_ttl_seconds=3 * 3600, on_timeout="delete")
            sbs.append(sb)
            sh(sb, "useradd -m -s /bin/bash u; useradd -m -s /bin/bash v; echo ok")
            sh(sb, "setsid -f sh -c 'apt-get update -qq >/tmp/apt.log 2>&1; apt-get install -y -qq curl ca-certificates sudo procps >>/tmp/apt.log 2>&1; touch /tmp/apt.done' </dev/null >/dev/null 2>&1; echo started")
            for _ in range(60):
                if "done" in sh(sb, "test -f /tmp/apt.done && echo done || echo waiting"): break
                time.sleep(5)
            sh(sb, "printf 'u ALL=(ALL) NOPASSWD: ALL\\nv ALL=(ALL) NOPASSWD: ALL\\n' > /etc/sudoers.d/t; chmod 440 /etc/sudoers.d/t; hostname " + name
               + " 2>/dev/null; echo \"127.0.1.1 " + name + "\" >> /etc/hosts; mkdir -p /opt/journey; echo ok")
            b = base64.b64encode(CAP.encode()).decode()
            sh(sb, f"echo {b} | base64 -d > /opt/journey/cap.py; echo ok")
            return sb
        A, B = setup("laptop"), setup("station")
        mA, mBr, mBv = ("A:u", A, "u"), ("B:root", B, "root"), ("B:v", B, "v")

        # 1. connect
        for (label, sb, person), tf in ((mA, "t1"), (mBr, "t1"), (mBv, "t2")):
            out, secs = paste(sb, person, tf)
            save(f"connect-{label.replace(':', '-')}.txt", out)
            log(f"{label} connect: {secs} s, {out.strip().splitlines()[-1] if out.strip() else ''}")
            c = snap(f"connect-{label.replace(':', '-')}", [(label, sb, person)])[label]
            check_connect(c, out)
        snap("connected+20s", [mA, mBr, mBv])

        # 2. the space between machines, and search
        sp_dir = lambda p: f"~/drive/{SPACE}"
        as_person(A, "u", f"echo '{MARK} from the laptop' > {sp_dir('u')}/from-a.txt && echo saved")
        seen = {}
        for label, sb, person in (mBr, mBv):
            t = time.time()
            o = as_person(sb, person, f"for i in $(seq 1 120); do grep -q {MARK} {sp_dir(person)}/from-a.txt 2>/dev/null && {{ echo seen; break; }}; sleep 1; done")
            seen[label] = round(time.time() - t, 1) if "seen" in o else None
        promise("a file saved in the space on one machine reaches the others", all(seen.values()), f"seconds: {seen}")
        srch = as_person(A, "u", f"drive2disk search {MARK}")
        save("search-A.txt", srch)
        word = None
        rd = as_person(A, "u", f"f=$(find -L ~/drive/{RO1}/corpus -type f | head -1); tr -cs 'A-Za-z' '\\n' < \"$f\" | awk 'length>7' | head -1")
        word = (rd.strip().splitlines() or [""])[-1]
        srch2 = as_person(A, "u", f"drive2disk search {shlex.quote(word)}") if word else ""
        save("search-A-word.txt", srch2)
        ctx = Ctx(moment="search", machine="A:u", cap=CAPS[("connected+20s", "A:u")]["cap"], truth=truth())
        exists = {}
        for s in (srch, srch2):
            cur = None
            for l in s.splitlines():
                m = re.match(r"=== (.+?) \(", l)
                if m: cur = m.group(1); continue
                m = re.match(r"\[\w+\] (.+?)  \[", l) or re.match(r"  ([^:]+\.\w+): ", l)
                if m and cur:
                    sub = "corpus/" if not any(f.get("kind") == "space" and f["title"] == cur for f in ctx.sstate().get("folders", [])) else ""
                    exists[(cur, m.group(1))] = "yes" in as_person(A, "u", f"test -f ~/drive/{shlex.quote(cur)}/{sub}{shlex.quote(m.group(1))} && echo yes")
        check_search(ctx, srch, exists, [MARK]); check_search(ctx, srch2, exists, [word] if word else [])

        # 3. the admin Ends the laptop; it keeps saving into the space until it is cut
        sessA = CAPS[("connected+20s", "A:u")].sstate().get("session")
        rows_before = api("GET", "/admin/api/state")
        rec = page("a9", f"{PFX}-t1", sessA)
        EV["end"] = iso_ms(rec["endedAt"]) - rec["secondsToGone"]; KNOWN_ENDED[sessA] = "admin"
        save("page-a9.json", rec)
        late = as_person(A, "u", f"echo '{MARK} late after End' > ~/drive/{SPACE}/late-after-end.txt; echo rc=$?")
        log("A late write after End:", late.strip()[-80:])
        for off in (2, 15, 60, 90):
            at("end", off)
            snap(f"end+{off}s", [mA] + ([mBr] if off in (15, 90) else []))
        time.sleep(20)
        reached = "yes" in as_person(B, "root", f"test -f ~/drive/{SPACE}/late-after-end.txt && echo yes")
        LATE[("end", "A:u")] = reached
        recheck_notices("end+")
        log(f"the late file reached the space: {reached}; A's ~/drive-unsaved: {CAPS[('end+90s', 'A:u')]['cap'].get('unsaved')}")
        rows = page("a6")["rows"]
        live = {c.sstate().get("session") for c in (CAPS[("end+90s", "B:root")],)}
        check_rows(Ctx(moment="end+90s", machine="admin", cap={"at": time.time(), "entries": {}}, truth=truth()), [r for r in rows if r.startswith("Machine")], live | {CAPS[("end+90s", "B:root")].sstate().get("session")} | {CAPS[("connected+20s", "B:v")].sstate().get("session")})
        a60 = [CAPS[k] for k in CAPS if k[0] in ("end+60s", "end+90s") and k[1] == "A:u"]
        def gone(c): return [k for k, e in c["cap"]["entries"].items() if e["kind"] == "link" and c.readable(e)]
        first = next((c for c in a60 if c["cap"]["at"] - EV["end"] <= 80), a60[0])
        promise("End: that machine loses its folders within about a minute", not gone(first), f"still readable at +{round(first['cap']['at'] - EV['end'])} s: {gone(first)}")
        promise("End: a writable space is cut first", (CAPS[("end+15s", "A:u")].entry(SPACE) or {}).get("kind") == "file", f"space at +15 s: {(CAPS[('end+15s', 'A:u')].entry(SPACE) or {}).get('kind')}")
        bb = CAPS[("end+90s", "B:root")]
        promise("End: the token and its other machines keep working", all(bb.readable(e) for e in bb["cap"]["entries"].values() if e["kind"] == "link") and bb.writes(bb.entry(SPACE)), "B (same token) lists, reads, saves")
        MEASURES["end: A's file saved right after the click reached the space"] = reached

        # 4. A tries to get back: first by key, then the command again
        rc = as_person(A, "u", "sudo drive2disk reconnect; echo exit=$?")
        save("reconnect-after-end.txt", rc)
        c = snap("reconnect-by-key", [mA])["A:u"]
        claim(c, "reconnect", "sudo drive2disk reconnect (after End)", "info", rc.strip()[-300:])
        out, secs = paste(A, "u", "t1"); save("repaste-after-end.txt", out)
        c = snap("repaste", [mA])["A:u"]; check_connect(c, out)
        promise("End: the machine can connect again by running the command", "exit=0" in out and all(c.readable(e) for e in c["cap"]["entries"].values() if e["kind"] == "link"), f"exit {'0' if 'exit=0' in out else 'non-zero'}; {secs} s")
        promise("Reconnect after End: the refusal points to what works (the command again), not to a new token", "Run the one command" in rc and "Ask the admin for a new command" not in rc, rc.strip().splitlines()[-2][-160:] if len(rc.strip().splitlines()) > 1 else rc.strip())
        promise("Re-paste: no ACCESS-ENDED.txt is left on a machine whose folders all work again", "ACCESS-ENDED.txt" not in c["cap"]["entries"], f"~/drive holds: {sorted(c['cap']['entries'])}")

        # 5. the admin revokes T1 (A and B root)
        rec = page("a7", f"{PFX}-t1"); EV["revoke"] = iso_ms(rec["revokedAt"]) - rec["secondsToRevoked"]; save("page-a7.json", rec)
        wrote = {}
        for label, sb, person in (mA, mBr):
            o = as_person(sb, person, f"echo '{MARK} late after revoke' > ~/drive/{SPACE}/late-after-revoke-{person}.txt; echo rc=$?").strip()
            wrote[label] = o.endswith("rc=0"); MEASURES[f"revoke: {label} saved a file right after the click"] = f"{'saved' if wrote[label] else 'refused'} ({o.splitlines()[0][-70:]})"
            log(f"{label} late write after revoke:", o[-80:])
        for off in (2, 15, 60, 90):
            at("revoke", off)
            snap(f"revoke+{off}s", [mA, mBr])
        for label in ("A:u", "B:root"):
            c = CAPS[("revoke+60s", label)]
            promise(f"Revoke: reads stop within about a minute, on every machine ({label})", not gone(c), f"still readable at +{round(c['cap']['at'] - EV['revoke'])} s: {gone(c)}")
        there = as_person(B, "v", f"ls ~/drive/{SPACE}/ | grep late-after-revoke")
        for label, _, person in (mA, mBr):
            LATE[("revoke", label)] = (f"late-after-revoke-{person}.txt" in there) if wrote[label] else None
            MEASURES[f"revoke: {label}'s late file reached the space"] = LATE[("revoke", label)]
        log("files saved right after the revoke that reached the space:", {k[1]: v for k, v in LATE.items() if k[0] == "revoke"})
        recheck_notices("revoke+")
        c90 = {l: CAPS[("revoke+90s", l)] for l in ("A:u", "B:root")}
        log("after revoke +90 s, still readable:", {l: gone(c) for l, c in c90.items()})

        # 6. the admin removes a Drive folder T2 has (then adds it back), and deletes the space
        link = next(f["link"] for f in api("GET", "/admin/api/state")["folders"] if f["title"] == RO2)
        rec = page("a8", RO2); EV["remove"] = iso_ms(rec["removedAt"]) - rec["secondsToGone"]; save("page-a8.json", rec)
        for off in (2, 15, 60, 90):
            at("remove", off)
            snap(f"remove+{off}s", [mBv])
        c = CAPS[("remove+90s", "B:v")]
        promise("Remove folder: every reader token loses it (the machine too)", (c.entry(RO2) or {}).get("kind") != "link" or not c.readable(c.entry(RO2)), f"{RO2} on v at +90 s: {(c.entry(RO2) or {}).get('kind')}, readable {c.readable(c.entry(RO2))}")
        rec = page("s7", SPACE); EV["delete"] = iso_ms(rec["removedAt"]) - rec["secondsToGone"]; save("page-s7.json", rec)
        for off in (2, 15, 60, 90):
            at("delete", off)
            snap(f"delete+{off}s", [mBv], {"space_deleted": True})
        c = CAPS[("delete+90s", "B:v")]
        promise("Delete space: its files are gone on every machine", not c.readable(c.entry(SPACE)) or "from-a.txt" not in c.entry(SPACE)["probe"]["ls"]["out"], f"space on v at +90 s: {(c.entry(SPACE) or {}).get('kind')}")
        page("a1", link)     # the folder goes back (the link stays in memory and in the page's own masked field)
        log(f"{RO2} added back")
    finally:
        for sb in sbs:
            try: sb.delete()
            except Exception as e: log("sandbox delete:", e)
        try:
            for t in api("GET", "/admin/api/state")["tokens"]:
                if t["name"].startswith(PFX + "-") and t["status"] == "active": api("POST", f"/admin/api/tokens/{t['id']}/revoke", {})
            for f in api("GET", "/admin/api/state")["folders"]:
                if f["title"] == SPACE: api("POST", f"/admin/api/folders/{f['key']}/remove", {"confirm": SPACE})
        except Exception as e: log("cleanup:", e)
        report()


def report():
    save("claims.json", CLAIMS); save("promises.json", PROMISES); save("measures.json", MEASURES)
    n = {v: sum(1 for c in CLAIMS if c["verdict"] == v) for v in ("true", "FALSE", "unchecked", "info")}
    checked = n["true"] + n["FALSE"]
    doc = sum(1 for c in CLAIMS if c["verdict"] == "unchecked" and c["why"] == "documentation")
    lines = [f"# Journey audit {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(T0))}", "",
             f"Lines shown to a person or the admin: {len(CLAIMS)}. Checked against ground truth: {checked} "
             f"({n['true']} true, {n['FALSE']} FALSE). Not checkable by any rule: {n['unchecked']}, of which {doc} are README prose "
             f"(coverage {round(100 * checked / max(1, checked + n['unchecked']))}% of all, {round(100 * checked / max(1, checked + n['unchecked'] - doc))}% of statements of fact). Info: {n['info']}.", "",
             "## Promises", ""] + [f"- **{p['verdict']}**: {p['promise']} ({p['why']})" for p in PROMISES] \
            + ["", "## Measured", ""] + [f"- {k}: {v}" for k, v in MEASURES.items()] + ["", "## FALSE lines", ""]
    seen = set()
    for c in CLAIMS:
        if c["verdict"] != "FALSE": continue
        k = (c["surface"], re.sub(r"\d", "#", scrub(c["line"]))[:120], c["why"][:80])
        if k in seen: continue
        seen.add(k)
        lines.append(f"- `{c['moment']}` {c['machine']} [{c['surface']}] `{c['line'][:200]}`: {c['why']}")
    lines += ["", "## Unchecked line shapes", ""]
    shapes = {}
    for c in CLAIMS:
        if c["verdict"] == "unchecked":
            k = (c["surface"].split(" ")[0], re.sub(r"\d+", "#", scrub(c["line"]))[:110]); shapes[k] = shapes.get(k, 0) + 1
    for (s, l), k in sorted(shapes.items(), key=lambda x: -x[1])[:80]: lines.append(f"- {s} ×{k}: `{l}`")
    save("summary.md", "\n".join(lines) + "\n")
    log("SUMMARY", json.dumps(n), json.dumps([p["verdict"] for p in PROMISES]))


if __name__ == "__main__":
    main()
