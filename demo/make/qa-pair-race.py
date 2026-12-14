"""Pass 12 on the deployed service: three runs of the one command at the same moment on a fresh machine (an agent that
retries, two tools). Before pass 12 each could pair: several pairing IDs, several waiters, and an ID shown that
nothing would ever collect (results/tear.md, pass 12).

A fresh Archil sandbox (Ubuntu 24.04, a person u with sudo); the person is the test-only QA sign-in, as in
record-qa.py, whose helpers this repeats. Checks: one pairing ID across the three outputs, one waiter, the person
approves that ID and the machine connects by itself; the waiter then ends and the pairing secret is gone.

    python3 demo/make/qa-pair-race.py OUT        (from the repository root; about 5 minutes; needs DS_QA_KEY set)

OUT/run.log and OUT/checks.json are scrubbed as record-qa.py scrubs; OUT/browser* is scratch (never commit it)."""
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
checks = []
ONE = f"curl -fsSL {BASE}/get | sh"
N = 3


def scrub(t):
    t = re.sub(r"ds[a-z]_[A-Za-z0-9_-]{12,}", "••••••••", t)
    t = re.sub(r"dsk-[0-9a-f]{12,}", "dsk-…", t)
    t = t.replace(QA_EMAIL, "tester@qa…")
    t = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}", "<email>", t)
    return t.replace(BASE.rstrip("/"), SHOWN_BASE)


def log(*a):
    line = scrub(f"[{time.time() - T0:7.1f}s] " + " ".join(str(x) for x in a))
    print(line, flush=True)
    with open(f"{OUT}/run.log", "a") as f:
        f.write(line + "\n")


def check(name, ok, detail=""):
    checks.append({"check": name, "ok": bool(ok), "detail": scrub(str(detail))[:600]})
    log(("PASS " if ok else "FAIL ") + name, scrub(str(detail))[:300])


