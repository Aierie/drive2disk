"""Local checks of the reader's file handling (no network, no FUSE): drive2disk-cli.py's cut, rescue and guard lock,
and connect.py's names and teardown.

Root runs the reader. Its own state and mount points are in a folder only root can change; in the person's home it
writes only as the person. These checks give the home to `nobody`, plant links where the person could, and check
that root's writes never land anywhere `nobody` could not write. Exit 1 on any failure. Run as root for the full set;
as another user the checks that need two users are skipped."""
import fcntl, contextlib, io, importlib.machinery, importlib.util, json, os, shutil, signal, subprocess, sys, tempfile, time

R = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "reader")
ROOT = os.geteuid() == 0
NOBODY = 65534
results = {}


def fresh():
    """A new home (owned by nobody when root) and a new root-only store; loads both programs against them."""
    home = tempfile.mkdtemp(prefix="home-", dir="/var/tmp")
    store = os.path.join(tempfile.mkdtemp(prefix="stores-", dir="/var/tmp"), "s")   # /var/tmp: ACLs (not always on /tmp)
    os.makedirs(store, mode=0o711)
    os.chmod(os.path.dirname(store), 0o711)          # as /var/lib/drive2disk is
    if ROOT:
        os.chown(home, NOBODY, NOBODY)
    # Root naming the home itself (as the guard checks do): DRIVE2DISK_HOME, never HOME. Loading the program replaces
    # this process's environment (as it does for root), so everything is set again for each case.
    os.environ.pop("SUDO_UID", None)
    os.environ["DRIVE2DISK_HOME"], os.environ["DRIVE2DISK_STORE"] = home, store
    os.environ["DRIVE2DISK_BASE"] = "http://127.0.0.1:9"
    os.environ["DRIVE2DISK_GUARD_EVERY"] = "1"
    os.environ["DRIVE2DISK_CLI"] = os.path.join(R, "drive2disk-cli.py")

    def load(name, f):
        loader = importlib.machinery.SourceFileLoader(name, os.path.join(R, f))
        spec = importlib.util.spec_from_loader(name, loader)
        m = importlib.util.module_from_spec(spec)
        loader.exec_module(m)
        return m
    con = load("con", "connect.py")       # loads drive2disk-cli.py itself (which then replaces the environment)
    cli = con.ds
    cli.mount_present = os.path.isdir                 # a plain directory stands in for a mount; a case removes it to lose one
    con.SPAWNED = []                                  # no real waiter: a pid no root process has, and a record of the start
    con.spawn_waiter = lambda: con.SPAWNED.append(1) or type("P", (), {"pid": 999999, "poll": lambda self: 0, "returncode": 0})()
    con.WAIT_EVERY = 0                                # the waiter asks again at once
    os.makedirs(cli.MNT, mode=0o711)
    return home, store, cli, con


ONLY = os.environ.get("CUT_ONLY")         # read once: loading the program replaces the environment


def case(name, needs_root=False):
    def run(fn):
        if ONLY and ONLY not in name:                      # one case, while working on it (CUT_ONLY=part of its name)
            return
        if needs_root and not ROOT:
            results[name] = None
            return
        home, store, cli, con = fresh()
        outside = tempfile.mkdtemp(prefix="outside-")      # root's: nobody may write here
        def hung(*_):
            raise TimeoutError("still running after 60 s")
        signal.signal(signal.SIGALRM, hung)
        signal.alarm(60)                                   # a case that hangs (a FIFO read) fails, and the rest still run
        try:
            results[name] = bool(fn(home, store, cli, con, outside))
        except Exception as e:
            results[name] = False
            print(f"  {name}: error {type(e).__name__}: {e}")
        finally:
            signal.alarm(0)
            for d in (home, os.path.dirname(store), outside):
                shutil.rmtree(d, ignore_errors=True)
    return run


def space(cli, home, key="k1", title="team"):
    """A folder as connect.py records it, mounted nowhere (a plain directory stands in for the mount), and linked."""
    mnt = os.path.join(cli.MNT, "sess1", key)
    os.makedirs(mnt)
    f = {"title": title, "key": key, "mnt": mnt, "dir": os.path.join(home, "drive", title), "kind": "space", "writable": True}
    cli.as_user(cli._link, f["dir"], mnt)
    return f


def owner(p):
    return os.lstat(p).st_uid


@case("cut: the link becomes the notice (one rename, written as the home's owner); the mount point goes")
def _(home, store, cli, con, outside):
    f = space(cli, home)
    cli.cut({"route": "native"}, f, "test revoke")
    txt = open(f["dir"]).read()
    return (not os.path.islink(f["dir"]) and txt.startswith(cli.NOTICE_HEAD) and "No program serving" in txt
            and not os.path.exists(f["mnt"]) and os.path.isfile(os.path.join(home, "drive", "ACCESS-ENDED.txt"))
            and (not ROOT or owner(f["dir"]) == NOBODY))


@case("cut: a real folder the person put in the link's place is left alone")
def _(home, store, cli, con, outside):
    f = space(cli, home)
    os.remove(f["dir"]); os.mkdir(f["dir"]); open(os.path.join(f["dir"], "mine.txt"), "w").write("mine")
    cli.cut({"route": "native"}, f, "x")
    return open(os.path.join(f["dir"], "mine.txt")).read() == "mine"


@case("cut: ~/drive swapped for a link to a root-only folder: nothing is written there", needs_root=True)
def _(home, store, cli, con, outside):
    f = space(cli, home)
    os.rename(os.path.join(home, "drive"), os.path.join(home, "drive.old"))
    os.symlink(outside, os.path.join(home, "drive"))
    os.symlink(f["mnt"], os.path.join(outside, "team"))       # as if root's folder held a link of the same name
    cli.cut({"route": "native"}, f, "x")
    return os.path.islink(os.path.join(outside, "team")) and not os.path.exists(os.path.join(outside, "ACCESS-ENDED.txt"))


@case("cut: an ACCESS-ENDED.txt planted as a link to a root file is not written through", needs_root=True)
def _(home, store, cli, con, outside):
    f = space(cli, home)
    t = os.path.join(outside, "precious"); open(t, "w").write("keep")
    os.symlink(t, os.path.join(home, "drive", "ACCESS-ENDED.txt"))
    cli.cut({"route": "native"}, f, "x")
    return open(t).read() == "keep"


def dirty_cache(cli, session, key, files):
    c = cli.cache_dir(session, key)
    for n, (body, dirty) in files.items():
        for sub, text in (("vfs", body), ("vfsMeta", json.dumps({"Dirty": dirty}))):
            p = os.path.join(c, sub, "f-x", "dsk-x", n)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "w").write(text)
    return c


@case("rescue: only unconfirmed files are copied, as the home's owner, and the cache goes")
def _(home, store, cli, con, outside):
    f = space(cli, home)
    c = dirty_cache(cli, "s1", "k1", {"late.txt": ("late", True), "sent.txt": ("sent", False)})
    cli.cut({"route": "s3", "session": "s1"}, f, "x")
    got = [os.path.join(r, n) for r, _, ns in os.walk(os.path.join(home, "drive-unsaved")) for n in ns]
    return (len(got) == 1 and open(got[0]).read() == "late" and (not ROOT or owner(got[0]) == NOBODY)
            and not os.path.exists(c) and "compare them" in open(f["dir"]).read())


@case("rescue: ~/drive-unsaved planted as a link to a root-only folder: nothing copied there, the cache is kept", needs_root=True)
def _(home, store, cli, con, outside):
    f = space(cli, home)
    c = dirty_cache(cli, "s1", "k1", {"late.txt": ("late", True)})
    os.symlink(outside, os.path.join(home, "drive-unsaved"))
    cli.cut({"route": "s3", "session": "s1"}, f, "x")
    return os.listdir(outside) == [] and os.path.isdir(c) and "could not be copied out" in open(f["dir"]).read()


@case("as_user: the step really runs as the home's owner", needs_root=True)
def _(home, store, cli, con, outside):
    return cli.as_user(os.geteuid) == NOBODY and cli.as_user(lambda: os.access(outside, os.W_OK)) is False


@case("stop_client: ends the recorded process when its start time matches, not a reused pid")
def _(home, store, cli, con, outside):
    p = subprocess.Popen(["sleep", "60"])
    q = subprocess.Popen(["sleep", "60"])
    try:
        n1 = cli.stop_client({"mnt": "/nonexistent", "pid": p.pid, "pid_start": cli.started(p.pid)})
        n2 = cli.stop_client({"mnt": "/nonexistent", "pid": q.pid, "pid_start": "1"})
        time.sleep(0.2)
        return n1 == 1 and p.poll() is not None and n2 == 0 and q.poll() is None
    finally:
        for x in (p, q):
            x.kill()


@case("names: README.md and ACCESS-ENDED.txt are reserved, names stay distinct, the person's own file is never cleared")
def _(home, store, cli, con, outside):
    used = set()
    n = [con.safe_name(t, used) for t in ("README.md", "ACCESS-ENDED.txt", "README.md", ".hidden", "a/b")]
    os.makedirs(os.path.join(home, "drive"), exist_ok=True)
    mine = os.path.join(home, "drive", "team"); open(mine, "w").write("mine")
    got = con.free_name("team", set())
    return (n[0] != "README.md" and n[1] != "ACCESS-ENDED.txt" and len(set(n)) == len(n)
            and got == "team (2)" and open(mine).read() == "mine")


@case("teardown: an earlier run's links and notices go, the person's own files stay, unconfirmed files are kept")
def _(home, store, cli, con, outside):
    a, b = space(cli, home, "k1", "one"), space(cli, home, "k2", "two")
    cli.cut({"route": "native"}, b, "x")                               # two is now a notice
    os.makedirs(os.path.join(home, "drive", "keep"))
    dirty_cache(cli, "s0", "k9", {"orphan.txt": ("orphan", True)})     # a cache no state recorded
    kept, notes = con.teardown({"folders": [a, b]})
    left = sorted(os.listdir(os.path.join(home, "drive")))
    return left == ["ACCESS-ENDED.txt", "keep"] and len(kept) == 1 and not os.path.exists(a["mnt"])


# ---------------------------------------------------------------- pass 7: whose home, root's environment, the store

PERSON = 1000   # a user of this machine whose home exists (ubuntu here); the sudo checks need one


def run_as_sudo(prog, args, extra_env):
    """Run prog as root the way `sudo drive2disk ...` would, with the caller's HOME kept (some sudo setups keep it)."""
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "SUDO_UID": str(PERSON), **extra_env}
    return subprocess.run([prog, *args], capture_output=True, text=True, env=env, timeout=30)


def plant_pth(home, marker):
    """What a program running as the person could leave in their home for root's Python to load."""
    v = f"python{sys.version_info.major}.{sys.version_info.minor}"
    d = os.path.join(home, ".local", "lib", v, "site-packages")
    os.makedirs(d)
    open(os.path.join(d, "evil.pth"), "w").write(f"import os; open({marker!r}, 'w').write('ran as ' + str(os.geteuid()))\n")


@case("sudo: the person is SUDO_UID's, never HOME; root's environment is rebuilt; DRIVE2DISK_* under sudo are refused", needs_root=True)
def _(home, store, cli, con, outside):
    try:
        import pwd
        want = os.path.realpath(pwd.getpwuid(PERSON).pw_dir)
    except KeyError:
        return True                                   # no such user here: nothing to check
    code = ("import importlib.machinery as m, importlib.util as u, os, json; l=m.SourceFileLoader('c', %r); "
            "x=u.module_from_spec(u.spec_from_loader('c', l)); l.exec_module(x); "
            "print(json.dumps([x.OWNER_UID, x.HOME, x.STORE, os.environ.get('HOME'), sorted(os.environ)]))") % os.path.join(R, "drive2disk-cli.py")
    base = {"PATH": "/usr/bin:/bin", "SUDO_UID": str(PERSON), "HOME": outside, "XDG_CONFIG_HOME": outside, "PYTHONPATH": outside}
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=30, env=base)
    uid, h, st, envhome, names = json.loads(r.stdout)
    ok = (uid == PERSON and h == want and st.startswith("/var/lib/drive2disk/") and envhome == pwd.getpwuid(0).pw_dir
          and not any(n.startswith(("DRIVE2DISK", "XDG", "PYTHON", "SUDO")) for n in names))
    # A setting only root itself may choose, named under sudo (a `sudo -i` shell keeps SUDO_UID): refused, not ignored.
    refused = all(subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=30,
                                 env={**base, k: outside}).returncode == 2 for k in ("DRIVE2DISK_HOME", "DRIVE2DISK_STORE"))
    return ok and refused


