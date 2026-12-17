"""Build an optional, offline Windows trial runtime from the dedicated GPU venv."""

import argparse
from importlib import metadata
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.model_storage import check_output, plain

PACKAGES = """
certifi charset-normalizer colorama filelock fsspec huggingface_hub idna Jinja2
MarkupSafe mpmath networkx numpy packaging PyYAML qwen-asr regex requests
safetensors setuptools sympy tokenizers torch tqdm transformers typing_extensions urllib3
""".split()
MODELS = {
    "qwen-fp16": {
        "model.safetensors": "79d6cbd4c98c7bbffe9db2edac07f56cd6637d0d5944b27f6c2b8353840323ea"
    },
    "qwen-17-fp16": {
        "model-00001-of-00002.safetensors": "a4cd1f1a04d90b757dc7f7dd26254e69a013b19e80efe590a83c6a3bde8608d6",
        "model-00002-of-00002.safetensors": "6e0b9d9e09e2e0238e7ef3cc8a484ab387e91b90f1900bedf88bc92d7929ccfc",
    },
}


def copy_packages(target):
    site = Path(sys.prefix) / "Lib" / "site-packages"
    for name in PACKAGES:
        dist = metadata.distribution(name)
        if not dist.files:
            raise RuntimeError(f"Missing package file list for {name}")
        for entry in dist.files:
            path = Path(entry)
            if path.is_absolute() or ".." in path.parts or "__pycache__" in path.parts:
                continue
            if path.name in {"direct_url.json", "RECORD"} or path.suffix in {
                ".pyc", ".pdb", ".lib", ".h", ".hpp", ".cuh", ".pth", ".whl"
            }:
                continue
            if path.parts[:2] in {("torch", "include"), ("torch", "bin"), ("torch", "share")}:
                continue
            dest = target / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(site / path, dest)


def stage(target, models):
    if sys.version_info[:2] != (3, 12) or sys.prefix == sys.base_prefix:
        raise RuntimeError("Run in the dedicated Python 3.12 GPU venv")
    for name, version in {"torch": "2.8.0+cu128", "transformers": "4.57.6", "qwen-asr": "0.0.6"}.items():
        if metadata.version(name) != version:
            raise RuntimeError(f"Expected {name} {version}")
    temp = target.with_name(target.name + ".partial")
    for output in (target, temp):
        check_output(output, [models] if models else [])
        if plain(output):
            raise FileExistsError(output)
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
    copy_packages(runtime / "Lib" / "site-packages")
    for name in ("native_asr.py", "cuda_worker.py"):
        shutil.copyfile(ROOT / "experiments" / name, temp / name)
    # Only prepare the new runtime. A trial linked to an existing runtime skips staging.
    subprocess.run([
        str(runtime / "python.exe"), "-I", "-B", "-X", "utf8",
        str(ROOT / "tools" / "precompile_cuda.py"), str(runtime),
    ], check=True)
    if models is None:
        temp.rename(target)
        return
    for name, shards in MODELS.items():
        directory = temp / name
        directory.mkdir()
        files = ["chat_template.json", "config.json", "generation_config.json", "merges.txt",
                 "preprocessor_config.json", "tokenizer_config.json", "vocab.json"]
        if len(shards) > 1:
            files.append("model.safetensors.index.json")
        for file in [*files, *shards]:
            dest = directory / file
            shutil.copyfile(models / name / file, dest)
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
    parser.add_argument("--no-models", action="store_true", help="Stage the runtime without ASR weights")
    args = parser.parse_args()
    stage(args.target.absolute(), None if args.no_models else args.models.resolve())
