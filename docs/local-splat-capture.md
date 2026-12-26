# Reconstruct a splat from photos or video

Use Eido's local pipeline for independent photo sets, continuous video clips and direct HTTPS media files. Run each acquisition in its own directory. The same path prepares all three sources and fits a visual Gaussian scene. Keep the original files and the registration artifacts with the capture.

## Prepare the images

Run from the Eido repository. Prepare needs Python 3.11 or later with `pillow` and `pillow-heif`. Install FFmpeg for video. Set `FFMPEG` to the executable path if it is outside `PATH`.

```sh
python -m pip install 'pillow>=10.3.0' pillow-heif

python services/media-prep/prepare_local.py --out /private/captures/physical-a /path/to/stills/*.HEIC

python services/media-prep/prepare_local.py --out /private/captures/physical-b /path/to/orbit.mov

python services/media-prep/prepare_local.py --out /private/captures/online \
  --url 'https://media.example.org/camera-orbit.mp4'
```

Repeat `--url` for a set of direct images. Use files the provider offers for download or direct media URLs. For a web gallery or edited review, select one continuous segment or a set of overlapping views of the same object and pose. The importer expects an HTTPS response containing media, with no redirect or authentication. Bring exported files as local inputs when direct URLs are unavailable. `capture.json` ties normalized images to original file hashes and origins. An online reference starts without metric registration or a claim about physical unit identity. Only review and separate calibration evidence can establish physical provenance.

Prepare requires at least three distinct decoded images. An orbit with good overlap from multiple elevations gives COLMAP more usable viewpoints. For long clips use `FRAME_INTERVAL_S` and `MAX_FRAMES` to control sampling. The default is one frame every half second and at most 600 frames per clip. For an object scan keep the object still, walk the camera and avoid edited transitions, digital zoom and changes in focus. Repeated or unconnected views can cause reconstruction to stop.

## Solve camera poses, train and compress

Build the stages locally. Splatfacto uses the pinned Nerfstudio image and requires a compatible NVIDIA CUDA workstation with the NVIDIA container runtime. Preparation, CPU COLMAP and compression can run on a separate CPU host. Copy the protected capture directory between hosts when necessary.

```sh
docker build -t eido/colmap-sfm:local services/colmap-sfm
docker build -t eido/gaussian-splatting:local services/gaussian-splatting
docker build -f services/spz-compress/Dockerfile -t eido/spz-compress:local .

capture=/private/captures/physical-a
capture_user="$(id -u):$(id -g)"
docker run --rm --network none --user "$capture_user" -e HOME=/tmp \
  -e SFM_MATCHER=exhaustive -v "$capture:/work" eido/colmap-sfm:local
docker run --rm --network none --gpus all --user "$capture_user" -e HOME=/tmp \
  -v "$capture:/work" eido/gaussian-splatting:local
docker run --rm --network none --user "$capture_user" \
  -v "$capture:/work" eido/spz-compress:local
```

Use `SFM_MATCHER=sequential` for one ordered video. The default assumes one camera. Use `SFM_SINGLE_CAMERA=0` when inputs have different dimensions or intrinsics. For a rerun with different solver settings use a fresh prepared work directory. Check the registered-image count and visually inspect coverage before using the splat.

For a CPU host without Docker, install `pycolmap==3.12.5` where a wheel is available and solve the same local inputs. Use `--image-format png` at prepare time for wheel builds without JPEG decoding, including the tested Intel macOS wheel. The native fallback keeps the capture frame. Use the COLMAP CLI stage for optional GPS alignment.

```sh
python -m pip install pycolmap==3.12.5
INPUT_DIR="$capture/images" OUTPUT_DIR="$capture/sparse" SFM_MATCHER=exhaustive \
  python services/colmap-sfm/entrypoint.py
```

Splatfacto exports `splat/point_cloud.ply` and `splat/dataparser_transforms.json`. The compression stage writes `splat/output.spz` and its point-count record. The transform tracks training's normalization relative to the COLMAP model. For dimensional decisions, register a separately calibrated dense cloud or fused depth to the CAD frame and record the relationship between frames. The [metric QA workflow](metric-qa.md) takes the splat hash as visual evidence alongside the measurements.

For a two-input CUDA smoke check, prepare a multi-view still fixture and a separate MP4 of a rigid scene. Run a CUDA tensor check in the trainer runtime, then retain the registered-image count, runtime versions, training logs, PLY and SPZ hashes, and compression receipt for each route. Check that the SPZ encodes the PLY's Gaussian count and sampled positions. The December 8 CPU check registered 11 of 11 views for the reference still set and for the controlled MP4 assembled from those viewpoints. CUDA results are pending.

This workflow writes local artifacts and does not dispatch jobs or publish artifacts. The hosted upload, job execution and gallery have separate operating constraints. [Splatfacto](https://docs.nerf.studio/nerfology/methods/splat.html) · [COLMAP](https://colmap.github.io/tutorial.html)
