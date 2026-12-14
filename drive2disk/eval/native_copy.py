#!/usr/bin/env python3
"""Build the ground-truth copy of the eval corpus with Google-native files, in the test account's own Drive.

    python3 drive2disk/eval/native_copy.py WORLD MAP_OUT [--root-name ds-native-copy] [--workers 6]

Same tree as the eval corpus (Drive folder `corpus`, which is only read: listed, and its files copied):
- text invoices and purchase orders (pdf or txt, not scans) become Google Docs, uploaded as HTML with conversion:
  the lines above and below the line items as paragraphs, the line items as a two-column table;
- payment runs, vendor statements and bank statements become Google Sheets, uploaded as xlsx with conversion:
  columns from the text's header line, amounts as numbers formatted #,##0.00, ISO dates as dates;
- everything else is a server-side copy (files.copy) of the eval file, bytes unchanged.
Converted files are named without the extension, as Drive's own "open with Google Docs" does. The text in the world's
private docs.jsonl is the source of each converted document, so the answer key's invoice numbers and totals hold.

MAP_OUT (JSON) maps each world path to {id, how, mime, name}. The run resumes: files already present by name in
their folder are kept. Writes go through the Worker's test route (/d-gwrite, the full-access test token).
"""
from __future__ import annotations

import argparse, base64, datetime as dt, html, io, json, re, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import drive_driver as d

EVAL_ID = "<drive-id>"
API, UP = d.API, d.UP
DOC, SHEET = "application/vnd.google-apps.document", "application/vnd.google-apps.spreadsheet"
AMT = re.compile(r"^-?\$?(\d{1,3}(?:,\d{3})+|\d+)\.\d\d$")
ITEM = re.compile(r"^(\S.*?)\s{2,}(-?[\d,]+\.\d\d)\s*$")


def call(op: dict, tries: int = 6) -> dict:
    for i in range(tries):
        try:
            r = d.worker("/d-gwrite", op)
        except Exception as e:  # Worker hiccup
            r = {"status": 599, "json": str(e)}
        st = r.get("status", 0)
        if st < 300 and "error" not in r:
            return r["json"]
        if st in (403, 429, 500, 502, 503, 599) and i < tries - 1:
            time.sleep(2 ** i)
            continue
        raise RuntimeError(f"{op.get('method')} {op.get('url')}: {str(r)[:400]}")
    raise RuntimeError("unreachable")


def multipart(meta: dict, data: bytes, mime: str) -> tuple[str, str]:
    b = "dsnative5e1b"
    body = (f"--{b}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(meta)}\r\n"
            f"--{b}\r\nContent-Type: {mime}\r\n\r\n").encode() + data + f"\r\n--{b}--".encode()
    return base64.b64encode(body).decode(), f"multipart/related; boundary={b}"


def upload_convert(name: str, parent: str, data: bytes, mime: str, to: str) -> str:
    b64, ct = multipart({"name": name, "parents": [parent], "mimeType": to}, data, mime)
    return call({"kind": "api", "url": f"{UP}?uploadType=multipart&fields=id", "method": "POST", "bodyB64": b64, "contentType": ct})["id"]


def doc_html(text: str) -> bytes:
    """Paragraphs, with each run of 'description   amount' lines as a two-column table."""
    out, rows = [], []
    def flush():
        if rows:
            out.append("<table border='1'>" + "".join(f"<tr><td>{html.escape(a)}</td><td style='text-align:right'>{html.escape(b)}</td></tr>" for a, b in rows) + "</table>")
            rows.clear()
    for line in text.splitlines():
        m = ITEM.match(line)
        if m:
            rows.append((m.group(1).strip(), m.group(2)))
            continue
        flush()
        if line.strip():
            out.append(f"<p>{html.escape(line.strip())}</p>")
    flush()
    return ("<html><head><meta charset='utf-8'></head><body>" + "".join(out) + "</body></html>").encode()


def tokens(line: str) -> list[tuple[int, int, str]]:
    return [(m.start(), m.end(), m.group(0)) for m in re.finditer(r"\S+(?: \S+)*", line)]


def sheet_xlsx(text: str, title: str) -> bytes:
    """Rows from the text: the header line (the first with 3+ columns) fixes the columns; later tokens go to the
    column they overlap most (amounts are right-aligned under their heading)."""
    import openpyxl
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = title[:31] or "Sheet1"
    lines = text.splitlines()
    hdr_i = next((i for i, l in enumerate(lines) if len(re.split(r"\s{2,}", l.strip())) >= 3 and not AMT.match(l.split()[-1])), None)
    cols = tokens(lines[hdr_i]) if hdr_i is not None else []
    for i, line in enumerate(lines, 1):
        if not line.strip():
            continue
        toks = tokens(line)
        in_table = hdr_i is not None and i - 1 >= hdr_i and (line[0] == " " or toks[0][0] < cols[0][1] and line[:2] != "  "
                   and (i - 1 == hdr_i or not re.match(r"[A-Za-z]+ [a-z]+\s{2,}", line)))
        if not in_table:
            cells = {j + 1: t[2] for j, t in enumerate(toks)}       # outside the table: successive cells
        else:
            cells = {}
            for s, e, t in toks:
                best = max(range(len(cols)), key=lambda k: (min(e, cols[k][1]) - max(s, cols[k][0]), -abs((s + e) / 2 - (cols[k][0] + cols[k][1]) / 2)))
                c = best + 1
                while c in cells:
                    c += 1
                cells[c] = t
        for c, v in cells.items():
            cell = ws.cell(row=i, column=c)
            if AMT.match(v):
                cell.value = float(v.replace(",", "").replace("$", "")); cell.number_format = "#,##0.00"
            elif re.fullmatch(r"\d{4}-\d\d-\d\d", v):
                cell.value = dt.datetime.strptime(v, "%Y-%m-%d"); cell.number_format = "yyyy-mm-dd"
            elif re.fullmatch(r"\d{1,9}", v):
                cell.value = int(v)
            else:
                cell.value = v
    bio = io.BytesIO(); wb.save(bio)
    return bio.getvalue()


