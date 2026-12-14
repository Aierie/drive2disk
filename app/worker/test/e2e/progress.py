#!/usr/bin/env python3
"""Indexing progress, end to end on the deployed Worker: what the admin and an agent see while a sync runs.

Uses the file-type set (filetypes.py make) plus scanned ledgers (image-only PDFs, OCR'd on the sync's exec VM), all
synthetic, uploaded into a new Drive folder by the agent running this test (Google Drive connector).

1. Adds the folder and records the admin API's view of it every 3 s (state, phase, progress, indexing counts) until
   it is ready, with screenshots of the admin page while it copies and while it reads file text.
2. Mints a reader token for that folder, connects a fresh Archil machine, saves `drive2disk status` and searches
   every marker (file types and scans).
3. Writes OUT/ready-for-change and waits for OUT/go2: the agent then adds more scans to the Drive folder. While the
   second update runs, it records `drive2disk status` on the machine (the INDEXING lines an agent reads) and the
   admin view, until the new files are searchable on the machine.
4. Revokes the token, deletes the machine, removes the folder from the service. The agent trashes the Drive folder.

Usage (from app/worker):  python3 test/e2e/progress.py run OUT_DIR DRIVE_FOLDER_ID SCANS_JSON [SCANS2_JSON]
OUT_DIR holds files.json from filetypes.py make. Saved output is scrubbed as in filetypes.py.
"""
import json, os, re, shlex, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import filetypes as ft                          # noqa: E402  (reads sys.argv: run OUT FOLDER)

OUT, FOLDER_ID = ft.OUT, sys.argv[3]
SCANS = json.load(open(sys.argv[4]))
SCANS2 = json.load(open(sys.argv[5])) if len(sys.argv) > 5 else []
ft.SECRETS.append(FOLDER_ID)
log, save, api, sh = ft.log, ft.save, ft.api, ft.sh
FOLDER_NAME = ""


def row_of(key):
    st = api("GET", "/admin/api/state")
    return next((f for f in st["folders"] if f["key"] == key), {})


def compact(r):
    s = r.get("summary") or {}
    return {"state": r.get("state"), "phase": r.get("phase"), "progress": r.get("progress"), "indexing": s.get("indexing"),
            "pendingChanges": r.get("pendingChanges")}


def shot(page, name):
    """page: whether to take it. The admin page, signed in, by test/e2e/admin-shot.mjs (Node Playwright)."""
    if not page:
        return
    import subprocess
    p = subprocess.run(["node", os.path.join(os.path.dirname(os.path.abspath(__file__)), "admin-shot.mjs"), os.path.join(OUT, name), FOLDER_NAME],
                       capture_output=True, text=True, timeout=120, cwd=ft.D)
    if p.returncode:
        log(f"screenshot {name} failed: {ft.scrub(p.stderr[-200:])}"); return
    txt = open(os.path.join(OUT, name.replace(".png", ".txt"))).read()
    save(name.replace(".png", ".txt"), txt)
    log(f"screenshot {name}: " + " | ".join(l.strip() for l in txt.splitlines() if any(w in l for w in ("Reading file text", "Copying", "Indexed", "Needs reindexing")))[:300])