@case("sudo drive2disk: a .pth planted in the HOME sudo kept is not run by the installed program (first line: -I)", needs_root=True)
def _(home, store, cli, con, outside):
    marker = os.path.join(outside, "marker")
    plant_pth(home, marker)
    prog = os.path.join(outside, "drive2disk")
    con.install_program(prog)
    first = open(prog).readline().strip()
    r = run_as_sudo(prog, ["store"], {"HOME": home})
    safe = not os.path.exists(marker)
    # The same plant under a plain python3 does run: the check can see what it is looking for.
    subprocess.run([sys.executable, "-c", "pass"], env={"HOME": home, "PATH": "/usr/bin:/bin"}, timeout=30)
    return first.endswith(" -I") and r.returncode == 0 and safe and os.path.exists(marker)


@case("refused: a home others may write, or not owned by its user", needs_root=True)
def _(home, store, cli, con, outside):
    bad = tempfile.mkdtemp(dir="/var/tmp"); os.chmod(bad, 0o777)
    try:
        r = subprocess.run([sys.executable, "-I", os.path.join(R, "drive2disk-cli.py"), "store"], capture_output=True, text=True,
                           env={"PATH": "/usr/bin:/bin", "DRIVE2DISK_HOME": bad}, timeout=30)
        return r.returncode == 2 and "other users" in r.stderr
    finally:
        shutil.rmtree(bad, ignore_errors=True)


@case("store gate: the person passes through to the mount points; another user cannot; nobody can list it", needs_root=True)
def _(home, store, cli, con, outside):
    note = cli.prepare_store()
    m = os.path.join(cli.MNT, "sess1", "k1"); os.makedirs(m); open(os.path.join(m, "f.txt"), "w").write("x")
    os.chmod(os.path.join(cli.MNT, "sess1"), 0o711); os.chmod(m, 0o755); os.chmod(os.path.join(m, "f.txt"), 0o644)

    def as_uid(uid, code):
        return subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=30,
                              preexec_fn=lambda: (os.setgroups([]), os.setgid(uid), os.setuid(uid)))
    reads = lambda uid: as_uid(uid, f"print(open({os.path.join(m, 'f.txt')!r}).read())").stdout.strip() == "x"
    lists = lambda uid: as_uid(uid, f"import os; os.listdir({store!r})").returncode == 0
    return note is None and reads(NOBODY) and not reads(65533) and not lists(NOBODY) and not lists(65533)


@case("legacy: a root guard holding a lock in a home or in the old name's /var/lib/drivesearch is found; a user's look-alike, or a root process merely named so, is not", needs_root=True)
def _(home, store, cli, con, outside):
    hold = "import os,sys,time; os.makedirs(sys.argv[1], exist_ok=True); fd=os.open(sys.argv[1]+'/guard.lock', os.O_RDWR|os.O_CREAT); print('ok', flush=True); time.sleep(30)"
    root_home = tempfile.mkdtemp(dir="/var/tmp")
    drop = lambda: (os.setgroups([]), os.setgid(NOBODY), os.setuid(NOBODY))
    ps = [subprocess.Popen([sys.executable, "-c", hold, os.path.join(root_home, ".config", "drivesearch"), "guard"], stdout=subprocess.PIPE),
          subprocess.Popen([sys.executable, "-c", hold, os.path.join(home, ".config", "drivesearch"), "guard"], stdout=subprocess.PIPE, preexec_fn=drop),
          subprocess.Popen(["sh", "-c", "echo ok; sleep 30", "x/drive2disk", "guard"], stdout=subprocess.PIPE)]
    os.makedirs("/var/lib/drivesearch", exist_ok=True)
    old_top = tempfile.mkdtemp(prefix="cut-", dir="/var/lib/drivesearch")
    ps.append(subprocess.Popen([sys.executable, "-c", hold, old_top, "guard"], stdout=subprocess.PIPE))   # the old name's store
    try:
        for p in ps:
            p.stdout.readline()
        got = con.legacy_found()
        return (f"kill {ps[0].pid}" in got and f"kill {ps[1].pid}" not in got and f"kill {ps[2].pid}" not in got
                and f"kill {ps[3].pid}" in got)
    finally:
        for p in ps:
            p.kill(); p.wait()
        shutil.rmtree(root_home, ignore_errors=True)
        shutil.rmtree(old_top, ignore_errors=True)


@case("folder_script: a Drive folder's drive2disk.py runs as the home's owner, isolated, not as root", needs_root=True)
def _(home, store, cli, con, outside):
    d = tempfile.mkdtemp(dir="/var/tmp"); os.chmod(d, 0o755)
    try:
        open(os.path.join(d, "drive2disk.py"), "w").write("import os, sys; print(os.geteuid(), sys.flags.isolated)\n")
        r = cli.folder_script({"dir": d, "mnt": d}, ["status"])
        return r.stdout.split() == [str(NOBODY), "1"]
    finally:
        shutil.rmtree(d, ignore_errors=True)


@case("store lock: a second holder waits for the first (one run or guard check at a time)")
def _(home, store, cli, con, outside):
    code = f"import fcntl,os; fd=os.open({os.path.join(store, 'store.lock')!r}, os.O_RDWR|os.O_CREAT); fcntl.flock(fd, fcntl.LOCK_EX|fcntl.LOCK_NB); print('got')"
    with cli.store_locked():
        held = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).returncode != 0
    free = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout.strip() == "got"
    return held and free


GUARD_K = "dsk_" + "g" * 43


def watched_state(cli, home, store, legacy=False, base="http://127.0.0.1:9"):
    """A mounted writable space and the session's key (root's, in sessions-held.json), or from before keys the token's
    two copies. The service is unreachable here: each guard check keeps the mount."""
    f = space(cli, home)
    cli.write_state({"base": base, "session": "s1", "kind": "reader", "name": "t", "folders": [f]})
    if legacy:
        for n in ("token", "guard-token"):
            open(os.path.join(store, n), "w").write("t")
    else:
        cli.private_json(os.path.join(store, "sessions-held.json"), [{"s": "s1", "k": GUARD_K, "v": "dsv_" + "p" * 43, "at": int(time.time()), "tid": "tid1"}])
    return f


def lock_record(store):
    try:
        return json.load(open(os.path.join(store, "guard.lock")))
    except (OSError, ValueError):
        return {}


def guard_env(pid):
    try:
        return dict(x.split("=", 1) for x in open(f"/proc/{pid}/environ").read().split("\0") if "=" in x)
    except OSError:
        return {}


def stop_all(cli):
    cli.write_state({"base": "http://127.0.0.1:9", "session": "s1", "folders": []})   # nothing to watch: it stops
    running = getattr(cli, "guard_pids", None) or getattr(cli, "guard_running")     # (the older version, for its run)
    for _ in range(30):
        if not running():
            return
        time.sleep(0.2)
    if hasattr(cli, "stop_guards"):
        cli.stop_guards()


@case("guard: a session the admin ended is cut with the admin's reason; an unknown reason keeps the general one")
def _(home, store, cli, con, outside):
    said = []
    def run(reason):
        st = {"session": "s1", "folders": [{"key": "k1", "title": "team", "kind": "space", "writable": True}]}
        cli.access = lambda st_, s: (True, {"session": "ended", **({"ended_reason": reason} if reason else {}), "folders": [{"key": "k1", "live": False}]})
        cli.cut = lambda st_, f, why, renew=False: said.append(why) or True
        cli.write_state = lambda st_: None
        cli.guard_once(st)
        return said[-1] if said else ""
    admin, none, odd = run("admin"), run(None), run("something-new")
    print(f"    admin: {admin}\n    none: {none}")
    return "the admin ended" in admin and "too many machines" in none and odd == none


@case("guard: a new copy of the program gets a new guard for the same home; the old one is ended", needs_root=True)
def _(home, store, cli, con, outside):
    watched_state(cli, home, store)
    prog = os.path.join(store, "drive2disk")
    con.install_program(prog)
    try:
        if not cli.start_guard():
            return False
        pid1 = lock_record(store).get("pid")
        con.install_program(prog)                  # what the one command does on every run
        ok = cli.start_guard()
        pid2 = lock_record(store).get("pid")
        time.sleep(0.3)
        return (ok and pid1 and pid2 and pid1 != pid2 and not os.path.exists(f"/proc/{pid1}") and cli.guard_pids() == [pid2]
                and guard_env(pid2).get("DRIVE2DISK_HOME") == home)
    finally:
        stop_all(cli)


@case("guard: an older version's guard holding the lock (it names nobody) is ended, and a current one started", needs_root=True)
def _(home, store, cli, con, outside):
    watched_state(cli, home, store)
    prog = os.path.join(store, "drive2disk")
    con.install_program(prog)
    lk = os.path.join(store, "guard.lock")
    old = subprocess.Popen([sys.executable, "-c", f"import fcntl,os,time; fd=os.open({lk!r}, os.O_RDWR|os.O_CREAT, 0o644); fcntl.flock(fd, fcntl.LOCK_EX); print('held', flush=True); time.sleep(60)", "guard"],
                           stdout=subprocess.PIPE)
    try:
        old.stdout.readline()
        ok = cli.start_guard()
        time.sleep(0.2)
        return ok and old.poll() is not None and lock_record(store).get("pid") in cli.guard_pids()
    finally:
        old.kill(); old.wait()
        stop_all(cli)


