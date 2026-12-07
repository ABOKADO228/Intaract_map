import os
from pathlib import Path
import subprocess
import sys
import unittest


PACKAGE_ROOT = Path(__file__).resolve().parents[1] / "src" / "my_package"


class StartupEncodingTest(unittest.TestCase):
    def test_startup_with_redirected_cp1251_output(self):
        script = """
import runpy
import sys
sys.stdout.reconfigure(encoding='cp1251', errors='strict')
sys.stderr.reconfigure(encoding='cp1251', errors='strict')
sys.path.insert(0, sys.argv[1])
runpy.run_path(sys.argv[2], run_name='encoding_verification')
print('STARTUP_OK')
"""
        result = subprocess.run(
            [sys.executable, "-B", "-c", script, str(PACKAGE_ROOT), str(PACKAGE_ROOT / "Карта скважин.py")],
            capture_output=True,
            env={**os.environ, "QT_DEBUG_INFO": "1"},
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode("cp1251", errors="replace"))
        self.assertIn(b"STARTUP_OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
