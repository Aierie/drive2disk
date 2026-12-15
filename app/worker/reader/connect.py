#!/usr/bin/env python3
"""Run by the one command (get.sh), as root. Trades the token for access to the folders and spaces it may use (Drive
folders read-only), mounts each, links it under ~/drive, and installs `drive2disk`. The token is sent only in a request
header (x-drive2disk-token) and is never written to disk: the machine keeps, per session, two keys it makes itself
(dsk_, root's: the guard's checks and giving the session back; dsv_, the person's: their `drive2disk status`), and
the service keeps only their hashes. A key speaks for its one session, under its token's rules.

Whose home: under sudo, the person who ran sudo (SUDO_UID), never HOME; root itself: root's home (see
drive2disk-cli.py _person). Nothing else from the caller's environment but the token is used, and Python runs isolated.

Where things live (see drive2disk-cli.py, which this loads and shares its code with): root keeps the session keys, its state,
logs, rclone's caches and the mount points in /var/lib/drive2disk/<uid>-<hash of the home's path> (`drive2disk
store`), which is root's and closed to everyone but the person, who may only pass through it. In the home,
~/drive/<folder> is a link to the mount point, and ~/drive/README.md, notices and ~/drive-unsaved are written as the
home's owner, never as root. Root reads nothing from the home.

Two ways to mount, chosen by what the machine can do:
  native: Archil's own client (needs /dev/fuse and Archil's mount servers on TCP 8100);
  s3:     rclone over Archil's S3 API with the session's keys (read-only unless the space is writable;
          needs /dev/fuse and HTTPS only).
DRIVE2DISK_ROUTE=native|s3 forces one (tests; root only, not through sudo).
"""
import fcntl, hashlib, http.client, importlib.machinery, importlib.util, json, os, re, secrets, shlex, shutil, socket, subprocess, sys, time, urllib.error, urllib.request

BASE = os.environ["DRIVE2DISK_BASE"].rstrip("/")
TOKEN = os.environ.pop("DRIVE2DISK_TOKEN", "")
CLI = os.environ.get("DRIVE2DISK_CLI") or ""
UNATTENDED = os.environ.get("DRIVE2DISK_UNATTENDED") == "1"   # the guard's own renewal: nobody is there to approve a pairing
REMOUNT = os.environ.get("DRIVE2DISK_REMOUNT") == "1"         # the guard's run to mount lost folders again
WAITING = os.environ.get("DRIVE2DISK_WAIT") == "1"            # the waiter: a pairing was shown; connect once it is approved
WAIT_FD = os.environ.get("DRIVE2DISK_WAIT_FD", "")             # the waiter: the pairing lock it was handed, already held


def load_cli(path):
    loader = importlib.machinery.SourceFileLoader("drive2disk_cli", path)
    spec = importlib.util.spec_from_loader("drive2disk_cli", loader)
    m = importlib.util.module_from_spec(spec)
    loader.exec_module(m)
    return m


ds = load_cli(CLI) if CLI else None      # also settles whose home this is, and replaces root's environment
HOME = ds.HOME if ds else ""
CONF = ds.CONF if ds else ""
DRIVE = ds.DRIVE if ds else ""
LOGS = os.path.join(CONF, "logs")
HELD = os.path.join(CONF, "sessions-held.json")   # sessions this machine named and does not use, until the service says they ended
UNUSED = os.path.join(CONF, "sessions-unused.json")   # the same, as an earlier version kept it (this token's only)
UA = "drive2disk/1"  # Cloudflare refuses Python's default user agent (error 1010)
UPDATING = "The service is being updated. Run the command again in five minutes; nothing on this machine was changed."
TID = None                # the token's id (not secret: it names the token's Archil users), from the first status answer
RENEW = False             # no token: renew this machine's access with the keys it holds (sudo drive2disk reconnect)
# Renewing, once the old mounts are down: the session this machine can still renew (the old one, or the new one once
# handed out). A failure that is not a refusal for good leaves it named in the state, so the guard keeps the machine
# and tries again (keep_renewing), instead of a state that names nothing and no guard.
FALLBACK = None
LIVE_KEY = None           # the held session the service said is live (renew_status): presented first
FINAL = ("revoked", "ended", "unknown", "key-stale", "session-ended", "key-unknown", "no-folders", "pair-again")
CANNOT = "Renewing by key did not work: "
CODE_SPENT = False        # this run's one-time code (dse_, or an approved pairing's dsp_) got a session: later attempts in the run (another route) go by key
PAIRING = os.path.join(CONF, "pairing.json")    # this machine's pairing secret (dsp_) and ID, root's, until it connects
WAIT_LOCK = os.path.join(CONF, "pairing.lock")  # the decision to pair: held by one run, or by the waiter it hands it to
WAIT_LOG = os.path.join(CONF, "pairing.log")    # what the waiter says (a run at a terminal shows it as it comes)
WAIT_EXIT = os.path.join(CONF, "pairing.exit")  # how the waiter ended (its exit code)
WAIT_EVERY = 3                                  # seconds between the waiter's questions
PAIR_FD = None                                  # this run's hold on WAIT_LOCK (take_pairing_lock), until handed over


def out(msg=""):
    print(msg, flush=True)


def fail(msg, code=1):
    if FALLBACK and ds is not None:
        try:
            keep_renewing()
            msg += ("\nThis machine keeps its access and tries again by itself every hour (`drive2disk status` shows it); "
                    "or run `sudo drive2disk reconnect` yourself later.")
        except Exception as e:                  # the message still goes out
            msg += f"\n(The automatic retry could not be set up: {e}.)"
    out(msg)
    sys.exit(code)


def keep_renewing():
    """A renewal failed after the old mounts went down, but not for good: the state names the session this machine can
    still renew, with nothing mounted and renew_pending, and a guard runs, which renews by itself (at most hourly)."""
    st = ds.read_state() or {}
    st.update({"base": BASE, "route": None, "session": FALLBACK["session"], "drive": DRIVE, "folders": [],
               "renew_pending": int(time.time())})
    st.pop("busy", None)
    if FALLBACK.get("expires_at"):
        st["expires_at"] = FALLBACK["expires_at"]
    ds.write_state(st)
    ds.start_guard(store_held=True)


class Refusal(Exception):
    def __init__(self, status, j):
        super().__init__(f"HTTP {status}")
        self.status, self.code, self.token_id, self.pairing = status, j.get("code"), j.get("token_id"), j.get("pairing")
        self.text = f"{j.get('error') or 'The service refused (HTTP %d).' % status} {j.get('next') or 'Try again in a minute.'}"


