"""Fast source and per-component development commands. Never writes to a trial install."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
GUI = ROOT / "experiments/gpui-overlay"
STAGE = ROOT / ".tmp-run/dev"
BINS = {"settings": "cetoura-settings", "overlay": "cetoura-gpui-overlay"}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fingerprint(side):
    files = [GUI / n for n in ("Cargo.toml", "Cargo.lock", "build.rs", "cetoura.rc", "settings.rc")]
    files += [ROOT / "assets/icon.ico", ROOT / "assets/settings/whale.ico"]
    if side == "settings":
        files.extend((GUI / "src/bin/settings").rglob("*.rs"))
        files.extend((ROOT / "assets/settings").glob("whale-*.png"))
    else:
        files.extend((GUI / "src").glob("*.rs"))
    return {str(p.relative_to(ROOT)): digest(p) for p in sorted(files)}


def build(side):
    name = BINS[side]
    before = fingerprint(side)
    command = ["cargo", "build", "--locked", "--bin", name, "--message-format=json-render-diagnostics"]
    result = subprocess.run(command, cwd=GUI, stdout=subprocess.PIPE, check=True)
    exe = None
    for line in result.stdout.splitlines():
        event = json.loads(line)
        if event["reason"] == "compiler-artifact" and event.get("executable"):
            if event["target"]["name"] == name:
                exe = Path(event["executable"])
                print(name, "fresh" if event["fresh"] else "rebuilt", flush=True)
    if not exe or before != fingerprint(side):
        raise SystemExit("Missing artifact or inputs changed during build")
    STAGE.mkdir(parents=True, exist_ok=True)
    dest = STAGE / exe.name
    stamp = STAGE / (side + ".json")
    if not dest.exists() or digest(dest) != digest(exe):
        shutil.copyfile(exe, dest)
    stamp.write_text(json.dumps([before, digest(exe)]), encoding="utf8")
    return dest


def check(side):
    dest = STAGE / (BINS[side] + ".exe")
    stamp = STAGE / (side + ".json")
    if not (dest.is_file() and stamp.is_file() and
            json.loads(stamp.read_text(encoding="utf8")) == [fingerprint(side), digest(dest)]):
        raise SystemExit(f"Missing/stale {side}. Run: python tools/dev.py {side}")
    return dest


def build_native():
    project = GUI / "native"
    subprocess.run(["cargo", "build", "--locked", "--release"], cwd=project, check=True)
    meta = subprocess.check_output(["cargo", "metadata", "--locked", "--no-deps", "--format-version", "1"], cwd=project)
    return Path(json.loads(meta)["target_directory"]) / "release"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["python", "native", *BINS, "full"])
    parser.add_argument("args", nargs=argparse.REMAINDER)
    ns = parser.parse_args()
    if ns.mode == "native":
        print(build_native())
        return 0
    if ns.mode in BINS:
        if ns.args:
            parser.error("single-bin builds take no arguments")
        print(build(ns.mode))
        return 0
    if ns.mode == "full":
        if any(x.lower().startswith(("-setting", "-overlay", "-buildpython")) for x in ns.args):
            parser.error("component paths are selected by the build")
        for side in BINS:
            build(side)
        return subprocess.call(["pwsh", "-NoProfile", "-File", "build.ps1", "-BuildPython",
                                sys.executable, "-SettingsExe", str(check("settings")),
                                "-OverlayExe", str(check("overlay")), *ns.args], cwd=ROOT)
    if not any(a in ns.args for a in ("--help", "-h", "--check", "--wav", "--list-devices")):
        for side in BINS:
            check(side)
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    # Keep development files and both UI executables outside the source root.
    STAGE.mkdir(parents=True, exist_ok=True)
    os.environ["APPDATA"] = str(STAGE / "roaming")
    from app import native, paths
    if not any(a in ns.args for a in ("--help", "-h", "--check", "--wav", "--list-devices")):
        native.lib = native.load(build_native())
        if not native.lib:
            raise SystemExit("Native component missing or incompatible")
    paths.base_dir = lambda: STAGE
    from app import main as host
    return host.main(ns.args)


if __name__ == "__main__":
    raise SystemExit(main())