def watch(key, page, until, tag, every=3, limit=2400, machine=None):
    """Record the admin view (and, given a machine, its drive2disk status) until until(row) or the limit."""
    t0, last, shots, rows = time.time(), None, set(), []
    while time.time() - t0 < limit:
        r = row_of(key)
        c = compact(r)
        if c != last:
            rows.append({"t": round(time.time() - t0, 1), **c})
            with open(os.path.join(OUT, f"admin-{tag}.jsonl"), "a") as f:
                f.write(ft.scrub(json.dumps(rows[-1])) + "\n")
            last = c
        ex = (c["progress"] or {}).get("extract") or {}
        for want, cond in (("copying", c["phase"] == "copying"), ("extracting", c["phase"] == "extracting" and ex.get("files"))):
            if cond and want not in shots and page:
                shots.add(want); shot(page, f"page-{tag}-{want}.png")
        if machine and int(time.time() - t0) % 15 < every:
            o = sh(machine, "cd /root; drive2disk status 2>&1 | grep -E 'INDEXING|NEEDS REINDEXING|ABSENCE|WARNING|in sync' | head -8")
            with open(os.path.join(OUT, f"machine-status-{tag}.txt"), "a") as f:
                f.write(ft.scrub(f"--- t={time.time() - t0:.0f}s admin phase={c['phase']}\n{o}"))
        if until(r):
            return rows
        time.sleep(every)
    raise SystemExit(f"{tag}: not done after {limit} s: {json.dumps(last)[:300]}")


