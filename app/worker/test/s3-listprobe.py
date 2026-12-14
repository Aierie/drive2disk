#!/usr/bin/env python3
"""Does Archil's S3 listing break past one page? Own disk, own key; tiny synthetic files; deletes everything.
Usage: s3-listprobe.py OUTDIR   (LP_EXTRA="--s3-list-version 2" adds rclone flags to every call)"""
import json, os, re, secrets, subprocess, sys, time, urllib.request, urllib.error
CONTROL = "https://control.green.us-east-1.aws.prod.archil.com"; S3 = CONTROL.replace("://control.", "://s3.")
OUT = sys.argv[1]; os.makedirs(OUT, exist_ok=True); LOG = open(os.path.join(OUT, "listprobe.log"), "a"); SEC = []
def scrub(s):
    s = str(s)
    for x in SEC: s = s.replace(x, "<redacted>") if x else s
    return re.sub(r"dsk-[0-9a-f]{16}", "dsk-<redacted>", s)
def log(*a):
    l = time.strftime("%H:%M:%S ") + scrub(" ".join(map(str, a))); print(l, flush=True); LOG.write(l + "\n"); LOG.flush()
def api(m, p, b=None):
    r = urllib.request.Request(CONTROL + p, method=m, data=json.dumps(b).encode() if b is not None else None,
        headers={"authorization": "Bearer key-dummy-proxy-injected", "content-type": "application/json", "accept": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=60) as x:
            t = x.read().decode(); j = json.loads(t) if t.strip() else None
            return x.status, (j.get("data", j) if isinstance(j, dict) else j)
    except urllib.error.HTTPError as e: return e.code, scrub(e.read().decode()[:300])
tag = secrets.token_hex(3); disk = None; u = None; conf = os.path.join(OUT, ".rclone.conf")
ca = os.environ.get("SSL_CERT_FILE") or "/root/.ccr/ca-bundle.crt"
def rc(*args, timeout=300):
    env = {k: v for k, v in os.environ.items() if k != "AWS_CA_BUNDLE"}
    t = time.time()
    try:
        p = subprocess.run(["rclone", *args, *os.environ.get("LP_EXTRA", "").split(), "--config", conf, "--ca-cert", ca], capture_output=True, text=True, timeout=timeout, env=env)
        return round(time.time() - t, 2), p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired: return round(time.time() - t, 2), "timeout", "", ""
try:
    st, d = api("POST", "/api/disks", {"name": f"lp-{tag}"}); disk = (d or {}).get("diskId") or (d or {}).get("id")
    if not disk: raise SystemExit(f"disk create {st}")
    log(f"disk created (lp-{tag})")
    ends = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() + 3600))
    st, u = api("POST", f"/api/disks/{disk}/users", {"type": "s3", "nickname": f"lp-{tag}", "readOnly": False, "expiresAt": ends})
    SEC += [u["s3AccessKeyId"], u["s3SecretKey"]]
    fd = os.open(conf, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.write(fd, "\n".join(["[r]", "type = s3", "provider = Other", f"endpoint = {S3}", f"access_key_id = {u['s3AccessKeyId']}",
                            f"secret_access_key = {u['s3SecretKey']}", "force_path_style = true", "region = us-east-1", ""]).encode()); os.close(fd)
    src = os.path.join(OUT, "src")
    for n in (999, 1000, 1001):
        dd = os.path.join(src, f"f{n}"); os.makedirs(dd, exist_ok=True)
        for i in range(n): open(os.path.join(dd, f"t{i:04d}.txt"), "w").write(f"x{i}\n")
    s, code, o, e = rc("copy", src, f"r:{disk}/", "--transfers", "32", "--checkers", "32", "--ignore-checksum", timeout=900)
    log(f"upload 3000 tiny files over S3: {s} s rc={code} {e.strip()[-200:]}")
    res = {}
    for n in (999, 1000, 1001):
        for chunk in (1000, 500):
            s, code, o, e = rc("lsf", f"r:{disk}/f{n}", "--s3-list-chunk", str(chunk), timeout=120)
            cnt = len([l for l in o.splitlines() if l.strip()])
            res[f"f{n} chunk{chunk}"] = {"secs": s, "rc": code, "listed": cnt, "err": scrub(e.strip()[-300:])}
            log(f"list f{n} (chunk {chunk}): {s} s rc={code} listed {cnt} of {n} {scrub(e.strip()[-160:])}")
    s, code, o, e = rc("lsf", "-R", "--files-only", f"r:{disk}/", timeout=180)
    res["recursive"] = {"secs": s, "rc": code, "listed": len(o.split()), "err": scrub(e.strip()[-300:])}
    log(f"list -R all: {s} s rc={code} listed {len(o.split())} of 3000")
    json.dump(res, open(os.path.join(OUT, "listprobe.json"), "w"), indent=1)
finally:
    if u: log("user delete:", api("DELETE", f"/api/disks/{disk}/users/s3?identifier={u.get('identifier') or u['s3AccessKeyId']}")[0])
    if disk: log("disk delete:", api("DELETE", f"/api/disks/{disk}")[0])
    if os.path.exists(conf): os.remove(conf)
    subprocess.run(["rm", "-rf", os.path.join(OUT, "src")])
