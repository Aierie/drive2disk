#!/usr/bin/env python3
"""drive2disk: search and check the Drive folders mounted under ~/drive by the one command.

  drive2disk search <words> [options]   search every folder (options as in a folder's own drive2disk.py)
  drive2disk status                     is access still on, and how fresh is each folder
  sudo drive2disk reconnect             renew this machine's access with the keys it holds (no token needed)
  drive2disk folders                    the folders and where they are mounted
  drive2disk skill [--install]          a guide for agents: print it, or add it for Claude Code (~/.claude/skills)
  drive2disk store                      where this home's state, logs and mount points are
  drive2disk guard                      (started by the one command) watch writable spaces; see cmd_guard

Exit codes: 0 done (for search: matches, or none in folders that were searched completely); 1 wrong usage, or
this machine was never connected; 2 cannot run here (needs root, whose home it is is unclear, or set up by an
earlier version); 3 absence not established (a folder not completely synced, not mounted, its status failed, or the
machine being connected right now); 4 nothing usable (access ended, nothing mounted, a folder cannot be read).
"""
import calendar, errno, fcntl, hashlib, json, os, pwd, re, shutil, signal, stat, subprocess, sys, threading, time, urllib.error, urllib.parse, urllib.request


class Refused(Exception):
    """This program will not act for this home (said to the person as is)."""


def _person():
    """Whose home this program serves: (uid, gid, home). Never from HOME or anything else in the caller's environment
    that a program running as the person could have set, because root reads and runs things from what this names.
      - not root: the caller themselves;
      - root under sudo (SUDO_UID): the person who ran sudo, from the user database;
      - root itself: root's home, or DRIVE2DISK_HOME when root names another home (tests; an admin setting up a home).
    Refused: a home owned by someone else, or one others may write (/tmp): links and notices go there by name."""
    sudo = os.environ.get("SUDO_UID", "")
    if os.geteuid() != 0:
        pw = pwd.getpwuid(os.getuid())
        uid, gid, home = pw.pw_uid, pw.pw_gid, pw.pw_dir
    elif sudo.isdigit() and int(sudo) != 0:
        pw = pwd.getpwuid(int(sudo))
        uid, gid, home = pw.pw_uid, pw.pw_gid, pw.pw_dir
    elif os.environ.get("DRIVE2DISK_HOME"):
        home = os.environ["DRIVE2DISK_HOME"]
        st = os.stat(home)
        uid = st.st_uid
        try:
            gid = pwd.getpwuid(uid).pw_gid
        except KeyError:
            gid = st.st_gid
    else:
        pw = pwd.getpwuid(0)
        uid, gid, home = 0, pw.pw_gid, pw.pw_dir
    home = os.path.realpath(home)
    st = os.stat(home)
    if os.geteuid() != 0:
        return uid, gid, home
    if st.st_uid != uid:
        raise Refused(f"{home} is not owned by user {uid}: this program puts links there and will not.")
    if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise Refused(f"{home} can be written by other users: this program puts links there and will not.")
    return uid, gid, home


VIA_SUDO = os.geteuid() == 0 and os.environ.get("SUDO_UID", "0") not in ("", "0")


def _own_choice(name):
    """A setting from the environment only when root set it itself (tests, an admin): under sudo the caller's
    environment chooses nothing but the token."""
    return None if VIA_SUDO else os.environ.get(name) or None


# Settings only root itself may choose. Under sudo (also in a `sudo -i` shell, where SUDO_UID stays set) they would
# be ignored, so a run that names one is refused rather than run with something else than was asked.
_CHOICES = ("DRIVE2DISK_HOME", "DRIVE2DISK_STORE", "DRIVE2DISK_ROUTE", "DRIVE2DISK_GUARD_EVERY", "DRIVE2DISK_CUT_BEFORE",
            "DRIVE2DISK_RENEW_AHEAD")
if VIA_SUDO and any(os.environ.get(k) for k in _CHOICES):
    print("drive2disk: " + ", ".join(k for k in _CHOICES if os.environ.get(k)) + " cannot be chosen through sudo (this runs for "
          "the user who ran sudo). Unset it, or run as root itself (not under sudo) to set up another home.", file=sys.stderr)
    sys.exit(2)

try:
    OWNER_UID, OWNER_GID, HOME = _person()
except Refused as _e:
    print(f"drive2disk: {_e}", file=sys.stderr)
    sys.exit(2)
except (OSError, KeyError) as _e:
    print(f"drive2disk: cannot tell whose home this is ({_e}).", file=sys.stderr)
    sys.exit(2)

# Every setting read from the environment is read here, before root's environment is replaced below (test/lint-reader.py
# checks that nothing reads it later: a later read would find nothing, and silently fall back).
ROUTE = _own_choice("DRIVE2DISK_ROUTE")             # native|s3: force one (tests)
GUARD_EVERY = int(_own_choice("DRIVE2DISK_GUARD_EVERY") or 15)   # seconds between the guard's checks (tests: less)
# A session lasts 3 days. The guard takes writable spaces away CUT_BEFORE seconds before it runs out (so no save is
# taken that cannot reach the space), and from RENEW_AHEAD seconds before, says so in ~/drive/RENEW-SOON.txt and, with
# no writable space on this machine, renews by itself (tests: shorter).
CUT_BEFORE = int(_own_choice("DRIVE2DISK_CUT_BEFORE") or 600)
RENEW_AHEAD = int(_own_choice("DRIVE2DISK_RENEW_AHEAD") or 12 * 3600)
# The one command runs as root (mounting needs it). Root keeps its state, the rclone caches and the mount points in
# this home's store, and puts only links and notices in the person's home (as the person). The store is root's and
# closed (0700); the person, and nobody else, may pass through it (an ACL entry) to reach the mount points, the state
# and their key (view-key, which can only ask about this machine's session). One store per home (its owner's uid and
# a hash of its path): root may set up several homes.
STORE = _own_choice("DRIVE2DISK_STORE") or \
    f"/var/lib/drive2disk/{OWNER_UID}-{hashlib.sha256(HOME.encode()).hexdigest()[:10]}"