def main():
    spec = json.load(open(os.path.join(OUT, "files.json")))
    global FOLDER_NAME
    name = FOLDER_NAME = spec["folder"]
    markers = [(r["what"], r["marker"]) for r in spec["files"] if r["marker"]] + [(s["name"], s["marker"]) for s in SCANS]
    key = tok_id = sb = None
    res = {"folder": name}
    try:
        page = True
        t_add = time.time()
        r = api("POST", "/admin/api/folders", {"link": f"https://drive.google.com/drive/folders/{FOLDER_ID}"})
        key = r["key"]; log(f"folder added (key {key})")
        rows = watch(key, page, lambda r: r.get("state") == "ready", "first")
        res["first_sync_s"] = round(time.time() - t_add)
        ex = [x for x in rows if (x.get("progress") or {}).get("extract")]
        res["first_extract_updates"] = len(ex)
        log(f"ready after {res['first_sync_s']} s; {len(rows)} distinct admin views, {len(ex)} with extraction progress")
        log("final indexing: " + json.dumps(rows[-1].get("indexing")))
        shot(page, "page-first-ready.png")

        tr = api("POST", "/admin/api/tokens", {"name": f"{ft.PFX}-progress", "folders": [key], "write": []})
        tok_id = tr["id"]
        fd = os.open(ft.CMDF, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600); os.write(fd, tr["command"].encode()); os.close(fd)
        ft.SECRETS.extend(re.findall(r"DRIVE2DISK_TOKEN='([^']+)'", tr["command"]))
        sb = ft.archil.create_sandbox(name=f"{ft.PFX}-progress", base_image="ubuntu:24.04", idle_ttl_seconds=3600, max_ttl_seconds=3 * 3600, on_timeout="delete")
        sh(sb, "export DEBIAN_FRONTEND=noninteractive; apt-get update -qq >/dev/null 2>&1; apt-get install -y -qq curl ca-certificates sudo procps >/dev/null 2>&1; echo ok", timeout=600)
        out = sh(sb, 'cd /root; bash -c "$PASTE" 2>&1; echo "exit=$?"', {"PASTE": open(ft.CMDF).read().strip()}, timeout=290)
        save("connect.txt", out); log("machine connected: " + (out.strip().splitlines()[-1] if out.strip() else ""))
        st = sh(sb, "cd /root; drive2disk status 2>&1"); save("status-after-first.txt", st)
        res["status_has_indexing"] = "INDEXING: up to date" in st
        found = {}
        for what, m in markers:
            o = sh(sb, f"cd /root; drive2disk search {shlex.quote(m)} 2>&1")
            found[what] = bool(re.search(r"^1 files match", o, re.M))
        res["found_first"] = found
        log(f"markers found after the first sync: {sum(found.values())}/{len(found)}; missing: {[k for k, v in found.items() if not v]}")
        o = sh(sb, f"cd /root; drive2disk search {shlex.quote(SCANS[0]['marker'])} 2>&1"); save("search-scan.txt", o)

        if SCANS2:
            open(os.path.join(OUT, "ready-for-change"), "w").write("add the second scans now, then touch go2\n")
            log("waiting for go2 (the agent adds more scans to the Drive folder)")
            t = time.time()
            while not os.path.exists(os.path.join(OUT, "go2")):
                if time.time() - t > 1800:
                    raise SystemExit("no go2 after 30 min")
                time.sleep(5)
            t2 = time.time()
            started = lambda r: r.get("state") == "syncing" or r.get("pendingChanges")
            watch(key, None, started, "second-wait", every=3, limit=600)
            rows2 = watch(key, page, lambda r: r.get("state") == "ready" and not r.get("pendingChanges"), "second", machine=sb)
            res["second_sync_s"] = round(time.time() - t2)
            log(f"second update done after {res['second_sync_s']} s; final indexing: " + json.dumps(rows2[-1].get("indexing")))
            # Right after the publish, a mounted reader may see a half-replaced store. Every answer must then be a hit
            # or ABSENCE NOT ESTABLISHED (exit 3); a plain "no match" (exit 0) is a false negative.
            imm = {}
            for s in SCANS2:
                o = sh(sb, f"cd /root; drive2disk search {shlex.quote(s['marker'])} >/tmp/o 2>&1; echo rc=$?; cat /tmp/o")
                rc = int(re.search(r"rc=(\d+)", o).group(1))
                hit = bool(re.search(r"^[1-9]\d* files match", o, re.M)) and s["marker"] in o
                imm[s["name"]] = (f"found (exit {rc})" if hit else "not established (exit 3)" if rc == 3 else f"FALSE NEGATIVE (exit {rc})")
            res["second_immediately"] = imm
            log("right after the publish: " + json.dumps(imm))
            st = sh(sb, "cd /root; drive2disk status 2>&1"); save("status-after-second.txt", st)
            res["status_traceback_after_second"] = "Traceback" in st
            # The publish race is brief: run status a few more times straight away and count any traceback.
            more = [sh(sb, "cd /root; drive2disk status >/tmp/s 2>&1; echo rc=$?; grep -c Traceback /tmp/s") for _ in range(5)]
            save("status-after-second-repeats.txt", "\n---\n".join(more))
            res["status_repeats_with_traceback"] = sum(1 for o in more if re.search(r"^[1-9]", o.strip().splitlines()[-1] if o.strip() else "0"))
            time.sleep(30)
            st = sh(sb, "cd /root; drive2disk status 2>&1"); save("status-after-second-30s.txt", st)
            found2 = {}
            for s in SCANS2:
                o = sh(sb, f"cd /root; drive2disk search {shlex.quote(s['marker'])} 2>&1")
                found2[s["name"]] = bool(re.search(r"^1 files match", o, re.M))
            res["found_second"] = found2
            log(f"second scans found 30 s after the publish: {sum(found2.values())}/{len(found2)}")
            seen = open(os.path.join(OUT, "machine-status-second.txt")).read() if os.path.exists(os.path.join(OUT, "machine-status-second.txt")) else ""
            res["machine_saw_update_line"] = "an update is running" in seen
            res["machine_saw_files_to_go"] = "to go" in seen
            log(f"machine saw the update line: {res['machine_saw_update_line']}; with files to go: {res['machine_saw_files_to_go']}")
    finally:
        if tok_id:
            try: api("POST", f"/admin/api/tokens/{tok_id}/revoke", {}); log("token revoked")
            except Exception as e: log("LEFTOVER token:", type(e).__name__)
        if sb:
            try: sb.delete(); log("machine deleted")
            except Exception as e: log("LEFTOVER machine:", type(e).__name__)
        if key:
            try: api("POST", f"/admin/api/folders/{key}/remove", {}); log("folder removed from the service")
            except Exception as e: log("LEFTOVER service folder:", type(e).__name__, str(e)[:120])
        save("results.json", json.dumps(res, indent=1))
        if os.path.exists(ft.CMDF):
            os.remove(ft.CMDF)


if __name__ == "__main__":
    main()
