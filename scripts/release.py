"""Independent Mobile, Desktop and Server versions, packages and release gates."""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import ssl
import tomllib
import urllib.request
import uuid
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output/release"
ASSETS = OUT / "assets"
COMPONENTS = ("mobile", "desktop", "server")
PRODUCTS = {name: "Intaract Map " + name.title() for name in COMPONENTS}
DESKTOP_NAME = "Intaract Map Desktop"
SERVER_IMAGE = "ghcr.io/abokado228/intaract-map-server"


def version_code(version):
    if not re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", version):
        raise ValueError("Use a stable version X.Y.Z, without a v prefix")
    major, minor, patch = map(int, version.split("."))
    code = major * 1_000_000 + minor * 1_000 + patch
    if minor > 999 or patch > 999 or not 1 <= code <= 2_100_000_000:
        raise ValueError("Version exceeds the Android versionCode range")
    return code


def current_version(component):
    if component == "server":
        version = tomllib.loads((ROOT / "server/Cargo.toml").read_text("utf-8"))["package"]["version"]
        lock = tomllib.loads((ROOT / "server/Cargo.lock").read_text("utf-8"))
        if next(p["version"] for p in lock["package"] if p["name"] == "intaract-map-server") != version:
            raise ValueError("Server Cargo.lock version differs")
    elif component == "mobile":
        gradle = (ROOT / "mobile/android-app/app/build.gradle.kts").read_text("utf-8")
        version = re.search(r'versionName = "([^"]+)"', gradle)[1]
        if int(re.search(r"versionCode = (\d+)", gradle)[1]) != version_code(version):
            raise ValueError("Mobile versionCode differs from its versionName")
    elif component == "desktop":
        version = json.loads((ROOT / "desktop/version.json").read_text("utf-8"))["version"]
    else:
        raise ValueError("Choose mobile, desktop or server")
    version_code(version)
    return version


def set_version(component, version):
    code = version_code(version)
    if tuple(map(int, version.split('.'))) < tuple(map(int, current_version(component).split('.'))):
        raise ValueError("Release versions must not decrease")
    if component == "desktop":
        path = ROOT / "desktop/version.json"
        data = json.loads(path.read_text("utf-8"))
        data["version"] = version
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    else:
        changes = {
            "server": {
                "server/Cargo.toml": [(r'(?m)^version = "[^\"]+"', f'version = "{version}"')],
                "server/Cargo.lock": [(r'(name = "intaract-map-server"\nversion = ")[^\"]+', rf'\g<1>{version}')],
            },
            "mobile": {"mobile/android-app/app/build.gradle.kts": [
                (r'versionName = "[^\"]+"', f'versionName = "{version}"'),
                (r"versionCode = \d+", f"versionCode = {code}")]
            },
        }
        for name, substitutions in changes[component].items():
            path = ROOT / name
            content = path.read_text("utf-8")
            for pattern, replacement in substitutions:
                content, count = re.subn(pattern, replacement, content, count=1)
                if count != 1:
                    raise ValueError(f"Version field not found: {name}")
            path.write_text(content, encoding="utf-8")
    current_version(component)
    print(f"{PRODUCTS[component]} {version}; tag {release_tag(component, version)}")


def release_tag(component, version):
    version_code(version)
    if component not in COMPONENTS:
        raise ValueError("Unknown release component")
    return f"{component}-v{version}"


def asset_names(component, version, debug=False):
    version_code(version)
    suffix = {
        "mobile": f"android{'-debug' if debug else ''}.apk",
        "desktop": "windows-x64.zip",
        "server": "docker-linux-amd64.zip",
    }[component]
    return [f"intaract-map-{component}-v{version}-{suffix}", f"intaract-map-{component}.svg"]


def render_notes(component, version, debug=False):
    repository = os.environ.get("GITHUB_REPOSITORY", "ABOKADO228/Intaract_map")
    tag = release_tag(component, version)
    text = (ROOT / f".github/release-notes/{component}.md").read_text("utf-8")
    text = text.replace("@VERSION@", version).replace("@TAG@", tag).replace("@REPOSITORY@", repository)
    if debug and component == "mobile":
        text = text.replace(asset_names(component, version)[0], asset_names(component, version, True)[0])
        text = text.replace("— подписанный APK", "— тестовый debug APK")
        text = text.replace("# Intaract Map Mobile v" + version, "# Intaract Map Mobile v" + version + " (debug)")
        text += "\nЛокальная тестовая сборка подписана debug-ключом. Она не обновляет приложение с другой release-подписью.\n"
    return text


