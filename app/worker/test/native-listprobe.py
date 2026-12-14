#!/usr/bin/env python3
"""Does the native Archil client list folders past 1,000 entries? (The S3 route needed ListObjectsV2 for that.)

Own disk and token, an Archil sandbox; writes 1,001 and 5,000 tiny synthetic files through a read-write native mount,
then lists each folder through a fresh read-only native mount. Deletes the sandbox, token and disk.
Usage: native-listprobe.py OUTDIR
"""
import base64, json, os, re, secrets, sys, time, urllib.error, urllib.request
import archil

CONTROL = "https://control.green.us-east-1.aws.prod.archil.com"
OUT = sys.argv[1]; os.makedirs(OUT, exist_ok=True)
LOG = open(os.path.join(OUT, "native-listprobe.log"), "a"); SEC = []


def scrub(s):
    s = str(s)
    for x in SEC:
        if x:
            s = s.replace(x, "<redacted>")
    return re.sub(r"dsk-[0-9a-f]{16}", "dsk-<redacted>", s)


def log(*a):
    line = time.strftime("%H:%M:%S ") + scrub(" ".join(map(str, a)))
    print(line, flush=True); LOG.write(line + "\n"); LOG.flush()


def api(m, p, b=None):
    r = urllib.request.Request(CONTROL + p, method=m, data=json.dumps(b).encode() if b is not None else None,
                               headers={"authorization": "Bearer key-dummy-proxy-injected", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=60) as x:
            t = x.read().decode(); j = json.loads(t) if t.strip() else None
            return x.status, (j.get("data", j) if isinstance(j, dict) else j)
    except urllib.error.HTTPError as e:
        return e.code, scrub(e.read().decode()[:300])


def sh(sb, script, env=None, timeout=900):
    b = base64.b64encode(script.encode()).decode()
    r = sb.exec(f"echo {b} | base64 -d > /tmp/s.sh && bash /tmp/s.sh", env=env or {}, timeout_seconds=timeout)
    return scrub((r.stdout or "") + (r.stderr or ""))


archil.configure(api_key=os.environ.get("ARCHIL_API_KEY", "key-dummy-proxy-injected"), region="aws-us-east-1", timeout=120)
tag = secrets.token_hex(3); disk = ident = sb = None
try:
    st, d = api("POST", "/api/disks", {"name": f"nl-{tag}"})
    disk = (d or {}).get("diskId") or (d or {}).get("id"); SEC.append(disk); log("disk create:", st)
    st, u = api("POST", f"/api/disks/{disk}/users", {"type": "token", "nickname": f"nl-{tag}", "readOnly": False,
                "expiresAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 7200))})
    ident = u["identifier"]; tok = u["token"]; SEC += [tok, ident]; log("token user create:", st)
    sb = archil.create_sandbox(name=f"nl-{tag}", base_image="ubuntu:24.04", idle_ttl_seconds=1800, max_ttl_seconds=7200, on_timeout="delete")
    log("sandbox up")
    log(sh(sb, "export DEBIAN_FRONTEND=noninteractive; apt-get update -qq >/dev/null 2>&1; apt-get install -y -qq curl ca-certificates fuse3 >/dev/null 2>&1;"
               " curl -fsSL https://archil.com/install | sh >/dev/null 2>&1; archil --version 2>&1 | head -1").strip())
    env = {"ARCHIL_MOUNT_TOKEN": tok, "D": disk}
    out = sh(sb, r'''
set -u
mkdir -p /mnt/w; archil mount "$D" /mnt/w --region aws-us-east-1 >/tmp/m.log 2>&1 &
for i in $(seq 1 120); do mountpoint -q /mnt/w && break; sleep 0.5; done
mountpoint -q /mnt/w || { echo "rw mount failed"; tail -5 /tmp/m.log; exit 1; }
t=$(date +%s.%N)
mkdir -p /mnt/w/f1001 /mnt/w/f5000
for i in $(seq 0 1000); do echo x > /mnt/w/f1001/x$i.txt; done
for i in $(seq 0 4999); do echo x > /mnt/w/f5000/x$i.txt; done
sync; echo "wrote 6001 files in $(echo "$(date +%s.%N) - $t" | bc 2>/dev/null || echo ?) s"
archil unmount /mnt/w >/dev/null 2>&1 || fusermount3 -u /mnt/w; sleep 2
sync; echo 3 > /proc/sys/vm/drop_caches
mkdir -p /mnt/r; archil mount "$D" /mnt/r --region aws-us-east-1 --read-only >/tmp/r.log 2>&1 &
for i in $(seq 1 120); do mountpoint -q /mnt/r && break; sleep 0.5; done
mountpoint -q /mnt/r || { echo "ro mount failed"; tail -5 /tmp/r.log; exit 1; }
for f in f1001 f5000; do
  s=$(date +%s%N); n=$(timeout 300 ls -f /mnt/r/$f | grep -c '^x'); rc=$?; e=$(date +%s%N)
  echo "list $f: $n entries in $(( (e - s) / 1000000 )) ms (rc $rc)"
done
s=$(date +%s%N); n=$(timeout 300 find /mnt/r -type f | wc -l); e=$(date +%s%N)
echo "find all: $n files in $(( (e - s) / 1000000 )) ms"
archil unmount /mnt/r >/dev/null 2>&1 || fusermount3 -u /mnt/r
''', env, 1800)
    for line in out.strip().splitlines():
        log(line)
finally:
    if sb:
        try:
            sb.delete(); log("sandbox deleted")
        except Exception as e:
            log("LEFTOVER sandbox:", type(e).__name__)
    if ident:
        st, _ = api("DELETE", f"/api/disks/{disk}/users/token?identifier={ident}"); log("user delete:", st)
    if disk:
        st, _ = api("DELETE", f"/api/disks/{disk}"); log("disk delete:", st)
