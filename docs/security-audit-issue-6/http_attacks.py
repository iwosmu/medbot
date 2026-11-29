"""Guard / CSRF / proxy checks on an app of our own (TestClient). No provider, no keychain, no MediaMTX."""
import sys, time
from pathlib import Path
import httpx
from fastapi.testclient import TestClient
from medbot import voice
from medbot.voice import stt, tts, dialogue
from medbot.app import create_app
from medbot.lite3 import FullStick, Lite3Link

stt.make_provider = lambda: None          # never the keychain, never Gradium
tts.make_voice = lambda: None
dialogue.make_dialogue = lambda language="en": dialogue.Script()
stt.find_key = lambda *a, **k: None

seen = []
def fake(request):
    seen.append(request)
    p = request.url.path
    if p.startswith("/v3/"):
        return httpx.Response(404, json={})
    if request.method == "POST":
        return httpx.Response(201, content=b"v=0", headers={"content-type": "application/sdp", "location": f"http://evil.example/x/../../v3/config/{p}/SESSION1?a=b"})
    return httpx.Response(204)
real = httpx.AsyncClient
voice.httpx.AsyncClient = lambda **kw: real(transport=httpx.MockTransport(fake), **kw)
import medbot.video as video
video.WHEP = "http://127.0.0.1:9/cam/whep"

link = Lite3Link("127.0.0.1", 9, FullStick(), auto_mode=False, insecure=True)
app = create_app(link, "rtsp://127.0.0.1:1/x", 8000, spawn_video=False, data_dir=Path(sys.argv[1]))
H = {"host": "127.0.0.1:8000"}
with TestClient(app, base_url="http://127.0.0.1:8000") as c:
    t = app.state.transcripts
    print("== CSRF: POSTs a foreign page can send")
    for name, hdr in (("Origin: https://evil.example, text/plain", {"origin": "https://evil.example", "content-type": "text/plain"}),
                      ("Origin: null", {"origin": "null", "content-type": "text/plain"}),
                      ("Origin: http://localhost:3000", {"origin": "http://localhost:3000", "content-type": "text/plain"}),
                      ("Host: evil.example (DNS rebinding), no Origin", {"host": "evil.example:8000"})):
        for path in ("/voice/operator/transcript", "/voice/operator/handover", "/voice/operator/take", "/voice/operator/talk", "/voice/phone/talk"):
            r = c.post(path, content=b'{"on":true}', headers={**H, **hdr})
            print(f"  {name:48s} POST {path:28s} -> {r.status_code}")
    print("   transcripts.on after all that:", t.on, "| requests that reached MediaMTX:", len(seen))

    print("== cross-site GET with no Origin (an <img> or a link on another site)")
    t._operator_at = 0.0
    r = c.get("/voice/operator/transcript", headers={**H, "sec-fetch-site": "cross-site", "sec-fetch-mode": "no-cors", "sec-fetch-dest": "image"})
    print("  GET /voice/operator/transcript ->", r.status_code, "| _operator_at reset to now:", abs(t._operator_at - time.time()) < 2, "| cache-control:", r.headers.get("cache-control"), "| corp:", r.headers.get("cross-origin-resource-policy"))
    for path in ("/api/voice", "/api/finds", "/voice/phone", "/voice"):
        r = c.get(path, headers={**H, "sec-fetch-site": "cross-site"}, follow_redirects=False)
        print(f"  GET {path} -> {r.status_code}")

    print("== every voice / find route without the right Host")
    for route in app.routes:
        p = getattr(route, "path", "")
        if p.startswith("/voice") or p.startswith("/api/voice") or p.startswith("/api/finds"):
            for m in sorted(route.methods - {"HEAD"}):
                url = p.replace("{end}", "operator").replace("{way}", "listen").replace("{session}", "abc").replace("{find_id}", "0b0b7e0c-6f0a-4c59-8d5e-1c1f0e2a9a11").replace("{name}", "p1.jpg")
                r = c.request(m, url, headers={"host": "evil.example"}, content=b'{"on":false}', follow_redirects=False)
                print(f"  {m:6s} {p:36s} wrong Host -> {r.status_code}")

    print("== proxy steering")
    seen.clear()
    for m, url in (("POST", "/voice/operator/..%2F..%2Fv3%2Fconfig"), ("POST", "/voice/phone/watch"), ("POST", "/voice/operator/cam"), ("POST", "/voice/OPERATOR/talk"),
                   ("DELETE", "/voice/operator/listen/..%2F..%2Fcam"), ("DELETE", "/voice/operator/listen/a%0d%0aX-Evil:1"), ("PATCH", "/voice/operator/listen/abc%3Fx=1"),
                   ("DELETE", "/voice/operator/listen/abc%23"), ("DELETE", "/voice/operator/listen/abc%0a"), ("DELETE", "/voice/operator/listen/" + "a" * 65), ("DELETE", "/voice/operator/listen/ok-1")):
        n = len(seen)
        r = c.request(m, url, headers={**H, "content-type": "application/sdp", "if-match": "*", "x-forwarded-for": "1.2.3.4", "authorization": "Basic eA=="}, content=b"v=0")
        went = [f"{q.method} {q.url} hdrs={sorted(k for k in q.headers if k not in ('host','accept','accept-encoding','connection','user-agent','content-length'))}" for q in seen[n:]]
        print(f"  {m:6s} {url[:60]!r:64s} -> {r.status_code} {went}")
    r = c.post("/voice/operator/listen", headers={**H, "content-type": "application/sdp"}, content=b"v=0")
    print("  hostile Location from upstream becomes:", r.headers.get("location"))
    r = c.post("/voice/operator/handover", headers={**H, "content-type": "application/json"}, content=b'{"on": 1}')
    print("  handover with on=1 ->", r.status_code, r.text[:80])
    r = c.post("/voice/operator/handover", headers=H, content=b"[" * 60000)
    print("  handover with 60000-deep JSON ->", r.status_code, r.text[:80])
