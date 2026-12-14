#!/usr/bin/env python3
"""Minimal Archil exec client for driving the store from a shell (this container or a laptop).

The API key comes from $ARCHIL_API_KEY, or is added by an egress proxy (then any placeholder works).
Usage:
  ax.py run  'command'            synchronous-looking: async start + poll, prints JSON result
  ax.py run  -f script.sh [args]  the script's text is the command (args become $1..)
Options: --disk dsk-..., --ro (read-only mount), --timeout SECONDS, --size small|default|large
"""
from __future__ import annotations
import argparse, json, os, shlex, sys, time, urllib.request

CONTROL = os.environ.get("ARCHIL_CONTROL", "https://control.green.us-east-1.aws.prod.archil.com")
DISK = os.environ.get("ARCHIL_DISK_ID", "dsk-<disk-id>")


def call(method: str, path: str, body=None, timeout=90):
    req = urllib.request.Request(CONTROL + path, method=method,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"authorization": "Bearer " + os.environ.get("ARCHIL_API_KEY", "proxy-injected"),
                                          "content-type": "application/json", "accept": "application/json"})
    for attempt in range(6):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                d = json.load(r)
            break
        except urllib.error.HTTPError as e:
            # 429 is refused before running, so a retry cannot run the command twice; a GET is always safe.
            if (e.code == 429 or (method == "GET" and e.code >= 500)) and attempt < 5:
                time.sleep(float(e.headers.get("retry-after") or 2 ** attempt))
                continue
            raise SystemExit(f"{method} {path}: HTTP {e.code} {e.read()[:400]!r}")
    if not d.get("success"):
        raise SystemExit(f"{method} {path}: {d}")
    return d["data"]


def run(command: str, disk=DISK, ro=False, timeout=300, extra=None) -> dict:
    if len(command.encode()) > 100 * 1024:
        raise SystemExit("command over 100 KiB")
    mount = {"disk": disk, "conditional": True}
    if ro:
        mount = {"disk": disk, "readOnly": True}
    body = {"disks": {"d": mount}, "command": command, "async": True, "timeoutSeconds": timeout, **(extra or {})}
    t0 = time.time()
    eid = call("POST", "/api/exec", body)["execId"]
    while True:
        s = call("GET", f"/api/exec/{eid}?wait=60", timeout=90)
        if s.get("status") in ("completed", "failed"):
            s["wallMs"] = int((time.time() - t0) * 1000)
            s["execId"] = eid
            return s
        time.sleep(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("verb", choices=["run"])
    ap.add_argument("command", nargs="?")
    ap.add_argument("-f", "--file")
    ap.add_argument("args", nargs="*")
    ap.add_argument("--disk", default=DISK)
    ap.add_argument("--ro", action="store_true")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--json", action="store_true", help="print the whole result as JSON")
    a = ap.parse_args()
    if a.file:
        argv = ([a.command] if a.command else []) + a.args
        cmd = "exec bash -c " + shlex.quote(open(a.file).read()) + " ax " + " ".join(shlex.quote(x) for x in argv)
    else:
        cmd = a.command
    r = run(cmd, a.disk, a.ro, a.timeout)
    if a.json:
        print(json.dumps(r))
    else:
        sys.stdout.write(r.get("stdout") or "")
        sys.stderr.write(r.get("stderr") or "")
        print(f"\n[exec {r['status']} exit={r.get('exitCode')} executeMs={r.get('executeMs')} wallMs={r['wallMs']} {r.get('error') or ''}]", file=sys.stderr)
    sys.exit(0 if r.get("exitCode") == 0 else 1)


if __name__ == "__main__":
    main()
