#!/usr/bin/env python3
"""Search storage benchmark: the shipped pack scan, a SQLite FTS5 trigram pre-filter, and Archil's disk.grep.

One fresh Archil disk holds four synthetic stores (2,000 and 50,000 files, at about 6 KB and 450 B of text per
file), built in a sandbox with the repo's own extractor (text/ plus text.pack.json) and a contentless trigram FTS5
database (fts_build.py below). A second mount, read-only through Archil's native client (the reader's first route),
times in that sandbox:
  pack   python3 drive2disk.py search TERM   (the shipped search, a fresh process each time)
  fts    trigram MATCH (AND of the term's trigrams) for candidates, then the casefold line scan on their text/ files
Each cold run is a fresh mount after drop_caches; then two warm runs. disk.grep (server-side, one serverless call) is
timed from this machine over the control API, so its numbers include this machine's round trip (measured too).

  python3 app/worker/test/search-storage-bench.py OUTDIR [--smoke] [--reps 3]

Makes and deletes its own disk, users and sandbox. Synthetic data only. Secrets stay out of logs; disk ids redacted.
"""
import argparse, base64, concurrent.futures, json, os, re, secrets, signal, statistics, time, urllib.error, urllib.request

import archil

CONTROL = "https://control.green.us-east-1.aws.prod.archil.com"
REGION = "aws-us-east-1"
HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(HERE, "search-storage")

ap = argparse.ArgumentParser()
ap.add_argument("out")
ap.add_argument("--smoke", action="store_true")
ap.add_argument("--reps", type=int, default=3)
ap.add_argument("--pyz", required=True)
A = ap.parse_args()
OUT = A.out
os.makedirs(OUT, exist_ok=True)
LOG = open(os.path.join(OUT, "bench.log"), "a")
SECRETS = []
DATASETS = [("s6", 2000, 6000), ("l6", 50000, 6000), ("s05", 2000, 450), ("l05", 50000, 450)]
if A.smoke:
    DATASETS = [("s6", 200, 6000), ("s05", 200, 450)]
TERMS = ["quasarbloom", "quillfeather", "INV-77", "zzabsent"]


def scrub(s):
    s = str(s)
    for x in SECRETS:
        if x:
            s = s.replace(x, "<redacted>")
    s = re.sub(r"dsk-[0-9a-f]{16}", "dsk-<redacted>", s)
    return re.sub(r"adt_[0-9A-Za-z_-]+", "<redacted>", s)


def log(*a):
    line = time.strftime("%H:%M:%S ") + scrub(" ".join(str(x) for x in a))
    print(line, flush=True)
    LOG.write(line + "\n")
    LOG.flush()


def save(name, obj):
    with open(os.path.join(OUT, name), "w") as fh:
        fh.write(scrub(json.dumps(obj, indent=1)))


def api(method, path, body=None):
    req = urllib.request.Request(CONTROL + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"authorization": "Bearer key-dummy-proxy-injected", "content-type": "application/json", "accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            t = r.read().decode()
            j = json.loads(t) if t.strip() else None
            if isinstance(j, dict) and "data" in j and set(j) <= {"success", "data", "message"}:
                j = j["data"]
            return r.status, j
    except urllib.error.HTTPError as e:
        return e.code, scrub(e.read().decode()[:400])


POOL = concurrent.futures.ThreadPoolExecutor(max_workers=2)


def sh(sb, script, env=None, timeout=900):
    b = base64.b64encode(script.encode()).decode()
    for i in range(2):
        try:
            f = POOL.submit(sb.exec, f"echo {b} | base64 -d > /tmp/s-$$.sh && bash /tmp/s-$$.sh", env=env or {}, timeout_seconds=timeout)
            while True:
                try:
                    r = f.result(timeout=1)
                    break
                except concurrent.futures.TimeoutError:
                    continue
            return (r.stdout or "") + (r.stderr or "")
        except ConnectionError as e:
            if i:
                raise
            log(f"sandbox exec: {str(e)[:120]}; retrying once")
            time.sleep(2)


def push(sb, path, data):
    b = base64.b64encode(data).decode()
    sh(sb, f": > {path}.b64")
    for i in range(0, len(b), 60000):
        sh(sb, f"printf %s '{b[i:i + 60000]}' >> {path}.b64")
    sh(sb, f"base64 -d {path}.b64 > {path} && rm -f {path}.b64")


def mkuser(disk, nick, ro, hours=4):
    ends = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() + hours * 3600))
    st, u = api("POST", f"/api/disks/{disk}/users", {"type": "token", "nickname": nick, "readOnly": ro, "expiresAt": ends})
    if st >= 300 or not isinstance(u, dict):
        raise SystemExit(f"user create {nick}: {st} {u}")
    if u.get("token"):
        SECRETS.append(u["token"])
    return {"nick": nick, "ident": u.get("identifier"), "token": u.get("token")}


