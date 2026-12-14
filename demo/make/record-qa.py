"""End-to-end QA of the person's and the admin's flows, recorded, against the deployed service.

A fresh Archil sandbox (Ubuntu 24.04, a person u with sudo) is the machine. A headless browser
(demo/make/qa-browser.mjs) is the admin and the person; the person signs in through the test-only QA route
(POST /me/qa-signin, a synthetic @qa.drive2disk.invalid address) instead of Cloudflare Access.

    python3 demo/make/record-qa.py OUT        (from the repository root; about 20 minutes)

Flow: the admin shares Reports (read-only) and team-notes (writable) with the QA person; the machine runs the one
command and gets a pairing ID; the person signs in, opens the link and approves with "keep connected" ticked; the
machine connects by itself once approved (nothing run again) and uses the folders; the person and the admin see the machine; the person ends it
and the machine says so; it pairs again with keep unticked (one session); rclone is killed and the guard remounts;
the admin ends it. Cleanup revokes the QA grant and deletes the sandbox.

OUT/transcript.json holds every terminal command and browser step with real start and end times, for the renderer.
OUT/checks.json holds each expectation and whether it held. Secrets, disk IDs, emails and the service's address
are scrubbed from everything written. OUT/browser-state.json (the QA cookie) is scratch: never commit OUT."""
import base64, json, os, re, shlex, signal, subprocess, sys, time, urllib.request
import archil
archil.configure(api_key=os.environ.get("ARCHIL_API_KEY", "key-dummy-proxy-injected"), region=os.environ.get("ARCHIL_REGION", "aws-us-east-1"), timeout=120)

ROOT = os.getcwd()
BASE = os.environ.get("BASE", "https://archil-spike-d.example.workers.dev")
ADMIN_FILE = f"{ROOT}/app/worker/.secrets/ds-admin-token"
OUT = os.path.abspath(sys.argv[1])
os.makedirs(OUT, exist_ok=True)
SHOWN_BASE = "https://drive2disk.example.workers.dev"
QA_EMAIL = "tester@qa.drive2disk.invalid"
GRANT = "QA tester"
HOST = "qa-sandbox"
T0 = time.time()
events, checks = [], []


def scrub(t):
    t = re.sub(r"ds[a-z]_[A-Za-z0-9_-]{12,}", "••••••••", t)
    t = re.sub(r"dsk-[0-9a-f]{12,}", "dsk-…", t)
    t = t.replace(QA_EMAIL, "tester@qa…")
    t = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}", "<email>", t)
    t = t.replace(BASE.rstrip("/"), SHOWN_BASE)
    t = re.sub(r"Drive folder ID [A-Za-z0-9_-]{20,}", "Drive folder ID …", t)
    t = re.sub(r"\bid [A-Za-z0-9_-]{6,}\.\.\.", "id …", t)                    # partial Drive file IDs in search output
    t = re.sub(r"\b(?=[A-Za-z0-9_-]*[0-9])(?=[A-Za-z0-9_-]*[A-Z])[A-Za-z0-9_-]{25,}\b", "…", t)   # Drive-ID-shaped
    return t


def log(*a):
    line = scrub(f"[{time.time() - T0:7.1f}s] " + " ".join(str(x) for x in a))
    print(line, flush=True)
    with open(f"{OUT}/run.log", "a") as f:
        f.write(line + "\n")


def check(name, ok, detail=""):
    checks.append({"check": name, "ok": bool(ok), "detail": scrub(str(detail))[:300]})
    log(("PASS " if ok else "FAIL ") + name, scrub(str(detail))[:160])


