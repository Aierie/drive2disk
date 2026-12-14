#!/usr/bin/env python3
"""A real sync failure on the deployed service, and the alert it must cause (results/alerts-prod.md).

The failure is real Drive state, not a planted fault: a synced Drive folder put in the Drive trash. Every sync job
checks the folder first (src/folders.ts folderMeta) and refuses a trashed one, so the folder goes to "error" at its
next sync and stays there on every retry. That is deterministic: nothing depends on timing or on Archil.

Drive actions are not done by this script (the service only reads Drive): make a folder with a synthetic file, and
trash it, with any Drive tool or by hand. The steps:

  qa-alert-failure.py add <folder link>         adds the folder, waits until it is ready; prints its key
  (trash the folder in Drive)
  qa-alert-failure.py watch <key> firing        waits for the folder's error, the condition, and the alert at the
                                                test receiver (mail and signed webhook); writes checks
  then either restore the folder in Drive and   qa-alert-failure.py watch <key> resolved   ("syncs again")
  or                                            qa-alert-failure.py remove <key>, then watch <key> removed

  qa-alert-failure.py timeline <minutes> <key>...   every 30 s: each folder's state, its alert condition (since,
                                                fires_at, fired_at) and every alert about it that reached the
                                                receiver; logs only changes, and writes timeline.json (pass 13:
                                                a retry must not move fires_at, and no "syncs again" while failing)

Reads the admin token from app/worker/.secrets/ds-admin-token and the receiver's read key from
app/worker/.secrets/mailcatch-read-key; prints neither. Logs go to $OUT (default ./alert-failure-run).
"""
import json, os, sys, time, urllib.request, urllib.error

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SECRETS = os.path.join(ROOT, "app", "worker", ".secrets")
BASE = os.environ.get("D2D_BASE", "https://archil-spike-d.example.workers.dev")
RECV = os.environ.get("D2D_RECEIVER", "https://drive2disk-mailcatch.example.workers.dev")
OUT = os.environ.get("OUT", "alert-failure-run")
os.makedirs(OUT, exist_ok=True)
LOG = open(os.path.join(OUT, "run.log"), "a")
REDACT = [(BASE.split("//")[1], "drive2disk.example.workers.dev"), (RECV.split("//")[1], "mailcatch.example.workers.dev")]


def secret(name):
    return open(os.path.join(SECRETS, name)).read().strip()


def red(s):
    for a, b in REDACT:
        s = s.replace(a, b)
    return s


def log(msg, **kv):
    line = json.dumps({"t": time.strftime("%H:%M:%S", time.gmtime()), "msg": msg, **kv})
    print(red(line), flush=True)
    LOG.write(red(line) + "\n"); LOG.flush()


