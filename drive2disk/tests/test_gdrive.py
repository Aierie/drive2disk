"""Google adapter planning (sources/gdrive.py) on small synthetic drive.json items. IDs are made up."""
import json
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from sources import gdrive  # noqa: E402

G = "application/vnd.google-apps."
DOC, SHEET, SLIDES = G + "document", G + "spreadsheet", G + "presentation"


def item(fid, name, mime, path=None, created="2026-01-01T00:00:00Z", modified="2026-02-01T00:00:00Z", **kw):
    kind = "google" if mime.startswith(G) else "file"
    return {"id": fid, "name": name, "mime": mime, "path": path if path is not None else name, "created": created,
            "modified": modified, "parent": "1FAKEroot", "kind": kind, **kw}


def by_id(plan):
    return {p.id: p for p in plan}


class Paths(unittest.TestCase):
    def test_native_paths_carry_pointer_suffix_and_live_link(self):
        p = by_id(gdrive.plan({"items": [
            item("1FAKEdocAAAAAAAA", "Q1 notes", DOC, "Finance/Q1 notes.md"),
            item("1FAKEsheetAAAAAA", "Q1", SHEET, "Finance/Q1.xlsx"),
            item("1FAKEslideAAAAAA", "Deck", SLIDES, "Deck.pptx"),
            item("1FAKEdrawAAAAAAA", "Flow", G + "drawing", "Flow.pdf"),
            item("1FAKEfileAAAAAAA", "scan.pdf", "application/pdf", "Finance/scan.pdf", md5="0" * 32, size=10),
        ]}, mode="byid"))
        self.assertEqual(p["1FAKEdocAAAAAAAA"].path, "Finance/Q1 notes.gdoc")
        self.assertEqual(p["1FAKEsheetAAAAAA"].path, "Finance/Q1.gsheet")
        self.assertEqual(p["1FAKEslideAAAAAA"].path, "Deck.gslides")
        self.assertEqual(p["1FAKEdrawAAAAAAA"].path, "Flow.gdraw")
        self.assertEqual(p["1FAKEfileAAAAAAA"].path, "Finance/scan.pdf")
        self.assertEqual(p["1FAKEsheetAAAAAA"].source["link"], "https://docs.google.com/spreadsheets/d/1FAKEsheetAAAAAA/edit")
        self.assertEqual(p["1FAKEdocAAAAAAAA"].source["link"], "https://docs.google.com/document/d/1FAKEdocAAAAAAAA/edit")
        self.assertEqual(p["1FAKEslideAAAAAA"].source["link"], "https://docs.google.com/presentation/d/1FAKEslideAAAAAA/edit")
        self.assertEqual(p["1FAKEdrawAAAAAAA"].source["link"], "https://docs.google.com/drawings/d/1FAKEdrawAAAAAAA/edit")
        self.assertEqual(p["1FAKEfileAAAAAAA"].source["link"], "https://drive.google.com/file/d/1FAKEfileAAAAAAA/view")
        self.assertEqual(p["1FAKEdocAAAAAAAA"].cache_key, "Finance/Q1 notes")
        self.assertEqual(p["1FAKEsheetAAAAAA"].source["kind"], "native")
        self.assertEqual(p["1FAKEfileAAAAAAA"].source["rev"]["md5"], "0" * 32)

    def test_twin_rule_oldest_keeps_name_others_get_id_prefix(self):
        items = [item("1FAKEtwinBBBBBBB", "Osprey inv 10-25", DOC, created="2026-03-02T00:00:00Z"),
                 item("1FAKEtwinAAAAAAA", "Osprey inv 10-25", DOC, created="2026-03-01T00:00:00Z"),
                 item("1FAKEtwinCCCCCCC", "Osprey inv 10-25", DOC, created="2026-03-03T00:00:00Z")]
        for _ in range(5):                      # the names depend on Drive's state only, not on listing order
            random.shuffle(items)
            p = by_id(gdrive.plan({"items": items}, mode="byid"))
            self.assertEqual(p["1FAKEtwinAAAAAAA"].path, "Osprey inv 10-25.gdoc")
            # two of the suffixed IDs share 8 characters, so the suffixes use 12
            self.assertEqual(p["1FAKEtwinBBBBBBB"].path, "Osprey inv 10-25~1FAKEtwinBBB.gdoc")
            self.assertEqual(p["1FAKEtwinCCCCCCC"].path, "Osprey inv 10-25~1FAKEtwinCCC.gdoc")
            self.assertEqual(p["1FAKEtwinBBBBBBB"].twins, 3)

    def test_twin_tie_on_created_goes_to_lowest_id_and_suffix_is_8(self):
        p = by_id(gdrive.plan({"items": [item("1FAKEzzzBBBBBBBB", "twin", DOC), item("1FAKEaaaAAAAAAAA", "twin", DOC)]}, mode="byid"))
        self.assertEqual(p["1FAKEaaaAAAAAAAA"].path, "twin.gdoc")
        self.assertEqual(p["1FAKEzzzBBBBBBBB"].path, "twin~1FAKEzzz.gdoc")

    def test_clash_doc_and_real_file_do_not_collide(self):
        items = [item("1FAKEclashDocAAA", "clash", DOC, "clash.md", created="2026-01-01T00:00:00Z"),
                 item("1FAKEclashMdAAAA", "clash.md", "text/markdown", "clash.md", md5="d" * 32, size=35)]
        # byid: the Doc is exported by ID; both are readable
        p = by_id(gdrive.plan({"items": items}, ["clash.md"], mode="byid", md5_of=lambda rel: "d" * 32))
        self.assertEqual((p["1FAKEclashDocAAA"].path, p["1FAKEclashMdAAAA"].path), ("clash.gdoc", "clash.md"))
        self.assertIsNone(p["1FAKEclashDocAAA"].failed)
        self.assertIsNone(p["1FAKEclashDocAAA"].corpus)
        self.assertEqual(p["1FAKEclashMdAAAA"].corpus, "clash.md")
        # rclone: rclone wrote one clash.md; its md5 says it is the real file; the Doc has no bytes (name clash)
        p = by_id(gdrive.plan({"items": items}, ["clash.md"], mode="rclone", md5_of=lambda rel: "d" * 32))
        self.assertEqual(p["1FAKEclashMdAAAA"].corpus, "clash.md")
        self.assertEqual(p["1FAKEclashDocAAA"].failed[0], "name_clash")
        # rclone: the bytes are the Doc's export (checksum does not match the upload)
        p = by_id(gdrive.plan({"items": items}, ["clash.md"], mode="rclone", md5_of=lambda rel: "e" * 32))
        self.assertEqual((p["1FAKEclashDocAAA"].corpus, p["1FAKEclashDocAAA"].corpus_format), ("clash.md", "md"))
        self.assertEqual(p["1FAKEclashMdAAAA"].failed[0], "name_clash")

    def test_real_file_named_like_a_pointer_keeps_its_name(self):
        items = [item("1FAKEdocAAAAAAAA", "x", DOC, created="2020-01-01T00:00:00Z"),
                 item("1FAKEfileBBBBBBB", "x.gdoc", "application/octet-stream", created="2026-01-01T00:00:00Z", md5="a" * 32)]
        p = by_id(gdrive.plan({"items": items}, ["x.gdoc"], mode="byid", md5_of=lambda r: "a" * 32))
        self.assertEqual(p["1FAKEfileBBBBBBB"].path, "x.gdoc")      # its bytes are on the disk at that name
        self.assertEqual(p["1FAKEdocAAAAAAAA"].path, "x~1FAKEdoc.gdoc")

    def test_same_item_under_two_parents_is_one_record_with_an_alias(self):
        a = item("1FAKEdocAAAAAAAA", "Plan", DOC, "B/Plan.md")
        b = dict(a, path="A/Plan.md", parent="1FAKEother")
        plan = gdrive.plan({"items": [a, b]}, mode="byid")
        self.assertEqual(len(plan), 1)
        self.assertEqual((plan[0].path, plan[0].aliases), ("A/Plan.gdoc", ["B/Plan.gdoc"]))
        self.assertEqual(plan[0].source["parents"], ["1FAKEother", "1FAKEroot"])


