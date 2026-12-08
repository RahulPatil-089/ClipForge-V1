"""CPU media analysis and rendering."""
from array import array
from collections import Counter
from pathlib import Path
import json
import math
import os
import re
import subprocess
import sys
import time
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent
UPLOADS = ROOT / "data" / "uploads"
OUTPUTS = ROOT / "data" / "outputs"
TEMP = ROOT / "data" / "temp"
MODELS = Path(r"E:\AI-Models\HuggingFace")
PIP = Path(r"E:\Cache\pip")
NPM = Path(r"E:\Cache\npm")
THREADS = 2
INPUT = ["-protocol_whitelist", "file", "-format_whitelist",
         "mov,matroska,webm,avi,mpegts,flv,asf,mpeg,m4v"]

def configure():
    for directory in (UPLOADS, OUTPUTS, TEMP, MODELS, PIP, NPM):
        if directory.resolve() != directory.absolute() or directory.drive.upper() != "E:":
            raise RuntimeError(f"Unexpected storage path: {directory}")
        directory.mkdir(parents=True, exist_ok=True)
    os.environ.update(HF_HOME=str(MODELS), HF_HUB_CACHE=str(MODELS / "hub"),
                      HF_XET_CACHE=str(MODELS / "xet"), HF_HUB_DISABLE_SYMLINKS_WARNING="1",
                      PIP_CACHE_DIR=str(PIP), npm_config_cache=str(NPM), TEMP=str(TEMP),
                      TMP=str(TEMP), TMPDIR=str(TEMP), PYTHONDONTWRITEBYTECODE="1",
                      OMP_NUM_THREADS=str(THREADS))

class Cancelled(Exception):
    pass

def run(args, work, cancel, *, capture=False, allow_failure=False, tick=None):
    """Log to disk so a quiet or noisy child can both be cancelled."""
    log = work / "command.log"
    progress = work / "progress.txt"
    progress.unlink(missing_ok=True)
    if cancel.is_set():
        raise Cancelled()
    with log.open("wb") as stream, subprocess.Popen(
        args, cwd=work, stdout=stream, stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)
    ) as child:
        try:
            while child.poll() is None:
                if cancel.wait(.2):
                    raise Cancelled()
                if tick and progress.exists():
                    values = re.findall(r"out_time_us=(\d+)", progress.read_text(errors="replace"))
                    if values:
                        tick(int(values[-1]) / 1_000_000)
        finally:
            if child.poll() is None:
                # yt-dlp can launch FFmpeg or Node during imports.
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(child.pid), "/T", "/F"],
                                   capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
                if child.poll() is None:
                    child.kill()
                child.wait()
    if child.returncode and not allow_failure:
        tail = log.read_bytes()[-3000:].decode("utf-8", errors="replace").strip()
        raise RuntimeError(tail or f"{args[0]} exited with code {child.returncode}")
    return log.read_text(encoding="utf-8", errors="replace") if capture and child.returncode == 0 else None

def youtube_url(url):
    parsed = urlsplit(url)
    valid_hosts = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
    if parsed.scheme != "https" or parsed.netloc.lower() not in valid_hosts:
        raise ValueError("Enter an HTTPS YouTube video or livestream URL.")
    path = parsed.path
    if not ((parsed.hostname == "youtu.be" and re.fullmatch(r"/[A-Za-z0-9_-]{11}", path))
            or (parsed.hostname != "youtu.be" and
                ((path == "/watch" and re.fullmatch(r"[A-Za-z0-9_-]{11}",
                  parse_qs(parsed.query).get("v", [""])[0]))
                 or re.fullmatch(r"/(?:live|shorts)/[A-Za-z0-9_-]{11}", path)))):
        raise ValueError("Use a YouTube watch, live, Shorts, or youtu.be link.")
    return url

def download(url, source, work, cancel):
    checkout = ROOT.parent / "yt-dlp" / "yt_dlp" / "__main__.py"
    if not checkout.is_file():
        raise RuntimeError("The sibling yt-dlp checkout is missing.")
    log = run([sys.executable, "-B", str(checkout), "--ignore-config", "--no-plugin-dirs",
         "--no-playlist", "--no-cache-dir", "--no-mtime", "--no-colors",
         "--no-live-from-start", "--match-filter", "live_status != is_live",
         "--socket-timeout", "15", "--retries", "2", "--no-simulate",
         "--js-runtimes", "node", "-f", "bv*[height<=1080]+ba/b[height<=1080]/b",
         "-o", str(work / "youtube.%(ext)s"), "--print", "after_move:%(title)j",
         "--", youtube_url(url)], work, cancel, capture=True)
    files = [p for p in work.glob("youtube.*")
             if p.is_file() and p.suffix in {".mp4", ".mkv", ".webm", ".mov"}]
    if len(files) != 1:
        raise RuntimeError("No completed video was downloaded. Active livestreams must finish first.")
    files[0].replace(source)
    for line in reversed(log.splitlines()):
        if line.startswith('"'):
            try:
                return json.loads(line).strip()[:240]
            except (ValueError, AttributeError):
                continue
    return None

