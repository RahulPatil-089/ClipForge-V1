from pathlib import Path
import http.client
import json
import subprocess
import sys
import threading
import time
from urllib.parse import quote
import shutil
from uuid import uuid4
import app
import engine

engine.configure()
root = engine.TEMP / ("verification-" + uuid4().hex)
root.mkdir()
app.CATALOG = root / "catalog.json"
server = app.ThreadingHTTPServer(("127.0.0.1", app.PORT), app.Handler)
server.projects = app.Projects()
threading.Thread(target=server.serve_forever, daemon=True).start()
created = []

def request(method, path, body=None, extra=None):
    headers = {"X-ClipForge": "1", **(extra or {})}
    if isinstance(body, dict):
        body = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    with_connection = http.client.HTTPConnection("127.0.0.1", app.PORT, timeout=30)
    try:
        with_connection.request(method, path, body, headers)
        response = with_connection.getresponse()
        data = response.read()
        return response.status, response.headers, json.loads(data) if response.headers["Content-Type"].startswith("application/json") else data
    finally:
        with_connection.close()

api = "/api/projects"
def ok(method, path, body=None, extra=None, status=200):
    actual, headers, payload = request(method, path, body, extra)
    assert actual == status, (method, path, actual, payload)
    return headers, payload

def state():
    return ok("GET", api)[1]

def get_job(job_id):
    return next(j for j in state()["projects"] if j["id"] == job_id)

def upload(path, **settings):
    _, job = ok("POST", "/api/upload", path.read_bytes(), {
        "X-ClipForge-Filename": quote(path.name),
        "X-ClipForge-Settings": quote(json.dumps(settings))
    }, status=202)
    created.append(job["id"])
    return job["id"]

def wait(job_id, accept="done", deadline=500):
    previous = None
    end = time.monotonic() + deadline
    while time.monotonic() < end:
        status = state()
        job = next(j for j in status["projects"] if j["id"] == job_id)
        if previous != job["stage"]:
            print(job["stage"], flush=True)
            previous = job["stage"]
        if not status["active"]:
            assert job["state"] == accept, job
            return job
        time.sleep(.5)
    raise RuntimeError("Processing timed out")

def ffmpeg(*args):
    return subprocess.check_output(["ffmpeg","-nostdin","-v","error","-y",*args])

def track(path):
    streams = json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams","-of","json",str(path)]))
    return streams["streams"][0]

def clip_url(job):
    return api + "/" + job["id"] + "/clips/" + job["clips"][0]["id"]

def export_path(job, clip):
    return engine.OUTPUTS / job["id"] / (clip["id"] + ".mp4")