def admin(method, path, body=None):
    req = urllib.request.Request(BASE + path, data=None if body is None else json.dumps(body).encode(), method=method,
        headers={"x-drive2disk-token": open(ADMIN_FILE).read().strip(), "content-type": "application/json", "user-agent": "qa-recorder/1"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def sh(sb, script, timeout=280):
    b = base64.b64encode(script.encode()).decode()
    r = sb.exec(f"echo {b} | base64 -d > /tmp/s.sh && bash /tmp/s.sh", timeout_seconds=timeout)
    return (r.stdout or "") + (r.stderr or "")


n_browser = 0
def browser(step, *args):
    global n_browser
    n_browser += 1
    p = subprocess.run(["node", "demo/make/qa-browser.mjs", OUT, str(n_browser), step, *args], cwd=ROOT, capture_output=True, text=True, timeout=180)
    d = f"{OUT}/browser/{n_browser}-{step}"
    rec = json.load(open(f"{d}/step.json")) if os.path.exists(f"{d}/step.json") else {"ok": False, "error": scrub(p.stderr[-300:])}
    log(f"browser {n_browser}-{step} ok={rec.get('ok')}", rec.get("error", "")[:200])
    return rec.get("ok"), " | ".join(scrub(s) for s in rec.get("said", []))


def ids(out):
    return set(re.findall(r"\b([2-9A-HJ-NP-Z]{4}-[2-9A-HJ-NP-Z]{4})\b", out))


sb = None
signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
try:
    sb = archil.create_sandbox(name="sb-qa-race", base_image="ubuntu:24.04", idle_ttl_seconds=3600, max_ttl_seconds=2 * 3600, on_timeout="delete")
    sh(sb, "useradd -m -s /bin/bash u; echo ok")
    sh(sb, "setsid -f sh -c 'apt-get update -qq >/tmp/apt.log 2>&1; apt-get install -y -qq curl ca-certificates sudo procps >>/tmp/apt.log 2>&1; touch /tmp/apt.done' </dev/null >/dev/null 2>&1; echo started")
    for _ in range(90):
        if "yes" in sh(sb, "test -f /tmp/apt.done && echo yes || echo no"):
            break
        time.sleep(5)
    sh(sb, f"printf 'u ALL=(ALL) NOPASSWD: ALL\\n' > /etc/sudoers.d/u; chmod 440 /etc/sudoers.d/u; hostname {HOST} 2>/dev/null; echo '127.0.1.1 {HOST}' >> /etc/hosts; echo ok")
    log("machine ready")
    ok, said = browser("admin-share", GRANT, QA_EMAIL, "Reports,team-notes", "team-notes")
    check("admin shares by email", ok and "Shared with" in said, said)

    # Three runs at once, as the person, none at a terminal.
    runs = " ".join(f"( {ONE} > /tmp/r{i}.txt 2>&1; echo \"__rc=$?\" >> /tmp/r{i}.txt ) &" for i in range(N))
    raw = sh(sb, f"su u -s /bin/bash -c {shlex.quote('cd ~; ' + runs + ' wait; for i in ' + ' '.join(map(str, range(N))) + '; do cat /tmp/r$i.txt; echo ====; done')}")
    outs = [o for o in raw.split("====") if o.strip()][:N]
    rcs = [int(m.group(1)) if (m := re.search(r"__rc=(\d+)", o)) else None for o in outs]
    shown = set().union(*(ids(o) for o in outs)) if outs else set()
    for i, o in enumerate(outs):
        log(f"run {i}: exit {rcs[i]}; " + " / ".join(l.strip() for l in o.splitlines() if l.strip() and "__rc" not in l)[:400])
    check(f"{N} runs at once all end (exit 3)", len(outs) == N and all(r == 3 for r in rcs), f"exits {rcs}")
    check("one pairing ID across the runs", len(shown) == 1, f"IDs shown: {sorted(shown)}")
    paired = sum("No drive2disk token reached the service" in o for o in outs)
    check("exactly one run asked the service for a pairing", paired == 1, f"{paired} runs said they ask to be paired")
    check("every other run says what it waits on, and sent nothing",
          all("waiting for pairing" in o or "connecting this machine right now" in o for o in outs if "No drive2disk token reached" not in o), "")
    time.sleep(2)
    w = sh(sb, "pgrep -fc 'connect.py'; ls /var/lib/drive2disk/*/ | grep -c '^pairing.json$'")
    check("one waiter, one pairing secret", w.split()[:2] == ["1", "1"], w)
    pid = next(iter(shown)) if len(shown) == 1 else None
    if not pid:
        raise SystemExit("no single pairing ID")

    ok, said = browser("qa-signin", QA_EMAIL)
    check("QA sign-in", ok, said)
    ok, said = browser("me-approve", pid, "1")
    check("person approves the ID shown", ok and said.split(" | ")[-1].startswith("Approved"), said.split(" | ")[-1])
    t = time.time()
    hit = False
    while time.time() - t < 120:
        if "team-notes" in sh(sb, "su u -s /bin/bash -c 'ls ~/drive' 2>&1"):
            hit = True
            break
        time.sleep(2)
    check(f"the machine connects by itself (folders after {time.time() - t:.0f} s)", hit, "")
    time.sleep(3)
    w = sh(sb, "pgrep -fc 'connect.py'; ls /var/lib/drive2disk/*/ | grep -c '^pairing.json$'; grep -c 'Approved. Connecting' /var/lib/drive2disk/*/pairing.log; cat /var/lib/drive2disk/*/pairing.exit")
    check("waiter said it connected, ended with exit 0, and the pairing secret is gone", w.split()[:4] == ["0", "0", "1", "0"], w)
finally:
    json.dump(checks, open(f"{OUT}/checks.json", "w"), indent=1)
    try:
        for tk in admin("GET", "/admin/api/state")["tokens"]:
            if tk.get("owner") == QA_EMAIL and not tk.get("revoked_at"):
                admin("POST", f"/admin/api/tokens/{tk['id']}/revoke")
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