def probe(source, work, cancel):
    info = json.loads(run(["ffprobe", "-v", "error", *INPUT, "-show_format", "-show_streams",
                           "-of", "json", str(source)], work, cancel, capture=True))
    video = next((s for s in info["streams"] if s["codec_type"] == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    if not video:
        raise ValueError("The source must contain a video stream.")
    duration = float(info["format"].get("duration", 0))
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("The video needs a finite, positive duration.")
    return duration, any(s["codec_type"] == "audio" for s in info["streams"]), video["index"]

def audio_features(source, work, cancel):
    pcm = work / "energy.pcm"
    run(["ffmpeg", "-nostdin", "-v", "error", "-y", *INPUT, "-i", str(source), "-vn",
         "-ac", "1", "-ar", "2000", "-f", "s16le", str(pcm)], work, cancel)
    levels = []
    with pcm.open("rb") as stream:
        while block := stream.read(4000):
            if cancel.is_set():
                raise Cancelled()
            samples = array("h", block)
            levels.append(math.sqrt(sum(x*x for x in samples) / len(samples)))
    pcm.unlink()
    return levels

STOP = set("about after again along also and are because been being but can could did does for from have here how into just like more much over said should some than that the their them then there these they this through too very want was were what when where which who will with would you your gonna going really know think right okay".split())
HOOK = re.compile(r"\b(why|how|never|always|first|secret|mistake|finally|best|worst|won|win|watch|wait|imagine|actually)\b", re.I)

def keywords(text):
    return Counter(word for word in re.findall(r"[^\W\d_]{3,}", text.lower())
                   if word not in STOP)

def candidates(duration, words, levels, settings):
    length = min(settings["length"], duration)
    last_start = max(0, duration - length)
    stride = max(2, length / 3)
    anchors = {0.0, last_start}
    anchors.update(min(last_start, n * stride) for n in range(int(duration / stride) + 1))
    anchors.update(min(last_start, w["start"]) for i, w in enumerate(words)
                   if i and (words[i-1]["text"].rstrip().endswith((".", "!", "?")) or
                             w["start"] - words[i-1]["end"] > .65))
    from bisect import bisect_left
    times = [w["start"] for w in words]
    ordered_levels = sorted(levels)
    typical = ordered_levels[len(levels)//2] if levels else 0
    loud = max(typical * 1.2, ordered_levels[int((len(levels)-1)*.90)], 100) if levels else 100
    ranked = []
    for start in sorted(anchors):
        end = round(min(duration, start + length), 3)
        start = round(start, 3)
        lo = bisect_left(times, start)
        hi = bisect_left(times, end)
        text = "".join(w["text"] for w in words[lo:hi]).strip()
        segment = levels[int(start):max(int(start)+1, math.ceil(end))]
        energy = min(1, (sum(segment)/len(segment) - typical) / loud + .45) if segment else 0
        novelty = min(1, sum(max(0, b-a) for a, b in zip(segment, segment[1:])) /
                      (loud * max(1, len(segment)) * .3))
        speech = min(1, (hi-lo) / max(1, length * 1.8)) * .55
        speech += min(.25, len(HOOK.findall(text[:180])) * .09)
        speech += min(.20, len(keywords(text)) / max(1, length * 2.5) * .2)
        boundary = not lo or words[lo-1]["text"].rstrip().endswith((".", "!", "?"))
        if text and boundary:
            speech = min(1, speech + .07)
        if settings["mode"] == "speech" and words:
            signal = speech
        elif text:
            signal = .76 * speech + .17 * max(0, energy) + .07 * novelty
        else:
            signal = .67 * max(0, energy) + .33 * novelty
        ranked.append((signal, start, end))
    chosen = []
    for signal, start, end in sorted(ranked, key=lambda x: (-x[0], x[1])):
        if end <= start or any(min(end, b) - max(start, a) > length * .25 for _, a, b in chosen):
            continue
        chosen.append((signal, start, end))
        if len(chosen) == settings["count"]:
            break
    return chosen

def metadata(job, start, end, signal):
    text = "".join(w["text"] for w in job["words"] if start <= w["start"] < end).strip()
    if text:
        opening = re.split(r"(?<=[.!?])\s+", text, maxsplit=1)[0]
        title = " ".join(opening.split()[:12]).strip(" ,.!?") or job["name"]
        description = text[:240].rsplit(" ", 1)[0] + "…" if len(text) > 240 else text
    else:
        title = f'{Path(job["name"]).stem} · {int(start)//60}:{int(start)%60:02d}'
        mode = "loudness and changes in audio energy" if job["has_audio"] else "source timing"
        description = f"Excerpt selected using {mode}."
    terms = keywords(text) or keywords(Path(job["name"]).stem.replace("_", " "))
    hashtags = " ".join("#" + word for word, _ in terms.most_common(5))
    return dict(title=title[:110], description=description, hashtags=hashtags,
                score=None if signal is None else round(max(0, min(1, signal)) * 100))

def ass_time(seconds):
    cs = max(0, round(seconds*100))
    return f"{cs//360000}:{cs//6000%60:02}:{cs//100%60:02}.{cs%100:02}"

def ass_color(value):
    return "&H00" + value[5:7] + value[3:5] + value[1:3]

def captions(path, words, start, end, settings):
    relevant = [w for w in words if w["end"] > start and w["start"] < end and w["text"].strip()]
    if not relevant or not settings["captions"]:
        return False
    alignment, margin = {"top": (8, 100), "middle": (5, 0), "bottom": (2, 140)}[settings["position"]]
    color, accent = ass_color(settings["color"]), ass_color(settings["accent"])
    lines = [
        "[Script Info]", "ScriptType: v4.00+", "PlayResX: 720", "PlayResY: 1280",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{settings['font']},53,{color},{accent},&H00141619,&H80141619,-1,0,0,0,100,100,0,0,1,4,1,{alignment},35,35,{margin},1",
        "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    groups = []
    for word in relevant:
        if (not groups or len(groups[-1]) == 4 or
            word["start"] - groups[-1][-1]["end"] > .55 or
            groups[-1][-1]["text"].rstrip().endswith((".", "!", "?"))):
            groups.append([])
        groups[-1].append(word)
    for group in groups:
        for i, word in enumerate(group):
            a = max(start, word["start"])
            b = min(end, group[i+1]["start"] if i+1 < len(group) else word["end"])
            if b-a < .01:
                continue
            parts = []
            for j, item in enumerate(group):
                clean = item["text"].replace("\\", "＼").replace("{", "｛").replace("}", "｝").strip()
                if j == i:
                    clean = r"{\1c" + accent + r"&\fscx112\fscy112\t(0,180,\fscx100\fscy100)}" + clean + r"{\r}"
                parts.append(clean)
            lines.append(f"Dialogue: 0,{ass_time(a-start)},{ass_time(b-start)},Default,,0,0,0,,{' '.join(parts)}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return True

def crop_filter(faces):
    # FFmpeg applies source rotation first. Normalize anamorphic pixel aspect ratio.
    filters = "scale=trunc(iw*sar/2)*2:ih,setsar=1"
    crop_w = "trunc(min(iw,ih*9/16)/2)*2"
    crop_h = "trunc(min(ih,iw*16/9)/2)*2"
    focus_x, focus_y = "0.5", "0.5"
    if faces:
        def trajectory(axis):
            expression = f"{faces[-1][axis]:.5f}"
            for left, right in reversed(list(zip(faces, faces[1:]))):
                a, b = left[0], right[0]
                delta = right[axis] - left[axis]
                expression = f"if(lt(t,{b:.3f}),{left[axis]:.5f}+{delta:.5f}*max(0,t-{a:.3f})/{b-a:.3f},{expression})"
            return expression
        focus_x, focus_y = trajectory(1), trajectory(2)
    return (f"{filters},crop=w='{crop_w}':h='{crop_h}':"
            f"x='clip(iw*({focus_x})-ow/2,0,iw-ow)':"
            f"y='clip(ih*({focus_y})-oh/2,0,ih-oh)'")

def ai_task(mode, source, target, arguments):
    if mode == "speech":
        from faster_whisper import WhisperModel
        model = WhisperModel(arguments[0], device="cpu", compute_type="int8",
                             cpu_threads=THREADS, num_workers=1, download_root=str(MODELS / "hub"))
        duration = float(arguments[1])
        chunk = target.parent / "speech.wav"
        result = []
        for offset in range(0, math.ceil(duration), 480):
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y",
                            "-ss", str(offset), *INPUT, "-i", str(source),
                            "-t", "480", "-map", "0:a:0", "-ac", "1", "-ar", "16000",
                            str(chunk)], check=True)
            if chunk.stat().st_size < 1024:
                continue
            segments, _ = model.transcribe(str(chunk), beam_size=1, word_timestamps=True,
                                           vad_filter=True, condition_on_previous_text=False)
            result.extend(dict(start=offset + float(w.start), end=offset + float(w.end), text=w.word)
                          for segment in segments for w in (segment.words or [])
                          if w.start is not None and w.end is not None)
        chunk.unlink(missing_ok=True)
    else:
        import cv2
        cv2.setNumThreads(1)
        capture = cv2.VideoCapture(str(source))
        if not capture.isOpened():
            raise RuntimeError("OpenCV could not open the source for face reframing.")
        detector = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        start, end = map(float, arguments)
        interval = max(.5, (end-start)/48)
        result = []
        center = None
        previous_faces = []
        face_seen = None
        try:
            for sample in range(math.ceil((end-start)/interval)):
                absolute = start + sample * interval
                capture.set(cv2.CAP_PROP_POS_MSEC, absolute*1000)
                ok, frame = capture.read()
                if not ok:
                    continue
                height, width = frame.shape[:2]
                factor = min(1, 420/max(width, height))
                gray = cv2.cvtColor(cv2.resize(frame, (max(1, int(width*factor)),
                                                       max(1, int(height*factor)))), cv2.COLOR_BGR2GRAY)
                h, w = gray.shape
                found = detector.detectMultiScale(gray, 1.15, 4, minSize=(22, 22))
                choices = []
                observed = []
                for x, y, fw, fh in found:
                    cx, cy = (x+fw/2)/w, (y+fh/2)/h
                    mouth = gray[y+fh*5//8:y+fh*7//8, x+fw//4:x+3*fw//4]
                    patch = cv2.equalizeHist(cv2.resize(mouth, (24, 18)))
                    distance = math.hypot(cx-center[0], cy-center[1]) if center else 0
                    motion = 0
                    if previous_faces:
                        px, py, prior = min(previous_faces, key=lambda item:
                                            math.hypot(cx-item[0], cy-item[1]))
                        if math.hypot(cx-px, cy-py) < .13:
                            motion = cv2.mean(cv2.absdiff(prior, patch))[0] / 255
                    prominence = math.sqrt(fw*fh) / min(w, h)
                    choices.append((prominence - distance*.14 + motion*.45, cx, cy))
                    observed.append((cx, cy, patch))
                previous_faces = observed
                if choices:
                    _, x, y = max(choices)
                    center = (x, y) if center is None else (.60*center[0]+.40*x, .60*center[1]+.40*y)
                    face_seen = absolute
                elif center and absolute - face_seen > max(1.5, interval*2):
                    center = (.8*center[0]+.1, .8*center[1]+.1)
                if center:
                    result.append([round(absolute-start, 3), *center])
        finally:
            capture.release()
    target.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")

def ai(mode, source, work, cancel, *args):
    target = work / "analysis.json"
    target.unlink(missing_ok=True)
    run([sys.executable, "-B", str(__file__), mode, str(source), str(target),
         *map(str, args)], work, cancel)
    return json.loads(target.read_text(encoding="utf-8"))

def render(job, clip, source, output, work, cancel, tick):
    a, b = clip["start"], clip["end"]
    settings = clip["settings"]
    faces = ai("faces", source, work, cancel, a, b) if settings["reframe"] else []
    height = settings["resolution"]
    width = {480: 270, 720: 406, 1080: 608}[height]
    video_filter = crop_filter(faces) + f",fps=30,scale={width}:{height}"
    if captions(work / "words.ass", job["words"], a, b, settings):
        video_filter += ",ass=words.ass"
    video_filter += f",setsar=sar={height*9}/{width*16}:max=65535"
    partial = work / "render.mp4"
    run(["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-y", "-filter_threads", "2",
         "-ss", str(a), "-threads", "2", *INPUT, "-i", str(source), "-t", str(b-a),
         "-map", f"0:{job['video_index']}", "-map", "0:a:0?", "-vf", video_filter,
         "-c:v", "libx264", "-threads", "2", "-preset", "veryfast", "-crf", "23",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
         "-progress", "progress.txt", str(partial)], work, cancel,
        tick=lambda elapsed: tick(min(.99, elapsed/(b-a))))
    if cancel.is_set():
        raise Cancelled()
    partial.replace(output)

if __name__ == "__main__":
    configure()
    ai_task(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4:])