class Recipes(unittest.TestCase):
    def test_recipes_and_declared_handlers(self):
        p = by_id(gdrive.plan({"items": [item("1FAKEdocAAAAAAAA", "d", DOC), item("1FAKEsheetAAAAAA", "s", SHEET),
                                         item("1FAKEslideAAAAAA", "p", SLIDES), item("1FAKEdrawAAAAAAA", "w", G + "drawing")]}, mode="byid"))
        self.assertEqual([(s.format, s.via) for s in p["1FAKEdocAAAAAAAA"].recipe],
                         [("docx", "files.export"), ("docx", "export-link"), ("md+txt", "files.export"), ("txt", "files.export")])
        self.assertEqual([s.format for s in p["1FAKEsheetAAAAAA"].recipe], ["xlsx", "xlsx", "csv"])
        self.assertIn("first_tab_only", p["1FAKEsheetAAAAAA"].recipe[-1].losses)
        self.assertEqual([s.format for s in p["1FAKEslideAAAAAA"].recipe], ["pptx", "pptx", "txt", "pdf"])
        self.assertEqual([s.format for s in p["1FAKEdrawAAAAAAA"].recipe], ["svg", "pdf"])
        avail = {"docx", "xlsx", "pptx", "pdf", "markdown", "plaintext", "html"}
        self.assertEqual([gdrive.declared_for(f, avail) for f in ("docx", "md", "txt", "csv", "svg")],
                         ["docx", "markdown", "plaintext", "plaintext", "html"])
        self.assertEqual(gdrive.declared_for("csv", avail | {"csv"}), "csv")

    def test_unsupported_types_say_why_in_words(self):
        p = by_id(gdrive.plan({"items": [
            item("1FAKEformAAAAAAA", "Survey", G + "form", "Survey"),
            item("1FAKEsiteAAAAAAA", "Site", G + "site", "Site"),
            item("1FAKEscriptAAAAA", "Macros", G + "script", "Macros"),
            item("1FAKEsdkAAAAAAAA", "Board", G + "drive-sdk.123456789012", "Board"),
            item("1FAKEsdkBBBBBBBB", "Named", G + "drive-sdk.1", "Named", app_name="Lucidchart"),
            item("1FAKEmapAAAAAAAA", "Route", G + "map", "Route"),
            item("1FAKEscAAAAAAAAA", "Gone", G + "shortcut", "Gone", skip="shortcut whose target is gone (dangling)"),
        ]}, mode="byid"))
        r = {k: v.unsupported for k, v in p.items()}
        self.assertEqual(r["1FAKEformAAAAAAA"][1], "Google Form: Drive cannot export a form's questions (export gives no text); open it in Forms")
        self.assertIn("Google Site", r["1FAKEsiteAAAAAAA"][1])
        self.assertIn("Apps Script project: not exportable through Drive files.export", r["1FAKEscriptAAAAA"][1])
        self.assertEqual(r["1FAKEsdkAAAAAAAA"][1], "Made with a third-party Drive app (app 123456789012); Drive offers no export")
        self.assertEqual(r["1FAKEsdkBBBBBBBB"][1], "Made with a third-party Drive app (Lucidchart); Drive offers no export")
        self.assertIn("My Maps", r["1FAKEmapAAAAAAAA"][1])
        self.assertEqual(r["1FAKEscAAAAAAAAA"][0], "dangling_shortcut")
        self.assertEqual(p["1FAKEformAAAAAAA"].path, "Survey.gform")
        self.assertEqual(p["1FAKEformAAAAAAA"].source["link"], "https://docs.google.com/forms/d/1FAKEformAAAAAAA/edit")
        self.assertEqual(p["1FAKEsdkAAAAAAAA"].label, "third-party Drive app file")
        self.assertTrue(all(v.recipe is None for v in p.values()))

    def test_shortcut_inside_store_is_an_alias_outside_fetches_target(self):
        p = by_id(gdrive.plan({"items": [
            item("1FAKEdocAAAAAAAA", "Doc features", DOC, "Doc features.md"),
            item("1FAKEscInAAAAAAA", "Shortcut to Doc features", G + "shortcut", "Shortcut to Doc features.md",
                 target="1FAKEdocAAAAAAAA", target_mime=DOC),
            item("1FAKEscOutAAAAAA", "Elsewhere", G + "shortcut", "Elsewhere.xlsx", target="1FAKEoutsideAAAA", target_mime=SHEET),
        ]}, mode="byid"))
        sin, sout, doc = p["1FAKEscInAAAAAAA"], p["1FAKEscOutAAAAAA"], p["1FAKEdocAAAAAAAA"]
        self.assertEqual((sin.kind, sin.alias_of, sin.recipe), ("shortcut", "1FAKEdocAAAAAAAA", None))
        self.assertEqual(sin.path, "Shortcut to Doc features.gdoc")
        self.assertEqual(doc.aliases, ["Shortcut to Doc features.gdoc"])
        self.assertEqual((sout.fetch_id, sout.path, sout.alias_of), ("1FAKEoutsideAAAA", "Elsewhere.gsheet", None))
        self.assertEqual(sout.source["shortcut_to"], "1FAKEoutsideAAAA")
        self.assertEqual(sout.source["link"], "https://docs.google.com/spreadsheets/d/1FAKEoutsideAAAA/edit")
        self.assertEqual([s.format for s in sout.recipe], ["xlsx", "xlsx", "csv"])

    def test_change_gate(self):
        p = gdrive.plan({"items": [item("1FAKEdocAAAAAAAA", "d", DOC, modified="2026-02-01T00:00:00Z", version="7")]}, mode="byid")[0]
        rec = {"state": "ok", "path": "d.gdoc", "source": {"rev": {"modified": "2026-02-01T00:00:00Z", "version": "5"}}}
        self.assertIsNone(gdrive.maybe_changed(p, rec))              # a view moved version only: no fetch
        rec["source"]["rev"]["modified"] = "2026-01-01T00:00:00Z"
        self.assertEqual(gdrive.maybe_changed(p, rec), "changed")     # a comment or rename moves modifiedTime
        self.assertEqual(gdrive.maybe_changed(p, None), "new")
        f = gdrive.plan({"items": [item("1FAKEfileAAAAAAA", "a.pdf", "application/pdf", md5="1" * 32)]}, mode="byid")[0]
        self.assertEqual(gdrive.maybe_changed(f, {"state": "ok", "path": "a.pdf", "source": {"rev": {"md5": "2" * 32}}}), "changed")
        self.assertIsNone(gdrive.maybe_changed(f, {"state": "ok", "path": "a.pdf", "source": {"rev": {"md5": "1" * 32}}}))

    def test_combine_md_txt_adds_lines_only_in_txt(self):
        out = gdrive.combine_md_txt("# Title\n\n| a | b |\n|---|---|\n| 1 | 2 |\n", "HEADER-MARK\nTitle\na\nb\n")
        self.assertIn("HEADER-MARK", out)
        self.assertNotIn("\nTitle\n", out.split("\f")[1])
        self.assertEqual(gdrive.combine_md_txt("same\n", "same\n"), "same\n")


