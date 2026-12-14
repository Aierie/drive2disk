#!/usr/bin/env python3
"""What does Archil's S3 endpoint answer for the second page of a listing?

Own disk, own read-write S3 key, 1,001 tiny synthetic objects in one folder; raw ListObjectsV2 and
ListObjects (v1) calls through boto3, so rclone is out of the picture. Deletes the key and the disk.
Usage: s3-pageprobe.py OUTDIR
"""
import json, os, re, secrets, sys, time, urllib.error, urllib.request
import boto3, botocore.config, botocore.exceptions

CONTROL = "https://control.green.us-east-1.aws.prod.archil.com"
S3 = "https://s3.green.us-east-1.aws.prod.archil.com"
OUT = sys.argv[1]; os.makedirs(OUT, exist_ok=True)
LOG = open(os.path.join(OUT, "pageprobe.log"), "a"); SEC = []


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


def timed(label, fn):
    t = time.time()
    try:
        r = fn()
        return round(time.time() - t, 2), r, None
    except (botocore.exceptions.BotoCoreError, botocore.exceptions.ClientError) as e:
        return round(time.time() - t, 2), None, f"{type(e).__name__}: {scrub(e)[:200]}"


tag = secrets.token_hex(3); disk = ident = None
try:
    st, d = api("POST", "/api/disks", {"name": f"pp-{tag}"})
    disk = (d or {}).get("diskId") or (d or {}).get("id"); SEC.append(disk)
    log("disk create:", st)
    st, u = api("POST", f"/api/disks/{disk}/users",
                {"type": "s3", "nickname": f"pp-{tag}", "readOnly": False,
                 "expiresAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 7200))})
    ident = u["identifier"]; SEC += [u["s3AccessKeyId"], u["s3SecretKey"], ident]
    log("s3 user create:", st)
    s3 = boto3.client("s3", endpoint_url=S3, aws_access_key_id=u["s3AccessKeyId"], aws_secret_access_key=u["s3SecretKey"],
                      region_name="us-east-1",
                      config=botocore.config.Config(s3={"addressing_style": "path"}, read_timeout=30, connect_timeout=15,
                                                    request_checksum_calculation="when_required", response_checksum_validation="when_required",
                                                    retries={"max_attempts": 1}))
    time.sleep(5)
    t = time.time()
    for i in range(1001):
        s3.put_object(Bucket=disk, Key=f"f/x{i:04d}.txt", Body=b"x")
    log(f"put 1001 objects: {time.time() - t:.1f} s")
    res = {}
    for mk in (1000, 500):
        secs, r, err = timed("p1", lambda: s3.list_objects_v2(Bucket=disk, Prefix="f/", MaxKeys=mk))
        p1 = {"secs": secs, "err": err}
        if r:
            p1.update(keys=r.get("KeyCount"), truncated=r.get("IsTruncated"), token=bool(r.get("NextContinuationToken")),
                      last=r["Contents"][-1]["Key"] if r.get("Contents") else None)
        log(f"v2 MaxKeys={mk} page 1:", json.dumps(p1))
        p2 = None
        if r and r.get("NextContinuationToken"):
            tok = r["NextContinuationToken"]
            secs, r2, err = timed("p2", lambda: s3.list_objects_v2(Bucket=disk, Prefix="f/", MaxKeys=mk, ContinuationToken=tok))
            p2 = {"secs": secs, "err": err}
            if r2:
                p2.update(keys=r2.get("KeyCount"), truncated=r2.get("IsTruncated"),
                          first=r2["Contents"][0]["Key"] if r2.get("Contents") else None)
            log(f"v2 MaxKeys={mk} page 2 (continuation token):", json.dumps(p2))
        # StartAfter is the other way to ask for the next page
        if p1.get("last"):
            secs, r3, err = timed("sa", lambda: s3.list_objects_v2(Bucket=disk, Prefix="f/", MaxKeys=mk, StartAfter=p1["last"]))
            p3 = {"secs": secs, "err": err}
            if r3:
                p3.update(keys=r3.get("KeyCount"), first=r3["Contents"][0]["Key"] if r3.get("Contents") else None)
            log(f"v2 MaxKeys={mk} page 2 (StartAfter):", json.dumps(p3))
        # v1 with Marker
        if p1.get("last"):
            secs, r4, err = timed("v1", lambda: s3.list_objects(Bucket=disk, Prefix="f/", MaxKeys=mk, Marker=p1["last"]))
            p4 = {"secs": secs, "err": err}
            if r4:
                p4.update(keys=len(r4.get("Contents", [])), first=r4["Contents"][0]["Key"] if r4.get("Contents") else None)
            log(f"v1 MaxKeys={mk} page 2 (Marker):", json.dumps(p4))
        res[mk] = {"p1": p1, "p2": p2}
finally:
    if ident:
        st, _ = api("DELETE", f"/api/disks/{disk}/users/s3?identifier={ident}"); log("user delete:", st)
    if disk:
        st, _ = api("DELETE", f"/api/disks/{disk}"); log("disk delete:", st)
