"""A video bigger than one upload chunk must reach YouTube.

YouTube answers every chunk of a resumable upload but the last with 308 "Resume
Incomplete". httplib2 counts 308 among its redirects, and the Http the uploader
builds by hand (for its socket timeout) never took 308 back out the way
googleapiclient's own build_http() does — so the first chunk of anything over
MediaFileUpload's 100 MB default died with "Redirected but the response is
missing a Location: header". Match reels fit in one chunk and never saw it;
round recaps did not, and seven of them failed that way from mid-October, each
one retried every minute.
"""

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from pipeline.publishers import _timed_http


class _Creds:
    """Just enough of google-auth's Credentials for AuthorizedHttp to sign."""

    token, valid, expired = "t", True, False

    def before_request(self, request, method, url, headers):
        headers["authorization"] = "Bearer t"

    def apply(self, headers, token=None):
        headers["authorization"] = "Bearer t"


class _ResumeIncomplete(BaseHTTPRequestHandler):
    """Answers a chunk the way YouTube does mid-upload: 308, a Range, no Location."""

    def do_PUT(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.send_response(308)
        self.send_header("Range", "bytes=0-99")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


def test_308_is_not_followed_as_a_redirect():
    http = _timed_http(_Creds()).http
    assert 308 not in http.redirect_codes
    assert 301 in http.redirect_codes       # real redirects are still followed


def test_a_mid_upload_chunk_reply_reaches_the_uploader():
    server = HTTPServer(("127.0.0.1", 0), _ResumeIncomplete)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        resp, _ = _timed_http(_Creds()).request(
            f"http://127.0.0.1:{server.server_port}/upload", "PUT", body=b"x" * 100)
    finally:
        server.shutdown()
    assert resp.status == 308
    assert resp["range"] == "bytes=0-99"
