"""Build an optional, offline Windows trial runtime from the dedicated GPU venv."""

import argparse
from importlib import metadata
import hashlib
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = """
certifi charset-normalizer colorama filelock fsspec huggingface_hub idna Jinja2
MarkupSafe mpmath networkx numpy packaging PyYAML qwen-asr regex requests
safetensors setuptools sympy tokenizers torch tqdm transformers typing_extensions urllib3
""".split()
ROCM_TORCH = "2.15.0+rocm10.2.0"
ROCM_PACKAGES = {
    "rocm": "10.2.0", "rocm-bootstrap": "0.3.0",
    "rocm-sdk-core": "10.2.0", "rocm-sdk-libraries": "10.2.0",
    "rocm-sdk-device-gfx1201": "10.2.0",
    "amd-torch-device-gfx1201": ROCM_TORCH,
    "amd-torch-device-gfx12-0": ROCM_TORCH,
}
MODELS = {
    "qwen-fp16": {
        "model.safetensors": "79d6cbd4c98c7bbffe9db2edac07f56cd6637d0d5944b27f6c2b8353840323ea"
    },
    "qwen-17-fp16": {
        "model-00001-of-00002.safetensors": "a4cd1f1a04d90b757dc7f7dd26254e69a013b19e80efe590a83c6a3bde8608d6",
        "model-00002-of-00002.safetensors": "6e0b9d9e09e2e0238e7ef3cc8a484ab387e91b90f1900bedf88bc92d7929ccfc",
    },
}


def model_files(name):
    files = ["chat_template.json", "config.json", "generation_config.json", "merges.txt",
             "preprocessor_config.json", "tokenizer_config.json", "vocab.json"]
    if len(MODELS[name]) > 1:
        files.append("model.safetensors.index.json")
    return [*files, *MODELS[name]]


def stage_file(source, dest, link_assets):
    # Link only immutable binary payloads. Keep scripts and configuration independent.
    if link_assets and source.suffix.lower() in {
        ".safetensors", ".dll", ".pyd", ".exe", ".lib", ".co", ".hsaco", ".bc", ".kpack", ".zip"
    } and source.stat().st_size >= 256 * 1024 and not source.is_symlink():
        try:
            dest.hardlink_to(source)
            return
        except FileExistsError:
            raise
        except OSError:
            pass  # Cross-volume or unsupported filesystem.
    with source.open("rb") as src, dest.open("xb") as dst:
        shutil.copyfileobj(src, dst)


def copy_packages(target, rocm=False, link_assets=False):
    site = Path(sys.prefix) / "Lib" / "site-packages"
    staged = set()
    for name in PACKAGES + (list(ROCM_PACKAGES) if rocm else []):
        dist = metadata.distribution(name)
        if not dist.files:
            raise RuntimeError(f"Missing package file list for {name}")
        for entry in dist.files:
            path = Path(entry)
            if path.is_absolute() or ".." in path.parts or "__pycache__" in path.parts:
                continue
            if path.name in {"direct_url.json", "RECORD"} or path.suffix in {".pyc", ".pdb", ".whl"}:
                continue
            if name not in ROCM_PACKAGES and path.suffix in {".lib", ".h", ".hpp", ".cuh", ".pth"}:
                continue
            if not rocm and path.parts[:2] in {("torch", "include"), ("torch", "bin"), ("torch", "share")}:
                continue
            # ROCm library and device wheels can list the same installed file.
            if path in staged:
                continue
            dest = target / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            stage_file(site / path, dest, link_assets)
            staged.add(path)
    if rocm:
        for file in ("torch/.kpack/torch_gfx1201.kpack",
                     "torch/lib/aotriton.images/amd-gfx120x/flash/attn_fwd.zip"):
            if not (target / file).is_file():
                raise FileNotFoundError(file)


def stage(target, models, rocm=False, link_assets=False):
    if sys.version_info[:2] != (3, 12) or sys.prefix == sys.base_prefix:
        raise RuntimeError("Run in the dedicated Python 3.12 GPU venv")
    versions = {"torch": "2.8.0+cu128", "transformers": "4.57.6", "qwen-asr": "0.0.6"}
    if rocm:
        versions.update(ROCM_PACKAGES, torch=ROCM_TORCH)
    for name, version in versions.items():
        if metadata.version(name) != version:
            raise RuntimeError(f"Expected {name} {version}")
    if target.exists():
        raise FileExistsError(target)
    temp = target.with_name(target.name + ".partial")
    temp.mkdir(parents=True)
    base = Path(sys.base_prefix)
    runtime = temp / "runtime"
    runtime.mkdir()
    for name in ("python.exe", "python3.dll", "python312.dll", "vcruntime140.dll",
                 "vcruntime140_1.dll", "LICENSE.txt"):
        shutil.copyfile(base / name, runtime / name)
    for name in ("DLLs", "Lib"):
        shutil.copytree(base / name, runtime / name, ignore=shutil.ignore_patterns(
            "__pycache__", "site-packages", "*.pyc", "*.pdb", "test", "tests", "ensurepip"
        ))
    copy_packages(runtime / "Lib" / "site-packages", rocm, link_assets)
    for name in ("native_asr.py", "cuda_worker.py"):
        shutil.copyfile(ROOT / "experiments" / name, temp / name)
    if models is None:
        temp.rename(target)
        return
    for name, shards in MODELS.items():
        directory = temp / name
        directory.mkdir()
        for file in model_files(name):
            dest = directory / file
            stage_file(models / name / file, dest, link_assets)
            if file in shards:
                with dest.open("rb") as src:
                    if hashlib.file_digest(src, "sha256").hexdigest() != shards[file]:
                        raise RuntimeError(f"Weight checksum mismatch: {file}")
        print("verified", name, flush=True)
    temp.rename(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("--models", type=Path, default=ROOT / "models")
    parser.add_argument("--rocm", action="store_true")
    parser.add_argument("--link-assets", action="store_true")
    parser.add_argument("--no-models", action="store_true", help="Stage runtime without weights")
    args = parser.parse_args()
    stage(args.target.resolve(), None if args.no_models else args.models.resolve(),
          args.rocm, args.link_assets)
