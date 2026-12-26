import importlib.util
import sqlite3
import struct
from pathlib import Path

import pytest


@pytest.fixture
def sfm(tmp_path, monkeypatch):
    monkeypatch.setenv("INPUT_DIR", str(tmp_path / "images"))
    monkeypatch.setenv("OUTPUT_DIR", str(tmp_path))
    spec = importlib.util.spec_from_file_location("eido_sfm", Path(__file__).parents[1] / "entrypoint.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_model_choice_requires_complete_component(tmp_path, sfm):
    for component, registered in (("0", 4), ("1", 7), ("2", 9), ("3", 2), ("aligned", 12)):
        model = tmp_path / component
        model.mkdir()
        for kind in ("images", "cameras", "points3D"):
            if (component, kind) != ("2", "points3D"):
                (model / f"{kind}.bin").write_bytes(struct.pack("<Q", registered) + b"fixture")
    assert sfm.sparse_model() == (tmp_path / "1", 7)


def test_feature_views_must_be_readable_before_matching(tmp_path, sfm):
    path = tmp_path / "colmap.db"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE keypoints (rows integer)")
        connection.executemany("INSERT INTO keypoints VALUES (?)", [(0,), (60,), (120,)])
    with pytest.raises(SystemExit, match="Only 2 views have features"):
        sfm._require_feature_views(path)
