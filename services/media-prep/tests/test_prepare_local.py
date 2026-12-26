import json
import socket
import sys
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import prepare_local


def make_stills(root):
    files = []
    for index, color in enumerate(("red", "green", "blue")):
        path = root / f"{index}.png"
        Image.new("RGB", (12, 12), color).save(path)
        files.append(path)
    return files


def test_local_originals_are_pinned_and_distinct(tmp_path):
    files = make_stills(tmp_path)
    output = tmp_path / "capture"
    assert prepare_local.prepare(output, [*files, files[0]], []) == 3
    receipt = json.loads((output / "capture.json").read_text())
    assert receipt["classification"] == "unverified_local_media"
    assert receipt["metric_registration"] is None
    assert len(receipt["originals"]) == 4
    assert len(list((output / "images").glob("*.jpg"))) == 3
    for record in receipt["images"]:
        assert prepare_local.digest(output / record["path"]) == record["sha256"]
        assert (output / record["original"]).is_file()


def test_online_media_is_reference_only(tmp_path, monkeypatch):
    files = make_stills(tmp_path)
    urls = [f"https://example.org/{file.name}" for file in files]

    def transfer(url, destination):
        destination.write_bytes((tmp_path / url.split("/")[-1]).read_bytes())
        return url

    monkeypatch.setattr(prepare_local, "fetch", transfer)
    output = tmp_path / "capture"
    assert prepare_local.prepare(output, [], urls, image_format="png") == 3
    receipt = json.loads((output / "capture.json").read_text())
    assert receipt["classification"] == "online_reference"
    assert [source["source"] for source in receipt["originals"]] == urls
    assert all(record["path"].endswith(".png") for record in receipt["images"])


def test_incomplete_capture_leaves_no_output(tmp_path):
    files = make_stills(tmp_path)
    files[2].write_text("<html>invalid image</html>")
    out = tmp_path / "capture"
    with pytest.raises(ValueError, match="zero decodable images"):
        prepare_local.prepare(out, files, [])
    assert not out.exists()


def test_url_requires_a_public_https_destination(tmp_path, monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: [(0, 0, 0, "", ("127.0.0.1", 443))])
    with pytest.raises(ValueError, match="public IP addresses"):
        prepare_local.fetch("https://example.org/a.jpg", tmp_path / "a.jpg")
    with pytest.raises(ValueError, match="public HTTPS"):
        prepare_local.fetch("http://example.org/a.jpg", tmp_path / "a.jpg")
