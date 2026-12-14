#!/usr/bin/env python3
"""Read-path benchmark (plan: results/readpath-bench-plan.md).

One fresh Archil disk holding a synthetic store, loaded by a separate sandbox through the native client, then timed
in a second sandbox on these arms:
  L    the same store on the sandbox's own disk (the floor)
  N    Archil's native client, read-only, as reader/connect.py mounts it
  R    rclone over Archil's S3 API, with connect.py's flags for a read-only folder
  C1   per-object download over the S3 API (rclone copy, 1 transfer), then local tools
  C16  the same with 16 transfers
Workloads are timed inside the sandbox (perf_counter around one bash -c), so the exec API's latency is not counted.

  python3 app/worker/test/readpath-bench.py OUTDIR [--smoke] [--arms L,N,R,C1,C16] [--reps 5]

Makes and deletes its own disk, users and sandboxes. Synthetic data only. Secrets never reach the log or a command
line: they travel in exec environments and a 0600 file in the sandbox. Disk ids are redacted in everything written.
"""
import argparse, base64, concurrent.futures, json, os, re, secrets, signal, statistics, time, urllib.error, urllib.request

import archil

CONTROL = "https://control.green.us-east-1.aws.prod.archil.com"
S3 = CONTROL.replace("://control.", "://s3.")
REGION = "aws-us-east-1"
HERE = os.path.dirname(os.path.abspath(__file__))
PYZ = os.path.join(HERE, "../../../drive2disk/dist/drive2disk.pyz")
SEED = 20261213

ap = argparse.ArgumentParser()
ap.add_argument("out")
ap.add_argument("--smoke", action="store_true")
ap.add_argument("--arms", default="L,N,R,C1,C16")
ap.add_argument("--reps", type=int, default=5)
A = ap.parse_args()
OUT = A.out
os.makedirs(OUT, exist_ok=True)
LOG = open(os.path.join(OUT, "bench.log"), "a")
SECRETS = []
ARMS = A.arms.split(",")


def scrub(s):
    s = str(s)
    for x in SECRETS:
        if x:
            s = s.replace(x, "<redacted>")
    s = re.sub(r"dsk-[0-9a-f]{16}", "dsk-<redacted>", s)
    s = re.sub(r"adt_[0-9A-Za-z_-]+", "<redacted>", s)
    return re.sub(r"(secret_access_key|access_key_id) = \S+", r"\1 = <redacted>", s)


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
            # The exec runs in a worker thread so that Ctrl-C or SIGTERM reaches the main thread and the cleanup runs
            # (the first full run ignored SIGINT while blocked in exec, and its disk and sandbox had to be removed by hand).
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
    """Write bytes to a file in the sandbox, in chunks small enough for one exec each."""
    b = base64.b64encode(data).decode()
    sh(sb, f": > {path}.b64")
    for i in range(0, len(b), 60000):
        sh(sb, f"printf %s '{b[i:i + 60000]}' >> {path}.b64")
    sh(sb, f"base64 -d {path}.b64 > {path} && rm -f {path}.b64")


def mkuser(disk, kind, nick, ro, hours=4):
    ends = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() + hours * 3600))
    st, u = api("POST", f"/api/disks/{disk}/users", {"type": kind, "nickname": nick, "readOnly": ro, "expiresAt": ends})
    if st >= 300 or not isinstance(u, dict):
        raise SystemExit(f"user create {nick}: {st} {u}")
    for k in ("token", "s3SecretKey", "s3AccessKeyId"):
        if u.get(k):
            SECRETS.append(u[k])
    return {"kind": kind, "nick": nick, "ident": u.get("identifier") or u.get("s3AccessKeyId"), "token": u.get("token"),
            "key": u.get("s3AccessKeyId"), "secret": u.get("s3SecretKey")}


# ---------------------------------------------------------------- code that runs in the sandboxes

