# ClipForge

ClipForge turns a local video or an authorized YouTube import into vertical MP4 clips on Windows. The dashboard runs on localhost, and Faster-Whisper processes audio on the CPU. The browser UI uses plain HTML, CSS and JavaScript. There are no paid APIs or hosted services.

## Start

1. Keep this checkout at **E:\AI-Clipping\clipforge**. Keep the existing yt-dlp checkout beside it at **E:\AI-Clipping\yt-dlp**. Python 3.11, FFmpeg and FFprobe are required. Node on PATH is used by the YouTube JavaScript runtime. npm is unnecessary for the dashboard.
2. If the virtual environment and dependencies are already installed, double-click **start.bat**. Otherwise, from the project folder run the following in PowerShell after approving the dependency installation.

   ```powershell
   $env:TEMP = 'E:\AI-Clipping\clipforge\data\temp'
   $env:TMP = $env:TEMP
   $env:PIP_CACHE_DIR = 'E:\Cache\pip'
   $env:npm_config_cache = 'E:\Cache\npm'
   $env:HF_HOME = 'E:\AI-Models\HuggingFace'
   New-Item -ItemType Directory -Force $env:TEMP, $env:PIP_CACHE_DIR, $env:npm_config_cache, $env:HF_HOME | Out-Null
   & E:\Software\Python311\python.exe -m venv .venv
   & .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   .\start.bat
   ```

3. Open **http://127.0.0.1:8765** in Edge, Chrome or Firefox. Keep the launcher window open. Press Ctrl+C to stop it.
4. Add a local video, or paste a YouTube video URL and confirm authorization. Choose the settings, then select **Generate clips**. The first speech job downloads the selected model to the Hugging Face cache. Cached models can be reused offline. Choose **Audio energy** for fully offline processing before the first model download.

## Use the studio

| Setting | Behavior |
|---|---|
| Automatic | Combines timed words, opening cues, vocabulary and audio energy. Uses audio energy alone if no words are detected. |
| Transcript | Prioritizes speech density, sentence openings and keywords. Uses audio energy when the source has no usable transcript. |
| Audio energy | Skips Whisper. Ranks windows by relative loudness and changes in energy. Useful for gaming, music, and quiet or non-speech material. |
| Clip length and max clips | Set the target length from 5 to 120 seconds and the maximum count from 1 to 12. Short sources and overlap limits can reduce the count. A short source itself can become one clip. |
| Tiny / Base | Both run with CTranslate2 INT8 on CPU. Tiny is the default. Try Base for harder speech if you can wait longer. |
| Framing | Crops around sampled faces when enabled and uses a center crop when it finds none. Motion, face size and continuity guide the crop. |
| Subtitles | Word timings drive the animated highlight. Choose font, normal and active-word colors, and top, middle or bottom placement. Captions are burned into the export when timed speech is available. |
| Resolution | 480p, 720p (default), or 1080p. Outputs have a 9:16 display aspect ratio. FFmpeg uses even coded widths for browser-compatible H.264, with a small pixel-aspect correction at 720p and 1080p. |

Each project keeps its import and completed clips. Preview a clip, download its MP4, or copy the generated post text. Titles and descriptions use transcript excerpts where available. Hashtags come from recurring transcript terms or the source filename. The engagement figure is a normalized highlight-ranking heuristic. It has no statistical calibration against real engagement. Changing a clip?s boundaries clears its original estimate.

Use **Trim** to enter a source start and end in seconds and optionally change the export settings. A trim can be 0.25 to 180 seconds. The existing clip remains available until its replacement renders. Cancel an ongoing job from its project row. Completed clips remain available after cancellation or a later render failure. **Delete source** frees the input while leaving the exports available. **Delete clip** removes one export. **Delete project** removes its source, exports and record. **Clean temporary files** clears the temporary folder when no job is using it.

## Storage and runtime