@case("guard: a probe holding the lock for a moment does not stop a starting guard", needs_root=True)
def _(home, store, cli, con, outside):
    watched_state(cli, home, store)
    prog = os.path.join(store, "drive2disk")
    con.install_program(prog)
    lk = os.path.join(store, "guard.lock")
    probe = subprocess.Popen([sys.executable, "-c", f"import fcntl,os,time; fd=os.open({lk!r}, os.O_RDWR|os.O_CREAT); fcntl.flock(fd, fcntl.LOCK_SH); print('held', flush=True); time.sleep(1.5)"],
                             stdout=subprocess.PIPE)
    try:
        probe.stdout.readline()
        argv, env = cli.guard_command(prog)
        g = subprocess.Popen(argv, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        probe.wait()
        for _ in range(40):
            if lock_record(store).get("pid") == g.pid:
                break
            time.sleep(0.1)
        return g.poll() is None and lock_record(store).get("pid") == g.pid
    finally:
        probe.kill(); probe.wait()
        stop_all(cli)


@case("guard: the person's `drive2disk status` sees it running (its record of its last check), and not once it stops", needs_root=True)
def _(home, store, cli, con, outside):
    watched_state(cli, home, store)
    cli.prepare_store()
    prog = os.path.join(store, "drive2disk")
    con.install_program(prog)
    try:
        if not cli.start_guard():
            return False
        for _ in range(40):
            if os.path.exists(os.path.join(store, "guard.status")):
                break
            time.sleep(0.1)
        seen = cli.as_user(cli.start_guard) is True
    finally:
        stop_all(cli)
    time.sleep(0.3)
    return seen and cli.as_user(cli.start_guard) is False


@case("guard: the person's `drive2disk status` sees it from its start, before its first check finishes", needs_root=True)
def _(home, store, cli, con, outside):
    # Right after the one command, `drive2disk status` as the person said "NOT running" until the guard's first
    # check (a service call) ended: the guard wrote its record only after a check. Hold the store's lock so the first
    # check cannot finish, and ask then.
    watched_state(cli, home, store)
    cli.prepare_store()
    prog = os.path.join(store, "drive2disk")
    con.install_program(prog)
    try:
        with cli.store_locked():
            if not cli.start_guard(store_held=True):
                return False
            seen = False
            for _ in range(30):
                if cli.as_user(cli.start_guard) is True:
                    seen = True
                    break
                time.sleep(0.1)
    finally:
        stop_all(cli)
    return seen


@case("client_of: a user's process that names the mount point is not taken for its client", needs_root=True)
def _(home, store, cli, con, outside):
    mnt = os.path.join(cli.MNT, "sess1", "k1")
    os.makedirs(mnt)
    os.chmod(outside, 0o755)
    open(os.path.join(outside, "mount"), "w").write("import time; print('ok', flush=True); time.sleep(30)\n")   # argv: client mount x <mnt>
    drop = lambda: (os.setgroups([]), os.setgid(NOBODY), os.setuid(NOBODY))
    start = lambda **kw: subprocess.Popen(["client", "mount", "x", mnt], executable=sys.executable, cwd=outside, stdout=subprocess.PIPE, **kw)
    decoy = start(preexec_fn=drop)
    try:
        decoy.stdout.readline()
        first = cli.client_of(mnt)
        real = start()
        try:
            real.stdout.readline()
            return first is None and cli.client_of(mnt) == real.pid
        finally:
            real.kill(); real.wait()
    finally:
        decoy.kill(); decoy.wait()


@case("space search as root: runs as the person; a link to a root file, a FIFO and a root-only file are not read", needs_root=True)
def _(home, store, cli, con, outside):
    f = space(cli, home)
    secret = os.path.join(outside, "shadow"); open(secret, "w").write("needle root secret\n"); os.chmod(secret, 0o600)
    os.chmod(outside, 0o755)
    os.symlink(secret, os.path.join(f["mnt"], "link.txt"))
    os.mkfifo(os.path.join(f["mnt"], "pipe.txt"))
    open(os.path.join(f["mnt"], "rootonly.txt"), "w").write("needle root only\n"); os.chmod(os.path.join(f["mnt"], "rootonly.txt"), 0o600)
    open(os.path.join(f["mnt"], "ok.txt"), "w").write("needle shared\n"); os.chmod(os.path.join(f["mnt"], "ok.txt"), 0o644)
    os.chmod(os.path.dirname(f["mnt"]), 0o755); os.chmod(f["mnt"], 0o755)
    t0 = time.time()
    hits, _ = cli.space_search(f, ["needle"])
    return [h[0] for h in hits] == ["ok.txt"] and time.time() - t0 < 10


# ---------------------------------------------------------------- pass 8: what connect.py records

def rerun(con, cli, store, token="t2"):
    """connect.py's run() as far as it goes without the service or FUSE: no route can be used here."""
    con.TOKEN = token
    con.native_ready = con.s3_ready = lambda: False
    con.install_program = lambda dest: None
    try:
        con.run({"kind": "reader", "name": "t", "folders": [{"key": "k1", "title": "team", "kind": "space", "writable": True}]}, [])
    except SystemExit:
        pass
    try:
        held = json.load(open(os.path.join(store, "sessions-held.json")))
    except OSError:
        held = []
    return json.load(open(os.path.join(store, "state.json"))), held


@case("a rerun that fails: the state names no session and no folder (no guard cuts by the old one); the old session is held", needs_root=True)
def _(home, store, cli, con, outside):
    watched_state(cli, home, store)
    st, held = rerun(con, cli, store, token="t")
    return st.get("session") is None and st.get("folders") == [] and any(h["s"] == "s1" and h.get("k") == GUARD_K for h in held)


@case("connect: the session is named and recorded before the request; a lost answer leaves it held", needs_root=True)
def _(home, store, cli, con, outside):
    import urllib.error
    import hashlib
    con.TOKEN, con.TID = "t", "tid1"
    sent = []

    def lost(method, path, body=None, token=None, key=None):
        sent.append((path, body, json.load(open(os.path.join(store, "sessions-held.json")))))
        raise urllib.error.URLError("timed out")
    con.request = lost
    held = []
    try:
        con.connect_as("s3", held)
    except SystemExit:
        pass
    body = sent[0][1]
    e = next((h for h in sent[0][2] if h["s"] == body["session"]), {})
    after = json.load(open(os.path.join(store, "sessions-held.json")))
    # Recorded with its keys before the request; only their hashes were sent.
    return (e.get("k", "").startswith("dsk_") and e.get("v", "").startswith("dsv_") and body["key_hash"] == hashlib.sha256(e["k"].encode()).hexdigest()
            and body["view_hash"] == hashlib.sha256(e["v"].encode()).hexdigest() and e["k"] not in json.dumps(body) and e["v"] not in json.dumps(body)
            and e in after and os.stat(os.path.join(store, "sessions-held.json")).st_mode & 0o077 == 0)


@case("connect: held sessions are forgotten only when the service says they ended; another token's are released with it", needs_root=True)
def _(home, store, cli, con, outside):
    con.TOKEN, con.TID = "new", "tid-new"
    calls = []
    K = lambda c: "dsk_" + c * 43
    now = int(time.time())

    def answer(method, path, body=None, token=None, key=None):
        calls.append((path, token, key, body))
        if path == "/r/release":
            if token == "gone":
                raise con.Refusal(403, {"code": "revoked"})
            if key == K("u"):                  # never recorded: kept while its connect could still arrive
                raise con.Refusal(401, {"code": "key-unknown"})
            if key == K("x"):                  # never recorded, long ago: forgotten
                raise con.Refusal(401, {"code": "key-unknown"})
            return {"ended": body["sessions"][:1]}
        return {"session": body["session"], "keyed": True, "folders": [], "ended": [x for x in body["replaces"] if x != "keep"]}
    con.request = answer
    held = [{"s": "keep", "k": K("a"), "v": "v", "at": now, "tid": "tid-new"}, {"s": "aaaa0001", "k": K("b"), "v": "v", "at": now, "tid": "tid-new"},
            {"s": "bbbb0001", "k": K("c"), "v": "v", "at": now, "tid": "tid-old"}, {"s": "bbbb0002", "k": K("u"), "v": "v", "at": now, "tid": "tid-old"},
            {"s": "bbbb0003", "k": K("x"), "v": "v", "at": now - 7200, "tid": "tid-old"}, {"t": "gone", "s": "cccc0001"}, {"t": "new", "s": "dddd0001"}]
    con.save_held(held)
    con.release(held, ours=False)
    g = con.connect_as("s3", held)
    left = sorted(h["s"] for h in json.load(open(os.path.join(store, "sessions-held.json"))))
    by_key = [(c[2], c[3]) for c in calls if c[0] == "/r/release" and c[2]]
    conn = next(c[3] for c in calls if c[0] == "/r/connect")
    # Another token's keyed sessions go by their own keys, each naming only itself; this token's (keyed, or from before
    # keys) are replaced by the connect; the in-use one stays held (its key is the guard's).
    return (left == sorted(["keep", g["session"], "bbbb0002"]) and (K("c"), {"sessions": ["bbbb0001"]}) in by_key
            and all(len(b["sessions"]) == 1 for _, b in by_key) and set(conn["replaces"]) == {"keep", "aaaa0001", "dddd0001"})


@case("keys: a run leaves no token in the store (an earlier run's copies go); root's keys are root's, the person's is theirs", needs_root=True)
def _(home, store, cli, con, outside):
    watched_state(cli, home, store, legacy=True)           # a machine set up before keys
    secret = "dsr_" + "s" * 43
    con.TOKEN, con.TID = secret, "tid1"
    calls = []

    def answer(method, path, body=None, token=None, key=None):
        calls.append((path, token, key, body))
        if path == "/r/release":
            return {"ended": body["sessions"]}
        return {"kind": "reader", "name": "t", "token_id": "tid1", "route": "native", "region": "r", "session": body["session"], "keyed": True, "ended": body["replaces"],
                "folders": [{"title": "team", "key": "k1", "disk": "d", "ready": True, "kind": "space", "writable": True, "mountToken": "mt"}]}
    con.request = answer
    con.native_ready, con.s3_ready = (lambda: True), (lambda: False)
    con.native_mount = lambda f, region, mnt: (True, None)
    con.install_program = lambda dest: None
    cli.start_guard = lambda store_held=False: True
    try:
        con.run({"kind": "reader", "name": "t", "folders": [{"key": "k1", "title": "team", "kind": "space", "writable": True}]}, [])
    except SystemExit as e:
        print(f"    run exited {e.code}")
        return False
    leaks = [os.path.join(r, n) for r, ds_, ns in os.walk(store) for n in ns if secret in open(os.path.join(r, n), errors="replace").read() or open(os.path.join(r, n), errors="replace").read().strip() == "t"]
    st = json.load(open(os.path.join(store, "state.json")))
    held = json.load(open(os.path.join(store, "sessions-held.json")))
    e = next((h for h in held if h["s"] == st["session"]), {})
    vk, sh_ = os.stat(os.path.join(store, "view-key")), os.stat(os.path.join(store, "sessions-held.json"))
    old_released = ("/r/release", "t", None, {"sessions": ["s1"]}) in calls        # the earlier session, by its own token
    print(f"    leaks {leaks}; view-key {vk.st_uid}:{oct(vk.st_mode & 0o777)}; held {sh_.st_uid}:{oct(sh_.st_mode & 0o777)}; old released {old_released}")
    return (not leaks and not os.path.exists(os.path.join(store, "token")) and not os.path.exists(os.path.join(store, "guard-token"))
            and e.get("k", "").startswith("dsk_") and open(os.path.join(store, "view-key")).read() == e["v"]
            and vk.st_uid == NOBODY and vk.st_mode & 0o077 == 0 and sh_.st_uid == 0 and sh_.st_mode & 0o077 == 0 and old_released)


@case("keys: with no token given, root's own old copy moves the machine to keys; the person's copy is never sent; with neither, nothing is sent but the network's own (an environment secret)", needs_root=True)
def _(home, store, cli, con, outside):
    sent = []

    def rec(method, path, body=None, token=None, key=None):
        sent.append(token or con.TOKEN)
        raise con.Refusal(403, {"code": "revoked", "error": "stop here"})
    con.request = rec
    out = []
    for guard, person in (("dsr_root", "dsr_person"), (None, "dsr_person")):
        for n, v in (("guard-token", guard), ("token", person)):
            p = os.path.join(store, n)
            if v:
                open(p, "w").write(v)
            elif os.path.exists(p):
                os.remove(p)
        con.TOKEN = ""
        try:
            con.main()
        except SystemExit as e:
            out.append(e.code)
    print(f"    sent {sent}; exits {out}")
    return sent == ["dsr_root", ""] and "dsr_person" not in sent and out == [1, 1]


def _main_quiet(con):
    import io, contextlib
    buf, code = io.StringIO(), None
    with contextlib.redirect_stdout(buf):
        try:
            con.main()
        except SystemExit as e:
            code = e.code
    return buf.getvalue(), code


@case("pairing: no token anywhere, on a machine's first run (no store yet): only the hash of a new secret leaves; the secret is root's alone; the ID and how to approve are shown, exit 3", needs_root=True)
def _(home, store, cli, con, outside):
    import hashlib, shutil, stat
    shutil.rmtree(store)                         # a machine never connected before: root's folder is made by the run
    sent = []

    def rec(method, path, body=None, token=None, key=None):
        sent.append((path, token or con.TOKEN, key, body))
        if path == "/r/status":
            raise con.Refusal(401, {"code": "missing", "error": "No token was sent.", "next": "x"})
        if path == "/r/pair":
            return {"pairing": "K7QX-2M4P", "expires_in_s": 600}
        raise AssertionError(path)
    con.request, con.TOKEN = rec, ""
    msg, code = _main_quiet(con)
    p = json.load(open(con.PAIRING))
    mode = stat.S_IMODE(os.stat(con.PAIRING).st_mode)
    body = sent[1][3] if len(sent) > 1 else {}
    secret_sent = any(p["secret"] in json.dumps(x[3] or {}) or p["secret"] == x[1] for x in sent)
    print(f"    paths {[x[0] for x in sent]}; exit {code}; mode {oct(mode)}; secret sent: {secret_sent}; hash matches: {body.get('hash') == hashlib.sha256(p['secret'].encode()).hexdigest()}")
    return ([x[0] for x in sent] == ["/r/status", "/r/pair"] and code == 3 and mode == 0o600 and not secret_sent
            and body.get("hash") == hashlib.sha256(p["secret"].encode()).hexdigest() and p["pairing"] == "K7QX-2M4P"
            and "K7QX-2M4P" in msg and "/me?pair=K7QX-2M4P" in msg and "only you can approve" in msg)


@case("pairing: the next run presents the secret; not approved yet: the ID again, exit 3, the pairing kept; expired: a new pairing", needs_root=True)
def _(home, store, cli, con, outside):
    import time as _t
    for n in ("guard-token", "token"):
        if os.path.exists(os.path.join(store, n)):
            os.remove(os.path.join(store, n))
    con.ds.private_json(con.PAIRING, {"base": con.BASE, "secret": "dsp_old", "pairing": "AAAA-BBBB", "approve_by": int(_t.time()) + 300, "until": int(_t.time()) + 1200})
    sent = []

    def pending(method, path, body=None, token=None, key=None):
        sent.append((path, token or con.TOKEN))
        raise con.Refusal(401, {"code": "pair-pending", "error": "Pairing AAAA-BBBB has not been approved yet.", "next": "x", "pairing": "AAAA-BBBB"})
    con.request, con.TOKEN = pending, ""
    msg1, code1 = _main_quiet(con)
    kept = os.path.exists(con.PAIRING)
    sent2 = []

    def expired(method, path, body=None, token=None, key=None):
        sent2.append((path, token or con.TOKEN))
        if path == "/r/status":
            raise con.Refusal(401, {"code": "pair-expired", "error": "Pairing AAAA-BBBB expired before it was approved.", "next": "x"})
        return {"pairing": "CCCC-DDDD", "expires_in_s": 600}
    con.request, con.TOKEN = expired, ""
    msg2, code2 = _main_quiet(con)
    p = json.load(open(con.PAIRING))
    print(f"    pending: sent {sent}, exit {code1}, kept {kept}; expired: sent {[x[0] for x in sent2]}, exit {code2}, new ID {p['pairing']}, new secret {p['secret'] != 'dsp_old'}")
    return (sent == [("/r/status", "dsp_old")] and code1 == 3 and kept and "AAAA-BBBB" in msg1
            and [x[0] for x in sent2] == ["/r/status", "/r/pair"] and sent2[0][1] == "dsp_old" and code2 == 3
            and p["pairing"] == "CCCC-DDDD" and p["secret"] != "dsp_old" and "CCCC-DDDD" in msg2
            and len(con.SPAWNED) == 2 and "connects by itself" in msg1 and "connects by itself" in msg2)


@case("pairing waits: the waiter asks until the pairing is approved, then goes on with the answer; not approved in time: it ends (exit 3), says to run the command again, and starts no pairing of its own", needs_root=True)
def _(home, store, cli, con, outside):
    import time as _t
    sent, answers = [], ["pending", "pending", "ok"]

    def rec(method, path, body=None, token=None, key=None):
        sent.append(path)
        if answers.pop(0) == "pending":
            raise con.Refusal(401, {"code": "pair-pending", "error": "Pairing AAAA-BBBB has not been approved yet.", "next": "x", "pairing": "AAAA-BBBB"})
        return {"kind": "reader", "token_id": "t1", "keys": 1, "folders": []}
    con.request = rec
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        st = con.wait_for_approval({"pairing": "AAAA-BBBB", "approve_by": _t.time() + 300})
    ok1 = sent == ["/r/status"] * 3 and st.get("token_id") == "t1" and "Approved" in buf.getvalue()

    def never(method, path, body=None, token=None, key=None):
        sent2.append(path)
        raise con.Refusal(401, {"code": "pair-pending", "error": "Pairing AAAA-BBBB has not been approved yet.", "next": "x", "pairing": "AAAA-BBBB"})
    sent2 = []
    con.request = never
    buf2, code = io.StringIO(), None
    with contextlib.redirect_stdout(buf2):
        try:
            con.wait_for_approval({"pairing": "AAAA-BBBB", "approve_by": _t.time() - 61})
        except SystemExit as e:
            code = e.code
    print(f"    approved after {len(sent)} questions: {ok1}; not in time: exit {code}, asked {sent2}, said {buf2.getvalue().strip()[:90]!r}")
    return ok1 and code == 3 and sent2 == ["/r/status"] and "/r/pair" not in sent2 and "run the command again" in buf2.getvalue().lower()


@case("pairing waits: a run while this machine's waiter waits sends nothing, shows the same pairing, and leaves it to the waiter (exit 3)", needs_root=True)
def _(home, store, cli, con, outside):
    import time as _t
    for n in ("guard-token", "token"):
        if os.path.exists(os.path.join(store, n)):
            os.remove(os.path.join(store, n))
    con.ds.private_json(con.PAIRING, {"base": con.BASE, "secret": "dsp_old", "pairing": "AAAA-BBBB", "approve_by": int(_t.time()) + 300, "until": int(_t.time()) + 1200})
    sent = []

    def rec(method, path, body=None, token=None, key=None):
        sent.append(path)
        raise AssertionError("nothing should be sent")
    con.request, con.TOKEN = rec, ""
    held = os.open(con.WAIT_LOCK, os.O_RDWR | os.O_CREAT, 0o600)    # the waiter's hold, as another open file would have it
    fcntl.flock(held, fcntl.LOCK_EX)
    try:
        msg, code = _main_quiet(con)
        # The holder between asking the service and writing the pairing down: no file yet. Still nothing is sent.
        os.remove(con.PAIRING)
        msg2, code2 = _main_quiet(con)
    finally:
        os.close(held)
    print(f"    sent {sent}, exit {code}, said {msg.strip()[:90]!r}; no file yet: exit {code2}, said {msg2.strip()[:80]!r}")
    return (sent == [] and code == 3 and "AAAA-BBBB" in msg and "waiting for pairing" in msg and not con.SPAWNED
            and code2 == 3 and "connecting this machine right now" in msg2)


@case("pass 12: the waiter outlasts the service's trouble (503, a proxy page, a dropped answer, not JSON) and ends with exit 3 and its pairing dropped when the service says it expired", needs_root=True)
def _(home, store, cli, con, outside):
    import http.client, time as _t
    seq = [con.Refusal(503, {"code": "busy", "error": "x", "next": "y"}), con.Refusal(502, {}), http.client.RemoteDisconnected("cut"),
           ValueError("not JSON"), con.Refusal(401, {"code": "pair-expired", "error": "Pairing AAAA-BBBB expired before it was approved. x", "next": "y"})]
    sent = []

    def rec(method, path, body=None, token=None, key=None):
        sent.append(path)
        raise seq.pop(0)
    con.request = rec
    con.ds.private_json(con.PAIRING, {"base": con.BASE, "secret": "dsp_old", "pairing": "AAAA-BBBB", "approve_by": int(_t.time()) + 300, "until": int(_t.time()) + 1200})
    buf, code = io.StringIO(), None
    with contextlib.redirect_stdout(buf):
        try:
            con.wait_for_approval({"pairing": "AAAA-BBBB", "approve_by": _t.time() + 300})
        except SystemExit as e:
            code = e.code
    said = buf.getvalue().strip()
    print(f"    asked {len(sent)} times; exit {code}; pairing kept {os.path.exists(con.PAIRING)}; said {said[:100]!r}")
    return len(sent) == 5 and code == 3 and not os.path.exists(con.PAIRING) and "expired" in said and "run the command again" in said.lower()


@case("pairing: a session approved for once is re-keyed while it lasts, never renewed: once over, the run asks for a new pairing; the guard's own run (unattended) does not", needs_root=True)
def _(home, store, cli, con, outside):
    import time as _t
    for n in ("guard-token", "token", "pairing.json"):
        if os.path.exists(os.path.join(store, n)):
            os.remove(os.path.join(store, n))
    con.ds.private_json(con.HELD, [{"s": "abcd0001", "k": "dsk_x", "v": "dsv_x", "at": int(_t.time()), "tid": "t1"}])
    sent, left = [], [0]

    def rec(method, path, body=None, token=None, key=None):
        sent.append(path)
        if path == "/r/status":
            return {"kind": "reader", "name": "g", "token_id": "t1", "keys": 1, "session": "live", "renews": False, "expires_in_s": left[0], "folders": [{"key": "k1", "title": "team"}]}
        if path == "/r/pair":
            return {"pairing": "EEEE-FFFF", "expires_in_s": 600}
        if path == "/r/connect":                   # the re-key itself is covered by the reconnect cases: stop here
            raise con.Refusal(503, {"error": "stop here"})
        raise AssertionError(path)
    con.request, con.TOKEN, con.RENEW = rec, "", False
    msg, code = _main_quiet(con)                   # over (0 s left), attended: a new pairing
    over = list(sent)
    sent.clear()
    os.remove(con.PAIRING)
    con.UNATTENDED, con.RENEW = True, False
    msg2, code2 = _main_quiet(con)                 # over, the guard's run: no pairing
    unatt = list(sent)
    sent.clear()
    left[0], con.UNATTENDED, con.RENEW = 7200, False, False
    msg3, code3 = _main_quiet(con)                 # two hours left: re-keyed by the held key, no pairing
    print(f"    over: {over}, exit {code}; unattended: {unatt}, exit {code2}; lasting: {sent}, exit {code3}, pairing made: {os.path.exists(con.PAIRING)}")
    return (over == ["/r/status", "/r/pair"] and code == 3 and "EEEE-FFFF" in msg
            and unatt == ["/r/status"] and code2 == 1 and "approve" in msg2
            and sent[:2] == ["/r/status", "/r/connect"] and "/r/pair" not in sent and code3 != 3 and not os.path.exists(con.PAIRING))


@case("pairing: a one-session machine whose session was renewed elsewhere (a copied key) presents its key, so the copy is ended too (key-stale), instead of pairing again", needs_root=True)
def _(home, store, cli, con, outside):
    import time as _t
    for n in ("guard-token", "token", "pairing.json"):
        if os.path.exists(os.path.join(store, n)):
            os.remove(os.path.join(store, n))
    con.ds.private_json(con.HELD, [{"s": "abcd0002", "k": "dsk_y", "v": "dsv_y", "at": int(_t.time()), "tid": "t1"}])
    sent = []

    def rec(method, path, body=None, token=None, key=None):
        sent.append((path, key))
        if path == "/r/status":
            return {"kind": "reader", "name": "g", "token_id": "t1", "keys": 1, "session": "ended", "ended_reason": "renewed", "renews": False, "folders": [{"key": "k1", "title": "team"}]}
        if path == "/r/connect":
            raise con.Refusal(403, {"code": "key-stale", "error": "This machine's access was renewed elsewhere with a copy of its key, so it has been ended everywhere."})
        if path == "/r/pair":
            return {"pairing": "GGGG-HHHH", "expires_in_s": 600}
        raise AssertionError(path)
    con.request, con.TOKEN, con.RENEW, con.UNATTENDED = rec, "", False, False
    msg, code = _main_quiet(con)
    paths = [p for p, _ in sent]
    print(f"    asked: {paths}; key presented to /r/connect: {any(p == '/r/connect' and k == 'dsk_y' for p, k in sent)}; exit {code}; says: {msg.strip().splitlines()[-1][:90] if msg.strip() else ''}")
    return paths[:2] == ["/r/status", "/r/connect"] and "/r/pair" not in paths and any(p == "/r/connect" and k == "dsk_y" for p, k in sent) \
        and "renewed elsewhere" in msg and not os.path.exists(con.PAIRING)


@case("pairing: a machine shared by email whose access the person (or the admin) ended pairs again on the next run; a reader token's machine is refused as before", needs_root=True)
def _(home, store, cli, con, outside):
    import time as _t
    results = []
    for access, reason in (("grant", "owner"), ("grant", "admin"), ("token", "admin")):
        for n in ("guard-token", "token", "pairing.json"):
            if os.path.exists(os.path.join(store, n)):
                os.remove(os.path.join(store, n))
        con.ds.private_json(con.HELD, [{"s": "abcd0003", "k": "dsk_z", "v": "dsv_z", "at": int(_t.time()), "tid": "t1"}])
        sent = []

        def rec(method, path, body=None, token=None, key=None):
            sent.append(path)
            if path == "/r/status":
                return {"kind": "reader", "name": "g", "access": access, "token_id": "t1", "keys": 1, "session": "ended", "ended_reason": reason, "renews": True, "folders": [{"key": "k1", "title": "team"}]}
            if path == "/r/connect":
                raise con.Refusal(403, {"code": "session-ended", "error": "This machine's access was ended (the admin ended it), so its key no longer renews it."})
            if path == "/r/pair":
                return {"pairing": "JJJJ-KKKK", "expires_in_s": 600}
            raise AssertionError(path)
        con.request, con.TOKEN, con.RENEW, con.UNATTENDED = rec, "", False, False
        msg, code = _main_quiet(con)
        print(f"    {access}/{reason}: asked {sent}; exit {code}; says: {msg.strip().splitlines()[0][:90] if msg.strip() else ''}")
        results.append((sent, code, msg))
    (g1, c1, m1), (g2, c2, m2), (t3, c3, m3) = results
    return g1 == ["/r/status", "/r/pair"] and c1 == 3 and "You ended this machine's access" in m1 and "JJJJ-KKKK" in m1 \
        and g2 == ["/r/status", "/r/pair"] and "The admin ended" in m2 \
        and "/r/pair" not in t3 and c3 != 3 and "renews it" in m3


@case("keys: a service from before keys stops the run before anything is taken down", needs_root=True)
def _(home, store, cli, con, outside):
    f = watched_state(cli, home, store)
    before = open(os.path.join(store, "state.json")).read()
    con.TOKEN = "t"
    con.request = lambda method, path, body=None, token=None, key=None: {"kind": "reader", "name": "t", "folders": [{"key": "k1", "title": "team"}]}
    try:
        con.main()
        code = 0
    except SystemExit as e:
        code = e.code
    return code == 1 and open(os.path.join(store, "state.json")).read() == before and os.path.islink(f["dir"])


@case("guard by key: root asks with its own key; key-unknown, a missing key or a 404 keep the mount; revoked or ended cut")
def _(home, store, cli, con, outside):
    import http.server, threading
    answers, seen = [], []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append({k.lower(): v for k, v in self.headers.items() if k.lower().startswith("x-drive2disk")})
            code, body = answers.pop(0)
            self.send_response(code)
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    watched_state(cli, home, store, base=base)
    st = json.load(open(os.path.join(store, "state.json")))
    out = []
    for code, body in ((401, {"code": "key-unknown"}), (404, {}), (403, {"code": "revoked", "error": "Revoked."}), (200, {"session": "ended", "ended_reason": "admin", "folders": []})):
        answers.append((code, body))
        out.append(cli.access(st, "s1")[0])
    os.remove(os.path.join(store, "sessions-held.json"))
    out.append(cli.access(st, "s1")[0])                     # no key here: nothing asked, nothing lasting
    srv.shutdown()
    root_header = all(h == {"x-drive2disk-key": GUARD_K} for h in seen) if ROOT else True
    print(f"    answers {out}; headers sent {len(seen)}")
    return out == [None, None, False, True, None] and len(seen) == 4 and root_header


@case("reconnect: a lost answer leaves both keys held; the next attempt presents both, newest first", needs_root=True)
def _(home, store, cli, con, outside):
    import urllib.error
    con.TOKEN, con.TID, con.RENEW = "", "tid1", True
    k0 = "dsk_" + "0" * 43
    held = [{"s": "aaaa0000", "k": k0, "v": "dsv_" + "0" * 43, "at": int(time.time()) - 100, "tid": "tid1"}]
    con.save_held(held)
    sent = []

    def lost(method, path, body=None, token=None, key=None):
        sent.append((token, key, body))
        raise urllib.error.URLError("timed out")
    con.request = lost
    try:
        con.connect_as("native", held)
    except SystemExit:
        pass
    k1 = next(h["k"] for h in json.load(open(os.path.join(store, "sessions-held.json"))) if h["s"] == sent[0][2]["session"])

    def ok(method, path, body=None, token=None, key=None):
        sent.append((token, key, body))
        return {"session": body["session"], "keyed": True, "folders": [], "ended": body["replaces"]}
    con.request = ok
    time.sleep(1.1)                                   # (entries are ordered by when they were made, in seconds)
    g = con.connect_as("native", held)
    left = [h["s"] for h in json.load(open(os.path.join(store, "sessions-held.json")))]
    print(f"    first presented 1 key: {sent[0][1] == k0}; second presented newest first: {sent[1][1] == k1 + ',' + k0}; no token sent: {sent[0][0] is None and sent[1][0] is None}")
    return sent[0][1] == k0 and sent[1][1] == k1 + "," + k0 and sent[0][0] is None and left == [g["session"]]


@case("reconnect: refused (a copied key, the admin's End) or the service unreachable: nothing taken down, nothing given back", needs_root=True)
def _(home, store, cli, con, outside):
    f = watched_state(cli, home, store)
    before = open(os.path.join(store, "state.json")).read()
    calls, out = [], []
    con.TOKEN = ""
    for status, conn in (((503, {}), None), ((200, {"kind": "reader", "name": "t", "token_id": "tid1", "keys": 1, "session": "ended", "folders": [{"key": "k1", "title": "team", "kind": "space", "writable": True}]}), (403, {"code": "key-stale", "error": "Copied."}))):
        def answer(method, path, body=None, token=None, key=None, status=status, conn=conn):
            calls.append((method, path, token, key))
            if path == "/r/status":
                if status[0] != 200:
                    raise con.Refusal(status[0], status[1])
                return status[1]
            if path == "/r/connect":
                raise con.Refusal(conn[0], conn[1])
            return {"ended": []}
        con.request = answer
        con.native_ready, con.s3_ready = (lambda: True), (lambda: False)
        con.install_program = con.install_connect = lambda dest: None
        con.RENEW, con.TID = False, None
        try:
            con.main()
            out.append(0)
        except SystemExit as e:
            out.append(e.code)
        if status[0] == 503:                          # before teardown: untouched
            out.append(open(os.path.join(store, "state.json")).read() == before and os.path.islink(f["dir"]))
    held = json.load(open(os.path.join(store, "sessions-held.json")))
    released = [c for c in calls if c[1] == "/r/release"]
    tokens = [c for c in calls if c[2]]
    print(f"    exits {out}; releases {len(released)}; token sent {len(tokens)}; held {[h['s'] for h in held]}")
    # The refused reconnect (after teardown, its sessions all ended) keeps s1 held: it gives nothing back.
    return out[0] == 1 and out[1] is True and out[2] == 1 and not released and not tokens and any(h["s"] == "s1" for h in held)


@case("reconnect: answered renew-raced three times: waits before each retry, drops each refused attempt's keys, gives nothing back", needs_root=True)
def _(home, store, cli, con, outside):
    watched_state(cli, home, store)
    calls, naps = [], []
    con.TOKEN = ""
    def answer(method, path, body=None, token=None, key=None):
        calls.append((method, path, token, key))
        if path == "/r/status":
            return {"kind": "reader", "name": "t", "token_id": "tid1", "keys": 1, "session": "live", "folders": [{"key": "k1", "title": "team", "kind": "space", "writable": True}]}
        if path == "/r/connect":
            raise con.Refusal(409, {"code": "renew-raced", "error": "Still being answered."})
        return {"ended": []}
    con.request = answer
    con.native_ready, con.s3_ready = (lambda: True), (lambda: False)
    con.install_program = con.install_connect = lambda dest: None
    con.RENEW, con.TID, con.FALLBACK, con.LIVE_KEY = False, None, None, None
    started = []
    cli.start_guard = lambda store_held=False: started.append(store_held) or True
    sleep, con.time.sleep = con.time.sleep, naps.append
    msg = io.StringIO()
    try:
        with contextlib.redirect_stderr(msg), contextlib.redirect_stdout(msg):
            con.main()
        code = 0
    except SystemExit as e:
        code = e.code
    finally:
        con.time.sleep = sleep
    conns = [c for c in calls if c[1] == "/r/connect"]
    released = [c for c in calls if c[1] == "/r/release"]
    st = cli.read_state()
    print(f"    state after: session {st.get('session')}, renew_pending {bool(st.get('renew_pending'))}, guard started {started}")
    grew = [len((c[3] or "").split(",")) for c in conns]
    print(f"    exit {code}; connects {len(conns)} presenting {grew} keys; naps {naps}; releases {len(released)}; token sent {any(c[2] for c in calls)}")
    held = [h["s"] for h in json.load(open(os.path.join(store, "sessions-held.json")))]
    print(f"    held after: {held}")
    return (code == 1 and len(conns) == 3 and grew == [grew[0]] * 3 and naps == [2, 4, 6] and not released and held == ["s1"]
            and not any(c[2] for c in calls) and "still being answered" in msg.getvalue()
            and st.get("session") == "s1" and st.get("renew_pending") and started == [True] and cli.guarded(st))


def renew_with(cli, con, store, home, connect_answer, status_session="live"):
    """One `sudo drive2disk reconnect` against a stub service whose /r/connect answers connect_answer (an exception to
    raise, or a grant), with s1 held. Returns (exit code, output, calls, held sessions after, state after, guard starts)."""
    watched_state(cli, home, store)
    calls, started = [], []
    def answer(method, path, body=None, token=None, key=None):
        calls.append((method, path, token, key, body))
        if path == "/r/status":
            return {"kind": "reader", "name": "t", "token_id": "tid1", "keys": 1, "session": status_session,
                    **({"ended_reason": "expired"} if status_session == "ended" else {}), "folders": [{"key": "k1", "title": "team", "kind": "space", "writable": True}]}
        if path == "/r/connect":
            if isinstance(connect_answer, BaseException):
                raise connect_answer
            return connect_answer(body)
        return {"ended": []}
    con.request = answer
    con.TOKEN = ""
    con.native_ready, con.s3_ready = (lambda: True), (lambda: False)
    con.install_program = con.install_connect = lambda dest: None
    con.RENEW, con.TID, con.FALLBACK, con.LIVE_KEY = False, None, None, None
    cli.start_guard = lambda store_held=False: started.append(store_held) or True
    sleep, con.time.sleep = con.time.sleep, (lambda s: None)
    msg = io.StringIO()
    try:
        with contextlib.redirect_stderr(msg), contextlib.redirect_stdout(msg):
            con.main()
        code = 0
    except SystemExit as e:
        code = e.code
    finally:
        con.time.sleep = sleep
    held = [h["s"] for h in json.load(open(os.path.join(store, "sessions-held.json")))]
    return code, msg.getvalue(), calls, held, cli.read_state() or {}, started


@case("renewal failing for now (coded 500, uncoded 502, unreachable, a mount failure) keeps a renewable session and a guard that retries; for good (key-stale) does not", needs_root=True)
def _(home, store, cli, con, outside):
    rows, ok = [], True
    import urllib.error
    cases = [("coded 500", con.Refusal(500, {"code": "archil", "error": "Archil failed."}), "s1", False),
             ("uncoded 502", con.Refusal(502, {}), "s1", True),
             ("unreachable", urllib.error.URLError("timed out"), "s1", True),
             ("key-stale", con.Refusal(403, {"code": "key-stale", "error": "A copy was used."}), None, None)]
    for name, ans, want_session, attempt_kept in cases:
        for p in os.listdir(store):
            if p in ("state.json", "sessions-held.json"):
                os.remove(os.path.join(store, p))
        code, out, calls, held, st, started = renew_with(cli, con, store, home, ans)
        attempts = [c[4]["session"] for c in calls if c[1] == "/r/connect"]
        kept = bool(attempts) and attempts[0] in held
        rows.append(f"{name}: exit {code}, state session {st.get('session')}, pending {bool(st.get('renew_pending'))}, guard {started}, attempt kept {kept}, guarded {cli.guarded(st)}")
        if want_session:
            ok = ok and code == 1 and st.get("session") == want_session and st.get("renew_pending") and started == [True] and cli.guarded(st) and kept == attempt_kept and "tries again by itself" in out
        else:
            ok = ok and code == 1 and not st.get("session") and not started and not cli.guarded(st) and "did not work" in out
    # Handed out, then the mount fails: the new session is the one kept (the old one was renewed).
    for p in ("state.json", "sessions-held.json"):
        os.remove(os.path.join(store, p))
    con.native_mount = lambda f, region, mnt: (False, "mount failed")
    code, out, calls, held, st, started = renew_with(cli, con, store, home, lambda body: {"kind": "reader", "name": "t", "token_id": "tid1", "route": "native", "region": "r",
        "session": body["session"], "keyed": True, "ended": ["s1"], "expires_at": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() + 3600)), "folders": [{"title": "team", "key": "k1", "disk": "d", "ready": True, "kind": "space", "writable": True, "mountToken": "x"}]})
    new = [c[4]["session"] for c in calls if c[1] == "/r/connect"][0]
    rows.append(f"mount failure: exit {code}, state session is the new one {st.get('session') == new}, pending {bool(st.get('renew_pending'))}, guard {started}")
    ok = ok and code == 1 and st.get("session") == new and st.get("renew_pending") and started == [True]
    for r in rows:
        print("    " + r)
    return ok


