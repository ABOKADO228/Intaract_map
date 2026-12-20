from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


class BuildEntryEncodingTest(unittest.TestCase):
    def test_generated_exe_entry_starts_with_western_windows_output_encoding(self):
        build_script = Path(__file__).resolve().parents[1] / "src/my_package/build_exe.py"
        namespace = runpy.run_path(str(build_script), run_name="build_entry_encoding_test")
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            entry = directory / "source.py"
            entry.write_text("print('Карта скважин ✓')", encoding="utf-8")
            prepare = namespace["_prepare_ascii_entry_point"]
            with patch.dict(prepare.__globals__, {"BUILD_DIR": directory, "ENTRY_POINT": entry}):
                wrapper = prepare()
            result = subprocess.run([sys.executable, "-c", "import runpy,sys; "
                "sys.stdout.reconfigure(encoding='cp1252', errors='strict'); "
                "sys.stderr.reconfigure(encoding='cp1252', errors='strict'); "
                "runpy.run_path(sys.argv[1], run_name='__main__')", str(wrapper)],
                capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr.decode("cp1252", errors="replace"))
            self.assertIn(b"\\u2713", result.stdout)


if __name__ == "__main__":
    unittest.main()
