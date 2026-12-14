#!/usr/bin/env python3
"""What marks a Google-native file as changed, and does the sync re-export it? (gap 18)

    python3 drive2disk/eval/change_detect.py LAB_JSON STORE_KEY OUT_JSONL [--wait 150]

For each action on a lab Doc (export only, set viewedByMeTime, add a comment, rename and rename back, replace the
content), records: the file's metadata before and after (version, modifiedTime, viewedByMeTime, headRevisionId);
what a private change-feed cursor (separate from the engine's) reports; then, after one engine tick or more, the
engine's tick record for the lab folder (relevant? started a sync?) and the disk record of the file (manifest v2:
rendition.fetched_at, content.text_sha, text_changed_at), to see whether it was re-exported and whether its text
changed.
"""
from __future__ import annotations

import json, subprocess, sys, time, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import drive_driver as d

W = "https://archil-spike-d.example.workers.dev"
FIELDS = "id,name,version,modifiedTime,viewedByMeTime,headRevisionId,md5Checksum,size"


def meta(fid: str) -> dict:
    return d.api(f"{d.API}/{fid}?fields={FIELDS}")


def feed(token: str) -> tuple[list, str]:
    out = []
    while True:
        j = d.api(f"https://www.googleapis.com/drive/v3/changes?pageToken={token}&pageSize=1000&fields=nextPageToken,newStartPageToken,changes(fileId,removed,time,changeType,file(name,version,modifiedTime,viewedByMeTime,trashed))")
        out += j.get("changes", [])
        if j.get("nextPageToken"):
            token = j["nextPageToken"]; continue
        return out, j["newStartPageToken"]


def engine(key: str, n: int = 6) -> dict:
    req = urllib.request.Request(f"{W}/ds/folders?ticks={n}", headers={"user-agent": "vb-check/1", "x-admin-key": "proxy-injected"})
    j = json.load(urllib.request.urlopen(req, timeout=60))
    f = next((x for x in j["folders"] if x["key"] == key), {})
    ticks = [{k: t.get(k) for k in ("at", "relevant", "started", "verified", "note")} for t in j["ticks"]]
    return {"state": f.get("state"), "ticks": ticks}


def disk_record(key: str, path: str) -> dict:
    """The file's manifest v2 record on the disk: when its export was fetched, its text hash and when that changed."""
    cmd = f"cd /mnt/archil/d/spike-d/store/{key} && grep -F '\"{path}\"' manifest.jsonl | head -1"
    r = json.loads(subprocess.run([sys.executable, str(HERE.parent / "archil" / "ax.py"), "run", "--ro", "--json", cmd], capture_output=True, text=True).stdout)
    lines = (r.get("stdout") or "").strip().splitlines()
    rec = json.loads(lines[0]) if lines and lines[0].startswith("{") else {}
    rd, c = rec.get("rendition") or {}, rec.get("content") or {}
    return {"path": rec.get("path"), "state": rec.get("state"), "version": ((rec.get("source") or {}).get("rev") or {}).get("version"),
            "fetched_at": rd.get("fetched_at"), "text_sha": c.get("text_sha"), "text_changed_at": c.get("text_changed_at"),
            "checked_at": rec.get("checked_at"), "pending": rec.get("pending")}


def main() -> int:
    lab = json.loads(Path(sys.argv[1]).read_text()); key = sys.argv[2]; outp = Path(sys.argv[3])
    wait = int(sys.argv[sys.argv.index("--wait") + 1]) if "--wait" in sys.argv else 150
    doc = lab["twin#1"]["id"] if False else lab["No download"]["id"]       # a small Doc with no name clash
    disk_path = "No download.gdoc"
    token = d.api("https://www.googleapis.com/drive/v3/changes/startPageToken")["startPageToken"]
    actions = [
        ("export only (3 exports, md/docx/txt)", lambda: [d.worker("/d-gwrite", {"kind": "api", "raw": True, "url": f"{d.API}/{doc}/export?mimeType={m}"}) for m in ("text/markdown", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "text/plain")]),
        ("set viewedByMeTime (what a view records)", lambda: d.api(f"{d.API}/{doc}?fields=id,viewedByMeTime", "PATCH", {"viewedByMeTime": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())})),
        ("add a comment", lambda: d.api(f"{d.API}/{doc}/comments?fields=id", "POST", {"content": "CHANGE-TEST-COMMENT"})),
        ("rename and rename back", lambda: (d.rename(doc, "No download (renamed)"), time.sleep(5), d.rename(doc, "No download"))),
        ("replace the content (new text)", lambda: d.api(f"{d.UP}/{doc}?uploadType=media&fields=id,modifiedTime", "PATCH", "<p>NODOWNLOAD-MARK total 2,222.22</p><p>EDITED-MARK 3,333.33</p>", "text/html")),
    ]
    rows = []
    before_disk = disk_record(key, disk_path)
    for name, act in actions:
        m0 = meta(doc); t0 = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        try:
            act(); err = None
        except Exception as e:
            err = str(e)[:300]
        time.sleep(3)
        m1 = meta(doc)
        # the feed lags (gap 17): read it after the engine has had time for a tick
        time.sleep(wait)
        ch, token = feed(token)
        mine = [c for c in ch if c.get("fileId") == doc]
        after_disk = disk_record(key, disk_path)
        eng = engine(key)
        row = {"action": name, "at": t0, "error": err,
               "meta_before": {k: m0.get(k) for k in ("version", "modifiedTime", "viewedByMeTime", "headRevisionId")},
               "meta_after": {k: m1.get(k) for k in ("version", "modifiedTime", "viewedByMeTime", "headRevisionId")},
               "feed_entries_for_file": len(mine), "feed_sample": mine[:2], "feed_total": len(ch),
               "engine_ticks_after": [t for t in eng["ticks"] if (t["at"] or "") >= t0],
               "disk_before": before_disk, "disk_after": after_disk,
               "re_exported": after_disk.get("fetched_at") != before_disk.get("fetched_at"),
               "text_changed": after_disk.get("text_sha") != before_disk.get("text_sha")}
        before_disk = after_disk
        rows.append(row)
        print(json.dumps({k: row[k] for k in ("action", "error", "feed_entries_for_file", "re_exported", "text_changed")}),
              "version", row["meta_before"]["version"], "->", row["meta_after"]["version"],
              "| modified", row["meta_before"]["modifiedTime"], "->", row["meta_after"]["modifiedTime"],
              "| ticks", [(t["relevant"], t["started"]) for t in row["engine_ticks_after"]], flush=True)
        outp.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
