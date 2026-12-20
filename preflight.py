"""Check the local toolchain without starting the server or opening user data."""
import importlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent


def main():
    os.environ["PATH"] = str(ROOT / "Engines") + os.pathsep + os.environ["PATH"]
    errors = []
    for name in ("numpy", "cv2", "scenedetect"):
        try:
            lib = importlib.import_module(name)
            print(name, lib.__version__)
        except (ImportError, OSError) as exc:
            errors.append(f"Cannot import {name}. Run Setup.cmd. {exc}")

    for name in ("DejaVuSans.ttf", "captions.ass", "answer.schema.json"):
        if not (ROOT / name).is_file():
            errors.append(f"Missing {name}. Extract the whole repository.")

    def probe(program, flag):
        result = subprocess.run(
            [program, "-hide_banner", flag], stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, errors="replace", timeout=15, check=True,
        )
        return result.stdout

    for program in ("ffmpeg", "ffprobe"):
        if not shutil.which(program):
            errors.append(f"Put {program}.exe on PATH or inside Engines.")
            continue
        try:
            print(probe(program, "-version").splitlines()[0])
            if program == "ffmpeg":
                for flag, names in (("-encoders", ("libx264", "aac")), ("-filters", ("ass",))):
                    listing = probe(program, flag)
                    for name in names:
                        if not re.search(r"(?m)^\s*\S+\s+" + name + r"\s", listing):
                            errors.append(f"FFmpeg lacks {name} in {flag}. Install a full build.")
        except (OSError, IndexError, subprocess.SubprocessError) as exc:
            errors.append(f"Could not run {program}. {exc}")

    for error in errors:
        print(error, file=sys.stderr)
    if errors:
        return 1
    print("Ready for local editing.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
