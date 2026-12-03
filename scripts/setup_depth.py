"""Install the verified CPU depth model used by the workbench."""
import argparse
from pathlib import Path
import hashlib
import os
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen


REPO = Path(__file__).resolve().parents[1]
MODEL_ID = "depth-anything-v2-small"
MODEL_URL = (
    "https://huggingface.co/onnx-community/depth-anything-v2-small-ONNX/resolve/"
    "c3b67641fd837b2368757101311e5d21e511441e/onnx/"
)
# The ONNX graph references this exact adjacent weights filename.
ARTIFACTS = (
    (
        "model_quantized.onnx_data",
        "model_quantized.onnx_data",
        38414848,
        "1595c419ac7d75a356c6835890f2e64fd370a38444ddfcb741ca6b6b96e1a42a",
    ),
    (
        "model_quantized.onnx",
        "model.onnx",
        162005,
        "ed7680047cd210143f9f9c4468d049c1f19f8a7a58631d52868831376fe152c9",
    ),
)


def is_verified(path, size, digest):
    if not path.is_file() or path.stat().st_size != size:
        return False
    sha256 = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            sha256.update(chunk)
    return sha256.hexdigest() == digest


def stage_file(destination, expected_size, source):
    with source, destination.open("wb") as output:
        written = 0
        while chunk := source.read(1024 * 1024):
            written += len(chunk)
            if written > expected_size:
                raise ValueError(f"Unexpected file size for {destination.name}")
            output.write(chunk)


def install(target, source_dir=None):
    missing = [
        entry for entry in ARTIFACTS
        if not is_verified(target / entry[1], entry[2], entry[3])
    ]
    if not missing:
        return
    target.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="depth-", dir=target) as temporary:
        staged_dir = Path(temporary)
        for remote_name, local_name, size, digest in missing:
            staged = staged_dir / local_name
            if source_dir is None:
                source = urlopen(MODEL_URL + remote_name, timeout=35)
            else:
                local_source = source_dir / remote_name
                if not local_source.is_file():
                    local_source = source_dir / local_name
                source = local_source.open("rb")
            stage_file(staged, size, source)
            if not is_verified(staged, size, digest):
                raise ValueError(f"Checksum verification failed for {remote_name}")
        for _, local_name, _, _ in missing:
            (staged_dir / local_name).replace(target / local_name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, help="Use model files from this directory instead of downloading.")
    parser.add_argument("--data-dir", type=Path, default=Path(os.getenv("POV_STUDIO_DATA") or REPO / ".studio-data"))
    parser.add_argument("--check", action="store_true", help="Verify the installed files without downloading.")
    args = parser.parse_args()
    target = args.data_dir.resolve() / "models" / MODEL_ID
    try:
        if args.check:
            for _, name, size, digest in ARTIFACTS:
                if not is_verified(target / name, size, digest):
                    raise ValueError(f"Missing or invalid model file: {target / name}")
        else:
            install(target, args.source_dir)
    except (OSError, ValueError) as error:
        print(f"CPU depth model setup failed: {error}", file=sys.stderr)
        return 1
    print(f"CPU depth model is ready: {target / 'model.onnx'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

