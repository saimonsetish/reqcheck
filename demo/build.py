"""python demo/build.py  ->  demo/site/, a static page that runs reqcheck in the browser (Pyodide)."""
from __future__ import annotations

import json
import shutil
import sys
import zipfile
from pathlib import Path

import rapidfuzz

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SITE = HERE / "site"
sys.path[:0] = [str(ROOT), str(HERE)]

import bridge  # noqa: E402


def main() -> None:
    shutil.rmtree(SITE, ignore_errors=True)
    SITE.mkdir()
    for name in ("app.js", "worker.js", "style.css"):
        shutil.copy(HERE / name, SITE / name)
    sample = (ROOT / "docs" / "requirements.md").read_text(encoding="utf-8")
    # the sample result is real output, computed here so that the page has something to show before Python loads
    data = json.dumps({"text": sample, **json.loads(bridge.review(sample))}, ensure_ascii=False).replace("<", "\\u003c")
    page = (HERE / "index.html").read_text(encoding="utf-8")
    assert page.count("__SAMPLE__") == 1
    (SITE / "index.html").write_text(page.replace("__SAMPLE__", data), encoding="utf-8")
    with zipfile.ZipFile(SITE / "py.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.write(HERE / "bridge.py", "bridge.py")
        for p in sorted((ROOT / "reqcheck").rglob("*.py")):
            z.write(p, p.relative_to(ROOT).as_posix())
        # rapidfuzz has no WebAssembly build: ship its pure Python modules, they give the same scores
        lib = Path(rapidfuzz.__file__).parent
        for p in sorted(lib.rglob("*.py")):
            if "__pyinstaller" not in p.parts:
                z.write(p, p.relative_to(lib.parent).as_posix())
        licenses = [p for p in lib.parent.glob("rapidfuzz-*.dist-info/**/*") if p.is_file() and p.name.upper().startswith("LICENSE")]
        z.write(licenses[0], "rapidfuzz/LICENSE")  # MIT: the notice has to travel with the code
    print(f"Built {SITE}. To view it: python -m http.server -d demo/site 8000")


if __name__ == "__main__":
    main()
