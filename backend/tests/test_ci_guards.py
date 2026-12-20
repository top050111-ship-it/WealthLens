"""Exercise the actual pytest entry point, including its failure exit status."""
import os
from pathlib import Path
import subprocess
import sys


def test_required_postgresql_setting_and_skip_are_hard_failures(tmp_path):
    tests = Path(__file__).resolve().parent
    env = os.environ | {"WEALTHLENS_REQUIRE_INTEGRATION": "1", "PYTHONPATH": os.pathsep.join([str(tests), str(tests.parent)])}
    env.pop("WEALTHLENS_TEST_DATABASE_URL", None)
    missing = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q"], cwd=tests.parent, env=env, capture_output=True, text=True, timeout=15)
    assert missing.returncode == 4 and "WEALTHLENS_TEST_DATABASE_URL is required" in missing.stderr
    # A standalone synthetic skipped test must also make the same CI hook fail.
    (tmp_path / "conftest.py").write_text((tests / "conftest.py").read_text())
    (tmp_path / "test_skipped.py").write_text("import pytest\ndef test_skip():\n    pytest.skip('synthetic guard check')\n")
    env["WEALTHLENS_TEST_DATABASE_URL"] = "postgresql://127.0.0.1/synthetic_unused"
    skipped = subprocess.run([sys.executable, "-m", "pytest", "-q", str(tmp_path)], cwd=tests.parent, env=env, capture_output=True, text=True, timeout=15)
    assert skipped.returncode == 1 and "Skipped tests are forbidden" in skipped.stdout
