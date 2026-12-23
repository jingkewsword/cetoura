# Two onedir entry points share DLLs, with separate imports and console modes.
from pathlib import Path
import sys
from PyInstaller.utils.hooks import collect_all, copy_metadata

root = Path(SPECPATH).parent
name = sys.argv[1]
icon = str(root / "assets/icon.ico")
datas = [(str(root / f), ".") for f in ("LICENSE", "THIRD_PARTY.md")] + copy_metadata("pystray")
binaries = []
hidden = ["pystray._win32", "pyperclip"]
for package in ("sherpa_onnx", "sounddevice", "pystray", "pypinyin"):
    data, libs, imports = collect_all(package)
    datas.extend(data)
    binaries.extend(libs)
    hidden.extend(imports)
gui = Analysis([str(root / "launcher.py")], pathex=[str(root)], binaries=binaries, datas=datas,
               hiddenimports=hidden, excludes=["tkinter"])
desktop = EXE(PYZ(gui.pure), gui.scripts, [], exclude_binaries=True, name=name,
              console=False, icon=icon)

entry = Path(workpath) / "console_entry.py"
source = (root / "app/control.py").read_text(encoding="utf8")
marker = "HOST = None  # build.ps1 substitutes the sibling executable name"
assert source.count(marker) == 1
entry.write_text(source.replace(marker, f"HOST = {name + '.exe'!r}"), encoding="utf8")
cli = Analysis([str(entry)], excludes=["tkinter"])
console = EXE(PYZ(cli.pure), cli.scripts, [], exclude_binaries=True, name="cetoura-cli-fallback",
              console=True, icon=icon)
COLLECT(desktop, console, gui.binaries, gui.datas, cli.binaries, cli.datas, name=name)