GEN = r'''
import hashlib, json, os, random, sys
root, seed, smoke = sys.argv[1], int(sys.argv[2]), sys.argv[3] == "1"
SYL = ["ba", "de", "ri", "mo", "tu", "ka", "le", "ni", "po", "sa", "ve", "lo", "mi", "ra", "to", "fe", "gu", "ha", "ji", "no"]
g = random.Random(seed)
WORDS = sorted({"".join(g.choice(SYL) for _ in range(g.randint(2, 4))) for _ in range(400)})
deep = [] if smoke else [f"deep/{a}/{b}/{c}/t{d}.txt" for a in range(10) for b in range(10) for c in range(4) for d in range(10)]
if smoke:
    deep = [f"deep/{a}/{b}/t{d}.txt" for a in range(4) for b in range(4) for d in range(10)]
flat = [f"flat/t{i}.txt" for i in range(40 if smoke else 1000)]
texts = deep + flat
pick = random.Random(seed + 1)
hits50 = set(pick.sample(range(len(texts)), 50))
hit1 = pick.choice([i for i in range(len(texts)) if i not in hits50])
mid = [] if smoke else [(f"mid/m{i}.bin", 1 << 20) for i in range(100)]
large = [(f"large/{i}.bin", (8 if smoke else 256) << 20) for i in range(2)]
rows = []
def write(rel, data):
    p = os.path.join(root, "corpus", rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as fh:
        fh.write(data)
    rows.append((rel, hashlib.sha256(data).hexdigest(), len(data)))
for i, rel in enumerate(texts):
    r = random.Random(f"{seed}:{rel}")
    size = int(1024 * 16 ** r.random())
    words, n = [], 0
    while n < size:
        w = r.choice(WORDS); words.append(w); n += len(w) + 1
    if i in hits50: words.insert(r.randrange(len(words)), "quillfeather")
    if i == hit1: words.insert(r.randrange(len(words)), "quasarbloom")
    lines = [" ".join(words[k:k + 12]) for k in range(0, len(words), 12)]
    write(rel, ("\n".join(lines) + "\n").encode())
for rel, size in mid + large:
    r, h, p = random.Random(f"{seed}:{rel}"), hashlib.sha256(), os.path.join(root, "corpus", rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as fh:
        for k in range(0, size, 8 << 20):
            b = r.randbytes(min(8 << 20, size - k)); h.update(b); fh.write(b)
    rows.append((rel, h.hexdigest(), size))
rows.sort()
h = hashlib.sha256("".join(f"{p}\t{s}\n" for p, s, _ in rows).encode()).hexdigest()
tb = sum(n for p, _, n in rows if p.endswith(".txt"))
big = {p: s for p, s, _ in rows if p.startswith("large/")}
tail = {}
for p, _ in large:
    with open(os.path.join(root, "corpus", p), "rb") as fh:
        fh.seek(-4096, 2); tail[p] = hashlib.sha256(fh.read()).hexdigest()
print(json.dumps({"files": len(rows), "bytes": sum(n for _, _, n in rows), "text_files": len(texts), "text_bytes": tb,
                  "sha256": h, "large_sha256": big, "large_tail_sha256": tail, "hits": {"quillfeather": 50, "quasarbloom": 1, "zzabsent": 0}}))
'''

LAUNCH = '''"""drive2disk: the code is drive2disk.pyz beside this file. Run: python3 drive2disk.py --help"""
import os, runpy, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "drive2disk.pyz"))
runpy.run_module("drive2disk", run_name="__main__")
'''

