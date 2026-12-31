"""The browser demo: its Python side, and a build that contains everything it needs."""
import json
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "demo"))

import bridge  # noqa: E402

SPEC = (ROOT / "docs" / "requirements.md").read_text(encoding="utf-8")


def test_review_and_limits():
    found = json.loads(bridge.review(SPEC))["findings"]
    assert any(f["rule"] == "C-RANGE-CONFLICT" and f["line"] == 48 for f in found)
    assert "error" in json.loads(bridge.review("  \n")) and "error" in json.loads(bridge.review("а" * 60_001))
    assert json.loads(bridge.review("просто текст"))["findings"] is not None


def test_check_quote_statuses():
    def status(q):
        return json.loads(bridge.check_quote(SPEC, q))["status"]
    assert status("Клиент задаёт месячный лимит сдачи от 500 до 30 000 ₸") == "found"
    assert status("Клиент задаёт месячный лимит сдачи от 500 до 90 000 ₸") == "misquote"
    assert status("Система шифрует данные алгоритмом AES-256") == "missing"
    assert status(" ") == "empty"


def test_build_runs_without_native_or_missing_modules(tmp_path):
    subprocess.run([sys.executable, str(ROOT / "demo" / "build.py")], check=True, capture_output=True)
    site = ROOT / "demo" / "site"
    assert "__SAMPLE__" not in (site / "index.html").read_text(encoding="utf-8")
    zipfile.ZipFile(site / "py.zip").extractall(tmp_path)
    code = ("import sys; sys.modules['dotenv'] = None; import bridge, rapidfuzz.fuzz_py; "
            "assert 'rapidfuzz.fuzz_cpp' not in sys.modules; print(len(bridge.review(open(sys.argv[1], encoding='utf-8').read())))")
    r = subprocess.run([sys.executable, "-c", code, str(ROOT / "docs" / "requirements.md")], cwd=tmp_path,
                       env={**__import__("os").environ, "RAPIDFUZZ_IMPLEMENTATION": "python"}, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
