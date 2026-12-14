#!/usr/bin/env python3
"""Lint the reader scripts the Worker serves (reader/*.py) before a deploy: they run on other people's machines,
where a NameError is found only by someone connecting. Uses pyflakes (pip install pyflakes)."""
import glob, os, subprocess, sys

here = os.path.dirname(os.path.abspath(__file__))
files = sorted(glob.glob(os.path.join(here, "..", "reader", "*.py")))
try:
    import pyflakes  # noqa: F401
except ImportError:
    sys.exit("lint-reader: pyflakes is not installed (pip install pyflakes); not deploying an unchecked reader.")
r = subprocess.run([sys.executable, "-m", "pyflakes", *files])
if r.returncode:
    sys.exit("lint-reader: fix the reader before deploying.")
# Root's rules (pass 7): root never runs Python that loads from the caller's home or environment, and under sudo the
# caller passes nothing but the token. Each is a line-level rule; a reader change that needs an exception says why here.
import re
bad = []
for f in files:
    for n, line in enumerate(open(f), 1):
        code = line.split("#", 1)[0]
        if "sys.executable" in code and "[sys.executable" in code and '"-I"' not in code:
            bad.append(f"{os.path.basename(f)}:{n}: Python started without -I (isolated)")
        if re.search(r"os\.path\.expanduser|os\.environ\[.HOME.\]|environ\.get\(.HOME.", code):
            bad.append(f"{os.path.basename(f)}:{n}: HOME read (whose home comes from _person(), never HOME)")
        # Pass 8: root reads no file inside a mount (other people write them, on other machines): a walk or an open
        # under where(f) goes through as_user, with the mount's top as an argument.
        if re.search(r"os\.walk\(where\(|open\([^)]*where\(", code):
            bad.append(f"{os.path.basename(f)}:{n}: reads inside a mount as root (run it with as_user)")
# drive2disk-cli.py replaces root's environment at load; every read of it must come before that line.
cli = open(os.path.join(here, "..", "reader", "drive2disk-cli.py")).read().splitlines()
cut = next((i for i, l in enumerate(cli) if "os.environ.clear()" in l), None)
if cut is None:
    bad.append("drive2disk-cli.py: root's environment is no longer replaced (os.environ.clear())")
else:
    for n, line in enumerate(cli[cut + 1:], cut + 2):
        code = line.split("#", 1)[0]
        if re.search(r"os\.environ\.get\(|os\.environ\[|_own_choice\(|os\.getenv\(", code):
            bad.append(f"drive2disk-cli.py:{n}: reads the environment after it was replaced (read it in the header)")
# Pass 8: other processes are known only from root_procs() (root's own; any user can name a process anything): it is
# the one place that reads a command line.
seen = [(os.path.basename(f), n) for f in files for n, l in enumerate(open(f), 1) if "/cmdline" in l.split("#", 1)[0]]
body = "\n".join(cli)
rp = body[body.find("def root_procs"):][:1200]
if len(seen) != 1 or seen[0][0] != "drive2disk-cli.py" or "/cmdline" not in rp or "st_uid != 0" not in rp:
    bad.append(f"a process's command line is read outside root_procs(), or root_procs() no longer keeps root's only: {seen}")
# Keys (step 2): no token is written to disk, and root never opens the person's key (they could change it): it is
# read only in _view_key(), which returns at once for root; connect.py only writes it.
for f in files:
    for n, line in enumerate(open(f), 1):
        code = line.split("#", 1)[0]
        if re.search(r"\bTOKEN\b", code) and re.search(r"private_write|private_json|\.write\(|open\([^)]*['\"][wa]", code):
            bad.append(f"{os.path.basename(f)}:{n}: the token written to disk (keep keys only)")
        if "view-key" in code and os.path.basename(f) == "connect.py" and "private_write(" not in code and "os.remove(" not in code:   # written, or removed by name (unlink follows no link)
            bad.append(f"connect.py:{n}: view-key used other than written")
vk = body[body.find("def _view_key"):][:400]
if [l for l in cli if "view-key" in l.split("#", 1)[0]] != [l for l in vk.splitlines() if "view-key" in l.split("#", 1)[0]] or "if os.geteuid() == 0:\n        return None" not in vk:
    bad.append("drive2disk-cli.py: view-key opened outside _view_key(), or _view_key() no longer refuses root")
get = open(os.path.join(here, "..", "reader", "get.sh")).read()
for m in re.finditer(r"--preserve-env=([A-Za-z0-9_,]+)", get):
    if m.group(1) != "DRIVE2DISK_TOKEN":
        bad.append(f"get.sh: sudo keeps {m.group(1)}; only DRIVE2DISK_TOKEN may pass")
code = "\n".join(l for l in get.splitlines() if not l.lstrip().startswith("#"))
for m in re.finditer(r"\bcurl -(?!q )", code):
    bad.append("get.sh: curl without -q first (it would read a .curlrc)")
if re.search(r"\bpython3 (?!-I |>)", code):
    bad.append("get.sh: python3 without -I")
if bad:
    sys.exit("lint-reader:\n  " + "\n  ".join(bad))
print(f"lint-reader: {len(files)} files clean")