RUNNER = r'''
import json, os, re, statistics, subprocess, sys, time
cfg = json.load(open("/root/rp/cfg.json"))
job = json.load(open(sys.argv[1]))
MNT = {"N": "/mnt/n", "R": "/mnt/r"}
def bash(cmd, timeout=300):
    t = time.perf_counter()
    try:
        p = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=timeout)
        return time.perf_counter() - t, p.returncode, p.stdout.strip()[-300:], p.stderr.strip()[-200:]
    except subprocess.TimeoutExpired:
        return None, -9, "", "timeout"
def ismount(p):
    return subprocess.run(["mountpoint", "-q", p]).returncode == 0
def unmount(arm):
    m = MNT[arm]
    if arm == "N":
        bash(f"archil unmount {m} >/dev/null 2>&1; fusermount3 -uz {m} 2>/dev/null; umount -l {m} 2>/dev/null; true", 60)
    else:
        # Unmount first (rclone then exits by itself); a killed rclone leaves a dead mount that only a lazy unmount clears.
        bash(f"fusermount3 -u {m} 2>/dev/null; sleep 0.3; pkill -f 'rclone mount r:'; sleep 0.3; fusermount3 -uz {m} 2>/dev/null; umount -l {m} 2>/dev/null; true", 60)
    for _ in range(80):
        if not ismount(m):
            return True
        time.sleep(0.25)
    return False
def mount(arm):
    m = MNT[arm]
    try:
        os.makedirs(m, exist_ok=True)
    except OSError:
        bash(f"fusermount3 -uz {m} 2>/dev/null; umount -l {m} 2>/dev/null; true", 30)
        os.makedirs(m, exist_ok=True)
    t = time.perf_counter()
    if arm == "N":
        subprocess.run(["rm", "-rf", "/root/rp/nlog"])
        subprocess.Popen(["archil", "mount", cfg["disk"], m, "--region", cfg["region"], "--read-only", "--log-dir", "/root/rp/nlog", "-q"],
                         env={**os.environ, "ARCHIL_MOUNT_TOKEN": os.environ.get("T", "")}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    else:
        subprocess.Popen(["rclone", "mount", "r:" + cfg["disk"] + "/", m, "--config", "/root/rp/rclone.conf", "--read-only", "--vfs-cache-mode", "off",
                          "--dir-cache-time", "10s", "--poll-interval", "0", "--attr-timeout", "1s", "--no-checksum",
                          "--log-file", "/root/rp/rclone.log", "--log-level", "NOTICE"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    while time.perf_counter() - t < 120:
        if ismount(m) and os.path.isdir(m + "/corpus"):
            return time.perf_counter() - t
        time.sleep(0.05)
    return None
def drop():
    return subprocess.run(["bash", "-c", "sync; echo 3 > /proc/sys/vm/drop_caches"], capture_output=True).returncode
def one(spec):
    """Time one command (or each of a list, giving the median); check its output."""
    if spec["mode"] == "each":
        ts, ok = [], True
        for c in spec["cmd"]:
            s, rc, out, err = bash(c)
            if s is None: return {"secs": None, "ok": False, "out": "timeout"}
            ts.append(s); ok = ok and rc == 0
        return {"secs": statistics.median(ts), "ok": ok, "out": f"{len(ts)} files"}
    if spec["mode"] == "two":
        s1, rc1, o1, e1 = bash(spec["cmd"][0])
        if s1 is None: return {"secs": None, "ok": False, "out": "timeout"}
        s2, rc2, o2, e2 = bash(spec["cmd"][1])
        if s2 is None: return {"secs": None, "ok": False, "out": "timeout"}
        ok = rc1 == 0 and re.search(spec["expect"], o2) is not None
        return {"secs": s1 + s2, "fetch": s1, "tool": s2, "ok": ok, "out": o2 if ok else (o2 + " | " + e1 + e2)[-300:]}
    s, rc, out, err = bash(spec["cmd"])
    if s is None: return {"secs": None, "ok": False, "out": "timeout"}
    ok = re.search(spec["expect"], out) is not None
    return {"secs": s, "ok": ok, "out": out if ok else (out + " | " + err)[-300:]}
arm, res = job["arm"], {}
if arm in MNT:
    unmount(arm)
    res["drop_rc"] = drop()
    res["mount_secs"] = mount(arm)
    if res["mount_secs"] is None:
        print(json.dumps({**res, "error": "mount failed"})); sys.exit()
    time.sleep(1)
else:
    res["drop_rc"] = drop()
if arm.startswith("C"):
    subprocess.run(["rm", "-rf", "/dev/shm/rp"])
res["cold"] = one(job)
if not res["cold"].get("ok"):
    lg = {"R": "/root/rp/rclone.log", "N": "/root/rp/nlog"}.get(arm)
    if lg:
        res["log_tail"] = bash(f"(cat {lg} 2>/dev/null || cat {lg}/* 2>/dev/null) | grep -v ' DEBUG ' | tail -15", 30)[2][-1500:]
res["warm"] = []
if not arm.startswith("C"):
    for _ in range(job.get("warm", 2)):
        res["warm"].append(one(job))
print(json.dumps(res))
'''


