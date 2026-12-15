"""Offline checks, no Instagram and no GPU: .venv/bin/python tests/test_reelscribe.py"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import reelscribe as api  # noqa: E402


def refused(body):
    try:
        api.parse_request(body)
    except api.ApiError as e:
        return e.status == 400
    return False


def test_input():
    ok = lambda url, **kw: api.parse_request(json.dumps({"url": url, **kw}))
    assert ok("https://www.instagram.com/reel/Dfm3zUdHNBs/") == ("Dfm3zUdHNBs", "auto")
    assert ok("https://instagram.com/reels/Dfm3zUdHNBs", lang="hi") == ("Dfm3zUdHNBs", "hi")
    assert ok("https://instagram.com/reel/Dfm3zUdHNBs/", lang="hinglish")[1] == "hinglish"
    assert ok("https://www.instagram.com/p/Dfm3zUdHNBs/?igsh=abc%3D") == ("Dfm3zUdHNBs", "auto")
    for url in ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "https://m.youtube.com/watch?app=x&v=dQw4w9WgXcQ&t=5s",
                "https://youtu.be/dQw4w9WgXcQ?si=abc", "https://youtube.com/shorts/dQw4w9WgXcQ"):
        assert ok(url) == ("yt.dQw4w9WgXcQ", "auto"), url
    assert api.page_url("yt.dQw4w9WgXcQ") == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    for url in ("https://evil.com/reel/x", "https://instagram.com.evil.com/reel/x", "https://evil.com/reel/Dfm3zUdHNBs",
                "https://instagram.com.evil.com/reel/Dfm3zUdHNBs", "https://www.youtube.com.evil.com/watch?v=dQw4w9WgXcQ",
                "https://evil.com/watch?v=dQw4w9WgXcQ", "https://www.youtube.com/watch?v=short", "https://www.youtube.com/",
                "https://www.youtube.com/watch?v=dQw4w9WgXcQtoolong", "https://www.youtube.com/playlist?list=PL$(id)",
                "https://evil.com/playlist?list=PL123456789ab", "https://www.youtube.com/playlist?list=PL123456789ab\n",
                "https://youtu.be@evil.com/dQw4w9WgXcQ", "https://youtu.be/dQw4w9WgXcQ\n", "https://youtu.be/$(id)aaaaaa",
                "file:///etc/passwd", "http://www.instagram.com/reel/Dfm3zUdHNBs/",
                "https://www.instagram.com@evil.com/reel/Dfm3zUdHNBs/", "https://www.instagram.com/reel/../../x",
                "https://www.instagram.com/reel/Dfm3zUdHNBs/../x", "https://www.instagram.com/reel/Dfm3zUdHNBs\n",
                "https://www.instagram.com/reel/$(id)aaa/", " https://www.instagram.com/reel/Dfm3zUdHNBs", "", None, 5, []):
        assert refused(json.dumps({"url": url})), url
    good = "https://www.instagram.com/reel/Dfm3zUdHNBs/"
    for lang in ("../x", "xx", "", None, ["en"]):
        assert refused(json.dumps({"url": good, "lang": lang})), lang
    for body in (b"", b"[]", b"5", b"{", b"\xff", b"{}"):
        assert refused(body), body


def test_playlist():
    parse = lambda url, want: api.parse_request(json.dumps({"url": url}), want)[0]
    both = "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL123456789ab&index=2"
    assert parse(both, False) == "yt.dQw4w9WgXcQ" and parse(both, True) == "list.PL123456789ab"
    assert parse("https://youtu.be/dQw4w9WgXcQ?list=PL123456789ab", True) == "list.PL123456789ab"
    assert parse("https://www.youtube.com/playlist?list=PL123456789ab&si=x", False) == "list.PL123456789ab"
    entry = lambda **kw: {"id": "dQw4w9WgXcQ", "title": "T", "duration": 60, **kw}
    got = api.playlist_json({"title": "P", "playlist_count": 70, "entries": [
        entry(), entry(duration=7201), entry(title="[Private video]", duration=None), entry(live_status="is_live")]})
    assert [v["ok"] for v in got["videos"]] == [True, False, False, False] and got["more"] and got["count"] == 70
    assert got["videos"][0]["url"] == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert api.download_error("ERROR: YouTube said: The playlist does not exist.", True).status == 422
    real_run, api.run = api.run, lambda args, deadline: (0, json.dumps({"title": "P", "entries": [entry()]}), "")
    try:
        assert api.get_playlist("list.PL123456789ab")["count"] == 1
    finally:
        api.run = real_run


def test_lines():
    w = lambda t, a: {"start": a, "end": a + 0.4, "text": t}
    words = [w(" Agar", 0), w(" aap", 0.5)] + [w(" apka", 1 + i / 2) for i in range(30)] + [w(" nan", 20), w(" ok.", 21)]
    kept = api.drop_loops(words)
    assert [x["text"] for x in kept] == [" Agar", " aap", " apka", " apka", " ok."], kept
    assert [x["text"] for x in api.drop_loops([w(" no", 0), w(" no", 1), w(" no", 2)])] == [" no"] * 3
    lines = api.to_lines([w(" Hello", 0), w(" there.", 1), w(" Next", 2), w(" one", 3), w(" goes", 6.5)])
    assert [(l["start"], l["text"]) for l in lines] == [(0, "Hello there."), (2, "Next one"), (6.5, "goes")], lines


def test_detect_language():
    """Long audio: the whole video decides, not its intro. Pieces without speech are skipped."""
    class Model:
        def detect_language(self, audio, vad_filter):
            if audio[0] == 0:
                raise ValueError("no speech")
            best, other = ("cy", "en") if audio[0] == 1 else ("en", "cy")
            return best, 0.9, [(best, 0.9), (other, 0.1)]
    minute = 60 * 100  # rate 100 keeps the lists small
    assert api.detect_language(Model(), [1] * minute, rate=100) == "cy"
    assert api.detect_language(Model(), [1] * 4 * minute + [0] * 4 * minute + [2] * 12 * minute, rate=100) == "en"


def test_errors():
    status = lambda text: api.download_error(text).status
    assert status("[instagram] X does not pass filter (duration<=?180), skipping ..") == 413
    assert status("File is larger than max-filesize (200 bytes > 100 bytes). Aborting.") == 413
    assert status("ERROR: Requested content is not available, rate-limit reached or login required") == 422
    assert status("ERROR: Unable to download webpage: Temporary failure in name resolution") == 502
    assert status("ERROR: [download] Got error: HTTP Error 500. dash-1143084041803429v") == 502  # ids hold 401, 429
    assert status("ERROR: unable to download video data: HTTP Error 403: Forbidden") == 422
    youtube = lambda text: api.download_error(text, True).status
    assert youtube("ERROR: [youtube] X: Sign in to confirm you're not a bot. Use --cookies") == 422
    assert youtube("ERROR: [youtube] X: Private video. Sign in if you've been granted access") == 422
    assert youtube("ERROR: [youtube] X: This video is unavailable") == 422
    assert youtube("ERROR: unable to download video data: HTTP Error 403: Forbidden") == 502
    assert "bigger than 500 MB" in api.download_error("File is larger than max-filesize", True).message
    assert "2 hours" in api.download_error("X does not pass filter", True).message
    assert youtube("[download] X does not pass filter (duration<=?1800 & !is_live), skipping ..") == 413


def test_download_fallback():
    """When the first format fails at Instagram's end, the next one is tried; a login wall is not retried."""
    real_run, calls = api.run, []

    def fake_run(args, deadline, cwd):
        fmt = args[args.index("-f") + 1]
        calls.append(fmt)
        if fmt == api.FORMATS[0]:
            (cwd / "video.mp4.part").write_text("cut off")
            return 1, "", "ERROR: [download] Got error: HTTP Error 500: Internal Server Error"
        (cwd / "video.mp4").write_text("video")
        (cwd / "video.info.json").write_text('{"duration": 5}')
        return 0, "", ""
    try:
        api.run = fake_run
        with tempfile.TemporaryDirectory() as tmp:
            video, info = api.download("CODE1", Path(tmp), time.monotonic() + 60)
            assert video.name == "video.mp4" and info["duration"] == 5 and calls == list(api.FORMATS)
            assert not list(Path(tmp).glob("*.part"))
        calls.clear()
        api.run = lambda args, deadline, cwd: (calls.append(1), (1, "", "ERROR: login required"))[1]
        with tempfile.TemporaryDirectory() as tmp:
            try:
                api.download("CODE1", Path(tmp), time.monotonic() + 60)
                raise AssertionError("no error")
            except api.ApiError as e:
                assert e.status == 422 and calls == [1]
    finally:
        api.run = real_run


