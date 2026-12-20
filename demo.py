"""Run a complete offline render in a fresh temporary Cutroom workspace."""

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile


def demo(output):
    # Cutroom resolves its storage directory when core is imported.
    import core
    import engine

    project = core.new(dict(name="Cutroom demo", domain="Test patterns", channel="Local",
                            platform="Demo", profile="Visual", mode="visual", target=4,
                            structure="continuous", ratio="9:16"))
    root = core.project(project["id"])
    sid = core.uid()
    folder = root / "sources" / sid
    folder.mkdir(parents=True)
    print("Generating a moving test pattern and a 440 Hz tone...")
    engine.run(engine.ffmpeg() + [
        "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=8",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=8",
        "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac",
        "-f", "mp4", folder / "original",
    ])
    project["sources"].append({"id": sid, "name": "pattern.mp4"})
    core.update(project)
    core.analyze(project)

    print(f"Ranked {len(project['drafts'])} candidates. Rendering the top selection...")
    clip = project["plan"]["segments"][0]
    cue = dict(start=clip["start"] + 0.4, end=clip["end"] - 0.4, text="Cutroom 2 demo")
    project["plan"].update(style="plain", font="dejavu", tracks={sid: json.dumps([cue])})
    core.render(project)

    version = core.fetch(project["id"])["versions"][0]
    result = root / "versions" / version["id"]
    report = core.read(result / "checks.json")
    movie = result / "cut.mp4"
    if not report["passed"] or not version["passed"]:
        raise RuntimeError(f"Technical review failed: {version['checks']}")
    if version["cues"] != 1 or engine.digest(movie) != version["hash"]:
        raise RuntimeError("Missing caption or unexpected file hash.")
    print(f"PASS: {len(report['checks'])} technical checks, {version['duration']} s, 1 caption.")
    if output:
        with movie.open("rb") as src, output.open("xb") as dest:
            shutil.copyfileobj(src, dest)
        print(f"Saved {output}. Play it with sound for a manual review.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Keep the video at a new .mp4 path")
    args = parser.parse_args()
    if args.output and (args.output.suffix.lower() != ".mp4" or args.output.exists()):
        parser.error("Choose a new .mp4 path.")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    with tempfile.TemporaryDirectory(prefix="cutroom-demo-") as temp:
        os.environ["CUTROOM_DATA"] = temp
        os.environ["CUTROOM_ENABLE_CODEX"] = "0"
        demo(args.output)