def workloads(ds, arm):
    """The commands for one arm: list of (workload name, spec). $M is the store root."""
    M = {"L": "/bench/store", "N": "/mnt/n", "R": "/mnt/r"}.get(arm)
    T = {"C1": 1, "C16": 16}.get(arm)
    r = "r:{disk}/corpus"
    conf = "--config /root/rp/rclone.conf"
    text_dirs = "deep flat"
    w = []
    if M:
        w.append(("W1a list", {"mode": "one", "cmd": f"find {M}/corpus -type f | wc -l", "expect": f"^{ds['files']}$"}))
        w.append(("W1b list+sizes", {"mode": "one", "cmd": f"find {M}/corpus -type f -printf '%s\\n' | awk '{{s+=$1}} END {{print s}}'", "expect": f"^{ds['bytes']}$"}))
        w.append(("W2 read all text", {"mode": "one", "cmd": f"cd {M}/corpus && find {text_dirs} -type f -print0 | xargs -0 cat | wc -c", "expect": f"^{ds['text_bytes']}$"}))
        w.append(("W3 read large", {"mode": "one", "cmd": f"dd if={M}/corpus/large/0.bin of=/dev/null bs=1M 2>&1 | tail -1", "expect": "copied"}))
        w.append(("W4 peek large", {"mode": "one", "cmd": f"tail -c 4096 {M}/corpus/large/1.bin | sha256sum | cut -c1-64", "expect": "^" + ds["large_tail_sha256"]["large/1.bin"] + "$"}))
        w.append(("W5 rg quillfeather", {"mode": "one", "cmd": f"cd {M}/corpus && rg -l -F quillfeather {text_dirs} | wc -l", "expect": "^50$"}))
        for term, n in (("quasarbloom", 1), ("quillfeather", 50), ("zzabsent", 0)):
            w.append((f"W6 search {term}", {"mode": "one", "cmd": f"python3 -I {M}/drive2disk.py --root {M} search {term} | head -1", "expect": f"^{n} file"}))
        files = json.loads(ds["w7_files"])
        w.append(("W7 open one file", {"mode": "each", "cmd": [f"cat {M}/corpus/{f} > /dev/null" for f in files]}))
    else:
        w.append(("W1a list", {"mode": "one", "cmd": f"rclone lsf -R --files-only {conf} {r} | wc -l", "expect": f"^{ds['files']}$"}))
        fetch = " && ".join(f"rclone copy {r}/{d} /dev/shm/rp/{d} {conf} --transfers {T} --checkers {T} --ignore-checksum" for d in text_dirs.split())
        w.append(("W2 read all text", {"mode": "two", "cmd": [fetch, f"cd /dev/shm/rp && find {text_dirs} -type f -print0 | xargs -0 cat | wc -c"], "expect": f"^{ds['text_bytes']}$"}))
        if arm == "C1":
            w.append(("W3 read large", {"mode": "two", "cmd": [f"rclone copyto {r}/large/0.bin /dev/shm/rp/0.bin {conf} --multi-thread-streams 0 --ignore-checksum",
                                                              "sha256sum /dev/shm/rp/0.bin | cut -c1-64"], "expect": "^" + ds["large_sha256"]["large/0.bin"] + "$"}))
        w.append(("W5 rg quillfeather", {"mode": "two", "cmd": [fetch, f"cd /dev/shm/rp && rg -l -F quillfeather {text_dirs} | wc -l"], "expect": "^50$"}))
    return w


