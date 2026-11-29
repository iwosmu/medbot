"""A source over TLS (https, rtsps) is opened only when its certificate checks out.

FFmpeg does not check a certificate unless it is told to. Without the check, a
machine in the middle could hand assess its own video of a "casualty".
"""

import functools
import http.server
import shutil
import ssl
import subprocess
import threading

import pytest

from assess.frames import open_options, read_frames


def test_tls_sources_are_opened_with_the_certificate_checked():
    assert open_options("https://cam.example/live.m3u8") == {"tls_verify": "1"}
    assert open_options("RTSPS://cam.example:322/live") == {"rtsp_transport": "tcp", "tls_verify": "1"}
    assert open_options("rtsp://127.0.0.1:8554/phone") == {"rtsp_transport": "tcp"}  # the demo's loopback stream: as before
    assert open_options("media/clip.webm") == {}


@pytest.fixture
def https_with_unknown_certificate(tmp_path, video):
    """A local HTTPS server with a self-signed certificate nobody trusts, serving a real video."""
    if shutil.which("openssl") is None:
        pytest.skip("needs the openssl command")
    key, cert = tmp_path / "key.pem", tmp_path / "cert.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-keyout", str(key), "-out", str(cert),
         "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1,DNS:localhost"],
        check=True, capture_output=True,
    )  # fmt: skip

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(video.parent)))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"https://127.0.0.1:{server.server_address[1]}/{video.name}?token=hunter2"
    server.shutdown()
    server.server_close()


def test_a_server_with_an_untrusted_certificate_is_refused(https_with_unknown_certificate):
    # Before the fix, read_frames read this video and yielded its frames.
    with pytest.raises(OSError, match="certificate") as caught:
        next(read_frames(https_with_unknown_certificate, max_frames=1, open_timeout_s=5, read_timeout_s=5))
    assert "hunter2" not in str(caught.value)
