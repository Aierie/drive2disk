"""Records the demo's real footage: the admin page scenes (record-page.mjs) and two fresh Archil sandboxes used the way a
person would, in their own shell with the pasted command. Every terminal command is logged with its real start and end
times, so the replay shows real output at real speed. Tokens, machine keys, disk IDs and Drive links are scrubbed from
everything written; the pasted command (which holds the token) stays in a mode-600 file under OUT/.cmd.

    python3 demo/make/record-machines.py OUT        (run from the repository root; needs ARCHIL_API_KEY or the proxy)

Leaves nothing behind: the token is revoked, the space deleted, the sandboxes deleted. The folder used for the
add-a-folder scene is removed and added back by that scene, so it ends where it started (a fresh copy)."""
import base64, json, os, re, shlex, subprocess, sys, threading, time, urllib.request
import archil
# The key is the real one or, behind an injecting proxy, a placeholder the proxy replaces.
archil.configure(api_key=os.environ.get("ARCHIL_API_KEY", "key-dummy-proxy-injected"), region=os.environ.get("ARCHIL_REGION", "aws-us-east-1"), timeout=120)

ROOT = os.getcwd()
BASE = os.environ.get("BASE", "https://archil-spike-d.example.workers.dev")
ADMIN_FILE = os.environ.get("ADMIN_TOKEN_FILE", f"{ROOT}/app/worker/.secrets/ds-admin-token")
OUT = sys.argv[1]
CMD = f"{OUT}/.cmd"
os.makedirs(CMD, mode=0o700, exist_ok=True)
FOLDER = os.environ.get("DEMO_FOLDER", "ds-demo-b")      # removed and added back on camera
SPACE = os.environ.get("DEMO_SPACE", "team-notes")
PERSON = os.environ.get("DEMO_PERSON", "maya")
T0 = time.time()
events = []          # {machine, scene, display, start, end, out}
lock = threading.Lock()

def admin_tok(): return open(ADMIN_FILE).read().strip()
def secrets():
    out = [admin_tok()]
    for f in os.listdir(CMD): out += re.findall(r"DRIVE2DISK_TOKEN='([^']+)'", open(f"{CMD}/{f}").read())
    return [s for s in out if s]
def scrub(t):
    for s in secrets(): t = t.replace(s, "••••••••")
    t = re.sub(r"dsr_[A-Za-z0-9_-]{12,}", "••••••••", t)
    t = re.sub(r"dsk_[A-Za-z0-9_-]{12,}", "••••••••", t)          # machine keys
    t = re.sub(r"dsk-[0-9a-f]{12,}", "dsk-…", t)                    # Archil disk IDs
    t = re.sub(r"https://drive\.google\.com/\S+", "<folder link>", t)
    t = t.replace(BASE.rstrip("/"), os.environ.get("DEMO_SHOWN_BASE", "https://drive2disk.example.workers.dev"))   # the deployment's own address
    t = re.sub(r"\bid=[A-Za-z0-9_-]{20,}", "id=…", t)                   # Drive file IDs in search results
    t = re.sub(r"\bid [A-Za-z0-9_-]{6,}\.\.\.", "id …", t)
    t = re.sub(r"Drive folder ID [A-Za-z0-9_-]{20,}", "Drive folder ID …", t)
    t = re.sub(r"\b[A-Za-z0-9_-]{28,}\b", "…", t)                        # anything else ID-shaped
    return t
def log(*a):
    line = scrub(f"[{time.time() - T0:7.1f}s] " + " ".join(str(x) for x in a))
    print(line, flush=True)
    with open(f"{OUT}/run.log", "a") as f: f.write(line + "\n")

def api(method, path, body=None):
    req = urllib.request.Request(BASE + path, data=None if body is None else json.dumps(body).encode(), method=method,
        headers={"x-drive2disk-token": admin_tok(), "content-type": "application/json", "user-agent": "demo-recorder/1"})
    with urllib.request.urlopen(req, timeout=60) as r: return json.loads(r.read())

