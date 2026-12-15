"""Cache only the Python sources imported by the staged CUDA backend."""

import argparse
from pathlib import Path
import py_compile
import sys


def compile_dependencies(runtime, sources):
    lib = (runtime / "Lib").resolve()
    count = size = 0
    for source in sorted(set(sources)):
        if source.suffix != ".py" or not source.is_file():
            continue
        path = source.resolve()
        if not path.is_relative_to(lib):
            continue
        # Archive extraction can change timestamps. Validate against source contents
        # and keep the build machine's directory out of code objects.
        output = py_compile.compile(
            str(path), dfile=str(path.relative_to(lib.parent)), doraise=True,
            invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH,
        )
        size += Path(output).stat().st_size
        count += 1
    return count, size


def prepare(runtime):
    runtime = runtime.resolve()
    if (sys.version_info[:2] != (3, 12) or not sys.flags.isolated
            or not sys.dont_write_bytecode or sys.pycache_prefix is not None
            or Path(sys.executable).resolve() != runtime / "python.exe"
            or Path(sys.prefix).resolve() != runtime or runtime.name != "runtime"):
        raise RuntimeError("Use the staged runtime/python.exe -I -B, not the build environment")

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "experiments"))
    import native_asr

    native_asr._backend()
    # Snapshot before compilation imports more modules. No weights or CUDA device needed.
    sources = [Path(name) for module in tuple(sys.modules.values())
               if isinstance(name := getattr(module, "__file__", None), str)]
    count, size = compile_dependencies(runtime, sources)
    if not count:
        raise RuntimeError("No runtime dependencies found")
    print(f"Precompiled {count} Python dependencies ({size / 2**20:.1f} MiB)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path)
    prepare(parser.parse_args().runtime)