def test_process():
    """A video without sound, shorter and longer than one 2 s step, gives a complete zip."""
    for seconds, count in ((1, 1), (9, None)):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=d={seconds}:s=360x640:r=30",
                            "-pix_fmt", "yuv420p", str(tmp / "v.mp4")], check=True)
            out, device = api.process(tmp / "v.mp4", {}, "CODE1", "auto", tmp, time.monotonic() + 100)
            z = zipfile.ZipFile(out)
            assert {"README.txt", "transcript.txt", "transcript.json", "meta.json", "contact_sheet.jpg",
                    "frames/f_01.jpg"} <= set(z.namelist())
            assert z.read("transcript.txt") == b"language: none\n(no speech)\n" and device == "none"
            frames = [n for n in z.namelist() if n.startswith("frames/")]
            assert len(frames) == count if count else 4 <= len(frames) <= 5, frames


def test_long_youtube():
    """A long landscape video gets evenly spaced frames over its whole length; Instagram keeps its 3 minute limit."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=600:s=640x360:r=2",
                        "-pix_fmt", "yuv420p", str(tmp / "v.mp4")], check=True)
        try:
            api.process(tmp / "v.mp4", {}, "CODE1", "auto", tmp, time.monotonic() + 100)
            raise AssertionError("too long for Instagram")
        except api.ApiError as e:
            assert e.status == 413
        out, _ = api.process(tmp / "v.mp4", {"title": "T"}, "yt.dQw4w9WgXcQ", "auto", tmp, time.monotonic() + 100)
        z = zipfile.ZipFile(out)
        meta = json.loads(z.read("meta.json"))
        frames = [n for n in z.namelist() if n.startswith("frames/")]
        assert meta["frame_every_seconds"] == 7 and 84 <= len(frames) <= 90, (meta, len(frames))
        assert meta["shortcode"] == "dQw4w9WgXcQ" and meta["title"] == "T" and "youtube.com" in meta["url"]
        assert "every 7 seconds. f_01 is from about second 3.5" in z.read("README.txt").decode()


def test_playlist_refused():
    """A playlist disguised as a video must not make ffmpeg open other files."""
    with tempfile.TemporaryDirectory() as tmp:
        bad = Path(tmp) / "v.mp4"
        bad.write_text("#EXTM3U\n#EXTINF:1,\nfile:///etc/passwd\n#EXT-X-ENDLIST\n")
        assert api.run(api.media("ffprobe", "-show_format", bad), time.monotonic() + 20)[0] != 0


def test_timeout_kills_children():
    start = time.monotonic()
    try:
        api.run(["sh", "-c", "sleep 30 & wait"], time.monotonic() + 0.5)
        raise AssertionError("no timeout")
    except api.ApiError as e:
        assert e.status == 504 and time.monotonic() - start < 10


def test_connection_cap():
    import socket
    server = api.Server(("127.0.0.1", 0), api.Handler)
    server.max_connections = 3
    server.slots = threading.BoundedSemaphore(3)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/health"
    idle = [socket.create_connection(server.server_address) for _ in range(3)]  # slow clients hold every slot
    time.sleep(0.3)
    try:
        urllib.request.urlopen(url, timeout=5)
        raise AssertionError("a 4th connection got through")
    except (urllib.error.URLError, ConnectionError, OSError):
        pass
    for s in idle:
        s.close()
    time.sleep(0.5)
    assert json.load(urllib.request.urlopen(url, timeout=5))["ok"]  # slots come back
    server.shutdown()


def test_http():
    """Token, cache, cache expiry, one at a time, queue limit."""
    with tempfile.TemporaryDirectory() as tmp:
        api.CACHE = api.WORK = Path(tmp)
        api.Handler.token = b"t" * 30
        api.Handler.log_message = lambda *a: None
        gate, running, peak = threading.Event(), [], []

        def fake_download(code, work, deadline):
            running.append(code)
            peak.append(len(running))
            gate.wait(20)
            return None, None

        def fake_process(video, info, code, lang, work, deadline):
            running.remove(code)
            (work / "z").write_bytes(b"zip " + code.encode())
            return work / "z", "none"
        api.download, api.process = fake_download, fake_process
        server = ThreadingHTTPServer(("127.0.0.1", 0), api.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"

        def post(code, token="t" * 30, path="/v1/reel", link="https://instagram.com/reel/"):
            req = urllib.request.Request(base + path, headers={"Authorization": f"Bearer {token}"},
                                         data=json.dumps({"url": link + code}).encode())
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    return r.status, r.read(), r.headers
            except urllib.error.HTTPError as e:
                return e.code, e.read(), e.headers

        assert post("AAAAA", "wrong")[0] == 401 and post("AAAAA", "")[0] == 401
        results = []
        threads = [threading.Thread(target=lambda c=f"CODE{i}": results.append(post(c))) for i in range(6)]
        [t.start() for t in threads]
        until = time.monotonic() + 10
        while api.jobs < 6 and time.monotonic() < until:
            time.sleep(0.05)
        assert json.load(urllib.request.urlopen(f"{base}/health")) == {"ok": True, "queue": 6}
        status, _, headers = post("CODE9")  # 1 running + 5 waiting: full
        assert status == 429 and headers["Retry-After"]
        gate.set()
        [t.join() for t in threads]
        assert [r[0] for r in results] == [200] * 6 and max(peak) == 1 and api.jobs == 0

        count = len(peak)
        status, body, headers = post("CODE1")
        assert (status, body, len(peak)) == (200, b"zip CODE1", count)  # from the cache
        assert "CODE1_reel.zip" in headers["Content-Disposition"]
        youtube = {"code": "dQw4w9WgXcQ", "link": "https://youtu.be/"}
        status, body, _ = post(**youtube)  # each API points to the other for the wrong kind of link
        assert status == 400 and json.loads(body)["error"] == "use_video_api" and b"POST /v1/video" in body
        status, body, _ = post("CODE1", path="/v1/video")
        assert status == 400 and json.loads(body)["error"] == "use_reel_api" and b"POST /v1/reel" in body
        assert post(**youtube, path="/v1/video", token="wrong")[0] == 401
        playlist = {"code": "PL123456789ab", "link": "https://www.youtube.com/playlist?list="}
        for path in ("/v1/reel", "/v1/video"):
            status, body, _ = post(**playlist, path=path)
            assert status == 400 and json.loads(body)["error"] == "use_playlist_api", body
        assert json.loads(post(**youtube, path="/v1/playlist")[1])["error"] == "use_video_api"
        assert post(**playlist, path="/v1/playlist", token="wrong")[0] == 401
        api.get_playlist = lambda code: {"code": code}
        status, body, _ = post(**playlist, path="/v1/playlist")
        assert (status, json.loads(body)) == (200, {"code": "list.PL123456789ab"})
        status, body, headers = post(**youtube, path="/v1/video")
        assert (status, body) == (200, b"zip yt.dQw4w9WgXcQ")
        assert 'filename="dQw4w9WgXcQ_video.zip"' in headers["Content-Disposition"]
        old = time.time() - api.CACHE_SECONDS - 10
        os.utime(Path(tmp) / "CODE1.auto.zip", (old, old))
        api.clean_cache()
        assert not (Path(tmp) / "CODE1.auto.zip").exists() and (Path(tmp) / "CODE2.auto.zip").exists()
        server.shutdown()


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("ok", name)
