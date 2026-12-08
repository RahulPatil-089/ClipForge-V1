"""Local ClipForge API and static dashboard."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit
from uuid import uuid4
import json
from http import HTTPStatus
import math
import os
import re
import shutil
import threading
import time

import engine as media

ROOT = media.ROOT
CATALOG = ROOT / "data" / "projects.json"
PORT = 8765
MAX_UPLOAD = 30 * 1024**3
DEFAULTS = dict(mode="auto", model="tiny", length=30, count=3, resolution=720,
                captions=True, reframe=True, font="Arial", position="bottom",
                color="#FFFFFF", accent="#C5FF51")
ID = r"[a-f0-9]{32}"
ACTIVE = {"uploading", "queued", "processing", "cancelling"}
FORMATS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".ts", ".mts", ".flv", ".wmv"}

def settings(data):
    if not isinstance(data, dict):
        raise ValueError("Settings must be an object.")
    result = {**DEFAULTS, **{key: data[key] for key in DEFAULTS if key in data}}
    for key, choices in {
        "mode": ("auto", "speech", "audio"), "model": ("tiny", "base"),
        "resolution": (480, 720, 1080), "position": ("top", "middle", "bottom"),
        "font": ("Arial", "Impact", "Segoe UI", "Verdana", "Tahoma"),
    }.items():
        if result[key] not in choices:
            raise ValueError(f"Invalid {key}.")
    for key, low, high in (("length", 5, 120), ("count", 1, 12)):
        if type(result[key]) is not int or not low <= result[key] <= high:
            raise ValueError(f"{key} must be an integer between {low} and {high}.")
    for key in ("color", "accent"):
        if not isinstance(result[key], str) or not re.fullmatch(r"#[\dA-Fa-f]{6}", result[key], re.ASCII):
            raise ValueError(f"Invalid {key} color.")
    for key in ("captions", "reframe"):
        if type(result[key]) is not bool:
            raise ValueError(f"Invalid {key} setting.")
    return result

class Conflict(Exception):
    pass

class Projects:
    def __init__(self):
        self.lock = threading.RLock()
        self.active = None
        self.thread = None
        self.stop = threading.Event()
        self.jobs = json.loads(CATALOG.read_text(encoding="utf-8")) if CATALOG.exists() else {}
        for job in self.jobs.values():
            if job["state"] in ACTIVE:
                job.update(state="failed", stage="Interrupted by shutdown", error="Run the import again or trim an existing clip.")
        self.save()

    def save(self):
        temporary = CATALOG.with_suffix(".pending")
        temporary.write_text(json.dumps(self.jobs, ensure_ascii=False), encoding="utf-8")
        temporary.replace(CATALOG)

    def public(self, job):
        return {k: v for k, v in job.items() if k not in {"words", "url", "video_index"}}

    def reserve(self, job_id):
        if self.active:
            raise Conflict("A video is already being processed.")
        self.stop = threading.Event()
        self.active = job_id

    def create(self, name, configuration, url=None):
        with self.lock:
            job_id = uuid4().hex
            self.reserve(job_id)
            job = dict(id=job_id, name=name, url=url, settings=configuration,
                       created=time.time(), state="queued" if url else "uploading",
                       stage="Queued" if url else "Receiving video", progress=0,
                       error=None, duration=None, source=False, clips=[], words=[])
            try:
                self.jobs[job_id] = job
                self.save()
                if url:
                    self.launch(job_id)
            except Exception:
                self.jobs.pop(job_id, None)
                self.active = None
                raise
            return self.public(job)

    def launch(self, job_id, replacement=None):
        self.thread = threading.Thread(target=self.process, args=(job_id, replacement), daemon=True)
        self.thread.start()

    def source(self, job_id):
        return media.UPLOADS / job_id / "source"

    def update(self, job, **values):
        with self.lock:
            job.update(values)
            self.save()

    def progress(self, job, stage, value):
        with self.lock:
            if not self.stop.is_set():
                job.update(state="processing", stage=stage, progress=round(value))

    def make_clip(self, job, start, end, signal, configuration, clip_id=None):
        return dict(id=clip_id or uuid4().hex, start=start, end=end, signal=signal,
                    settings=configuration, **media.metadata(job, start, end, signal))

    def process(self, job_id, replacement):
        job = self.jobs[job_id]
        work = media.TEMP / job_id
        source = self.source(job_id)
        output_dir = media.OUTPUTS / job_id
        try:
            work.mkdir(exist_ok=True)
            source.parent.mkdir(exist_ok=True)
            output_dir.mkdir(exist_ok=True)
            if replacement:
                clips = [replacement]
            else:
                if job["url"]:
                    self.progress(job, "Downloading from YouTube", 4)
                    title = media.download(job["url"], source, work, self.stop)
                    self.update(job, name=title or job["name"], source=True)
                self.progress(job, "Inspecting source", 10)
                duration, has_audio, video_index = media.probe(source, work, self.stop)
                self.update(job, duration=duration, has_audio=has_audio,
                            video_index=video_index, source=True)
                levels, words = [], []
                if has_audio:
                    self.progress(job, "Analyzing audio energy", 17)
                    levels = media.audio_features(source, work, self.stop)
                    if job["settings"]["mode"] != "audio":
                        self.progress(job, "Transcribing on CPU", 29)
                        words = media.ai("speech", source, work, self.stop, job["settings"]["model"], duration)
                self.progress(job, "Selecting highlights", 54)
                self.update(job, words=words)
                clips = [self.make_clip(job, a, b, score, job["settings"])
                         for score, a, b in media.candidates(duration, words, levels, job["settings"])]
            for i, clip in enumerate(clips):
                stage = f"Framing and rendering clip {i+1} of {len(clips)}"
                base, portion = 55 + 44*i/len(clips), 44/len(clips)
                self.progress(job, stage, base)
                destination = output_dir / (clip["id"] + ".mp4")
                # Stage output separately so a failed edit preserves the original export.
                staged = work / "finished.mp4"
                media.render(job, clip, source, staged, work, self.stop,
                             lambda amount: self.progress(job, stage, base+portion*amount))
                with self.lock:
                    if self.stop.is_set():
                        raise media.Cancelled()
                    staged.replace(destination)
                    clip["revision"] = time.time_ns()
                    if replacement:
                        new_clips = [clip if c["id"] == clip["id"] else c for c in job["clips"]]
                    else:
                        new_clips = [*job["clips"], clip]
                    self.update(job, clips=new_clips)
            with self.lock:
                if self.stop.is_set():
                    raise media.Cancelled()
                self.update(job, state="done", stage="Ready", progress=100, error=None)
        except media.Cancelled:
            self.update(job, state="cancelled", stage="Cancelled", error=None)
        except Exception as exc:
            self.update(job, state="failed", stage="Processing failed", error=str(exc))
        finally:
            if work.exists():
                shutil.rmtree(work, ignore_errors=True)
            with self.lock:
                self.active = None

    def trim(self, job, clip, data):
        configuration = settings({**clip["settings"], **data.get("settings", {})})
        a, b = float(data["start"]), float(data["end"])
        if not (math.isfinite(a) and math.isfinite(b) and 0 <= a < b <= job["duration"]
                and .25 <= b-a <= 180):
            raise ValueError("Choose a range of 0.25–180 seconds within the source video.")
        if not self.source(job["id"]).is_file():
            raise Conflict("The source has been deleted.")
        self.reserve(job["id"])
        try:
            self.update(job, state="queued", stage="Preparing edit", progress=0, error=None)
            signal = clip["signal"] if (a, b) == (clip["start"], clip["end"]) else None
            replacement = self.make_clip(job, a, b, signal, configuration, clip["id"])
            self.launch(job["id"], replacement)
        except Exception:
            self.active = None
            raise

    def delete(self, job, clip_id=None, source=False):
        job_id = job["id"]
        if self.active == job_id:
            raise Conflict("Wait for the active operation to finish.")
        if clip_id:
            (media.OUTPUTS / job_id / (clip_id + ".mp4")).unlink(missing_ok=True)
            job["clips"] = [c for c in job["clips"] if c["id"] != clip_id]
        elif source:
            self.source(job_id).unlink(missing_ok=True)
            job["source"] = False
        else:
            for root in (media.UPLOADS, media.OUTPUTS, media.TEMP):
                path = root / job_id
                if path.exists():
                    shutil.rmtree(path)
            del self.jobs[job_id]
        self.save()

def storage():
    def size(directory):
        return sum(stat_size(path) for path in directory.rglob("*") if path.is_file())
    def stat_size(path):
        try:
            return path.stat().st_size
        except FileNotFoundError:
            return 0
    return {"uploads": size(media.UPLOADS), "outputs": size(media.OUTPUTS),
            "temp": size(media.TEMP), "free": shutil.disk_usage(ROOT).free}

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    @property
    def projects(self):
        return self.server.projects

    def send_headers(self, status, mime, length, extra=None):
        self.send_response(HTTPStatus(status))
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; media-src 'self'; object-src 'none'; frame-ancestors 'none'")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def reply(self, data, status=200):
        payload = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        self.send_headers(status, "application/json; charset=utf-8", len(payload))
        self.wfile.write(payload)

    def file(self, path, mime, download=None):
        with path.open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            a, b, status = 0, size-1, 200
            extra = {"Accept-Ranges": "bytes"}
            request = self.headers_in("Range")
            if request:
                match = re.fullmatch(r"bytes=(\d*)-(\d*)", request, re.ASCII)
                if match and any(match.groups()):
                    first, last = match.groups()
                    if first:
                        a = int(first)
                        b = min(b, int(last)) if last else b
                    else:
                        a = max(0, size-int(last))
                if not match or not any(match.groups()) or not 0 <= a <= b:
                    self.send_headers(416, mime, 0, {"Content-Range": f"bytes */{size}"})
                    return
                status = 206
                extra["Content-Range"] = f"bytes {a}-{b}/{size}"
            if download:
                extra["Content-Disposition"] = f'attachment; filename="{download}"'
            self.send_headers(status, mime, b-a+1, extra)
            stream.seek(a)
            remaining = b-a+1
            while remaining:
                block = stream.read(min(remaining, 256*1024))
                if not block:
                    break
                self.wfile.write(block)
                remaining -= len(block)

    def log_request(self, code="-", size="-"):
        if not (self.command == "GET" and self.path == "/api/projects" and str(code) == "200"):
            super().log_request(code, size)

    def headers_in(self, key):
        return self.headers.get(key)

    def length(self, maximum):
        value = int(self.headers_in("Content-Length") or "0")
        if not 0 < value <= maximum:
            raise ValueError(f"Request must contain between 1 and {maximum:,} bytes.")
        return value

    def body(self):
        if self.headers_in("Content-Type") != "application/json":
            raise ValueError("Expected a JSON request.")
        data = json.loads(self.rfile.read(self.length(48*1024)))
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        return data

    def _upload(self):
        count = self.length(MAX_UPLOAD)
        if count >= shutil.disk_usage(media.UPLOADS).free:
            raise ValueError("The E: drive lacks space for this upload.")
        configuration = settings(json.loads(unquote(self.headers_in("X-ClipForge-Settings") or "%7B%7D")))
        name = unquote(self.headers_in("X-ClipForge-Filename") or "").strip()
        if not name or Path(name).suffix.lower() not in FORMATS:
            raise ValueError("Select a supported local video file.")
        job = self.projects.create(name[:240], configuration)
        source = self.projects.source(job["id"])
        self.connection.settimeout(3)
        try:
            source.parent.mkdir(exist_ok=True)
            with source.open("wb") as stream:
                remaining = count
                while remaining:
                    if self.projects.stop.is_set():
                        raise media.Cancelled()
                    chunk = self.rfile.read1(min(remaining, 1024*1024))
                    if not chunk:
                        raise ValueError("The upload ended before the file arrived.")
                    stream.write(chunk)
                    remaining -= len(chunk)
                if self.projects.stop.is_set():
                    raise media.Cancelled()
            with self.projects.lock:
                if self.projects.stop.is_set():
                    raise media.Cancelled()
                self.projects.update(self.projects.jobs[job["id"]], source=True,
                                     state="queued", stage="Queued")
                self.projects.launch(job["id"])
        except Exception as exc:
            source.unlink(missing_ok=True)
            cancelled = self.projects.stop.is_set()
            with self.projects.lock:
                try:
                    self.projects.update(self.projects.jobs[job["id"]],
                                         state="cancelled" if cancelled else "failed",
                                         stage="Cancelled" if cancelled else "Upload failed",
                                         error=None if cancelled else str(exc))
                finally:
                    self.projects.active = None
            if cancelled:
                raise Conflict("Upload cancelled.") from exc
            if isinstance(exc, TimeoutError):
                raise ValueError("The upload stalled.") from exc
            raise
        finally:
            self.connection.settimeout(15)
        self.reply(job, 202)

    def dispatch(self, method):
        self.connection.settimeout(15)
        allowed_hosts = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
        if self.headers_in("Host") not in allowed_hosts:
            self.close_connection = True
            return self.reply({"error": "Use the localhost address shown by the launcher."}, 403)
        origin = self.headers_in("Origin")
        if method != "GET" and ((origin and origin not in {f"http://{host}" for host in allowed_hosts})
                                or self.headers_in("Sec-Fetch-Site") == "cross-site"
                                or self.headers_in("X-ClipForge") != "1"):
            self.close_connection = True
            return self.reply({"error": "Local ClipForge request required."}, 403)
        path = urlsplit(self.path).path
        try:
            return self.route(method, path)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True
        except (KeyError, FileNotFoundError):
            self.close_connection = True
            self.reply({"error": "The requested item is unavailable."}, 404)
        except (ValueError, TypeError, OverflowError) as exc:
            self.close_connection = True
            self.reply({"error": str(exc)}, 400)
        except Conflict as exc:
            self.close_connection = True
            self.reply({"error": str(exc)}, 409)
        except OSError as exc:
            self.close_connection = True
            self.reply({"error": str(exc)}, 500)

    def route(self, method, path):
        web = {"/": ("index.html", "text/html"),
               "/app.css": ("app.css", "text/css"),
               "/app.js": ("app.js", "text/javascript")}
        if method == "GET" and path in web:
            file, mime = web[path]
            return self.file(ROOT / "web" / file, mime + "; charset=utf-8")
        if method == "GET" and path == "/api/projects":
            with self.projects.lock:
                jobs = [self.projects.public(j) for j in reversed(list(self.projects.jobs.values()))]
                active = self.projects.active
            return self.reply(dict(projects=jobs, active=active, storage=storage(), defaults=DEFAULTS))
        if method == "POST" and path == "/api/upload":
            return self._upload()
        if method == "POST" and path == "/api/youtube":
            data = self.body()
            if data.get("authorized") is not True:
                raise ValueError("Confirm that you have permission to import the video.")
            url = media.youtube_url(data.get("url", ""))
            return self.reply(self.projects.create("YouTube · " + urlsplit(url).path.split("/")[-1]
                                                   if urlsplit(url).path != "/watch" else
                                                   "YouTube · " + urlsplit(url).query[:80],
                                                   settings(data.get("settings", {})), url), 202)
        if method == "POST" and path == "/api/clean":
            with self.projects.lock:
                if self.projects.active:
                    raise Conflict("Temporary files are in use.")
                for item in media.TEMP.iterdir():
                    if item.is_dir():
                        shutil.rmtree(item)
                    else:
                        item.unlink()
            return self.reply({"storage": storage()})
        match = re.fullmatch(rf"/api/projects/({ID})(?:/(cancel|source|clips)(?:/({ID})(?:/(media|download|trim))?)?)?", path)
        if not match:
            raise KeyError(path)
        job_id, section, clip_id, action = match.groups()
        with self.projects.lock:
            job = self.projects.jobs[job_id]
            clip = next((c for c in job["clips"] if c["id"] == clip_id), None)
            if clip_id and clip is None:
                raise KeyError(clip_id)
            if method == "POST" and section == "cancel" and clip_id is None:
                if self.projects.active != job_id or job["state"] not in ACTIVE:
                    raise Conflict("This project is not active.")
                self.projects.stop.set()
                self.projects.update(job, state="cancelling", stage="Cancelling")
                return self.reply({"ok": True})
            if method == "DELETE" and action is None and (section in (None, "source") or clip):
                self.projects.delete(job, clip_id, source=section == "source")
                return self.reply({"ok": True})
        if method == "GET" and clip and action in ("media", "download"):
            path = media.OUTPUTS / job_id / (clip_id + ".mp4")
            return self.file(path, "video/mp4", f"clipforge-{clip_id[:8]}.mp4" if action == "download" else None)
        if method == "POST" and clip and action == "trim":
            data = self.body()
            with self.projects.lock:
                if job_id not in self.projects.jobs or clip not in job["clips"]:
                    raise KeyError(clip_id)
                self.projects.trim(job, clip, data)
            return self.reply({"ok": True}, 202)
        raise KeyError(path)

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_DELETE(self):
        self.dispatch("DELETE")

def main():
    # Bind before recovery so a second launcher cannot alter the running catalog.
    with ThreadingHTTPServer(("127.0.0.1", PORT), Handler) as server:
        media.configure()
        for executable in ("ffmpeg", "ffprobe"):
            if not shutil.which(executable):
                raise SystemExit(f"{executable} must be on PATH.")
        server.projects = Projects()
        print(f"ClipForge ready at http://127.0.0.1:{PORT}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            server.projects.stop.set()
            thread = server.projects.thread
            if thread:
                thread.join(12)

if __name__ == "__main__":
    main()