def request(method, path, body=None, token=None, key=None):
    """The service's answer; Refusal for an HTTP error, OSError (URLError) when it could not be reached. Sent with a
    session's key (dsk_; several, newest first, comma-separated, for a reconnect) when key is given, else with the
    token."""
    # No token at all: the network may add one (an environment secret injected by the egress proxy, e.g. a Claude Code
    # cloud environment's network secret): nothing is sent, and the service says if none arrived.
    auth = {"x-drive2disk-key": key} if key else {"x-drive2disk-token": token or TOKEN} if (token or TOKEN) else {}
    req = urllib.request.Request(BASE + path, method=method, data=None if body is None else json.dumps(body).encode(),
                                 headers={**auth, "content-type": "application/json", "user-agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read() or b"{}")
        except ValueError:
            j = {}
        raise Refusal(e.code, j if isinstance(j, dict) else {})


def call(method, path, body=None):
    try:
        return request(method, path, body)
    except Refusal as e:
        fail(e.text)
    except urllib.error.URLError as e:
        fail(f"Could not reach the service ({e.reason}). Check this machine's internet access, then run the command again.")


def sh(cmd, env=None, timeout=300):
    try:
        return subprocess.run(cmd, shell=isinstance(cmd, str), capture_output=True, text=True, env=env, timeout=timeout)
    except subprocess.TimeoutExpired as e:      # a hung unmount of a dead mount must not end the run half done
        return subprocess.CompletedProcess(cmd, 124, e.stdout or "", f"timed out after {timeout} s")


def private_write(path, text, mode=0o600, owner=None):
    """In root's folder, whole or not at all: a temporary file renamed over (the guard reads state.json any time)."""
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(tmp, mode)
    if owner is not None:
        os.chown(tmp, *owner)
    os.replace(tmp, path)


def legacy_found():
    """Before 2026-12-12 root mounted inside a home's ~/drive and kept its state in ~/.config/drivesearch; until
    2026-12-13 the program was called drivesearch and kept its mounts in /var/lib/drivesearch. This version reads
    nothing there: it looks only at the kernel's mount table and root's own processes, and says what to undo by hand:
    mounts root made (user_id=0) at <any home>/drive/<name> or under /var/lib/drivesearch, and guards holding a lock
    in a home or in /var/lib/drivesearch."""
    found = []
    try:
        with open("/proc/self/mounts") as m:
            for line in m:
                p = line.split()
                if len(p) < 4 or not p[2].startswith("fuse"):
                    continue
                pt = p[1].encode().decode("unicode_escape")
                if "user_id=0" in p[3].split(",") and (pt.startswith("/var/lib/drivesearch/")
                                                       or re.search(r"/drive/[^/]+$", pt) and not pt.startswith("/var/lib/drive2disk/")):
                    # quoted for the shell; a path with control characters is named, not given as a command
                    found.append(f"umount -l {shlex.quote(pt)}" if pt == ds.plain(pt) else f"a mount at {ds.plain(pt)!r} (unmount it by hand)")
    except OSError:
        pass
    for pid, argv in ds.root_procs():
        if argv[-1:] == ["guard"]:
            try:
                fds = [os.readlink(f"/proc/{pid}/fd/{fd}") for fd in os.listdir(f"/proc/{pid}/fd")]
            except OSError:
                continue
            if any(x.endswith("/.config/drivesearch/guard.lock") or x.startswith("/var/lib/drivesearch/") and x.endswith("/guard.lock")
                   for x in fds):
                found.append(f"kill {pid}")
    return found


def teardown(st):
    """Undo an earlier run's mounts (any route): end each client, unmount, keep what rclone had not confirmed, and
    remove this program's links and notices. Also any mount point left in the store by a run that never recorded it.
    Returns where unconfirmed files were copied, and anything left to say."""
    kept, notes = [], []
    for f in st.get("folders", []):
        if "mnt" not in f:
            continue
        ds.stop_client(f)
        if not ds.unmount(f["mnt"]):
            notes.append(f"{f['mnt']} could not be unmounted; run: umount -l {shlex.quote(f['mnt'])}")
        try:
            ds.as_user(ds._clear_name, f["dir"])
        except OSError:
            pass
    for sess in os.listdir(ds.MNT) if os.path.isdir(ds.MNT) else []:
        sd = os.path.join(ds.MNT, sess)
        for key in os.listdir(sd) if os.path.isdir(sd) and not os.path.islink(sd) else []:
            m = os.path.join(sd, key)
            if ds.is_mount(m):
                ds.stop_client({"mnt": m})
                if not ds.unmount(m):
                    notes.append(f"{m} could not be unmounted; run: umount -l {shlex.quote(m)}")
            try:
                os.rmdir(m)
            except OSError:
                pass
        try:
            os.rmdir(sd)
        except OSError:
            pass
    # Every cache left by an earlier mount (also ones a crashed run never recorded): kept for its owner, never uploaded.
    root = os.path.join(CONF, "rclone-cache")
    for sess in (os.listdir(root) if os.path.isdir(root) else []):
        for key in os.listdir(os.path.join(root, sess)):
            try:
                d = ds.rescue(os.path.join(root, sess, key), key)
                if d:
                    kept.append(d)
            except OSError as e:
                notes.append(f"Files rclone had not confirmed are kept in {os.path.join(root, sess, key)}; copying them to ~/drive-unsaved failed ({e}).")
        try:
            os.rmdir(os.path.join(root, sess))
        except OSError:
            pass
    return kept, notes


def safe_name(title, used):
    n = re.sub(r"[/\x00]", "-", title).strip().lstrip(".") or "folder"
    base, i = n, 2
    while n in used or n in ("README.md", "ACCESS-ENDED.txt", "RENEW-SOON.txt"):   # names this command and the guard write here
        n = f"{base} ({i})"
        i += 1
    used.add(n)
    return n


def install(pkgs):
    if shutil.which("apt-get"):
        apt = "apt-get -o DPkg::Lock::Timeout=300"   # another install may hold the package lock: wait for it
        r = sh(f"{apt} install -y {pkgs} >/dev/null 2>&1 || ({apt} update >/dev/null 2>&1 && {apt} install -y {pkgs} >/dev/null 2>&1)", timeout=600)
    elif shutil.which("dnf"):
        r = sh(f"dnf install -y {pkgs} >/dev/null 2>&1", timeout=600)
    elif shutil.which("apk"):
        r = sh(f"apk add --no-cache {pkgs} >/dev/null 2>&1", timeout=600)
    else:
        return False
    return r.returncode == 0


# ---------------------------------------------------------------- native (Archil client)

def native_ready():
    if not os.path.exists("/dev/fuse"):
        return False
    if not shutil.which("archil"):
        out("Installing the Archil client ...")
        sh("curl -fsSL https://archil.com/install | sh >/dev/null 2>&1", timeout=600)
    return bool(shutil.which("archil"))


def native_mount(f, region, mnt):
    """Mount with Archil's client. Returns (True, pid of the process serving the mount) or (False, why)."""
    logdir = os.path.join(LOGS, f["key"])
    shutil.rmtree(logdir, ignore_errors=True)
    os.makedirs(logdir, exist_ok=True)
    env = {**os.environ, "ARCHIL_MOUNT_TOKEN": f["mountToken"]}
    # A Drive folder is mounted read-only; a shared space the token may write is mounted shared (Archil's default:
    # any number of machines read and write at once).
    ro = [] if f.get("writable") else ["--read-only"]
    p = subprocess.Popen(["archil", "mount", f["disk"], mnt, "--region", region, *ro, "--log-dir", logdir, "-q"],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, text=True)
    t0 = time.time()
    while time.time() - t0 < 45:
        if ds.is_mount(mnt) and p.poll() is not None:
            return True, ds.client_of(mnt)
        logs = ""
        for root, _, files in os.walk(logdir):
            for fn in files:
                try:
                    logs += open(os.path.join(root, fn), errors="replace").read()
                except OSError:
                    pass
        if "Could not connect to mount server" in logs:
            p.kill()
            return False, "Archil's mount servers are not reachable from here (TCP 8100)"
        if p.poll() is not None and not ds.is_mount(mnt):
            return False, (p.stdout.read() or "").strip()[-300:]
        time.sleep(0.25)
    p.kill()
    return False, "the Archil client did not finish mounting in 45 s"


# ---------------------------------------------------------------- s3 (rclone)

def s3_ready():
    if not os.path.exists("/dev/fuse"):
        return False
    need = [p for p, b in (("rclone", "rclone"), ("fuse3", "fusermount3")) if not shutil.which(b)]
    if need:
        out(f"Installing {' '.join(need)} ...")
        install(" ".join(need))
    return bool(shutil.which("rclone")) and bool(shutil.which("fusermount3") or shutil.which("fusermount"))


def s3_mount(f, mnt, conf, session):
    """Mount with rclone. Returns (True, pid) or (False, why)."""
    env = dict(os.environ)
    extra = []
    ca = env.pop("AWS_CA_BUNDLE", None)          # some rclone builds refuse this variable; pass the file instead
    if ca and os.path.exists(ca):
        extra = ["--ca-cert", ca]
    log = os.path.join(LOGS, f"{f['key']}.log")
    # Started as its own session (as the Archil client is), not with --daemon: a --daemon rclone died when the shell
    # that ran the one command ended (measured on a fresh machine, 2026-12-11), leaving a dead mount behind.
    # Writable: rclone needs its write cache for editors (open, seek, rewrite); each file is uploaded a second after close.
    # Its own cache per mount (see drive2disk-cli.py rescue): never shared with an earlier mount's unsent files.
    cache = ds.cache_dir(session, f["key"])
    mode = ["--vfs-cache-mode", "writes", "--vfs-write-back", "1s", "--cache-dir", cache] if f.get("writable") else ["--read-only", "--vfs-cache-mode", "off"]
    # The person, not root, uses the mount: every file is shown as theirs and only theirs (S3 keeps no owners, so
    # teammates on other machines are never locked out of each other's files), and the kernel checks that.
    owner = ["--allow-other", "--default-permissions", "--uid", str(ds.OWNER_UID), "--gid", str(ds.OWNER_GID), "--umask", "077"]
    p = subprocess.Popen(["rclone", "mount", f"f-{f['key']}:{f['disk']}/", mnt, "--config", conf, *mode, *owner,
                          "--dir-cache-time", "10s", "--poll-interval", "0", "--attr-timeout", "1s",
                          # Archil's S3 ETag of a file written through its filesystem is not the file's MD5, so
                          # rclone's read check fails every such file ("corrupted on transfer"); TLS covers transit.
                          "--no-checksum",
                          "--log-file", log, "--log-level", "NOTICE"] + extra,
                         env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(120):
        if p.poll() is not None:
            break
        if ds.is_mount(mnt):
            time.sleep(1)
            if p.poll() is None and ds.is_mount(mnt):
                return True, p.pid
        time.sleep(0.25)
    rc = p.poll()
    if rc is None:
        p.kill()
    tail = ""
    try:
        tail = open(log, errors="replace").read()[-300:]
    except OSError:
        pass
    return False, f"rclone exit {rc}: {tail.strip()}"[-300:]


def undo(mounted):
    """Take down mounts this run made (a failed route, or a failure part way)."""
    for m in mounted:
        ds.stop_client(m)
        ds.unmount(m["mnt"])
        try:
            os.rmdir(m["mnt"])
        except OSError:
            pass


def free_name(title, used):
    """A name under ~/drive for this folder: free, or holding only this program's own link or notice (cleared)."""
    err = None
    for _ in range(50):
        n = safe_name(title, used)
        try:
            if ds.as_user(ds._clear_name, os.path.join(DRIVE, n)):
                return n
        except OSError as e:
            err = e
    raise OSError(f"no free name for {title} under {DRIVE} ({err})")


# ---------------------------------------------------------------- main

def my_keys(held):
    """This machine's keyed sessions of its token, newest first."""
    return sorted([h for h in held if "k" in h and (TID is None or h.get("tid") == TID)], key=lambda h: h.get("at", 0), reverse=True)


def renew_status(held):
    """With no token: what the service says about this machine's keys, newest first. The first live session's answer,
    else the first answer at all (its sessions ended: the reconnect then finds out why, and ends a copy's session if
    one was used). A refusal that means the token is gone, or no key known, stops here, before anything is taken
    down."""
    first, why = None, None
    # Every key held, not only the 4 presented: the live one may be behind newer attempts whose answers were lost,
    # and is then presented first (connect_as).
    for h in my_keys(held):
        try:
            a = request("GET", "/r/status", key=h["k"])
        except Refusal as e:
            why = why or e
            continue
        except urllib.error.URLError as e:
            fail(f"Could not reach the service ({e.reason}). Check this machine's internet access, then run `sudo drive2disk reconnect` again.")
        global LIVE_KEY
        if a.get("session") == "live":
            LIVE_KEY = h["s"]
            return a
        if a.get("ended_reason") == "expired" and LIVE_KEY is None:
            LIVE_KEY = h["s"]                    # ran out, but renewable: what this renewal renews
        first = first or a
    if first:
        return first
    if why and why.code not in ("revoked", "ended", "unknown", "no-folders", "key-unknown"):
        fail(f"The service could not answer ({why.text}) Nothing on this machine was changed; run `sudo drive2disk reconnect` again later.")
    fail(CANNOT + (why.text if why else "this machine holds no key. Run the one command from the admin page again."))


def main():
    global TOKEN, TID, RENEW
    if not TOKEN and ds is not None and os.geteuid() == 0:
        # Whether to pair, collect a pairing or renew by key is decided by one run at a time: the one holding the
        # pairing lock, or the waiter it was handed to. Any other run sends nothing (the guard's own runs, which never
        # pair, go by the store's lock).
        if not WAITING and not UNATTENDED and not REMOUNT and not take_pairing_lock():
            somebody_pairs()
        pairing = load_pairing()
        if WAITING and not pairing:              # handed the lock with nothing to wait on: never renew or pair here
            fail("This machine has no pairing to wait for. Run the command again on this machine.", 3)
        if pairing:
            TOKEN = pairing["secret"]            # a pairing this machine asked for: approved by now, or the service says not yet
        elif any("k" in h for h in load_held(None)):
            RENEW = True                         # keys, no token: renew with them
        else:
            TOKEN = read_token() or ""           # a machine set up before keys: root's copy, once, to move to keys
    if not TOKEN and not RENEW and os.geteuid() != 0:
        fail("No token was given. Copy the whole command from the admin page.", 2)
    if ds is None:
        fail("This command needs the drive2disk program next to it (DRIVE2DISK_CLI). Copy the whole command from the admin page.", 2)
    if os.geteuid() != 0:
        fail("Mounting needs root. Run the command as root (or with sudo).", 2)
    st = renew_status(load_held(None)) if RENEW else first_status()
    # A session approved for one session (keep connected unticked): while it lasts its key re-keys it (mounts again, same end); once it has run
    # out or ended, this machine asks to be paired again.
    lasting = st.get("session") == "live" and not st.get("ended_reason") and (st.get("expires_in_s") or 0) > 0
    # ...unless its session was renewed elsewhere: another holder of this machine's key re-keyed it. Then the key is
    # presented anyway, so the service sees the stale key and ends the copy's session too (key-stale), instead of
    # this machine quietly pairing again and leaving the copy in place (the reviewer, credential review: defect 1).
    copied = st.get("session") == "ended" and st.get("ended_reason") == "renewed"
    if RENEW and st.get("renews") is False and not lasting and not copied:
        start_pairing("This machine's access was approved for one session, which its key does not renew.")
    # Shared by email and ended by the person or the admin: its key will never renew it again, so it pairs again (the
    # person decides in their browser), instead of a refusal that sends them to an admin command they never had.
    if RENEW and st.get("access") == "grant" and st.get("session") == "ended" and st.get("ended_reason") in ("owner", "admin"):
        start_pairing({"owner": "You ended this machine's access on your drive2disk page.",
                       "admin": "The admin ended this machine's access."}[st["ended_reason"]])
    # A service from before keys would hand out sessions this machine could not keep without the token: stop here,
    # before anything is taken down.
    if st.get("keys") != 1 or not isinstance(st.get("token_id"), str):
        fail(UPDATING)
    TID = st["token_id"]
    who = "the admin token (every folder)" if st["kind"] == "admin" else ds.who_has(st)
    out(f"Access: {who}. Folders: {', '.join(f['title'] for f in st['folders']) or 'none'}.")
    if not st["folders"]:
        fail("This token has no folders. Ask the admin for a token with the folders you need.")

    left = legacy_found()
    if left:
        fail("An earlier version of this command is still mounted or running here. Undo it first, as root, then run "
             "the command again:\n  " + "\n  ".join(left), 2)

    # Root's own folder, closed to everyone but the person (who may only pass through); the mount points live in it.
    notes = [n for n in [ds.prepare_store()] if n]
    with ds.store_locked():                  # one run, or one guard check, at a time (drive2disk-cli.py store_locked)
        if REMOUNT:
            # The guard decided before this run got the lock: a run of the person's own, or the folders coming back,
            # may have settled it since. Mounting again tears every folder down first, so only while still needed.
            cur = ds.read_state() or {}
            ok_now = any(ds.lost(f) for f in cur.get("folders", [])) and not any(not ds.lost(f) for f in ds.watched(cur))
            if not ok_now:
                out("Nothing to mount again (the folders are mounted, or a space you write to is in use).")
                ds.remount_clear()
                return
        run(st, notes)


def first_status():
    """The token's /r/status. A one-time code this machine already spent (its run stopped after the service handed
    the session out, before the answer arrived) is not used again: the keys this machine recorded for that session
    renew it, as `sudo drive2disk reconnect` would."""
    global TOKEN, TID, RENEW
    if WAITING:                                  # every question the waiter asks, the first included, outlasts trouble
        return wait_for_approval(load_pairing() or {})
    try:
        return request("GET", "/r/status")
    except Refusal as e:
        if e.code == "enrol-used" and isinstance(e.token_id, str) and any("k" in h and h.get("tid") == e.token_id for h in load_held(None)):
            out("This code was already used here; renewing with this machine's own keys instead.")
            if TOKEN.startswith("dsp_"):
                drop_pairing()
            TOKEN, TID, RENEW = "", e.token_id, True
            return renew_status(load_held(None))
        if e.code == "pair-pending":
            pairing = load_pairing() or {}
            if WAITING:
                return wait_for_approval(pairing)
            pending_message(e.pairing or pairing.get("pairing") or "?", pairing.get("approve_by"))
            hand_to_waiter()
        if TOKEN.startswith("dsp_") and e.code in ("pair-expired", "unknown", "enrol-expired", "enrol-used"):
            drop_pairing()
            if WAITING:
                fail(e.text.split(". ")[0] + ". Run the command again on this machine for a new pairing ID.", 3)
            start_pairing(e.text.split(". ")[0] + ".")
        if e.code == "missing" and not TOKEN:
            start_pairing()
        fail(e.text)
    except urllib.error.URLError as e:
        fail(f"Could not reach the service ({e.reason}). Check this machine's internet access, then run the command again.")


def load_pairing():
    """The pairing this machine asked for (root's file), while it may still be approved and collected."""
    try:
        p = json.load(open(PAIRING))
    except (OSError, ValueError):
        return None
    if isinstance(p, dict) and p.get("base") == BASE and isinstance(p.get("secret"), str) and p["secret"].startswith("dsp_") \
            and isinstance(p.get("pairing"), str) and isinstance(p.get("until"), (int, float)) and p["until"] > time.time():
        return p
    return None


def drop_pairing():
    try:
        os.remove(PAIRING)
    except OSError:
        pass


def wait_for_approval(pairing):
    """The waiter: ask every few seconds until the pairing is approved, then go on as a run that was given it. Gives
    up when the time to approve it has passed (the service then says so, and this ends)."""
    until = pairing.get("approve_by") or time.time() + 600
    while True:
        time.sleep(WAIT_EVERY)
        try:
            st = request("GET", "/r/status")
            out("Approved. Connecting...")
            return st
        except Refusal as e:
            late = time.time() > until + 60
            if e.code == "pair-pending" and not late:
                continue
            if e.code in ("pair-pending", "pair-expired", "unknown", "enrol-expired"):
                drop_pairing()
                why = f"Pairing {pairing.get('pairing')} was not approved in time." if e.code == "pair-pending" else e.text.split(". ")[0] + "."
                fail(why + " Run the command again on this machine for a new pairing ID.", 3)
            if (not e.code or e.status >= 500 or e.status == 429) and not late:
                continue                         # the service's trouble (or a proxy's page), not its answer: ask again
            raise
        except (OSError, ValueError, http.client.HTTPException) as e:
            # Unreachable, cut off mid-answer, or an answer that was not JSON: ask again until the time is up.
            if time.time() > until + 60:
                fail(f"Could not reach the service ({e}) while waiting for the approval. Run the command again on this machine.")


def take_pairing_lock():
    """Take the decision to pair for this run: the lock on WAIT_LOCK, held from "is there a pairing?" until this run
    ends, or handed to the waiter it starts (spawn_waiter), which holds it until it ends. A lock, not the process list:
    it cannot be faked by naming a process, and it goes with its holder however that ends. False: another run of the
    command, or the waiter, holds it."""
    global PAIR_FD
    if PAIR_FD is not None:
        return True
    ds.prepare_store()                           # a machine's first run: root's folder does not exist yet
    fd = os.open(WAIT_LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return False
    PAIR_FD = fd
    for p in (WAIT_EXIT, WAIT_LOG):              # what an earlier holder said is not this run's
        try:
            os.remove(p)
        except OSError:
            pass
    return True


def somebody_pairs():
    """Another run of this command, or the waiter, decides for this machine now: nothing is sent. Says which pairing
    it waits on (the holder may be between asking the service for it and writing it down) and, at a terminal, shows
    what the waiter says until it ends. Exits."""
    pairing = None
    for _ in range(10):
        pairing = load_pairing()
        if pairing or not waiter_running():
            break
        time.sleep(0.5)
    if pairing:
        out(f"This machine is waiting for pairing {pairing['pairing']} to be approved, and connects by itself once it is.")
        pending_message(pairing["pairing"], pairing.get("approve_by"))
        follow_or_leave()
    if not waiter_running():
        fail("Another run of this command here has just finished. Run it again to see where this machine stands.", 3)
    out("Another run of this command is connecting this machine right now: `drive2disk status` shows when it is done.")
    sys.exit(3)


def waiter_running():
    """Whether a run or the waiter holds the pairing lock (take_pairing_lock): taking it here, and letting go at once,
    means nobody holds it."""
    try:
        fd = os.open(WAIT_LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def hand_to_waiter():
    """After the pairing ID is shown: a waiter on this machine connects as soon as the person approves it, so nobody
    has to run the command again. At a terminal this run shows the waiter's progress; otherwise (an agent's tool,
    a script) it ends at once with code 3, and the machine still connects by itself."""
    if UNATTENDED:
        sys.exit(3)
    if not take_pairing_lock():                  # held already by every run that gets here; never two waiters
        somebody_pairs()
    try:
        mine = spawn_waiter()
    except OSError as e:
        out(f"(This machine could not wait by itself ({e}): run the same command again here once it is approved.)")
        sys.exit(3)
    follow_or_leave(mine)


def spawn_waiter():
    """Start the waiter: this program again, root's, in its own session (it outlives this run), whose home and store
    passed explicitly (this process's environment was replaced at start). It is handed this run's hold on the pairing
    lock (the same open file, so held without a moment free) and this run lets go of its own. Returns its Popen."""
    global PAIR_FD
    env = {**ds.guard_command(os.path.join(CONF, "drive2disk"))[1], "DRIVE2DISK_BASE": BASE, "DRIVE2DISK_CLI": CLI, "DRIVE2DISK_WAIT": "1",
           "DRIVE2DISK_WAIT_FD": str(PAIR_FD), **({"DRIVE2DISK_ROUTE": ds.ROUTE} if ds.ROUTE else {})}
    with open(WAIT_LOG, "w") as lg:
        p = subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__)], stdin=subprocess.DEVNULL, stdout=lg,
                             stderr=subprocess.STDOUT, start_new_session=True, env=env, cwd="/", pass_fds=(PAIR_FD,))
    os.close(PAIR_FD)
    PAIR_FD = None
    return p


def follow_or_leave(mine=None):
    """At a terminal: show what the waiter says until it ends, and end the same way. Otherwise: end now (code 3).
    The waiter this run started is watched as its child (mine); one an earlier run started, by its lock, and it
    counts as gone only when two looks a second apart both find the lock free."""
    if not sys.stdout.isatty():
        out("This machine connects by itself as soon as it is approved: `ls ~/drive` or `drive2disk status` shows when.")
        sys.exit(3)
    out("\nWaiting for the approval... (Ctrl-C stops watching here; the machine still connects by itself.)")
    seen, missed = 0, 0
    try:
        while True:
            if mine is not None:
                alive = mine.poll() is None
            else:
                missed = 0 if waiter_running() else missed + 1
                alive = missed < 2
            try:
                with open(WAIT_LOG, "rb") as lg:
                    lg.seek(seen)
                    chunk = lg.read()
                    seen += len(chunk)
                if chunk:
                    sys.stdout.write(chunk.decode(errors="replace"))
                    sys.stdout.flush()
            except OSError:
                pass
            if not alive:
                try:
                    sys.exit(int(open(WAIT_EXIT).read().strip()))
                except (OSError, ValueError):
                    pass
                if mine is not None and mine.returncode is not None:
                    sys.exit(mine.returncode)
                out("The run this watched has ended: `drive2disk status` shows where this machine stands.")
                sys.exit(3)
            time.sleep(1)
    except KeyboardInterrupt:
        out("\nStopped watching. The machine still connects by itself once it is approved.")
        sys.exit(3)


def pending_message(pid, until=None):
    mins = int((until - time.time()) // 60) if until else 0
    left = ("; approve it within " + (f"{mins} minutes" if mins > 1 else "a minute" if mins == 1 else "less than a minute")) if until and until > time.time() else ""
    out(f"""
  Pairing ID: {pid}   (this machine: {socket.gethostname()[:40]}{left})

Approve it in your browser:
  {BASE}/me?pair={pid}
(an agent with the drive2disk MCP server can give you this link; only you can approve it). There you choose the
folders and whether this machine stays connected. It connects by itself once you approve it.
The ID is not a secret: only this machine, which holds its own secret, can use it.""")


def start_pairing(why=""):
    """No token reached the service: this machine makes its own secret (dsp_), keeps it in root's folder, and registers
    only its hash. The service answers with a short pairing ID for the person to approve in their browser. Exits."""
    if UNATTENDED:
        fail((why + " " if why else "") + "A person must approve a new pairing in their browser: run the one command again on this machine.")
    if WAITING:                                  # never a pairing nobody is shown
        fail((why + " " if why else "") + "Run the command again on this machine for a new pairing ID.", 3)
    secret = "dsp_" + secrets.token_urlsafe(32)
    try:
        r = request("POST", "/r/pair", {"hash": hashlib.sha256(secret.encode()).hexdigest(), "label": socket.gethostname()[:40]})
    except Refusal as e:
        fail(e.text)
    except urllib.error.URLError as e:
        fail(f"Could not reach the service ({e.reason}). Check this machine's internet access, then run the command again.")
    pid = r.get("pairing")
    if not isinstance(pid, str):
        fail(UPDATING)
    # Long enough to be approved and then collected (the service allows 15 minutes after the approval).
    approve_by = int(time.time()) + int(r.get("expires_in_s") or 600)
    ds.prepare_store()                           # a machine's first run: root's folder does not exist yet
    ds.private_json(PAIRING, {"base": BASE, "secret": secret, "pairing": pid, "approve_by": approve_by, "until": approve_by + 15 * 60})
    out((why + "\n" if why else "") + "No drive2disk token reached the service, so this machine asks to be paired.")
    pending_message(pid, approve_by)
    out(f"(Machines that must connect with nobody there can use an environment token instead: see {BASE}/me.)")
    hand_to_waiter()


def read_token():
    """The token a run from before keys left: root's copy only (the person's copy is theirs to change, and root never
    reads it). Deleted, with the person's, once this machine holds a keyed session."""
    try:
        return open(os.path.join(CONF, "guard-token")).read().strip() or None
    except OSError:
        return None


def install_program(dest):
    """Copy drive2disk to dest, root's, with a first line that runs it with this Python, isolated (-I): run as root
    (sudo drive2disk ...), it must not load anything from the caller's home or environment."""
    text = open(CLI).read().split("\n", 1)[1]
    tmp = f"{dest}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o755)
    with os.fdopen(fd, "w") as fh:
        fh.write(f"#!{os.path.realpath(sys.executable)} -I\n{text}")
    os.chown(tmp, 0, 0)
    os.chmod(tmp, 0o755)
    os.replace(tmp, dest)


def load_held(old_token):
    """Every session this machine named and the service has not said ended, the one in use included: {"s", "k", "v",
    "at", "tid"} (its keys, when it was named, its token's id), or {"t", "s"} from before keys (with the token itself;
    these go as the machine moves to keys). An earlier version's list (sessions-unused.json) is taken in."""
    held = []
    try:
        v = json.load(open(HELD))
        held = [x for x in v if isinstance(x, dict) and isinstance(x.get("s"), str) and (isinstance(x.get("t"), str) or isinstance(x.get("k"), str))] if isinstance(v, list) else []
    except (OSError, ValueError):
        pass
    try:
        v = json.load(open(UNUSED))
        if old_token and isinstance(v, list):
            held += [{"t": old_token, "s": x} for x in v if isinstance(x, str)]
        os.remove(UNUSED)
    except (OSError, ValueError):
        pass
    return held


def owner(h):
    """Whose session: this run's token's (ours), or another's."""
    return h.get("tid") == TID if "k" in h else h.get("t") == TOKEN


def save_held(held):
    out, seen = [], set()
    for h in held:
        if (h.get("t"), h["s"]) not in seen:
            seen.add((h.get("t"), h["s"]))
            out.append(h)
    held[:] = out
    ds.private_json(HELD, out)


def forget(held, ended, ours=True, entries=None):
    """Drop the sessions the service listed as ended: of this run's token (ours), or exactly the entries given."""
    gone = set(ended or [])
    held[:] = [h for h in held if not (h["s"] in gone and (h in entries if entries is not None else owner(h) == ours))]
    save_held(held)


KEY_UNKNOWN_FORGET_S = 3600   # a key the service never recorded: its connect never arrived, and one cannot be on its way this long


def release(held, ours=False):
    """Give back held sessions at the service and forget those it says hold nothing: this token's (ours: by the token,
    which also ends names whose connect has not arrived yet), or every other token's (each by its own key; from
    before keys, by the token kept with it). A token the service has ended holds nothing at all. Other errors keep
    them, for the next run."""
    for t in sorted({h["t"] for h in held if "k" not in h and owner(h) == ours}):
        es = [h for h in held if h.get("t") == t and "k" not in h]
        try:
            forget(held, request("POST", "/r/release", {"sessions": [h["s"] for h in es]}, token=t).get("ended"), entries=es)
        except Refusal as e:
            if e.code in ("revoked", "ended", "unknown"):
                forget(held, [h["s"] for h in es], entries=es)
        except (OSError, ValueError):
            pass
    keyed = [h for h in held if "k" in h and owner(h) == ours]
    if ours and keyed:
        try:
            forget(held, request("POST", "/r/release", {"sessions": [h["s"] for h in keyed]}).get("ended"), entries=keyed)
            return
        except (OSError, ValueError):
            return
        except Refusal as e:
            # A one-time code releases nothing (it only connects): each session goes by its own key instead.
            if e.code != "enrol-code":
                return
            keyed = [h for h in held if "k" in h and owner(h) == ours]
    for h in keyed:
        try:
            forget(held, request("POST", "/r/release", {"sessions": [h["s"]]}, key=h["k"]).get("ended"), entries=[h])
        except Refusal as e:
            if e.code in ("revoked", "ended", "unknown") or (e.code == "key-unknown" and time.time() - h.get("at", 0) > KEY_UNKNOWN_FORGET_S):
                forget(held, [h["s"]], entries=[h])
        except (OSError, ValueError):
            pass


def connect_as(route, held):
    """Ask for access with a session this machine names, recorded in held before the request leaves: if the answer is
    lost, the next run still ends it. Each attempt names a new one, and replaces every other this token holds."""
    global FALLBACK, CODE_SPENT
    raced = False
    for attempt in range(3):
        s = secrets.token_hex(4)
        # With no token, the keys this machine holds, newest first (before the new one is added).
        # The live one (renew_status) first: attempts whose answers were lost cannot push it out of the 4.
        ks = my_keys(held)
        ks = [h for h in ks if h["s"] == LIVE_KEY] + [h for h in ks if h["s"] != LIVE_KEY]
        present = ",".join(h["k"] for h in ks[:4]) if RENEW or CODE_SPENT else None
        # The keys are made here and recorded before the request leaves; the service is sent only their hashes.
        k, v = "dsk_" + secrets.token_urlsafe(32), "dsv_" + secrets.token_urlsafe(32)
        held.append({"s": s, "k": k, "v": v, "at": int(time.time()), "tid": TID})
        save_held(held)
        replaces = [h["s"] for h in held if owner(h) and h["s"] != s]
        body = {"route": route, "session": s, "replaces": replaces, "key_hash": hashlib.sha256(k.encode()).hexdigest(),
                "view_hash": hashlib.sha256(v.encode()).hexdigest(), "label": socket.gethostname()[:40]}
        try:
            grant = request("POST", "/r/connect", body, key=present)
        except Refusal as e:
            # A coded refusal (the service's own answer, any code): this attempt was never handed out and never will
            # be, so its keys speak for nothing. Drop it, or attempts like it push the keys that still renew out of the
            # 4 presented. A refusal with no code (a proxy's error page) may hide a commit: kept.
            if e.code:
                forget(held, [s], entries=[h for h in held if h["s"] == s])
            if e.code in ("session-used", "renew-raced"):
                # renew-raced: another request of this machine's (an earlier run still on its way) changed its access,
                # or is still being answered. Wait a little for it, then ask with the keys held now.
                if e.code == "renew-raced":
                    raced = True
                    time.sleep(2 * (attempt + 1))
                continue
            if RENEW:                            # its live session, if any, stays held: it is what renews next time
                if e.code in FINAL:
                    FALLBACK = None              # refused for good: nothing to retry
                    # Nothing is mounted now and no session is named: the person's key must not keep asking about the
                    # old session either, or the person and root are told different things.
                    try:
                        os.remove(os.path.join(CONF, "view-key"))
                    except OSError:
                        pass
                    # ...and both are told why, by `drive2disk status`, from the state (a connect that works writes a
                    # new state without it).
                    try:
                        cur = ds.read_state() or {}
                        cur["ended_note"] = CANNOT + e.text
                        ds.write_state(cur)
                    except (OSError, ValueError):
                        pass
                    fail(CANNOT + e.text)
                fail("The service could not renew this machine's access now: " + e.text)
            release(held, ours=True)
            fail(e.text)
        except urllib.error.URLError as e:
            fail(f"Could not reach the service ({e.reason}). Check this machine's internet access, then run the command again.")
        if grant.get("session") != s:
            fail("The service answered for another session than this machine asked for. Run the command again; if this repeats, ask the admin.")
        if TOKEN.startswith(("dse_", "dsp_")):   # spent now: the session's keys stand in for it from here on
            CODE_SPENT = True
            if TOKEN.startswith("dsp_"):
                drop_pairing()
        if RENEW:                                # handed out: the old session is renewed (ended); this one is what renews now
            FALLBACK = {"session": s, "expires_at": grant.get("expires_at")}
        forget(held, grant.get("ended"))
        if not grant.get("keyed"):           # its keys were not recorded: it could not be kept without the token
            release(held, ours=True)
            fail("The service is being updated. Run the command again in five minutes to mount the folders again.")
        bad = grant_problem(grant, route)
        if bad:                              # never used as root: names go into paths and rclone.conf (D2D-03)
            release(held, ours=True)
            fail(f"The service's answer was not in the expected form ({bad}), so nothing was mounted. Ask the admin.")
        for f in grant["folders"]:           # titles are Drive folder names: printed, so no terminal control characters
            f["title"] = ds.plain(f.get("title", ""))[:200]
        return grant
    if raced:
        fail("An earlier request from this machine was still being answered. Run `sudo drive2disk reconnect` again in a minute.")
    fail("The service refused three new session names. Run the command again.")


FOLDER_KEY = re.compile(r"[a-z0-9][a-z0-9-]{0,51}")          # names.ts: FOLDER_KEY_RE, FOLDER_KEY_MAX
DISK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")
REGION = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
SECRET = re.compile(r"[\x21-\x7e]{1,4096}")                     # printable, no spaces, quotes are harmless in rclone.conf
ENDPOINT = re.compile(r"https://[A-Za-z0-9.-]{1,253}(:[0-9]{1,5})?(/[\x21-\x7e]*)?")


def grant_problem(grant, route):
    """What in the service's answer this program, as root, will not use, or None. Every name that becomes part of a
    path or of rclone.conf must be a plain name: a key like "../x" or "/etc/cron.d", or a newline in a value, is
    refused here rather than trusted (a fault or compromise of the service must not become root on the machine)."""
    fs = grant.get("folders")
    if not isinstance(fs, list):
        return "folders"
    if route == "native" and fs and not REGION.fullmatch(str(grant.get("region", ""))):   # used only to mount
        return "region"
    seen = set()
    for f in fs:
        if not isinstance(f, dict):
            return "folder"
        key = f.get("key")
        if not isinstance(key, str) or not FOLDER_KEY.fullmatch(key) or key in seen:
            return "folder key"
        seen.add(key)
        if not isinstance(f.get("disk"), str) or not DISK_ID.fullmatch(f["disk"]):
            return f"disk of {key}"
        if not isinstance(f.get("title", ""), str):
            return f"title of {key}"
        if route == "s3":
            s3 = f.get("s3")
            if not isinstance(s3, dict) or not ENDPOINT.fullmatch(str(s3.get("endpoint", ""))) \
                    or not SECRET.fullmatch(str(s3.get("accessKeyId", ""))) or not SECRET.fullmatch(str(s3.get("secretAccessKey", ""))):
                return f"S3 settings of {key}"
        elif not SECRET.fullmatch(str(f.get("mountToken", ""))):
            return f"mount token of {key}"
    return None


def install_connect(dest):
    """This program, in root's folder, for `sudo drive2disk reconnect` (run with -I, as root)."""
    tmp = f"{dest}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o700)
    with os.fdopen(fd, "w") as fh:
        fh.write(open(os.path.abspath(__file__)).read())
    os.chown(tmp, 0, 0)
    os.chmod(tmp, 0o700)
    os.replace(tmp, dest)


def run(st, notes):
    # Our own copy of drive2disk, in root's folder, and the guard ended: every guard runs the copy that its run
    # installed, and this run starts its own at the end (drive2disk-cli.py start_guard).
    install_program(os.path.join(CONF, "drive2disk"))
    install_connect(os.path.join(CONF, "connect.py"))
    ds.stop_guards()

    # An earlier run's mounts go first (also when the token is a different one).
    old = (ds.read_state() if os.path.exists(os.path.join(CONF, "state.json")) else None) or {}
    old_token = read_token()
    held = load_held(old_token)
    if old.get("session") and old_token and not any(h["s"] == old["session"] for h in held):
        held.append({"t": old_token, "s": old["session"]})      # a run from before keys: its session, with its token
    save_held(held)
    kept, more = teardown(old)
    notes += more
    # From here the state says what is true: nothing mounted, no session in use (the old one is held, to be ended).
    # If this run fails, no guard cuts a folder by an old state's name.
    ds.write_state({"base": BASE, "route": None, "kind": st["kind"], "name": st["name"], "access": st.get("access"), "session": None, "drive": DRIVE, "folders": [],
                    "busy": {"pid": os.getpid(), "since": int(time.time())}})
    global FALLBACK
    if RENEW and LIVE_KEY:                       # renewing a live session: until a new one is handed out, it is the one
        FALLBACK = {"session": LIVE_KEY, "expires_at": old.get("expires_at") if old.get("session") == LIVE_KEY else None}
    # Sessions of another token this machine used before: given back now (this token cannot end them).
    release(held, ours=False)

    if not os.path.exists("/dev/fuse"):
        fail("This machine has no FUSE device (/dev/fuse), so the folders cannot be mounted here. "
             "Run the command on a machine or container that has FUSE (most Linux VMs do; for Docker add --device /dev/fuse --cap-add SYS_ADMIN).")

    # Archil's own client keeps each file's owner on the disk, and a space's top folder is root's: there, only root
    # could save (measured 2026-12-12), and people on other machines have other user ids. So a person who is not root
    # and may write a space gets rclone, which shows every file as theirs; anyone else gets the native client first.
    writer = any(f.get("kind") == "space" and f.get("writable") for f in st["folders"])
    forced = ds.ROUTE
    routes = [forced] if forced in ("native", "s3") else ["s3", "native"] if writer and ds.OWNER_UID != 0 else ["native", "s3"]
    done, why = None, []
    for route in routes:
        if route == "native" and not native_ready():
            why.append("native: no Archil client")
            continue
        if route == "s3" and not s3_ready():
            why.append("s3: rclone or FUSE tools could not be installed")
            continue
        grant = connect_as(route, held)                         # a later attempt ends this one (replaces)
        mnt_root = os.path.join(ds.MNT, re.sub(r"[^A-Za-z0-9_-]", "_", grant["session"]))
        os.makedirs(mnt_root, mode=0o711, exist_ok=True)
        conf = os.path.join(CONF, "rclone.conf")
        if route == "s3":
            lines = []
            for f in grant["folders"]:
                s = f["s3"]
                # list_version = 2: Archil's S3 endpoint ignores ListObjects v1's Marker (and v2's StartAfter) and sends the
                # first page again, so rclone's default v1 listing never ends on a folder of more than 1,000 entries.
                # v2 continuation tokens work (results/readpath.md, listing finding).
                lines += [f"[f-{f['key']}]", "type = s3", "provider = Other", f"endpoint = {s['endpoint']}", f"access_key_id = {s['accessKeyId']}",
                          f"secret_access_key = {s['secretAccessKey']}", "force_path_style = true", "region = us-east-1", "list_version = 2", ""]
            private_write(conf, "\n".join(lines))
        mounted, ok = [], True
        try:
            for f in grant["folders"]:
                mnt = os.path.join(mnt_root, f["key"])
                os.makedirs(mnt, mode=0o755, exist_ok=True)
                good, res = native_mount(f, grant["region"], mnt) if route == "native" else s3_mount(f, mnt, conf, grant["session"])
                if not good:
                    why.append(f"{route}: {res}")
                    ok = False
                    break
                mounted.append({"title": f["title"], "key": f["key"], "mnt": mnt, "pid": res, "pid_start": ds.started(res) if res else None,
                                "ready": f["ready"], "kind": f.get("kind", "drive"), "writable": bool(f.get("writable"))})
        except BaseException:
            undo(mounted + [{"mnt": os.path.join(mnt_root, g["key"])} for g in grant["folders"]])
            raise
        if ok:
            done = (route, grant, mounted)
            break
        undo(mounted + [{"mnt": os.path.join(mnt_root, g["key"])} for g in grant["folders"]])
    if not done:
        if not RENEW:                            # renewing, the new session stays held: the next reconnect renews it
            release(held, ours=True)
        fail("Could not mount the folders on this machine: " + "; ".join(why) + ". "
             "If this machine blocks outbound connections, allow HTTPS to the service and to *.archil.com, then run the command again.")
    route, grant, mounted = done

    # Names under ~/drive, chosen and cleared as the home's owner.
    used = set()
    for m in mounted:
        m["dir"] = os.path.join(DRIVE, free_name(m["title"], used))

    # No token on disk: the session in use keeps its entry in sessions-held.json (root's: its dsk_ key is the guard's),
    # and the person gets their own key, which can only ask about this session. A token a run from before keys left
    # goes now.
    mine = next(h for h in held if h["s"] == grant["session"] and "k" in h)
    private_write(os.path.join(CONF, "view-key"), mine["v"], 0o600, owner=(ds.OWNER_UID, ds.OWNER_GID))
    for name in ("token", "guard-token"):
        try:
            os.remove(os.path.join(CONF, name))
        except FileNotFoundError:
            pass
    now = {"base": BASE, "route": route, "kind": grant["kind"], "name": grant["name"], "access": grant.get("access"), "session": grant["session"], "drive": DRIVE, "folders": mounted,
           **({"expires_at": grant["expires_at"]} if grant.get("expires_at") else {}), **({"renews": False} if grant.get("renews") is False else {})}
    ds.write_state(now)
    FALLBACK = None
    if mounted:
        ds.remount_clear()                       # the guard's next loss is mounted again at once

    # The guard before the links: a writable space is put where the person works only once something is watching it.
    unguarded = []
    if ds.guarded(now) and not ds.start_guard(store_held=True):
        unguarded = [m for m in mounted if m["kind"] == "space" and m["writable"]]
        undo(unguarded)
        mounted = [m for m in mounted if m not in unguarded]
        now["folders"] = mounted
        ds.write_state(now)

    for m in mounted:
        ds.as_user(ds._link, m["dir"], m["mnt"])
    # Once ~/drive exists (a first connect makes it with the links): a renewed session's RENEW-SOON.txt goes, and one
    # whose life is already short gets it.
    ds.renew_note(now, grant.get("expires_in_s"))
    # Every folder of the last run is mounted again or gone from the token, and its notice was cleared with its name:
    # an ACCESS-ENDED.txt left from before would tell a working machine that its access ended.
    try:
        ds.as_user(ds._remove_note, os.path.join(DRIVE, "ACCESS-ENDED.txt"))
    except OSError:
        pass

    path_cmd = "drive2disk"
    try:
        install_program("/usr/local/bin/drive2disk")
    except OSError:
        path_cmd = os.path.join(CONF, "drive2disk")

    readme = f"""# Drive folders and shared spaces

Each Drive folder here is a read-only copy of a Google Drive folder, kept in sync by the service. Each shared space is a
plain folder that lives only on the service: no Drive behind it. You have the folders of {ds.who_has(grant)}:
`{path_cmd} status` lists them as they are now (what is mounted, what you can write, what was taken away and why).

- Search them all: `{path_cmd} search <words>`. Freshness and access: `{path_cmd} status`.
- In a folder, `corpus/` holds the files and `AGENT.md` says how the search works.
- Drive folders are read-only: while access lasts, a write fails with "Read-only file system".
- Shared spaces: plain folders without Drive behind them; a token may write some of them (`{path_cmd} status` says which).
  Several people can work in a space at once; if two save the same file, the last save wins. A file someone else
  added can take a little while to show up in a listing here. Deleting a file deletes it for everyone.
  If your access to a space you write ends (token revoked or past its end date, space deleted, or this machine's
  access ended because the token was used on too many machines), saves stop reaching the space within seconds.
  A background check (`drive2disk guard`, every 15 seconds) then takes the space away here and leaves a file in its
  place that says so. With rclone, files whose upload was not confirmed are copied to ~/drive-unsaved: some may have
  reached the space after all, so compare before copying any back. `{path_cmd} status` says whether that check is running.
- Each folder here is a link to where it is mounted ({ds.MNT}); delete a link and the next run of the command puts it back.
  `find` does not follow links: use `find -L ~/drive` or `find ~/drive/<folder>/`.
- Each Drive folder is the whole folder as the connected Google account sees it; Drive's per-file sharing is not copied.
- Changes made in Drive arrive here on their own, usually within a few minutes; `{path_cmd} status` says how fresh each folder is.
- If reading fails with "Permission denied" or "Input/output error", run `{path_cmd} status`: it says whether access
  has ended, why, and what to do. If access is still active, try again: a read right after a save to a space can fail once.
- "ABSENCE NOT ESTABLISHED" (exit code 3) means a folder was not completely synced: no match proves nothing, and matches shown are real but may not be all; try again later.
- For agents: `{path_cmd} skill` prints a guide to what works here and what does not. To add it as a Claude Code
  skill, run `{path_cmd} skill --install` (it writes ~/.claude/skills/drive2disk/SKILL.md; nothing is installed unless you ask).
"""
    try:
        ds.as_user(write_readme, os.path.join(DRIVE, "README.md"), readme)
    except OSError as e:
        notes.append(f"README.md could not be written ({e}).")
    out(f"Mounted {len(mounted)} folder{'s' if len(mounted) != 1 else ''} under {DRIVE} ({'Archil client' if route == 'native' else 'rclone over S3'}):")
    for m in mounted:
        note = ("  (shared space: you can write here)" if m["writable"] else "  (shared space, read-only)") if m["kind"] == "space" \
            else ("  (read-only)" if m["ready"] else "  (read-only; first sync not finished yet: empty for now)")
        out(f"  {m['dir']}{note}")
    if route == "native" and ds.OWNER_UID != 0:
        for m in mounted:
            if m["kind"] == "space" and m["writable"]:
                out(f"Note: {m['title']} is mounted with Archil's own client, which keeps files' owners: on this machine only root can save there. "
                    "Install rclone and FUSE 3 (fusermount3), then run the command again, to save as yourself.")
    for m in unguarded:
        out(f"NOT mounted: {m['title']}. The background check that tells you when access to a writable space ends could not be started, "
            "so the space was not mounted. Run the command again; if this repeats, ask the admin.")
    for d in kept:
        out(f"Files an earlier mount had not confirmed as uploaded were NOT uploaded now; they are in {d}. Compare before copying any back.")
    for n in notes:
        out(n)
    out(f"Search: {path_cmd} search <words>    Status: {path_cmd} status    Notes: " + os.path.join(DRIVE, "README.md"))
    out(f"For agents: {path_cmd} skill (a guide); {path_cmd} skill --install adds it to Claude Code.")
    if unguarded:
        sys.exit(1)


def write_readme(path, text):
    """(As the home's owner.)"""
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.rename(tmp, path)
    return True


def as_waiter():
    """The waiter's run: the lock held throughout, main(), then how it ended (for a run at a terminal that shows it).
    The lock goes with the process, however it ends."""
    code = 1
    lock = int(WAIT_FD) if WAIT_FD.isdigit() else None
    try:                                         # the lock handed over must be this home's, held: else not the waiter
        if lock is None or os.fstat(lock).st_ino != os.stat(WAIT_LOCK).st_ino:
            raise OSError("no pairing lock was handed over")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.set_inheritable(lock, False)         # held by this process alone, not by the mounts it starts
    except OSError:
        sys.exit(3)
    try:
        main()
        code = 0
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    except Exception as e:                      # said in the log; the run at the terminal ends with it
        out(f"The connection failed ({type(e).__name__}: {e}). Run the command again on this machine.")
    finally:
        try:
            ds.private_json(WAIT_EXIT, code)
        except Exception:
            pass
    sys.exit(code)


if __name__ == "__main__":
    as_waiter() if WAITING else main()
