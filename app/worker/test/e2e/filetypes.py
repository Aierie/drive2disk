#!/usr/bin/env python3
"""Every file type the pitch video may show, end to end on the deployed Worker.

1. Makes one synthetic file per type, each carrying a marker that appears nowhere else: an iPhone-style HEIC photo
   (HEVC), a Google Doc, Sheet and Slides deck (uploaded with conversion, so they are native Google files), an EML,
   an Outlook MSG, an IFC model, a DXF drawing, and a recording (speech made by espeak-ng) with a WebVTT transcript
   beside it.
2. `make OUT_DIR` writes them to OUT_DIR/files with files.json (name, type, convert or not, marker). They are then
   uploaded into a new folder in the test account's own Drive with the Google Drive connector (create_file: Google
   formats converted, everything else stored as is), by the agent running this test.
3. Adds the folder to the service as the admin does (the folder link), and waits until it has synced.
4. Mints a reader token for that folder only, connects a fresh Archil machine with the admin page's command, and
   runs `drive2disk search <marker>` for every file, plus `drive2disk status` and a listing.
5. Revokes the token, removes the folder from the service, deletes the machine, and trashes the Drive folder.

Usage (from app/worker):
  python3 test/e2e/filetypes.py make OUT_DIR
  python3 test/e2e/filetypes.py run OUT_DIR DRIVE_FOLDER_ID     (the folder is left for the agent to trash)
Saved output is scrubbed of tokens, keys, disk IDs, Drive IDs and folder links. All content is synthetic.
"""
import base64, json, os, random, re, shlex, subprocess, sys, tempfile, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
D = os.path.dirname(os.path.dirname(HERE))
REPO = os.path.dirname(os.path.dirname(D))
sys.path.insert(0, os.path.join(REPO, "drive2disk", "eval"))
sys.path.insert(0, os.path.join(REPO, "drive2disk", "fixtures", "msg"))
import drive_driver as dd                      # noqa: E402
import make_input as msgmk                     # noqa: E402
import archil                                  # noqa: E402

BASE = os.environ.get("BASE", "https://archil-spike-d.example.workers.dev")
ADMIN_FILE = os.environ.get("ADMIN_TOKEN_FILE", f"{D}/.secrets/ds-admin-token")
MODE = sys.argv[1]
OUT = os.path.abspath(sys.argv[2]); os.makedirs(OUT, exist_ok=True)
CMDF = os.path.join(OUT, ".cmd"); T0 = time.time()
rnd = random.Random()
N = {k: rnd.randrange(10000, 99999) for k in ("heic", "doc", "sheet", "slides", "eml", "msg", "ifc", "dxf", "vtt")}
PFX = "ft" + format(rnd.randrange(16 ** 4), "04x")
FOLDER = None
archil.configure(api_key=os.environ.get("ARCHIL_API_KEY", "key-dummy-proxy-injected"), region="aws-us-east-1", timeout=120)
SECRETS: list = []


def admin_tok():
    return open(ADMIN_FILE).read().strip()


def scrub(t: str) -> str:
    for s in SECRETS + [admin_tok()]:
        if s:
            t = t.replace(s, "<secret>")
    t = re.sub(r"ds[rkv]_[A-Za-z0-9_-]{12,}", "<key>", t)
    t = re.sub(r"dsk-[0-9a-f]{12,}", "dsk-<redacted>", t)
    t = re.sub(r"https://drive\.google\.com/[^\s\"'<>]+", "<folder link>", t)
    t = re.sub(r"\bid=[A-Za-z0-9_-]{20,}", "id=<drive id>", t)
    # A Drive ID mixes digits and capitals; a long snake_case word (a result key) is not one.
    return re.sub(r"\b(?=[A-Za-z0-9_-]*[0-9])(?=[A-Za-z0-9_-]*[A-Z])[A-Za-z0-9_-]{28,}\b", "<id>", t)


def log(*a):
    line = scrub(f"[{time.time() - T0:7.1f}s] " + " ".join(str(x) for x in a))
    print(line, flush=True)
    with open(os.path.join(OUT, "run.log"), "a") as f:
        f.write(line + "\n")


def save(name, text):
    with open(os.path.join(OUT, name), "w") as f:
        f.write(scrub(text))