def copy_icon(component):
    shutil.copyfile(ROOT / f"assets/branding/{component}.svg", ASSETS / f"intaract-map-{component}.svg")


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
    compose = (ROOT / "server/compose.deploy.yaml").read_text("utf-8")
    compose = compose.replace(f"{SERVER_IMAGE}:latest", f"{SERVER_IMAGE}:{version}")
    example = (ROOT / "server/.env.example").read_text("utf-8")
    example = example.replace(f"{SERVER_IMAGE}:latest", f"{SERVER_IMAGE}:{version}")
    readme = render_notes("server", version)
    path = ASSETS / asset_names("server", version)[0]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in [("compose.yaml", compose), (".env.example", example),
                              ("Caddyfile", (ROOT / "server/Caddyfile").read_text("utf-8")), ("README.md", readme)]:
            archive.writestr(bundle_name + "/" + name, content.encode("utf-8"))
        archive.write(ROOT / "assets/branding/server.svg", bundle_name + "/icon.svg")
    verify_zip(path)
    copy_icon("server")


def package_desktop(version):
    directory = ROOT / "desktop/output" / DESKTOP_NAME
    if not (directory / (DESKTOP_NAME + ".exe")).is_file():
        raise ValueError("Build the onedir desktop app first")
    prefix = f"Intaract-Map-Desktop-v{version}/"
    path = ASSETS / asset_names("desktop", version)[0]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for source in sorted(directory.rglob("*")):
            relative = source.relative_to(directory)
            if source.is_file() and "data" not in relative.parts and source.suffix not in {".log", ".tmp"}:
                archive.write(source, prefix + relative.as_posix())
        archive.writestr(prefix + "README.txt", (
            f"Intaract Map Desktop v{version} — Windows x64\n\n"
            "Распакуйте ВСЮ папку и запустите «Intaract Map Desktop.exe». Python не нужен.\n"
            "Сохраняйте _internal и остальные файлы рядом с EXE.\n"
            "На экране входа укажите адрес сервера, логин и пароль пользователя.\n"
            "Для входа по паролю сервера выберите «Администратор».\n"
            "Локальный API: http://127.0.0.1:8080. Для внешнего сервера используйте HTTPS.\n"
            "Данные появятся в папке data; не удаляйте её до синхронизации.\n").encode("utf-8-sig"))
    verify_zip(path)
    copy_icon("desktop")


def package_android(version, debug):
    variant = "debug" if debug else "release"
    apk = ROOT / f"mobile/android-app/app/build/outputs/apk/{variant}/app-{variant}.apk"
    metadata = json.loads((apk.parent / "output-metadata.json").read_text("utf-8"))
    elements = metadata.get("elements", [])
    if metadata.get("applicationId") != "com.tosha.android_app" or metadata.get("variantName") != variant or len(elements) != 1:
        raise ValueError("Unexpected Android package identity or variant")
    if elements[0].get("versionName") != version or elements[0].get("versionCode") != version_code(version) or elements[0].get("outputFile") != apk.name:
        raise ValueError("Stale Android APK version; rebuild this variant")
    native_assets = ROOT / "mobile/android-app/app/src/main/assets"
    with zipfile.ZipFile(apk) as archive:
        if archive.testzip() is not None:
            raise ValueError("Corrupt APK")
        if "classes.dex" not in archive.namelist() or not any(name.startswith("lib/") and name.endswith("/libmaplibre.so") for name in archive.namelist()):
            raise ValueError("APK must contain the native Compose/MapLibre client")
        if any(name.startswith("assets/web/") for name in archive.namelist()):
            raise ValueError("Native APK must not package the React application")
        for source in native_assets.rglob("*"):
            if source.is_file() and "web" not in source.relative_to(native_assets).parts:
                if archive.read("assets/" + source.relative_to(native_assets).as_posix()) != source.read_bytes():
                    raise ValueError(f"Stale native APK asset: {source}")
    name = asset_names("mobile", version, debug)[0]
    shutil.copy2(apk, ASSETS / name)
    copy_icon("mobile")


def checksums(component, version, debug=False):
    expected = set(asset_names(component, version, debug))
    actual = {p.name for p in ASSETS.iterdir()} - {"SHA256SUMS.txt"}
    if actual != expected:
        raise ValueError(f"Expected only {component} release assets; got {actual}")
    if any((ASSETS / name).stat().st_size == 0 for name in expected):
        raise ValueError("Empty release asset")
    (ASSETS / "SHA256SUMS.txt").write_text("".join(
        f"{digest(ASSETS / name)}  {name}\n" for name in sorted(expected)), encoding="ascii")
    (OUT / "notes.md").write_text(render_notes(component, version, debug), encoding="utf-8")


def verify_upload(component, version):
    headers = {"Authorization": "Bearer " + os.environ["GH_TOKEN"], "Accept": "application/vnd.github+json"}
    tag = release_tag(component, version)
    page = 1
    # GitHub's by-tag endpoint excludes drafts. The authenticated list includes them.
    while True:
        url = f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/releases?per_page=100&page={page}"
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as response:
            releases = json.load(response)
        release = next((item for item in releases if item["tag_name"] == tag), None)
        if release is not None:
            break
        if not releases:
            raise ValueError(f"Release not found: {tag}")
        page += 1
    expected = set(asset_names(component, version)) | {"SHA256SUMS.txt"}
    if not release["draft"] or {a["name"] for a in release["assets"]} != expected:
        raise ValueError(f"Expected a {component} draft with exactly its build, icon and checksums")
    for remote in release["assets"]:
        local = ASSETS / remote["name"]
        if remote["state"] != "uploaded" or remote["size"] != local.stat().st_size or remote.get("digest") != "sha256:" + digest(local):
            raise ValueError(f"Upload checksum differs: {remote['name']}")
    print(f"{PRODUCTS[component]} uploads match their local SHA-256 checksums")


