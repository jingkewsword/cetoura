"""Create one independent ZIP from a fresh trial build or a shared models directory."""
import argparse
import hashlib
from pathlib import Path
import zipfile

from stage_cuda import MODELS, model_files

CPU = (
    "model.int8.onnx", "tokens.txt", "silero_vad.onnx",
    "x-asr/encoder.int8.onnx", "x-asr/decoder.onnx", "x-asr/joiner.int8.onnx", "x-asr/tokens.txt",
    "qwen3-asr/conv_frontend.onnx", "qwen3-asr/encoder.int8.onnx", "qwen3-asr/decoder.int8.onnx",
    "qwen3-asr/tokenizer/vocab.json", "qwen3-asr/tokenizer/merges.txt", "qwen3-asr/tokenizer/tokenizer_config.json",
)


def core_files(root):
    # Take only the build output, never personal files left next to it after a trial.
    files = [root.name + ".exe", "cetoura-settings.exe", "cetoura-gpui-overlay.exe",
             "defaults.json", "使用说明.txt", "先读我.txt", "models.md", "9070XT-自检.cmd",
             "rocm/cuda_worker.py", "rocm/native_asr.py", "rocm/probe.wav"]
    internal = root / "_internal"
    if not (internal / "base_library.zip").is_file():
        raise ValueError("Missing PyInstaller runtime")
    for path in internal.rglob("*"):
        if path.is_symlink() or path.is_junction():
            raise ValueError(path)
        if not path.is_file():
            continue
        if (path.suffix.lower() in {".wav", ".onnx", ".safetensors", ".pt", ".pth", ".gguf", ".log"}
                or path.name.lower() in {"dict.txt", "config.json", "direct_url.json", "manifest.jsonl"}
                or path.name.lower().startswith(".env")):
            raise ValueError(path)
        files.append(path.relative_to(root).as_posix())
    return files


def entries(root, part):
    if part == "core":
        files = core_files(root)
    elif part == "cpu":
        files = CPU
    else:
        files = [f"{part}/{name}" for name in model_files(part)]
    for file in files:
        path = root / file
        if not path.is_file() or not path.resolve().is_relative_to(root):
            raise ValueError(f"Missing or external file: {file}")
        expected = MODELS.get(part, {}).get(path.name)
        if expected:
            with path.open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != expected:
                    raise ValueError(f"Incorrect weight checksum: {file}")
        yield path, file if part == "core" else "models/" + file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("part", choices=["core", "cpu", *MODELS])
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--check", action="store_true", help="Validate inputs without creating an archive")
    args = parser.parse_args()
    files = list(entries(args.source.resolve(), args.part))
    print(args.part, len(files), "files,", sum(path.stat().st_size for path, _ in files), "bytes")
    if args.check:
        return
    if args.output.exists():
        raise FileExistsError(args.output)
    temp = args.output.with_suffix(".zip.partial")
    with zipfile.ZipFile(temp, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        for path, name in files:
            archive.write(path, name)
    with zipfile.ZipFile(temp) as archive:
        if archive.testzip() is not None:
            raise ValueError("ZIP integrity check failed")
    temp.rename(args.output)


if __name__ == "__main__":
    main()
