"""Prepare a private Eido reconstruction from local files or direct HTTPS media."""

import argparse
import hashlib
import ipaddress
import json
import re
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from entrypoint import IMAGE_EXTS, MIN_IMAGES, VIDEO_EXTS, normalize

MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS
MAX_REMOTE_BYTES = 512 * 1024 * 1024


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch(url: str, destination: Path) -> str:
    source = urlsplit(url)
    host = source.hostname
    if (source.scheme != "https" or host is None or source.username is not None
            or source.port not in (None, 443) or not re.fullmatch(r"[a-z0-9.-]+", host)):
        raise ValueError("Use a direct public HTTPS media URL on port 443")
    addresses = {address[4][0] for address in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}
    if not addresses or not all(ipaddress.ip_address(address).is_global for address in addresses):
        raise ValueError("Media URL must resolve exclusively to public IP addresses")
    pinned = sorted(addresses, key=lambda address: (":" in address, address))[0]
    if ":" in pinned:
        pinned = f"[{pinned}]"
    result = subprocess.run([
        "curl", "--disable", "--noproxy", "*", "--proto", "=https", "--globoff",
        "--connect-timeout", "10", "--max-time", "180", "--max-filesize", str(MAX_REMOTE_BYTES),
        "--resolve", f"{host}:443:{pinned}", "--fail", "--silent", "--show-error",
        "--output", str(destination), "--write-out", "%{http_code} %{content_type}", "--url", url,
    ], capture_output=True, text=True)
    status, _, content_type = result.stdout.partition(" ")
    mime = "image/" if destination.suffix in IMAGE_EXTS else "video/"
    if (result.returncode or status != "200" or not destination.is_file()
            or not 0 < destination.stat().st_size <= MAX_REMOTE_BYTES
            or not (content_type.startswith(mime) or content_type == "application/octet-stream")):
        raise ValueError(f"Expected a direct {mime[:-1]} response from {host} (HTTP {status or 'unknown'})")
    # Preserve the provider/path, while keeping signed queries and fragments out of receipts.
    return urlunsplit((source.scheme, source.netloc, source.path, "", ""))


def prepare(output: Path, files: list[Path], urls: list[str], image_format: str = "jpg") -> int:
    if not (files or urls) or output.exists() or output.is_symlink():
        raise ValueError("Supply media and a new output directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".eido-prep-") as temp:
        work = Path(temp) / "capture"
        work.mkdir(mode=0o700)
        raw = work / "originals"
        raw.mkdir()
        originals = []
        paths = []
        for index, source in enumerate([*map(str, files), *urls], start=1):
            remote = index > len(files)
            source_path = Path(urlsplit(source).path) if remote else Path(source)
            suffix = source_path.suffix.lower()
            if suffix not in MEDIA_EXTS:
                raise ValueError("Use named image or video files or direct URLs ending in a supported extension")
            destination = raw / f"source-{index:04d}{suffix}"
            if remote:
                reference = fetch(source, destination)
            else:
                if not source_path.is_file() or source_path.is_symlink():
                    raise ValueError(f"Original must be a regular local file: {source_path.name}")
                shutil.copyfile(source_path, destination)
                reference = source_path.name
            originals.append({"path": str(destination.relative_to(work)), "source": reference,
                              "origin": "url" if remote else "file", "sha256": digest(destination)})
            paths.append(destination)

        images, _ = normalize(paths, work / "images", image_format=image_format)
        seen = set()
        prepared = []
        used_sources = set()
        for image in images:
            source = re.search(r"source-([0-9]+)", image.name)
            if source is None:
                raise RuntimeError(f"Unmapped image {image.name}")
            source_index = int(source.group(1)) - 1
            used_sources.add(source_index)
            sha256 = digest(image)
            if sha256 in seen:
                image.unlink()
                continue
            seen.add(sha256)
            prepared.append({"path": str(image.relative_to(work)), "sha256": sha256,
                             "original": originals[source_index]["path"]})
        if len(used_sources) != len(paths):
            raise ValueError("One or more originals produced zero decodable images")
        if len(prepared) < MIN_IMAGES:
            raise ValueError(f"Need at least {MIN_IMAGES} distinct prepared images, found {len(prepared)}")
        (work / "capture.json").write_text(json.dumps({
            "schema": "eido.local-capture/1",
            "classification": "online_reference" if urls else "unverified_local_media",
            "metric_registration": None,
            "originals": originals,
            "images": prepared,
        }, indent=2) + "\n")
        work.rename(output)
    return len(prepared)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--url", action="append", default=[], help="Direct HTTPS image or video URL (repeatable)")
    parser.add_argument("--image-format", choices=("jpg", "png"), default="jpg")
    parser.add_argument("files", type=Path, nargs="*", help="Local originals")
    args = parser.parse_args()
    try:
        count = prepare(args.out, args.files, args.url, args.image_format)
    except (OSError, ValueError) as error:
        parser.exit(1, f"[eido] {error}\n")
    print(f"[eido] Prepared {count} distinct images in {args.out}")
