"""Write view_sample.json: build_view of state_doc.json at its generated_at, thresholds (80, 95), zone UTC.

Run from the repository root: PYTHONPATH=src python3 tests/fixtures/make_view_sample.py
The Plasma widget's QML tests load the result, and test_state_doc checks that it is current.
"""
import json
from datetime import UTC
from pathlib import Path

from tokenoia.timeutil import parse_iso
from tokenoia.view import build_view

HERE = Path(__file__).parent


def main() -> None:
    doc = json.loads((HERE / "state_doc.json").read_text(encoding="utf-8"))
    view = build_view(doc, (80, 95), parse_iso(doc["generated_at"]), UTC)
    (HERE / "view_sample.json").write_text(json.dumps(view, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
