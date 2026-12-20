"""Version, package and verify the three GitHub Release assets (stdlib only)."""
import argparse
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tomllib
import urllib.request
import uuid
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output/release"
ASSETS = OUT / "assets"


def version_code(version):
    if not re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", version):
        raise ValueError("Use a stable version X.Y.Z, without a v prefix")
    major, minor, patch = map(int, version.split("."))
    code = major * 1_000_000 + minor * 1_000 + patch
    if minor > 999 or patch > 999 or not 1 <= code <= 2_100_000_000:
        raise ValueError("Version exceeds the Android versionCode range")
    return code


def current_version():
    version = tomllib.loads((ROOT / "server/Cargo.toml").read_text("utf-8"))["package"]["version"]
    code = version_code(version)
    lock = tomllib.loads((ROOT / "server/Cargo.lock").read_text("utf-8"))
    if next(p["version"] for p in lock["package"] if p["name"] == "intaract-map-server") != version:
        raise ValueError("Cargo.lock version differs")
    package = json.loads((ROOT / "mobile/react-webview/package.json").read_text("utf-8"))
    lock = json.loads((ROOT / "mobile/react-webview/package-lock.json").read_text("utf-8"))
    gradle = (ROOT / "mobile/android-app/app/build.gradle.kts").read_text("utf-8")
    if not (package["version"] == lock["version"] == lock["packages"][""]["version"] == version
            == re.search(r'versionName = "([^"]+)"', gradle)[1]):
        raise ValueError("Project versions differ; run scripts/release.py set-version X.Y.Z")
    if int(re.search(r"versionCode = (\d+)", gradle)[1]) != code:
        raise ValueError("Android versionCode differs from the release version")
    return version


def set_version(version):
    code = version_code(version)
    changes = {
        "server/Cargo.toml": [(r'(?m)^version = "[^"]+"', f'version = "{version}"')],
        "server/Cargo.lock": [(r'(name = "intaract-map-server"\nversion = ")[^"]+', rf'\g<1>{version}')],
        "mobile/android-app/app/build.gradle.kts": [
            (r'versionName = "[^"]+"', f'versionName = "{version}"'),
            (r"versionCode = \d+", f"versionCode = {code}")],
    }
    for name in ["mobile/react-webview/package.json", "mobile/react-webview/package-lock.json"]:
        path = ROOT / name
        data = json.loads(path.read_text("utf-8"))
        data["version"] = version
        if "packages" in data:
            data["packages"][""]["version"] = version
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for name, substitutions in changes.items():
        path = ROOT / name
        content = path.read_text("utf-8")
        for pattern, replacement in substitutions:
            content, count = re.subn(pattern, replacement, content, count=1)
            if count != 1:
                raise ValueError(f"Version field not found: {name}")
        path.write_text(content, encoding="utf-8")
    current_version()
    print(f"Version {version}; Android versionCode {code}")


def asset_names(version):
    return [f"intaract-map-server-v{version}-docker-linux-amd64.zip",
            f"intaract-map-desktop-v{version}-windows-x64.zip",
            f"intaract-map-v{version}-android.apk"]


def digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def verify_zip(path):
    with zipfile.ZipFile(path) as archive:
        if archive.testzip() is not None:
            raise ValueError(f"Corrupt archive: {path}")
        for name in archive.namelist():
            if "data" in Path(name).parts or name.endswith((".p12", ".jks", ".log")):
                raise ValueError(f"Private/runtime file in archive: {name}")


def package_server(version):
    bundle_name = f"intaract-map-server-v{version}"
    image = OUT / "server-image.tar"
    compressed = OUT / f"intaract-map-server-{version}.tar.gz"
    with image.open("rb") as source, compressed.open("wb") as target:
        with gzip.GzipFile(filename="", mode="wb", fileobj=target, mtime=0) as gz:
            shutil.copyfileobj(source, gz, length=1024 * 1024)
    compose = (ROOT / "server/compose.deploy.yaml").read_text("utf-8")
    build = "    build:\n      context: .\n      dockerfile: Dockerfile\n"
    if compose.count(build) != 1:
        raise ValueError("Deployment Compose changed; update the release packager")
    compose = compose.replace(build, "").replace("intaract-map-server:latest", f"intaract-map-server:{version}")
    example = (ROOT / "server/.env.example").read_text("utf-8")
    example = example.replace("intaract-map-server:latest", f"intaract-map-server:{version}")
    example = example.replace("MAP_WEB_ORIGINS=", "MAP_WEB_ORIGINS=null,", 1)
    readme = (ROOT / ".github/release-notes.md").read_text("utf-8").replace("@VERSION@", version)
    path = ASSETS / asset_names(version)[0]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in [("compose.yaml", compose), (".env.example", example), ("README.md", readme)]:
            archive.writestr(bundle_name + "/" + name, content.encode("utf-8"))
        archive.write(compressed, bundle_name + "/" + compressed.name, compress_type=zipfile.ZIP_STORED)
    verify_zip(path)


