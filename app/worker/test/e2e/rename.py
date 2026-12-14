#!/usr/bin/env python3
"""The rename to drive2disk, end to end on the deployed Worker: a reader token for one synced folder, a fresh Archil
machine connected with the admin page's command (DRIVE2DISK_TOKEN), then `drive2disk status` and `drive2disk search`,
what was installed (/usr/local/bin/drive2disk, /var/lib/drive2disk) and the folder's files of either name. The token
is revoked and the machine deleted at the end.

Usage (from app/worker):  python3 test/e2e/rename.py OUT_DIR FOLDER_TITLE WORD
Saved output is scrubbed of tokens, keys, disk IDs, Drive IDs and folder links.
"""
import base64, json, os, re, shlex, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
D = os.path.dirname(os.path.dirname(HERE))
REPO = os.path.dirname(os.path.dirname(D))
sys.path.insert(0, os.path.join(REPO, "drive2disk", "eval"))
import archil                                  # noqa: E402

BASE = os.environ.get("BASE", "https://archil-spike-d.example.workers.dev")
ADMIN = open(f"{D}/.secrets/ds-admin-token").read().strip()
OUT = os.path.abspath(sys.argv[1]); os.makedirs(OUT, exist_ok=True)
TITLE, WORD = sys.argv[2], sys.argv[3]
T0 = time.time(); SECRETS = [ADMIN]
archil.configure(api_key=os.environ.get("ARCHIL_API_KEY", "key-dummy-proxy-injected"), region="aws-us-east-1", timeout=120)


def scrub(t):
    for s in SECRETS:
        t = t.replace(s, "<secret>")
    t = re.sub(r"ds[rkv]_[A-Za-z0-9_-]{12,}", "<key>", t)
    t = re.sub(r"dsk-[0-9a-f]{12,}", "dsk-<redacted>", t)
    t = re.sub(r"\bid [A-Za-z0-9_-]{6,}\.\.\.", "id <drive id>...", t)
    t = re.sub(r"https://drive\.google\.com/[^\s\"'<>]+", "<folder link>", t)
    return re.sub(r"\b(?=[A-Za-z0-9_-]*[0-9])(?=[A-Za-z0-9_-]*[A-Z])[A-Za-z0-9_-]{28,}\b", "<id>", t)


def log(*a):
    line = scrub(f"[{time.time() - T0:6.1f}s] " + " ".join(str(x) for x in a)); print(line, flush=True)
    open(os.path.join(OUT, "run.log"), "a").write(line + "\n")


def save(name, text):
    open(os.path.join(OUT, name), "w").write(scrub(text))


def api(method, path, body=None):
    req = urllib.request.Request(BASE + path, data=None if body is None else json.dumps(body).encode(), method=method,
                                 headers={"x-drive2disk-token": ADMIN, "content-type": "application/json", "user-agent": "e2e-rename/1"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def sh(sb, script, env=None, timeout=280):
    b = base64.b64encode(script.encode()).decode()
    r = sb.exec(f"echo {b} | base64 -d > /tmp/s-$$.sh && bash /tmp/s-$$.sh", env=env or {}, timeout_seconds=timeout)
    return (r.stdout or "") + (r.stderr or "")


res, tok_id, sb = {}, None, None
try:
    st = api("GET", "/admin/api/state")
    row = next(f for f in st["folders"] if f.get("title") == TITLE)
    tr = api("POST", "/admin/api/tokens", {"name": "rename-check", "folders": [row["key"]], "write": []})
    tok_id, cmd = tr["id"], tr["command"]
    SECRETS += re.findall(r"TOKEN='([^']+)'", cmd)
    res["command_names_new_env_var"] = "DRIVE2DISK_TOKEN='" in cmd and "DRIVESEARCH" not in cmd
    log("command names DRIVE2DISK_TOKEN:", res["command_names_new_env_var"])
    sb = archil.create_sandbox(name="rename-check", base_image="ubuntu:24.04", idle_ttl_seconds=3600, max_ttl_seconds=3 * 3600, on_timeout="delete")
    sh(sb, "export DEBIAN_FRONTEND=noninteractive; apt-get update -qq >/dev/null 2>&1; apt-get install -y -qq curl ca-certificates sudo procps >/dev/null 2>&1; echo ok", timeout=600)
    t = time.time()
    out = sh(sb, 'cd /root; bash -c "$PASTE" 2>&1; echo "exit=$?"', {"PASTE": cmd}, timeout=290)
    save("connect.txt", out); res["connect_exit0"] = out.strip().endswith("exit=0")
    log(f"connected in {time.time() - t:.0f} s:", out.strip().splitlines()[-1])
    o = sh(sb, "cd /root; drive2disk status 2>&1; echo \"exit=$?\""); save("status.txt", o)
    res["status_exit0"] = o.strip().endswith("exit=0")
    o = sh(sb, f"cd /root; drive2disk search {shlex.quote(WORD)} 2>&1 | head -30; echo \"exit=${{PIPESTATUS[0]}}\""); save("search.txt", o)
    res["search_found"] = bool(re.search(r"^\d+ files? match", o, re.M)) and o.strip().endswith("exit=0")
    q = shlex.quote(TITLE)
    o = sh(sb, f"ls -l /usr/local/bin/ | grep -iE 'drive2disk|drivesearch'; echo; ls -d /var/lib/drive2disk /var/lib/drivesearch 2>&1; "
               f"echo; ls ~/drive/{q}/ | grep -iE 'drive2disk|drivesearch|AGENT'; echo; cd ~/drive/{q} && python3 drive2disk.py status --brief 2>&1 | head -8")
    save("installed.txt", o)
    res["bin_drive2disk"] = "drive2disk" in o.split("\n\n")[0] and "drivesearch" not in o.split("\n\n")[0]
    res["var_lib_drive2disk_only"] = "/var/lib/drive2disk" in o and "cannot access '/var/lib/drivesearch'" in o
    files = o.split("\n\n")[2] if o.count("\n\n") >= 2 else ""
    res["store_has_drive2disk_py_pyz"] = "drive2disk.py" in files and "drive2disk.pyz" in files
    res["store_has_no_drivesearch_files"] = "drivesearch" not in files
    log("results:", json.dumps(res))
finally:
    if tok_id:
        try: api("POST", f"/admin/api/tokens/{tok_id}/revoke", {}); log("token revoked")
        except Exception as e: log("LEFTOVER token:", type(e).__name__)
    if sb:
        try: sb.delete(); log("machine deleted")
        except Exception as e: log("LEFTOVER machine:", type(e).__name__)
    json.dump(res, open(os.path.join(OUT, "results.json"), "w"), indent=1)
