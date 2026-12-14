"""Manifest v2 and the extraction pass (core/store.py, core/index.py): v1 upgrade with no re-extraction, the twin
and clash rules end to end, unsupported reasons in status, text-hash gating of Google exports, fallback exports.
IDs are made up."""
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import drive2disk as ds  # noqa: E402
import handlers  # noqa: E402
from core import store as st  # noqa: E402
from sources import gdrive  # noqa: E402

G = "application/vnd.google-apps."
DOC, SHEET = G + "document", G + "spreadsheet"


def cli(root, *args, fetcher=None):
    buf = io.StringIO()
    with redirect_stdout(buf):
        if fetcher is not None and args and args[0] == "extract":
            import argparse
            a = argparse.Namespace(force="--force" in args, workers=1, budget=None, state=None, natives=None, full="--full" in args)
            rc = ds.cmd_extract(ds.Store(root), a, fetcher=fetcher)
        else:
            rc = ds.main(["--root", str(root), *args])
    return rc, buf.getvalue()


def docx(*paras, stamp="2026-01-01"):
    """A minimal docx; `stamp` changes the bytes (as Google's exports do on every export) but not the text."""
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("word/document.xml", "<w:document><w:body>" + "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paras) + "</w:body></w:document>")
        z.writestr("docProps/core.xml", f"<cp:coreProperties><dcterms:modified>{stamp}</dcterms:modified></cp:coreProperties>")
    return b.getvalue()


class FakeFetcher:
    """Exports by (id, format, via): bytes, or a FetchError code. Counts calls."""

    def __init__(self, exports):
        self.exports, self.calls = exports, []

    def fetch(self, p, fmt, via, dest):
        self.calls.append((p.fetch_id, fmt, via))
        v = self.exports.get((p.fetch_id, fmt, via), self.exports.get((p.fetch_id, fmt)))
        if v is None:
            raise gdrive.FetchError("unavailable", "not here")
        if isinstance(v, str):
            raise gdrive.FetchError(v, v)
        dest.write_bytes(v)
        return {"bytes": len(v)}


class CommentingFetcher(FakeFetcher):
    """FakeFetcher with Drive comments by ID: a list of comments, or a FetchError code."""

    def __init__(self, exports, comments):
        super().__init__(exports)
        self.by_id = comments

    def comments(self, fid):
        self.calls.append((fid, "comments", None))
        v = self.by_id.get(fid, [])
        if isinstance(v, str):
            raise gdrive.FetchError(v, v)
        return v


def item(fid, name, mime, path=None, created="2026-01-01T00:00:00Z", modified="2026-02-01T00:00:00Z", **kw):
    return {"id": fid, "name": name, "mime": mime, "path": path if path is not None else name, "created": created,
            "modified": modified, "parent": "1FAKEroot", "kind": "google" if mime.startswith(G) else "file", **kw}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "store"
        self.corpus = self.root / "corpus"
        self.corpus.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def drive(self, items):
        (self.root / "drive.json").write_text(json.dumps({"listed_at": "2026-12-11T00:00:00Z", "items": items}))

    def m(self):
        return {r["path"]: r for r in ds.Store(self.root).manifest()}


class Upgrade(Base):
    def write_v1(self, version=2, with_handler=()):
        """What the v1 extractor wrote: manifest keyed by path with v = EXTRACT_VERSION, text files, a pack by path."""
        recs, pack = [], {}
        for p in sorted(self.corpus.rglob("*")):
            if not p.is_file():
                continue
            rel = str(p.relative_to(self.corpus))
            text, method, extra = handlers.extract_file(str(p))
            s = p.stat()
            r = {"path": rel, "size": s.st_size, "mtime_ns": s.st_mtime_ns, "modified": st.iso(s.st_mtime),
                 "md5": "x", "v": version, "text": method, "text_chars": len(text), "extracted_at": "2026-12-01T00:00:00Z",
                 "drive_id": "", "mime": ""}
            if rel in with_handler:
                r["handler"] = extra["handler"]
            recs.append(r)
            tp = self.root / "text" / (rel + ".txt")
            tp.parent.mkdir(parents=True, exist_ok=True)
            tp.write_text(text)
            if method != "none":
                pack[rel] = text
        (self.root / "manifest.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
        (self.root / "text.pack.json").write_text(json.dumps({"v": 1, "files": pack}))

    def setUp(self):
        super().setUp()
        (self.corpus / "Finance").mkdir()
        (self.corpus / "Finance" / "PO-1001.txt").write_text("PURCHASE ORDER PO-1001\nTotal 7,483.59\n")
        (self.corpus / "notes.md").write_text("# Notes\nINV-204817\n")
        (self.corpus / "blob.bin").write_bytes(b"\0\1\2\3" * 10)
        with zipfile.ZipFile(self.corpus / "memo.docx", "w") as z:
            z.writestr("word/document.xml", "<w:document><w:body><w:p><w:r><w:t>Budget memo</w:t></w:r></w:p></w:body></w:document>")

    def test_v1_upgrade_extracts_nothing(self):
        self.write_v1(with_handler=("notes.md",))
        # Files whose handler has moved past version 1 since are re-read; nothing else. notes.md was written with its
        # current fingerprint, so it is never re-read; the .txt and .docx records carry no fingerprint (legacy @1).
        expect = sum(1 for n in ("plaintext", "docx") if handlers.fingerprint(n) != st.legacy_fingerprint(n))
        v1 = [json.loads(l) for l in (self.root / "manifest.jsonl").read_text().splitlines()]
        rc, out = cli(self.root, "extract")
        self.assertEqual(rc, 0)
        self.assertIn(f"4 files: {expect} extracted, {4 - expect} unchanged, 0 pending", out)
        m = self.m()
        self.assertTrue(all(r["v"] == 2 and "source" in r for r in m.values()))
        if expect == 0:
            self.assertEqual(m["Finance/PO-1001.txt"]["content"]["handler"], "plaintext@1")       # LEGACY resolved
            self.assertEqual(m["memo.docx"]["content"]["handler"], st.legacy_fingerprint("docx"))
        self.assertEqual(m["blob.bin"]["state"], "unsupported")
        self.assertEqual(m["Finance/PO-1001.txt"]["content"]["text_sha"], st.text_sha("PURCHASE ORDER PO-1001\nTotal 7,483.59\n"))
        self.assertEqual(json.loads((self.root / "text.pack.json").read_text())["v"], 2)        # pack now keyed by id
        hits, _ = ds.search(ds.Store(self.root), ["PO-1001"])
        self.assertEqual([h["path"] for h in hits], ["Finance/PO-1001.txt"])
        _, out = cli(self.root, "extract")
        self.assertIn("4 files: 0 extracted, 4 unchanged", out)
        self.assertEqual(len(v1), 4)

    def test_v1_manifest_is_readable_before_any_v2_run(self):
        self.write_v1()
        recs = ds.Store(self.root).manifest()
        self.assertTrue(all(r["id"].startswith("local:") and r["content"] is not None for r in recs))
        hits, cover = ds.search(ds.Store(self.root), ["7483.59"])
        self.assertEqual([h["path"] for h in hits], ["Finance/PO-1001.txt"])
        self.assertEqual(cover["none"], 1)

    def test_old_extract_version_is_re_read(self):
        self.write_v1(version=1)
        _, out = cli(self.root, "extract")
        self.assertIn("4 files: 4 extracted, 0 unchanged", out)

    def test_new_fingerprint_re_reads_only_that_handlers_files(self):
        cli(self.root, "extract")
        recs = [json.loads(l) for l in (self.root / "manifest.jsonl").read_text().splitlines()]
        for r in recs:
            if r["path"] == "notes.md":
                r["content"]["handler"] = "markdown@0"
        (self.root / "manifest.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
        _, out = cli(self.root, "extract")
        self.assertIn("4 files: 1 extracted, 3 unchanged", out)
        self.assertEqual(self.m()["notes.md"]["content"]["handler"], handlers.fingerprint("markdown"))


class GoogleByID(Base):
    def setUp(self):
        super().setUp()
        self.items = [
            item("1FAKEdocAAAAAAAA", "Budget", DOC, "Finance/Budget.md", created="2026-01-01T00:00:00Z"),
            item("1FAKEdocBBBBBBBB", "Budget", DOC, "Finance/Budget.md", created="2026-01-02T00:00:00Z"),
            item("1FAKEclashAAAAAA", "clash", DOC, "clash.md"),
            item("1FAKEclashMdAAAA", "clash.md", "text/markdown", "clash.md", md5="m", size=20),
            item("1FAKEformAAAAAAA", "Survey", G + "form", "Survey", skip="Google form file: ..."),
            item("1FAKEsdkAAAAAAAA", "Board", G + "drive-sdk.123456789012", "Board"),
            item("1FAKEscAAAAAAAAA", "Shortcut to Budget", G + "shortcut", "Shortcut to Budget.md",
                 target="1FAKEdocAAAAAAAA", target_mime=DOC),
            item("1FAKEbigAAAAAAAA", "Big doc", DOC, "Big doc.md"),
            item("1FAKElinkAAAAAAA", "Link doc", DOC, "Link doc.md"),
            item("1FAKEsheetAAAAAA", "Ledger", SHEET, "Ledger.xlsx", restricted=True),
        ]
        self.drive(self.items)
        (self.corpus / "clash.md").write_text("real markdown file\n")
        self.f = FakeFetcher({
            ("1FAKEdocAAAAAAAA", "docx"): docx("Budget A", "INV-1111"),
            ("1FAKEdocBBBBBBBB", "docx"): docx("Budget B", "INV-2222"),
            ("1FAKEclashAAAAAA", "docx"): docx("clash doc text"),
            ("1FAKEbigAAAAAAAA", "docx", "files.export"): "too_large",
            ("1FAKEbigAAAAAAAA", "docx", "export-link"): "too_large",
            ("1FAKElinkAAAAAAA", "docx", "files.export"): "too_large",
            ("1FAKElinkAAAAAAA", "docx", "export-link"): docx("Link doc", "LINK-ROUTE-MARK"),
            ("1FAKEbigAAAAAAAA", "md"): b"# Big\n\n![pic](data:image/png;base64,AAAA)\n\n| a | BIG-ROW |\n",
            ("1FAKEbigAAAAAAAA", "txt"): b"BIG-HEADER\nBig\na BIG-ROW\n",
            ("1FAKEsheetAAAAAA", "xlsx", "files.export"): "too_large",
            ("1FAKEsheetAAAAAA", "csv"): b"Vendor,Amount\nPemberton,7483.59\n",
        })

    def test_twins_clash_unsupported_fallbacks_end_to_end(self):
        rc, out = cli(self.root, "extract", fetcher=self.f)
        self.assertEqual(rc, 0, out)
        m = self.m()
        self.assertEqual(m["Finance/Budget.gdoc"]["id"], "1FAKEdocAAAAAAAA")                # oldest keeps the name
        self.assertEqual(m["Finance/Budget~1FAKEdoc.gdoc"]["id"], "1FAKEdocBBBBBBBB")
        self.assertEqual(m["clash.gdoc"]["state"], "ok")                                   # Doc and real file coexist
        self.assertEqual(m["clash.md"]["rendition"]["file"], "corpus/clash.md")
        self.assertEqual(m["Survey.gform"]["state"], "unsupported")
        self.assertEqual(m["Shortcut to Budget.gdoc"]["content"], {"alias_of": "1FAKEdocAAAAAAAA"})
        self.assertEqual(m["Finance/Budget.gdoc"]["aliases"], ["Shortcut to Budget.gdoc"])
        self.assertTrue((self.root / "renditions" / "1FAKEdocAAAAAAAA.docx").exists())
        for q, path in (("INV-1111", "Finance/Budget.gdoc"), ("INV-2222", "Finance/Budget~1FAKEdoc.gdoc"),
                        ("clash doc text", "clash.gdoc"), ("real markdown", "clash.md")):
            hits, _ = ds.search(ds.Store(self.root), [q])
            self.assertEqual([h["path"] for h in hits], [path], q)
        # the large Doc: docx refused for size twice, read from md + txt; the header only in txt is kept
        big = m["Big doc.gdoc"]
        self.assertEqual((big["state"], big["rendition"]["format"], big["rendition"]["degraded"]), ("ok", "md+txt", True))
        self.assertEqual([t["error"] for t in big["rendition"]["tried"]], ["too_large", "too_large"])
        self.assertIn("doc_structure_partial", big["content"]["losses"])
        text = ds.Store(self.root).rec_text(big)
        self.assertIn("BIG-HEADER", text)
        self.assertNotIn("base64", text)
        # refused by files.export, read as docx through the export link: the same format, so nothing is lost
        ln = m["Link doc.gdoc"]["rendition"]
        self.assertEqual((ln["format"], ln["via"], ln["degraded"]), ("docx", "export-link", False))
        self.assertEqual(ln["fallback_reason"], "docx by files.export refused: too large")
        # the Sheet: xlsx refused, export link not available here, csv read: other tabs lost
        sh = m["Ledger.gsheet"]
        self.assertEqual(sh["rendition"]["format"], "csv")
        self.assertIn("first_tab_only", sh["content"]["losses"])
        # search shows identity; status lists every unsupported and partial item with its reason
        _, out = cli(self.root, "search", "INV-2222")
        self.assertIn("[exact] Finance/Budget~1FAKEdoc.gdoc  [Google Doc, exported as docx, one of 2 items named 'Budget' in this folder, "
                      "id 1FAKEdocBB..., https://docs.google.com/document/d/1FAKEdocBBBBBBBB/edit]", out)
        _, out = cli(self.root, "search", "INV-1111")
        self.assertIn("also at: Shortcut to Budget.gdoc", out)
        _, out = cli(self.root, "search", "Survey")
        self.assertIn("[name] Survey.gform", out)
        self.assertIn("Drive cannot export a form's questions", out)
        _, out = cli(self.root, "status")
        self.assertIn("Google Form: Drive cannot export a form's questions (export gives no text); open it in Forms", out)
        self.assertIn("Made with a third-party Drive app (app 123456789012); Drive offers no export", out)
        self.assertIn("READ FROM A FALLBACK EXPORT", out)
        self.assertIn("read as md+txt; docx by files.export refused: too large; docx by export-link refused: too large", out)
        self.assertIn("only the first tab was read (csv export): the other tabs are not searchable", out)
        self.assertIn("DOWNLOAD DISABLED", out)
        self.assertIn("Ledger.gsheet", out.split("DOWNLOAD DISABLED")[1])

    def test_unchanged_modified_time_fetches_nothing(self):
        cli(self.root, "extract", fetcher=self.f)
        n = len(self.f.calls)
        _, out = cli(self.root, "extract", fetcher=self.f)
        self.assertEqual(len(self.f.calls), n)
        self.assertIn("0 extracted", out)

    def test_new_modified_time_same_text_does_not_churn(self):
        """A comment or rename moves modifiedTime: the Doc is exported again (new bytes), the text hash is equal, so
        the text file, text_changed_at and the pack stay; only rev and fetched_at move."""
        cli(self.root, "extract", fetcher=self.f)
        before = self.m()["Finance/Budget.gdoc"]
        tp = self.root / "text" / "Finance" / "Budget.gdoc.txt"
        pack = self.root / "text.pack.json"
        os.utime(tp, (1, 1)); os.utime(pack, (1, 1))
        for i in self.items:
            if i["id"] == "1FAKEdocAAAAAAAA":
                i["modified"] = "2026-03-01T00:00:00Z"
        self.drive(self.items)
        self.f.exports[("1FAKEdocAAAAAAAA", "docx")] = docx("Budget A", "INV-1111", stamp="2026-03-01")
        n = len(self.f.calls)
        _, out = cli(self.root, "extract", fetcher=self.f)
        self.assertEqual(self.f.calls[n:], [("1FAKEdocAAAAAAAA", "docx", "files.export")])     # one export, nothing else
        self.assertIn("1 exported again with unchanged text", out)
        after = self.m()["Finance/Budget.gdoc"]
        self.assertEqual(after["content"]["text_sha"], before["content"]["text_sha"])
        self.assertEqual(after["content"]["text_changed_at"], before["content"]["text_changed_at"])
        self.assertEqual(after["source"]["rev"]["modified"], "2026-03-01T00:00:00Z")
        self.assertEqual(tp.stat().st_mtime, 1)
        self.assertEqual(pack.stat().st_mtime, 1)
        # and an edit that changes the text is re-read and rewritten
        for i in self.items:
            if i["id"] == "1FAKEdocAAAAAAAA":
                i["modified"] = "2026-04-01T00:00:00Z"
        self.drive(self.items)
        self.f.exports[("1FAKEdocAAAAAAAA", "docx")] = docx("Budget A", "INV-3333")
        _, out = cli(self.root, "extract", fetcher=self.f)
        self.assertIn("1 exported,", out)
        self.assertIn("INV-3333", tp.read_text())
        self.assertNotEqual(pack.stat().st_mtime, 1)

    def test_rename_moves_text_without_rewriting_the_pack(self):
        """A rename in Drive moves modifiedTime too: one export, same text hash, the text file moves to the new path,
        the pack (keyed by id) is not rewritten."""
        cli(self.root, "extract", fetcher=self.f)
        pack = self.root / "text.pack.json"
        os.utime(pack, (1, 1))
        for i in self.items:
            if i["id"] == "1FAKEclashAAAAAA":
                i.update(name="renamed", path="renamed.md", modified="2026-03-01T00:00:00Z")
        self.drive(self.items)
        _, out = cli(self.root, "extract", fetcher=self.f)
        self.assertIn("1 exported again with unchanged text", out)
        m = self.m()
        self.assertEqual(m["renamed.gdoc"]["id"], "1FAKEclashAAAAAA")
        self.assertNotIn("clash.gdoc", m)
        self.assertTrue((self.root / "text" / "renamed.gdoc.txt").exists())
        self.assertFalse((self.root / "text" / "clash.gdoc.txt").exists())
        self.assertEqual(pack.stat().st_mtime, 1)
        hits, _ = ds.search(ds.Store(self.root), ["clash doc text"])
        self.assertEqual([h["path"] for h in hits], ["renamed.gdoc"])

    def test_size_refusal_is_remembered_and_full_walk_retries(self):
        cli(self.root, "extract", fetcher=self.f)
        for i in self.items:
            if i["id"] == "1FAKEbigAAAAAAAA":
                i["modified"] = "2026-03-01T00:00:00Z"
        self.drive(self.items)
        n = len(self.f.calls)
        cli(self.root, "extract", fetcher=self.f)
        self.assertEqual(self.f.calls[n:], [("1FAKEbigAAAAAAAA", "md", "files.export"), ("1FAKEbigAAAAAAAA", "txt", "files.export")])
        self.assertEqual(self.m()["Big doc.gdoc"]["rendition"]["tried"][0]["error"], "too_large")   # still remembered
        n = len(self.f.calls)
        cli(self.root, "extract", "--force", "--full", fetcher=self.f)
        self.assertIn(("1FAKEbigAAAAAAAA", "docx", "files.export"), self.f.calls[n:])

    def test_export_failure_keeps_name_and_link_searchable(self):
        self.f.exports[("1FAKEclashAAAAAA", "docx")] = "not_exportable"
        cli(self.root, "extract", fetcher=self.f)
        r = self.m()["clash.gdoc"]
        self.assertEqual((r["state"], r["error"]["code"]), ("failed", "not_exportable"))
        hits, _ = ds.search(ds.Store(self.root), ["clash"])
        self.assertIn("clash.gdoc", [h["path"] for h in hits if h["match"] == "name"])

    def test_handler_change_re_reads_renditions_without_fetch(self):
        cli(self.root, "extract", fetcher=self.f)
        recs = [json.loads(l) for l in (self.root / "manifest.jsonl").read_text().splitlines()]
        for r in recs:
            if r["id"] == "1FAKEdocAAAAAAAA":
                r["content"]["handler"] = "docx@0+_ooxml@1"
        (self.root / "manifest.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
        n = len(self.f.calls)
        _, out = cli(self.root, "extract", fetcher=self.f)
        self.assertEqual(self.f.calls[n:], [])
        self.assertIn(" 1 extracted", out)
        self.assertEqual(self.m()["Finance/Budget.gdoc"]["content"]["handler"], handlers.fingerprint("docx"))


class GoogleRclone(Base):
    """Today's sync: rclone's exports in corpus/. Store paths are .gdoc all the same; a losing twin is a name clash."""

    def test_rclone_exports_become_native_records(self):
        self.drive([item("1FAKEdocAAAAAAAA", "Plan", DOC, "Plan.md"), item("1FAKEtwinAAAAAAA", "twin", DOC, "twin.md"),
                    item("1FAKEtwinBBBBBBB", "twin", DOC, "twin.md", created="2026-05-01T00:00:00Z")])
        (self.corpus / "Plan.md").write_text("# Plan\nPLAN-MARK\n")
        (self.corpus / "twin.md").write_text("one of the twins\n")
        cli(self.root, "extract")
        m = self.m()
        self.assertEqual((m["Plan.gdoc"]["rendition"]["via"], m["Plan.gdoc"]["rendition"]["format"]), ("rclone", "md"))
        self.assertEqual(m["Plan.gdoc"]["content"]["handler"], handlers.fingerprint("markdown"))
        self.assertEqual({m["twin.gdoc"]["error"]["code"], m["twin~1FAKEtwi.gdoc"]["error"]["code"]}, {"name_clash"})
        self.assertEqual(m["twin.md"]["id"], "local:twin.md")
        _, out = cli(self.root, "search", "PLAN-MARK")
        self.assertIn("[Google Doc, exported as md by the sync, id 1FAKEdocAA...", out)



class GoogleComments(Base):
    """Docs and Slides exports carry no comments: they come from comments.list as a "Comments:" part."""

    def setUp(self):
        super().setUp()
        self.drive([item("1FAKEcomDocAAAAA", "Minutes", DOC, "Minutes.md"),
                    item("1FAKEcomDenyAAAA", "Locked", DOC, "Locked.md"),
                    item("1FAKEcomSheetAAA", "Sums", SHEET, "Sums.xlsx")])
        self.f = CommentingFetcher({
            ("1FAKEcomDocAAAAA", "docx"): docx("Minutes", "INV-5150 approved"),
            ("1FAKEcomDenyAAAA", "docx"): docx("Locked body"),
            ("1FAKEcomSheetAAA", "xlsx", "files.export"): "too_large",
            ("1FAKEcomSheetAAA", "csv"): b"a,b\n1,2\n",
        }, {
            "1FAKEcomDocAAAAA": [
                {"content": "COMMENT-ONE check  the\ntotal", "author": {"displayName": "Someone"},
                 "replies": [{"content": "REPLY-ONE fixed"}, {"content": "gone", "deleted": True}]},
                {"content": "RESOLVED-ONE", "resolved": True},
                {"content": "DELETED-ONE", "deleted": True},
            ],
            "1FAKEcomDenyAAAA": "error",
        })

    def test_comments_part_losses_and_reuse(self):
        rc, out = cli(self.root, "extract", fetcher=self.f)
        self.assertEqual(rc, 0, out)
        m = self.m()
        doc = m["Minutes.gdoc"]
        text = ds.Store(self.root).rec_text(doc)
        self.assertTrue(text.endswith("\f\nComments:\nCOMMENT-ONE check the total\nREPLY-ONE fixed\nRESOLVED-ONE"), text)
        self.assertNotIn("DELETED-ONE", text)
        self.assertNotIn("Someone", text)
        self.assertEqual([p[0] for p in doc["content"]["parts"]][-1], "comments")
        self.assertNotIn("comments_not_read", doc["content"]["losses"])
        self.assertEqual(doc["rendition"]["comments"]["lines"], 3)
        self.assertTrue((self.root / doc["rendition"]["comments"]["file"]).exists())
        hits, _ = ds.search(ds.Store(self.root), ["REPLY-ONE"])
        self.assertEqual([h["path"] for h in hits], ["Minutes.gdoc"])
        # a refused comments call costs only the comments, recorded as a loss
        locked = m["Locked.gdoc"]
        self.assertEqual(locked["state"], "ok")
        self.assertIn("comments_not_read", locked["content"]["losses"])
        self.assertEqual(locked["rendition"]["comments"]["error"], "error")
        # a Sheet's export has its own comments: no call
        self.assertNotIn(("1FAKEcomSheetAAA", "comments", None), self.f.calls)
        # a new handler fingerprint re-reads the stored export and comments with no call
        recs = [json.loads(l) for l in (self.root / "manifest.jsonl").read_text().splitlines()]
        for r in recs:
            if r["path"] == "Minutes.gdoc":
                r["content"]["handler"] = "docx@0"
        (self.root / "manifest.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
        self.f.calls.clear()
        cli(self.root, "extract", fetcher=self.f)
        self.assertEqual(self.f.calls, [])
        self.assertEqual(ds.Store(self.root).rec_text(self.m()["Minutes.gdoc"]), text)
        self.assertTrue((self.root / doc["rendition"]["comments"]["file"]).exists())

    def test_record_from_before_comments_gets_them_without_a_new_export(self):
        cli(self.root, "extract", fetcher=FakeFetcher(self.f.exports))       # no comments: an older build
        self.assertNotIn("REPLY-ONE", ds.Store(self.root).rec_text(self.m()["Minutes.gdoc"]))
        recs = [json.loads(l) for l in (self.root / "manifest.jsonl").read_text().splitlines()]
        self.assertEqual(self.m()["Minutes.gdoc"]["rendition"]["comments"]["error"], "unavailable")
        for r in recs:
            if r["path"] == "Locked.gdoc":
                r["rendition"].pop("comments", None)                         # as written before comments existed
        (self.root / "manifest.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs))
        self.f.calls.clear()
        cli(self.root, "extract", fetcher=self.f)
        self.assertEqual(sorted(c for c in self.f.calls if c[1] != "comments"), [])   # nothing re-exported
        self.assertIn(("1FAKEcomDocAAAAA", "comments", None), self.f.calls)
        self.assertIn("REPLY-ONE", ds.Store(self.root).rec_text(self.m()["Minutes.gdoc"]))
        self.f.calls.clear()
        cli(self.root, "extract", fetcher=self.f)                          # and only once
        self.assertEqual(self.f.calls, [])

    def test_fetcher_without_comments_records_the_loss(self):
        f = FakeFetcher(self.f.exports)
        cli(self.root, "extract", fetcher=f)
        self.assertIn("comments_not_read", self.m()["Minutes.gdoc"]["content"]["losses"])


if __name__ == "__main__":
    unittest.main()
