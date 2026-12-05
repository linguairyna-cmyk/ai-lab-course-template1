"""Meme & GIF Studio: GIPHY adapter, approved fetch, ignored outputs, overlays and render lock.

All GIPHY traffic is mocked; no real key is used. FFmpeg-based tests are skipped without FFmpeg.
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

TOOLKIT = Path(__file__).resolve().parents[1]
SCRIPTS = TOOLKIT / "scripts"
sys.path.insert(0, str(SCRIPTS))
import media_assets as ma  # noqa: E402
import media_errors as me  # noqa: E402
import media_fetch as mf  # noqa: E402
import media_overlays as mo  # noqa: E402
import media_providers as mp  # noqa: E402
import meme_tools as mt  # noqa: E402

FAKE_KEY = "participant-test-key-0000"
PUBLIC_IP = "151.101.1.1"
HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def giphy_item(gid, title, host="media1.giphy.com"):
    return {"id": gid, "title": title, "url": f"https://giphy.com/gifs/{gid}", "rating": "pg",
            "images": {"fixed_width": {"url": f"https://{host}/media/{gid}/200w.gif?cid=x", "width": "200",
                                       "height": "112", "size": "1000"},
                       "downsized_medium": {"url": f"https://{host}/media/{gid}/giphy.gif?cid=x", "width": "480",
                                            "height": "270", "size": "50000"}}}


GIPHY_RESPONSE = {"data": [giphy_item("g1", "Facepalm"), giphy_item("g2", "Eye roll"),
                           giphy_item("g3", "Evil host", host="evil.example"), {"id": "", "title": "no id"}],
                  "meta": {"status": 200}}


class FakeResponse:
    def __init__(self, status=200, body=b"", headers=None):
        self.status = status
        self.headers = headers or {}
        self._stream = io.BytesIO(body)

    def read(self, size=-1):
        return self._stream.read(size)

    def close(self):
        pass


class FakeOpener:
    def __init__(self, *bodies):
        self.bodies = list(bodies)
        self.urls = []

    def open(self, request, timeout=None):
        self.urls.append(request.full_url)
        body = self.bodies.pop(0) if len(self.bodies) > 1 else self.bodies[0]
        return FakeResponse(200, body if isinstance(body, bytes) else json.dumps(body).encode())


def giphy(opener, key=FAKE_KEY):
    client = mp.SecureHttpClient(mp.GiphyProvider.api_hosts | mp.GiphyProvider.media_hosts, opener=opener,
                                 resolver=lambda h, p: [PUBLIC_IP])
    return mp.GiphyProvider(api_key=key, client=client)


def ff(*args):
    subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-y", *args], check=True)


class GiphyProviderTests(unittest.TestCase):
    def test_request_uses_exact_query_rating_and_key_only_in_the_request(self):
        opener = FakeOpener(GIPHY_RESPONSE)
        provider = giphy(opener)
        provider.search("facepalm", lang="en", limit=80, rating="pg-13")
        url = opener.urls[0]
        self.assertTrue(url.startswith("https://api.giphy.com/v1/gifs/search?"))
        self.assertIn("q=facepalm", url)
        self.assertIn("rating=pg-13", url)
        self.assertIn("limit=50", url)  # capped for beta keys
        self.assertIn(f"api_key={FAKE_KEY}", url)

    def test_normalisation_attribution_and_media_allowlist(self):
        results = giphy(FakeOpener(GIPHY_RESPONSE)).search("facepalm", lang="en", limit=10, rating="pg")
        self.assertEqual([r["provider_asset_id"] for r in results], ["g1", "g2", "g3"])
        first = results[0]
        self.assertEqual(first["attribution"], "Powered by GIPHY")
        self.assertEqual(first["license_status"], "restricted")
        self.assertEqual(first["source_page_url"], "https://giphy.com/gifs/g1")
        self.assertEqual(first["media"]["width"], 480)
        self.assertIsNone(results[2]["media"])  # foreign media host dropped
        self.assertIn("missing_media", results[2]["warnings"])

    def test_r_rating_is_refused(self):
        with self.assertRaises(me.MediaError) as ctx:
            giphy(FakeOpener(GIPHY_RESPONSE)).search("x", lang="en", limit=5, rating="r")
        self.assertEqual(ctx.exception.code, me.E_SCHEMA)

    def test_default_rating_from_environment(self):
        old = os.environ.get("GIPHY_RATING")
        try:
            os.environ.pop("GIPHY_RATING", None)
            self.assertEqual(mp.default_rating(), "pg")
            os.environ["GIPHY_RATING"] = "G"
            self.assertEqual(mp.default_rating(), "g")
            os.environ["GIPHY_RATING"] = "r"
            with self.assertRaises(me.MediaError):
                mp.default_rating()
        finally:
            if old is None:
                os.environ.pop("GIPHY_RATING", None)
            else:
                os.environ["GIPHY_RATING"] = old

    def test_without_key_search_is_unavailable_and_makes_no_request(self):
        opener = FakeOpener(GIPHY_RESPONSE)
        provider = giphy(opener, key="")
        with self.assertRaises(me.MediaError) as ctx:
            mp.search(mt.expand_queries("facepalm"), [provider])
        self.assertEqual(ctx.exception.code, me.E_PROVIDER_UNAVAILABLE)
        self.assertIn("GIPHY_API_KEY", ctx.exception.message)
        self.assertIn("asset-import", ctx.exception.message)
        self.assertEqual(opener.urls, [])

    def test_search_service_keeps_giphy_rules(self):
        opener = FakeOpener(GIPHY_RESPONSE)
        document = mp.search(mt.expand_queries("я в шоці", emotion="shock"), [giphy(opener)], rating="g")
        self.assertEqual(len(opener.urls), 1)  # no expanded queries sent to GIPHY
        self.assertEqual([r["provider_asset_id"] for r in document["results"]], ["g1", "g2", "g3"])  # order kept
        self.assertEqual(document["attribution"], "Powered by GIPHY")
        self.assertEqual(document["retention"], "job")
        self.assertTrue(any("Powered by GIPHY" in n for n in document["policy_notes"]))
        self.assertNotIn(FAKE_KEY, json.dumps(document))

    def test_unexpected_shape(self):
        with self.assertRaises(me.MediaError) as ctx:
            giphy(FakeOpener({"meta": {}})).search("x", lang="en", limit=5, rating="pg")
        self.assertEqual(ctx.exception.code, me.E_PROVIDER_RESPONSE)


class IgnoredOutputTests(unittest.TestCase):
    def test_tracked_paths_in_the_repository_are_refused(self):
        with self.assertRaises(me.MediaError) as ctx:
            ma.ensure_ignored_output(TOOLKIT / "scripts" / "not-ignored-results.json")
        self.assertEqual(ctx.exception.code, ma.E_PATH_UNSAFE)

    def test_job_folder_is_accepted(self):
        if ma._find_git_root(TOOLKIT) is None or not shutil.which("git"):
            self.skipTest("not inside a Git work tree")
        job = TOOLKIT / "job"
        created = [d for d in (job, job / "unit-test-search") if not d.exists()]
        try:
            path = ma.ensure_ignored_output(job / "unit-test-search" / "unit-test.json")
            self.assertEqual(path.name, "unit-test.json")
        finally:
            for directory in reversed(created):
                directory.rmdir()

    def test_paths_outside_git_are_accepted(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assertEqual(ma.ensure_ignored_output(Path(temp) / "x.json").name, "x.json")


@unittest.skipUnless(HAS_FFMPEG, "FFmpeg is required")
class FetchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.gif = Path(cls.tmp.name) / "g.gif"
        ff("-f", "lavfi", "-i", "color=c=green:s=96x96:r=10:d=0.5", "-loop", "0", str(cls.gif))
        cls.gif_bytes = cls.gif.read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        self.manifest = self.root / "assets" / "manifest.json"

    def tearDown(self):
        self.dir.cleanup()

    def results_file(self, age_seconds=0, provider="giphy", host="media1.giphy.com"):
        document = mp.search(mt.expand_queries("facepalm"), [giphy(FakeOpener(GIPHY_RESPONSE))])
        document["searched_at"] = (datetime.now(timezone.utc) - timedelta(seconds=age_seconds)).isoformat()
        for item in document["results"]:
            item["provider"] = provider
        path = self.root / "search.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def factory(self, opener):
        return lambda cls: giphy(opener) if cls is mp.GiphyProvider else cls()

    def test_requires_explicit_approval_and_makes_no_request(self):
        opener = FakeOpener(self.gif_bytes)
        with self.assertRaises(me.MediaError) as ctx:
            mf.fetch_result(self.results_file(), 1, self.manifest, confirm_user_approval=False,
                            provider_factory=self.factory(opener))
        self.assertEqual(ctx.exception.code, ma.E_APPROVAL_REQUIRED)
        self.assertEqual(opener.urls, [])

    def test_stale_results_are_refused(self):
        with self.assertRaises(me.MediaError) as ctx:
            mf.fetch_result(self.results_file(age_seconds=7200), 1, self.manifest, confirm_user_approval=True,
                            provider_factory=self.factory(FakeOpener(self.gif_bytes)))
        self.assertEqual(ctx.exception.code, ma.E_APPROVAL_REQUIRED)

    def test_approved_result_is_downloaded_validated_and_recorded(self):
        opener = FakeOpener(self.gif_bytes)
        entry, duplicate = mf.fetch_result(self.results_file(), 1, self.manifest, confirm_user_approval=True,
                                           provider_factory=self.factory(opener))
        self.assertFalse(duplicate)
        self.assertEqual(opener.urls, ["https://media1.giphy.com/media/g1/giphy.gif?cid=x"])
        self.assertEqual(entry["provider"], "giphy")
        self.assertEqual(entry["provider_asset_id"], "g1")
        self.assertEqual(entry["attribution"], "Powered by GIPHY")
        self.assertEqual(entry["license_status"], "restricted")
        self.assertEqual(entry["retention"], "job")
        self.assertEqual(entry["source_page_url"], "https://giphy.com/gifs/g1")
        self.assertEqual(entry["media_type"], "gif")
        manifest_text = self.manifest.read_text(encoding="utf-8")
        self.assertNotIn("cid=", manifest_text)  # expiring media URLs are not stored
        self.assertEqual(sorted(p.name for p in self.manifest.parent.iterdir()),
                         sorted(["manifest.json", entry["file"]]))  # no partial files

    def test_result_without_allowlisted_media_is_refused(self):
        with self.assertRaises(me.MediaError) as ctx:
            mf.fetch_result(self.results_file(), 3, self.manifest, confirm_user_approval=True,
                            provider_factory=self.factory(FakeOpener(self.gif_bytes)))
        self.assertEqual(ctx.exception.code, me.E_PROVIDER_POLICY)

    def test_provider_without_download_permission_is_refused(self):
        class NoDownload(mp.GiphyProvider):
            policy = mp.ProviderPolicy(terms_reviewed=True)
        with self.assertRaises(me.MediaError) as ctx:
            mf.fetch_result(self.results_file(), 1, self.manifest, confirm_user_approval=True,
                            providers={"giphy": NoDownload})
        self.assertEqual(ctx.exception.code, me.E_PROVIDER_POLICY)

    def test_non_gif_download_is_rejected_and_leaves_nothing(self):
        with self.assertRaises(me.MediaError):
            mf.fetch_result(self.results_file(), 1, self.manifest, confirm_user_approval=True,
                            provider_factory=self.factory(FakeOpener(b"<html>not a gif</html>")))
        self.assertEqual([p.name for p in self.manifest.parent.iterdir()], [])


def entries(**overrides):
    base = {"ast_aaaaaaaaaaaa": {"asset_id": "ast_aaaaaaaaaaaa", "media_type": "gif", "duration_seconds": 1.0,
                                 "sha256": "a" * 64, "container": "gif"},
            "ast_bbbbbbbbbbbb": {"asset_id": "ast_bbbbbbbbbbbb", "media_type": "image", "duration_seconds": None,
                                 "sha256": "b" * 64, "container": "png"}}
    base.update(overrides)
    return base


def overlay(**kwargs):
    item = {"id": "ov_01", "asset_id": "ast_aaaaaaaaaaaa", "start": 1.0, "end": 2.0}
    item.update(kwargs)
    return item


class OverlayValidationTests(unittest.TestCase):
    def test_defaults(self):
        [item] = mo.normalize_overlays([overlay()], entries(), 5.0)
        self.assertEqual(item["mode"], "picture_in_picture")
        self.assertEqual(item["position"], "bottom_right")
        self.assertTrue(item["loop"])
        self.assertEqual(item["audio"], "muted")

    def test_invalid_overlays(self):
        cases = [
            ([overlay(start=4.5, end=5.5)], mo.E_OVERLAY_TIMING),
            ([overlay(end=40.0, start=1.0)], mo.E_OVERLAY_TIMING),
            ([overlay(asset_id="ast_cccccccccccc")], ma.E_UNKNOWN_ASSET),
            ([overlay(mode="split_screen")], me.E_SCHEMA),
            ([overlay(position="somewhere")], me.E_SCHEMA),
            ([overlay(scale=2)], me.E_SCHEMA),
            ([overlay(opacity=0)], me.E_SCHEMA),
            ([overlay(audio="mix")], me.E_SCHEMA),
            ([overlay(extra=1)], me.E_SCHEMA),
            ([overlay(id="bad id")], me.E_SCHEMA),
            ([overlay(), overlay()], me.E_SCHEMA),
            ([overlay(asset_offset=2.0)], me.E_SCHEMA),
            ([overlay(id=f"o{i}") for i in range(4)], mo.E_OVERLAY_TIMING),
            ([], me.E_SCHEMA),
        ]
        for items, code in cases:
            with self.subTest(items=items[:1], code=code):
                with self.assertRaises(me.MediaError) as ctx:
                    mo.normalize_overlays(items, entries(), 50.0 if code != mo.E_OVERLAY_TIMING or len(items) > 1 else 5.0)
                self.assertEqual(ctx.exception.code, code)


class CompositionTests(unittest.TestCase):
    def comp(self, plan=None, assets=None, overlays=None, font="f" * 64, source="s" * 64):
        plan = plan or {"version": 2, "fps": 30, "cuts": [], "titles": []}
        items = mo.normalize_overlays(overlays or [overlay()], entries(), 5.0)
        return mo.composition(plan, items, source_sha256=source, assets=assets or {"ast_aaaaaaaaaaaa": "a" * 64},
                              canvas=(1080, 1920), font_sha256=font)

    def test_hash_is_stable_and_order_independent_for_cuts(self):
        a = self.comp({"version": 2, "cuts": [{"start": 3, "end": 3.5}, {"start": 1, "end": 1.2}]})
        b = self.comp({"version": 2, "cuts": [{"start": 1.0, "end": 1.2}, {"start": 3.0, "end": 3.5}]})
        self.assertEqual(a["composition_sha256"], b["composition_sha256"])

    def test_every_component_invalidates(self):
        base = self.comp()["composition_sha256"]
        changed = {
            "cuts": self.comp({"version": 2, "cuts": [{"start": 0.1, "end": 0.2}]}),
            "zoom": self.comp({"version": 2, "zoom_events": [{"start": 0, "end": 1, "zoom": 1.1}]}),
            "fps": self.comp({"version": 2, "fps": 25}),
            "title": self.comp({"version": 2, "titles": [{"text": "Hi", "start": 0, "end": 1}]}),
            "font": self.comp({"version": 2, "titles": [{"text": "Hi", "start": 0, "end": 1}]}, font="0" * 64),
            "source": self.comp(source="1" * 64),
            "asset": self.comp(assets={"ast_aaaaaaaaaaaa": "c" * 64}),
            "overlay": self.comp(overlays=[overlay(position="top_left")]),
        }
        for name, comp in changed.items():
            with self.subTest(component=name):
                self.assertNotEqual(comp["composition_sha256"], base)
        self.assertNotEqual(changed["font"]["composition_sha256"], changed["title"]["composition_sha256"])
        empty_title = self.comp({"version": 2, "titles": [{"text": "  ", "start": 0, "end": 1}]})
        self.assertEqual(empty_title["composition_sha256"], base)  # skipped by the renderer too

    def test_approval_requires_exact_ids_and_confirmation(self):
        current = self.comp(overlays=[overlay(), overlay(id="ov_02", start=3.0, end=4.0)])
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "approval.json"
            for ids, confirm, code in ((["ov_01", "ov_02"], False, ma.E_APPROVAL_REQUIRED),
                                       (["ov_01"], True, mo.E_OVERLAY_APPROVAL_INCOMPLETE),
                                       (["ov_01", "ov_02", "ov_03"], True, mo.E_OVERLAY_APPROVAL_INCOMPLETE),
                                       (["ov_01", "ov_01"], True, me.E_SCHEMA)):
                with self.subTest(ids=ids, confirm=confirm):
                    with self.assertRaises(me.MediaError) as ctx:
                        mo.approve(path, current, ids, confirm_user_approval=confirm)
                    self.assertEqual(ctx.exception.code, code)
                    self.assertFalse(path.exists())
            mo.approve(path, current, ["ov_02", "ov_01"], confirm_user_approval=True)
            self.assertEqual(mo.check(path, current)["approved_overlay_ids"], ["ov_01", "ov_02"])

    def test_check_detects_missing_extra_and_stale(self):
        current = self.comp()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "approval.json"
            with self.assertRaises(me.MediaError) as ctx:
                mo.check(path, current)
            self.assertEqual(ctx.exception.code, mo.E_OVERLAY_NOT_APPROVED)
            mo.approve(path, current, ["ov_01"], confirm_user_approval=True)
            added = self.comp(overlays=[overlay(), overlay(id="ov_02", start=3.0, end=4.0)])
            with self.assertRaises(me.MediaError) as ctx:
                mo.check(path, added)
            self.assertEqual(ctx.exception.code, mo.E_OVERLAY_NOT_APPROVED)
            renamed = self.comp(overlays=[overlay(id="ov_09")])
            with self.assertRaises(me.MediaError) as ctx:
                mo.check(path, renamed)
            self.assertEqual(ctx.exception.code, mo.E_OVERLAY_NOT_APPROVED)
            cut = self.comp({"version": 2, "cuts": [{"start": 0.1, "end": 0.2}]})
            with self.assertRaises(me.MediaError) as ctx:
                mo.check(path, cut)
            self.assertEqual(ctx.exception.code, mo.E_APPROVAL_STALE)
            self.assertIn("cuts", ctx.exception.message)
            # A hand-edited approval with an extra id cannot authorise a smaller plan.
            record = json.loads(path.read_text())
            record["approved_overlay_ids"] = ["ov_01", "ov_02"]
            path.write_text(json.dumps(record))
            with self.assertRaises(me.MediaError) as ctx:
                mo.check(path, current)
            self.assertEqual(ctx.exception.code, mo.E_APPROVAL_STALE)

    def test_graph_is_video_only_and_positions(self):
        items = mo.normalize_overlays([overlay(position="top_left", margin_px=20, opacity=0.5),
                                       overlay(id="ov_02", asset_id="ast_bbbbbbbbbbbb", mode="full_screen", fit="cover",
                                               start=3.0, end=4.0)], entries(), 5.0)
        verified = {"ast_aaaaaaaaaaaa": (entries()["ast_aaaaaaaaaaaa"], Path("/x/a.gif")),
                    "ast_bbbbbbbbbbbb": (entries()["ast_bbbbbbbbbbbb"], Path("/x/b.png"))}
        inputs, parts, label = mo.build_graph(items, verified, first_input=3, video_label="vcat", width=1080,
                                              height=1920, fps=30)
        self.assertEqual(label, "vov1")
        self.assertEqual(inputs, ["-ignore_loop", "0", "-t", "2.000", "-i", "/x/a.gif",
                                  "-loop", "1", "-t", "2.000", "-i", "/x/b.png"])
        graph = ";".join(parts)
        self.assertIn("[3:v]trim=start=0.000:duration=1.000", graph)
        self.assertIn("overlay=20:20:", graph)
        self.assertIn("colorchannelmixer=aa=0.5000", graph)
        self.assertIn("crop=1080:1920", graph)
        self.assertNotIn(":a]", graph)


@unittest.skipUnless(HAS_FFMPEG, "FFmpeg is required")
class RenderIntegrationTests(unittest.TestCase):
    """Real renders on synthetic media: the overlay appears only after both approvals."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        cls.source = root / "source.mp4"
        ff("-f", "lavfi", "-i", "color=c=blue:s=540x960:r=30:d=2", "-f", "lavfi", "-i", "sine=frequency=440:d=2",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(cls.source))
        gif = root / "green.gif"
        ff("-f", "lavfi", "-i", "color=c=0x00ff00:s=120x120:r=10:d=0.5", "-loop", "0", str(gif))
        cls.manifest = root / "assets" / "manifest.json"
        entry, _ = ma.import_file(gif, cls.manifest, confirm_rights=True)
        cls.asset_id = entry["asset_id"]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = Path(self.dir.name)
        self.plan = self.root / "edit-plan.json"
        self.subtitle_approval = self.root / "subtitle-approval.json"
        self.overlay_approval = self.root / "overlay-approval.json"
        self.write_plan()

    def tearDown(self):
        self.dir.cleanup()

    def write_plan(self, **changes):
        plan = {"version": 2, "fps": 30, "cuts": [], "zoom_events": [], "titles": [], "sfx": [],
                "overlays": [{"id": "ov_01", "asset_id": self.asset_id, "start": 0.8, "end": 1.6,
                              "position": "top_left", "margin_px": 0, "scale": 0.25}]}
        plan.update(changes)
        self.plan.write_text(json.dumps(plan), encoding="utf-8")

    def cli(self, *args):
        return subprocess.run([sys.executable, str(SCRIPTS / "video_toolkit.py"), *args], text=True, capture_output=True)

    def approve_subtitles(self):
        result = self.cli("approve", "--source", str(self.source), "--no-subtitles", "--approval",
                          str(self.subtitle_approval), "--confirm-user-approval")
        self.assertEqual(result.returncode, 0, result.stderr)

    def approve_overlays(self, ids="ov_01"):
        return self.cli("approve-overlays", "--input", str(self.source), "--plan", str(self.plan), "--assets",
                        str(self.manifest), "--approval", str(self.overlay_approval), "--approve-ids", ids,
                        "--confirm-user-approval")

    def render(self, output):
        return self.cli("render", "--input", str(self.source), "--plan", str(self.plan), "--approval",
                        str(self.subtitle_approval), "--assets", str(self.manifest), "--overlay-approval",
                        str(self.overlay_approval), "--output", str(output))

    def pixel(self, video, at, x, y):
        result = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{at}", "-i", str(video), "-frames:v", "1",
                                 "-vf", f"format=rgb24,crop=1:1:{x}:{y}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                capture_output=True, check=True)
        return tuple(result.stdout[:3])

    def test_subtitle_lock_is_checked_first(self):
        result = self.render(self.root / "out.mp4")
        self.assertEqual(result.returncode, 2)
        self.assertIn("Hard Render Lock", result.stderr)

    def test_overlay_lock_and_render(self):
        self.approve_subtitles()
        output = self.root / "out.mp4"
        result = self.render(output)
        self.assertEqual(result.returncode, 2)
        self.assertIn("[E_OVERLAY_NOT_APPROVED]", result.stderr)
        self.assertFalse(output.exists())
        bad = self.approve_overlays("ov_01,ov_02")
        self.assertEqual(bad.returncode, 2)
        self.assertIn("[E_OVERLAY_APPROVAL_INCOMPLETE]", bad.stderr)
        status = self.cli("overlay-status", "--input", str(self.source), "--plan", str(self.plan), "--assets",
                          str(self.manifest), "--approval", str(self.overlay_approval))
        self.assertEqual(status.returncode, 1)
        good = self.approve_overlays()
        self.assertEqual(good.returncode, 0, good.stderr)
        result = self.render(output)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Overlays: 1", result.stdout)
        green = self.pixel(output, 1.2, 100, 100)
        blue = self.pixel(output, 0.3, 100, 100)
        self.assertTrue(green[1] > 180 and green[2] < 80, green)
        self.assertTrue(blue[2] > 180 and blue[1] < 80, blue)
        after = self.pixel(output, 1.9, 100, 100)
        self.assertTrue(after[2] > 180 and after[1] < 80, after)
        validate = self.cli("validate", "--input", str(output))
        self.assertEqual(validate.returncode, 0, validate.stderr)
        # Any change to the composition makes the approval stale.
        self.write_plan(titles=[{"text": "Hi", "start": 0.1, "end": 0.5}])
        stale = self.render(self.root / "out2.mp4")
        self.assertEqual(stale.returncode, 2)
        self.assertIn("[E_APPROVAL_STALE]", stale.stderr)
        self.assertIn("titles", stale.stderr)

    def test_version_1_plan_with_overlays_is_refused(self):
        self.approve_subtitles()
        plan = json.loads(self.plan.read_text())
        plan["version"] = 1
        self.plan.write_text(json.dumps(plan))
        result = self.render(self.root / "out.mp4")
        self.assertEqual(result.returncode, 2)
        self.assertIn("version", result.stderr)


if __name__ == "__main__":
    unittest.main()
