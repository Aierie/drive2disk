"""One run of the real connect.py on the model's machine (test/tear/pair_host.py starts it, as the person's command
does: root, Python isolated). Only what has no stand-in is replaced: mounting (a plain folder), installing programs,
the guard. Time runs at TEAR_TIME_SCALE (sleeps are shortened; the service's own clock is the host's).

The waiter connect.py starts is this file again (spawn_waiter runs its module's __file__), with DRIVE2DISK_WAIT=1:
the real spawn, the real lock and the real hand-over, with the same stand-ins."""
import importlib.machinery, importlib.util, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
R = os.environ.get("READER_DIR") or os.path.join(HERE, "..", "..", "reader")
SCALE = float(os.environ.get("TEAR_TIME_SCALE") or "0.05")      # read before connect.py replaces the environment
BUG = os.environ.get("TEAR_BUG", "")
_sleep = time.sleep
time.sleep = lambda s: _sleep(max(0.0, s) * SCALE)
os.environ.setdefault("DRIVE2DISK_CLI", os.path.join(R, "drive2disk-cli.py"))

loader = importlib.machinery.SourceFileLoader("con", os.path.join(R, "connect.py"))
spec = importlib.util.spec_from_loader("con", loader)
con = importlib.util.module_from_spec(spec)
loader.exec_module(con)
con.__file__ = os.path.abspath(__file__)
# The waiter this run may start gets its environment from this process's (replaced) one: the model's settings again,
# so it runs the same copy of the reader, at the same speed, with the same planted bug.
os.environ.update({k: v for k, v in (("READER_DIR", os.path.abspath(R)), ("TEAR_TIME_SCALE", str(SCALE)), ("TEAR_BUG", BUG)) if v})
cli = con.ds


def native_mount(f, region, mnt):
    os.makedirs(mnt, exist_ok=True)
    with open(os.path.join(mnt, "a.txt"), "w") as fh:
        fh.write("synthetic\n")
    return True, None


con.native_ready, con.s3_ready, con.native_mount = (lambda: True), (lambda: False), native_mount
con.install_program = con.install_connect = lambda dest: None
con.legacy_found = lambda: []
cli.stop_guards = lambda: None
cli.start_guard = lambda store_held=False: True
if BUG == "no-lock":                     # planted: the pairing lock does nothing (pair_host.py TEAR_BUG)
    con.fcntl = type("NoLock", (), {"LOCK_EX": 0, "LOCK_NB": 0, "LOCK_UN": 0, "flock": staticmethod(lambda *a: None)})

if con.WAITING:
    con.as_waiter()
con.main()
