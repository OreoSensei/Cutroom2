# Cutroom 2

**A local video editor for Windows that lets you trace a finished cut back to the source.**

I built Cutroom to make short-form editing easier to review. A cut can look fine in a preview and still have a repeated passage, a mistimed caption or a clipped ending. I wanted to see where each passage came from and check the actual file before sharing it.

Cutroom ranks passages across your footage, lets you build a timeline in your browser and checks the rendered MP4 against the edit plan. You can try the full editing pipeline on a laptop with no account, GPU or personal footage.

![Example of a two-source edit with the cut aligned at video frame 60 and audio sample 96,000](timeline.svg)

[Windows setup](#windows-setup) · [Run the demo](#run-the-demo) · [How it works](#how-it-works) · [Tests](#tests)

## What you can do

- **Find a starting point.** Compare up to eight non-overlapping suggestions per source. Each suggestion shows the signals that contributed most to its score.
- **Keep control of the edit.** Choose one continuous passage, multiple passages from one file or a mix of authorized sources. Arrange up to 32 passages at their original speed. Export in 9:16, 1:1 or 16:9.
- **Correct captions on the source.** Import SRT or VTT, or enable local English transcription. Adjust timing, edit text and preview the result. The renderer maps the cues onto the final timeline.
- **Inspect each version.** Download the MP4, subtitles, edit plan and check report. Revisit a previous edit without overwriting the original footage.
- **Learn from reviewed work.** Match an export to a post and compare outcomes for similar projects. The ranking code separates niche, channel, destination, editing profile and aspect ratio. Scores help compare passages. They do not predict views or earnings.

## Windows setup

1. Install [64-bit Python 3.13](https://www.python.org/downloads/windows/) with the `python` command available in your terminal. Use a current [Windows build of FFmpeg](https://ffmpeg.org/download.html#build-windows) with ffprobe, libx264, AAC and the libass `ass` filter.
2. Choose **Code → Download ZIP** on GitHub and extract the whole folder to a writable location. Alternatively, run `git clone https://github.com/OreoSensei/Cutroom2.git`.
3. Put `ffmpeg.exe` and `ffprobe.exe` on your PATH or in an `Engines` folder next to `start.py`.
4. Run **Setup.cmd** once. It creates a local Python environment, downloads the packages in [requirements.txt](requirements.txt) and checks the media tools. This step needs internet access.
5. Open **Start Cutroom.cmd**. The editor runs at [127.0.0.1:8775](http://127.0.0.1:8775) in your browser. Keep the terminal open and press **Ctrl+C** there to stop the server.

For a terminal-only setup, run these commands in PowerShell from the extracted folder.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe preflight.py
.\.venv\Scripts\python.exe start.py --open
```

If the default port is busy, set `$env:CUTROOM_PORT = "8776"` before starting Cutroom in that terminal. The app binds to the local computer. Keep it off public networks.

## Run the demo

After setup, run this in the project directory. The demo works without a running server.

```powershell
.\.venv\Scripts\python.exe demo.py --output demo.mp4
```

[demo.py](demo.py) generates eight seconds of moving test footage and a 440 Hz tone. It analyzes the source, selects the highest-ranked four-second passage, burns in a caption and runs the export checks. Play the result at a comfortable volume. You should see **Cutroom 2 demo** and hear a steady tone.

The demo uses temporary storage. Omit `--output demo.mp4` to keep no video, or choose a new filename on each run.

### Make your first edit

Select **New project**, choose a source you have permission to use and fill in the project details. For footage without speech, choose **Action** and **Skip speech**. Click **Analyze footage**, choose a suggestion, adjust the cut and click **Render MP4**. Open **Exports** to watch it at 1× with sound. Check the words, timing, framing and ending before marking it reviewed.

## How it works

| Stage | Implementation | Design choice |
| --- | --- | --- |
| Ingest | [app.py](app.py) · [core.py](core.py) | A loopback HTTP server accepts local files. A worker builds review proxies and caches analysis using source hashes. |
| Analyze | [analyze.py](analyze.py) · [rank.py](rank.py) | OpenCV and PySceneDetect sample video at four frames per second. Seven weighted signals cover movement, detail, cuts, voice, sound changes and passage boundaries. |
| Edit | [ui.js](ui.js) · [caption_timing.py](caption_timing.py) · [captions.py](captions.py) | The browser edits a plan. Captions stay attached to source times so the same correction follows a passage through a recut. |
| Render | [timeline_engine.py](timeline_engine.py) · [engine.py](engine.py) | FFmpeg renders the selected source intervals at 30 fps and 48 kHz. Cutroom checks source identity, frame continuity, audio alignment, sampled caption visibility and file integrity. |
| Review | [connect.py](connect.py) · [rank.py](rank.py) | Outcome data is optional. A weight adjustment needs at least 12 eligible observations and must outperform the baseline on four held-out posts. |

**Why two clocks?** In the example above, the first passage ends two seconds into the output. The second starts at frame 60 and audio sample 96,000. Computing both boundaries from the same cut keeps a series of small edits from introducing cumulative timing drift.

The technical checks can catch a repeated frame or a missing overlay. A person still needs to judge the story, permission to use the material, transcription accuracy and the final sound.

## Optional features

**English speech recognition.** Visual analysis and subtitle import work with the base install. For local English transcription, run the following once from the project folder. This downloads the [small.en model](https://huggingface.co/Systran/faster-whisper-small.en) and its runtime. Restart Cutroom afterward.

```powershell
.\.venv\Scripts\python.exe -m pip install faster-whisper==1.2.1
.\.venv\Scripts\python.exe -c "from faster_whisper.utils import download_model; download_model('small.en', output_dir='Engines/models/small.en')"
```

**Analytics and editorial review.** The installation starts with no accounts or monitored channels. Public feeds and read-only YouTube Analytics require separate configuration. Google integration uses your own desktop OAuth client and Windows protected storage. You can use the editor without either connection.

Local analysis also writes an editorial packet to `Exchange/Jobs`. External review is **off by default**. If you explicitly set `CUTROOM_ENABLE_CODEX=1` with a signed-in Codex CLI on PATH, new analyses may automatically send project metadata, review context, transcript excerpts and candidate frames to the service. Check permissions and account usage limits before opting in. A suggestion must be accepted before it changes the edit.

## Tests

Run from the repository root with FFmpeg and ffprobe available. The tests use synthetic fixtures.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -v
.\.venv\Scripts\python.exe start.py --check
.\.venv\Scripts\python.exe demo.py
```

The suite covers audio timing, caption boundaries, source changes, non-repeating cuts, reframing, review defaults and first-run behavior. The startup check briefly serves the interface and API, then exits.

## Files and privacy

- `Vault/` holds local copies of media, projects, analysis, versions and connected account data. Budget disk space for originals and proxies.
- `Exchange/` holds review jobs, responses, references and imported observations. Only place trusted files here.
- `Engines/` and `.venv/` hold optional tools, weights and Python dependencies.

These directories are ignored by Git. Keep them private when sharing a folder manually. The repository includes the application source and tests. It contains no preconfigured accounts, footage, FFmpeg binaries or model weights.

The bundled DejaVu Sans font has its own [license and attribution](FONT-LICENSE.txt).