def smoke_server():
    base = os.environ.get("MAP_API_URL", "http://127.0.0.1:18091")
    context = ssl.create_default_context(cafile=os.environ.get("MAP_TLS_CA_FILE"))
    auth = "Basic " + base64.b64encode(("map:" + os.environ["MAP_SERVER_PASSWORD"]).encode()).decode()
    def call(method, route, body=None):
        req = urllib.request.Request(base + route, method=method,
            headers={"Authorization": auth, "Content-Type": "application/json"},
            data=json.dumps(body).encode() if body is not None else None)
        with urllib.request.urlopen(req, timeout=15, context=context) as response:
            return json.load(response)
    call("GET", "/health")
    state_path = Path(os.environ["MAP_SMOKE_STATE_PATH"]) if os.environ.get("MAP_SMOKE_STATE_PATH") else None
    previous = json.loads(state_path.read_text("utf-8")) if state_path and state_path.exists() else None
    point_id = previous["change"]["point_id"] if previous else str(uuid.uuid4())
    if previous and not any(p["id"] == point_id for p in call("GET", "/points")):
        raise ValueError("Point disappeared after container recreation")
    change = {"id": str(uuid.uuid4()), "point_id": point_id, "base": None,
              "point": {"id": point_id, "lat": 59.93, "lng": 30.34, "name": "CI smoke", "fileNames": []}}
    if previous:
        change = previous["change"]
    result = call("POST", "/sync", change)
    if result["status"] != "applied" or call("POST", "/sync", change) != result:
        raise ValueError("Sync retry failed against PostgreSQL")
    if previous and result != previous["result"]:
        raise ValueError("Sync receipt changed after container recreation")
    if not any(p["id"] == point_id for p in call("GET", "/points")):
        raise ValueError("Point was not persisted")
    if state_path:
        state_path.write_text(json.dumps({"change": change, "result": result}), encoding="utf-8")
    print("Docker/PostgreSQL health, sync and durable retry passed")


def smoke_desktop():
    import ctypes
    import subprocess
    import time

    directory = ROOT / "desktop/output" / DESKTOP_NAME
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    windows, titles = [], []
    with (OUT / "desktop-startup.log").open("wb") as log:
        proc = subprocess.Popen([str(directory / (DESKTOP_NAME + ".exe"))], cwd=OUT,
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
                if any(DESKTOP_NAME in title for title in titles):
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
    global OUT, ASSETS
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["metadata", "set-version", "server", "desktop", "mobile", "android", "checksums", "verify-upload", "smoke-server", "smoke-desktop"])
    parser.add_argument("version", nargs="?")
    parser.add_argument("--component", choices=COMPONENTS)
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()
    inferred = {"android": "mobile", "mobile": "mobile", "desktop": "desktop", "server": "server", "smoke-server": "server", "smoke-desktop": "desktop"}.get(args.command)
    if inferred and args.component and inferred != args.component:
        parser.error("Command and --component disagree")
    component = args.component or inferred
    if not component:
        parser.error("Choose an independent release with --component mobile, desktop or server")
    OUT = ROOT / "output/release" / component
    ASSETS = OUT / "assets"
    if args.command == "set-version":
        if args.version is None:
            parser.error("set-version requires X.Y.Z")
        set_version(component, args.version)
        return
    version = current_version(component)
    if args.version is not None and args.version != version:
        parser.error("Requested version differs from this component's manifest")
    if args.command == "metadata":
        tag = os.environ.get("GITHUB_REF_TYPE") == "tag"
        expected = release_tag(component, version)
        if tag and os.environ.get("GITHUB_REF_NAME") != expected:
            parser.error(f"Expected tag {expected}; version and tag must match this component")
        event = os.environ.get("GITHUB_EVENT_NAME")
        publish = tag and event == "push"
        signed = component == "mobile" and event != "pull_request" and (
            tag or os.environ.get("GITHUB_REF") == "refs/heads/main")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
                handle.write(f"version={version}\npublish={str(publish).lower()}\nsigned={str(signed).lower()}\ncomponent={component}\ntag={expected}\ntitle={PRODUCTS[component]} v{version}\n")
        print(f"{PRODUCTS[component]} {version}; publish={publish}; signed={signed}")
        return
    ASSETS.mkdir(parents=True, exist_ok=True)
    if args.command in ("mobile", "android"):
        package_android(version, args.debug)
    elif args.command == "checksums":
        checksums(component, version, args.debug)
    elif args.command == "verify-upload":
        verify_upload(component, version)
    elif args.command == "smoke-server":
        smoke_server()
    elif args.command == "smoke-desktop":
        smoke_desktop()
    elif args.command == "desktop":
        package_desktop(version)
    else:
        package_server(version)


if __name__ == "__main__":
    main()
