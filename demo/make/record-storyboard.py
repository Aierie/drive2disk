"""Records the storyboard's app captures (demo/storyboard/SHOTLIST.md on the storyboard branch), live, against the
deployed service, the made-up Reports folder in the test Drive and two fresh Archil sandboxes used the way a person
would, in their own shell with the pasted command. Every terminal command is logged with its real start and end time
(OUT/transcript.json, one entry per command, with the capture it belongs to), so render-storyboard.mjs replays real
output at real speed. Tokens, machine keys, disk IDs and Drive links are scrubbed from everything written.

    REPORTS_LINK_FILE=file python3 demo/make/record-storyboard.py OUT     (from the repository root)

Unlike record-machines.py this leaves the demo running, as the shot list asks: the Reports folder stays synced and
Maya's token stays live (the laptop's session is ended on camera; the workstation's is not). Maya's pasted command is
kept, mode 600, in app/worker/.secrets/maya-reader-command (git-ignored), never in OUT. Both sandboxes are deleted
at the end."""
import base64, json, os, re, shlex, shutil, subprocess, sys, threading, time, urllib.request
import archil
archil.configure(api_key=os.environ.get("ARCHIL_API_KEY", "key-dummy-proxy-injected"), region=os.environ.get("ARCHIL_REGION", "aws-us-east-1"), timeout=120)

ROOT = os.getcwd()
BASE = os.environ.get("BASE", "https://archil-spike-d.example.workers.dev")
ADMIN_FILE = os.environ.get("ADMIN_TOKEN_FILE", f"{ROOT}/app/worker/.secrets/ds-admin-token")
KEEP = f"{ROOT}/app/worker/.secrets/maya-reader-command"
OUT = sys.argv[1]
CMD = f"{OUT}/.cmd"
os.makedirs(CMD, mode=0o700, exist_ok=True)
FOLDER, SPACE, PERSON = "Reports", "team-notes", "maya"
LINK_FILE = os.environ["REPORTS_LINK_FILE"]
T0 = time.time()
events = []
lock = threading.Lock()

def admin_tok(): return open(ADMIN_FILE).read().strip()
def secrets():
    out = [admin_tok(), open(LINK_FILE).read().strip()]
    for f in os.listdir(CMD): out += re.findall(r"DRIVE2DISK_TOKEN='([^']+)'", open(f"{CMD}/{f}").read())
    return [s for s in out if s]
def scrub(t):
    for s in secrets(): t = t.replace(s, "••••••••")
    t = re.sub(r"dsr_[A-Za-z0-9_-]{12,}", "••••••••", t)
    t = re.sub(r"dsk_[A-Za-z0-9_-]{12,}", "••••••••", t)
    t = re.sub(r"dsk-[0-9a-f]{12,}", "dsk-…", t)
    t = re.sub(r"https://drive\.google\.com/\S+", "<folder link>", t)
    t = re.sub(r"https://docs\.google\.com/\S+", "<file link>", t)
    t = t.replace(BASE.rstrip("/"), "https://drive2disk.example.workers.dev")
    t = re.sub(r"\bid=[A-Za-z0-9_-]{20,}", "id=…", t)
    t = re.sub(r"\bid [A-Za-z0-9_-]{6,}\.\.\.", "id …", t)
    t = re.sub(r"Drive folder ID [A-Za-z0-9_-]{20,}", "Drive folder ID …", t)
    t = re.sub(r"\b(?=[A-Za-z0-9_-]*[0-9])(?=[A-Za-z0-9_-]*[A-Z])[A-Za-z0-9_-]{25,}\b", "…", t)   # Drive-ID-shaped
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

def term(sb, machine, capture, display, cmd=None, env=None, timeout=280):
    """Run cmd (default: display) as the person u in their own shell; log what they typed and what they saw."""
    start = time.time()
    out = sh(sb, f"su u -s /bin/bash -c {shlex.quote('cd ~; ' + (cmd or display))} 2>&1; echo \"__rc=$?\"", env, timeout)
    end = time.time()
    m = re.search(r"__rc=(\d+)\s*$", out)
    rc = int(m.group(1)) if m else None
    out = re.sub(r"\n?__rc=\d+\s*$", "", out)
    ev = {"machine": machine, "capture": capture, "display": display, "start": start, "end": end, "exit": rc, "out": scrub(out.rstrip())}
    with lock: events.append(ev)
    log(f"{capture} {machine} $ {display}  ({end - start:.1f} s, exit {rc})")
    return out

