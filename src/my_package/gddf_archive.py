"""Архивный импорт и экспорт GDDF с прикрепленными файлами."""

import json
import os
import shutil
import subprocess
import zipfile

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Iterable

from gddf import read_gddf_points, write_gddf_file
from point_utils import clean_file_list, safe_file_basename


ARCHIVE_FORMAT = "GDDF_ARCHIVE"
ARCHIVE_VERSION = 1
POINTS_FILE_NAME = "points.gddf"
FILES_DIR_NAME = "files"
MANIFEST_FILE_NAME = "manifest.json"
SUPPORTED_ARCHIVE_SUFFIXES = {".zip", ".rar"}


@dataclass
class ArchivePayload:
    raw_points: list[dict]
    files_root: Path
    temp_dir: TemporaryDirectory

    def cleanup(self) -> None:
        self.temp_dir.cleanup()


def is_archive_path(file_path: os.PathLike | str) -> bool:
    return Path(file_path).suffix.lower() in SUPPORTED_ARCHIVE_SUFFIXES


def export_points_archive(
    file_path: os.PathLike | str,
    points: list[dict],
    source_file_dir: os.PathLike | str,
) -> dict:
    export_path = Path(file_path)
    suffix = export_path.suffix.lower()
    if suffix not in SUPPORTED_ARCHIVE_SUFFIXES:
        raise ValueError("Поддерживаются архивы .zip и .rar.")

    export_path.parent.mkdir(parents=True, exist_ok=True)

    with TemporaryDirectory() as temp_dir_name:
        bundle_dir = Path(temp_dir_name) / "bundle"
        manifest = _prepare_bundle(bundle_dir, points, Path(source_file_dir))

        if suffix == ".zip":
            _write_zip(export_path, bundle_dir)
        else:
            _write_rar(export_path, bundle_dir)

    return {
        "exported": manifest["pointsCount"],
        "files_exported": manifest["filesCount"],
        "missing_files": len(manifest["missingFiles"]),
        "path": str(export_path),
    }


def open_archive_payload(file_path: os.PathLike | str) -> ArchivePayload:
    archive_path = Path(file_path)
    suffix = archive_path.suffix.lower()
    if suffix not in SUPPORTED_ARCHIVE_SUFFIXES:
        raise ValueError("Поддерживаются архивы .zip и .rar.")

    temp_dir = TemporaryDirectory()
    extract_dir = Path(temp_dir.name) / "archive"
    extract_dir.mkdir(parents=True, exist_ok=True)

    try:
        if suffix == ".zip":
            _extract_zip(archive_path, extract_dir)
        else:
            _extract_rar(archive_path, extract_dir)

        points_file = _find_points_file(extract_dir)
        raw_points = read_gddf_points(str(points_file))
        files_root = _find_files_root(points_file, extract_dir)
        return ArchivePayload(raw_points=raw_points, files_root=files_root, temp_dir=temp_dir)
    except Exception:
        temp_dir.cleanup()
        raise