def package_desktop(version):
    directory = ROOT / "desktop/output/Карта скважин"
    if not (directory / "Карта скважин.exe").is_file():
        raise ValueError("Build the onedir desktop app first")
    prefix = f"Intaract-Map-v{version}/"
    path = ASSETS / asset_names(version)[1]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for source in sorted(directory.rglob("*")):
            relative = source.relative_to(directory)
            if source.is_file() and "data" not in relative.parts and source.suffix not in {".log", ".tmp"}:
                archive.write(source, prefix + relative.as_posix())
        archive.writestr(prefix + "README.txt", (
            f"Intaract Map v{version} — Windows x64\n\n"
            "Распакуйте ВСЮ папку и запустите «Карта скважин.exe». Python не нужен.\n"
            "Сохраняйте _internal и остальные файлы рядом с EXE.\n"
            "В настройках карты укажите адрес сервера и пароль MAP_SERVER_PASSWORD.\n"
            "Локальный API: http://127.0.0.1:8080. Для внешнего сервера используйте HTTPS.\n"
            "Данные появятся в папке data; не удаляйте её до синхронизации.\n").encode("utf-8-sig"))
    verify_zip(path)


def package_android(version, debug):
    variant = "debug" if debug else "release"
    apk = ROOT / f"mobile/android-app/app/build/outputs/apk/{variant}/app-{variant}.apk"
    dist = ROOT / "mobile/react-webview/dist"
    with zipfile.ZipFile(apk) as archive:
        if archive.testzip() is not None:
            raise ValueError("Corrupt APK")
        if not (dist / "index.html").is_file():
            raise ValueError("Build React first")
        for source in dist.rglob("*"):
            if source.is_file() and archive.read("assets/web/" + source.relative_to(dist).as_posix()) != source.read_bytes():
                raise ValueError(f"Stale APK asset: {source}")
    name = f"intaract-map-v{version}-android{'-debug' if debug else ''}.apk"
    shutil.copy2(apk, ASSETS / name)


def checksums(version):
    expected = set(asset_names(version))
    actual = {p.name for p in ASSETS.iterdir()} - {"SHA256SUMS.txt"}
    if actual != expected:
        raise ValueError(f"Expected exactly the three release builds; got {actual}")
    (ASSETS / "SHA256SUMS.txt").write_text("".join(
        f"{digest(ASSETS / name)}  {name}\n" for name in sorted(expected)), encoding="ascii")
    (OUT / "notes.md").write_text((ROOT / ".github/release-notes.md").read_text("utf-8").replace("@VERSION@", version), encoding="utf-8")


def verify_upload(version):
    headers = {"Authorization": "Bearer " + os.environ["GH_TOKEN"], "Accept": "application/vnd.github+json"}
    url = f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/releases/tags/v{version}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as response:
        release = json.load(response)
    expected = set(asset_names(version)) | {"SHA256SUMS.txt"}
    if not release["draft"] or {a["name"] for a in release["assets"]} != expected:
        raise ValueError("Expected a draft with exactly four assets")
    for remote in release["assets"]:
        local = ASSETS / remote["name"]
        if remote["state"] != "uploaded" or remote["size"] != local.stat().st_size or remote.get("digest") != "sha256:" + digest(local):
            raise ValueError(f"Upload checksum differs: {remote['name']}")
    print("All four GitHub uploads match their local SHA-256 checksums")