def sh(sb, script, env=None, timeout=280):
    b = base64.b64encode(script.encode()).decode()
    r = sb.exec(f"echo {b} | base64 -d > /tmp/s.sh && bash /tmp/s.sh", env=env or {}, timeout_seconds=timeout)
    return (r.stdout or "") + (r.stderr or "")

def term(sb, machine, scene, display, cmd, env=None, timeout=280):
    """Run cmd as the person u in their own login shell; log what they typed (display) and what they saw."""
    start = time.time()
    out = sh(sb, f"su u -s /bin/bash -c {shlex.quote('cd ~; ' + cmd)} 2>&1", env, timeout)
    end = time.time()
    ev = {"machine": machine, "scene": scene, "display": display, "start": start, "end": end, "out": scrub(out.rstrip())}
    with lock: events.append(ev)
    log(f"{machine} $ {display}  ({end - start:.1f} s)")
    return out

def page(scene, *args):
    env = {**os.environ, "DEMO_OUT": OUT, "ADMIN_TOKEN_FILE": ADMIN_FILE, "BASE": BASE}
    r = subprocess.run(["node", "demo/make/record-page.mjs", scene, *args], cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
    last = (r.stdout.strip().splitlines() or ["{}"])[-1]
    try: rec = json.loads(last)
    except ValueError: rec = {"ok": False, "raw": scrub(last[-300:]), "stderr": scrub(r.stderr[-300:])}
    log(f"page {scene}: ok={rec.get('ok')} {scrub(json.dumps({k: rec.get(k) for k in ('readyAfterS', 'markers', 'error') if rec.get(k) is not None}))}")
    if not rec.get("ok"): raise SystemExit(f"page scene {scene} failed")
    return rec

def setup(sb, name, done):
    sh(sb, "useradd -m -s /bin/bash u; echo ok")
    sh(sb, "setsid -f sh -c 'apt-get update -qq >/tmp/apt.log 2>&1; apt-get install -y -qq curl ca-certificates sudo >>/tmp/apt.log 2>&1; touch /tmp/apt.done' </dev/null >/dev/null 2>&1; echo started")
    for _ in range(60):
        if "yes" in sh(sb, "test -f /tmp/apt.done && echo yes || echo no"): break
        time.sleep(5)
    sh(sb, "printf 'u ALL=(ALL) NOPASSWD: ALL\\n' > /etc/sudoers.d/u; chmod 440 /etc/sudoers.d/u; hostname " + name + " 2>/dev/null; echo \"127.0.1.1 " + name + "\" >> /etc/hosts; echo ok")
    done[name] = True

sbs, token_id, space_key, space_existed = [], None, None, False
try:
    # A space of that name may exist already (the storyboard's): then it is used and kept, and only this run's note goes.
    sp = api("POST", "/admin/api/spaces", {"name": SPACE}); space_existed = bool(sp.get("existed"))
    space_key = None if space_existed else sp.get("key")
    log("space", "reused (kept afterwards):" if space_existed else "created:", SPACE)
    A = archil.create_sandbox(name="demo-a", base_image="ubuntu:24.04", idle_ttl_seconds=3600, max_ttl_seconds=3 * 3600, on_timeout="delete"); sbs.append(A)
    B = archil.create_sandbox(name="demo-b", base_image="ubuntu:24.04", idle_ttl_seconds=3600, max_ttl_seconds=3 * 3600, on_timeout="delete"); sbs.append(B)
    done = {}
    ths = [threading.Thread(target=setup, args=(A, "laptop", done)), threading.Thread(target=setup, args=(B, "workstation", done))]
    for t in ths: t.start()

    # Act 1: the admin adds a folder; a person gets a token.
    page("folders", FOLDER)
    # The token this run makes: another token of the same name (the storyboard's) may be live and is left alone.
    before = {t["id"] for t in api("GET", "/admin/api/state")["tokens"]}
    page("token", PERSON, f"corpus,{SPACE}:w", f"{CMD}/{PERSON}")
    token_id = next(t["id"] for t in api("GET", "/admin/api/state")["tokens"] if t["name"] == PERSON and t["status"] == "active" and t["id"] not in before)
    for t in ths: t.join()
    log("machines ready:", sorted(done))
    paste = open(f"{CMD}/{PERSON}").read().strip()
    shown = re.sub(r"DRIVE2DISK_TOKEN='[^']+'", "DRIVE2DISK_TOKEN='••••••••'", paste)

    # Act 2: one command on a machine; search what Drive holds, scans and photos included.
    term(A, "laptop", "connect", shown, 'bash -c "$PASTE"', {"PASTE": paste}, timeout=290)
    term(A, "laptop", "connect", "ls ~/drive", "ls ~/drive")
    term(A, "laptop", "search", "drive2disk status", "drive2disk status")
    term(A, "laptop", "search", "drive2disk search 897074", "drive2disk search 897074")

    # Act 3: a second machine on the same token; the shared space is shared.
    term(B, "workstation", "share", shown, 'bash -c "$PASTE"', {"PASTE": paste}, timeout=290)
    note = "Q3 vendor review: start with Osprey Fleet, invoice 897074 is only a phone photo."
    term(A, "laptop", "share", f"echo '{note}' > ~/drive/{SPACE}/plan.md", f"echo {shlex.quote(note)} > ~/drive/{SPACE}/plan.md && echo saved")
    term(B, "workstation", "share", f"until cat ~/drive/{SPACE}/plan.md 2>/dev/null; do sleep 1; done",
         f"until cat ~/drive/{SPACE}/plan.md 2>/dev/null; do sleep 1; done", timeout=200)

    # Act 4: the admin ends the laptop only. The laptop waits for its space to go while the admin clicks.
    sess = {}
    for name, sb in (("laptop", A), ("workstation", B)):
        o = sh(sb, "cat /var/lib/drive2disk/*/state.json 2>/dev/null | head -c 4000")
        m = re.search(r'"session"\s*:\s*"([0-9a-f]{8})"', o)
        sess[name] = m.group(1) if m else None
    log("sessions:", sess)
    waiter = threading.Thread(target=term, args=(A, "laptop", "end", f"until [ ! -L ~/drive/{SPACE} ]; do sleep 1; done; ls -l ~/drive",
                                                   f"until [ ! -L ~/drive/{SPACE} ]; do sleep 1; done; ls -l ~/drive | sed 1d"), kwargs={"timeout": 200})
    waiter.start(); time.sleep(2)
    end_rec = page("end", token_id, sess["laptop"])
    waiter.join()
    term(A, "laptop", "end", f"cat ~/drive/{SPACE}", f"cat ~/drive/{SPACE}")
    term(A, "laptop", "end", f"echo 'one more line' >> ~/drive/{SPACE}/plan.md", f"echo 'one more line' >> ~/drive/{SPACE}/plan.md")
    term(B, "workstation", "end", f"echo 'workstation: still here' >> ~/drive/{SPACE}/plan.md && cat ~/drive/{SPACE}/plan.md",
         f"echo 'workstation: still here' >> ~/drive/{SPACE}/plan.md && cat ~/drive/{SPACE}/plan.md")
    json.dump({"endClickedAt": end_rec.get("endClickedAt"), "sessions": {k: (v[:2] + "……") if v else None for k, v in sess.items()}},
              open(f"{OUT}/end-click.json", "w"))
finally:
    json.dump(events, open(f"{OUT}/transcript.json", "w"), indent=1)
    if space_existed and len(sbs) > 1:       # off camera: the note this run wrote, from the machine that still has access
        try: sh(sbs[1], f"su u -s /bin/bash -c 'rm -f ~/drive/{SPACE}/plan.md' && echo removed", timeout=60); log("note removed from", SPACE)
        except Exception as e: log("note removal:", type(e).__name__)
    for sb in sbs:
        try: sb.delete(); log("sandbox deleted")
        except Exception as e: log("sandbox delete:", e)
    try:
        if token_id: api("POST", f"/admin/api/tokens/{token_id}/revoke", {}); log("token revoked")
        if space_key: api("POST", f"/admin/api/folders/{space_key}/remove", {"confirm": SPACE}); log("space deleted")   # this run's space only
    except Exception as e: log("cleanup:", e)