RUNNER = r'''
import json, os, subprocess, sys, time
cfg = json.load(open("/root/ss/cfg.json")); job = json.load(open(sys.argv[1]))
M = "/mnt/n"
def ismount(): return subprocess.run(["mountpoint", "-q", M]).returncode == 0
def unmount():
    subprocess.run(["bash", "-c", f"archil unmount {M} >/dev/null 2>&1; fusermount3 -uz {M} 2>/dev/null; umount -l {M} 2>/dev/null; true"])
    for _ in range(80):
        if not ismount(): return True
        time.sleep(0.25)
    return False
def mount():
    os.makedirs(M, exist_ok=True); t = time.perf_counter()
    subprocess.Popen(["archil", "mount", cfg["disk"], M, "--region", cfg["region"], "--read-only", "-q"],
                     env={**os.environ, "ARCHIL_MOUNT_TOKEN": os.environ.get("T", "")}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    while time.perf_counter() - t < 120:
        if ismount() and os.path.isdir(M + "/" + job["ds"]): return time.perf_counter() - t
        time.sleep(0.05)
    return None
def run(root):
    if job["method"] == "pack":
        cmd = ["python3", "-I", "/root/ss/pack_query.py", root, job["term"]]
    else:
        cmd = ["python3", "-I", "/root/ss/fts_query.py", root, root + "/fts.db", job["term"]]
    t = time.perf_counter(); p = subprocess.run(cmd, capture_output=True, text=True, timeout=900); s = time.perf_counter() - t
    try: d = json.loads(p.stdout.strip().splitlines()[-1])
    except Exception: d = {"error": (p.stdout + p.stderr)[-300:]}
    return {"wall_s": round(s, 4), **d}
res = {}
if job["where"] == "native":
    if job["cold"]:
        unmount(); res["drop_rc"] = subprocess.run(["bash", "-c", "sync; echo 3 > /proc/sys/vm/drop_caches"]).returncode
        res["mount_s"] = mount()
        if res["mount_s"] is None: print(json.dumps({**res, "error": "mount failed"})); sys.exit()
    root = M + "/" + job["ds"]
else:
    root = "/bench/" + job["ds"]
res["cold"] = run(root) if job["cold"] else None
res["warm"] = [run(root) for _ in range(job.get("warm", 2))]
print(json.dumps(res))
'''