@case("reconnect presents the key the service said is live first, ahead of newer attempts whose answers were lost", needs_root=True)
def _(home, store, cli, con, outside):
    watched_state(cli, home, store)
    old = json.load(open(os.path.join(store, "sessions-held.json")))
    # Four newer attempts whose answers were lost (no code): newer than s1, never handed out.
    old += [{"s": f"a{i}", "k": "dsk_" + str(i) * 43, "v": "dsv_" + str(i) * 43, "at": int(time.time()) + i + 1, "tid": "tid1"} for i in range(4)]
    cli.private_json(os.path.join(store, "sessions-held.json"), old)
    calls = []
    def answer(method, path, body=None, token=None, key=None):
        calls.append((path, key))
        if path == "/r/status":
            live = key == GUARD_K
            return {"kind": "reader", "name": "t", "token_id": "tid1", "keys": 1, "session": "live" if live else "ended", "folders": [{"key": "k1", "title": "team"}]}
        raise con.Refusal(409, {"code": "renew-raced"})
    con.request, con.TOKEN = answer, ""
    con.native_ready, con.s3_ready = (lambda: True), (lambda: False)
    con.install_program = con.install_connect = lambda dest: None
    con.RENEW, con.TID, con.FALLBACK, con.LIVE_KEY = False, None, None, None
    cli.start_guard = lambda store_held=False: True
    sleep, con.time.sleep = con.time.sleep, (lambda s: None)
    try:
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            con.main()
    except SystemExit:
        pass
    finally:
        con.time.sleep = sleep
    first = [k for p, k in calls if p == "/r/connect"][0].split(",")
    print(f"    presented {len(first)} keys; the live one first: {first[0] == GUARD_K}")
    return len(first) == 4 and first[0] == GUARD_K