def list_tree(root: str) -> dict[str, dict]:
    """path -> {id, mime} for every item under root (read-only listing)."""
    out, level = {}, [(root, "")]
    while level:
        nxt = []
        for fid, base in level:
            tok = None
            while True:
                q = f"'{fid}' in parents and trashed = false"
                url = f"{API}?q={d.urllib.parse.quote(q)}&fields=nextPageToken,files(id,name,mimeType)&pageSize=1000" + (f"&pageToken={tok}" if tok else "")
                j = call({"kind": "api", "url": url, "method": "GET"})
                for f in j.get("files", []):
                    p = base + f["name"]
                    out[p] = {"id": f["id"], "mime": f["mimeType"]}
                    if f["mimeType"] == d.FOLDER:
                        nxt.append((f["id"], p + "/"))
                tok = j.get("nextPageToken")
                if not tok:
                    break
        level = nxt
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("world"); ap.add_argument("map_out")
    ap.add_argument("--root-name", default="ds-native-copy")
    ap.add_argument("--company", default="harrowgate-tools-inc")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    docs = [json.loads(l) for l in open(Path(a.world) / "private" / "docs.jsonl")]
    docs = [x for x in docs if x["company"] == a.company]
    root = next((f for f in d.children("root") if f["name"] == a.root_name and f["mimeType"] == d.FOLDER), None)
    root_id = root["id"] if root else call({"kind": "api", "url": f"{API}?fields=id", "method": "POST", "body": {"name": a.root_name, "mimeType": d.FOLDER, "parents": ["root"]}})["id"]
    print("copy root", a.root_name, root_id[:8] + "…", flush=True)
    src = list_tree(EVAL_ID)
    have = list_tree(root_id)
    print(f"eval tree {len(src)} items; copy has {len(have)} already", flush=True)
    folders = {"": root_id, **{p: v["id"] for p, v in have.items() if v["mime"] == d.FOLDER}}
    flock = threading.RLock()

    def folder(path: str) -> str:
        with flock:
            if path in folders:
                return folders[path]
            parent = folder(path.rsplit("/", 1)[0] if "/" in path else "")
            folders[path] = call({"kind": "api", "url": f"{API}?fields=id", "method": "POST", "body": {"name": path.rsplit("/", 1)[-1], "mimeType": d.FOLDER, "parents": [parent]}})["id"]
            return folders[path]

    mp = json.loads(Path(a.map_out).read_text()) if Path(a.map_out).exists() else {}
    todo = [x for x in docs if x["path"] not in mp]
    if a.limit:
        todo = todo[: a.limit]

    def plan(x: dict) -> tuple[str, str]:
        if x["kind"] in ("invoice", "purchase_order") and x["fmt"] in ("pdf", "txt"):
            return "doc", x["path"].rsplit(".", 1)[0]
        if x["kind"] in ("payment_run", "statement", "bank_statement"):
            return "sheet", x["path"].rsplit(".", 1)[0]
        return "copy", x["path"]

    def one(x: dict) -> tuple[str, dict]:
        how, newpath = plan(x)
        parent_path, name = (newpath.rsplit("/", 1) if "/" in newpath else ("", newpath))
        if newpath in have:
            return x["path"], {"id": have[newpath]["id"], "how": how, "mime": have[newpath]["mime"], "name": name, "resumed": True}
        par = folder(parent_path)
        t0 = time.time()
        if how == "doc":
            fid = upload_convert(name, par, doc_html(x["text"]), "text/html", DOC); mime = DOC
        elif how == "sheet":
            fid = upload_convert(name, par, sheet_xlsx(x["text"], "Sheet1"), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", SHEET); mime = SHEET
        else:
            s = src[x["path"]]
            fid = call({"kind": "api", "url": f"{API}/{s['id']}/copy?fields=id,mimeType", "method": "POST", "body": {"name": name, "parents": [par]}})["id"]; mime = s["mime"]
        return x["path"], {"id": fid, "how": how, "mime": mime, "name": name, "s": round(time.time() - t0, 2)}

    # Folders first, in one thread, so parallel uploads never race to create the same folder twice.
    for x in todo:
        how, newpath = plan(x)
        folder(newpath.rsplit("/", 1)[0] if "/" in newpath else "")
    done = 0; t0 = time.time()
    with ThreadPoolExecutor(a.workers) as ex:
        for p, rec in ex.map(one, todo):
            mp[p] = rec; done += 1
            if done % 50 == 0:
                Path(a.map_out).write_text(json.dumps(mp, indent=0))
                print(f"  {done}/{len(todo)} in {time.time() - t0:.0f} s", flush=True)
    Path(a.map_out).write_text(json.dumps(mp, indent=0))
    from collections import Counter
    print("done", len(mp), "of", len(docs), dict(Counter(v["how"] for v in mp.values())), f"{time.time() - t0:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