def main():
    archil.configure(api_key=os.environ.get("ARCHIL_API_KEY", "key-dummy-proxy-injected"), region=REGION, timeout=120)
    tag = secrets.token_hex(3)
    disk, sb, users, recs = None, None, [], []
    try:
        st, d = api("POST", "/api/disks", {"name": f"ssb-{tag}"})
        disk = (d or {}).get("diskId") or (d or {}).get("id") or ((d or {}).get("disk") or {}).get("id") if isinstance(d, dict) else None
        if not disk:
            raise SystemExit(f"disk create: {st} (no id)")
        log(f"disk created (ssb-{tag})")
        fd = os.open(os.path.join(OUT, ".cleanup"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.write(fd, f"disk {disk}\nsandbox ssb-{tag}\n".encode()); os.close(fd)
        W = mkuser(disk, f"ssb-w-{tag}", False); users.append(W)
        N = mkuser(disk, f"ssb-n-{tag}", True); users.append(N)

        sb = archil.create_sandbox(name=f"ssb-{tag}", base_image="ubuntu:24.04", vcpu_count=4, mem_size_mib=8192,
                                   idle_ttl_seconds=3600, max_ttl_seconds=4 * 3600, on_timeout="delete")
        log("sandbox up (4 vCPU / 8 GiB, ubuntu:24.04)")
        o = sh(sb, "export DEBIAN_FRONTEND=noninteractive; apt-get update -qq >/tmp/apt.log 2>&1; "
                   "apt-get install -y -qq curl ca-certificates python3 fuse3 >>/tmp/apt.log 2>&1; echo apt=$?; "
                   "curl -fsSL https://archil.com/install | sh >/tmp/archil-install.log 2>&1; echo archil-install=$?; "
                   "mkdir -p /root/ss /bench; chmod 700 /root/ss", timeout=900)
        log("prepare:", o.strip().replace("\n", " "))
        for f in ("gen.py", "fts_build.py", "fts_query.py", "pack_query.py"):
            push(sb, f"/root/ss/{f}", open(os.path.join(TOOLS, f), "rb").read())
        push(sb, "/root/ss/drive2disk.pyz", open(A.pyz, "rb").read())
        push(sb, "/root/ss/runner.py", RUNNER.encode())
        launch = 'import os, runpy, sys\nsys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "drive2disk.pyz"))\nrunpy.run_module("drive2disk", run_name="__main__")\n'
        push(sb, "/root/ss/drive2disk.py", launch.encode())
        env = sh(sb, "python3 -c 'import sqlite3,sys;print(sys.version.split()[0], sqlite3.sqlite_version)'; archil --version 2>&1 | head -1; nproc; free -m | sed -n 2p")
        log("env:", env.strip().replace("\n", " | "))
        builds = {}
        for name, n, size in DATASETS:
            t = time.time()
            o = sh(sb, f"set -e; cd /bench; rm -rf {name}; mkdir {name}; python3 /root/ss/gen.py {name} {n} {size} 20261213; "
                       f"cp /root/ss/drive2disk.pyz /root/ss/drive2disk.py {name}/; "
                       f"s=$(date +%s.%N); (cd {name} && python3 -I drive2disk.pyz --root . extract --natives rclone --budget 900 --state '{{}}' 2>&1 | tail -2); "
                       f"e=$(date +%s.%N); echo extract_s=$(python3 -c \"print(round($e-$s,1))\"); "
                       f"python3 /root/ss/fts_build.py {name} {name}/fts.db; rm -rf {name}/corpus; "
                       f"echo sizes pack=$(stat -c %s {name}/text.pack.json) text=$(du -sb {name}/text | cut -f1) fts=$(stat -c %s {name}/fts.db)", timeout=3600)
            log(f"build {name} ({n} x ~{size} B) in {round(time.time() - t, 1)} s:", o.strip().replace("\n", " | "))
            builds[name] = {"files": n, "bytes_per_file": size, "log": o.strip()}
        save("builds.json", builds)
        t = time.time()
        o = sh(sb, f"mkdir -p /mnt/w && ARCHIL_MOUNT_TOKEN=\"$T\" archil mount {disk} /mnt/w --region {REGION} 2>&1 | tail -1; "
                   "for i in $(seq 60); do mountpoint -q /mnt/w && break; sleep 1; done; "
                   "cp -a /bench/. /mnt/w/ && sync && echo copied; find /mnt/w -type f | wc -l; archil unmount /mnt/w 2>&1 | tail -1; echo done",
               {"T": W["token"]}, 3600)
        log(f"load through the native client: {round(time.time() - t, 1)} s:", o.strip().replace("\n", " | "))
        if "copied" not in o:
            raise SystemExit("load failed")
        sh(sb, f"printf %s '{json.dumps({'disk': disk, 'region': REGION})}' > /root/ss/cfg.json")

        def job(spec):
            jb = base64.b64encode(json.dumps(spec).encode()).decode()
            o = sh(sb, f"echo {jb} | base64 -d > /root/ss/job.json && python3 /root/ss/runner.py /root/ss/job.json", {"T": N["token"]}, 3600)
            try:
                r = json.loads(o.strip().splitlines()[-1])
            except (ValueError, IndexError):
                r = {"error": "runner output: " + o[-300:]}
            rec = {**spec, **r}
            recs.append(rec)
            save("results.json", recs)
            c = r.get("cold") or {}
            log(f"{spec['where']:6} {spec['ds']:4} {spec['method']:4} {spec['term']:12} rep {spec.get('rep')}: cold {c.get('wall_s')} hits {c.get('hits')} "
                f"warm {[w.get('wall_s') for w in r.get('warm', [])]} mount {r.get('mount_s') and round(r['mount_s'], 2)}{' ERR ' + str(r.get('error')) if r.get('error') else ''}")

        for name, _, _ in DATASETS:
            for term in TERMS:
                for method in ("pack", "fts"):
                    job({"where": "local", "ds": name, "term": term, "method": method, "cold": False, "warm": 2})
        for rep in range(A.reps):
            for name, _, _ in DATASETS:
                for term in TERMS:
                    for method in (("pack", "fts") if rep % 2 == 0 else ("fts", "pack")):
                        job({"where": "native", "ds": name, "term": term, "method": method, "cold": True, "warm": 2, "rep": rep})

        # disk.grep, from this machine
        dk = archil.get_disk(disk)
        rtt = []
        for _ in range(5):
            t = time.perf_counter(); api("GET", f"/api/disks/{disk}"); rtt.append(time.perf_counter() - t)
        log(f"control API round trip from here: median {round(statistics.median(rtt) * 1000)} ms")
        greps = []
        for rep in range(A.reps):
            for name, _, _ in DATASETS:
                for term in TERMS:
                    t = time.perf_counter()
                    try:
                        g = dk.grep(directory=f"{name}/text", pattern=re.escape(term), recursive=True, ignore_case=True,
                                    max_results=10000, max_duration_seconds=30)
                        s = time.perf_counter() - t
                        r = {"ds": name, "term": term, "rep": rep, "wall_s": round(s, 4), "files": len({m.file for m in g.matches}),
                             "lines": len(g.matches), "stopped": str(g.stopped_reason), "files_scanned": g.files_scanned,
                             "containers": g.containers_dispatched, "compute_s": g.compute_seconds_used, "duration_ms": g.duration_ms,
                             "listing_ms": g.listing_ms, "grep_ms": g.grep_ms}
                    except Exception as e:
                        r = {"ds": name, "term": term, "rep": rep, "error": scrub(str(e))[:300]}
                    greps.append(r)
                    save("grep.json", {"rtt_ms": [round(x * 1000, 1) for x in rtt], "runs": greps})
                    log("grep", json.dumps(r))
    finally:
        if sb:
            try:
                sb.delete(); log("sandbox deleted")
            except Exception as e:
                log(f"LEFTOVER sandbox: {e}")
        for u in users:
            st, _ = api("DELETE", f"/api/disks/{disk}/users/token?identifier={u['ident']}")
            log(f"user {u['nick']} delete: {st}")
        if disk:
            st, _ = api("DELETE", f"/api/disks/{disk}")
            log(f"disk delete: {st}" + ("" if st in (200, 202, 204) else " LEFTOVER"))


def _stop(signum, frame):
    raise SystemExit(f"stopped by signal {signum}")


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGHUP, _stop)
    code = 1
    try:
        main()
        code = 0
    finally:
        os._exit(code)
