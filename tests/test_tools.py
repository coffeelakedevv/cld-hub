"""tools/validate.py (bileşen kuralları) ve tools/update_components.py testleri.

    python -m unittest discover -s tests -p "test_*.py"
"""
import copy
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import update_components as uc  # noqa: E402
import validate  # noqa: E402

SHA = "a" * 64


def version(label, series=None, url=None):
    url = url or f"https://github.com/x/y/releases/download/{label}/tool.zip"
    return {"version": label, **({"series": series} if series else {}),
            "platforms": {"windows": [{"tools": {"tool": "tool.exe"},
                                       "files": [{"url": url, "sha256": SHA, "size": 1, "unpack": "zip"}]}]}}


def catalog(components=(), requires=()):
    return {
        "catalog_version": 3, "languages": ["en"],
        "apps": [{"id": "APP", "name": "App", "category": "app", "status": "released",
                  "release": {"version": "1.0", "platforms": {"windows": {"url": "https://e.com/a.exe", "sha256": SHA}}},
                  **({"requires": list(requires)} if requires else {})}],
        "components": list(components),
    }


def component(cid="tool", versions=None, **extra):
    return {"id": cid, "name": cid, "kind": "tool",
            "license": extra.pop("license", {"name": "MIT", "commercial": True}),
            "versions": versions or [version("1.0")], **extra}


def check(data):
    errors = validate.schema_errors(data)
    rule_errors, warnings = validate.rule_errors_and_warnings(data, Path("."))
    return errors + rule_errors, warnings


class ValidateTests(unittest.TestCase):
    def test_valid_component_and_requirement(self):
        errors, warnings = check(catalog([component()], [{"component": "tool", "min": "1.0"}]))
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])

    def test_unknown_component_and_version(self):
        errors, _ = check(catalog([component()], [{"component": "nope"}]))
        self.assertTrue(any("nope" in e for e in errors))
        errors, _ = check(catalog([component()], [{"component": "tool", "version": "9.9"}]))
        self.assertTrue(any("9.9" in e for e in errors))

    def test_version_and_min_together_rejected(self):
        errors, _ = check(catalog([component()], [{"component": "tool", "version": "1.0", "min": "1.0"}]))
        self.assertTrue(errors)

    def test_mutable_urls_rejected(self):
        for url in ("https://github.com/a/b/releases/latest/download/x.zip",
                    "https://github.com/a/b/releases/download/latest/x.zip",
                    "https://huggingface.co/org/model/resolve/main/m.gguf"):
            errors, _ = check(catalog([component(versions=[version("1.0", url=url)])]))
            self.assertTrue(any("değişebilen" in e for e in errors), url)
        pinned = "https://huggingface.co/org/model/resolve/" + "0123456789abcdef" * 2 + "01234567/m.gguf"
        errors, _ = check(catalog([component(versions=[version("1.0", url=pinned)])]))
        self.assertEqual(errors, [])

    def test_tool_must_be_among_plain_files(self):
        build = {"tools": {"m": "missing.bin"},
                 "files": [{"url": "https://e.com/v1/model.gguf", "sha256": SHA, "size": 1}]}
        data = catalog([component(versions=[{"version": "1", "platforms": {"windows": [build]}}])])
        errors, _ = check(data)
        self.assertTrue(any("missing.bin" in e for e in errors))

    def test_parent_paths_rejected(self):
        build = {"files": [{"url": "https://e.com/v1/x.zip", "sha256": SHA, "size": 1, "unpack": "zip",
                            "into": "a/../b"}]}
        errors, _ = check(catalog([component(versions=[{"version": "1", "platforms": {"windows": [build]}}])]))
        self.assertTrue(errors)

    def test_license_warnings(self):
        nc = component(license={"name": "CC-BY-NC", "commercial": False, "accept": True})
        _, warnings = check(catalog([nc], [{"component": "tool"}]))
        self.assertTrue(any("isteğe bağlı" in w for w in warnings))
        _, warnings = check(catalog([nc], [{"component": "tool", "optional": True}]))
        self.assertEqual(warnings, [])
        agpl = component(license={"name": "AGPL-3.0", "commercial": True, "closed_source": False})
        _, warnings = check(catalog([agpl], [{"component": "tool"}]))
        self.assertTrue(any("kapalı kaynak" in w for w in warnings))


class FakeUpstream:
    def __init__(self, latest, dead=()):
        self._latest, self.dead = latest, set(dead)

    def latest(self, source):
        return copy.deepcopy(self._latest)

    def reachable(self, url):
        return url not in self.dead


class UpdateTests(unittest.TestCase):
    def test_new_series_is_prepended(self):
        data = catalog([component(versions=[version("7.1-1", "7.1")], update="ffmpeg-btbn")])
        changes = uc.run(data, FakeUpstream(version("8.0-1", "8.0")))
        self.assertEqual([v["version"] for v in data["components"][0]["versions"]], ["8.0-1", "7.1-1"])
        self.assertTrue(changes)

    def test_same_series_rebuild_is_ignored(self):
        data = catalog([component(versions=[version("7.1-1", "7.1")], update="ffmpeg-btbn")])
        self.assertEqual(uc.run(data, FakeUpstream(version("7.1-2", "7.1"))), [])
        self.assertEqual(data["components"][0]["versions"][0]["version"], "7.1-1")

    def test_dead_newest_is_replaced_by_same_series_build(self):
        old = version("7.1-1", "7.1")
        data = catalog([component(versions=[old], update="ffmpeg-btbn")])
        dead = old["platforms"]["windows"][0]["files"][0]["url"]
        uc.run(data, FakeUpstream(version("7.1-2", "7.1"), dead=[dead]))
        self.assertEqual([v["version"] for v in data["components"][0]["versions"]], ["7.1-2"])

    def test_old_versions_trimmed_but_pinned_kept(self):
        versions = [version(f"1.{i}") for i in range(5, 0, -1)]
        data = catalog([component(versions=versions, update="deno")],
                       [{"component": "tool", "version": "1.1"}])
        uc.run(data, FakeUpstream(version("1.6")))
        labels = [v["version"] for v in data["components"][0]["versions"]]
        self.assertEqual(labels, ["1.6", "1.5", "1.4", "1.1"])

    def test_components_without_update_are_untouched(self):
        data = catalog([component(versions=[version("1.0")])])
        self.assertEqual(uc.run(data, FakeUpstream(version("2.0"))), [])

    def test_only_missing_files_count_as_gone(self):
        session = requests.Session()
        session.headers["Authorization"] = "Bearer test"
        sent = []

        def answer(status):
            def send(request, **_):
                sent.append(request)
                response = requests.Response()
                response.status_code, response.request, response.url = status, request, request.url
                response.raw = io.BytesIO()
                return response
            return send

        for status, expected in ((200, True), (401, True), (429, True), (503, True), (404, False), (410, False)):
            with mock.patch.object(session.get_adapter("https://"), "send", answer(status)):
                self.assertEqual(uc.Upstream(session).reachable("https://e.com/x.zip"), expected, status)
        self.assertTrue(all("Authorization" not in r.headers for r in sent))   # anahtar dosya adresine gitmez

    def test_sha_from_sums(self):
        sums = f"{SHA}  yt-dlp_win.zip\n{'b' * 64} *yt-dlp_linux\n"
        self.assertEqual(uc.sha_from_sums(sums, "yt-dlp_linux"), "b" * 64)
        self.assertEqual(uc.sha_from_sums(f"SHA256 hash: {SHA}", "deno.zip"), SHA)
        self.assertIsNone(uc.sha_from_sums(sums, "missing"))


if __name__ == "__main__":
    unittest.main()