def page(scene, *args):
    env = {**os.environ, "DEMO_OUT": OUT, "ADMIN_TOKEN_FILE": ADMIN_FILE, "BASE": BASE, "DEMO_W": "1920", "DEMO_H": "1080",
           "DEMO_CAPTIONS": "0", "DEMO_STILLS": "1"}
    r = subprocess.run(["node", "demo/make/record-page.mjs", scene, *args], cwd=ROOT, env=env, capture_output=True, text=True, timeout=1200)
    last = (r.stdout.strip().splitlines() or ["{}"])[-1]
    try: rec = json.loads(last)
    except ValueError: rec = {"ok": False, "raw": scrub(last[-300:]), "stderr": scrub(r.stderr[-300:])}
    log(f"page {scene}: ok={rec.get('ok')} {scrub(json.dumps({k: rec.get(k) for k in ('readyAfterS', 'markers', 'error') if rec.get(k) is not None}))}")
    if not rec.get("ok"): raise SystemExit(f"page scene {scene} failed")
    return rec

def setup(sb, name, done):
    sh(sb, "useradd -m -s /bin/bash u; echo ok")
    sh(sb, "setsid -f sh -c 'apt-get update -qq >/tmp/apt.log 2>&1; apt-get install -y -qq curl ca-certificates sudo ripgrep >>/tmp/apt.log 2>&1; touch /tmp/apt.done' </dev/null >/dev/null 2>&1; echo started")
    for _ in range(90):
        if "yes" in sh(sb, "test -f /tmp/apt.done && echo yes || echo no"): break
        time.sleep(5)
    sh(sb, "printf 'u ALL=(ALL) NOPASSWD: ALL\\n' > /etc/sudoers.d/u; chmod 440 /etc/sudoers.d/u; hostname " + name + " 2>/dev/null; echo \"127.0.1.1 " + name + "\" >> /etc/hosts; echo ok")
    done[name] = True

SCRIPT = """#!/bin/sh
# Find our reports whose name has all of these words, and show where each says how it was done.
# Usage: sh find_reports.sh Bank
drive2disk search --name "$@" Methodology
"""

