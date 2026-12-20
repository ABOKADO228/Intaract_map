import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import zipfile

SPEC = importlib.util.spec_from_file_location("release", Path(__file__).resolve().parents[1] / "release.py")
release = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(release)


class ReleaseGatesTest(unittest.TestCase):
    def test_android_updates_have_increasing_version_codes_and_invalid_versions_fail(self):
        versions = ["0.0.1", "0.0.2", "0.0.999", "0.1.0", "1.0.0"]
        codes = [release.version_code(version) for version in versions]
        self.assertEqual(codes, sorted(set(codes)))
        self.assertEqual(codes[:2], [1, 2])
        for invalid in ["0.0.0", "01.0.0", "v1.0.0", "1.0.0-rc1", "0.1000.0", "0.0.1000", "2101.0.0", "../1.0.0"]:
            with self.subTest(version=invalid), self.assertRaises(ValueError):
                release.version_code(invalid)

    def test_version_command_updates_every_manifest_without_changing_dependencies(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            names = ["server/Cargo.toml", "server/Cargo.lock", "mobile/react-webview/package.json",
                     "mobile/react-webview/package-lock.json", "mobile/android-app/app/build.gradle.kts"]
            for name in names:
                destination = root / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(release.ROOT / name, destination)
            before = release.tomllib.loads((root / "server/Cargo.toml").read_text("utf-8"))["dependencies"]
            with patch.object(release, "ROOT", root):
                release.set_version("0.0.2")
                self.assertEqual(release.current_version(), "0.0.2")
            after = release.tomllib.loads((root / "server/Cargo.toml").read_text("utf-8"))["dependencies"]
            self.assertEqual(before, after)

    def test_tag_mismatch_fails_before_builds_and_matching_tag_enables_publishing(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "outputs"
            with patch.dict(os.environ, {"GITHUB_REF_TYPE": "tag", "GITHUB_REF_NAME": "v9.9.9",
                    "GITHUB_EVENT_NAME": "push", "GITHUB_OUTPUT": str(output)}), patch("sys.argv", ["release.py", "metadata"]):
                with self.assertRaises(SystemExit):
                    release.main()
                self.assertFalse(output.exists())
                os.environ["GITHUB_REF_NAME"] = "v" + release.current_version()
                release.main()
                self.assertIn("publish=true\nsigned=true", output.read_text("utf-8"))

    def test_pull_requests_never_request_signing_or_publishing(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "outputs"
            with patch.dict(os.environ, {"GITHUB_REF_TYPE": "branch", "GITHUB_REF": "refs/pull/42/merge",
                    "GITHUB_EVENT_NAME": "pull_request", "GITHUB_OUTPUT": str(output)}), patch("sys.argv", ["release.py", "metadata"]):
                release.main()
                self.assertIn("publish=false\nsigned=false", output.read_text("utf-8"))

    def test_incomplete_release_and_private_archive_files_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.object(release, "ASSETS", root), self.assertRaises(ValueError):
                release.checksums("0.0.1")
            self.assertFalse((root / "SHA256SUMS.txt").exists())
            for name in ["App/data/client_settings.json", "App/release.p12", "App/release.jks", "App/app.log"]:
                archive = root / "bad.zip"
                with zipfile.ZipFile(archive, "w") as handle:
                    handle.writestr(name, "private")
                with self.subTest(name=name), self.assertRaises(ValueError):
                    release.verify_zip(archive)

    def test_publishing_requires_matching_uploads_and_a_draft_release(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            assets = []
            for name in release.asset_names("0.0.1") + ["SHA256SUMS.txt"]:
                path = root / name
                path.write_bytes(b"build bytes")
                assets.append({"name": name, "state": "uploaded", "size": path.stat().st_size,
                               "digest": "sha256:" + release.digest(path)})
            remote = {"draft": True, "assets": assets}
            with patch.object(release, "ASSETS", root), patch.dict(os.environ,
                    {"GH_TOKEN": "test-only", "GITHUB_REPOSITORY": "owner/repo"}):
                with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(remote).encode())):
                    release.verify_upload("0.0.1")
                remote["assets"][0]["digest"] = "sha256:wrong"
                with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(remote).encode())), self.assertRaises(ValueError):
                    release.verify_upload("0.0.1")
                remote["draft"] = False
                with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(remote).encode())), self.assertRaises(ValueError):
                    release.verify_upload("0.0.1")


if __name__ == "__main__":
    unittest.main()