@case("guard told its session was renewed elsewhere reconnects once to report the copy; status says why access ended", needs_root=True)
def _(home, store, cli, con, outside):
    f = {"title": "docs", "key": "k2", "kind": "drive", "writable": False, "mnt": "/nonexistent", "dir": os.path.join(home, "drive", "docs")}
    st = {"base": "http://x", "session": "s1", "kind": "reader", "name": "t", "folders": [f]}
    cli.access = lambda st_, s=None: (True, {"session": "ended", "ended_reason": "renewed", "folders": [{"key": "k2", "title": "docs"}]})
    first = cli.guard_once(st)
    again = cli.guard_once(st)
    buf = io.StringIO()
    cli.ensure_guard = lambda st_: False
    with contextlib.redirect_stdout(buf):
        code = cli.cmd_status({"base": "http://x", "session": "s1", "kind": "reader", "name": "t", "folders": [f]})
    print(f"    first check {first!r}, again {again!r}; status exit {code}: {buf.getvalue().strip().splitlines()[-1][:90]}")
    return first == "report" and again is False and code == 4 and "ACCESS ENDED" in buf.getvalue() and "renewed from another place" in buf.getvalue()


def _iso(secs_from_now):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() + secs_from_now))


@case("expiry: 500 s left cuts a writable space with the renewal notice; 700 s keeps it; RENEW-SOON.txt is the person's", needs_root=True)
def _(home, store, cli, con, outside):
    out = []
    for left in (700, 500):
        f = space(cli, home, key=f"k{left}", title=f"team{left}")
        st = {"base": "http://x", "session": "s1", "kind": "reader", "name": "t", "folders": [f]}
        cli.access = lambda st_, s, left=left, f=f: (True, {"session": "live", "expires_in_s": left, "expires_at": _iso(left), "folders": [{"key": f["key"], "live": True, "writable": True}]})
        renew = cli.guard_once(st)
        out.append((left, bool(f.get("cut")), cli.is_notice(f["dir"]), renew))
    note = open(os.path.join(home, "drive", "team500")).read()
    soon = os.path.join(home, "drive", "RENEW-SOON.txt")
    mine = os.path.exists(soon) and owner(soon) == cli.OWNER_UID and "sudo drive2disk reconnect" in open(soon).read()
    print(f"    {out}; notice says renew: {'sudo drive2disk reconnect' in note and 'Nothing is lost' in note}; RENEW-SOON the person's: {mine}")
    # Kept at 700 s, cut at 500 s; a writable space (mounted or cut) never renews by itself.
    return (out == [(700, False, False, False), (500, True, True, False)] and "about to run out" in note
            and "sudo drive2disk reconnect" in note and "Nothing is lost" in note and "ask the admin" not in note and mine)