if __name__ == "__main__":
    unittest.main()


class DriveApiFetcherCase(unittest.TestCase):
    """The VM fetcher against a fake Drive: routes, refusals mapped to the recipe's codes, retries, concurrency."""

    def setUp(self):
        import io
        import tempfile
        import urllib.error
        self.io, self.err = io, urllib.error
        self.tmp = Path(tempfile.mkdtemp())
        self.calls = []

    def fake(self, responses):
        """responses: list of (status, body bytes) returned in order."""
        it = iter(responses)
        test = self

        class Resp:
            def __init__(self, body):
                self.b = test.io.BytesIO(body)

            def read(self, n=-1):
                return self.b.read(n)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(req, timeout=None):
            test.calls.append(req.full_url)
            status, body = next(it)
            if status != 200:
                raise test.err.HTTPError(req.full_url, status, "x", {}, test.io.BytesIO(body))
            return Resp(body)
        return opener

    @staticmethod
    def err_body(reason, msg="m"):
        return json.dumps({"error": {"errors": [{"reason": reason}], "message": msg}}).encode()

    def test_comments_pages_and_text(self):
        f = gdrive.DriveApiFetcher(opener=self.fake([
            (200, json.dumps({"comments": [{"content": "C1", "replies": [{"content": "R1"}]}], "nextPageToken": "P2"}).encode()),
            (200, json.dumps({"comments": [{"content": "C2", "deleted": True}, {"content": "C3", "resolved": True}]}).encode()),
        ]), sleep=lambda s: None)
        got = f.comments("1FAKEdoc")
        self.assertEqual(len(got), 3)
        self.assertIn("/files/1FAKEdoc/comments?", self.calls[0])
        self.assertIn("pageToken=P2", self.calls[1])
        self.assertNotIn("author", self.calls[0])                 # names are never asked for
        self.assertEqual(gdrive.comments_text(got), "C1\nR1\nC3")

    def test_comments_refusal_raises(self):
        f = gdrive.DriveApiFetcher(opener=self.fake([(403, self.err_body("insufficientFilePermissions"))]), sleep=lambda s: None)
        with self.assertRaises(gdrive.FetchError) as cm:
            f.comments("1FAKEdoc")
        self.assertEqual(cm.exception.code, "error")

    def planned(self):
        return gdrive.Planned(id="1FAKEdocAAAA", name="Doc", path="Doc.gdoc", kind="native", label="Google Doc", source={},
                              fetch_id="1FAKEdocAAAA")

    def test_export_streams_to_dest(self):
        f = gdrive.DriveApiFetcher(opener=self.fake([(200, b"PK docx bytes")]), sleep=lambda s: None)
        dest = self.tmp / "x.docx.part"
        meta = f.fetch(self.planned(), "docx", "files.export", dest)
        self.assertEqual(dest.read_bytes(), b"PK docx bytes")
        self.assertEqual(meta["bytes"], 13)
        self.assertIn("/files/1FAKEdocAAAA/export?mimeType=application%2Fvnd.openxmlformats", self.calls[0])

    def test_refusals_map_to_codes(self):
        for status, reason, code in [(403, "exportSizeLimitExceeded", "too_large"), (403, "fileNotExportable", "not_exportable"),
                                     (400, "badRequest", "not_exportable"), (404, "notFound", "not_found"), (401, "authError", "error"), (413, "", "too_large")]:
            f = gdrive.DriveApiFetcher(opener=self.fake([(status, self.err_body(reason))]), sleep=lambda s: None)
            with self.assertRaises(gdrive.FetchError) as cm:
                f.fetch(self.planned(), "docx", "files.export", self.tmp / "y.part")
            self.assertEqual(cm.exception.code, code, reason)

    def test_rate_limit_and_5xx_are_retried(self):
        resp = [(403, self.err_body("userRateLimitExceeded")), (429, b""), (503, b""), (200, b"ok")]
        waits = []
        f = gdrive.DriveApiFetcher(opener=self.fake(resp), sleep=waits.append)
        f.fetch(self.planned(), "xlsx", "files.export", self.tmp / "z.part")
        self.assertEqual(len(waits), 3)
        self.assertEqual(f.stats["retries"], 3)
        self.assertEqual((f.stats["rate_waits"], f.stats["server_retries"]), (2, 1))

    def test_rate_limit_gives_up(self):
        f = gdrive.DriveApiFetcher(opener=self.fake([(403, self.err_body("rateLimitExceeded"))] * 3), sleep=lambda s: None, max_rate_waits=2)
        with self.assertRaises(gdrive.FetchError) as cm:
            f.fetch(self.planned(), "xlsx", "files.export", self.tmp / "r.part")
        self.assertEqual(cm.exception.code, "rate_limited")

    def test_server_error_moves_on_after_retries(self):
        f = gdrive.DriveApiFetcher(opener=self.fake([(500, b"")] * 5), sleep=lambda s: None)
        with self.assertRaises(gdrive.FetchError) as cm:
            f.fetch(self.planned(), "docx", "files.export", self.tmp / "s.part")
        self.assertEqual(cm.exception.code, "server_error")
        self.assertIn("server_error", gdrive.FetchError.MOVE_ON)

    def test_export_link_route(self):
        mime = gdrive.EXPORT_MIME["docx"]
        links = json.dumps({"exportLinks": {mime: "https://docs.google.com/feeds/download/documents/export/Export?id=1FAKE&exportFormat=docx"}}).encode()
        f = gdrive.DriveApiFetcher(opener=self.fake([(200, links), (200, b"big docx")]), sleep=lambda s: None)
        f.fetch(self.planned(), "docx", "export-link", self.tmp / "l.part")
        self.assertIn("fields=exportLinks", self.calls[0])
        self.assertTrue(self.calls[1].startswith("https://docs.google.com/"))

    def test_recipe_falls_back_on_size(self):
        """Doc too large for docx: the chain moves to the next step and records why."""
        p = by_id(gdrive.plan({"items": [item("1FAKEbigAAAAAAAA", "Big", DOC)]}, mode="byid"))["1FAKEbigAAAAAAAA"]
        self.assertEqual(p.recipe[0].formats, ("docx",))
        refuse = (403, self.err_body("exportSizeLimitExceeded"))
        f = gdrive.DriveApiFetcher(opener=self.fake([refuse, (200, json.dumps({"exportLinks": {}}).encode()), (200, b"# md"), (200, b"txt")]),
                                   sleep=lambda s: None)
        got = gdrive.fetch_renditions(p, f, self.tmp)
        self.assertTrue(got["ok"], got)
        self.assertGreater(got["step"], 0)
        self.assertEqual(got["tried"][0]["error"], "too_large")

    def test_html_error_page_is_summarised(self):
        page = b"<!DOCTYPE html><html><head><title>Error 413 (Request Entity Too Large)!!1</title><script>x</script></head></html>"
        f = gdrive.DriveApiFetcher(opener=self.fake([(413, page)]), sleep=lambda s: None)
        with self.assertRaises(gdrive.FetchError) as cm:
            f.fetch(self.planned(), "docx", "files.export", self.tmp / "h.part")
        self.assertEqual(cm.exception.code, "too_large")
        self.assertNotIn("<", cm.exception.message)