def admin(method, path, body=None):
    req = urllib.request.Request(BASE + path, data=None if body is None else json.dumps(body).encode(), method=method,
        headers={"x-drive2disk-token": open(ADMIN_FILE).read().strip(), "content-type": "application/json", "user-agent": "qa-recorder/1"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def sh(sb, script, timeout=280):
    b = base64.b64encode(script.encode()).decode()
    r = sb.exec(f"echo {b} | base64 -d > /tmp/s.sh && bash /tmp/s.sh", timeout_seconds=timeout)
    return (r.stdout or "") + (r.stderr or "")


def term(sb, step, display, cmd=None, timeout=280):
    """Run cmd (default: display) as the person u in their own shell; log what they typed and what they saw."""
    start = time.time()
    out = sh(sb, f"su u -s /bin/bash -c {shlex.quote('cd ~; ' + (cmd or display))} 2>&1; echo \"__rc=$?\"", timeout)
    end = time.time()
    m = re.search(r"__rc=(\d+)\s*$", out)
    rc = int(m.group(1)) if m else None
    out = re.sub(r"\n?__rc=\d+\s*$", "", out)
    events.append({"pane": "machine", "step": step, "display": display, "start": start, "end": end, "exit": rc, "out": scrub(out.rstrip())})
    log(f"{step} $ {display}  ({end - start:.1f} s, exit {rc})")
    return out, rc


n_browser = 0
def browser(step, *args):
    """One browser step, recorded by qa-browser.mjs into OUT/browser/<n>-<step>/."""
    global n_browser
    n_browser += 1
    start = time.time()
    p = subprocess.run(["node", "demo/make/qa-browser.mjs", OUT, str(n_browser), step, *args], cwd=ROOT, capture_output=True, text=True, timeout=180)
    end = time.time()
    d = f"{OUT}/browser/{n_browser}-{step}"
    rec = json.load(open(f"{d}/step.json")) if os.path.exists(f"{d}/step.json") else {"ok": False, "error": scrub(p.stderr[-300:])}
    said = [scrub(s) for s in rec.get("said", [])]
    events.append({"pane": "browser", "step": step, "args": [scrub(a) for a in args], "dir": os.path.relpath(d, OUT), "start": start, "end": end,
                   "ok": rec.get("ok"), "said": said, "error": scrub(rec.get("error", ""))})
    log(f"browser {n_browser}-{step} ({end - start:.1f} s) ok={rec.get('ok')}", rec.get("error", "")[:200])
    return rec.get("ok"), " | ".join(said)


def pairing_id(out):
    m = re.search(r"\b([2-9A-HJ-NP-Z]{4}-[2-9A-HJ-NP-Z]{4})\b", out)
    return m.group(1) if m else None


def session_of(sb):
    st = sh(sb, "cat /var/lib/drive2disk/*/state.json 2>/dev/null | head -c 6000")
    m = re.search(r'"session"\s*:\s*"([0-9a-f]{8})"', st)
    return m.group(1) if m else None


def wait_for(sb, cmd, pattern, limit=240, every=10):
    """Poll cmd as u (not shown) until its output matches pattern; returns (matched, seconds)."""
    t = time.time()
    while time.time() - t < limit:
        out = sh(sb, f"su u -s /bin/bash -c {shlex.quote('cd ~; ' + cmd)} 2>&1")
        if re.search(pattern, out, re.I):
            return True, time.time() - t
        time.sleep(every)
    return False, time.time() - t


ONE = f"curl -fsSL {BASE}/get | sh"
SHOWN_ONE = f"curl -fsSL {SHOWN_BASE}/get | sh"
sb = None
signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))   # stopped: still clean up
try:
    sb = archil.create_sandbox(name="sb-qa", base_image="ubuntu:24.04", idle_ttl_seconds=3600, max_ttl_seconds=2 * 3600, on_timeout="delete")
    sh(sb, "useradd -m -s /bin/bash u; echo ok")
    sh(sb, "setsid -f sh -c 'apt-get update -qq >/tmp/apt.log 2>&1; apt-get install -y -qq curl ca-certificates sudo procps >>/tmp/apt.log 2>&1; touch /tmp/apt.done' </dev/null >/dev/null 2>&1; echo started")
    for _ in range(90):
        if "yes" in sh(sb, "test -f /tmp/apt.done && echo yes || echo no"):
            break
        time.sleep(5)
    sh(sb, f"printf 'u ALL=(ALL) NOPASSWD: ALL\\n' > /etc/sudoers.d/u; chmod 440 /etc/sudoers.d/u; hostname {HOST} 2>/dev/null; echo '127.0.1.1 {HOST}' >> /etc/hosts; echo ok")
    log("machine ready")

    # A. The admin shares two folders with the person's email. No command is shown.
    ok, said = browser("admin-share", GRANT, QA_EMAIL, "Reports,team-notes", "team-notes")
    check("admin shares by email; no command shown", ok and "Shared with" in said, said)

    # B. The machine asks: no token anywhere; it prints a pairing ID and the /me link.
    out, rc = term(sb, "B-ask", SHOWN_ONE, ONE)
    pid = pairing_id(out)
    check("machine gets a pairing ID and the /me?pair link", pid and "/me?pair=" in out and "only you can approve" in out, out[-300:])
    if not pid:
        raise SystemExit("no pairing ID")
    # Not at a terminal (an agent's tool): it ends at once with code 3, and a waiter stays on the machine.
    check("not at a terminal: ends at once (exit 3), says it connects by itself", rc == 3 and "connects by itself" in out, f"exit {rc}")
    w = sh(sb, "pgrep -f 'connect.py' | wc -l; cat /var/lib/drive2disk/*/pairing.waiter 2>/dev/null")
    check("a waiter runs on the machine", w.split()[0] != "0", w)
    out, rc = term(sb, "B-ask", SHOWN_ONE, ONE)
    check("running it again while waiting keeps the same pairing", pairing_id(out) == pid and "waiting for pairing" in out and rc == 3, out[-200:])

    # C. The person signs in and approves in the browser, keep connected ticked.
    ok, said = browser("qa-signin", QA_EMAIL)
    check("QA sign-in", ok, said)
    ok, said = browser("me-approve", pid, "1")
    last = said.split(" | ")[-1]
    check("person approves with keep ticked", ok and last.startswith("Approved") and "renews itself" in last, last)

    # D. The machine connects by itself: nothing is run again.
    t_ok = time.time()
    hit, secs = wait_for(sb, "ls ~/drive", r"team-notes", limit=120, every=2)
    check(f"the machine connects by itself after the approval (folders after {time.time() - t_ok:.0f} s)", hit, "")
    out, _ = term(sb, "D-use", "sudo sh -c 'tail -8 /var/lib/drive2disk/*/pairing.log'")
    check("the waiter says it connected", "Approved. Connecting" in out, out[-300:])
    w = sh(sb, "pgrep -f 'connect.py' | wc -l; ls /var/lib/drive2disk/*/ | grep -c 'pairing.json\\|pairing.waiter'")
    check("waiter gone, pairing secret deleted", w.split()[:2] == ["0", "0"], w)
    out, _ = term(sb, "D-use", "ls ~/drive")
    term(sb, "D-use", "drive2disk status | grep Access")
    check("both folders under ~/drive", "Reports" in out and "team-notes" in out, out)
    term(sb, "D-use", "drive2disk status | head -8")
    out, _ = term(sb, "D-use", "drive2disk search evacuation drills | head -10")
    out, rc = term(sb, "D-use", "touch ~/drive/Reports/qa.txt")
    check("Reports is read-only", rc != 0, out)
    out, rc = term(sb, "D-use", "echo checked by QA > ~/drive/team-notes/qa-check.txt && cat ~/drive/team-notes/qa-check.txt && rm ~/drive/team-notes/qa-check.txt && echo removed")
    check("team-notes is writable", rc == 0 and "removed" in out, out)
    session = session_of(sb)
    log("session:", session)

    # E. Both pages show the machine.
    ok, said = browser("me-view")
    check("person's page lists the machine, keeps itself connected", ok and HOST in said and "keeps itself connected" in said, said[:300])
    ok, said = browser("admin-view")
    check("admin page loads", ok, said[:200])

    # F. The person ends the machine; the machine says who ended it.
    ok, said = browser("me-end", session or HOST)
    check("person ends the machine from /me", ok, said[-200:])
    hit, secs = wait_for(sb, "drive2disk status", r"approved for ended|ended its access")
    out, _ = term(sb, "F-ended", "drive2disk status | head -6")
    check(f"machine reports the person ended it (after {secs:.0f} s)", hit, out)
    hit, secs = wait_for(sb, "cat ~/drive/ACCESS-ENDED.txt 2>/dev/null", r"team-notes", limit=180)
    out, _ = term(sb, "F-ended", "ls ~/drive ~/drive/team-notes 2>&1 | head -8; tail -3 ~/drive/ACCESS-ENDED.txt")
    check(f"the writable space is taken away (after {secs:.0f} s)", hit, out)

    # G. Pair again, keep unticked: one session. This time at a terminal (script gives it one): the command waits,
    # shows the approval arrive, mounts and ends with 0.
    start = time.time()
    sh(sb, "rm -f /tmp/g.out /tmp/g.rc; setsid -f su u -s /bin/bash -c " + shlex.quote(f"cd ~; script -qefc {shlex.quote(ONE)} /tmp/g.out >/dev/null 2>&1; echo $? > /tmp/g.rc") + " </dev/null >/dev/null 2>&1; echo started")
    hit, _ = wait_for(sb, "cat /tmp/g.out 2>/dev/null", r"Waiting for the approval", limit=120, every=2)
    pid2 = pairing_id(sh(sb, "cat /tmp/g.out 2>/dev/null"))
    g_out = sh(sb, "cat /tmp/g.out")
    check("ended machine asks for a new pairing, and waits at the terminal", hit and bool(pid2) and pid2 != pid and "You ended this machine's access" in g_out, g_out[-300:])
    if pid2:
        # A second run at a terminal while the waiter waits: same pairing, and it keeps watching (no early end).
        o2 = sh(sb, "su u -s /bin/bash -c " + shlex.quote(f"cd ~; timeout 8 script -qefc {shlex.quote(ONE)} /tmp/g2.out >/dev/null 2>&1; echo rc=$?; head -c 400 /tmp/g2.out; echo; grep -c 'Waiting for the approval' /tmp/g2.out"))
        check("a second run at a terminal shows the same pairing and keeps watching", pairing_id(o2) == pid2 and "waiting for pairing" in o2 and "rc=124" in o2, o2[:400])
        ok, said = browser("me-approve", pid2, "0")
        last = said.split(" | ")[-1]
        check("person approves with keep unticked", ok and last.startswith("Approved") and "one session of at most" in last, last)
        done, secs = wait_for(sb, "cat /tmp/g.rc 2>/dev/null", r"^\d+", limit=180, every=2)
        g_out, g_rc = sh(sb, "cat /tmp/g.out"), sh(sb, "cat /tmp/g.rc").strip()
        events.append({"pane": "machine", "step": "G-again", "display": SHOWN_ONE, "start": start, "end": time.time(), "exit": int(g_rc) if g_rc.isdigit() else None,
                       "out": scrub(re.sub(r"(?m)^Script (started|done) on .*\n?", "", g_out.replace("\r", "")).rstrip())})
        log(f"G-again $ {SHOWN_ONE}  (at a terminal, exit {g_rc})")
        check(f"the waiting command mounts once approved and ends with 0 ({secs:.0f} s after the approval)", done and g_rc == "0" and "Approved. Connecting" in g_out, g_out[-300:])
        out, _ = term(sb, "G-again", "drive2disk status | head -8")
        session = session_of(sb)
        ok, said = browser("me-view")
        check("person's page shows one session with its end", ok and "one session, ends" in said, said[:300])

        # H. A crash: rclone is killed; the guard mounts again.
        term(sb, "H-crash", "pgrep -a rclone | sed 's/--config.*//' | head -3")
        out, _ = term(sb, "H-crash", "sudo pkill -9 -x rclone; sleep 2; ls ~/drive/Reports 2>&1 | head -3")
        back, secs = wait_for(sb, "ls ~/drive/Reports >/dev/null 2>&1 && ls ~/drive/team-notes >/dev/null 2>&1 && echo BOTH-READABLE", r"BOTH-READABLE", limit=420)
        out, rc = term(sb, "H-crash", "ls ~/drive/Reports | head -5 && drive2disk status | head -6")
        check(f"guard mounts both folders again after rclone is killed (after {secs:.0f} s)", back and rc == 0 and "Transport endpoint" not in out, out)

        # I. The admin ends it (the session as it is now: a remount may have re-keyed it).
        session = session_of(sb) or session
        log("session:", session)
        ok, said = browser("admin-end", session or "")
        check("admin ends the machine", ok, said)
        hit, secs = wait_for(sb, "drive2disk status", r"admin ended")
        out, _ = term(sb, "I-admin", "drive2disk status | head -6")
        check(f"machine reports the admin ended it (after {secs:.0f} s)", hit, out)
        if back:     # only meaningful when the folders were readable again before the End
            hit2, secs = wait_for(sb, "ls ~/drive/Reports >/dev/null 2>&1 && echo STILL-READS || echo STOPPED", r"STOPPED", limit=180)
            out, _ = term(sb, "I-admin", "ls ~/drive/Reports 2>&1 | head -3; ls ~/drive")
            check(f"read-only folder stops reading after the admin's End (after {secs:.0f} s)", hit2, out)
        else:
            log("[untested] read-only folder after the admin's End: the folders were not mounted again first")
finally:
    json.dump(events, open(f"{OUT}/transcript.json", "w"), indent=1)
    json.dump(checks, open(f"{OUT}/checks.json", "w"), indent=1)
    try:
        for t in admin("GET", "/admin/api/state")["tokens"]:
            if t.get("owner") == QA_EMAIL and not t.get("revoked_at"):
                admin("POST", f"/admin/api/tokens/{t['id']}/revoke")
                log("QA grant revoked")
    except Exception as e:
        log("revoke:", e)
    if sb:
        try:
            sb.delete()
            log("sandbox deleted")
        except Exception as e:
            log("sandbox delete:", e)
    log(f"checks: {sum(c['ok'] for c in checks)}/{len(checks)} held")