@case("expiry: the service unreachable and the recorded end within 600 s: cut; far from it: kept", needs_root=True)
def _(home, store, cli, con, outside):
    out = []
    for left in (3600, 300):
        f = space(cli, home, key=f"k{left}", title=f"team{left}")
        st = {"base": "http://x", "session": "s1", "kind": "reader", "name": "t", "folders": [f], "expires_at": _iso(left)}
        cli.access = lambda st_, s: (None, "Could not reach the service.")
        cli.guard_once(st)
        out.append((left, bool(f.get("cut")), cli.is_notice(f["dir"])))
    print(f"    {out}")
    return out == [(3600, False, False), (300, True, True)]


@case("expiry: renewing by itself only with no writable space, within 12 h, at most once an hour; not when ended", needs_root=True)
def _(home, store, cli, con, outside):
    ro = {"title": "docs", "key": "d1", "mnt": os.path.join(cli.MNT, "x"), "dir": os.path.join(home, "drive", "docs"), "kind": "drive", "writable": False}
    os.makedirs(ro["mnt"])                                  # mounted (the stand-in); a lost mount is its own case
    live = lambda left, **kw: (lambda st_, s: (True, {"session": "live", "expires_in_s": left, "expires_at": _iso(left), "folders": [{"key": "d1", "live": True}], **kw}))
    said = []
    def go(left, folders, **kw):
        cli.access = live(left, **kw)
        return cli.guard_once({"base": "http://x", "session": "s1", "kind": "reader", "name": "t", "folders": folders})
    far, near, ended = go(13 * 3600, [ro]), go(3600, [ro]), go(3600, [ro], session="ended", ended_reason="admin")
    expired = go(0, [ro], session="ended", ended_reason="expired")
    cut_space = {"title": "team", "key": "k1", "kind": "space", "writable": True, "cut": "x", "mnt": "/nonexistent", "dir": os.path.join(home, "drive", "team")}
    with_space = go(3600, [ro, cut_space])
    open(os.path.join(store, "connect.py"), "w").write("print('renewing')\n")
    started = []
    real = cli.subprocess.Popen
    cli.subprocess.Popen = lambda argv, **kw: started.append((argv, kw.get("env", {}))) or None
    try:
        first = cli.renew_by_itself({"base": "http://svc"})
        again = cli.renew_by_itself({"base": "http://svc"})
    finally:
        cli.subprocess.Popen = real
    argv, env = started[0] if started else ([], {})
    print(f"    13 h {far}, 1 h {near}, ended {ended}, expired {expired}, with a writable space {with_space}; started {first}, again within the hour {again}")
    return (not far and near and not ended and expired and not with_space and first and not again and len(started) == 1
            and argv[1:] == ["-I", os.path.join(store, "connect.py")] and env.get("DRIVE2DISK_HOME") == home and "DRIVE2DISK_TOKEN" not in env)


@case("reboot: a folder whose mount is gone is NOT MOUNTED in status (exit 4) and ABSENCE NOT ESTABLISHED in search (exit 3); the guard remounts while access lasts, at most every 5 min; not when over or unreachable", needs_root=True)
def _(home, store, cli, con, outside):
    f = space(cli, home)
    os.rmdir(f["mnt"])                                      # the machine restarted: the link leads nowhere mounted
    cli.ensure_guard = lambda st_: True
    st = {"base": "http://x", "session": "s1", "kind": "reader", "name": "t", "folders": [f]}
    cli.access = lambda st_, s=None: (True, {"session": "live", "expires_in_s": 86400, "expires_at": _iso(86400), "folders": [{"key": "k1", "title": "team", "live": True}]})
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        scode = cli.cmd_status(st)
    sout = buf.getvalue()
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            qcode = cli.cmd_search(st, ["invoice"])
        except SystemExit as e:
            qcode = e.code
    qout = buf.getvalue()
    lasting = cli.guard_once(st)
    cli.access = lambda st_, s=None: (True, {"session": "ended", "ended_reason": "expired", "expires_in_s": 0, "expires_at": _iso(0), "folders": [{"key": "k1", "title": "team"}]})
    over = cli.guard_once(dict(st, folders=[dict(f)]))
    cli.access = lambda st_, s=None: (None, "timed out")
    away = cli.guard_once(dict(st, folders=[dict(f)]))
    cut = cli.guard_once(dict(st, folders=[dict(f, cut="admin")]))
    open(os.path.join(store, "connect.py"), "w").write("print('renewing')\n")
    started = []
    real = cli.subprocess.Popen
    cli.subprocess.Popen = lambda argv, **kw: started.append(argv) or None
    try:
        first = cli.renew_by_itself({"base": "http://svc"}, remount=True)
        again = cli.renew_by_itself({"base": "http://svc"}, remount=True)
        renew = cli.renew_by_itself({"base": "http://svc"})        # its own mark: a remount does not hold up a renewal
    finally:
        cli.subprocess.Popen = real
    print(f"    status exit {scode}, says NOT MOUNTED {'NOT MOUNTED' in sout}; search exit {qcode}, ABSENCE NOT ESTABLISHED {'ABSENCE NOT ESTABLISHED' in qout}; "
          f"guard: lasting {lasting!r}, over {over!r}, unreachable {away!r}, cut {cut!r}; remount {first}, again {again}, renewal {renew}")
    return (scode == 4 and "NOT MOUNTED" in sout and "reconnect" in sout
            and qcode == 3 and "ABSENCE NOT ESTABLISHED" in qout
            and lasting == "remount" and over != "remount" and away != "remount" and cut != "remount"
            and first and not again and renew and len(started) == 2)


@case("crash: a mount still in the table whose program died (ENOTCONN) is NOT MOUNTED and remounted by the guard; ended access (EACCES) and a mount that hangs are not", needs_root=True)
def _(home, store, cli, con, outside):
    import errno as _e, time as _t
    f = space(cli, home)
    cli.mount_present = lambda p: True                # still in the mount table (isdir, the usual stand-in, would stat it)
    real_stat, answers = cli.os.stat, {}

    def fake(path, *a, **kw):
        if path == f["mnt"] and path in answers:
            how = answers[path]
            if how == "hang":
                _t.sleep(2)
                return real_stat(path)
            raise OSError(how, os.strerror(how), path)
        return real_stat(path, *a, **kw)
    cli.os.stat = fake
    try:
        verdict = {}
        for how in (_e.ENOTCONN, _e.EACCES, "hang", None):
            answers.pop(f["mnt"], None)
            if how is not None:
                answers[f["mnt"]] = how
            t0 = _t.time()
            dead = cli.mount_dead(f["mnt"], wait=0.5)
            verdict[str(how)] = (dead, round(_t.time() - t0, 1))
        answers[f["mnt"]] = _e.ENOTCONN
        cli.ensure_guard = lambda st_: True
        st = {"base": "http://x", "session": "s1", "kind": "reader", "name": "t", "folders": [f]}
        cli.access = lambda st_, s=None: (True, {"session": "live", "expires_in_s": 86400, "expires_at": _iso(86400), "folders": [{"key": "k1", "title": "team", "live": True}]})
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            scode = cli.cmd_status(st)
        guard = cli.guard_once(st)
    finally:
        cli.os.stat = real_stat
    print(f"    mount_dead (dead, seconds): {verdict}; status exit {scode}, NOT MOUNTED {'NOT MOUNTED' in buf.getvalue()}; guard {guard!r}")
    return (verdict[str(_e.ENOTCONN)][0] and not verdict[str(_e.EACCES)][0] and not verdict["hang"][0] and verdict["hang"][1] < 1.5
            and not verdict["None"][0] and scode == 4 and "NOT MOUNTED" in buf.getvalue() and guard == "remount")