def call(url, key, body=None):
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), method="GET" if body is None else "POST",
                                 headers={"authorization": f"Bearer {key}", "content-type": "application/json", "user-agent": "drive2disk-qa/1"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return {"http": e.code, **(json.loads(e.read() or b"{}"))}


def admin(path, body=None):
    return call(BASE + path, secret("ds-admin-token"), body)


def folder(key):
    return next((f for f in admin("/admin/api/state").get("folders", []) if f["key"] == key), None)


def receiver(kind):
    return call(f"{RECV}/{kind}", secret("mailcatch-read-key"))


def events_for(title, since_ms):
    """Alert events about this folder that reached the receiver after since_ms: (mail, hooks)."""
    mails = [m for m in receiver("mail") if m["at"] >= since_ms and title in (m.get("subject") or "") + (m.get("text") or "")]
    hooks = [h for h in receiver("hooks") if h["at"] >= since_ms and h.get("verified")
             and any(e.get("folder") == title for e in ((h.get("payload") or {}).get("data") or {}).get("events", []))]
    return mails, hooks


def add(link):
    r = admin("/admin/api/folders", {"link": link})
    if "key" not in json.dumps(r):
        log("add failed", answer=r); sys.exit(1)
    key = r.get("key") or (r.get("folder") or {}).get("key")
    log("added", key=key)
    t0 = time.time()
    while time.time() - t0 < 900:
        f = folder(key)
        if f and f["state"] == "ready" and f.get("lastSyncedAt"):
            log("ready", key=key, seconds=round(time.time() - t0)); print(key); return
        time.sleep(10)
    log("not ready after 15 min", key=key); sys.exit(1)


def watch(key, until, timeout_min=60):
    f0 = folder(key)
    title = f0["title"] if f0 else os.environ.get("TITLE", "")
    since = int(time.time() * 1000) - 60_000 if until != "firing" else int(time.time() * 1000) - 120_000
    t0, seen_state, checks = time.time(), None, {}
    while time.time() - t0 < timeout_min * 60:
        f = folder(key)
        st = (f or {}).get("state", "gone")
        if st != seen_state:
            log("folder state", key=key, state=st, error=(f or {}).get("lastError")); seen_state = st
        al = admin("/admin/api/alerts")
        mine = lambda xs: [x for x in xs if x.get("subject") == title]
        mails, hooks = events_for(title, since)
        want = {"firing": "firing", "resolved": "resolved", "removed": "resolved"}[until]
        hit = [h for h in hooks if any(e.get("status") == want and e.get("folder") == title for e in h["payload"]["data"]["events"])]
        hit_mail = [m for m in mails if (want == "firing" and "keeps failing" in m["text"]) or (want == "resolved" and ("syncs again" in m["text"] or "No longer watched" in m["text"]))]
        if hit and hit_mail:
            ev = next(e for e in hit[-1]["payload"]["data"]["events"] if e.get("folder") == title and e.get("status") == want)
            checks = {"until": until, "folder_state": st, "waiting": mine(al.get("waiting", [])), "open": mine(al.get("open", [])),
                      "webhook_event": ev, "webhook_verified": hit[-1]["verified"], "webhook_signatures": hit[-1]["signatures"],
                      "mail_subject": hit_mail[-1]["subject"], "mail_text": hit_mail[-1]["text"],
                      "mail_auth": hit_mail[-1]["authentication_results"], "minutes": round((time.time() - t0) / 60, 1)}
            log("alert reached the receiver", **{k: checks[k] for k in ("webhook_event", "mail_subject", "minutes")})
            open(os.path.join(OUT, f"checks-{until}.json"), "w").write(red(json.dumps(checks, indent=1)) + "\n")
            return
        if int(time.time() - t0) % 120 < 15:
            log("waiting", waiting=len(mine(al.get("waiting", []))), open=len(mine(al.get("open", []))), last_digest=al.get("last_digest"))
        time.sleep(15)
    log(f"no {until} alert within {timeout_min} min"); sys.exit(1)


def timeline(minutes, keys):
    titles = {}
    for k in keys:
        f = folder(k)
        titles[k] = f["title"] if f else k
    since, t0, last, rows = int(time.time() * 1000) - 120_000, time.time(), {}, []
    while time.time() - t0 < minutes * 60:
        al = admin("/admin/api/alerts")
        mails, hooks = receiver("mail"), receiver("hooks")
        for k, title in titles.items():
            f = folder(k) or {}
            cond = [dict(x, list=n) for n in ("waiting", "open") for x in al.get(n, []) if x.get("subject") == title]
            evs = [{"at": h["at"], "verified": h.get("verified"), "status": e.get("status"), "since": e.get("since"), "event_at": e.get("at"), "message": e.get("message")}
                   for h in hooks if h["at"] >= since for e in ((h.get("payload") or {}).get("data") or {}).get("events", []) if e.get("folder") == title]
            ms = [{"at": m["at"], "subject": m.get("subject")} for m in mails if m["at"] >= since and title in (m.get("subject") or "") + (m.get("text") or "")]
            now = {"state": f.get("state", "gone"), "error": f.get("lastError"), "condition": cond, "hooks": evs, "mail": ms}
            if now != last.get(k):
                log("change", key=k, **now); rows.append({"t": time.strftime("%H:%M:%S", time.gmtime()), "key": k, **now}); last[k] = now
        open(os.path.join(OUT, "timeline.json"), "w").write(red(json.dumps(rows, indent=1)) + "\n")
        time.sleep(30)


def remove(key):
    log("remove", answer=admin(f"/admin/api/folders/{key}/remove", {}))


if __name__ == "__main__":
    cmd, arg = sys.argv[1], sys.argv[2]
    {"timeline": lambda: timeline(float(arg), sys.argv[3:]), "add": lambda: add(arg), "watch": lambda: watch(arg, sys.argv[3] if len(sys.argv) > 3 else "firing"), "remove": lambda: remove(arg)}[cmd]()
