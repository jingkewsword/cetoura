"""The bytecode must survive relocation without masking source changes."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tools.precompile_cuda import compile_dependencies, prepare


class CudaBytecodeTests(unittest.TestCase):
    def test_relocated_runtime_and_same_size_source_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime = root / "stage.partial" / "runtime"
            lib = runtime / "Lib"
            lib.mkdir(parents=True)
            source = lib / "trial_dependency.py"
            source.write_text("value = 1\n", encoding="utf-8")
            other = root / "developer.py"
            other.write_text("invalid python!", encoding="utf-8")
            count, size = compile_dependencies(runtime, [source, other, source])
            self.assertEqual(count, 1)
            self.assertGreater(size, 0)
            self.assertFalse((root / "__pycache__").exists())

            moved = runtime.rename(root / "新目录")
            source = moved / "Lib" / source.name
            cache, = source.parent.glob("__pycache__/trial_dependency.*.pyc")
            original = cache.read_bytes()
            self.assertNotIn(str(root).encode(), original)

            def read():
                script = """
import json, sys
sys.path.insert(0, sys.argv[1])
compiled = []
def observe(event, args):
    if event == 'compile' and str(args[1]).endswith('trial_dependency.py'):
        compiled.append(True)
sys.addaudithook(observe)
import trial_dependency
print(json.dumps([trial_dependency.value, bool(compiled)]))
"""
                result = subprocess.check_output(
                    [sys.executable, "-I", "-B", "-c", script, str(source.parent)])
                return json.loads(result)

            stamp = int(source.stat().st_mtime) + 10
            os.utime(source, (stamp, stamp))
            self.assertEqual(read(), [1, False])
            source.write_text("value = 2\n", encoding="utf-8")
            os.utime(source, (stamp, stamp))
            self.assertEqual(read(), [2, True])
            self.assertEqual(cache.read_bytes(), original)

    def test_rejects_development_interpreter(self):
        with self.assertRaisesRegex(RuntimeError, "staged runtime"):
            prepare(Path("missing") / "runtime")