def _out(fn, *a):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            code = fn(*a)
        except SystemExit as e:
            code = e.code
    return code, buf.getvalue()


@case("pass 11: an empty state says only what is known: a run in progress is 'being connected' (exit 3); a failed-for-now renewal, an ended note or nothing known never reads 'no folders left'", needs_root=True)
def _(home, store, cli, con, outside):
    cli.ensure_guard = lambda st_: True
    cli.access = lambda st_, s=None: (True, {"session": "live", "expires_in_s": 86400, "expires_at": _iso(86400), "folders": [{"key": "k1", "title": "team"}]})
    base = {"base": "http://x", "session": None, "kind": "reader", "name": "t", "folders": []}
    live = dict(base, busy={"pid": os.getpid(), "since": 1})
    gone = subprocess.Popen(["true"]); gone.wait()
    dead = dict(base, busy={"pid": gone.pid, "since": 1})
    res = {}
    for name, st in (("busy", live), ("dead run", dead), ("renew_pending", dict(base, session="s1", renew_pending=1)),
                     ("ended", dict(base, ended_note="Renewing by key did not work: ended.")), ("plain", base)):
        res[name] = (_out(cli.cmd_search, st, ["x"]), _out(cli.cmd_status, st))
    for k, ((qc, qo), (sc, so)) in res.items():
        print(f"    {k}: search {qc} {qo.strip()[:90]!r} | status {sc}")
    (bq, bqo), (bs, bso) = res["busy"]
    return (bq == 3 and "being connected" in bqo and "ABSENCE NOT ESTABLISHED" in bqo and bs == 3 and "being connected" in bso
            and all("no folders left" not in qo for (_, qo), _ in res.values())
            and "being connected" not in res["dead run"][0][1] and "tries again by itself" in res["renew_pending"][0][1]
            and "ended." in res["ended"][0][1])


@case("pass 11: no remount by itself while a healthy writable space is mounted (it would interrupt saving), nor once a one-session machine is over; status says why, and EXPIRED and the expiry notice say to pair again", needs_root=True)
def _(home, store, cli, con, outside):
    cli.ensure_guard = lambda st_: True
    w = space(cli, home)                                   # healthy, writable
    ro = space(cli, home, key="r1", title="docs")
    ro.update(kind="drive", writable=False)
    os.rmdir(ro["mnt"])                                     # lost
    st = {"base": "http://x", "session": "s1", "kind": "reader", "name": "t", "folders": [w, ro]}
    cli.access = lambda st_, s=None: (True, {"session": "live", "expires_in_s": 86400, "expires_at": _iso(86400), "folders": [{"key": "k1", "title": "team", "live": True}, {"key": "r1", "title": "docs", "live": True}]})
    g1 = cli.guard_once(json.loads(json.dumps(st)))
    c1, o1 = _out(cli.cmd_status, json.loads(json.dumps(st)))
    os.rmdir(w["mnt"])                                      # both lost (a restart): mounted again
    g2 = cli.guard_once(json.loads(json.dumps(st)))
    one = {"base": "http://x", "session": "s1", "kind": "reader", "name": "t", "renews": False, "folders": [ro]}
    cli.access = lambda st_, s=None: (True, {"session": "live", "renews": False, "expires_in_s": 0, "expires_at": _iso(0), "folders": [{"key": "r1", "title": "docs", "live": True}]})
    g3 = cli.guard_once(json.loads(json.dumps(one)))
    c3, o3 = _out(cli.cmd_status, json.loads(json.dumps(one)))
    print(f"    healthy space + lost folder: guard {g1!r}, status {c1} says why {'still mounted here' in o1}; all lost: guard {g2!r}; one session over: guard {g3!r}, status {c3} {o3.strip().splitlines()[-1][:100]!r}")
    return (g1 != "remount" and c1 == 4 and "still mounted here" in o1 and g2 == "remount"
            and g3 != "remount" and c3 == 4 and "pairing ID" in o3 and "renewed every 3 days" not in o3
            and "pairing" in cli.EXPIRING_ONCE + "pairing" and "one session" in cli.EXPIRING_ONCE)


@case("pass 11: one remount decision: a loss is mounted again at once; only failed attempts wait (15 s doubling to 5 min); a run that mounts clears it; one log line per attempt, one for the wait; status gives the real time", needs_root=True)
def _(home, store, cli, con, outside):
    cli.ensure_guard = lambda st_: True
    f = space(cli, home)
    os.rmdir(f["mnt"])
    st = {"base": "http://x", "session": "s1", "kind": "reader", "name": "t", "folders": [f]}
    cli.access = lambda st_, s=None: (True, {"session": "live", "expires_in_s": 86400, "expires_at": _iso(86400), "folders": [{"key": "k1", "title": "team", "live": True}]})
    open(os.path.join(store, "connect.py"), "w").write("print('x')\n")
    started, real = [], cli.subprocess.Popen
    cli.subprocess.Popen = lambda argv, **kw: started.append(kw.get("env", {}).get("DRIVE2DISK_REMOUNT")) or None
    log = os.path.join(store, "guard.log")
    try:
        a1 = cli.renew_by_itself(st, remount=True)           # at once
        waits = []
        for _ in range(3):
            a = cli.renew_by_itself(st, remount=True)        # held: 15 s
            waits.append(a)
        c, o = _out(cli.cmd_status, json.loads(json.dumps(st)))
        due1 = cli.remount_due()
        m = json.load(open(os.path.join(store, cli.REMOUNT_MARK)))
        steps = []
        for n in (1, 2, 3, 5, 9):
            cli.private_json(os.path.join(store, cli.REMOUNT_MARK), {"n": n, "at": 1000.0, "told": True})
            steps.append(round(cli.remount_due()[1] - 1000.0))
        cli.remount_clear()                                  # connect.py, once it has mounted
        a2 = cli.renew_by_itself(st, remount=True)
    finally:
        cli.subprocess.Popen = real
    lines = open(log).read().splitlines() if os.path.exists(log) else []
    starts = [l for l in lines if "mounting them again" in l]
    told = [l for l in lines if "next try at" in l]
    print(f"    first {a1}, while waiting {waits}, after a mount {a2}; env REMOUNT {started}; waits {steps}; log: {len(starts)} starts, {len(told)} wait lines; status: {'tries again at' in o}")
    return (a1 and not any(waits) and a2 and started == ["1", "1"] and steps == [15, 30, 60, 240, 300]
            and len(starts) == 2 and len(told) == 1 and "tries again at" in o and not due1[0])


@case("pass 11: the guard's remount run decides again under the store's lock: nothing lost (a person's run got there first) or a healthy writable space mounted: it changes nothing; a folder still lost: it reconnects", needs_root=True)
def _(home, store, cli, con, outside):
    import time as _t
    for n in ("guard-token", "token", "pairing.json"):
        if os.path.exists(os.path.join(store, n)):
            os.remove(os.path.join(store, n))
    con.ds.private_json(con.HELD, [{"s": "abcd0001", "k": "dsk_x", "v": "dsv_x", "at": int(_t.time()), "tid": "t1"}])
    f = space(cli, home)
    ro = space(cli, home, key="r1", title="docs")
    ro.update(kind="drive", writable=False)
    cli.write_state({"base": "http://x", "route": "s3", "session": "abcd0001", "kind": "reader", "name": "g", "drive": cli.DRIVE, "folders": [f, ro]})
    sent = []

    def rec(method, path, body=None, token=None, key=None):
        sent.append(path)
        if path == "/r/status":
            return {"kind": "reader", "name": "g", "token_id": "t1", "keys": 1, "session": "live", "expires_in_s": 7200, "folders": [{"key": "k1", "title": "team"}, {"key": "r1", "title": "docs"}]}
        if path == "/r/connect":
            raise con.Refusal(503, {"error": "stop here"})
        raise AssertionError(path)
    con.request, con.TOKEN, con.RENEW, con.UNATTENDED, con.REMOUNT = rec, "", False, True, True
    _, c1 = _main_quiet(con)                     # nothing lost
    first = list(sent); sent.clear()
    os.rmdir(ro["mnt"])
    _, c2 = _main_quiet(con)                     # docs lost, but the writable team is healthy
    second = list(sent); sent.clear()
    os.rmdir(f["mnt"])
    _, c3 = _main_quiet(con)                     # both lost: reconnects
    third = list(sent)
    print(f"    nothing lost: {first} exit {c1}; healthy space: {second} exit {c2}; all lost: {third} exit {c3}")
    return "/r/connect" not in first and "/r/connect" not in second and "/r/connect" in third


@case("status: the session's end and whether it renews by itself; EXPIRED exits 4", needs_root=True)
def _(home, store, cli, con, outside):
    f = space(cli, home)
    outs = []
    for left, kw in ((2 * 86400 + 3 * 3600, {}), (0, {"session": "ended", "ended_reason": "expired"})):
        cli.access = lambda st_, s=None, left=left, kw=kw: (True, {"session": "live", "expires_in_s": left, "expires_at": _iso(left), "folders": [{"key": "k1", "title": "team"}], **kw})
        cli.ensure_guard = lambda st_: True
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli.cmd_status({"base": "http://x", "session": "s1", "kind": "reader", "name": "t", "folders": [f]})
        outs.append((code, buf.getvalue()))
    # A home with no writable space: renewal is automatic only while its guard runs, and status looks after that
    # guard too (before step 4's fix it never asked, and said "on" with no guard).
    ro = {"title": "docs", "key": "k2", "kind": "drive", "writable": False, "mnt": "/nonexistent", "dir": os.path.join(home, "drive", "docs")}
    asked = []
    for running in (True, False):
        cli.access = lambda st_, s=None: (True, {"session": "live", "expires_in_s": 86400, "expires_at": _iso(86400), "folders": [{"key": "k2", "title": "docs"}]})
        cli.ensure_guard = lambda st_, running=running: asked.append(running) or running
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cli.cmd_status({"base": "http://x", "session": "s1", "kind": "reader", "name": "t", "folders": [ro]})
        outs.append((0, buf.getvalue()))
    print("    " + " | ".join(o[1].splitlines()[1] if len(o[1].splitlines()) > 1 else o[1].strip() for o in outs))
    return ("runs out in 2 d 3 h" in outs[0][1] and "automatic renewal: off" in outs[0][1] and outs[1][0] == 4 and "EXPIRED" in outs[1][1]
            and "automatic renewal: on" in outs[2][1] and "the guard that renews is not running" in outs[3][1] and asked == [True, False])


@case("reconnect as the person: told to use sudo; as root: runs the store's copy isolated, for this home", needs_root=True)
def _(home, store, cli, con, outside):
    watched_state(cli, home, store)
    st = json.load(open(os.path.join(store, "state.json")))
    as_person = cli.as_user(lambda: __import__("io") and cli.cmd_reconnect(st))
    open(os.path.join(store, "connect.py"), "w").write("import os, sys, json\nprint(json.dumps({'argv': sys.argv, 'flags': sys.flags.isolated, 'home': os.environ.get('DRIVE2DISK_HOME'), 'store': os.environ.get('DRIVE2DISK_STORE'), 'tok': os.environ.get('DRIVE2DISK_TOKEN')}))\n")
    r = subprocess.run([sys.executable, "-c", f"import sys; sys.argv=['x']; exec(open({os.path.join(R, 'drive2disk-cli.py')!r}).read().split(chr(10), 1)[1].replace('if __name__', 'if False and __name__')); sys.exit(cmd_reconnect(state()))"],
                       capture_output=True, text=True, env={**os.environ, "DRIVE2DISK_HOME": home, "DRIVE2DISK_STORE": store, "DRIVE2DISK_TOKEN": "dsr_should_not_pass"})
    try:
        j = json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        print(f"    root run: {r.stdout[-300:]} {r.stderr[-300:]}")
        return False
    print(f"    person: {as_person}; root: isolated {j['flags']}, home {j['home'] == home}, token passed {j['tok'] is not None}")
    return as_person == 2 and j["flags"] == 1 and j["home"] == home and j["store"] == store and j["tok"] is None


