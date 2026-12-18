"""Regenerate synthetic RAR/7Z samples. Tests themselves need no external archiver."""
import base64
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

server = Path(__file__).resolve().parents[2]
staging = server / ".local"
staging.mkdir(exist_ok=True)
seven_zip = shutil.which("7z") or shutil.which("7zz")
rar = shutil.which("rar") or r"C:\Program Files\WinRAR\Rar.exe"


def run(args, cwd):
    subprocess.run(args, cwd=cwd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


samples = {}
with tempfile.TemporaryDirectory(dir=staging) as folder:
    root = Path(folder).resolve()
    assert root.is_relative_to(staging.resolve())
    source = root / "source"
    source.mkdir()
    nested = source / "nested"
    nested.mkdir()
    (nested / "a.car").write_text("well: A\nlat: 59.93\nlng: 30.34\ndepth: 120", encoding="utf-8")
    (nested / "скважина.car").write_bytes("№ скв Б\nШирота: 59.93\nДолгота: 30.34\nГлубина: 150".encode("cp1251"))
    for extension in ("rar", "7z"):
        for kind in ("measurements", "encrypted", "points", "oversized"):
            output = root / f"{kind}.{extension}"
            paths = ["nested"]
            if kind == "points":
                (source / "files").mkdir(exist_ok=True)
                (source / "files" / "a.car").write_bytes(b"attachment bytes")
                (source / "points.gddf").write_text(json.dumps({"format": "GDDF", "version": 1, "points": [
                    {"id": "archived", "name": "Archive well", "lat": 60, "lng": 30, "deep": "90", "fileNames": ["a.car"]}
                ]}), encoding="utf-8")
                paths = ["points.gddf", "files"]
            if kind == "oversized":
                (source / "large.car").write_bytes(b"0" * (24 * 1024 * 1024 + 1))
                paths = ["large.car"]
            if extension == "rar":
                args = [rar, "a", "-idq", "-r"]
                if kind == "encrypted":
                    args += ["-hpfixture-password"]
            else:
                args = [seven_zip, "a", "-t7z", "-bd", "-md=1m"]
                if kind == "encrypted":
                    args += ["-pfixture-password", "-mhe=on"]
            run(args + [str(output)] + paths, source)
            samples[output.name] = base64.b64encode(output.read_bytes()).decode("ascii")
        traversal = root / "traversal.7z"
        if extension == "7z":
            run([seven_zip, "a", "-t7z", "-bd", str(traversal), "nested/a.car"], source)
            run([seven_zip, "rn", str(traversal), "nested/a.car", "../escape.car"], source)
            samples[traversal.name] = base64.b64encode(traversal.read_bytes()).decode("ascii")

destination = Path(__file__).with_name("archives.json")
destination.write_text(json.dumps(samples, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"Generated {len(samples)} synthetic samples: {destination}")
