"""Records machine pairing, live, against the deployed service: a fresh Archil sandbox (Ubuntu 24.04, a person u with
sudo) runs the one command with no token, gets a pairing ID, and waits; the agent approves the ID through the
signed-in person's drive2disk MCP connector (that call is made outside this script: it writes OUT/agent.json, the
call and the answer as the agent saw them); the sandbox runs the same command again and mounts what was approved.

    python3 demo/make/record-pairing.py OUT        (from the repository root; runs until the approval or 9 minutes)

Every terminal command is logged with its real start and end (OUT/transcript.json), so render-pairing.mjs replays
real output at real speed. Keys, secrets, disk IDs and the service's address are scrubbed from everything written.
The sandbox is deleted at the end; its session is ended through the admin API (it was made for this recording)."""
import base64, json, os, re, shlex, signal, sys, time, urllib.request
import archil
archil.configure(api_key=os.environ.get("ARCHIL_API_KEY", "key-dummy-proxy-injected"), region=os.environ.get("ARCHIL_REGION", "aws-us-east-1"), timeout=120)

ROOT = os.getcwd()
BASE = os.environ.get("BASE", "https://archil-spike-d.example.workers.dev")
ADMIN_FILE = f"{ROOT}/app/worker/.secrets/ds-admin-token"
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
SHOWN_BASE = "https://drive2disk.example.workers.dev"
T0 = time.time()
events = []


def scrub(t):
    t = re.sub(r"ds[a-z]_[A-Za-z0-9_-]{12,}", "••••••••", t)
    t = re.sub(r"dsk-[0-9a-f]{12,}", "dsk-…", t)
    t = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[a-z]{2,}", "<email>", t)
    t = t.replace(BASE.rstrip("/"), SHOWN_BASE)
    t = re.sub(r"Drive folder ID [A-Za-z0-9_-]{20,}", "Drive folder ID …", t)
    t = re.sub(r"\b(?=[A-Za-z0-9_-]*[0-9])(?=[A-Za-z0-9_-]*[A-Z])[A-Za-z0-9_-]{25,}\b", "…", t)   # Drive-ID-shaped
    return t


def log(*a):
    line = scrub(f"[{time.time() - T0:7.1f}s] " + " ".join(str(x) for x in a))
    print(line, flush=True)
    with open(f"{OUT}/run.log", "a") as f:
        f.write(line + "\n")


def admin(method, path, body=None):
    req = urllib.request.Request(BASE + path, data=None if body is None else json.dumps(body).encode(), method=method,
        headers={"x-drive2disk-token": open(ADMIN_FILE).read().strip(), "content-type": "application/json", "user-agent": "demo-recorder/1"})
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
    return out


ONE = f"curl -fsSL {BASE}/get | sh"
SHOWN_ONE = f"curl -fsSL {SHOWN_BASE}/get | sh"
sb = None
signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))   # stopped: still clean up
try:
    sb = archil.create_sandbox(name="sb-pairing", base_image="ubuntu:24.04", idle_ttl_seconds=3600, max_ttl_seconds=2 * 3600, on_timeout="delete")
    sh(sb, "useradd -m -s /bin/bash u; echo ok")
    sh(sb, "setsid -f sh -c 'apt-get update -qq >/tmp/apt.log 2>&1; apt-get install -y -qq curl ca-certificates sudo >>/tmp/apt.log 2>&1; touch /tmp/apt.done' </dev/null >/dev/null 2>&1; echo started")
    for _ in range(90):
        if "yes" in sh(sb, "test -f /tmp/apt.done && echo yes || echo no"):
            break
        time.sleep(5)
    sh(sb, "printf 'u ALL=(ALL) NOPASSWD: ALL\\n' > /etc/sudoers.d/u; chmod 440 /etc/sudoers.d/u; hostname agent-sandbox 2>/dev/null; echo '127.0.1.1 agent-sandbox' >> /etc/hosts; echo ok")
    log("machine ready")

    # 1. The machine asks: no token anywhere.
    term(sb, "1-ask", "env | grep -c DRIVE2DISK; ls ~/drive 2>&1")
    out = term(sb, "1-ask", SHOWN_ONE, ONE)
    m = re.search(r"\b([2-9A-HJ-NP-Z]{4}-[2-9A-HJ-NP-Z]{4})\b", out)
    if not m:
        raise SystemExit("no pairing ID in the output")
    open(f"{OUT}/pairing-id", "w").write(m.group(1))
    log("pairing ID:", m.group(1))
    # What the machine holds while it waits: a secret only root can read; what left it was a hash.
    term(sb, "1-ask", "sudo sh -c 'stat -c \"%U %a %n\" /var/lib/drive2disk/*/pairing.json'")
    term(sb, "1-ask", "cat /var/lib/drive2disk/*/pairing.json")      # the person cannot even list root's store

    # 2. The agent approves (outside this script), within the 10 minutes.
    t = time.time()
    while not os.path.exists(f"{OUT}/agent.json"):
        if time.time() - t > 540:
            raise SystemExit("no approval within 9 minutes")
        time.sleep(2)
    log("approved by the agent")

    # 3. The machine collects: the same command again.
    term(sb, "3-collect", SHOWN_ONE, ONE)
    term(sb, "3-collect", "ls ~/drive ~/drive/Reports")
    term(sb, "3-collect", "drive2disk status | head -6")
    term(sb, "3-collect", "touch ~/drive/Reports/note.txt")
    term(sb, "3-collect", "drive2disk search evacuation drills | head -12")
    term(sb, "3-collect", "sudo sh -c 'ls /var/lib/drive2disk/*/'")

    st = sh(sb, "cat /var/lib/drive2disk/*/state.json 2>/dev/null | head -c 4000")
    m = re.search(r'"session"\s*:\s*"([0-9a-f]{8})"', st)
    session = m.group(1) if m else None
    open(f"{OUT}/session", "w").write(session or "")
    log("session:", session)
    # Held for the agent's status call (OUT/agent-status.json), then ended: it was made for this recording.
    t = time.time()
    while not os.path.exists(f"{OUT}/agent-status.json") and time.time() - t < 300:
        time.sleep(2)
    if session:
        tok = next((x["id"] for x in admin("GET", "/admin/api/state")["tokens"]
                    if any(s.get("session") == session for s in x.get("sessions", []) + x.get("machines", []))), None)
        log("token of the session found:", bool(tok))
        if tok:
            r = admin("POST", f"/admin/api/tokens/{tok}/sessions/{session}/end")
            log("ended:", scrub(json.dumps(r))[:200])
finally:
    json.dump(events, open(f"{OUT}/transcript.json", "w"), indent=1)
    if sb:
        try:
            sb.delete()
            log("sandbox deleted")
        except Exception as e:
            log("sandbox delete:", e)