CONF = STORE
MNT = os.path.join(STORE, "mnt")
DRIVE = os.path.join(HOME, "drive")
# Root runs with an environment it builds, not the caller's: HOME is root's own (tools read their configuration from
# it), and only the proxy and CA settings of root's own environment are kept. Python itself runs isolated (-I: no
# user site, no PYTHON* variables): see the program's first line, which the one command writes.
if os.geteuid() == 0:
    _keep = ("LANG", "LC_ALL", "TERM", "SSL_CERT_FILE", "SSL_CERT_DIR", "AWS_CA_BUNDLE", "CURL_CA_BUNDLE",
             "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "NO_PROXY", "no_proxy")
    _env = {k: os.environ[k] for k in _keep if k in os.environ}
    # PATH is fixed, never the caller's: root (and the guard it leaves running) must not run a `rclone` or `fusermount3`
    # from a folder the caller chose, which sudo without secure_path would pass on (D2D-07).
    _env["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
    _env["HOME"] = pwd.getpwuid(0).pw_dir
    os.environ.clear()
    os.environ.update(_env)



def state():
    try:
        return json.load(open(os.path.join(CONF, "state.json")))
    except (OSError, ValueError):
        print("No folders are set up on this machine. Run the one command from the admin page first.")
        sys.exit(1)


# The service's answers that mean this token's access has ended for good (src/access.ts). Any other refusal (a proxy's
# 403, a challenge page, a 404 during a deploy, "missing" when something on the way dropped the token header) says
# nothing lasting about the token, and the guard's cuts cannot be undone.
ENDED = {"revoked", "ended", "unknown", "no-folders"}


def _view_key():
    """The person's key (their file in the store, which they could change: root never reads it). It can only ask about
    this machine's session."""
    if os.geteuid() == 0:
        return None
    try:
        return open(os.path.join(CONF, "view-key")).read().strip() or None
    except OSError:
        return None


def _guard_key(session):
    """Root's key for the session in use: its entry in sessions-held.json (root's)."""
    try:
        held = json.load(open(os.path.join(CONF, "sessions-held.json")))
        return next((h["k"] for h in held if isinstance(h, dict) and h.get("s") == session and isinstance(h.get("k"), str)), None)
    except (OSError, ValueError):
        return None


def _old_token():
    """A store from before keys: root's copy of the token, or the person's own (never read by root)."""
    try:
        return open(os.path.join(CONF, "guard-token" if os.geteuid() == 0 else "token")).read().strip() or None
    except OSError:
        return None


def auth_header(st):
    """How this process asks about this machine's session: root by its key, the person by theirs; a store from before
    keys by the token. None: nothing to ask with."""
    k = _guard_key(st.get("session")) if os.geteuid() == 0 else _view_key()
    if k:
        return {"x-drive2disk-key" if k.startswith("dsk_") else "x-drive2disk-view": k}
    t = _old_token()
    return {"x-drive2disk-token": t} if t else None


def access(st, session=None):
    """What the service says about this machine's session (by key) or, from before keys, its token: (True, status)
    when it answered, (False, message) when it refused with a code that means access has ended, (None, message) when
    it could not be asked or did not say. A key the service does not know, or no key at all here, says nothing
    lasting: the guard cuts only on what the service says."""
    auth = auth_header(st)
    if not auth:
        return None, "This machine's key is missing. Run the one command from the admin page again."
    q = "?session=" + urllib.parse.quote(session) if session and "x-drive2disk-token" in auth else ""
    req = urllib.request.Request(st["base"] + "/r/status" + q, headers={**auth, "user-agent": "drive2disk/1"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            j = json.load(r)
        if not isinstance(j, dict) or not isinstance(j.get("folders"), list):
            return None, "The service's answer could not be read."
        return True, j
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read() or b"{}")
        except ValueError:
            j = {}
        if not isinstance(j, dict) or j.get("code") not in ENDED:
            return None, f"The service could not answer (HTTP {e.code})."
        if st.get("kind") == "admin" and j.get("code") == "unknown":
            return False, "The admin token has been replaced. Copy the new admin command from the admin page and run it here."
        return False, f"{j.get('error', 'Access was refused (HTTP %d).' % e.code)} {j.get('next', '')}".strip()
    except urllib.error.URLError as e:
        return None, f"Could not reach the service to check access ({e.reason})."
    except Exception as e:          # a timeout while reading, a reset, a body that is not JSON
        return None, f"Could not check access ({type(e).__name__})."


def where(f):
    """Where to read a folder: its mount point in root's folder (the link in ~ is the person's to change)."""
    return f.get("mnt") or f["dir"]


def session_over(ok, info):
    """The service says this machine's session itself is over for good (ended, not just run out, and not merely holding
    no folder now): the one test for `drive2disk status` and the guard alike."""
    return ok is True and info.get("session") == "ended" and info.get("ended_reason") != "expired"


def readable(d):
    try:
        os.listdir(d)
        return True, ""
    except OSError as e:
        return False, {errno.EACCES: "Permission denied", errno.EIO: "Input/output error", errno.ENOTCONN: "not connected"}.get(e.errno, e.strerror)


def ended(st, detail):
    ok, msg = access(st)
    if ok is False:
        print(f"ACCESS ENDED: {msg}")
    elif ok is None:
        print(f"The folders cannot be read ({detail}). {msg} Check this machine's network, then run the one command again.")
    else:
        print(f"The folders cannot be read ({detail}) although the token is still valid. Run the one command from the admin page again to remount them.")
    sys.exit(4)


def unreadable(st, f, detail, cache={}):
    """A folder that cannot be read: removed by the admin (skip it, say so), or access ended (stop)."""
    if "r" not in cache:
        cache["r"] = access(st)
    ok, info = cache["r"]
    if ok and f["key"] not in {g["key"] for g in info["folders"]}:
        print(f"=== {f['title']}: removed by the admin, no longer available. Nothing here was searched.")
        return
    ended(st, detail)


def _space_search(top, words, cap=5_000_000):
    """(As the home's owner: a space's files are written by other people, on other machines.) Every regular file under
    top, never through a link, a FIFO or a device; at most cap bytes each."""
    hits, scanned = [], 0
    for root, dirs, names in os.walk(top):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for n in names:
            path = os.path.join(root, n)
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            except OSError:
                continue
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode) or st.st_size > cap:
                    continue
                raw = os.read(fd, cap + 1)
            except OSError:
                continue
            finally:
                os.close(fd)
            if b"\0" in raw[:4096]:
                continue
            scanned += 1
            text = raw.decode("utf-8", "replace")
            low = text.lower()
            if all(w in low for w in words):
                line = next((l.strip() for l in text.splitlines() if words and words[0] in l.lower()), "")
                hits.append([os.path.relpath(path, top), line[:160]])
    return hits, scanned


def space_search(f, args):
    """A shared space has no index (its files are whatever people saved): a plain text search, every word must
    occur in the file, case ignored. Binary files (PDF, Office, images) are not read. Run as the home's owner."""
    words = [a.lower() for a in args if not a.startswith("-")]
    try:
        hits, scanned = as_user(_space_search, where(f), words)
    except OSError:
        return [], 0
    return [tuple(h) for h in hits], scanned


def _count_files(top):
    """(As the home's owner.)"""
    return sum(len(fs) for _, _, fs in os.walk(top))


def _drop_to_owner():
    os.setgroups([])
    os.setgid(OWNER_GID)
    os.setuid(OWNER_UID)


def folder_script(f, args):
    """Run a Drive folder's own drive2disk.py (written by the service's sync), isolated, and never as root: the code
    comes from a mount, so it runs as the home's owner, who can read the folder anyway."""
    cmd = [sys.executable, "-I", os.path.join(where(f), "drive2disk.py"), "--root", where(f), *args]
    drop = _drop_to_owner if os.geteuid() == 0 and OWNER_UID != 0 else None
    try:
        return subprocess.run(cmd, capture_output=True, text=True, preexec_fn=drop, cwd="/", timeout=FOLDER_SCRIPT_SECS)
    except subprocess.TimeoutExpired:      # a hung mount: no answer, which the callers report as not established
        return subprocess.CompletedProcess(cmd, 124, "", f"no answer from this folder in {FOLDER_SCRIPT_SECS} s (its mount may be hung)\n")


FOLDER_SCRIPT_SECS = 600


def _span(secs):
    d, h, m = secs // 86400, secs % 86400 // 3600, secs % 3600 // 60
    return f"{d} d {h} h" if d else f"{h} h {m} min" if h else f"{m} min"


def cmd_status(st):
    b = busy(st)
    if b:
        print(busy_text(b))
        return 3
    # The guard looks after every home holding a session (it watches the life and renews a home with no writable
    # space): status starts it (as root) or reads its last check (as the person) for all of them.
    guard_ok = ensure_guard(st) if guarded(st) else False
    if watched(st):
        print("Guard for writable spaces: " + ("running." if guard_ok else
              "NOT running: if your access ends, you will not be told here. " + ("Run `sudo drive2disk status` to start it, or the one command again." if os.geteuid() != 0 else "It could not be started; run the one command again.")))
    ok, info = access(st)
    if ok is False:
        print(f"ACCESS ENDED: {info}")
        return 4
    over = session_over(ok, info)
    # "active" is the grant or token; once this machine's own session is over, saying it would read as a contradiction.
    print(f"Access: {who_has(st)}, {('still active, but not on this machine' if over else 'active') if ok else 'not checked (' + info + ')'}."
          + (f" Ends {info['ends_at']}." if ok and info.get("ends_at") and not over else ""))
    if over:
        print("ACCESS ENDED: " + ENDED_WHY.get(info.get("ended_reason"), ENDED_WHY[None]))
        return 4
    if st.get("renew_pending"):
        print("Renewal: the last one failed (" + time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(st["renew_pending"])) + "); nothing is mounted. "
              + ("This machine tries again by itself every hour" if guard_ok else "The guard that retries is not running: run `sudo drive2disk status`")
              + ", or run `sudo drive2disk reconnect`.")
    if ok and isinstance(info.get("expires_in_s"), int):
        if info["expires_in_s"] <= 0 or info.get("ended_reason") == "expired":
            print("EXPIRED: this machine was approved for one session, which has ended. Run the one command again and approve the new pairing ID."
                  if info.get("renews") is False or st.get("renews") is False else
                  "EXPIRED: this machine's access ran out (it is renewed every 3 days). Run `sudo drive2disk reconnect`.")
            return 4
        # As the guard decides (guard_once): never by itself while this machine has a space it may write, mounted or
        # taken away (a renewal remounts, and saves there are the person's to finish first).
        mounted_w, cut_w = bool(watched(st)), any(f.get("kind") == "space" and f.get("writable") and f.get("cut") for f in st.get("folders", []))
        mode = ("off, because a space you write to is mounted here" if mounted_w else
                "off, because a space you wrote to was taken away here; run `sudo drive2disk reconnect` to renew" if cut_w else
                "on" if guard_ok else "off for now: the guard that renews is not running; run `sudo drive2disk status` to start it")
        if info.get("renews") is False or st.get("renews") is False:
            print(f"Renewal: none; this machine was approved for one session, which runs out in {_span(info['expires_in_s'])}. Then run the one command again to pair.")
        else:
            print(f"Renewal: by `sudo drive2disk reconnect`; this machine's access runs out in {_span(info['expires_in_s'])} (automatic renewal: {mode}).")
    if st.get("session"):
        print(f"This machine's session: {st['session']} (the admin page lists it under the token).")
    if ok:
        granted = {f["key"] for f in info["folders"]}
        gone = [f["title"] for f in st["folders"] if f["key"] not in granted]
        if gone:
            print(f"No longer granted (removed by the admin): {', '.join(gone)}.")
    worst, usable = 0, 0
    if not st["folders"]:
        print("\nNothing is mounted on this machine" + (f": {st['ended_note']}" if st.get("ended_note") else ". Run the one command from the admin page again."))
        return 4
    live = {g["key"]: g.get("live", True) for g in info["folders"]} if ok else {}
    for f in st["folders"]:
        if f.get("cut"):
            print(f"\n{f['title']}: unmounted on this machine because access ended: {f['cut']} "
                  "Files saved there since then may not have reached the space.")
            continue
        # The service's answer first: a local listing can still work from a cache for a while after the admin acted.
        if ok and f["key"] not in live:
            print(f"\n{f['title']}: removed by the admin, no longer available" + (" (being taken away here)." if f.get("kind") == "space" and f.get("writable") else "."))
            continue
        if ok and live.get(f["key"]) is False:
            print(f"\n{f['title']}: this machine's access to it was ended. Run the one command from the admin page again to reconnect.")
            continue
        if lost(f):
            held = remount_held(st, ok, info.get("expires_in_s") if ok is True else None)
            due, nxt, n = remount_due()
            print(f"\n{f['title']}: {NOT_MOUNTED} " + (
                f"It is not mounted again by itself: {held}." if held else
                "Run `sudo drive2disk reconnect` to mount it again (the guard that would is not running)." if not guard_ok else
                "The guard mounts it again within a minute; `sudo drive2disk reconnect` does it now." if due else
                "The guard tries again at " + time.strftime("%H:%M:%S UTC", time.gmtime(nxt))
                + f" (its last {'attempt' if n == 1 else f'{n} attempts'} did not mount it); `sudo drive2disk reconnect` does it now."))
            worst = 4
            continue
        good, why = readable(where(f))
        if not good:
            if ok and f["key"] not in granted:
                print(f"\n{f['title']}: removed by the admin, no longer available.")
                continue
            print(f"\n{f['title']}: cannot be read ({why}). Run the one command from the admin page again to remount.")
            worst = 4
            continue
        usable += 1
        print(f"\n{f['title']}  ({f['dir']})")
        if f.get("kind") == "space":
            try:
                n = as_user(_count_files, where(f))
            except OSError:
                n = "?"
            print(f"  Shared space ({'you can write here' if f.get('writable') else 'read-only for this token'}), {n} files. Not from Drive: no sync.")
            continue
        if not os.path.exists(os.path.join(where(f), "manifest.jsonl")):
            why = no_manifest(f)
            print(f"  {why[0].upper()}{why[1:]}. ABSENCE NOT ESTABLISHED.")
            worst = max(worst, 3)
            continue
        # The folder's own overview, printed as it comes: `status --brief` is drive2disk.py's contract for this (summary,
        # INDEXING, every group with at most 5 files, and a pointer to the full report when it left anything out).
        # Nothing here cuts or parses it. A store written before --brief existed gets its plain report.
        r = folder_script(f, ["status", "--brief"])
        if r.returncode == 2 and "--brief" in (r.stderr or ""):
            r = folder_script(f, ["status", "--limit", "5"])
        print("  " + "\n  ".join((r.stdout or r.stderr).rstrip().splitlines()))
        if crashed(r):
            if r.stdout and r.stderr:
                print("  " + "\n  ".join(r.stderr.rstrip().splitlines()[-5:]))
            print(f"  This folder's status failed (exit {r.returncode}). ABSENCE NOT ESTABLISHED for this folder.")
        if r.returncode == 3 or crashed(r):
            worst = max(worst, 3)
    if not usable and worst < 4:
        print("\nNo folder is available on this machine now (see above). If you still need them, ask the admin.")
        worst = 4
    return worst


def _read_json(path):
    with open(path) as fh:
        return json.load(fh)


def no_manifest(f):
    """Why a folder with no manifest has nothing to search. A store the service has published before (service.json
    last_synced) is between versions or unreadable, not "first sync not finished"."""
    try:
        sv = as_user(_read_json, os.path.join(where(f), "service.json"))
    except (OSError, ValueError):
        sv = {}
    if isinstance(sv, dict) and sv.get("last_synced"):
        return "the store's record of its files is missing right now (the store may be being updated): nothing was searched"
    return "first sync not finished yet: nothing to search here"


def crashed(r):
    """A folder script that ended other than 0 (answered) or 3 (ABSENCE NOT ESTABLISHED) did not answer: its silence
    is not a "no match" (the review by a separate agent, 13 Dec 2026: a crash read as exit 0)."""
    return r.returncode not in (0, 3)


def cmd_search(st, args):
    if not args:
        print("Usage: drive2disk search <words> [options]")
        return 1
    b = busy(st)
    if b:
        print("ABSENCE NOT ESTABLISHED: nothing was searched. " + busy_text(b) + " Exit code 3.")
        return 3
    found, incomplete, quiet, files, searched, unmounted = False, [], [], 0, 0, []
    one = len(st["folders"]) == 1
    for f in st["folders"]:
        if f.get("cut"):
            print(f"=== {f['title']}: taken away on this machine: {f['cut']} Nothing here was searched.")
            continue
        if lost(f):
            print(f"=== {f['title']}: {NOT_MOUNTED} Nothing here was searched.")
            unmounted.append(f["title"])
            continue
        good, why = readable(where(f))
        if not good:
            unreadable(st, f, why)
            continue
        if f.get("kind") == "space":
            hits, scanned = space_search(f, args)
            searched += 1
            files += scanned
            if hits or one:
                print(f"=== {f['title']} ({f['dir']}): shared space, plain text search ({len(hits)} files match; searched {scanned} text files)")
                for rel, line in hits[:20]:
                    print(f"  {plain(rel)}: {plain(line)}")
                found = found or bool(hits)
            else:
                quiet.append(f["title"])
            continue
        if not os.path.exists(os.path.join(where(f), "manifest.jsonl")):
            print(f"=== {f['title']}: {no_manifest(f)}. ABSENCE NOT ESTABLISHED for this folder.")
            incomplete.append(f["title"])
            continue
        r = folder_script(f, ["search", *args])
        text = r.stdout + (r.stderr if r.returncode not in (0, 3) else "")
        if r.returncode not in (0, 3) and any(x in text for x in ("Permission denied", "Input/output error")):
            unreadable(st, f, "Permission denied" if "Permission denied" in text else "Input/output error")
            continue
        searched += 1
        first = (r.stdout.strip().splitlines() or [""])[0]
        n = int(first.split(" ", 1)[0]) if first.split(" ", 1)[0].isdigit() else (len(r.stdout.strip().splitlines()) if "--json" in args else 0)
        m = re.search(r"searched (\d+) files", first)
        files += int(m.group(1)) if m else 0
        if r.returncode == 3 or crashed(r):
            incomplete.append(f["title"])
        if n > 0 or r.returncode not in (0,) or one:
            print(f"=== {f['title']} ({f['dir']})")
            print(plain(text.rstrip(), lines=True))
            if crashed(r):
                print(f"This folder's search failed (exit {r.returncode}): nothing here was established. ABSENCE NOT ESTABLISHED for this folder.")
            found = found or n > 0
        else:
            quiet.append(f["title"])
    if not searched and not incomplete and not unmounted:
        # Only what is known: an empty state has several causes (a renewal that failed for now, access that ended,
        # a run that stopped), and the token's folders are the service's to say (`drive2disk status`).
        print("Nothing was searched: nothing is mounted on this machine. " + (
            "The last renewal failed; this machine tries again by itself (`drive2disk status` shows it)." if st.get("renew_pending") else
            st["ended_note"] if st.get("ended_note") else "Run `drive2disk status` to see why."))
        return 4
    if quiet:
        print(f"\nNo match in {'these' if not found else 'the other'} {len(quiet)} folder{'s' if len(quiet) != 1 else ''}: {', '.join(quiet)}.")
    if not one:
        print(f"Searched {files} files in {searched} folder{'s' if searched != 1 else ''}.")
    if unmounted:
        were = 'is' if len(unmounted) == 1 else 'are'
        print("\nABSENCE NOT ESTABLISHED: " + ("the matches above are real, but " if found else "nothing found, but ")
              + f"{', '.join(unmounted)} {were} not mounted on this machine. Run `sudo drive2disk reconnect`, then search again. Exit code 3.")
        return 3
    if incomplete:
        # With matches too: they are real, but a folder that was not completely synced may hold more.
        were = 'was' if len(incomplete) == 1 else 'were'
        print("\nABSENCE NOT ESTABLISHED: " + ("the matches above are real, but " if found else "nothing found, but ")
              + f"{', '.join(incomplete)} {were} not completely synced" + (" and may hold more" if found else "") + ". Exit code 3.")
        return 3
    return 0


# ---------------------------------------------------------------- mounts, the guard, and what connect.py shares
# connect.py loads this file and uses these functions: one way to stop, unmount, rescue and mark a folder.

NOTICE_HEAD = "Your access to the shared space"


def is_mount(path):
    """From the mount table, not stat: a mount whose access has ended answers stat with "Permission denied",
    and os.path.ismount then says False although the mount is still there."""
    try:
        with open("/proc/self/mounts") as m:
            pts = {l.split()[1].encode().decode("unicode_escape") for l in m if len(l.split()) > 1}
        return os.path.abspath(path) in pts
    except OSError:
        return os.path.ismount(path)


def glog(msg):
    try:
        with os.fdopen(os.open(os.path.join(CONF, "guard.log"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a") as fh:
            fh.write(time.strftime("%Y-%m-%dT%H:%M:%SZ ", time.gmtime()) + msg + "\n")
    except OSError:
        pass


def _acl_traverse_only(path, uid):
    """POSIX ACL on path: its owner (root) everything, user uid may pass through (x), nobody else anything."""
    import struct
    e = lambda tag, perm, ident=0xFFFFFFFF: struct.pack("<HHI", tag, perm, ident)
    # USER_OBJ rwx, USER uid --x, GROUP_OBJ ---, MASK --x, OTHER --- (sorted by tag, as the kernel requires)
    os.setxattr(path, "system.posix_acl_access", struct.pack("<I", 2) + e(1, 7) + e(2, 1, uid) + e(4, 0) + e(0x10, 1) + e(0x20, 0))


def prepare_store():
    """This home's store: root's, and closed (0700). The person may pass through it (an ACL entry) to the mount
    points, the state and their key; no other local user can, whatever the mounts themselves allow (Archil's
    client shows the disk's own modes). Returns None, or a note when the filesystem refused the ACL and the store
    had to be left passable by everyone (its names are still not listable)."""
    top = os.path.dirname(STORE)
    # /var/lib/drive2disk: root's, its store names not listable. A store put elsewhere (DRIVE2DISK_STORE, tests)
    # leaves its parent as it is.
    for d, mode in ((top, 0o711),) if top == "/var/lib/drive2disk" else ():
        os.makedirs(d, mode=mode, exist_ok=True)
        os.chown(d, 0, 0)
        os.chmod(d, mode)
    os.makedirs(STORE, mode=0o700, exist_ok=True)
    os.chown(STORE, 0, 0)
    note = None
    # Set in one step (the ACL sets the mode bits too): a chmod first would shut the person out for a moment, and
    # their programs reading the mounts would fail.
    if OWNER_UID == 0:
        os.chmod(STORE, 0o700)
    else:
        try:
            _acl_traverse_only(STORE, OWNER_UID)
        except OSError as e:
            os.chmod(STORE, 0o711)
            note = (f"This filesystem has no ACLs ({e.strerror}), so other users of this machine can reach the folders "
                    f"mounted in {STORE} if they know their names. Read-only Drive folders are affected; writable spaces "
                    "(rclone) are not, as the mount itself admits only you.")
    for d, mode in ((MNT, 0o711), (os.path.join(STORE, "logs"), 0o700), (os.path.join(STORE, "rclone-cache"), 0o700)):
        os.makedirs(d, mode=mode, exist_ok=True)
        os.chown(d, 0, 0)
        os.chmod(d, mode)
    return note


def private_json(path, value):
    """Root's file in the store, whole or not at all (0600)."""
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as fh:
        json.dump(value, fh)
    os.replace(tmp, path)


def write_state(st):
    tmp = os.path.join(CONF, f"state.json.{os.getpid()}")
    with open(tmp, "w") as fh:
        json.dump(st, fh, indent=1)
    os.chmod(tmp, 0o644)
    os.replace(tmp, os.path.join(CONF, "state.json"))


def read_state():
    for _ in range(5):
        try:
            return json.load(open(os.path.join(CONF, "state.json")))
        except (OSError, ValueError):
            time.sleep(1)
    return None


def as_user(fn, *args):
    """Run fn(*args) as the home's owner, in a child process, and return its result (JSON-able). Root acts in the
    person's home only this way: a link they planted can then lead only where they could write anyway.
    An exception in fn comes back as OSError."""
    if os.geteuid() != 0 or OWNER_UID == 0:
        return fn(*args)
    r, w = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(r)
        code = 1
        try:
            os.setgroups([])
            os.setgid(OWNER_GID)
            os.setuid(OWNER_UID)
            msg = {"ok": fn(*args)}
            code = 0
        except BaseException as e:
            msg = {"err": f"{type(e).__name__}: {e}"}
        try:
            os.write(w, json.dumps(msg).encode())
        finally:
            os._exit(code)
    os.close(w)
    data = b""
    while True:
        b = os.read(r, 65536)
        if not b:
            break
        data += b
    os.close(r)
    os.waitpid(pid, 0)
    try:
        msg = json.loads(data or b"{}")
    except ValueError:
        msg = {}
    if "ok" not in msg:
        raise OSError(msg.get("err") or "the step run as the home's owner did not finish")
    return msg["ok"]


def started(pid):
    """When a process started (clock ticks since boot): a pid plus this names one process, even after reuse."""
    try:
        return open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return None


def root_procs():
    """Processes running as root, but this one: (pid, argv). Root trusts only these: any user can start a process
    whose command line says anything."""
    for pid in os.listdir("/proc"):
        if not pid.isdigit() or int(pid) == os.getpid():
            continue
        try:
            if os.stat(f"/proc/{pid}").st_uid != 0:
                continue
            argv = [a.decode(errors="replace") for a in open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0") if a]
        except OSError:
            continue
        yield int(pid), argv


def has_open(pid, path):
    """Whether process pid has path open (its file descriptors, from /proc)."""
    path = os.path.realpath(path)
    try:
        fds = os.listdir(f"/proc/{pid}/fd")
    except OSError:
        return False
    for fd in fds:
        try:
            if os.readlink(f"/proc/{pid}/fd/{fd}") == path:
                return True
        except OSError:
            pass
    return False


def client_of(mnt):
    """The root process serving a mount point ("<client> mount <disk or remote> <mount point> ...")."""
    for pid, argv in root_procs():
        if len(argv) >= 4 and argv[1] == "mount" and os.path.abspath(argv[3]) == os.path.abspath(mnt):
            return pid
    return None


def stop_client(f):
    """End the process that serves this folder's mount. Lazy unmounting alone leaves files that are already open,
    and shells whose working directory is inside, on a detached mount that keeps working; with the process gone,
    every one of those fails ("Transport endpoint is not connected"). Uses the pid recorded at mount time, checked by
    its start time, then the mount point's own process. Returns how many processes it ended."""
    pids = set()
    if f.get("pid") and started(f["pid"]) == f.get("pid_start"):
        pids.add(int(f["pid"]))
    found = client_of(f["mnt"])
    if found:
        pids.add(found)
    n = 0
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
            n += 1
        except OSError:
            pass
    return n


def unmount(mnt):
    """Unmount a mount point in root's folder. True when nothing is mounted there afterwards."""
    for cmd in (["fusermount3", "-uz", mnt], ["fusermount", "-uz", mnt], ["umount", "-l", mnt]):
        if not is_mount(mnt):
            break
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, capture_output=True, timeout=30)
            except (OSError, subprocess.TimeoutExpired):
                pass
    return not is_mount(mnt)


def unsent_files(cache):
    """Files in an rclone cache whose upload rclone had not confirmed: its vfsMeta records each cached file, with
    Dirty true until the upload succeeds. A file whose record cannot be read counts (keeping too much is the safe
    side). Some may have reached the space all the same (an upload can land and its answer be lost)."""
    vfs, meta = os.path.join(cache, "vfs"), os.path.join(cache, "vfsMeta")
    found = []
    for root, _, names in os.walk(vfs):
        for n in names:
            rel = os.path.relpath(os.path.join(root, n), vfs)
            try:
                dirty = json.load(open(os.path.join(meta, rel))).get("Dirty", True)
            except (OSError, ValueError, AttributeError):
                dirty = True
            if dirty:
                found.append(rel)
    return found


def _copy_out(dest, items):
    """(As the home's owner.) Write each (open file descriptor, relative path) under dest; never over a file."""
    for fd, rel in items:
        out_path = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        o = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644)
        with os.fdopen(o, "wb") as dst:
            os.lseek(fd, 0, 0)
            while True:
                b = os.read(fd, 1 << 20)
                if not b:
                    break
                dst.write(b)
    return dest


def rescue(cache, label):
    """rclone uploads what is left in its cache the next time it runs with that cache, which could put stale copies
    over teammates' newer work, so each mount has its own cache and what one left is never uploaded. Instead the
    files rclone had not confirmed are copied to ~/drive-unsaved/<label>-<time> (opened here as root, from root's
    folder; written there as the home's owner), and the cache is dropped. Returns that folder, or None.
    On a failure the cache is kept and the error raised."""
    rels = unsent_files(cache) if os.path.isdir(cache) else []
    dest = None
    if rels:
        items = []
        try:
            for rel in rels:
                parts = rel.split(os.sep)
                items.append((os.open(os.path.join(cache, "vfs", rel), os.O_RDONLY | os.O_NOFOLLOW),
                              os.path.join(*(parts[2:] if len(parts) > 2 else parts))))   # drop rclone's remote and disk
            stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
            dest = as_user(_copy_out, os.path.join(HOME, "drive-unsaved", f"{label}-{stamp}"), items)
        finally:
            for fd, _ in items:
                os.close(fd)
    shutil.rmtree(cache, ignore_errors=True)
    return dest


def cache_dir(session, key):
    return os.path.join(CONF, "rclone-cache", session or "none", key)


def _replace_with_notice(path, text):
    """(As the home's owner.) Put the notice where the folder's link was, in one rename: there is never a moment
    when that name is a plain folder that would take saves."""
    if not (os.path.islink(path) or is_notice(path) or not os.path.lexists(path)):
        raise OSError(f"{path} is no longer this program's link; left as it is")
    tmp = os.path.join(os.path.dirname(path), f".{os.path.basename(path)}.notice.{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o444)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.rename(tmp, path)
    fd = os.open(os.path.join(os.path.dirname(path), "ACCESS-ENDED.txt"), os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "a") as fh:
        fh.write(text + "\n")
    return True


def is_notice(path):
    if os.path.islink(path) or not os.path.isfile(path):
        return False
    try:
        return open(path, errors="replace").read(len(NOTICE_HEAD)) == NOTICE_HEAD
    except OSError:
        return False


def _clear_name(path):
    """(As the home's owner.) Remove what this program put at path: its link, its notice, or an empty folder left by an
    older version. Anything else stays, and the caller picks another name."""
    if os.path.islink(path) or is_notice(path):
        os.remove(path)
    elif os.path.isdir(path) and not os.listdir(path):
        os.rmdir(path)
    return not os.path.lexists(path)


def _link(path, target):
    """(As the home's owner.) Make path a link to the mount point, replacing this program's own link in one rename."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = os.path.join(os.path.dirname(path), f".{os.path.basename(path)}.link.{os.getpid()}")
    os.symlink(target, tmp)
    os.rename(tmp, path)
    return True


def cut(st, f, why, renew=False):
    """Take a space this machine may no longer write out of reach, and say so where the person will look: end the
    client, unmount, keep what rclone had not confirmed, and put a notice where the folder's link was."""
    ended_n = stop_client(f)
    gone = unmount(f["mnt"])
    kept, kept_err = None, None
    if st.get("route") == "s3":
        try:
            kept = rescue(cache_dir(st.get("session"), f["key"]), os.path.basename(f["dir"]))
        except OSError as e:
            kept_err = str(e)
    when = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    note = (f"{NOTICE_HEAD} \"{f['title']}\" on this machine ended: {why}\n"
            + (f"Taken away at {when}. Nothing is lost.\n" if renew else f"Noticed at {when}. Files saved here since access ended may not have reached the space (the last ones before\n"
                         "the service cut access off may have): check the space from another machine before saving them again.\n")
            + (f"Files whose upload had not been confirmed were copied to {kept}. Some may have reached the space after all:\n"
               "compare them with the space (or ask a teammate) before copying any back, so as not to undo newer work.\n" if kept else "")
            + (f"Files whose upload had not been confirmed could not be copied out ({kept_err}); they are kept in {cache_dir(st.get('session'), f['key'])}.\n" if kept_err else "")
            + ("" if ended_n else "No program serving this folder was found to stop: files that programs still have open may seem writable; their saves will not reach the space.\n")
            + (("Run the one command again and approve the new pairing ID to mount the space again.\n" if st.get("renews") is False else
                "Run `sudo drive2disk reconnect` to renew this machine's access and mount the space again.\n") if renew else
               "Run `drive2disk status` for details and what to do.\n"))
    try:
        as_user(_replace_with_notice, f["dir"], note)
    except OSError as e:
        glog(f"{f['title']}: {why}; the notice could not be put at {f['dir']} ({e})")
    if gone:
        try:
            os.rmdir(f["mnt"])
        except OSError:
            pass
    glog(f"{f['title']}: {why}; client processes ended: {ended_n}; " + ("unmounted" if gone else "COULD NOT UNMOUNT")
         + (f"; unconfirmed files copied to {kept}" if kept else "") + (f"; copying them failed: {kept_err}" if kept_err else ""))
    return True


def lost(f):
    """A folder the state says is mounted whose mount is gone from the mount table (the machine restarted), or still
    in it with nothing serving it (its program died: "Transport endpoint is not connected"). Its link then leads to
    an empty folder or an error, which must never read as "no files"."""
    return "mnt" in f and not f.get("cut") and (not mount_present(f["mnt"]) or mount_dead(f["mnt"]))


DEAD = {errno.ENOTCONN, errno.ECONNABORTED}


def mount_dead(path, wait=5):
    """A FUSE mount whose program has gone answers ENOTCONN at once. A mount whose access ended answers EACCES: that
    is the service's to say, not this. Asked in a thread, so a mount that hangs (its program stopped, not gone) can
    never hold up the guard; one that does not answer in `wait` seconds is not called dead."""
    res = []

    def ask():
        try:
            os.stat(path)
            res.append(None)
        except OSError as e:
            res.append(e.errno)
    t = threading.Thread(target=ask, daemon=True)
    t.start()
    t.join(wait)
    return bool(res) and res[0] in DEAD


mount_present = is_mount        # the tests' stand-in folders are not mounts: they replace this one name


def busy(st):
    """The run that is connecting this machine right now (its in-between state names it), while its process lives:
    an empty state then says nothing about the token or the machine's access."""
    b = st.get("busy")
    if not isinstance(b, dict) or not isinstance(b.get("pid"), int):
        return None
    try:
        os.kill(b["pid"], 0)
    except ProcessLookupError:
        return None
    except PermissionError:          # root's run, asked by the person: it lives
        pass
    return b


_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_CONTROL_NL = re.compile(r"[\x00-\x1f\x7f-\x9f]")


def plain(s, lines=False):
    """Text from Drive or a shared space, safe to print: no terminal control characters (an escape sequence in a file
    name or line could rewrite what the person sees). lines: keep newlines and tabs."""
    return (_CONTROL if lines else _CONTROL_NL).sub(" ", str(s))


def busy_text(b):
    return ("This machine is being connected right now (a run started at "
            + time.strftime("%H:%M:%S UTC", time.gmtime(b.get("since") or time.time())) + "); try again in a few seconds.")


REMOUNT_MARK = "remount.json"         # the guard's attempts to mount lost folders again; the run that mounts removes it
REMOUNT_MAX = 300


def remount_due():
    """(due, at, attempts): the guard's one decision on when to mount lost folders again, which status reports too. A
    loss is mounted again at once; only attempts that did not end mounted make it wait, 15 s doubling up to 5 min."""
    try:
        m = json.load(open(os.path.join(CONF, REMOUNT_MARK)))
        n, at = int(m.get("n", 0)), float(m.get("at", 0))
    except (OSError, ValueError, TypeError, AttributeError):
        n, at = 0, 0.0
    if n <= 0:
        return True, time.time(), 0
    nxt = at + min(REMOUNT_MAX, 15 * 2 ** (n - 1))
    return time.time() >= nxt, nxt, n


def remount_clear():
    try:
        os.remove(os.path.join(CONF, REMOUNT_MARK))
    except OSError:
        pass


def remount_held(st, ok, left):
    """Why the guard does not mount lost folders again by itself, or None (it does)."""
    if ok is None:
        return "the service cannot be reached just now; the guard tries again once it can"
    if ok is not True:
        return "this machine's access ended"
    if st.get("renews") is False and left is not None and left <= 0:
        return "this machine's one session has ended; run the one command again and approve the new pairing ID"
    if any(not lost(f) for f in watched(st)):
        return ("a space you write to is still mounted here, and mounting again would interrupt saving there; "
                "save your work, then run `sudo drive2disk reconnect`")
    return None


NOT_MOUNTED = "NOT MOUNTED on this machine (it restarted, or the program serving it stopped). Nothing is lost."


def watched(st):
    return [f for f in st.get("folders", []) if f.get("kind") == "space" and f.get("writable") and not f.get("cut")]


GUARD_LOCK = os.path.join(CONF, "guard.lock")       # held by the guard for its whole life; says who it is (root's)
GUARD_BEAT = os.path.join(CONF, "guard.status")      # the guard's last check, for the person's `drive2disk status`


def guard_pids():
    """Root processes holding this home's guard.lock open: its guard, of this version or an older one (the same store),
    and one starting up."""
    return [pid for pid, argv in root_procs() if argv[-1:] == ["guard"] and has_open(pid, GUARD_LOCK)]


def guard_current(prog):
    """Whether the one guard of this home runs this copy of the program (its lock names it). Root only."""
    pids = guard_pids()
    try:
        rec = json.load(open(GUARD_LOCK))
    except (OSError, ValueError):
        rec = {}
    want = _prog_id(prog)
    return len(pids) == 1 and isinstance(rec, dict) and rec.get("pid") == pids[0] and want is not None and rec.get("prog") == list(want)


def beat_fresh():
    """For the person (they cannot open the lock): the guard's own record of its last check, recent enough."""
    try:
        b = json.load(open(GUARD_BEAT))
        pid = int(b["pid"])
        # A guard that was killed but not yet reaped (a zombie) still has a root-owned /proc entry: not running.
        alive = os.stat(f"/proc/{pid}").st_uid == 0 and open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] != "Z"
        return time.time() - float(b["at"]) < 3 * float(b["every"]) + 30 and alive
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return False


def stop_guards():
    """End every guard of this home (root). Called with the store locked, so none is in the middle of a check (an
    older version's guard took no store lock; it may be, and its cut is done again by the next guard)."""
    pids = guard_pids()
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid in pids:
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        for _ in range(50):
            pids = [p for p in pids if os.path.exists(f"/proc/{p}") and has_open(p, GUARD_LOCK)]
            if not pids:
                return True
            time.sleep(0.1)
    return not pids


def guard_command(prog):
    """How a guard for this home is run: root, Python isolated, and whose home and store passed explicitly (this
    process's own environment was replaced at start, so nothing may be left to it)."""
    return ([sys.executable, "-I", prog, "guard"],
            {**os.environ, "DRIVE2DISK_HOME": HOME, "DRIVE2DISK_STORE": STORE, "DRIVE2DISK_GUARD_EVERY": str(GUARD_EVERY),
             "DRIVE2DISK_CUT_BEFORE": str(CUT_BEFORE), "DRIVE2DISK_RENEW_AHEAD": str(RENEW_AHEAD)})


def start_guard(store_held=False):
    """Make sure this home's guard runs root's current copy of this program: True once one does (its lock names its
    pid and that copy). Any other guard (an older version, one whose program was replaced, two at once) is ended
    first. With the store locked (taken here unless the caller holds it): no check is half done, and one start at a
    time. Not root: whether the guard's last check is recent."""
    if os.geteuid() != 0:
        return beat_fresh()
    prog = os.path.join(CONF, "drive2disk")
    if not os.path.exists(prog):
        return False
    if guard_current(prog):
        return True
    if not store_held:
        with store_locked():
            return start_guard(True)
    if guard_pids():
        stop_guards()
    try:
        with open(os.path.join(CONF, "guard.log"), "a") as lg:
            argv, env = guard_command(prog)
            subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=lg, stderr=lg, start_new_session=True, env=env, cwd="/")
    except OSError:
        return False
    for _ in range(100):
        if guard_current(prog):
            return True
        time.sleep(0.1)
    return False


def guarded(st):
    """A state the guard looks after: a session with folders (whose life it watches and renews), not known to be over
    for good (ended by the admin, revoked: then only writable spaces, if any, keep it running)."""
    return bool(st and st.get("session") and (st.get("folders") or st.get("renew_pending")) and (watched(st) or not st.get("over")))


def ensure_guard(st):
    """Start the guard if this state has a session and none of this version is running (it may have been killed).
    Returns whether one is running now (not root: whether it checked recently)."""
    return True if not guarded(st) else start_guard()


# Why this machine's session ended, as the service records it (ended_reason in the status answer).
def who_has(st):
    """How this machine's access reached it, in words: the admin token, a reader token from the admin, access shared
    with a person by email (they approved this machine), or that person's environment token."""
    name = st.get("name") or "unnamed"
    if st.get("kind") == "admin":
        return "the admin token"
    return {"grant": f"shared with you as \"{name}\" (you approved this machine)", "env": f"environment token \"{name}\""}.get(
        st.get("access"), f"reader token \"{name}\"")


ENDED_WHY = {
    "admin": "the admin ended this machine's access (the token itself may still work). If you should still have access, run the one command from the admin page again.",
    "owner": "the person this machine was approved for ended its access on their drive2disk page. To connect it again, run the one command again and approve the new pairing.",
    "limit": "the token was used on too many machines, so this machine's access ended. Run the one command again to reconnect.",
    "replaced": "a newer run on this machine replaced this session. Run the one command again to reconnect.",
    "released": "this machine gave this session back. Run the one command again to reconnect.",
    "renewed": "this machine's access was renewed from another place. If that was not you, tell the admin: this machine's key may have been copied.",
    "stale-key": "a copy of this machine's key was used elsewhere, so this machine's access was ended. Tell the admin.",
    None: "this machine's access was ended (the token was used on too many machines, or the admin ended it).",
}


EXPIRING = ("this machine's access is renewed every 3 days and was about to run out, so the space was taken away "
            "before any save could be lost.")
EXPIRING_ONCE = ("this machine was approved for one session, which was about to end, so the space was taken away "
                 "before any save could be lost.")
RENEW_SOON = "RENEW-SOON.txt"
RENEW_EVERY = 3600                                    # the guard renews by itself at most this often


def life_left(st, ok, info):
    """Seconds until this machine's session runs out: the service's answer (kept in the state), or, when it could not
    be asked, the time it last gave, by this machine's clock. None: not known (a service or session from before)."""
    if ok is True and isinstance(info.get("expires_in_s"), int):
        if info.get("expires_at"):
            st["expires_at"] = info["expires_at"]
        return info["expires_in_s"]
    if ok is None and st.get("expires_at"):
        try:
            return int(calendar.timegm(time.strptime(st["expires_at"][:19], "%Y-%m-%dT%H:%M:%S")) - time.time())
        except ValueError:
            return None
    return None


def renew_note(st, left):
    """~/drive/RENEW-SOON.txt while the session runs out within RENEW_AHEAD; gone otherwise (as the person)."""
    path = os.path.join(st.get("drive") or DRIVE, RENEW_SOON)
    if left is not None and left <= RENEW_AHEAD:
        when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(time.time() + max(0, left)))
        auto = not any(f.get("kind") == "space" and f.get("writable") for f in st.get("folders", []))
        if st.get("renews") is False:
            text = (f"This machine's access to the folders here was approved for one session, which runs out at {when}.\n"
                    "It is not renewed. To keep using the folders, run the one command again and approve the new pairing ID.\n")
            try:
                as_user(_write_note, path, text)
            except OSError as e:
                glog(f"{RENEW_SOON} could not be written ({e})")
            return
        text = (f"This machine's access to the folders here is renewed every 3 days. It runs out at {when}.\n"
                + ("This machine renews it by itself (it has no space you write to). If that fails, run:\n" if auto else
                   "Before then, save your work, then run:\n")
                + "    sudo drive2disk reconnect\nNothing is lost: files not yet uploaded are kept.\n")
        try:
            as_user(_write_note, path, text)
        except OSError as e:
            glog(f"{RENEW_SOON} could not be written ({e})")
    elif os.path.lexists(path):
        try:
            as_user(_remove_note, path)
        except OSError:
            pass


def _write_note(path, text):
    """(As the home's owner.) A plain file of ours, replaced in one rename; never written through a link."""
    if os.path.lexists(path) and (os.path.islink(path) or not os.path.isfile(path)):
        raise OSError(f"{path} is not this program's note; left as it is")
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w") as fh:
        fh.write(text)
    os.rename(tmp, path)
    return True


def _remove_note(path):
    if os.path.isfile(path) and not os.path.islink(path):
        os.remove(path)
    return True


def guard_once(st):
    """One check. Cuts only on a lasting answer: a coded refusal that ends access, or this machine's own session no
    longer holding the space, or no longer allowed to write it; or the session running out within CUT_BEFORE (by the
    service's answer, or, when it cannot be asked, by the time it last gave). Anything else keeps the mount.
    Returns whether the machine should renew by itself now (see renew_by_itself)."""
    watch = watched(st)
    ok, info = access(st, st.get("session"))
    left = life_left(st, ok, info)
    expiring = left is not None and left <= CUT_BEFORE
    soon = EXPIRING_ONCE if st.get("renews") is False else EXPIRING
    cuts, over, ended = {}, False, False
    if ok is None:
        if expiring:
            cuts = {f["key"]: soon for f in watch}
    elif ok is False:
        cuts = {f["key"]: info for f in watch}
        over = True
    else:
        granted = {g.get("key"): g for g in info["folders"] if isinstance(g, dict)}
        ended = session_over(ok, info)
        why = ENDED_WHY.get(info.get("ended_reason"), ENDED_WHY[None])
        over = ended
        for f in watch:
            g = granted.get(f["key"])
            if ended:
                cuts[f["key"]] = why
            elif expiring:
                cuts[f["key"]] = soon
            elif not g:
                cuts[f["key"]] = "the admin removed it from your token or deleted it."
            elif g.get("live") is False:
                cuts[f["key"]] = "this machine's access to it was ended. Run the one command again to reconnect."
            elif g.get("writable") is False:
                cuts[f["key"]] = "you may no longer write it. Run the one command again to mount it read-only."
    if cuts:
        for f in st["folders"]:
            if f["key"] in cuts and cut(st, f, cuts[f["key"]], renew=cuts[f["key"]] == soon):
                f["cut"] = cuts[f["key"]]
    # Renewed from another place (this machine renews only under the store's lock, so not by itself): a copy of its
    # key. Reconnecting once with the keys held presents the stale key, and the service ends the copy's line too
    # (renewer rule 6); without it, a machine with no writable space would just go quiet.
    report = ended and info.get("ended_reason") == "renewed" and not st.get("copy_reported")
    if report:
        st["copy_reported"] = int(time.time())
        glog("this machine's access was renewed from another place: reconnecting once so the service sees the copy")
    if over:
        st["over"] = True
    renew_note(st, None if over else left)
    write_state(st)
    if report:
        return "report"
    # A folder whose mount is gone (the machine restarted, or its program stopped) while the session lasts: mounted
    # again by the one command's program with this machine's keys (a session an agent approved is re-keyed, not
    # extended), unless remount_held says why not. renew_by_itself decides when (remount_due) and logs it.
    if not over and any(lost(f) for f in st.get("folders", [])) and not remount_held(st, ok, left):
        return "remount"
    # A renewal that failed earlier (renew_pending: nothing mounted) is tried again, hourly, whatever is left.
    if st.get("renew_pending") and not over:
        return True
    # By itself only with no space this machine may write (mounted or taken away): reading needs no care, but a
    # renewal remounts, and saves in a writable space are the person's to finish first.
    # Never a session approved for once (renews: false): its key does not renew it.
    return (not over and left is not None and left <= RENEW_AHEAD and st.get("renews") is not False
            and not any(f.get("kind") == "space" and f.get("writable") for f in st.get("folders", [])))




def renew_by_itself(st, force=False, remount=False):
    """Run root's copy of the one command's program with the keys this machine holds (as `sudo drive2disk
    reconnect` does), at most once every RENEW_EVERY seconds (force: now, once, to report a copy), not waiting for
    it: it takes the store's lock itself."""
    prog = os.path.join(CONF, "connect.py")
    gone = ", ".join(f["title"] for f in st.get("folders", []) if lost(f))
    if remount:
        due, nxt, n = remount_due()
        if not due:
            try:
                told = json.load(open(os.path.join(CONF, REMOUNT_MARK))).get("told")
            except (OSError, ValueError, AttributeError):
                told = True
            if not told:
                glog(f"mounts still gone ({gone}): next try at " + time.strftime("%H:%M:%S UTC", time.gmtime(nxt)))
                private_json(os.path.join(CONF, REMOUNT_MARK), {"n": n, "at": nxt - min(REMOUNT_MAX, 15 * 2 ** (n - 1)), "told": True})
            return False
        if not os.path.exists(prog):
            return False
        private_json(os.path.join(CONF, REMOUNT_MARK), {"n": n + 1, "at": time.time(), "told": False})
    else:
        mark = os.path.join(CONF, "renew.last")
        try:
            if not force and time.time() - os.stat(mark).st_mtime < RENEW_EVERY:
                return False
        except OSError:
            pass
        if not os.path.exists(prog):
            return False
        os.close(os.open(mark, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600))
        os.utime(mark)
    env = {**guard_command(prog)[1], "DRIVE2DISK_BASE": st["base"], "DRIVE2DISK_CLI": os.path.join(CONF, "drive2disk"), "DRIVE2DISK_UNATTENDED": "1",
           **({"DRIVE2DISK_REMOUNT": "1"} if remount else {})}
    try:
        with open(os.path.join(CONF, "guard.log"), "a") as lg:
            subprocess.Popen([sys.executable, "-I", prog], stdin=subprocess.DEVNULL, stdout=lg, stderr=lg, start_new_session=True, env=env, cwd="/")
        glog(f"mounts gone ({gone}): mounting them again (attempt {remount_due()[2]})" if remount else
             "reconnecting to report a copy of this machine's key" if force else
             "renewing by itself (an earlier renewal failed)" if st.get("renew_pending") else
             "renewing by itself (no writable space here; the session runs out soon)")
        return True
    except OSError as e:
        glog(f"could not start the renewal ({e})")
        return False


class store_locked:
    """The store's one lock. Every change to what is mounted and to state.json happens under it, and every start of
    the guard: the one command holds it for its whole run, the guard for each check (read the state, ask, cut,
    write). So a run never meets a half-done cut, and a cut never acts on a state a newer run has replaced."""
    def __enter__(self):
        self.fd = os.open(os.path.join(CONF, "store.lock"), os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(self.fd, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        os.close(self.fd)


def _prog_id(prog):
    try:
        s = os.stat(prog)
        return (s.st_ino, s.st_mtime_ns, s.st_size)
    except OSError:
        return None


def _beat():
    tmp = f"{GUARD_BEAT}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "w") as fh:
        json.dump({"pid": os.getpid(), "at": time.time(), "every": GUARD_EVERY}, fh)
    os.chmod(tmp, 0o644)
    os.replace(tmp, GUARD_BEAT)


def cmd_guard(st=None):
    """Runs in the background as root, one per home, while this machine has a session (see guarded()): it watches
    the spaces this machine may write, and the session's life (cut before it runs out; RENEW-SOON.txt; renewing by
    itself when no space here is writable).
    Why: when access ends (token revoked or past its end date, space deleted, or this machine's session ended
    because the token was used on too many machines), the service deletes the Archil user at once and writes stop
    reaching the space soon after (measured: the native client refuses them within about a second; rclone's uploads
    are refused or, for a few seconds, still land). The native client's refusal says only "Permission denied", and
    rclone accepts writes into its cache and reports success, so a person would lose work without being told why.
    Every GUARD_EVERY seconds, under the store's lock, this reads the state afresh and asks the service about that
    state's own session, answered by the same rule that deletes its credentials; when the machine may no longer write
    a space, cut() takes the space away and leaves a notice. It is not tied to one run of the one command: a new run
    replaces the state, and the next check follows it. The service, not this process, is what keeps a revoked machine
    from changing a space. Errors never end it: what it cannot check, it leaves mounted and tries again.
    Who it is: its lock on guard.lock, held for its whole life (taken before the store's lock, never the other way
    round), with its pid and the copy of the program it runs written in the file. Whoever starts a guard (start_guard)
    accepts only one that names itself there and runs the current copy; any other is ended. So a guard never moves to
    a new copy by itself: the run that installs one starts its guard."""
    lock = os.open(GUARD_LOCK, os.O_RDWR | os.O_CREAT, 0o600)
    os.fchmod(lock, 0o600)                       # an older version made it 0644
    for _ in range(50):                          # a root probe, or a guard being ended, may hold it for a moment
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            time.sleep(0.1)
    else:
        return 0                                 # one per home
    prog = os.path.join(CONF, "drive2disk")
    me = _prog_id(prog)
    os.ftruncate(lock, 0)
    os.pwrite(lock, json.dumps({"pid": os.getpid(), "prog": list(me) if me else None}).encode(), 0)
    glog("started")
    try:
        _beat()          # alive from now: the person's status would otherwise say "NOT running" until the first check ends
    except OSError:
        pass
    while True:
        renew = False
        try:
            if _prog_id(prog) != me:
                glog("the program was replaced; stopping (the run that replaced it starts the new guard)")
                return 0
            with store_locked():
                cur = read_state()
                if not guarded(cur):
                    glog("nothing left to watch; stopping")
                    try:
                        os.remove(GUARD_BEAT)
                    except OSError:
                        pass
                    os.close(lock)                 # released while the store is still locked: a run that starts a
                    return 0                       # guard after this sees none, and starts one
                renew = guard_once(cur)
            _beat()
            if renew:
                renew_by_itself(cur, force=renew == "report", remount=renew == "remount")
        except Exception as e:                      # never die: a dead guard is the silent loss this exists to stop
            glog(f"check failed ({type(e).__name__}: {e}); keeping the mounts, trying again")
        time.sleep(GUARD_EVERY)


def cmd_reconnect(st):
    """Renew this machine's access with the keys it holds, no token: the one command's own program, as its run left
    it in root's folder, run isolated with everything passed explicitly."""
    if os.geteuid() != 0:
        print("Renewing needs root: run `sudo drive2disk reconnect`.")
        return 2
    prog = os.path.join(CONF, "connect.py")
    if not os.path.exists(prog):
        print("This machine was set up by an earlier version. Run the one command from the admin page again.")
        return 2
    env = {**os.environ, "DRIVE2DISK_BASE": st["base"], "DRIVE2DISK_CLI": os.path.join(CONF, "drive2disk"), "DRIVE2DISK_HOME": HOME, "DRIVE2DISK_STORE": STORE}
    return subprocess.run([sys.executable, "-I", prog], env=env).returncode


SKILL = """---
name: drive2disk
description: Work with the Google Drive folders and shared spaces mounted under ~/drive by drive2disk. Use when a task needs documents from ~/drive, or mentions drive2disk, its search, or a shared space.
---

# drive2disk: Drive folders as files under ~/drive

`~/drive/<name>` is a link to a mounted folder. A **Drive folder** is a read-only copy of a Google Drive folder,
synced by the service about once a minute, with the text of every file extracted (OCR included). A **shared space**
is a plain writable folder with no Drive behind it, shared with other machines. `~/drive/README.md` describes this
machine's set-up.

## Start here

- `drive2disk status`: whether access is on, which folders are mounted, which you may write, how fresh each Drive
  folder is ("in sync with Drive as of <time>"), and which files were read by OCR, have no text, or were skipped.
- `drive2disk search <words>`: every term in the same file, across all folders. `--any`, `--after`/`--before`
  (the file's modified date), `--type pdf,jpg`, `--limit N`, `--json`. Each hit is labelled `exact`, `loose`
  (punctuation and spacing ignored), `approx` (one character off, OCR text only: a lead, not a match) or `name`.
- In a Drive folder, `AGENT.md` documents the layout and more commands, run from inside the folder:
  `python3 drive2disk.py ls|show|search ...`.

## Layout of a Drive folder

- `corpus/<path>`: the files as copied from Drive. These are the evidence: cite them by this path.
- `text/<path>.txt`: the extracted text of `corpus/<path>`. `grep -ri <word> ~/drive/<name>/text/` works.
- Google Docs, Sheets and Slides appear as `.gdoc`, `.gsheet`, `.gslides`; their text comes from an export.
- `manifest.jsonl`: one line per Drive item, with how its text was obtained or why it has none.

## What works

- `ls`, `cat`, `grep -r`, `head`, Python's file functions, anything that reads files.
- `find -L ~/drive ...` or `find ~/drive/<name>/ ...`.
- Saving notes, scripts and results in a shared space, for yourself later or for other machines (about 10 s).

## What does not

- `find ~/drive` without `-L` stops at the links and lists nothing below them.
- `rg` is not installed on a fresh Ubuntu machine: use `grep -r`, or install ripgrep.
- Writing in a Drive folder fails ("Read-only file system"). Nothing is ever written back to Google Drive. Keep
  notes in a shared space or outside `~/drive`.
- Audio and video are not transcribed. Google Forms, Sites and items with no export are not copied:
  `drive2disk status` lists every skipped item with the reason.
- Drive's per-file sharing is not copied: everyone given a folder sees all of it.

## Rules

1. **No match does not prove absence.** Exit code 3 ("ABSENCE NOT ESTABLISHED") means a folder is not completely
   synced or extracted: say "not found yet". Even with exit 0, files read by OCR or with no text can hide a term;
   list them with `python3 drive2disk.py ls --method ocr,mixed,none` in the folder.
2. **OCR text can be wrong.** Before relying on a number from an `ocr` or `mixed` file, open the original in
   `corpus/` and check it.
3. **Say how fresh the answer is** when it matters: quote "in sync with Drive as of ..." from search or status.
   A WARNING there means recent Drive changes may be missing.
4. **Shared spaces:** if two machines save the same file, the last save wins; a file another machine added can take
   a few seconds to appear; deleting a file deletes it for everyone.
5. **On "Permission denied" or "Input/output error", run `drive2disk status` first.** If it says ACCESS ENDED, stop
   and tell the person: only they or the admin can give access again. If access is still active, retry once: a
   read right after a save to a space has failed once and then worked. Run `sudo drive2disk reconnect` only when
   status says to.
6. **Never ask for, print or copy a drive2disk token.** To connect another machine, the person approves a pairing
   link in their own browser.

Exit codes of search and status: 0 done; 1 wrong usage or never connected; 2 cannot run here; 3 absence not
established; 4 nothing usable (access ended, nothing mounted).
"""


def cmd_skill(args):
    """Print the agent skill, or with --install add it for Claude Code (~/.claude/skills/drive2disk/SKILL.md, in the
    person's own home, written as them). Nothing is installed unless asked."""
    if "--install" not in args:
        sys.stdout.write(SKILL)
        return 0
    dest = os.path.join(HOME, ".claude", "skills", "drive2disk", "SKILL.md")
    def put(path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            f.write(text)
        os.replace(tmp, path)
        return path
    try:
        as_user(put, dest, SKILL)
    except OSError as e:
        print(f"Could not write {dest}: {e}", file=sys.stderr)
        return 2
    print(f"Installed the drive2disk skill for Claude Code: {dest}\nRemove that folder to uninstall it.")
    return 0


def main(argv):
    if argv[:1] == ["skill"]:                    # the agent guide; --install adds it for Claude Code (opt-in)
        return cmd_skill(argv[1:])
    if argv[:1] == ["store"]:                    # where this home's state, logs and mounts are (runbooks, tests)
        print(STORE)
        return 0
    st = state()
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    if argv[0] == "status":
        return cmd_status(st)
    if argv[0] == "search":
        ensure_guard(st)
        return cmd_search(st, argv[1:])
    if argv[0] == "guard":
        return cmd_guard()
    if argv[0] == "reconnect":
        return cmd_reconnect(st)
    if argv[0] == "folders":
        for f in st["folders"]:
            print(f"{f['title']}\t{f['dir']}")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
