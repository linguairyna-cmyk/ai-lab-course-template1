"""Meme & GIF Studio search tests: query expansion, provider adapter, guarded HTTP, ranking.

All network traffic is mocked. No test contacts a real provider and no real API key is used.
"""
import copy
import importlib.util
import io
import json
import os
import random
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path

TOOLKIT = Path(__file__).resolve().parents[1]
SCRIPTS = TOOLKIT / "scripts"
sys.path.insert(0, str(SCRIPTS))
import media_errors as me  # noqa: E402
import media_providers as mp  # noqa: E402
import meme_tools as mt  # noqa: E402

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "fake-provider-search.json").read_text(encoding="utf-8"))
PUBLIC_IP = "93.184.216.34"
FAKE_KEY = "test-key-not-a-secret-12345"


class FakeResponse:
    def __init__(self, status=200, body=b"", headers=None):
        self.status = status
        self.headers = headers or {}
        self._stream = io.BytesIO(body)
        self.closed = False

    def read(self, size=-1):
        return self._stream.read(size)

    def close(self):
        self.closed = True


class FakeOpener:
    """Returns queued responses (or raises queued exceptions) and records requested URLs."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.urls = []

    def open(self, request, timeout=None):
        self.urls.append(request.full_url)
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, BaseException):
            raise item
        return item() if callable(item) else item


def json_response(data, status=200, headers=None):
    return lambda: FakeResponse(status, json.dumps(data).encode(), headers)


def client(opener, resolver=None, hosts=("api.fake.test", "media.fake.test"), **kwargs):
    return mp.SecureHttpClient(hosts, opener=opener, resolver=resolver or (lambda h, p: [PUBLIC_IP]), **kwargs)


class FakeProvider(mp.MediaProvider):
    name = "fake"
    env_key = "FAKE_PROVIDER_API_KEY"
    api_hosts = frozenset({"api.fake.test"})
    media_hosts = frozenset({"media.fake.test"})
    policy = mp.ProviderPolicy(terms_reviewed=True, terms_reference="test fixture",
                               allows_query_expansion=True, allows_reordering=True,
                               allows_mixing_providers=True, allows_media_storage=True,
                               attribution="Fake Provider")

    def fetch_raw(self, query, *, lang, limit, rating):
        return self.client.get_json("https://api.fake.test/v1/search",
                                    {"q": query, "lang": lang, "limit": limit, "rating": rating, "api_key": self._api_key})

    def normalize(self, raw):
        if not isinstance(raw, dict) or not isinstance(raw.get("data"), list):
            raise me.MediaError(me.E_PROVIDER_RESPONSE, "fake: response has no 'data' list")
        results = []
        for item in raw["data"]:
            if not isinstance(item, dict):
                continue
            preview = item.get("preview") or {}
            media = item.get("media") or {}
            results.append(self.result(
                provider_asset_id=item.get("id"), title=item.get("title"), media_type="gif",
                preview=self.media_ref(preview.get("url"), width=preview.get("width"), height=preview.get("height"), mime="image/gif"),
                media=self.media_ref(media.get("url"), width=media.get("width"), height=media.get("height"),
                                     size=media.get("size"), mime="image/gif"),
                source_page_url=item.get("page")))
        return results


class StrictProvider(FakeProvider):
    """Mimics restrictive terms: exact query only, keep order, no mixing, no storage."""
    name = "strict"
    policy = mp.ProviderPolicy(terms_reviewed=True, attribution="Strict Provider")


class UnverifiedProvider(FakeProvider):
    name = "unverified"
    policy = mp.ProviderPolicy(terms_reviewed=False)


def provider(cls=FakeProvider, *responses, key=FAKE_KEY):
    opener = FakeOpener(*responses) if responses else FakeOpener(json_response(FIXTURE))
    return cls(api_key=key, client=client(opener)), opener


def info(text="facepalm", **kwargs):
    return mt.expand_queries(text, **kwargs)


# ----------------------------------------------------------------- query expansion


class QueryExpansionTests(unittest.TestCase):
    def setUp(self):
        self.taxonomy = mt.load_taxonomy()

    def test_every_emotion_has_english_and_ukrainian_variants(self):
        for name, entry in self.taxonomy["emotions"].items():
            with self.subTest(emotion=name):
                self.assertTrue(entry["en"] and entry["uk"])
                self.assertTrue(all(mt.detect_lang(v) == "uk" for v in entry["uk"]))
                self.assertTrue(all(mt.detect_lang(v) == "en" for v in entry["en"]))
                result = mt.expand_queries(name, emotion=name, max_variants=10)
                langs = {v["lang"] for v in result["variants"]}
                self.assertEqual(langs, {"en", "uk"})

    def test_language_detection(self):
        self.assertEqual(mt.detect_lang("реакція розчарування"), "uk")
        self.assertEqual(mt.detect_lang("facepalm"), "en")
        self.assertEqual(mt.detect_lang("ну facepalm"), "en")  # more Latin than Cyrillic
        self.assertEqual(mt.detect_lang("так, ok"), "uk")

    def test_ukrainian_trigger_detection(self):
        result = info("реакція розчарування")
        self.assertEqual(result["emotions"], ["frustration"])
        self.assertEqual(result["emotion_source"], "detected")
        self.assertEqual(result["variants"][0], {"query": "реакція розчарування", "lang": "uk", "source": "user"})
        self.assertEqual(result["variants"][1]["source"], "taxonomy:frustration")

    def test_english_multiword_trigger_and_order_of_detection(self):
        result = info("eye roll then shocked")
        self.assertEqual(result["emotions"], ["sarcasm", "shock"])

    def test_trigger_requires_whole_tokens(self):
        # "what" is a confusion trigger; "whatever" must not match it.
        self.assertNotIn("confusion", info("whatever")["emotions"])

    def test_user_query_is_always_first_and_exact(self):
        result = info("  Facepalm   moment ", emotion="frustration")
        self.assertEqual(result["variants"][0]["query"], "Facepalm moment")
        self.assertEqual(result["variants"][0]["source"], "user")

    def test_variants_are_deduplicated_and_capped(self):
        result = info("facepalm", emotion="frustration", max_variants=10)
        keys = [" ".join(mt.tokens(v["query"])) for v in result["variants"]]
        self.assertEqual(len(keys), len(set(keys)))  # "facepalm" from taxonomy is not repeated
        self.assertEqual(len(info("facepalm", emotion="frustration", max_variants=2)["variants"]), 2)

    def test_free_text_without_emotion(self):
        result = info("cat keyboard")
        self.assertEqual(result["emotions"], [])
        self.assertEqual(result["emotion_source"], "none")
        self.assertEqual(len(result["variants"]), 1)

    def test_invalid_inputs(self):
        for kwargs in ({"text": "   "}, {"text": "x" * 51}, {"text": "ok", "emotion": "nostalgia"},
                       {"text": "ok", "lang": "pl"}, {"text": "ok", "max_variants": 0}):
            with self.subTest(**{k: str(v)[:10] for k, v in kwargs.items()}):
                with self.assertRaises(me.MediaError) as ctx:
                    mt.expand_queries(**kwargs)
                self.assertEqual(ctx.exception.code, me.E_SCHEMA)

    def test_expansion_is_deterministic(self):
        self.assertEqual(info("розчарування"), info("розчарування"))


# ----------------------------------------------------------------- HTTP client


class SecureHttpClientTests(unittest.TestCase):
    def assert_code(self, code, func, *args, **kwargs):
        with self.assertRaises(me.MediaError) as ctx:
            func(*args, **kwargs)
        self.assertEqual(ctx.exception.code, code, ctx.exception.message)
        return ctx.exception

    def test_rejects_non_https_foreign_hosts_credentials_ports(self):
        http = client(FakeOpener(json_response({})))
        for url in ("http://api.fake.test/x", "https://evil.example/x", "https://user:pw" + "@api.fake.test/x",
                    "https://api.fake.test:8443/x", "ftp://api.fake.test/x", "https://api.fake.test.evil.example/x",
                    "https:///x", "https://" + "a" * 3000):
            with self.subTest(url=url[:60]):
                self.assert_code(me.E_HOST_NOT_ALLOWED, http.get_json, url)

    def test_blocks_private_loopback_link_local_and_metadata_addresses(self):
        for address in ("10.0.0.5", "127.0.0.1", "169.254.169.254", "192.168.1.1", "172.16.0.1",
                        "100.64.0.1", "::1", "fe80::1", "fc00::1", "0.0.0.0", "224.0.0.1"):
            with self.subTest(address=address):
                http = client(FakeOpener(json_response({})), resolver=lambda h, p, a=address: [PUBLIC_IP, a])
                self.assert_code(me.E_HOST_NOT_ALLOWED, http.get_json, "https://api.fake.test/x")

    def test_unresolvable_host_is_unavailable_not_blocked_silently(self):
        def fail(host, port):
            raise socket.gaierror("no dns")
        self.assert_code(me.E_PROVIDER_UNAVAILABLE, client(FakeOpener(json_response({})), resolver=fail).get_json,
                         "https://api.fake.test/x")

    def test_redirect_to_foreign_host_is_rejected(self):
        opener = FakeOpener(lambda: FakeResponse(302, headers={"Location": "https://evil.example/steal"}))
        self.assert_code(me.E_HOST_NOT_ALLOWED, client(opener).get_json, "https://api.fake.test/x")
        self.assertEqual(opener.urls, ["https://api.fake.test/x"])

    def test_redirect_to_http_is_rejected(self):
        opener = FakeOpener(lambda: FakeResponse(301, headers={"Location": "http://api.fake.test/x"}))
        self.assert_code(me.E_HOST_NOT_ALLOWED, client(opener).get_json, "https://api.fake.test/x")

    def test_redirect_to_private_address_is_rejected_after_resolution(self):
        def resolver(host, port):
            return ["10.0.0.9"] if host == "media.fake.test" else [PUBLIC_IP]
        opener = FakeOpener(lambda: FakeResponse(302, headers={"Location": "https://media.fake.test/x"}))
        self.assert_code(me.E_HOST_NOT_ALLOWED, client(opener, resolver=resolver).get_json, "https://api.fake.test/x")

    def test_allowed_relative_redirect_is_followed_and_revalidated(self):
        opener = FakeOpener(lambda: FakeResponse(307, headers={"Location": "/v2/x"}), json_response({"ok": True}))
        self.assertEqual(client(opener).get_json("https://api.fake.test/v1/x"), {"ok": True})
        self.assertEqual(opener.urls, ["https://api.fake.test/v1/x", "https://api.fake.test/v2/x"])

    def test_redirect_loop_is_limited(self):
        opener = FakeOpener(lambda: FakeResponse(302, headers={"Location": "https://api.fake.test/loop"}))
        self.assert_code(me.E_HOST_NOT_ALLOWED, client(opener, max_redirects=2).get_json, "https://api.fake.test/x")
        self.assertEqual(len(opener.urls), 3)

    def test_redirect_without_location(self):
        self.assert_code(me.E_PROVIDER_RESPONSE, client(FakeOpener(lambda: FakeResponse(302))).get_json,
                         "https://api.fake.test/x")

    def test_real_urllib_http_error_for_redirect_is_handled(self):
        error = urllib.error.HTTPError("https://api.fake.test/x", 302, "Found",
                                       {"Location": "https://evil.example/"}, io.BytesIO(b""))
        self.assert_code(me.E_HOST_NOT_ALLOWED, client(FakeOpener(error)).get_json, "https://api.fake.test/x")

    def test_timeouts(self):
        for exc in (socket.timeout("t"), TimeoutError("t"), urllib.error.URLError(socket.timeout("t"))):
            with self.subTest(exc=type(exc).__name__):
                self.assert_code(me.E_PROVIDER_TIMEOUT, client(FakeOpener(exc)).get_json, "https://api.fake.test/x")

    def test_read_timeout(self):
        class SlowResponse(FakeResponse):
            def read(self, size=-1):
                raise socket.timeout("slow body")
        self.assert_code(me.E_PROVIDER_TIMEOUT, client(FakeOpener(lambda: SlowResponse())).get_json,
                         "https://api.fake.test/x")

    def test_network_error(self):
        self.assert_code(me.E_PROVIDER_UNAVAILABLE, client(FakeOpener(urllib.error.URLError("refused"))).get_json,
                         "https://api.fake.test/x")

    def test_http_429_with_retry_after(self):
        err = self.assert_code(me.E_PROVIDER_RATE_LIMIT,
                               client(FakeOpener(lambda: FakeResponse(429, headers={"Retry-After": "60"}))).get_json,
                               "https://api.fake.test/x")
        self.assertIn("60", err.message)

    def test_http_429_raised_by_urllib(self):
        error = urllib.error.HTTPError("https://api.fake.test/x", 429, "Too Many", {}, io.BytesIO(b""))
        self.assert_code(me.E_PROVIDER_RATE_LIMIT, client(FakeOpener(error)).get_json, "https://api.fake.test/x")

    def test_auth_and_server_errors(self):
        for status, code in ((401, me.E_PROVIDER_UNAVAILABLE), (403, me.E_PROVIDER_UNAVAILABLE),
                             (500, me.E_PROVIDER_RESPONSE), (404, me.E_PROVIDER_RESPONSE)):
            with self.subTest(status=status):
                self.assert_code(code, client(FakeOpener(lambda s=status: FakeResponse(s))).get_json,
                                 "https://api.fake.test/x")

    def test_invalid_json_and_non_utf8(self):
        for body in (b"{not json", b"<html>oops</html>", b"\xff\xfe\x00"):
            with self.subTest(body=body[:8]):
                self.assert_code(me.E_PROVIDER_RESPONSE, client(FakeOpener(lambda b=body: FakeResponse(200, b))).get_json,
                                 "https://api.fake.test/x")

    def test_json_size_limit_by_header_and_by_stream(self):
        big = b'{"a":"' + b"x" * 5000 + b'"}'
        by_header = FakeOpener(lambda: FakeResponse(200, b"{}", {"Content-Length": "999999999"}))
        self.assert_code(me.E_DOWNLOAD_LIMIT, client(by_header).get_json, "https://api.fake.test/x", max_bytes=1000)
        by_stream = FakeOpener(lambda: FakeResponse(200, big))  # no/lying Content-Length
        self.assert_code(me.E_DOWNLOAD_LIMIT, client(by_stream).get_json, "https://api.fake.test/x", max_bytes=1000)

    def test_download_limit_leaves_no_partial_file(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "asset.gif"
            opener = FakeOpener(lambda: FakeResponse(200, b"GIF89a" + b"x" * 5000))
            self.assert_code(me.E_DOWNLOAD_LIMIT, client(opener).download, "https://media.fake.test/a.gif", target,
                             max_bytes=1000)
            self.assertEqual(list(Path(temp).iterdir()), [])

    def test_download_success_is_atomic(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "sub" / "asset.gif"
            opener = FakeOpener(lambda: FakeResponse(200, b"GIF89a-data", {"Content-Type": "image/gif"}))
            result = client(opener).download("https://media.fake.test/a.gif", target, max_bytes=1000)
            self.assertEqual(target.read_bytes(), b"GIF89a-data")
            self.assertEqual(result["size_bytes"], 11)
            self.assertEqual(result["content_type"], "image/gif")
            self.assertEqual(sorted(p.name for p in target.parent.iterdir()), ["asset.gif"])

    def test_download_host_must_be_allowlisted(self):
        with tempfile.TemporaryDirectory() as temp:
            self.assert_code(me.E_HOST_NOT_ALLOWED, client(FakeOpener(json_response({}))).download,
                             "https://evil.example/a.gif", Path(temp) / "a.gif")

    def test_safe_url_drops_query_and_credentials(self):
        self.assertEqual(mp.safe_url("https://u:p" + f"@api.fake.test/v1/search?api_key={FAKE_KEY}&q=x"),
                         "https://api.fake.test/v1/search")


# ----------------------------------------------------------------- provider + search


class ProviderAdapterTests(unittest.TestCase):
    def test_normalisation_contract(self):
        fake, _ = provider()
        results = [r for r in fake.search("facepalm", lang="en", limit=10, rating="pg") if r]
        first = results[0]
        self.assertEqual(set(first), {"provider", "provider_asset_id", "title", "media_type", "preview", "media",
                                      "source_page_url", "attribution", "license_status", "content_rating", "warnings"})
        self.assertEqual(first["provider"], "fake")
        self.assertEqual(first["media"]["size_bytes"], 812345)
        self.assertEqual(first["license_status"], "unknown")  # never assumed commercially safe
        self.assertEqual(first["attribution"], "Fake Provider")
        self.assertEqual(first["source_page_url"], "https://www.fake.test/a1")

    def test_missing_preview_is_kept_and_flagged(self):
        fake, _ = provider()
        c3 = next(r for r in fake.search("x", lang="en", limit=10, rating="pg") if r and r["provider_asset_id"] == "c3")
        self.assertIsNone(c3["preview"])
        self.assertIn("missing_preview", c3["warnings"])

    def test_untrusted_media_urls_are_dropped(self):
        fake, _ = provider()
        d4 = next(r for r in fake.search("x", lang="en", limit=10, rating="pg") if r and r["provider_asset_id"] == "d4")
        self.assertIsNone(d4["preview"])  # foreign host
        self.assertIsNone(d4["media"])    # plain http
        self.assertEqual(d4["warnings"], ["missing_preview", "missing_media"])

    def test_results_without_id_are_dropped(self):
        fake, _ = provider()
        self.assertIn(None, fake.search("x", lang="en", limit=10, rating="pg"))

    def test_api_key_is_not_leaked_in_errors(self):
        fake, _ = provider(FakeProvider, lambda: FakeResponse(500))
        with self.assertRaises(me.MediaError) as ctx:
            fake.search("x", lang="en", limit=10, rating="pg")
        self.assertNotIn(FAKE_KEY, str(ctx.exception))

    def test_unexpected_response_shape(self):
        for body in ([], {"meta": {}}, {"data": "nope"}):
            with self.subTest(body=body):
                fake, _ = provider(FakeProvider, json_response(body))
                with self.assertRaises(me.MediaError) as ctx:
                    fake.search("x", lang="en", limit=10, rating="pg")
                self.assertEqual(ctx.exception.code, me.E_PROVIDER_RESPONSE)

    def test_missing_key_means_unavailable(self):
        old = os.environ.pop("FAKE_PROVIDER_API_KEY", None)
        try:
            fake = FakeProvider(client=client(FakeOpener(json_response(FIXTURE))))
            self.assertFalse(fake.is_configured())
            self.assertIn("FAKE_PROVIDER_API_KEY", fake.unavailable_reason())
        finally:
            if old is not None:
                os.environ["FAKE_PROVIDER_API_KEY"] = old

    def test_unverified_terms_mean_unavailable_even_with_key(self):
        unverified, opener = provider(UnverifiedProvider)
        self.assertFalse(unverified.is_configured())
        with self.assertRaises(me.MediaError) as ctx:
            unverified.search("x", lang="en", limit=10, rating="pg")
        self.assertEqual(ctx.exception.code, me.E_PROVIDER_UNAVAILABLE)
        self.assertEqual(opener.urls, [])  # no network call made

    def test_default_policy_is_most_restrictive(self):
        policy = mp.ProviderPolicy()
        self.assertFalse(any([policy.terms_reviewed, policy.allows_query_expansion, policy.allows_reordering,
                              policy.allows_mixing_providers, policy.allows_media_storage]))

    def test_only_giphy_is_registered_and_needs_the_participants_own_key(self):
        self.assertEqual(sorted(mp.PROVIDERS), ["giphy"])
        old = os.environ.pop("GIPHY_API_KEY", None)
        try:
            status = mp.provider_status()
        finally:
            if old is not None:
                os.environ["GIPHY_API_KEY"] = old
        self.assertEqual(len(status), 1)
        self.assertFalse(status[0]["configured"])
        self.assertIn("GIPHY_API_KEY", status[0]["reason"])


class SearchServiceTests(unittest.TestCase):
    def test_no_provider_never_invents_results(self):
        with self.assertRaises(me.MediaError) as ctx:
            mp.search(info(), [])
        self.assertEqual(ctx.exception.code, me.E_PROVIDER_UNAVAILABLE)
        self.assertIn("files you own", ctx.exception.message)

    def test_unconfigured_provider_never_invents_results(self):
        fake = FakeProvider(api_key="", client=client(FakeOpener(json_response(FIXTURE))))
        with self.assertRaises(me.MediaError) as ctx:
            mp.search(info(), [fake])
        self.assertEqual(ctx.exception.code, me.E_PROVIDER_UNAVAILABLE)

    def test_empty_results_are_not_an_error(self):
        fake, _ = provider(FakeProvider, json_response({"data": []}))
        document = mp.search(info(), [fake])
        self.assertEqual(document["results"], [])
        self.assertEqual(document["errors"], [])

    def test_duplicates_across_variants_and_within_response_are_merged(self):
        fake, opener = provider()
        document = mp.search(info("facepalm", emotion="frustration", max_variants=3), [fake])
        ids = [r["provider_asset_id"] for r in document["results"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(sorted(ids), ["a1", "b2", "c3", "d4"])
        a1 = next(r for r in document["results"] if r["provider_asset_id"] == "a1")
        self.assertEqual(a1["variant_index"], 0)
        self.assertEqual(len(opener.urls), 3)
        self.assertGreaterEqual(len(a1["matched_queries"]), 3)

    def test_expanded_queries_are_sent_when_policy_allows(self):
        fake, opener = provider()
        mp.search(info("facepalm", emotion="sarcasm", max_variants=3), [fake])
        sent = [u.split("q=", 1)[1].split("&", 1)[0] for u in opener.urls]
        self.assertEqual(sent, ["facepalm", "eye+roll", "%D1%81%D0%B0%D1%80%D0%BA%D0%B0%D0%B7%D0%BC"])

    def test_strict_policy_sends_only_exact_user_query_and_keeps_order(self):
        strict, opener = provider(StrictProvider)
        document = mp.search(info("Cat facepalm", emotion="frustration", max_variants=3), [strict])
        self.assertEqual(len(opener.urls), 1)
        self.assertIn("q=Cat+facepalm", opener.urls[0])
        self.assertEqual([r["provider_asset_id"] for r in document["results"]], ["a1", "b2", "c3", "d4"])
        self.assertTrue(any("exact query" in n for n in document["policy_notes"]))
        self.assertTrue(any("order kept" in n for n in document["policy_notes"]))

    def test_mixing_forbidden_providers_is_refused(self):
        strict, _ = provider(StrictProvider)
        fake, _ = provider()
        with self.assertRaises(me.MediaError) as ctx:
            mp.search(info(), [fake, strict])
        self.assertEqual(ctx.exception.code, me.E_PROVIDER_POLICY)

    def test_timeout_on_every_call_raises_and_produces_no_results(self):
        fake, _ = provider(FakeProvider, socket.timeout("t"))
        with self.assertRaises(me.MediaError) as ctx:
            mp.search(info("facepalm", emotion="frustration"), [fake])
        self.assertEqual(ctx.exception.code, me.E_PROVIDER_TIMEOUT)

    def test_429_on_every_call_raises(self):
        fake, _ = provider(FakeProvider, lambda: FakeResponse(429))
        with self.assertRaises(me.MediaError) as ctx:
            mp.search(info(), [fake])
        self.assertEqual(ctx.exception.code, me.E_PROVIDER_RATE_LIMIT)

    def test_invalid_json_on_every_call_raises(self):
        fake, _ = provider(FakeProvider, lambda: FakeResponse(200, b"{broken"))
        with self.assertRaises(me.MediaError) as ctx:
            mp.search(info(), [fake])
        self.assertEqual(ctx.exception.code, me.E_PROVIDER_RESPONSE)

    def test_partial_failure_keeps_real_results_and_reports_errors(self):
        fake, _ = provider(FakeProvider, json_response(FIXTURE), lambda: FakeResponse(429), socket.timeout("t"))
        document = mp.search(info("facepalm", emotion="frustration", max_variants=3), [fake])
        self.assertEqual(len(document["results"]), 4)
        self.assertEqual([e["code"] for e in document["errors"]], [me.E_PROVIDER_RATE_LIMIT, me.E_PROVIDER_TIMEOUT])
        self.assertNotIn(FAKE_KEY, json.dumps(document))

    def test_invalid_limit_and_rating(self):
        fake, _ = provider()
        for kwargs in ({"limit": 0}, {"limit": 51}, {"rating": "x"}):
            with self.subTest(**kwargs):
                with self.assertRaises(me.MediaError) as ctx:
                    mp.search(info(), [fake], **kwargs)
                self.assertEqual(ctx.exception.code, me.E_SCHEMA)

    def test_document_matches_schema_required_fields(self):
        fake, _ = provider()
        document = mp.search(info(), [fake])
        schema = json.loads((TOOLKIT / "schemas" / "provider-result.schema.json").read_text(encoding="utf-8"))
        for key in schema["required"]:
            self.assertIn(key, document)
        item_required = schema["properties"]["results"]["items"]["required"]
        for result in document["results"]:
            for key in item_required:
                self.assertIn(key, result)
            self.assertTrue(0 <= result["score"] <= 1)


class RankingTests(unittest.TestCase):
    def results(self):
        fake, _ = provider()
        items = [r for r in fake.search("facepalm", lang="en", limit=10, rating="pg") if r]
        unique = {r["provider_asset_id"]: r for r in reversed(items)}
        for position, item in enumerate(sorted(unique.values(), key=lambda r: r["provider_asset_id"])):
            item["provider_position"] = position
            item["variant_index"] = 0
        return list(unique.values())

    def test_ranking_is_deterministic_regardless_of_input_order(self):
        variants = info("facepalm")["variants"]
        reference = [r["provider_asset_id"] for r in mt.rank_results(self.results(), variants)]
        for seed in range(5):
            shuffled = self.results()
            random.Random(seed).shuffle(shuffled)
            self.assertEqual([r["provider_asset_id"] for r in mt.rank_results(shuffled, variants)], reference)

    def test_relevant_complete_results_rank_above_irrelevant_or_incomplete(self):
        ranked = mt.rank_results(self.results(), info("facepalm")["variants"])
        order = [r["provider_asset_id"] for r in ranked]
        self.assertEqual(order[0], "a1")               # relevant, preview, media, attribution
        self.assertLess(order.index("c3"), order.index("b2"))  # relevant without preview beats irrelevant
        self.assertEqual(order[-1], "b2")                     # irrelevant title ranks last

    def test_score_is_explainable(self):
        ranked = mt.rank_results(self.results(), info("facepalm")["variants"])
        for result in ranked:
            components = result["score_components"]
            self.assertEqual(set(components), set(mt.WEIGHTS))
            expected = round(sum(mt.WEIGHTS[k] * v for k, v in components.items()), 4)
            self.assertEqual(result["score"], expected)
        c3 = next(r for r in ranked if r["provider_asset_id"] == "c3")
        self.assertEqual(c3["score_components"]["preview"], 0.0)

    def test_ties_break_by_provider_position_then_id(self):
        base = {"provider": "fake", "title": "", "preview": None, "media": None,
                "source_page_url": None, "attribution": None, "variant_index": 0}
        items = [dict(base, provider_asset_id="z", provider_position=0), dict(base, provider_asset_id="a", provider_position=0)]
        ranked = mt.rank_results(copy.deepcopy(items), [{"query": "x", "lang": "en", "source": "user"}])
        self.assertEqual([r["provider_asset_id"] for r in ranked], ["a", "z"])

    def test_reorder_false_keeps_provider_order(self):
        items = self.results()
        ranked = mt.rank_results(items, info("facepalm")["variants"], reorder=False)
        self.assertEqual([r["provider_position"] for r in ranked], sorted(r["provider_position"] for r in items))
        self.assertEqual([r["rank"] for r in ranked], list(range(1, len(items) + 1)))


class CliTests(unittest.TestCase):
    def run_cli(self, *args, env=None):
        return subprocess.run([sys.executable, str(SCRIPTS / "video_toolkit.py"), *args], text=True,
                              capture_output=True, env=env)

    def test_meme_queries_cli(self):
        result = self.run_cli("meme-queries", "--text", "реакція розчарування")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["emotions"], ["frustration"])

    def test_media_search_without_provider_fails_honestly_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "search.json"
            env = {k: v for k, v in os.environ.items() if k != "GIPHY_API_KEY"}
            result = self.run_cli("media-search", "--query", "facepalm", "--output", str(output), env=env)
            self.assertEqual(result.returncode, 2)
            self.assertIn("ERROR: [E_PROVIDER_UNAVAILABLE]", result.stderr)
            self.assertIn("files you own", result.stderr)
            self.assertFalse(output.exists())

    def test_media_search_unknown_provider(self):
        with tempfile.TemporaryDirectory() as temp:
            result = self.run_cli("media-search", "--query", "x", "--provider", "tenor", "--output", str(Path(temp) / "s.json"))
            self.assertEqual(result.returncode, 2)
            self.assertIn("[E_PROVIDER_UNAVAILABLE]", result.stderr)

    def test_media_search_giphy_without_key_names_the_variable(self):
        with tempfile.TemporaryDirectory() as temp:
            env = {k: v for k, v in os.environ.items() if k != "GIPHY_API_KEY"}
            result = self.run_cli("media-search", "--query", "x", "--provider", "giphy",
                                  "--output", str(Path(temp) / "s.json"), env=env)
            self.assertEqual(result.returncode, 2)
            self.assertIn("[E_PROVIDER_UNAVAILABLE]", result.stderr)
            self.assertIn("GIPHY_API_KEY", result.stderr)

    def test_invalid_query_uses_coded_error(self):
        result = self.run_cli("meme-queries", "--text", "x", "--emotion", "nostalgia")
        self.assertEqual(result.returncode, 2)
        self.assertIn("ERROR: [E_SCHEMA]", result.stderr)

    def test_media_providers_cli(self):
        env = {k: v for k, v in os.environ.items() if k != "GIPHY_API_KEY"}
        result = self.run_cli("media-providers", env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        providers = json.loads(result.stdout)["providers"]
        self.assertEqual([p["provider"] for p in providers], ["giphy"])
        self.assertFalse(providers[0]["configured"])


class V1IsolationTests(unittest.TestCase):
    def test_v1_toolkit_does_not_import_media_modules(self):
        code = (
            "import importlib.util, sys\n"
            f"spec = importlib.util.spec_from_file_location('vt', {str(SCRIPTS / 'video_toolkit.py')!r})\n"
            "vt = importlib.util.module_from_spec(spec); spec.loader.exec_module(vt)\n"
            "vt.build_parser()\n"
            "print(sorted(m for m in ('media_providers', 'meme_tools', 'media_errors', 'media_assets', 'media_overlays', 'media_fetch') if m in sys.modules))\n"
        )
        result = subprocess.run([sys.executable, "-c", code], text=True, capture_output=True,
                                env={k: v for k, v in os.environ.items() if k != "GIPHY_API_KEY"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "[]")

    def test_existing_commands_still_registered(self):
        spec = importlib.util.spec_from_file_location("vt_cmds", SCRIPTS / "video_toolkit.py")
        vt = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(vt)
        parser = vt.build_parser()
        commands = parser._subparsers._group_actions[0].choices  # noqa: SLF001 - test introspection
        for name in ("inspect", "transcribe", "approve", "render", "validate"):
            self.assertIn(name, commands)


if __name__ == "__main__":
    unittest.main()
