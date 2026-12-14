"""Runs as root on a test machine. Captures, for one person's home, everything the product shows that person and the
machine's own truth about it, as one JSON object on stdout:
  - every entry in ~/drive (link, notice file or other) and, for each folder link, what the person gets when they list
    it, read a file in it, and try to save a file in it (the probe file is removed again when the save works);
  - `drive2disk status` as the person, and as root for that home (`sudo drive2disk status`, as the person types it);
  - the notices (ACCESS-ENDED.txt, RENEW-SOON.txt, a notice in a folder's place), ~/drive/README.md, ~/drive-unsaved;
  - the machine's truth: guard processes, drive2disk mounts, the store's state.json, the tail of guard.log.
Usage: python3 cap.py <person>   (root: the machine's own home)"""
import json, os, pwd, re, subprocess, sys, time

PERSON = sys.argv[1]
HOME = pwd.getpwnam(PERSON).pw_dir
DRIVE = os.path.join(HOME, "drive")
T = 15                                    # seconds a single read or write may take before it counts as hanging


def run(cmd, as_person=True, timeout=60):
    """A shell command as the person would type it in their own shell (root: as root, in /root)."""
    if PERSON != "root" and as_person:
        argv = ["su", PERSON, "-s", "/bin/bash", "-c", "cd ~; " + cmd]
    else:
        argv = ["bash", "-c", f"cd {HOME}; " + cmd]
    env = {k: v for k, v in os.environ.items() if not k.startswith("DRIVE2DISK")}
    t = time.time()
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env)
        return {"rc": r.returncode, "out": r.stdout, "err": r.stderr, "s": round(time.time() - t, 2)}
    except subprocess.TimeoutExpired as e:
        return {"rc": "timeout", "out": (e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or ""),
                "err": "", "s": round(time.time() - t, 2)}


def q(s):
    return "'" + s.replace("'", "'\\''") + "'"


def probe(path):
    """List, read one file, save one file: as the person, each bounded by T seconds."""
    p = {}
    p["ls"] = run(f"timeout {T} ls -A {q(path)} 2>&1 | head -40; exit ${{PIPESTATUS[0]}}")
    # A Drive folder's files are under corpus/; a space's at its top. The first regular file found is read.
    f = run(f"timeout {T} find -L {q(path)} -maxdepth 6 -type f ! -name '.journey-*' 2>/dev/null | grep -v '/\\.' | head -1")
    target = (f["out"].strip().splitlines() or [""])[0]
    p["read_file"] = target[len(path):] if target.startswith(path) else target
    p["read"] = run(f"timeout {T} head -c 4096 {q(target)} | wc -c; exit ${{PIPESTATUS[0]}}") if target else {"rc": "no-file", "out": "", "err": "", "s": 0}
    name = f".journey-probe-{os.getpid()}-{int(time.time() * 1000) % 100000}"
    p["write"] = run(f"timeout {T} sh -c {q('echo probe > ' + q(os.path.join(path, name)))} 2>&1; rc=$?; "
                     f"test $rc = 0 && rm -f {q(os.path.join(path, name))}; exit $rc")
    return p


def store_of(target):
    m = re.match(r"(/var/lib/drive2disk/[^/]+)/", target or "")
    return m.group(1) if m else None


cap = {"at": time.time(), "person": PERSON, "home": HOME, "entries": {}}
stores = set()
if os.path.isdir(DRIVE):
    for name in sorted(os.listdir(DRIVE)):
        p = os.path.join(DRIVE, name)
        e = {}
        if os.path.islink(p):
            e["kind"] = "link"
            e["target"] = os.readlink(p)
            if store_of(e["target"]):
                stores.add(store_of(e["target"]))
            e["probe"] = probe(p)
        elif os.path.isfile(p):
            e["kind"] = "file"
            st = os.stat(p)
            e["mode"] = oct(st.st_mode & 0o777)
            e["owner"] = pwd.getpwuid(st.st_uid).pw_name
            e["text"] = open(p, errors="replace").read(8000)
            e["write"] = run(f"timeout {T} sh -c {q('echo late >> ' + q(os.path.join(p, 'x.txt')))} 2>&1")
        else:
            e["kind"] = "dir" if os.path.isdir(p) else "other"
        cap["entries"][name] = e
else:
    cap["no_drive"] = True

cap["status_person"] = run("drive2disk status 2>&1", timeout=120)
if PERSON != "root":
    cap["status_sudo"] = run("sudo drive2disk status 2>&1", timeout=120)
# The guard may act while the statuses run (it checks every 15 s): what ~/drive held after them, for the later ones.
cap["entries_after"] = {n: ("link" if os.path.islink(os.path.join(DRIVE, n)) else "file" if os.path.isfile(os.path.join(DRIVE, n)) else "other")
                        for n in (os.listdir(DRIVE) if os.path.isdir(DRIVE) else [])}
cap["unsaved"] = run("find ~/drive-unsaved -type f 2>/dev/null | sed \"s#^$HOME/##\" | head -40")["out"].splitlines()

# The machine's truth.
ps = subprocess.run(["ps", "-eo", "pid=,user=,stat=,args="], capture_output=True, text=True).stdout
cap["guards"] = [ln.split(None, 3) for ln in ps.splitlines() if "drive2disk guard" in ln and "ps -eo" not in ln]
cap["mounts"] = [ln.split()[1:3] for ln in open("/proc/mounts") if "/var/lib/drive2disk" in ln]
# The store this home uses, even with no link left: drive2disk names it.
s = run("drive2disk store 2>/dev/null", timeout=30)["out"].strip()
if s.startswith("/var/lib/drive2disk/"):
    stores.add(s)
cap["stores"] = {}
for s in sorted(stores):
    d = {}
    try:
        st = json.load(open(os.path.join(s, "state.json")))
        d["state"] = {k: st.get(k) for k in ("session", "route", "kind", "name", "expires_at", "renew_pending", "over")}
        d["state"]["folders"] = [{k: f.get(k) for k in ("key", "title", "kind", "writable", "dir", "mnt", "cut", "ready")} for f in st.get("folders", [])]
    except (OSError, ValueError) as e:
        d["state_error"] = str(e)
    try:
        d["guard_log"] = open(os.path.join(s, "guard.log"), errors="replace").read().splitlines()[-8:]
    except OSError:
        d["guard_log"] = []
    try:
        d["guard_status"] = json.load(open(os.path.join(s, "guard.status")))
    except (OSError, ValueError):
        d["guard_status"] = None
    cap["stores"][s] = d
cap["tools"] = {t: subprocess.run(["bash", "-c", f"command -v {t}"], capture_output=True).returncode == 0 for t in ("pdftotext", "pdfimages", "pdftoppm", "tesseract", "magick")}
cap["took"] = round(time.time() - cap["at"], 1)
print(json.dumps(cap))
