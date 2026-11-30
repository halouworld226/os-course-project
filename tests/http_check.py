"""Exercise the real HTTP parser/handler against a real C++ service.

The in-memory connection avoids network policy restrictions. This does not
claim TCP or browser connectivity; http_network_check.py covers those sockets.
"""

from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from client import LocalSession, sample_ppm
from smoke import serial_reference
from web import WebApp, handler_for


class Connection:
    def __init__(self, data):
        self.input = BytesIO(data)
        self.output = BytesIO()

    def makefile(self, *_):
        return self.input

    def sendall(self, data):
        self.output.write(data)


def http(app, method, path, body=b"", cookie=None, raw_headers=None):
    headers = [f"{method} {path} HTTP/1.0", "Host: localhost"]
    if cookie:
        headers.append("Cookie: " + cookie)
    if raw_headers is None:
        headers.append(f"Content-Length: {len(body)}")
    else:
        headers.extend(raw_headers)
    connection = Connection(("\r\n".join(headers) + "\r\n\r\n").encode() + body)
    handler_for(app)(connection, ("127.0.0.1", 12345), None)
    head, payload = connection.output.getvalue().split(b"\r\n\r\n", 1)
    lines = head.decode().split("\r\n")
    code = int(lines[0].split()[1])
    response_headers = dict(line.split(": ", 1) for line in lines[1:])
    assert int(response_headers["Content-Length"]) == len(payload)
    return code, response_headers, payload


def main(executable):
    with tempfile.TemporaryDirectory(prefix="os-http-handler-") as directory:
        with LocalSession(executable, directory) as session:
            app = WebApp(session.request, directory, serialize_backend=False)
            try:
                assert http(app, "GET", "/api/jobs")[0] == 401
                cookies = {}
                for user in ("alice", "bob", "admin"):
                    code, headers, _ = http(app, "POST", "/api/login", json.dumps({"username": user, "password": "demo123"}).encode())
                    assert code == 200
                    assert "HttpOnly" in headers["Set-Cookie"] and "SameSite=Strict" in headers["Set-Cookie"]
                    cookies[user] = headers["Set-Cookie"].split(";", 1)[0]
                assert http(app, "POST", "/api/login", raw_headers=["Content-Length: nope"])[0] == 400
                assert http(app, "POST", "/api/jobs", raw_headers=["Content-Length: 16777217"])[0] == 413
                assert http(app, "POST", "/api/jobs", b"abc", cookies["alice"], ["Content-Length: 10"])[0] == 400
                code, headers, body = http(app, "GET", "/tile-state.js")
                assert code == 200 and b"TileView" in body
                source = sample_ppm()
                code, _, body = http(app, "POST", "/api/jobs?operation=invert", source, cookies["alice"])
                assert code == 202, body
                ticket = json.loads(body)["ticket"]
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    code, _, body = http(app, "GET", f"/api/jobs/{ticket}", cookie=cookies["alice"])
                    if json.loads(body)["state"] == "complete":
                        break
                    time.sleep(.02)
                assert json.loads(body)["state"] == "complete", body
                code, _, image = http(app, "GET", f"/api/jobs/{ticket}/download", cookie=cookies["alice"])
                assert code == 200 and image == serial_reference(source, "invert")
                assert http(app, "GET", f"/api/jobs/{ticket}/download", cookie=cookies["bob"])[0] == 404
                assert http(app, "POST", "/api/workers/1/terminate", cookie=cookies["bob"])[0] == 403
                assert http(app, "POST", "/api/logout", cookie=cookies["alice"])[0] == 200
                assert http(app, "GET", "/api/me", cookie=cookies["alice"])[0] == 401
            finally:
                app.close()
    print("PASS: HTTP parser, headers/cookies, malformed/truncated/oversized requests, upload/download and authorization")


if __name__ == "__main__":
    main(str(Path(sys.argv[1]).resolve()))
