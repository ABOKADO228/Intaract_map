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
MANIFESTS = ["server/Cargo.toml", "server/Cargo.lock", "desktop/version.json", "mobile/android-app/app/build.gradle.kts", "mobile/react-webview/package.json", "mobile/react-webview/package-lock.json"]


class ReleaseGatesTest(unittest.TestCase):
    def test_server_bundle_runs_from_registry_without_source_or_image_archive(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            with patch.object(release, "ASSETS", output):
                release.package_server("0.1.0")
            with zipfile.ZipFile(output / release.asset_names("server", "0.1.0")[0]) as archive:
                prefix = "intaract-map-server-v0.1.0/"
                self.assertEqual(set(archive.namelist()), {prefix + name for name in
                    ["compose.yaml", ".env.example", "Caddyfile", "README.md", "icon.svg"]})
                for name in ["compose.yaml", ".env.example"]:
                    text = archive.read(prefix + name).decode()
                    self.assertIn(release.SERVER_IMAGE + ":0.1.0", text)
                    self.assertNotIn(":latest", text)
                    self.assertNotIn("build:", text)
                caddy = archive.read(prefix + "Caddyfile").decode()
                self.assertIn("profile shortlived", caddy)
                self.assertIn("default_sni {$MAP_PUBLIC_IP}", caddy)

    def copy_manifests(self, root):
        for name in MANIFESTS:
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(release.ROOT / name, target)

    def test_android_updates_have_increasing_version_codes_and_invalid_versions_fail(self):
        codes = [release.version_code(v) for v in ["0.0.1", "0.0.2", "0.0.999", "0.1.0", "1.0.0"]]
        self.assertEqual(codes, sorted(set(codes)))
        for value in ["0.0.0", "01.0.0", "v1.0.0", "1.0.0-rc1", "0.1000.0", "0.0.1000", "2101.0.0", "../1.0.0"]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                release.version_code(value)

    def test_versions_change_only_the_chosen_component(self):
        for component, changed in [("mobile", {MANIFESTS[3]}), ("server", set(MANIFESTS[:2])), ("desktop", {MANIFESTS[2]})]:
            with self.subTest(component=component), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                self.copy_manifests(root)
                before = {name: (root / name).read_bytes() for name in MANIFESTS}
                with patch.object(release, "ROOT", root):
                    code = release.version_code(release.current_version(component)) + 1
                    next_version = f"{code // 1_000_000}.{code // 1000 % 1000}.{code % 1000}"
                    release.set_version(component, next_version)
                    self.assertEqual(release.current_version(component), next_version)
                    with self.assertRaisesRegex(ValueError, "decrease"):
                        release.set_version(component, "0.0.1")
                actual = {name for name in MANIFESTS if (root / name).read_bytes() != before[name]}
                self.assertEqual(actual, changed)
                if component == "server":
                    self.assertEqual(release.tomllib.loads(before[MANIFESTS[0]].decode())["dependencies"], release.tomllib.loads((root / MANIFESTS[0]).read_text("utf-8"))["dependencies"])

    def test_unrelated_broken_version_cannot_block_a_component(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.copy_manifests(root)
            (root / "server/Cargo.lock").write_text("broken", encoding="utf-8")
            with patch.object(release, "ROOT", root):
                self.assertTrue(release.current_version("mobile"))
                self.assertTrue(release.current_version("desktop"))

    def run_metadata(self, component, env):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "outputs"
            values = {"GITHUB_OUTPUT": str(output), "GITHUB_REF_TYPE": "branch", "GITHUB_REF": "refs/heads/main", "GITHUB_EVENT_NAME": "push", **env}
            with patch.dict(os.environ, values), patch("sys.argv", ["release.py", "metadata", "--component", component]):
                release.main()
            return output.read_text("utf-8")

    def test_each_tag_selects_only_its_matching_component(self):
        for component in release.COMPONENTS:
            version = release.current_version(component)
            output = self.run_metadata(component, {"GITHUB_REF_TYPE": "tag", "GITHUB_REF_NAME": f"{component}-v{version}"})
            self.assertIn("publish=true", output)
            self.assertIn("signed=" + str(component == "mobile").lower(), output)
            self.assertIn(f"component={component}", output)
            self.assertIn(f"title={release.PRODUCTS[component]} v{version}", output)
            for wrong in ["v" + version, "other-v" + version, component + "-v9.9.9"]:
                with self.subTest(component=component, tag=wrong), self.assertRaises(SystemExit):
                    self.run_metadata(component, {"GITHUB_REF_TYPE": "tag", "GITHUB_REF_NAME": wrong})

    def test_pull_requests_never_sign_or_publish_and_manual_runs_do_not_publish(self):
        for component in release.COMPONENTS:
            for event in ["pull_request", "workflow_dispatch"]:
                output = self.run_metadata(component, {"GITHUB_EVENT_NAME": event, "GITHUB_REF": "refs/pull/42/merge"})
                self.assertIn("publish=false", output)
                self.assertIn("signed=false", output)
        self.assertIn("signed=true", self.run_metadata("mobile", {}))

    def test_global_release_and_mismatched_component_are_rejected(self):
        for args in [["metadata"], ["set-version", "0.1.0"], ["mobile", "--component", "server"]]:
            with patch("sys.argv", ["release.py", *args]), self.assertRaises(SystemExit):
                release.main()

    def test_checksum_sets_are_isolated_and_incomplete_or_extra_packages_fail(self):
        for component in release.COMPONENTS:
            with self.subTest(component=component), tempfile.TemporaryDirectory() as temp:
                directory = Path(temp)
                for name in release.asset_names(component, "0.1.0"):
                    (directory / name).write_bytes(b"complete asset")
                with patch.object(release, "ASSETS", directory), patch.object(release, "OUT", directory):
                    release.checksums(component, "0.1.0")
                    sums = (directory / "SHA256SUMS.txt").read_text("ascii")
                    self.assertEqual(len(sums.splitlines()), 2)
                    self.assertIn(release.PRODUCTS[component], (directory / "notes.md").read_text("utf-8"))
                    (directory / "notes.md").unlink()
                    (directory / "other-component.zip").write_bytes(b"unrelated")
                    with self.assertRaises(ValueError):
                        release.checksums(component, "0.1.0")
                    (directory / "other-component.zip").unlink()
                    (directory / release.asset_names(component, "0.1.0")[0]).unlink()
                    with self.assertRaises(ValueError):
                        release.checksums(component, "0.1.0")

    def test_native_mobile_packaging_verifies_assets_and_rejects_react(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "packaged"; output.mkdir()
            source = root / "assets/branding"; source.mkdir(parents=True)
            (source / "mobile.svg").write_bytes(b"mobile icon")
            assets = root / "mobile/android-app/app/src/main/assets"; assets.mkdir(parents=True)
            (assets / "native-migration.html").write_bytes(b"read-only migration")
            apk = root / "mobile/android-app/app/build/outputs/apk/debug/app-debug.apk"; apk.parent.mkdir(parents=True)
            metadata = {"applicationId": "com.tosha.android_app", "variantName": "debug", "elements": [{"versionName": "0.1.0", "versionCode": 1000, "outputFile": apk.name}]}
            (apk.parent / "output-metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
            def build(extra=None, migration=b"read-only migration"):
                with zipfile.ZipFile(apk, "w") as archive:
                    archive.writestr("classes.dex", b"native code")
                    archive.writestr("lib/arm64-v8a/libmaplibre.so", b"native map")
                    archive.writestr("assets/native-migration.html", migration)
                    if extra:
                        archive.writestr(extra, b"legacy web app")
            with patch.object(release, "ROOT", root), patch.object(release, "ASSETS", output):
                build(); release.package_android("0.1.0", True)
                self.assertTrue((output / release.asset_names("mobile", "0.1.0", True)[0]).is_file())
                self.assertEqual((output / "intaract-map-mobile.svg").read_bytes(), b"mobile icon")
                build("assets/web/index.html")
                with self.assertRaisesRegex(ValueError, "React"):
                    release.package_android("0.1.0", True)
                build(migration=b"stale migration")
                with self.assertRaisesRegex(ValueError, "Stale native"):
                    release.package_android("0.1.0", True)
                with self.assertRaisesRegex(ValueError, "Stale Android"):
                    release.package_android("0.1.1", True)

    def test_private_archive_files_and_corrupt_archives_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ["App/data/client_settings.json", "App/release.p12", "App/release.jks", "App/app.log"]:
                path = root / "bad.zip"
                with zipfile.ZipFile(path, "w") as archive:
                    archive.writestr(name, "private")
                with self.subTest(name=name), self.assertRaises(ValueError):
                    release.verify_zip(path)

    def test_publishing_checks_only_this_tag_and_never_accepts_published_or_mixed_assets(self):
        for component in release.COMPONENTS:
            with self.subTest(component=component), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                assets = []
                for name in release.asset_names(component, "0.1.0") + ["SHA256SUMS.txt"]:
                    file = root / name; file.write_bytes(b"build bytes")
                    assets.append({"name": name, "state": "uploaded", "size": file.stat().st_size, "digest": "sha256:" + release.digest(file)})
                remote = {"tag_name": f"{component}-v0.1.0", "draft": True, "assets": assets}
                with patch.object(release, "ASSETS", root), patch.dict(os.environ, {"GH_TOKEN": "test-only", "GITHUB_REPOSITORY": "owner/repo"}):
                    with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps([remote]).encode())) as open_url:
                        release.verify_upload(component, "0.1.0")
                        self.assertTrue(open_url.call_args.args[0].full_url.endswith("/releases?per_page=100&page=1"))
                    remote["assets"][0]["digest"] = "sha256:wrong"
                    with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps([remote]).encode())), self.assertRaises(ValueError):
                        release.verify_upload(component, "0.1.0")
                    remote["draft"] = False
                    with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps([remote]).encode())), self.assertRaises(ValueError):
                        release.verify_upload(component, "0.1.0")

    def test_draft_lookup_paginates_and_does_not_choose_another_components_release(self):
        pages = [[{"tag_name": "desktop-v0.1.0", "draft": True, "assets": []}], []]
        responses = [io.BytesIO(json.dumps(page).encode()) for page in pages]
        with patch.dict(os.environ, {"GH_TOKEN": "test-only", "GITHUB_REPOSITORY": "owner/repo"}), patch("urllib.request.urlopen", side_effect=responses) as open_url:
            with self.assertRaisesRegex(ValueError, "mobile-v0.1.0"):
                release.verify_upload("mobile", "0.1.0")
            self.assertEqual(open_url.call_count, 2)
            self.assertTrue(open_url.call_args.args[0].full_url.endswith("page=2"))

    def test_workflows_build_and_publish_components_without_cross_component_dependencies(self):
        for component in release.COMPONENTS:
            text = (release.ROOT / f".github/workflows/release-{component}.yml").read_text("utf-8")
            self.assertIn(f"tags: ['{component}-v*.*.*']", text)
            self.assertIn(f"needs: [metadata, {component}]", text)
            self.assertIn(f"name: build-{component}", text)
            for other in set(release.COMPONENTS) - {component}:
                self.assertNotIn(f"  {other}:\n", text)
            self.assertIn("uses: ./.github/workflows/publish-release.yml", text)


if __name__ == "__main__":
    unittest.main()
