import json, os, re, subprocess, sys, time, urllib.request
import archil
OUT = sys.argv[1]; os.makedirs(OUT, exist_ok=True)
CONTROL = "https://control.green.us-east-1.aws.prod.archil.com"
def api(m, p, b=None):
    r = urllib.request.Request(CONTROL + p, method=m, data=json.dumps(b).encode() if b is not None else None,
        headers={"authorization": "Bearer key-dummy-proxy-injected", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=60) as x:
            t = x.read().decode(); j = json.loads(t) if t.strip() else None
            return x.status, (j.get("data", j) if isinstance(j, dict) else j)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]
red = lambda s: re.sub(r"dsk-[0-9a-f]{16}", "dsk-<redacted>", str(s))
archil.configure(api_key="key-dummy-proxy-injected", region="aws-us-east-1", timeout=300)
st, d = api("POST", "/api/disks", {"name": "ssb-sql-" + os.urandom(3).hex()})
disk = d.get("diskId") or d.get("id") or (d.get("disk") or {}).get("id")
log = open(os.path.join(OUT, "server-sqlite.log"), "w")
try:
    dk = archil.get_disk(disk)
    import base64
    T = os.path.dirname(os.path.abspath(__file__)) + "/"
    g = base64.b64encode(open(T + "gen.py", "rb").read()).decode(); f = base64.b64encode(open(T + "fts_build.py", "rb").read()).decode()
    for name, n in (("s6", 2000), ("l6", 50000)):
        cmd = (f"set -e; cd /tmp; echo {g} | base64 -d > gen.py; echo {f} | base64 -d > fb.py; python3 gen.py st {n} 6000 20261213 >/dev/null; "
               f"mv st/corpus st/text; mkdir -p /mnt/archil/disk/{name}; python3 fb.py st /mnt/archil/disk/{name}/fts.db; sync; python3 -c 'import sqlite3;print(sqlite3.sqlite_version)'")
        t = time.time()
        r = archil.exec(command=cmd, disks={"disk": archil.ExecMountSpec(disk=disk, read_only=False)}, timeout_seconds=900)
        log.write(f"built {name} in exec: exit {r.exit_code} in {time.time()-t:.1f} s: {red((r.stdout or '')[-300:])} {red((r.stderr or '')[-300:])}\n"); log.flush()
    NODE = r"""const {DatabaseSync}=require('node:sqlite');const [p,q]=process.argv.slice(1);const t=performance.now();
const db=new DatabaseSync(p,{readOnly:true});const r=db.prepare('SELECT count(*) AS n FROM t WHERE t MATCH ?').get(q);
console.log(JSON.stringify({n:r.n,inner_ms:+(performance.now()-t).toFixed(1),sqlite:db.prepare('select sqlite_version() v').get().v}));"""
    import shlex
    runs = []
    for rep in range(3):
        for name in ("s6", "l6"):
            for term in ("quasarbloom", "quillfeather", "INV-77", "zzabsent"):
                q = " AND ".join('"' + g.replace('"', '""') + '"' for g in sorted({term[i:i + 3] for i in range(len(term) - 2)}))
                cmd = f"node --no-warnings -e {shlex.quote(NODE)} /mnt/archil/disk/{name}/fts.db {shlex.quote(q)}"
                t = time.perf_counter()
                r = archil.exec(command=cmd, disks={"disk": archil.ExecMountSpec(disk=disk, read_only=True)}, timeout_seconds=120)
                wall = time.perf_counter() - t
                tm = getattr(r, "timing", None)
                rec = {"rep": rep, "db": name, "term": term, "wall_s": round(wall, 4), "exit": r.exit_code,
                       "out": red((r.stdout or "").strip()[-200:]), "err": red((r.stderr or "").strip()[-200:]),
                       "timing": red(tm.__dict__ if hasattr(tm, "__dict__") else tm)}
                runs.append(rec); log.write(json.dumps(rec) + "\n"); log.flush()
    rtt = []
    for _ in range(5):
        t = time.perf_counter(); api("GET", f"/api/disks/{disk}"); rtt.append(round((time.perf_counter() - t) * 1000, 1))
    log.write(f"control API round trip from here (ms): {rtt}\n")
finally:
    st, _ = api("DELETE", f"/api/disks/{disk}"); log.write(f"disk delete: {st}\n"); log.close()
print(open(os.path.join(OUT, "server-sqlite.log")).read())
