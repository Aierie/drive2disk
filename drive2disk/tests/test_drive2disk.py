"""Run with: python3 -m unittest discover -s tests   (from the drive2disk folder)"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import drive2disk as ds

HERE = Path(__file__).resolve().parent
OCR_TOOLS = all(shutil.which(t) for t in ("tesseract", "magick", "pdftotext", "pdfimages"))


def make_pdf(lines):
    """A one-page PDF with a real text layer, written by hand."""
    content = ("BT /F1 12 Tf 50 750 Td 14 TL " + " ".join(f"({l}) Tj T*" for l in lines) + " ET").encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n" % (len(objs) + 1) + b"0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return out


FONTS = ("/System/Library/Fonts/Supplemental/Courier New.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "/usr/share/fonts/dejavu/DejaVuSansMono.ttf",
         "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf")


def make_scan(path, lines):
    font = os.environ.get("DRIVE2DISK_TEST_FONT") or next((f for f in FONTS if os.path.exists(f)), None)
    args = ["magick", "-size", "1000x500", "xc:white", "-pointsize", "34", "-fill", "black"] + (["-font", font] if font else [])
    for i, l in enumerate(lines):
        args += ["-annotate", f"+40+{80 + 70 * i}", l]
    return subprocess.run(args + [str(path)], capture_output=True).returncode == 0


def cli(root, *args):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = ds.main(["--root", str(root), *args])
    return rc, buf.getvalue()


class Matching(unittest.TestCase):
    def t(self, term, line, ocr=False):
        return ds.Term(term).match_line(line, line.casefold(), ds.norm(line), ocr)

    def test_exact_ignores_case(self):
        self.assertEqual(self.t("pemberton", "Paid to: PEMBERTON Analytics"), "exact")

    def test_amount_with_and_without_commas(self):
        self.assertEqual(self.t("7483.59", "TOTAL DUE 7,483.59"), "exact")
        self.assertEqual(self.t("7,483.59", "TOTAL DUE 7483.59"), "exact")
        self.assertEqual(self.t("$7,483.59", "TOTAL DUE 7483.59"), "exact")

    def test_amount_does_not_match_inside_another_number(self):
        self.assertIsNone(self.t("3333.03", "balance 33,330.31"))
        self.assertIsNone(self.t("3333.03", "balance 13,333.03"))
        self.assertIsNone(self.t("3333.03", "balance 3,333.035"))

    def test_loose_ignores_punctuation_and_spacing(self):
        self.assertEqual(self.t("INV-204817", "ACH DEBIT INV 204817"), "loose")
        self.assertEqual(self.t("INV-204817", "ref inv204817x"), "loose")
        self.assertIsNone(self.t("a-b", "ab"))                      # too short to match loosely

    def test_approx_only_for_ocr_text(self):
        self.assertIsNone(self.t("INV-204817", "Number: INV-204877"))
        self.assertEqual(self.t("INV-204817", "Number: INV-204877", ocr=True), "approx")
        self.assertEqual(self.t("INV-204817", "Number: INV-20481", ocr=True), "approx")     # a dropped character
        self.assertIsNone(self.t("INV-204817", "Number: INV-204977", ocr=True))             # two characters off

    def test_within1(self):
        self.assertTrue(ds._within1("abcdef", "abcxef"))
        self.assertTrue(ds._within1("abcdef", "abcef"))
        self.assertTrue(ds._within1("abcef", "abcdef"))
        self.assertFalse(ds._within1("abcdef", "abxxef"))


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "store"
        self.corpus = self.root / "corpus"
        (self.corpus / "Finance").mkdir(parents=True)
        (self.corpus / "Finance" / "PO-1001.txt").write_text("PURCHASE ORDER PO-1001\nSupplier: Pemberton Analytics Ltd\nTotal 7,483.59\n")
        (self.corpus / "Finance" / "INV-204817.pdf").write_bytes(make_pdf(["INVOICE", "Number: INV-204817", "TOTAL DUE 7,483.59"]))
        (self.corpus / "blob.bin").write_bytes(b"\0\1\2\3" * 10)

    def tearDown(self):
        self.tmp.cleanup()

    def manifest(self):
        return {r["path"]: r for r in ds.Store(self.root).manifest()}

    def test_extract_writes_text_and_manifest(self):
        rc, out = cli(self.root, "extract")
        self.assertEqual(rc, 0)
        m = self.manifest()
        self.assertEqual(m["Finance/PO-1001.txt"]["text"], "plain")
        self.assertEqual(m["Finance/INV-204817.pdf"]["text"], "text_layer")
        self.assertEqual(m["blob.bin"]["text"], "none")
        self.assertIn("INV-204817", (self.root / "text" / "Finance" / "INV-204817.pdf.txt").read_text())
        self.assertEqual(len(m["blob.bin"]["local"]["md5"]), 32)          # manifest v2: the disk copy's checksum is in "local"
        self.assertEqual(m["blob.bin"]["state"], "unsupported")
        self.assertTrue(m["Finance/PO-1001.txt"]["content"]["text_sha"].startswith("sha256:"))

    def test_extract_is_incremental_and_follows_deletions(self):
        cli(self.root, "extract")
        _, out = cli(self.root, "extract")
        self.assertIn("0 extracted, 3 unchanged", out)
        p = self.corpus / "Finance" / "PO-1001.txt"
        p.write_text("PURCHASE ORDER PO-1001 REVISION 2\nTotal 8,000.00\n")
        os.utime(p, (p.stat().st_atime, p.stat().st_mtime + 5))
        # Manifest v2 writes no text file for a record with no text (blob.bin), so the deletion that leaves a stale
        # text file behind is the PDF's.
        (self.corpus / "Finance" / "INV-204817.pdf").unlink()
        _, out = cli(self.root, "extract")
        self.assertIn("2 files: 1 extracted, 1 unchanged, 0 pending, 1 stale text files removed", out)
        self.assertFalse((self.root / "text" / "Finance" / "INV-204817.pdf.txt").exists())
        self.assertFalse((self.root / "text" / "blob.bin.txt").exists())
        self.assertIn("REVISION 2", (self.root / "text" / "Finance" / "PO-1001.txt.txt").read_text())

    def test_search_reads_the_text_pack(self):
        cli(self.root, "extract")
        self.assertTrue((self.root / "text.pack.json").exists())
        (self.root / "text" / "Finance" / "INV-204817.pdf.txt").unlink()      # pack alone must suffice
        hits, _ = ds.search(ds.Store(self.root), ["INV-204817"])
        self.assertIn("Finance/INV-204817.pdf", {h["path"] for h in hits})

    def test_budget_leaves_pending_then_finishes(self):
        rc, out = cli(self.root, "extract", "--budget", "0", "--workers", "1")
        self.assertEqual(rc, 0)
        self.assertIn("pending", out)
        m = self.manifest()
        self.assertTrue(all(r["text"] == "pending" for r in m.values()), m)
        self.assertEqual(ds.Store(self.root).state()["extract_pending"], 3)
        _, cover = ds.search(ds.Store(self.root), ["7483.59"])
        self.assertEqual(cover["pending"], 3)
        _, out = cli(self.root, "extract")
        self.assertIn("3 extracted, 0 unchanged, 0 pending", out)
        self.assertEqual(self.manifest()["Finance/INV-204817.pdf"]["text"], "text_layer")

    def test_accounting_against_drive_listing(self):
        import json
        items = [
            {"id": "f1", "kind": "file", "mime": "text/plain", "path": "Finance/PO-1001.txt",
             "md5": __import__("hashlib").md5((self.corpus / "Finance" / "PO-1001.txt").read_bytes()).hexdigest()},
            {"id": "f2", "kind": "file", "mime": "application/pdf", "path": "Finance/INV-204817.pdf"},
            {"id": "f3", "kind": "file", "mime": "application/octet-stream", "path": "blob.bin"},
            {"id": "d1", "kind": "file", "mime": "text/plain", "path": "Finance/PO-1001.txt", "md5": "0" * 32},
            {"id": "g1", "kind": "google", "mime": "application/vnd.google-apps.form", "path": "Survey",
             "skip": "Google form file: Drive offers no export the sync uses, so it has no file on the disk"},
            {"id": "m1", "kind": "file", "mime": "text/plain", "path": "Missing/never synced.txt"},
            {"id": "x1", "kind": "folder", "mime": "application/vnd.google-apps.folder", "path": "Finance"},
        ]
        (self.root / "drive.json").write_text(json.dumps({"listed_at": "2026-12-11T00:00:00Z", "items": items}))
        (self.corpus / "local only.txt").write_text("not in drive\n")
        cli(self.root, "extract")
        m = self.manifest()
        self.assertEqual(m["Finance/INV-204817.pdf"]["drive_id"], "f2")
        self.assertEqual(m["Finance/PO-1001.txt"]["drive_id"], "f1")      # md5 picks the copy on the disk
        acc = json.loads((self.root / "accounting.json").read_text())
        reasons = {x["id"]: x["reason"] for x in acc["skipped"]}
        self.assertEqual(set(reasons), {"d1", "g1", "m1"})
        self.assertIn("share this name", reasons["d1"])
        self.assertIn("form", reasons["g1"])
        self.assertIn("not on the disk", reasons["m1"])
        self.assertEqual(acc["extra_on_disk"], ["local only.txt"])
        self.assertEqual(acc["drive_files"], 6)
        rc, out = cli(self.root, "status")
        self.assertIn("skipped", out)
        self.assertIn("Missing/never synced.txt", out)

    def test_accounting_same_name_doc_and_file(self):
        import json
        # A Google Doc exported as Notes.md beside an uploaded Notes.md: the checksum rules out the upload, so the
        # file on the disk is the export. Two same-named Docs cannot be told apart: one counts as on the disk.
        (self.corpus / "Notes.md").write_text("export of the doc\n")
        (self.corpus / "Plan.md").write_text("one of two docs\n")
        items = [
            {"id": "u1", "kind": "file", "mime": "text/markdown", "path": "Notes.md", "md5": "0" * 32},
            {"id": "g1", "kind": "google", "mime": "application/vnd.google-apps.document", "path": "Notes.md"},
            {"id": "g2", "kind": "google", "mime": "application/vnd.google-apps.document", "path": "Plan.md"},
            {"id": "g3", "kind": "google", "mime": "application/vnd.google-apps.document", "path": "Plan.md"},
        ]
        (self.root / "drive.json").write_text(json.dumps({"listed_at": "2026-12-11T00:00:00Z", "items": items}))
        cli(self.root, "extract")
        m = self.manifest()
        # Manifest v2: a Google file's store path carries Google's pointer suffix, so the Doc is Notes.gdoc (read from
        # the export rclone wrote as Notes.md) and the uploaded Notes.md has its own record, a name clash.
        self.assertEqual(m["Notes.gdoc"]["drive_id"], "g1")
        self.assertEqual(m["Notes.gdoc"]["rendition"]["file"], "corpus/Notes.md")
        self.assertEqual((m["Notes.md"]["drive_id"], m["Notes.md"]["error"]["code"]), ("u1", "name_clash"))
        acc = json.loads((self.root / "accounting.json").read_text())
        self.assertEqual({x["id"] for x in acc["skipped"]}, {"u1", "g2", "g3"})
        # v1 counted one of the two same-named Docs as on the disk; v2 cannot say whose bytes Plan.md holds, so both
        # are listed as name clashes and the bytes stay searchable as a local file.
        self.assertEqual(m["Plan.md"]["id"], "local:Plan.md")
        self.assertEqual({m["Plan.gdoc"]["id"], m["Plan~g3.gdoc"]["id"]}, {"g2", "g3"})
        rc, out = cli(self.root, "status")
        self.assertIn("Drive folder holds 4 files: 1 on the disk, 3 skipped", out)

    def test_a_file_no_handler_reads_is_not_counted_as_skipped(self):
        import json
        # A Drive file on the disk that no handler reads (a recording) is listed under NO TEXT, not as skipped: the
        # summary line counted it as "not readable here" while the SKIPPED group left it out (review by a separate agent).
        (self.corpus / "a.txt").write_text("invoice 1\n")
        (self.corpus / "voice.m4a").write_bytes(b"\0\1\2" * 40)
        items = [{"id": "f1", "kind": "file", "mime": "text/plain", "path": "a.txt"},
                 {"id": "f2", "kind": "file", "mime": "audio/mp4", "path": "voice.m4a"}]
        (self.root / "drive.json").write_text(json.dumps({"listed_at": "2026-12-11T00:00:00Z", "items": items}))
        cli(self.root, "extract")
        self.assertEqual(self.manifest()["voice.m4a"]["error"]["code"], "no_handler")
        rc, out = cli(self.root, "status")
        self.assertIn("Drive folder holds 2 files: 2 on the disk, 0 skipped: not on the disk or not readable here", out)
        self.assertIn("NO TEXT", out)

    def test_service_heartbeat_warnings(self):
        import json, time
        cli(self.root, "extract")
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        sv = {"checked_at": now, "outcome": "skipped", "interval_sec": 60, "schedule_enabled": True, "heartbeat_secs": 300}
        (self.root / "service.json").write_text(json.dumps(sv))
        rc, out = cli(self.root, "status")
        self.assertIn("last check by the sync service", out)
        self.assertNotIn("WARNING", out)
        (self.root / "service.json").write_text(json.dumps({**sv, "outcome": "needs-reconnect", "error": "Google refused the refresh token"}))
        rc, out = cli(self.root, "search", "7483.59")
        self.assertIn("WARNING: THE LAST SYNC FAILED", out)
        old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3600))
        (self.root / "service.json").write_text(json.dumps({**sv, "checked_at": old}))
        rc, out = cli(self.root, "status")
        self.assertIn("the service may have stopped", out)

    def test_service_freshness_fields(self):
        import json, time
        cli(self.root, "extract")
        iso = lambda d: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - d))
        sv = {"in_sync_as_of": iso(30), "checked_at": iso(5), "state": "ready", "pending_changes": False, "schedule_enabled": True, "interval_sec": 60}
        (self.root / "service.json").write_text(json.dumps(sv))
        rc, out = cli(self.root, "search", "7483.59")
        self.assertIn("in sync with Drive as of", out)
        self.assertNotIn("WARNING", out)
        (self.root / "service.json").write_text(json.dumps({**sv, "state": "error", "error": "rclone exit 1"}))
        rc, out = cli(self.root, "status")
        self.assertIn("WARNING: THE LAST SYNC FAILED: rclone exit 1", out)
        (self.root / "service.json").write_text(json.dumps({**sv, "in_sync_as_of": iso(3600)}))
        rc, out = cli(self.root, "status")
        self.assertIn("not confirmed in sync", out)
        (self.root / "service.json").write_text(json.dumps({**sv, "schedule_enabled": False, "pending_changes": True}))
        rc, out = cli(self.root, "status")
        self.assertIn("auto-sync is off and Drive has changes", out)

    def test_absence_not_established_while_syncing_or_before_the_first_sync(self):
        import json, time
        cli(self.root, "extract")
        iso = lambda d: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - d))
        sv = {"in_sync_as_of": iso(30), "last_synced": iso(30), "checked_at": iso(5), "state": "ready",
              "pending_changes": False, "schedule_enabled": True, "interval_sec": 60}
        (self.root / "service.json").write_text(json.dumps(sv))
        self.assertEqual(cli(self.root, "search", "no-such-thing-anywhere")[0], 0)
        self.assertEqual(cli(self.root, "status")[0], 0)
        for state in ({**sv, "state": "syncing", "phase": "copying"}, {**sv, "state": "syncing", "phase": "extracting"},
                      {**sv, "state": "queued", "last_synced": None, "in_sync_as_of": None}):
            (self.root / "service.json").write_text(json.dumps(state))
            rc, out = cli(self.root, "search", "no-such-thing-anywhere")
            self.assertEqual(rc, ds.INCOMPLETE_EXIT, state)
            self.assertIn("ABSENCE NOT ESTABLISHED", out)
            rc, out = cli(self.root, "status")
            self.assertEqual(rc, ds.INCOMPLETE_EXIT)
            self.assertIn("ABSENCE NOT ESTABLISHED", out)
            rc, out = cli(self.root, "search", "7483.59")                  # a hit is real, but the list may be short
            self.assertEqual(rc, ds.INCOMPLETE_EXIT)
            self.assertIn("Finance/PO-1001.txt", out)
            self.assertIn("the matches above are real, but other files may match too", out)
            rc, _ = cli(self.root, "search", "--json", "no-such-thing-anywhere")
            self.assertEqual(rc, ds.INCOMPLETE_EXIT)
        (self.root / "service.json").write_text(json.dumps({**sv, "state": "queued", "last_synced": None}))
        self.assertIn("first sync of this folder has not finished", cli(self.root, "search", "nothing-here")[1])

    def test_search_requires_all_terms_and_ranks_exact_first(self):
        cli(self.root, "extract")
        hits, cover = ds.search(ds.Store(self.root), ["7483.59"])
        self.assertEqual({h["path"] for h in hits}, {"Finance/PO-1001.txt", "Finance/INV-204817.pdf"})
        self.assertEqual(cover, {"files": 3, "ocr": 0, "none": 1, "pending": 0})
        hits, _ = ds.search(ds.Store(self.root), ["7483.59", "inv 204817"])
        self.assertEqual([h["path"] for h in hits], ["Finance/INV-204817.pdf"])
        self.assertEqual(hits[0]["match"], "loose")
        hits, _ = ds.search(ds.Store(self.root), ["nothing-here", "PO-1001"], any_term=True)
        self.assertEqual([h["path"] for h in hits], ["Finance/PO-1001.txt"])

    def test_transcript_hit_names_its_recording(self):
        (self.corpus / "Site").mkdir()
        (self.corpus / "Site" / "visit 3.MP4").write_bytes(b"\0\0\0\x18ftypmp42" + b"\0" * 64)
        (self.corpus / "Site" / "visit 3.en.vtt").write_text(
            "WEBVTT\n\n00:12:04.500 --> 00:12:09.000\n<v Maya>The retaining wall needs a second survey.\n")
        (self.corpus / "Site" / "notes.vtt").write_text("WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nsecond survey booked\n")
        cli(self.root, "extract")
        self.assertEqual(self.manifest()["Site/visit 3.MP4"]["text"], "none")
        _, out = cli(self.root, "search", "retaining wall")
        self.assertIn("[exact] Site/visit 3.en.vtt", out)
        self.assertIn("transcript of: Site/visit 3.MP4", out)
        self.assertIn("[12:04] Maya: The retaining wall needs a second survey.", out)
        _, out = cli(self.root, "search", "--json", "second survey")
        hits = {h["path"]: h for h in map(json.loads, out.splitlines())}
        self.assertEqual(hits["Site/visit 3.en.vtt"]["transcript_of"], "Site/visit 3.MP4")
        self.assertNotIn("transcript_of", hits["Site/notes.vtt"])          # no recording of that name beside it

    def test_file_waiting_for_a_tool_is_reindexed_and_says_so(self):
        """A file a handler could not read for want of a tool is retried by every extraction, and status lists it
        under NEEDS REINDEXING with the reason, run after run (it is not relabelled 'no handler' on the second run)."""
        (self.corpus / "Scans").mkdir()
        shutil.copyfile(HERE.parent / "fixtures" / "image" / "scanned-invoice" / "input.jpg", self.corpus / "Scans" / "invoice.jpg")
        (self.corpus / "Scans" / "empty.txt").write_text("")
        with mock.patch("handlers.image.have", return_value=False):
            for _ in range(2):
                cli(self.root, "extract")
                rec = self.manifest()["Scans/invoice.jpg"]
                self.assertEqual(rec["state"], "ok")
                self.assertEqual(rec["content"]["stats"].get("deferred"), "ocr")
                _, out = cli(self.root, "status")
                self.assertIn("NEEDS REINDEXING: 1 (1 waiting for a tool on the extracting machine)", out)
                self.assertIn("WAITING FOR A TOOL (re-read by every extraction until the tool is there): 1", out)
                self.assertIn("Scans/invoice.jpg   (Tesseract is not installed on this machine", out)
                self.assertNotIn("no handler reads this format", out)
            self.assertEqual(self.manifest()["Scans/empty.txt"]["state"], "ok")    # read, no text: still not 'no handler'
        if OCR_TOOLS:
            cli(self.root, "extract")                                             # the tool is there now: read, no longer listed
            self.assertEqual(self.manifest()["Scans/invoice.jpg"]["text"], "ocr")
            _, out = cli(self.root, "status")
            self.assertNotIn("NEEDS REINDEXING", out)
            _, out = cli(self.root, "search", "PO-99332")
            self.assertIn("Scans/invoice.jpg", out)

    def test_indexing_counts_json_and_progress_line(self):
        import time
        cli(self.root, "extract")
        rc, out = cli(self.root, "status", "--json")
        self.assertEqual(rc, 0)
        j = json.loads(out)
        self.assertEqual(j["indexing"], {"files": 3, "indexed": 3, "with_text": 2, "no_text": 1, "not_extracted": 0,
                                         "behind": 0, "waiting": 0})
        self.assertEqual(j["last_extract"]["extracted"], 3)
        self.assertIsInstance(j["last_extract"]["seconds"], float)
        pr = json.loads((self.root / "extract-progress.json").read_text())       # the in-step progress the service polls
        self.assertEqual((pr["files"], pr["done"], pr["read"], pr["pending"], pr["final"]), (3, 3, 3, 0, True))
        _, out = cli(self.root, "status")
        self.assertIn("INDEXING: up to date: 3 of 3 files indexed (2 with text, 1 with no text)", out)
        started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 600))
        sv = {"checked_at": started, "state": "syncing", "phase": "extracting", "copy": "reader",
              "progress": {"phase": "extracting", "started_at": started, "drive_files": 40,
                           "extract": {"files": 40, "done": 12, "pending": 27, "waiting": 1, "eta_s": 540}}}
        (self.root / "service.json").write_text(json.dumps(sv))
        line = ("INDEXING: an update is running (reading file text, started 10 min ago): 12 of 40 files indexed, "
                "27 to go, 1 waiting for a tool, about 9 min left at the current rate. Search here uses the text of the "
                "last finished sync until this update is published.")
        for args in (("status",), ("status", "--brief"), ("search", "7483.59")):
            self.assertIn(line, cli(self.root, *args)[1], args)
        out = cli(self.root, "status")[1]                    # the counts below are the last finished sync's, not "up to date"
        self.assertIn("INDEXING: 3 of 3 files indexed (2 with text, 1 with no text) in the last finished sync", out)
        self.assertNotIn("up to date", out)
        (self.root / "service.json").write_text(json.dumps({**sv, "progress": {"phase": "copying", "started_at": started,
                                                                                 "copied": 7, "drive_files": 40}}))
        self.assertIn("(copying files from Drive, started 10 min ago): 7 files copied so far (40 in the Drive folder).",
                      cli(self.root, "status")[1])

    def test_half_published_store_never_answers_no_match(self):
        """A reader that sees a store mid-publish (new manifest with the old text pack, or no manifest yet) does not
        say '0 files match' as if absence were settled: it waits, then says ABSENCE NOT ESTABLISHED (prod, 13 Dec)."""
        import time
        cli(self.root, "extract")
        sv = {"checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "state": "ready", "in_sync_as_of":
              time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "last_synced": "2026-12-13T00:00:00Z", "schedule_enabled": True}
        (self.root / "service.json").write_text(json.dumps(sv))
        old_pack = (self.root / "text.pack.json").read_bytes()
        (self.corpus / "Finance" / "new.txt").write_text("marker QX-55120\n")
        cli(self.root, "extract")
        self.assertEqual(cli(self.root, "search", "QX-55120")[0], 0)
        (self.root / "text.pack.json").write_bytes(old_pack)          # the reader sees the new manifest, the old pack,
        (self.root / "text" / "Finance" / "new.txt.txt").unlink()      # and not yet the new file's own text file
        with mock.patch.object(ds.Store, "SETTLE_SECS", 0.6):
            rc, out = cli(self.root, "search", "QX-55120")
            self.assertEqual(rc, ds.INCOMPLETE_EXIT, out)
            self.assertIn("ABSENCE NOT ESTABLISHED", out)
            self.assertIn("the store's text is not the text its records name", out)
            rc, out = cli(self.root, "search", "7483.59")               # what does match still does
            self.assertIn("Finance/PO-1001.txt", out)
            (self.root / "manifest.jsonl").unlink()                     # mid-rename: no manifest at all
            rc, out = cli(self.root, "search", "7483.59")
            self.assertEqual(rc, ds.INCOMPLETE_EXIT, out)
            self.assertIn("record of its files is missing", out)
            rc, out = cli(self.root, "status")
            self.assertIn("ABSENCE NOT ESTABLISHED", out)

    def test_every_half_published_state_is_not_established(self):
        """Each state a mounted reader can see mid-publish (review of 13 Dec): an answer with no match must be exit 3."""
        import time, shutil as sh
        cli(self.root, "extract")
        old = {n: (self.root / n).read_bytes() for n in ("manifest.jsonl", "text.pack.json", "state.json")}
        (self.corpus / "Finance" / "new.txt").write_text("marker QX-55120\n")
        cli(self.root, "extract")
        new = {n: (self.root / n).read_bytes() for n in ("manifest.jsonl", "text.pack.json", "state.json")}
        gen = ds.store_v2.generation(new["manifest.jsonl"])
        t = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        sv = {"checked_at": t, "state": "ready", "in_sync_as_of": t, "last_synced": t, "schedule_enabled": True,
              "copy": "reader", "store_gen": gen}
        (self.root / "service.json").write_text(json.dumps(sv))
        (self.root / "text" / "Finance" / "new.txt.txt").unlink()      # per-file text not there yet either

        def put(**files):
            for n, b in files.items():
                path = self.root / {"m": "manifest.jsonl", "p": "text.pack.json", "s": "state.json"}[n]
                if b is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(b)
        cases = {
            "old manifest, old pack (whole but stale)": dict(m=old["manifest.jsonl"], p=old["text.pack.json"]),
            "old manifest, new pack": dict(m=old["manifest.jsonl"], p=new["text.pack.json"]),
            "new manifest, old pack": dict(m=new["manifest.jsonl"], p=old["text.pack.json"]),
            "new manifest, no pack": dict(m=new["manifest.jsonl"], p=None),
            "no manifest, no state": dict(m=None, s=None, p=new["text.pack.json"]),
            "half-written state.json": dict(m=new["manifest.jsonl"], p=new["text.pack.json"], s=b'{"extracted_'),
        }
        with mock.patch.object(ds.Store, "SETTLE_SECS", 0.3), mock.patch("time.sleep"):
            for name, files in cases.items():
                put(m=new["manifest.jsonl"], p=new["text.pack.json"], s=new["state.json"])
                put(**files)
                rc, out = cli(self.root, "search", "QX-55120")
                self.assertEqual(rc, ds.INCOMPLETE_EXIT, f"{name}: {out}")
                self.assertIn("ABSENCE NOT ESTABLISHED", out, name)
                rc, out = cli(self.root, "search", "7483.59")                # in both stores: matches, still exit 3
                self.assertEqual(rc, ds.INCOMPLETE_EXIT, f"{name} (a term in both): {out}")
                rc, out = cli(self.root, "ls", "--path", "new.txt")
                self.assertEqual(rc, ds.INCOMPLETE_EXIT, f"{name} (ls): {out}")
                rc, out = cli(self.root, "status")
                self.assertNotIn("Traceback", out, name)
            put(m=new["manifest.jsonl"], p=new["text.pack.json"], s=new["state.json"])
            rc, out = cli(self.root, "search", "QX-55120")                # whole and published: found, exit 0
            self.assertEqual(rc, 0, out)
            self.assertIn("[exact] Finance/new.txt", out)

    def test_one_command_judges_the_store_by_one_service_json(self):
        """A publish lands while a search reads: the old store was read with the old service.json (syncing), then
        the new one says ready. The answer is judged by the copy read with the store: exit 3, not "0 files match"."""
        import time
        cli(self.root, "extract")
        t = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        sv = {"checked_at": t, "state": "syncing", "phase": "publishing", "in_sync_as_of": t, "last_synced": t, "schedule_enabled": True}
        (self.root / "service.json").write_text(json.dumps(sv))
        real = ds.Store.manifest

        def swap(store):
            recs = real(store)
            (self.root / "service.json").write_text(json.dumps({**sv, "state": "ready", "phase": None}))
            return recs
        with mock.patch.object(ds.Store, "manifest", swap):
            rc, out = cli(self.root, "search", "no-such-thing-anywhere")
        self.assertEqual(rc, ds.INCOMPLETE_EXIT, out)
        self.assertIn("a sync is running now (publishing)", out)

    def test_a_file_behind_drive_is_not_established_whatever_state_json_says(self):
        """A record still showing an older revision's text (pending, with text) under an older state.json that says
        nothing is pending: the new text could match, so a search with no match is exit 3."""
        cli(self.root, "extract")
        old_state = (self.root / "state.json").read_bytes()
        lines = (self.root / "manifest.jsonl").read_text().splitlines()
        recs = [json.loads(l) for l in lines if l.strip()]
        r = next(x for x in recs if x["path"] == "Finance/PO-1001.txt")
        r["state"], r["pending"] = "pending", {"why": "changed in Drive"}
        (self.root / "manifest.jsonl").write_text("".join(json.dumps(x) + "\n" for x in recs))
        (self.root / "state.json").write_bytes(old_state)
        rc, out = cli(self.root, "search", "no-such-thing-anywhere")
        self.assertEqual(rc, ds.INCOMPLETE_EXIT, out)
        self.assertIn("not extracted yet or are behind Drive", out)

    def test_status_survives_a_file_replaced_while_it_reads(self):
        """prod run 4 (13 Dec 2026): accounting.json existed when status checked and was gone when it read it (the
        publish replaced it), and status crashed. Now it is read again, and if still unreadable status says so and
        exits 3; never a Traceback."""
        from pathlib import Path
        cli(self.root, "extract")
        real = Path.read_text

        def gone(path, *a, **k):
            if path.name == "accounting.json":
                raise FileNotFoundError(2, "No such file or directory", str(path))
            return real(path, *a, **k)
        with mock.patch.object(Path, "read_text", gone), mock.patch("time.sleep"):
            rc, out = cli(self.root, "status")
        self.assertNotIn("Traceback", out)
        self.assertEqual(rc, ds.INCOMPLETE_EXIT, out)
        self.assertIn("accounting.json could not be read", out)
        rc, out = cli(self.root, "status")
        self.assertEqual(rc, 0, out)

    def test_brief_status_is_whole_and_short(self):
        """--brief is what the reader CLI prints as is: every group with at most 5 files, no per-type losses or tool
        check, and a pointer to the full report when it left anything out."""
        (self.corpus / "Bin").mkdir()
        for i in range(8):
            (self.corpus / "Bin" / f"blob{i}.bin").write_bytes(b"\0\1\2" * 10)
        cli(self.root, "extract")
        _, full = cli(self.root, "status")
        rc, brief = cli(self.root, "status", "--brief")
        self.assertEqual(rc, 0)
        self.assertIn("INDEXING:", brief)
        self.assertIn("Bin/blob0.bin", brief)
        self.assertNotIn("Bin/blob7.bin", brief)
        self.assertIn("... 4 more (status --limit N", brief)
        self.assertIn("Bin/blob7.bin", full)
        self.assertNotIn("extraction tools in this shell", brief)
        self.assertIn("extraction tools in this shell", full)
        self.assertTrue(brief.rstrip().endswith("python3 drive2disk.py status, in this folder)"), brief[-300:])

    def test_google_items_group_keyed_on_the_error_code(self):
        """UNSUPPORTED Google items lists what Drive will not export (no_export, dangling_shortcut), not every
        unsupported record of a Drive file: a format no handler reads is NO TEXT."""
        items = [{"id": "f9", "kind": "file", "mime": "audio/mp4", "path": "talk.m4a", "md5": "1" * 32},
                 {"id": "g9", "kind": "google", "mime": "application/vnd.google-apps.form", "path": "Survey"}]
        (self.corpus / "talk.m4a").write_bytes(b"\0\0\0\x18ftypM4A " + b"\0" * 64)
        (self.root / "drive.json").write_text(json.dumps({"listed_at": "2026-12-11T00:00:00Z", "items": items}))
        cli(self.root, "extract")
        _, out = cli(self.root, "status", "--limit", "50")
        g = out.split("UNSUPPORTED Google items", 1)[1].split("\n\n", 1)[0] if "UNSUPPORTED Google items" in out else ""
        self.assertNotIn("talk.m4a", g)

    def test_search_output_reports_coverage_and_no_match_advice(self):
        cli(self.root, "extract")
        _, out = cli(self.root, "search", "zzzzzz")
        self.assertIn("0 files match; searched 3 files (0 read by OCR, 1 with no text)", out)
        self.assertIn("not proof of absence", out)

    def test_ls_filters_and_show(self):
        cli(self.root, "extract")
        _, out = cli(self.root, "ls", "--type", "pdf")
        self.assertIn("1 files", out)
        _, out = cli(self.root, "ls", "--method", "none")
        self.assertIn("blob.bin", out)
        _, out = cli(self.root, "ls", "--path", "finance/*", "--after", "2000-01-01")
        self.assertIn("2 files", out)
        rc, out = cli(self.root, "show", "PO-1001")
        self.assertEqual(rc, 0)
        self.assertIn("Pemberton Analytics", out)
        self.assertIn('"text": "plain"', out)

    def test_office_files(self):
        with zipfile.ZipFile(self.corpus / "memo.docx", "w") as z:
            z.writestr("word/document.xml", "<w:document><w:body><w:p><w:r><w:t>Budget memo</w:t></w:r></w:p><w:p><w:r><w:t>Ref INV-204817 &amp; PO-1001</w:t></w:r></w:p></w:body></w:document>")
        with zipfile.ZipFile(self.corpus / "ledger.xlsx", "w") as z:
            z.writestr("xl/sharedStrings.xml", "<sst><si><t>Vendor</t></si><si><t>Pemberton</t></si></sst>")
            z.writestr("xl/worksheets/sheet1.xml", '<worksheet><sheetData><row><c t="s"><v>0</v></c><c><v>7483.59</v></c></row><row><c t="s"><v>1</v></c></row></sheetData></worksheet>')
        cli(self.root, "extract")
        m = self.manifest()
        self.assertEqual(m["memo.docx"]["text"], "office")
        self.assertIn("Ref INV-204817 & PO-1001", (self.root / "text" / "memo.docx.txt").read_text())
        self.assertEqual((self.root / "text" / "ledger.xlsx.txt").read_text(), "Tab: sheet1\nVendor\t7483.59\nPemberton")

    @unittest.skipUnless(OCR_TOOLS, "needs tesseract, magick and poppler")
    def test_scans_are_read_by_ocr_and_marked(self):
        png = self.corpus / "IMG_0001.png"
        if not make_scan(png, ["INVOICE", "Number: INV-551203", "TOTAL DUE 1,414.23"]):
            self.skipTest("magick could not draw text")
        subprocess.run(["magick", str(png), str(self.corpus / "scan.pdf")], capture_output=True)   # image-only PDF
        cli(self.root, "extract")
        m = self.manifest()
        self.assertEqual(m["IMG_0001.png"]["text"], "ocr")
        self.assertEqual(m["scan.pdf"]["text"], "ocr")
        self.assertEqual(m["scan.pdf"]["content"]["stats"]["ocr_pages"], 1)    # manifest v2: handler stats under content
        hits, cover = ds.search(ds.Store(self.root), ["INV-551203", "1414.23"])
        self.assertEqual({h["path"] for h in hits}, {"IMG_0001.png", "scan.pdf"})
        self.assertEqual(cover["ocr"], 2)
        hits, _ = ds.search(ds.Store(self.root), ["INV-551208"])                # one digit off: found, flagged
        self.assertTrue(hits and all(h["match"] == "approx" for h in hits))
        _, out = cli(self.root, "search", "INV-551208")
        self.assertIn("open the original to confirm", out)

    @unittest.skipUnless(shutil.which("rclone"), "needs rclone")
    def test_sync_from_a_folder_then_refresh(self):
        src = Path(self.tmp.name) / "remote"
        shutil.copytree(self.corpus, src)
        shutil.rmtree(self.root)
        rc, out = cli(self.root, "sync", "--remote", str(src))
        self.assertEqual(rc, 0, out)
        self.assertIn("synced 3 files", out)
        (src / "new.txt").write_text("late arrival INV-999999\n")
        (src / "blob.bin").unlink()
        rc, out = cli(self.root, "refresh")                                      # remote is remembered
        self.assertEqual(rc, 0, out)
        self.assertIn("3 files: 3 extracted", out)
        self.assertFalse((self.root / "corpus" / "blob.bin").exists())
        hits, _ = ds.search(ds.Store(self.root), ["INV-999999"])
        self.assertEqual([h["path"] for h in hits], ["new.txt"])
        self.assertTrue(ds.Store(self.root).state()["synced_at"])


if __name__ == "__main__":
    unittest.main()