def main():
    archil.configure(api_key=os.environ.get("ARCHIL_API_KEY", "key-dummy-proxy-injected"), region=REGION, timeout=120)
    tag = secrets.token_hex(3)
    disk, sbs, users = None, [], []
    records = []
    try:
        st, d = api("POST", "/api/disks", {"name": f"rp-{tag}"})
        disk = (d or {}).get("diskId") or (d or {}).get("id") or ((d or {}).get("disk") or {}).get("id") if isinstance(d, dict) else None
        if not disk:
            raise SystemExit(f"disk create: {st} (no id)")
        log(f"disk created (rp-{tag})")
        fd = os.open(os.path.join(OUT, ".cleanup"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.write(fd, f"disk {disk}\nsandboxes rp-load-{tag} rp-bench-{tag}\n".encode()); os.close(fd)
        W = mkuser(disk, "token", f"rp-w-{tag}", False); users.append(W)
        Nt = mkuser(disk, "token", f"rp-n-{tag}", True); users.append(Nt)
        S = mkuser(disk, "s3", f"rp-s-{tag}", True); users.append(S)
        conf = "\n".join(["[r]", "type = s3", "provider = Other", f"endpoint = {S3}", f"access_key_id = {S['key']}",
                          f"secret_access_key = {S['secret']}", "force_path_style = true", "region = us-east-1", "list_version = 2", ""])  # as the reader writes it
        pyz = open(PYZ, "rb").read()
        smoke = "1" if A.smoke else "0"

        def prepare(sb, extra_apt):
            o = sh(sb, "export DEBIAN_FRONTEND=noninteractive; apt-get update -qq >/tmp/apt.log 2>&1; "
                       f"apt-get install -y -qq curl ca-certificates python3 fuse3 {extra_apt} >>/tmp/apt.log 2>&1; echo apt=$?; "
                       "curl -fsSL https://archil.com/install | sh >/tmp/archil-install.log 2>&1; echo archil-install=$?; "
                       "mkdir -p /root/rp /bench; chmod 700 /root/rp", timeout=900)
            log("prepare:", o.strip().replace("\n", " "))
            push(sb, "/root/rp/gen.py", GEN.encode())
            push(sb, "/root/rp/drive2disk.pyz", pyz)

        def build_store(sb):
            t = time.time()
            o = sh(sb, f"rm -rf /bench/store; mkdir -p /bench/store; python3 /root/rp/gen.py /bench/store {SEED} {smoke}", timeout=1800)
            try:
                ds = json.loads(o.strip().splitlines()[-1])
            except (ValueError, IndexError):
                raise SystemExit(f"generator failed: {o[-600:]}")
            push(sb, "/bench/store/drive2disk.py", LAUNCH.encode())
            o2 = sh(sb, "cp /root/rp/drive2disk.pyz /bench/store/ && cd /bench && python3 -I store/drive2disk.pyz --root store extract --natives rclone --budget 200 --state '{}' 2>&1 | tail -2", timeout=1800)
            log(f"store built in {round(time.time() - t, 1)} s:", o2.strip().replace("\n", " | "))
            return ds

        # ---------------------------------------------------------- loader
        loader = archil.create_sandbox(name=f"rp-load-{tag}", base_image="ubuntu:24.04", vcpu_count=4, mem_size_mib=8192, idle_ttl_seconds=3600, max_ttl_seconds=4 * 3600, on_timeout="delete")
        sbs.append(loader)
        log("loader sandbox up")
        prepare(loader, "")
        ds = build_store(loader)
        t = time.time()
        o = sh(loader, f"mkdir -p /mnt/w && ARCHIL_MOUNT_TOKEN=\"$T\" archil mount {disk} /mnt/w --region {REGION} 2>&1 | tail -1; "
                       "for i in $(seq 60); do mountpoint -q /mnt/w && break; sleep 1; done; mountpoint -q /mnt/w && echo mounted; "
                       "cp -a /bench/store/. /mnt/w/ && sync && echo copied; find /mnt/w/corpus -type f | wc -l; archil unmount /mnt/w 2>&1 | tail -1; echo done",
               {"T": W["token"]}, 3600)
        load_secs = round(time.time() - t, 1)
        log(f"load through the native client: {load_secs} s:", o.strip().replace("\n", " | "))
        if "copied" not in o or str(ds["files"]) not in o:
            raise SystemExit("load failed")
        try:
            loader.delete(); sbs.remove(loader); log("loader sandbox deleted")
        except Exception as e:
            log(f"loader delete: {e}")

        # ---------------------------------------------------------- bench machine
        try:
            bench = archil.create_sandbox(name=f"rp-bench-{tag}", base_image="ubuntu:24.04", vcpu_count=4, mem_size_mib=8192,
                                          idle_ttl_seconds=3600, max_ttl_seconds=4 * 3600, on_timeout="delete")
            size = {"vcpu": 4, "mem_mib": 8192}
        except Exception as e:
            log(f"4 vCPU / 8 GiB refused ({str(e)[:100]}); default size")
            bench = archil.create_sandbox(name=f"rp-bench-{tag}", base_image="ubuntu:24.04", idle_ttl_seconds=3600, max_ttl_seconds=4 * 3600, on_timeout="delete")
            size = {"vcpu": "default", "mem_mib": "default"}
        sbs.append(bench)
        log("bench sandbox up")
        prepare(bench, "rclone ripgrep")
        ds2 = build_store(bench)
        if ds2["sha256"] != ds["sha256"]:
            raise SystemExit("local store differs from the loaded one")
        sh(bench, 'umask 077; printf %s "$CONF" > /root/rp/rclone.conf', {"CONF": conf})
        w7 = sorted(json.loads(sh(bench, "cd /bench/store/corpus && python3 -c \"import os,json,random; f=sorted(os.path.join(d,x)[2:] for d,_,fs in os.walk('.') for x in fs if x.endswith('.txt')); print(json.dumps(random.Random(7).sample(f,50)))\"").strip().splitlines()[-1]))
        ds["w7_files"] = json.dumps(w7)
        push(bench, "/root/rp/runner.py", RUNNER.encode())
        sh(bench, f"printf %s '{json.dumps({'disk': disk, 'region': REGION})}' > /root/rp/cfg.json")
        env = json.loads(sh(bench, "python3 - <<'P'\nimport json,os,socket,subprocess,time\n"
                                   "def v(c):\n  try: return subprocess.run(c,shell=True,capture_output=True,text=True,timeout=30).stdout.strip().splitlines()[0]\n  except Exception as e: return str(e)\n"
                                   "def tcp(h,p):\n  ts=[]\n  for _ in range(10):\n    t=time.perf_counter(); s=socket.create_connection((h,p),5); ts.append(time.perf_counter()-t); s.close()\n  ts.sort(); return round(ts[5]*1000,2)\n"
                                   f"print(json.dumps({{'kernel':v('uname -r'),'cpus':os.cpu_count(),'mem':v('free -m | sed -n 2p'),'rclone':v('rclone version'),"
                                   f"'archil':v('archil --version 2>&1'),'rg':v('rg --version'),'region':'{REGION}','tcp_ms_s3':tcp('{S3[8:]}',443),'tcp_ms_control':tcp('{CONTROL[8:]}',443)}}))\nP").strip().splitlines()[-1])
        env["sandbox_size"] = size
        env["archil_mount_help"] = sh(bench, "archil mount --help 2>&1")[-8000:]
        env["archil_cache_dirs"] = sh(bench, "for d in /var/cache /var/lib /root/.cache /root/.local/share /tmp /run; do ls -d $d/*archil* 2>/dev/null; done; true").strip()
        env["drop_caches_rc"] = sh(bench, "sync; echo 3 > /proc/sys/vm/drop_caches; echo $?").strip().splitlines()[-1]
        env["load_secs_native_rw"] = load_secs
        save("env.json", env)
        save("dataset.json", {k: v for k, v in ds.items() if k != "w7_files"} | {"w7_files": w7, "smoke": A.smoke, "seed": SEED})
        log("env:", json.dumps({k: v for k, v in env.items() if k != "archil_mount_help"}))

        # ---------------------------------------------------------- timed runs
        plan = {arm: workloads(ds, arm) for arm in ARMS}
        names = []
        for arm in ARMS:
            for n, _ in plan[arm]:
                if n not in names:
                    names.append(n)
        cells = {}
        for name in names:
            arms_here = [a for a in ARMS if any(n == name for n, _ in plan[a])]
            reps = {a: A.reps for a in arms_here}
            for rep in range(A.reps):
                k = rep % len(arms_here)
                for arm in arms_here[k:] + arms_here[:k]:
                    if rep >= reps[arm]:
                        continue
                    spec = dict(next(s for n, s in plan[arm] if n == name))
                    if spec["mode"] != "each":
                        spec["cmd"] = [c.replace("{disk}", disk) for c in spec["cmd"]] if isinstance(spec["cmd"], list) else spec["cmd"].replace("{disk}", disk)
                    prev = cells.get((name, arm), [])
                    spec["warm"] = 1 if prev and prev[0] > 20 else 2
                    spec["arm"] = arm
                    jb = base64.b64encode(json.dumps(spec).encode()).decode()
                    o = sh(bench, f"echo {jb} | base64 -d > /root/rp/job.json && python3 /root/rp/runner.py /root/rp/job.json", {"T": Nt["token"]}, 3600)
                    try:
                        r = json.loads(o.strip().splitlines()[-1])
                    except (ValueError, IndexError):
                        r = {"error": "runner output: " + o[-300:]}
                    rec = {"w": name, "arm": arm, "rep": rep, **r}
                    records.append(rec)
                    save("results.json", records)
                    c = r.get("cold") or {}
                    log(f"{name:22} {arm:4} rep {rep}: cold {c.get('secs') and round(c['secs'], 3)} ok={c.get('ok')} "
                        f"warm {[w.get('secs') and round(w['secs'], 3) for w in r.get('warm', [])]} mount {r.get('mount_secs') and round(r['mount_secs'], 2)} "
                        f"drop {r.get('drop_rc')}{' ERR ' + str(r.get('error')) if r.get('error') else ''}{'' if c.get('ok', True) else ' OUT ' + str(c.get('out'))}")
                    if c.get("secs") is not None:
                        cells.setdefault((name, arm), []).append(c["secs"])
                        if rep == 0 and c["secs"] > 600:
                            reps[arm] = 1
                        elif rep == 0 and c["secs"] > 60:
                            reps[arm] = 3
                    bad = [x for x in records if x["w"] == name and x["arm"] == arm and not (x.get("cold") or {}).get("ok")]
                    if len(bad) >= 3:
                        log(f"three failed runs of {name} on {arm}: cell stopped")
                        reps[arm] = 0
                    if r.get("log_tail"):
                        log(f"log tail ({arm}): {r['log_tail'][-600:]}")
        summary(records)
    finally:
        for sb in sbs:
            try:
                sb.delete(); log("sandbox deleted")
            except Exception as e:
                log(f"LEFTOVER sandbox: {e}")
        for u in users:
            st, _ = api("DELETE", f"/api/disks/{disk}/users/{u['kind']}?identifier={u['ident']}")
            log(f"user {u['nick']} delete: {st}")
        if disk:
            st, _ = api("DELETE", f"/api/disks/{disk}")
            log(f"disk delete: {st}" + ("" if st in (200, 202, 204) else " LEFTOVER"))


def med(xs):
    xs = [x for x in xs if x is not None]
    return {"median": round(statistics.median(xs), 4), "min": round(min(xs), 4), "max": round(max(xs), 4), "n": len(xs)} if xs else None


def summary(records):
    table = {}
    for r in records:
        c = r.get("cold") or {}
        if not c.get("ok"):
            continue
        t = table.setdefault(r["w"], {}).setdefault(r["arm"], {"cold": [], "warm": [], "mount": [], "fetch": [], "tool": []})
        t["cold"].append(c.get("secs"))
        if c.get("fetch") is not None:
            t["fetch"].append(c["fetch"]); t["tool"].append(c["tool"])
        if r.get("warm"):
            t["warm"].append(r["warm"][-1].get("secs") if r["warm"][-1].get("ok") else None)
        if r.get("mount_secs") is not None:
            t["mount"].append(r["mount_secs"])
    out = {w: {a: {k: med(v) for k, v in d.items() if v} for a, d in arms.items()} for w, arms in table.items()}
    save("summary.json", out)
    for w, arms in out.items():
        log(f"SUMMARY {w}: " + "; ".join(f"{a} cold {d.get('cold', {}).get('median') if d.get('cold') else None}"
                                         f" warm {d['warm']['median'] if d.get('warm') else '-'}" for a, d in arms.items()))
    return out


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
        os._exit(code)  # a sandbox exec still blocked in its worker thread must not keep the process alive after cleanup