sbs = []
try:
    st = api("GET", "/admin/api/state")
    if not any(f.get("kind") == "space" and f["title"] == SPACE for f in st["folders"]):
        api("POST", "/admin/api/spaces", {"name": SPACE}); log("space created:", SPACE)
    A = archil.create_sandbox(name="sb-laptop", base_image="ubuntu:24.04", idle_ttl_seconds=3600, max_ttl_seconds=3 * 3600, on_timeout="delete"); sbs.append(A)
    B = archil.create_sandbox(name="sb-workstation", base_image="ubuntu:24.04", idle_ttl_seconds=3600, max_ttl_seconds=3 * 3600, on_timeout="delete"); sbs.append(B)
    done = {}
    ths = [threading.Thread(target=setup, args=(A, "laptop", done)), threading.Thread(target=setup, args=(B, "workstation", done))]
    for t in ths: t.start()

    # 05a: the admin adds Reports (a real first sync).
    add = page("add", FOLDER, LINK_FILE)
    json.dump({"readyAfterS": add.get("readyAfterS"), "markers": add.get("markers"), "card": scrub(add.get("card", ""))}, open(f"{OUT}/add-result.json", "w"), indent=1)
    # A reader token for Maya (off camera: the storyboard has no token scene).
    page("token", PERSON, f"{FOLDER},{SPACE}:w", f"{CMD}/{PERSON}")
    shutil.copyfile(f"{CMD}/{PERSON}", KEEP); os.chmod(KEEP, 0o600)
    token_id = next(t["id"] for t in api("GET", "/admin/api/state")["tokens"] if t["name"] == PERSON and t["status"] == "active")
    for t in ths: t.join()
    log("machines ready:", sorted(done))
    paste = open(f"{CMD}/{PERSON}").read().strip()
    shown = re.sub(r"DRIVE2DISK_TOKEN='[^']+'", "DRIVE2DISK_TOKEN='••••••••'", paste)

    # 05b: one command on the laptop.
    term(A, "laptop", "05b-mount", shown, 'bash -c "$PASTE"', {"PASTE": paste}, timeout=290)
    term(A, "laptop", "05b-mount", "ls ~/drive")
    d = f"~/drive/{FOLDER}"
    term(A, "laptop", "05b-mount", f"ls {d}/corpus/")
    term(A, "laptop", "05b-mount", "drive2disk status")
    # Off camera: where the text of the two target reports is.
    texts = sh(A, f"su u -s /bin/bash -c {shlex.quote(f'cd {d}/text && find . -type f | sort')}")
    log("text files:", texts.count("\n"))
    def text_of(word):
        for l in texts.splitlines():
            if word in l: return l.strip().lstrip("./")
        return None
    t1, t2 = text_of("Bank A lending review 2026"), text_of("High-rise facade wind study 2024")
    # 06: search across file types.
    term(A, "laptop", "06a-search-mixed", "drive2disk search high-rise methodology")
    term(A, "laptop", "06b-search-scan", "drive2disk search evacuation drills")
    term(A, "laptop", "06c-status-no-text", "drive2disk status")
    # 07: drawings, models, email, a recording's transcript.
    term(A, "laptop", "07a-drawing", "drive2disk search A-201")
    term(A, "laptop", "07b-model", "drive2disk search Riverside Library")
    term(A, "laptop", "07b-model", "drive2disk search EI60")
    term(A, "laptop", "07c-email-by-sender", "drive2disk search --type eml --regex '^From: .*maya@' '^Date: .* Mar 2026'")
    term(A, "laptop", "07c-email-by-sender", "drive2disk search sign-off")
    term(A, "laptop", "07d-transcript", 'drive2disk search "second survey"')
    # 08: Maya's request, on the mount.
    term(A, "laptop", "08-maya-on-the-mount", 'drive2disk search "Bank A" 2026')
    term(A, "laptop", "08-maya-on-the-mount", "drive2disk search high-rise 2024")
    term(A, "laptop", "08-maya-on-the-mount", f"rg -il methodology {d}/text/")
    for t in (t1, t2):
        if t: term(A, "laptop", "08-maya-on-the-mount", f'grep -i -A3 methodology {d}/text/"{t}"')
    # 09: day two. A small script saved in the shared space, then run in a new shell.
    b64 = base64.b64encode(SCRIPT.encode()).decode()
    term(A, "laptop", "09-day-two", f"cat > ~/drive/{SPACE}/find_reports.sh  # (pasted below)\n{SCRIPT.rstrip()}",
         f"echo {b64} | base64 -d > ~/drive/{SPACE}/find_reports.sh && cat ~/drive/{SPACE}/find_reports.sh")
    term(A, "laptop", "09-day-two", f"sh ~/drive/{SPACE}/find_reports.sh Bank")
    term(A, "laptop", "09-day-two", f"ls ~/drive/{SPACE}/")

    # 10: a second machine; the admin ends the laptop only.
    term(B, "workstation", "10b-access-ended", shown, 'bash -c "$PASTE"', {"PASTE": paste}, timeout=290)
    term(B, "workstation", "10b-access-ended", f"ls ~/drive/{SPACE}/")
    sess = {}
    for name, sb in (("laptop", A), ("workstation", B)):
        o = sh(sb, "cat /var/lib/drive2disk/*/state.json 2>/dev/null | head -c 4000")
        m = re.search(r'"session"\s*:\s*"([0-9a-f]{8})"', o)
        sess[name] = m.group(1) if m else None
    log("sessions:", {k: (v[:2] + "…") if v else None for k, v in sess.items()})
    waiter = threading.Thread(target=term, args=(A, "laptop", "10b-access-ended", f"until [ ! -L ~/drive/{SPACE} ]; do sleep 1; done; ls -l ~/drive",
                                                   f"until [ ! -L ~/drive/{SPACE} ]; do sleep 1; done; ls -l ~/drive | sed 1d"), kwargs={"timeout": 200})
    waiter.start(); time.sleep(2)
    end_rec = page("end", token_id, sess["laptop"])
    waiter.join()
    term(A, "laptop", "10b-access-ended", f"cat ~/drive/{SPACE}")
    term(A, "laptop", "10b-access-ended", "drive2disk search Methodology")
    term(B, "workstation", "10b-access-ended", f"ls ~/drive/{FOLDER}/corpus/ && ls ~/drive/{SPACE}/")
    json.dump({"endClickedAt": end_rec.get("endClickedAt")}, open(f"{OUT}/end-click.json", "w"))
finally:
    json.dump(events, open(f"{OUT}/transcript.json", "w"), indent=1)
    for sb in sbs:
        try: sb.delete(); log("sandbox deleted")
        except Exception as e: log("sandbox delete:", e)