def api(method, path, body=None):
    req = urllib.request.Request(BASE + path, data=None if body is None else json.dumps(body).encode(), method=method,
                                 headers={"x-drive2disk-token": admin_tok(), "content-type": "application/json", "user-agent": "e2e-filetypes/1"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def upload_bytes(name, parent, data: bytes, mime, convert_to=None) -> str:
    b = "dsboundary9e2a"
    meta = {"name": name, "parents": [parent], **({"mimeType": convert_to} if convert_to else {})}
    body = (f"--{b}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(meta)}\r\n--{b}\r\nContent-Type: {mime}\r\n\r\n").encode() \
        + data + f"\r\n--{b}--".encode()
    r = dd.worker("/d-gwrite", {"kind": "api", "url": f"{dd.UP}?uploadType=multipart&fields=id,mimeType", "method": "POST",
                                "bodyB64": base64.b64encode(body).decode(), "contentType": f"multipart/related; boundary={b}"})
    if r.get("status", 0) >= 300:
        raise RuntimeError(f"upload {name}: {r}")
    return r["json"]["id"]


def run(cmd, **kw):
    p = subprocess.run(cmd, capture_output=True, **kw)
    if p.returncode:
        raise RuntimeError(f"{cmd[0]}: {p.stderr[-400:]!r}")
    return p.stdout


# ---------------------------------------------------------------- the files

def make_files(tmp):
    files = []                                  # (drive name, bytes, upload mime, convert_to, marker, what)
    # HEIC: an ImageMagick-drawn receipt coded as one HEVC frame, wrapped as HEIF (as the fixture's make_input.py)
    png, hevc, heic = (os.path.join(tmp, x) for x in ("r.png", "r.hevc", "r.heic"))
    run(["magick", "-size", "720x220", "xc:white", "-fill", "black", "-pointsize", "32", "-annotate", "+30+80",
         f"Site photo HEIC {N['heic']}", "-annotate", "+30+160", "Crack in slab S3", png])
    run(["ffmpeg", "-loglevel", "error", "-y", "-i", png, "-c:v", "libx265", "-x265-params", "log-level=error",
         "-pix_fmt", "yuv420p", "-frames:v", "1", "-f", "hevc", hevc])
    run([sys.executable, os.path.join(REPO, "drive2disk", "fixtures", "image", "heic-photo", "make_input.py"), hevc, "720", "220", heic])
    files.append(("IMG_4417.HEIC", open(heic, "rb").read(), "image/heic", None, f"HEIC {N['heic']}", "HEIC photo (HEVC)"))
    # Google Doc / Sheet / Slides, converted on upload
    files.append(("Variation notes", f"Variation notes\n\nDOC-{N['doc']} fire doors D-01 to D-06 change to EI60.\n".encode(),
                  "text/plain", "application/vnd.google-apps.document", f"DOC-{N['doc']}", "Google Doc"))
    files.append(("Cost plan", f"item,amount\nSHEET-{N['sheet']},4210.50\nContingency,1200\n".encode(), "text/csv",
                  "application/vnd.google-apps.spreadsheet", f"SHEET-{N['sheet']}", "Google Sheet"))
    from pptx import Presentation
    pr = Presentation(); s = pr.slides.add_slide(pr.slide_layouts[1])
    s.shapes.title.text = f"SLIDES-{N['slides']} Riverside site plan"; s.placeholders[1].text = "Phase 2 programme"
    pp = os.path.join(tmp, "deck.pptx"); pr.save(pp)
    files.append(("Site plan deck", open(pp, "rb").read(), "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                  "application/vnd.google-apps.presentation", f"SLIDES-{N['slides']}", "Google Slides"))
    eml = (f"From: Maya Lindqvist <maya@harbour-trust.example>\r\nTo: Noor Haddad <noor@haddad-etudes.example>\r\n"
           f"Subject: Retaining wall survey\r\nDate: Mon, 09 Mar 2026 10:15:00 +0000\r\nMIME-Version: 1.0\r\n"
           f"Content-Type: text/plain; charset=utf-8\r\n\r\nNoor, the second survey is booked. EML-{N['eml']}\r\n")
    files.append(("retaining-wall.eml", eml.encode(), "message/rfc822", None, f"EML-{N['eml']}", "EML e-mail"))
    import datetime as dt
    m = msgmk.message("Variation 14 approved", "Maya Lindqvist", "maya@harbour-trust.example",
                      [("Noor Haddad", "noor@haddad-etudes.example", 1)], body=f"Approved. MSG-{N['msg']}",
                      sent=dt.datetime(2026, 3, 12, 16, 0, tzinfo=dt.timezone.utc))
    files.append(("variation-14-approved.msg", msgmk.write_cfb(m), "application/vnd.ms-outlook", None, f"MSG-{N['msg']}", "Outlook MSG"))
    ifc = open(os.path.join(REPO, "drive2disk", "fixtures", "ifc", "small-library", "input.ifc")).read() \
        .replace("'Riverside Library'", f"'Riverside Library IFC-{N['ifc']}'")
    files.append(("riverside-library.ifc", ifc.encode(), "application/octet-stream", None, f"IFC-{N['ifc']}", "IFC model"))
    dxf = open(os.path.join(REPO, "drive2disk", "fixtures", "dxf", "title-block", "input.dxf"), "rb").read() \
        .replace(b"A-201", f"DXF-{N['dxf']}".encode())
    files.append(("A-201 ground floor.dxf", dxf, "application/octet-stream", None, f"DXF-{N['dxf']}", "DXF drawing"))
    wav, m4a = os.path.join(tmp, "c.wav"), os.path.join(tmp, "c.m4a")
    run(["espeak-ng", "-v", "en-us", "-s", "150", "-w", wav,
         "Site call. The retaining wall on the north side needs a second survey. Noor will send the model on Friday."])
    run(["ffmpeg", "-loglevel", "error", "-y", "-i", wav, "-c:a", "aac", "-b:a", "48k", m4a])
    files.append(("site-call.m4a", open(m4a, "rb").read(), "audio/mp4", None, None, "recording (no text of its own)"))
    vtt = (f"WEBVTT\n\n00:00:01.000 --> 00:00:04.000\n<v Maya>Site call. The retaining wall on the north side needs a second survey.\n\n"
           f"00:00:04.500 --> 00:00:07.000\n<v Noor>I will send the model on Friday. VTT-{N['vtt']}\n")
    files.append(("site-call.vtt", vtt.encode(), "text/vtt", None, f"VTT-{N['vtt']}", "transcript beside a recording"))
    return files


# ---------------------------------------------------------------- the run

def sh(sb, script, env=None, timeout=280):
    b = base64.b64encode(script.encode()).decode()
    r = sb.exec(f"echo {b} | base64 -d > /tmp/s-$$.sh && bash /tmp/s-$$.sh", env=env or {}, timeout_seconds=timeout)
    return (r.stdout or "") + (r.stderr or "")


def make():
    os.makedirs(os.path.join(OUT, "files"), exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        files = make_files(tmp)
    rows = []
    for name, data, mime, conv, marker, what in files:
        p = os.path.join(OUT, "files", name)
        open(p, "wb").write(data)
        rows.append({"name": name, "path": p, "mime": mime, "convert_to": conv, "marker": marker, "what": what, "bytes": len(data)})
    json.dump({"folder": f"ds-filetypes-{PFX}", "files": rows}, open(os.path.join(OUT, "files.json"), "w"), indent=1)
    log(f"made {len(rows)} synthetic files in files/; folder name ds-filetypes-{PFX}")


def main():
    global FOLDER, SECRETS
    folder_id = sys.argv[3]; SECRETS.append(folder_id)
    spec = json.load(open(os.path.join(OUT, "files.json")))
    FOLDER = spec["folder"]
    files = [(r["name"], None, r["mime"], r["convert_to"], r["marker"], r["what"]) for r in spec["files"]]
    key = tok_id = sb = None
    results = {"folder": FOLDER, "types": {}}
    try:
        t_add = time.time()
        r = api("POST", "/admin/api/folders", {"link": f"https://drive.google.com/drive/folders/{folder_id}"})
        if "key" not in r:
            raise SystemExit(f"add folder: {r}")
        key = r["key"]
        log(f"folder added to the service (key {key})")
        row = {}
        while time.time() - t_add < 900:
            st = api("GET", "/admin/api/state")
            row = next((f for f in st["folders"] if f["key"] == key), {})
            if row.get("ready") or row.get("mirrored_at") or row.get("state") in ("ready", "synced", "idle"):
                break
            time.sleep(5)
        log(f"folder ready after {time.time() - t_add:.0f} s: " + json.dumps({k: row.get(k) for k in ("title", "state", "ready", "files", "phase") if k in row}))
        save("folder-row.json", json.dumps(row, indent=1))
        tr = api("POST", "/admin/api/tokens", {"name": f"{PFX}-reader", "folders": [key], "write": []})
        tok_id = tr["id"]
        fd = os.open(CMDF, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600); os.write(fd, tr["command"].encode()); os.close(fd)
        SECRETS += re.findall(r"DRIVE2DISK_TOKEN='([^']+)'", tr["command"])
        sb = archil.create_sandbox(name=f"{PFX}-reader", base_image="ubuntu:24.04", idle_ttl_seconds=3600, max_ttl_seconds=3 * 3600, on_timeout="delete")
        sh(sb, "export DEBIAN_FRONTEND=noninteractive; apt-get update -qq >/dev/null 2>&1; apt-get install -y -qq curl ca-certificates sudo procps >/dev/null 2>&1; echo ok", timeout=600)
        t = time.time()
        out = sh(sb, 'cd /root; bash -c "$PASTE" 2>&1; echo "exit=$?"', {"PASTE": open(CMDF).read().strip()}, timeout=290)
        save("connect.txt", out)
        log(f"machine connected in {time.time() - t:.0f} s: {out.strip().splitlines()[-1] if out.strip() else ''}")
        st_out = sh(sb, "cd /root; drive2disk status 2>&1 | head -40")
        save("status.txt", st_out)
        ls_out = sh(sb, f"cd /root; ls -la ~/drive/; echo; ls -la ~/drive/{shlex.quote(FOLDER)}/ ; echo; find -L ~/drive/{shlex.quote(FOLDER)}/corpus -type f | sed 's#^/root/##' | sort; echo; find -L ~/drive/{shlex.quote(FOLDER)}/text -type f | sed 's#^/root/##' | sort")
        save("listing.txt", ls_out)
        for name, data, mime, conv, marker, what in files:
            if not marker:
                continue
            o = sh(sb, f"cd /root; drive2disk search {shlex.quote(marker)} 2>&1")
            save(f"search-{re.sub(r'[^a-z0-9]+', '-', what.lower()).strip('-')}.txt", o)
            ok = bool(re.search(r"^1 files match", o, re.M)) and marker in o
            results["types"][what] = {"file": name, "marker": marker, "found": ok,
                                      "hit": next((l.strip() for l in o.splitlines() if l.startswith("[")), "")}
            log(f"{'FOUND ' if ok else 'MISSING'} {what}: drive2disk search {marker!r}")
        o = sh(sb, "cd /root; drive2disk search 'retaining wall' 2>&1")
        save("search-transcript-words.txt", o)
        results["transcript_link"] = "transcript of: site-call.m4a" in o
        log(f"transcript hit names the recording: {results['transcript_link']}")
        o = sh(sb, "cd /root; drive2disk search --type eml --regex '^From: .*maya@harbour-trust' '^Date: .* Mar 2026' 2>&1")
        save("search-eml-by-sender-and-month.txt", o)
        results["eml_by_sender_month"] = "retaining-wall.eml" in o
        o = sh(sb, "cd /root; drive2disk search --regex '^(From|Date): .*(maya@harbour-trust|Mar 2026)' --any --limit 5 2>&1 | head -30")
        save("search-mail-any.txt", o)
        log(f"EML by sender and month (search --type eml --regex): {results['eml_by_sender_month']}")
    finally:
        if tok_id:
            try:
                api("POST", f"/admin/api/tokens/{tok_id}/revoke", {}); log("token revoked")
            except Exception as e:
                log("LEFTOVER token:", type(e).__name__)
        if sb:
            try:
                sb.delete(); log("machine deleted")
            except Exception as e:
                log("LEFTOVER machine:", type(e).__name__)
        if key:
            try:
                api("POST", f"/admin/api/folders/{key}/remove", {}); log("folder removed from the service")
            except Exception as e:
                log("LEFTOVER service folder:", type(e).__name__, str(e)[:120])
        save("results.json", json.dumps(results, indent=1))
        if os.path.exists(CMDF):
            os.remove(CMDF)


if __name__ == "__main__":
    make() if MODE == "make" else main()
