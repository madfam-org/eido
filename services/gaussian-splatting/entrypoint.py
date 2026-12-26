"""Train Splatfacto from Eido's COLMAP model and export a Gaussian PLY."""

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path


def main() -> None:
    project = Path(os.environ["INPUT_DIR"]).resolve()
    output = Path(os.environ["OUTPUT_DIR"]).resolve()
    iterations = int(os.environ.get("ITERATIONS", "30000"))
    if iterations < 1:
        raise ValueError("ITERATIONS must be positive")

    selection = project / "sparse/selected-model.txt"
    component = selection.read_text().strip() if selection.is_file() else "0"
    if not re.fullmatch(r"[0-9]+", component):
        raise ValueError("Invalid COLMAP model selection")
    model = Path("sparse") / component
    if not (project / "images").is_dir() or not all(
        (project / model / f"{name}.bin").is_file() for name in ("cameras", "images", "points3D")
    ):
        raise ValueError("3DGS requires the prepared images and a complete COLMAP model")

    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="splatfacto-", dir=output) as directory:
        run = Path(directory)
        subprocess.run([
            "ns-train", "splatfacto", "--output-dir", str(run),
            "--max-num-iterations", str(iterations), "--vis", "tensorboard",
            "--steps-per-eval-batch", "0", "--steps-per-eval-image", "0",
            "--steps-per-eval-all-images", "0",
            "colmap", "--data", str(project), "--colmap-path", str(model),
            "--downscale-factor", "1", "--eval-mode", "all",
        ], check=True)
        configs = list(run.rglob("config.yml"))
        if len(configs) != 1:
            raise RuntimeError("Expected exactly one Splatfacto training config")
        transform = configs[0].with_name("dataparser_transforms.json")
        if not transform.is_file():
            raise RuntimeError("Splatfacto did not record the COLMAP-to-splat transform")
        subprocess.run([
            "ns-export", "gaussian-splat", "--load-config", str(configs[0]),
            "--output-dir", str(run), "--output-filename", "point_cloud.ply",
            "--ply-color-mode", "sh_coeffs",
        ], check=True)
        ply = run / "point_cloud.ply"
        with ply.open("rb") as stream:
            if stream.readline().strip() != b"ply":
                raise ValueError("Splatfacto did not export a PLY")
        shutil.copyfile(transform, output / "dataparser_transforms.json")
        ply.replace(output / ply.name)
    print(f"[3DGS] Exported {output / 'point_cloud.ply'} and the dataparser transform")


if __name__ == "__main__":
    main()
