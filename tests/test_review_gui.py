"""Écran de relecture, sans affichage : ouvrir une session, étiqueter, enregistrer."""
import json
import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pyqtgraph")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import collector  # noqa: E402

PROTO = {"steps": [{"label": "sync", "kind": "sync", "duration_s": 1, "instruction": ""},
                   {"label": "marcher", "duration_s": 2, "instruction": ""}]}


def test_review_page_edit_save_and_leave(tmp_path):
    from PySide6.QtWidgets import QApplication

    from gui.review import ReviewPage
    app = QApplication.instance() or QApplication([])
    proto = tmp_path / "p.json"
    proto.write_text(json.dumps(PROTO))
    collector.main(["--simulate", "all", "--duration", "4", "--out-dir", str(tmp_path), "--protocol", str(proto),
                    "--subject-id", "P01", "--consent-ok", "--status-every", "100"])
    session = next(tmp_path.glob("session_*"))

    page = ReviewPage()
    assert page.open_session(session)
    assert [s["label"] for s in page.doc.segments] == ["sync", "marcher"]
    page.seek(2.0)
    page.split()
    page.seek(1.2)
    page.set_in()
    page.seek(1.8)
    page._select_class("assis")
    page.set_out()
    app.processEvents()
    assert page.doc.dirty and "assis" in [s["label"] for s in page.doc.segments]
    assert page.save() and not page.doc.dirty
    assert json.loads((session / "annotations.json").read_text())["replace_markers"] is True
    page.undo()
    assert page.doc.dirty
    page.data.close()