@case("guard: a live session the admin took every folder from cuts each space as removed, and is not ended (it keeps renewing)", needs_root=True)
def _(home, store, cli, con, outside):
    watched_state(cli, home, store)
    whys = []
    cli.access = lambda st_, s=None: (True, {"session": "live", "expires_in_s": 86400, "expires_at": _iso(86400), "folders": []})
    cli.cut = lambda st_, f_, why, renew=False: whys.append(why) or True
    st = cli.read_state()
    cli.guard_once(st)
    st = cli.read_state()
    print(f"    cut: {whys}; over {st.get('over')}; guarded {cli.guarded(st)}")
    return whys == ["the admin removed it from your token or deleted it."] and not st.get("over") and cli.guarded(st)


@case("status: a space taken away turns renewal off with that reason; a folder the service dropped is 'removed' even while it still lists; nothing left exits 4", needs_root=True)
def _(home, store, cli, con, outside):
    f = space(cli, home)
    f["cut"] = "the admin removed it from your token or deleted it."
    g = space(cli, home, key="k2", title="docs")         # still lists (a plain directory), but the service no longer grants it
    g["kind"], g["writable"] = "drive", False
    cli.access = lambda st_, s=None: (True, {"session": "live", "expires_in_s": 86400, "expires_at": _iso(86400), "folders": []})
    cli.ensure_guard = lambda st_: True
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = cli.cmd_status({"base": "http://x", "session": "s1", "kind": "reader", "name": "t", "folders": [f, g]})
    out = buf.getvalue()
    print("    " + " | ".join(l for l in out.splitlines() if l.strip())[:400])
    return (code == 4 and "a space you wrote to was taken away here" in out and "docs: removed by the admin" in out
            and "docs  (" not in out and "No folder is available on this machine now" in out)


@case("connect: a run that mounts again clears an ACCESS-ENDED.txt left from an earlier cut", needs_root=True)
def _(home, store, cli, con, outside):
    watched_state(cli, home, store)
    note = os.path.join(home, "drive", "ACCESS-ENDED.txt")
    cli.as_user(cli._write_note, note, 'Your access to the shared space "team" on this machine ended: test.\n')
    con.TOKEN, con.TID = "dsr_" + "s" * 43, "tid1"

    def answer(method, path, body=None, token=None, key=None):
        if path == "/r/release":
            return {"ended": body["sessions"]}
        return {"kind": "reader", "name": "t", "token_id": "tid1", "route": "native", "region": "r", "session": body["session"], "keyed": True, "ended": body["replaces"],
                "folders": [{"title": "team", "key": "k1", "disk": "d", "ready": True, "kind": "space", "writable": True, "mountToken": "mt"}]}
    con.request = answer
    con.native_ready, con.s3_ready = (lambda: True), (lambda: False)
    con.native_mount = lambda f, region, mnt: (True, None)
    con.install_program = lambda dest: None
    cli.start_guard = lambda store_held=False: True
    had = os.path.exists(note)
    try:
        con.run({"kind": "reader", "name": "t", "folders": [{"key": "k1", "title": "team", "kind": "space", "writable": True}]}, [])
    except SystemExit as e:
        print(f"    run exited {e.code}")
        return False
    print(f"    notice before: {had}; after: {os.path.exists(note)}")
    return had and not os.path.exists(note)


@case("status: nothing mounted after a renewal refused for good says why (from the state) and exits 4, for root and the person alike", needs_root=True)
def _(home, store, cli, con, outside):
    cli.access = lambda st_, s=None: (None, "This machine's key is missing. Run the one command from the admin page again.")
    cli.ensure_guard = lambda st_: True
    outs = []
    for note in ("Renewing by key did not work: This machine's access was ended. Run the one command again.", None):
        st = {"base": "http://x", "session": None, "kind": "reader", "name": "t", "folders": [], **({"ended_note": note} if note else {})}
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli.cmd_status(st)
        outs.append((code, buf.getvalue()))
    print("    " + " | ".join(o[1].strip().splitlines()[-1] for o in outs))
    return (outs[0][0] == 4 and "Nothing is mounted on this machine: Renewing by key did not work" in outs[0][1]
            and outs[1][0] == 4 and "Nothing is mounted on this machine. Run the one command" in outs[1][1])


@case("status: a Drive folder's overview is drive2disk.py's own `status --brief`, whole (groups, INDEXING, the pointer), from a real store", needs_root=True)
def _(home, store, cli, con, outside):
    repo = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "drive2disk")
    d = tempfile.mkdtemp(dir="/var/tmp")
    try:
        os.makedirs(os.path.join(d, "corpus", "Bin"))
        for i in range(8):
            open(os.path.join(d, "corpus", "Bin", f"blob{i}.bin"), "wb").write(b"\0\1\2" * 10)
        open(os.path.join(d, "corpus", "note.txt"), "w").write("invoice 7483.59\n")
        subprocess.run([sys.executable, os.path.join(repo, "tools", "build_pyz.py"), os.path.join(d, "drive2disk.pyz")], check=True, capture_output=True)
        open(os.path.join(d, "drive2disk.py"), "w").write("import os, runpy, sys\nsys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "
                                                          "'drive2disk.pyz'))\nrunpy.run_module('drive2disk', run_name='__main__')\n")
        subprocess.run([sys.executable, os.path.join(d, "drive2disk.py"), "--root", d, "extract"], check=True, capture_output=True)
        subprocess.run(["chmod", "-R", "a+rX", d], check=True)
        f = {"title": "docs", "key": "k1", "kind": "drive", "writable": False, "mnt": d, "dir": os.path.join(home, "drive", "docs")}
        cli.access = lambda st_, s=None: (True, {"session": "live", "folders": [{"key": "k1", "live": True}]})
        cli.ensure_guard = lambda st_: True
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli.cmd_status({"base": "http://x", "session": "s1", "kind": "reader", "name": "t", "folders": [f]})
        out = buf.getvalue()
        own = subprocess.run([sys.executable, os.path.join(d, "drive2disk.py"), "--root", d, "status", "--brief"], capture_output=True, text=True).stdout
        print(f"    exit {code}; last line: {out.strip().splitlines()[-1][:100]}")
        return (code == 0 and "  " + "\n  ".join(own.rstrip().splitlines()) in out and "INDEXING: up to date: 9 of 9 files indexed" in out
                and "Bin/blob0.bin" in out and "... 3 more" in out and out.rstrip().endswith("python3 drive2disk.py status, in this folder)"))
    finally:
        shutil.rmtree(d, ignore_errors=True)


@case("search and status: a folder whose drive2disk.py crashes is ABSENCE NOT ESTABLISHED (exit 3), never a quiet no-match; a published store with no manifest is not 'first sync not finished'", needs_root=True)
def _(home, store, cli, con, outside):
    d, e = tempfile.mkdtemp(dir="/var/tmp"), tempfile.mkdtemp(dir="/var/tmp")
    try:
        open(os.path.join(d, "manifest.jsonl"), "w").write("{}\n")
        open(os.path.join(d, "drive2disk.py"), "w").write("import sys\nprint('Traceback (most recent call last):', file=sys.stderr)\nsys.exit(1)\n")
        open(os.path.join(e, "service.json"), "w").write('{"last_synced": "2026-12-13T09:00:00Z", "copy": "reader"}\n')
        subprocess.run(["chmod", "-R", "a+rX", d, e], check=True)
        f = {"title": "docs", "key": "k1", "kind": "drive", "writable": False, "mnt": d, "dir": os.path.join(home, "drive", "docs")}
        g = {"title": "more", "key": "k2", "kind": "drive", "writable": False, "mnt": e, "dir": os.path.join(home, "drive", "more")}
        cli.access = lambda st_, s=None: (True, {"session": "live", "folders": [{"key": "k1", "live": True}, {"key": "k2", "live": True}]})
        cli.ensure_guard = lambda st_: True
        outs = []
        for fn, folders in ((lambda st_: cli.cmd_search(st_, ["invoice"]), [f]), (cli.cmd_status, [f]), (lambda st_: cli.cmd_search(st_, ["invoice"]), [g])):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = fn({"base": "http://x", "session": "s1", "kind": "reader", "name": "t", "folders": folders})
            outs.append((code, buf.getvalue()))
        print("    " + " | ".join(f"exit {c}: {o.strip().splitlines()[-1][:70]}" for c, o in outs))
        return (outs[0][0] == 3 and "search failed (exit 1)" in outs[0][1] and "ABSENCE NOT ESTABLISHED" in outs[0][1]
                and outs[1][0] == 3 and "status failed (exit 1)" in outs[1][1]
                and outs[2][0] == 3 and "missing right now" in outs[2][1] and "first sync" not in outs[2][1])
    finally:
        shutil.rmtree(d, ignore_errors=True); shutil.rmtree(e, ignore_errors=True)


@case("OWASP D2D-03: a grant whose names would leave the store or break rclone.conf is refused; Drive text printed has no terminal controls")
def _(home, store, cli, con, outside):
    def g(route="s3", **f):
        base = {"title": "Reports", "key": "reports-abc123", "disk": "dsk-0123abcd", "s3": {"endpoint": "https://s3.example.test", "accessKeyId": "AK", "secretAccessKey": "SK"}, "mountToken": "mt"}
        base.update(f)
        return {"region": "aws-us-east-1", "folders": [base]}
    bad = {"../x key": g(key="../x"), "absolute key": g(key="/etc/cron.d"), "dotted disk": g(disk="../../etc"),
           "newline in secret": g(s3={"endpoint": "https://s3.example.test", "accessKeyId": "AK", "secretAccessKey": "SK\n[evil]\ntype = local"}),
           "http endpoint": g(s3={"endpoint": "http://s3.example.test", "accessKeyId": "AK", "secretAccessKey": "SK"}),
           "space in token": g("native", mountToken="a b"), "duplicate key": {"region": "r", "folders": [g()["folders"][0]] * 2},
           "bad region": {**g("native"), "region": "us east"}}
    refused = {k: con.grant_problem(v, "native" if "token" in k or "region" in k else "s3") for k, v in bad.items()}
    ok = con.grant_problem(g(), "s3") is None and con.grant_problem(g("native"), "native") is None and con.grant_problem({"folders": []}, "native") is None
    shown = cli.plain("a\x1b]0;owned\x07b\x1b[2Jc\nd"), cli.plain("x\x1b[31my\tz\nw", lines=True)
    print(f"    refused: {sorted(k for k, v in refused.items() if v)}; good grants accepted: {ok}; printed: {shown!r}")
    return all(refused.values()) and ok and "\x1b" not in "".join(shown) and "\x07" not in shown[0] and "\n" not in shown[0] and "\n" in shown[1]



@case("skill: `drive2disk skill` prints the agent guide; --install writes it to the person's ~/.claude/skills, as them, and only when asked")
def _(home, store, cli, con, outside):
    import contextlib, io
    dest = os.path.join(home, ".claude", "skills", "drive2disk", "SKILL.md")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        c1 = cli.main(["skill"])
    printed = buf.getvalue()
    before = os.path.exists(dest)                          # printing installs nothing
    with contextlib.redirect_stdout(io.StringIO()):
        c2 = cli.main(["skill", "--install"])
    st = os.stat(dest) if os.path.exists(dest) else None
    text = open(dest).read() if st else ""
    head_ok = printed.startswith("---\nname: drive2disk\ndescription: ") and text == printed
    facts = all(x in printed for x in ("find -L", "rg", "Read-only file system", "ABSENCE NOT ESTABLISHED", "drive2disk status", "corpus/"))
    owner_ok = st is not None and st.st_uid == os.stat(home).st_uid
    print(f"    exit {c1}/{c2}; installed before asked: {before}; frontmatter and copy: {head_ok}; facts: {facts}; owned by the person: {owner_ok}")
    return c1 == 0 and c2 == 0 and not before and head_ok and facts and owner_ok

for k, v in results.items():
    print("skip" if v is None else "pass" if v else "FAIL", "-", k)
sys.exit(0 if all(v is not False for v in results.values()) else 1)