| Item | Location |
|---|---|
| Project | E:\AI-Clipping\clipforge |
| Virtual environment | E:\AI-Clipping\clipforge\.venv |
| Models | E:\AI-Models\HuggingFace |
| pip cache | E:\Cache\pip |
| npm cache | E:\Cache\npm |
| Imported sources | E:\AI-Clipping\clipforge\data\uploads |
| Rendered clips | E:\AI-Clipping\clipforge\data\outputs |
| Processing scratch and logs | E:\AI-Clipping\clipforge\data\temp |
| Project catalog and word timings | E:\AI-Clipping\clipforge\data\projects.json |

The launcher sets HF_HOME, HF_HUB_CACHE, PIP_CACHE_DIR, npm_config_cache, TEMP, TMP and TMPDIR. The server validates the resolved directories at startup. ClipForge creates no folder junctions. Storage usage in the dashboard covers imported sources, exports and temporary files. It also displays remaining E: drive space. YouTube imports and the initial model download require internet access. After setup, local audio-only processing has no network requirement.

ClipForge uses one active job, two CPU threads for decoding and encoding where configured, low-rate mono PCM for energy analysis, and a single INT8 Whisper worker. Whisper transcribes in windows of up to eight minutes to limit working memory. The dashboard shows stages and actual encoded time during rendering. The transcription stage can take several minutes on longer sources.

## Supported content and limitations

- Local uploads support common MP4, MOV, MKV, WebM, AVI, M4V, TS, MTS, FLV and WMV containers with a finite video duration. The input size limit is 30 GB.
- Import completed YouTube videos, Shorts and archived livestreams. Local livestream recordings work like other uploads. Active streams are excluded. Availability depends on yt-dlp and YouTube. Private or restricted videos that require credentials and streams protected with DRM are outside the application workflow.
- Podcasts and talk-heavy recordings benefit from transcript selection. Gaming and anime can use either speech or audio energy. Audio-only scoring cannot identify gameplay events, distinguish music from speech, or understand animated visuals.
- Face tracking uses frontal-face detection and a small motion cue. Wide shots, profile faces, quick cuts, animated faces and overlapping speakers can produce a poor crop. There is no speaker diarization, lip-sync model, or manual pan-and-scan editor.
- Tiny and Base can miss quiet speech, overlapping voices and names. Transcript scoring and stop-word filtering are tuned mainly for English, although Whisper can transcribe other languages. Sentence cuts and subtitle grouping are heuristic. Edits crossing an eight-minute transcription boundary may have partial words or captions.
- Rendering consumes CPU, and 1080p takes longer. Preview and download use the completed H.264/AAC export. The app is designed for one trusted user on one computer; keep the localhost binding.
- Docker and Postiz are outside this implementation.

## Verification

Run the smoke harness with the launcher closed so it can temporarily bind port 8765. It uses an isolated catalog and synthetic fixtures under the project’s temporary directory. The full run uses Windows System.Speech to generate a sentence and Faster-Whisper Tiny to transcribe it.

```powershell
node --check web/app.js
& .\.venv\Scripts\python.exe -B smoke.py --audio-only
& .\.venv\Scripts\python.exe -B smoke.py
```

The harness checks dashboard assets, audio highlight selection, the OpenCV processing path, exact vertical display aspect ratio, HTTP byte ranges and downloads, trimming and all three export resolutions, cancellation, deletion, YouTube authorization checks, speech timestamps and rendered caption changes. The Windows verification also passed Chrome checks for mobile layout, file upload, clip playback metadata, the trim dialog, and project deletion. An off-center face produced a crop trajectory and a rendered clip. A real import of Blender?s Creative Commons film downloaded and passed source inspection. [Big Buck Bunny](https://www.youtube.com/watch?v=YE7VzlLtp-4) Tiny was tested end to end; Base can be downloaded on first use.

## Dependencies

Python standard library serves the app. FFmpeg and FFprobe handle decode, encode, metadata and libass caption rendering. Faster-Whisper (MIT), CTranslate2 (MIT), OpenCV (Apache 2.0), and the sibling yt-dlp checkout provide transcription, face detection and authorized YouTube imports. The licenses of yt-dlp and the installed FFmpeg distribution are available with those distributions. ClipForge does not redistribute their binaries.