try:
    for asset in ("/", "/app.css", "/app.js"):
        assert len(ok("GET", asset)[1]) > 300
    print("Dashboard assets and loopback HTTP OK", flush=True)
    audio_video = root / "gaming-fixture.mp4"
    ffmpeg("-f","lavfi","-i","testsrc2=size=640x360:rate=24","-f","lavfi","-i",
           "aevalsrc=if(between(t\\,8\\,13)\\,0.75\\,0.02)*sin(2*PI*440*t):s=16000",
           "-t","15","-c:v","libx264","-preset","ultrafast","-c:a","aac",str(audio_video))
    job_id = upload(audio_video, mode="audio", length=5, count=1, reframe=True)
    job = wait(job_id)
    clip = job["clips"][0]
    assert 6 <= clip["start"] <= 10 and clip["end"] - clip["start"] == 5, clip
    assert track(export_path(job, clip))["display_aspect_ratio"] == "9:16"
    assert track(export_path(job, clip))["height"] == 720
    print("Audio highlight, OpenCV reframing path, 720p and exact 9:16 OK", flush=True)
    url = clip_url(job)
    headers, preview = ok("GET", url+"/media", extra={"Range":"bytes=0-2047"}, status=206)
    headers, data = ok("GET", url+"/download")
    assert len(preview) == 2048 and data.startswith(preview) and "attachment" in headers["Content-Disposition"]
    for quality in (480, 1080):
        ok("POST", url+"/trim", {"start":7.5,"end":9.0,"settings":{"resolution":quality}}, status=202)
        job = wait(job_id)
        clip = job["clips"][0]
        video = track(export_path(job, clip))
        assert clip["start"] == 7.5 and video["height"] == quality and video["display_aspect_ratio"] == "9:16"
    ok("DELETE", api+"/"+job_id+"/source")
    assert not get_job(job_id)["source"] and not server.projects.source(job_id).exists()
    ok("GET", url+"/download")
    ok("DELETE", url)
    ok("GET", url+"/media", status=404)
    ok("DELETE", api+"/"+job_id)
    assert not (engine.OUTPUTS / job_id).exists()
    print("Byte-range preview, download, 480p/1080p trim, source/clip/project deletion OK", flush=True)

    cancellable = upload(audio_video, mode="audio", length=5, count=2)
    ok("POST", api+"/"+cancellable+"/cancel")
    wait(cancellable, "cancelled")
    ok("DELETE", api+"/"+cancellable)
    ok("POST", "/api/youtube", {"url":"https://www.youtube.com/watch?v=abcdefghijk"}, status=400)
    ok("POST", "/api/youtube", {"url":"https://example.com/video", "authorized":True}, status=400)
    ok("GET", api, extra={"Host":"example.com"}, status=403)
    print("Cancellation, permission confirmation and localhost host check OK", flush=True)

    if "--audio-only" not in sys.argv:
        wave = root / "speech.wav"
        ps = ("Add-Type -AssemblyName System.Speech\n"
              "$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer\n"
              f"$voice.SetOutputToWaveFile('{wave}')\n"
              "$voice.Speak('Here is the secret to making sourdough bread. "
              "Always keep your starter warm and feed it with fresh flour. "
              "Watch how the dough rises. The best crust is crisp and golden.')\n"
              "$voice.Dispose()")
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
        speech = root / "sourdough.mp4"
        ffmpeg("-f","lavfi","-i","color=black:s=640x360:r=24","-i",str(wave),
               "-shortest","-c:v","libx264","-preset","ultrafast","-c:a","aac",str(speech))
        speech_id = upload(speech, mode="speech", length=10, count=1, reframe=False, resolution=480)
        spoken = wait(speech_id)
        result = spoken["clips"][0]
        words = server.projects.jobs[speech_id]["words"]
        transcript = "".join(word["text"] for word in words)
        assert len(words) > 15 and ("dough" in transcript.lower() or "bread" in transcript.lower()), transcript
        assert result["hashtags"] and result["description"] and result["score"] > 0
        output = export_path(spoken, result)
        frames_with = ffmpeg("-threads","1","-i",str(output),"-an","-f","framemd5","-")
        assert len(set(line.rsplit(b",",1)[-1] for line in frames_with.splitlines() if not line.startswith(b"#"))) > 10
        ok("POST", clip_url(spoken)+"/trim", {"start":result["start"],"end":result["end"],"settings":{"captions":False}}, status=202)
        spoken = wait(speech_id)
        frames_without = ffmpeg("-threads","1","-i",str(output),"-an","-f","framemd5","-")
        distinct = set(line.rsplit(b",",1)[-1] for line in frames_without.splitlines() if not line.startswith(b"#"))
        assert len(distinct) <= 2 and frames_with != frames_without
        ok("DELETE", api+"/"+speech_id)
        assert list(engine.MODELS.rglob("model.bin"))
        print("Tiny CPU INT8 word timestamps, speech scoring, content metadata and animated burn-in verified", flush=True)
    assert not state()["projects"]
    scratch = root / "isolated-temp"
    scratch.mkdir()
    (scratch / "leftover.txt").write_text("fixture")
    original_temp = engine.TEMP
    engine.TEMP = scratch
    try:
        ok("POST", "/api/clean")
        assert not list(scratch.iterdir())
    finally:
        engine.TEMP = original_temp
    assert not app.Projects().jobs
    print("Temporary cleanup and catalog persistence OK", flush=True)
finally:
    if server.projects.active:
        server.projects.stop.set()
        if server.projects.thread:
            server.projects.thread.join(12)
    for job_id in created:
        if job_id in server.projects.jobs and server.projects.active != job_id:
            server.projects.delete(server.projects.jobs[job_id])
    server.shutdown()
    server.server_close()
    # The command creates this unique fixture directory under ClipForge's temp.
    assert root.resolve().parent == engine.TEMP.resolve()
    shutil.rmtree(root)
print("All smoke stages passed", flush=True)
