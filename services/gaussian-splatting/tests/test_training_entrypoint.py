import importlib.util
from pathlib import Path


spec = importlib.util.spec_from_file_location("eido_gaussian_training", Path(__file__).parents[1] / "entrypoint.py")
training = importlib.util.module_from_spec(spec)
spec.loader.exec_module(training)


def test_selected_model_is_trained_and_exported(tmp_path, monkeypatch):
    project = tmp_path / "capture"
    model = project / "sparse/4"
    model.mkdir(parents=True)
    (project / "images").mkdir()
    (project / "sparse/selected-model.txt").write_text("4\n")
    for kind in ("cameras", "images", "points3D"):
        (model / f"{kind}.bin").write_bytes(b"fixture")
    output = project / "splat"
    monkeypatch.setenv("INPUT_DIR", str(project))
    monkeypatch.setenv("OUTPUT_DIR", str(output))
    monkeypatch.setenv("ITERATIONS", "9")
    calls = []

    def run(args, *, check):
        assert check
        calls.append(args[:2])
        run_dir = Path(args[args.index("--output-dir") + 1])
        if args[0] == "ns-train":
            assert args[args.index("--colmap-path") + 1] == "sparse/4"
            assert args[args.index("--data") + 1] == str(project)
            assert args[args.index("--max-num-iterations") + 1] == "9"
            (run_dir / "config.yml").write_text("fixture")
            (run_dir / "dataparser_transforms.json").write_text('{"scale": 2}')
        else:
            assert args[args.index("--ply-color-mode") + 1] == "sh_coeffs"
            (run_dir / args[args.index("--output-filename") + 1]).write_bytes(b"ply\nfixture")

    monkeypatch.setattr(training.subprocess, "run", run)
    training.main()
    assert calls == [["ns-train", "splatfacto"], ["ns-export", "gaussian-splat"]]
    assert (output / "point_cloud.ply").read_bytes() == b"ply\nfixture"
    assert (output / "dataparser_transforms.json").read_text() == '{"scale": 2}'