def _prepare_bundle(bundle_dir: Path, points: list[dict], source_file_dir: Path) -> dict:
    files_dir = bundle_dir / FILES_DIR_NAME
    files_dir.mkdir(parents=True, exist_ok=True)

    archive_points = []
    used_archive_names: set[str] = set()
    exported_file_map: dict[str, str] = {}
    missing_files: list[dict] = []

    for point in points:
        archive_point = dict(point)
        exported_files = []

        for original_name in _point_file_names(point):
            archive_name = exported_file_map.get(original_name)
            if archive_name is None:
                archive_name = _copy_file_to_bundle(
                    original_name,
                    source_file_dir,
                    files_dir,
                    used_archive_names,
                )
                if archive_name:
                    exported_file_map[original_name] = archive_name
                else:
                    missing_files.append(
                        {
                            "pointId": str(point.get("id") or ""),
                            "fileName": original_name,
                        }
                    )
                    continue

            if archive_name not in exported_files:
                exported_files.append(archive_name)

        archive_point["fileNames"] = exported_files
        archive_point["fileName"] = exported_files[0] if exported_files else ""
        archive_points.append(archive_point)

    write_gddf_file(str(bundle_dir / POINTS_FILE_NAME), archive_points)

    manifest = {
        "format": ARCHIVE_FORMAT,
        "version": ARCHIVE_VERSION,
        "createdAt": datetime.now(timezone.utc).isoformat(),
        "pointsFile": POINTS_FILE_NAME,
        "filesDir": FILES_DIR_NAME,
        "pointsCount": len(archive_points),
        "filesCount": len(exported_file_map),
        "missingFiles": missing_files,
    }

    with open(bundle_dir / MANIFEST_FILE_NAME, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
        handle.write("\n")

    return manifest


def _point_file_names(point: dict) -> list[str]:
    names = []
    primary = safe_file_basename(point.get("fileName"))
    if primary:
        names.append(primary)
    names.extend(safe_file_basename(name) for name in point.get("fileNames") or [])
    return clean_file_list(name for name in names if name)


def _copy_file_to_bundle(
    original_name: str,
    source_file_dir: Path,
    target_files_dir: Path,
    used_archive_names: set[str],
) -> str | None:
    safe_name = safe_file_basename(original_name)
    if not safe_name:
        return None

    source_path = source_file_dir / safe_name
    if not source_path.is_file():
        return None

    archive_name = _unique_file_name(safe_name, used_archive_names)
    shutil.copy2(source_path, target_files_dir / archive_name)
    return archive_name


def _unique_file_name(file_name: str, used_names: set[str]) -> str:
    safe_name = safe_file_basename(file_name) or "file"
    candidate = safe_name
    path = Path(safe_name)
    counter = 1
    while candidate in used_names:
        candidate = f"{path.stem}_{counter}{path.suffix}"
        counter += 1

    used_names.add(candidate)
    return candidate


def _write_zip(export_path: Path, bundle_dir: Path) -> None:
    with zipfile.ZipFile(export_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for file_path in _iter_bundle_files(bundle_dir):
            archive.write(file_path, file_path.relative_to(bundle_dir).as_posix())


def _write_rar(export_path: Path, bundle_dir: Path) -> None:
    rar_exe = _find_rar_writer()
    if rar_exe is None:
        raise ValueError(
            "Создание RAR требует установленного WinRAR/Rar.exe. "
            "Экспортируйте ZIP-архив или установите WinRAR."
        )

    if export_path.exists():
        export_path.unlink()

    args = [str(rar_exe), "a", "-r", "-ep1", str(export_path), POINTS_FILE_NAME]
    if (bundle_dir / FILES_DIR_NAME).exists():
        args.append(FILES_DIR_NAME)
    args.append(MANIFEST_FILE_NAME)

    _run_archive_tool(args, bundle_dir, "Не удалось создать RAR-архив.")


def _iter_bundle_files(bundle_dir: Path) -> Iterable[Path]:
    return sorted(path for path in bundle_dir.rglob("*") if path.is_file())


def _extract_zip(archive_path: Path, target_dir: Path) -> None:
    with zipfile.ZipFile(archive_path, "r") as archive:
        for member in archive.infolist():
            member_name = member.filename.replace("\\", "/")
            if member.is_dir():
                continue
            if _is_unsafe_archive_name(member_name):
                raise ValueError(f"Небезопасный путь в архиве: {member.filename}")

            target_path = target_dir / member_name
            target_path.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member, "r") as source, open(target_path, "wb") as target:
                shutil.copyfileobj(source, target)


def _extract_rar(archive_path: Path, target_dir: Path) -> None:
    seven_zip = _find_7z()
    if seven_zip is not None:
        _run_archive_tool(
            [str(seven_zip), "x", "-y", f"-o{target_dir}", str(archive_path)],
            None,
            "Не удалось распаковать RAR-архив через 7-Zip.",
        )
        return

    unrar = _find_command(["unrar"])
    if unrar is not None:
        _run_archive_tool(
            [str(unrar), "x", "-y", str(archive_path), str(target_dir)],
            None,
            "Не удалось распаковать RAR-архив через unrar.",
        )
        return

    raise ValueError(
        "Импорт RAR требует установленного 7-Zip или unrar. "
        "ZIP-архивы импортируются без внешних программ."
    )


def _find_points_file(extract_dir: Path) -> Path:
    direct = extract_dir / POINTS_FILE_NAME
    if direct.is_file():
        return direct

    candidates = sorted(extract_dir.rglob("*.gddf"))
    if candidates:
        return candidates[0]

    raise ValueError("В архиве не найден файл points.gddf.")


def _find_files_root(points_file: Path, extract_dir: Path) -> Path:
    sibling = points_file.parent / FILES_DIR_NAME
    if sibling.exists():
        return sibling

    root_files = extract_dir / FILES_DIR_NAME
    if root_files.exists():
        return root_files

    return sibling


def _is_unsafe_archive_name(member_name: str) -> bool:
    parts = [part for part in member_name.split("/") if part]
    if not parts:
        return False

    return (
        member_name.startswith("/")
        or member_name.startswith("\\")
        or ":" in parts[0]
        or any(part == ".." for part in parts)
    )


def _run_archive_tool(args: list[str], cwd: Path | None, message: str) -> None:
    result = subprocess.run(
        args,
        cwd=os.fspath(cwd) if cwd else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()
        raise ValueError(f"{message}\n{detail}".strip())


def _find_7z() -> Path | None:
    command = _find_command(["7z", "7zz", "7za"])
    if command:
        return command

    for env_name in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env_name)
        if not base:
            continue

        candidate = Path(base) / "7-Zip" / "7z.exe"
        if candidate.exists():
            return candidate

    return None


def _find_rar_writer() -> Path | None:
    command = _find_command(["rar", "Rar.exe"])
    if command:
        return command

    for env_name in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env_name)
        if not base:
            continue

        for candidate_name in ("WinRAR/Rar.exe", "WinRAR/WinRAR.exe"):
            candidate = Path(base) / candidate_name
            if candidate.exists():
                return candidate

    return None


def _find_command(names: list[str]) -> Path | None:
    for name in names:
        found = shutil.which(name)
        if found:
            return Path(found)

    return None