def smoke_server():
    base = os.environ.get("MAP_API_URL", "http://127.0.0.1:18091")
    auth = "Basic " + base64.b64encode(("map:" + os.environ["MAP_SERVER_PASSWORD"]).encode()).decode()
    def call(method, route, body=None):
        req = urllib.request.Request(base + route, method=method,
            headers={"Authorization": auth, "Content-Type": "application/json"},
            data=json.dumps(body).encode() if body is not None else None)
        with urllib.request.urlopen(req, timeout=15) as response:
            return json.load(response)
    call("GET", "/health")
    point_id = str(uuid.uuid4())
    change = {"id": str(uuid.uuid4()), "point_id": point_id, "base": None,
              "point": {"id": point_id, "lat": 59.93, "lng": 30.34, "name": "CI smoke", "fileNames": []}}
    result = call("POST", "/sync", change)
    if result["status"] != "applied" or call("POST", "/sync", change) != result:
        raise ValueError("Sync retry failed against PostgreSQL")
    if not any(p["id"] == point_id for p in call("GET", "/points")):
        raise ValueError("Point was not persisted")
    print("Docker/PostgreSQL health, sync and durable retry passed")


def smoke_desktop():
    import ctypes
    import subprocess
    import time

    directory = ROOT / "desktop/output/Карта скважин"
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    windows, titles = [], []
    with (OUT / "desktop-startup.log").open("wb") as log:
        proc = subprocess.Popen([str(directory / "Карта скважин.exe")], cwd=OUT,
            env={**os.environ, "MAP_API_URL": "http://127.0.0.1:9", "MAP_SERVER_PASSWORD": "ci-offline-startup"},
            startupinfo=startup, stdout=log, stderr=subprocess.STDOUT)
        def visit(hwnd, unused):
            pid = ctypes.c_ulong()
            ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == proc.pid:
                title = ctypes.create_unicode_buffer(512)
                ctypes.windll.user32.GetWindowTextW(hwnd, title, 512)
                windows.append(hwnd)
                titles.append(title.value)
            return True
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    raise RuntimeError(f"Packaged desktop exited: {proc.returncode}")
                windows.clear()
                titles.clear()
                ctypes.windll.user32.EnumWindows(callback_type(visit), 0)
                if "Unhandled exception in script" in titles:
                    raise RuntimeError("Packaged desktop raised an exception")
                if any("скважин" in title.lower() for title in titles):
                    time.sleep(3)
                    if proc.poll() is not None:
                        raise RuntimeError("Desktop exited after opening its main window")
                    print("Packaged desktop main window opened in offline mode")
                    return
                time.sleep(0.5)
            raise RuntimeError(f"Desktop main window not found; titles: {titles}")
        except Exception:
            log.flush()
            print((OUT / "desktop-startup.log").read_text("utf-8", errors="replace")[-12000:])
            app_log = directory / "Карта скважин.log"
            if app_log.is_file():
                print(app_log.read_text("utf-8", errors="replace")[-12000:])
            raise
        finally:
            for hwnd in windows:
                ctypes.windll.user32.PostMessageW(ctypes.c_void_p(hwnd), 0x0010, 0, 0)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["metadata", "set-version", "server", "desktop", "android", "checksums", "verify-upload", "smoke-server", "smoke-desktop"])
    parser.add_argument("version", nargs="?")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()
    if args.command == "set-version":
        if args.version is None:
            parser.error("set-version requires X.Y.Z")
        set_version(args.version)
        return
    version = current_version()
    if args.version is not None and args.version != version:
        parser.error("Requested version differs from the source manifests")
    if args.command == "metadata":
        tag = os.environ.get("GITHUB_REF_TYPE") == "tag"
        if tag and os.environ.get("GITHUB_REF_NAME") != "v" + version:
            parser.error("Tag and project versions differ; run set-version before tagging")
        signed = os.environ.get("GITHUB_EVENT_NAME") != "pull_request" and (
            tag or os.environ.get("GITHUB_REF") == "refs/heads/main")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
                handle.write(f"version={version}\npublish={str(tag).lower()}\nsigned={str(signed).lower()}\n")
        print(f"Version {version}; publish={tag}; signed={signed}")
        return
    ASSETS.mkdir(parents=True, exist_ok=True)
    functions = {"server": package_server, "desktop": package_desktop,
                 "checksums": checksums, "verify-upload": verify_upload}
    if args.command == "android":
        package_android(version, args.debug)
    elif args.command == "smoke-server":
        smoke_server()
    elif args.command == "smoke-desktop":
        smoke_desktop()
    else:
        functions[args.command](version)


if __name__ == "__main__":
    main()
