import json
from http.server import BaseHTTPRequestHandler

from . import routes, static
from .errors import RequestError

MAX_BODY = 16_384


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate JSON member")
    return result


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def log_message(self, *_args):
        pass

    def send_bytes(self, status, mime, raw):
        self.send_response(status)
        self.send_header("Content-Type", f"{mime}; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(raw)

    def read_body(self):
        sizes = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(sizes) != 1:
            raise RequestError(400, "invalid_length")
        size = sizes[0]
        if not size.isascii() or not size.isdecimal() or len(size) > 6:
            raise RequestError(400, "invalid_length")
        length = int(size)
        if length > MAX_BODY:
            raise RequestError(413, "body_too_large")
        if self.headers.get_content_type() != "application/json":
            raise RequestError(415, "expected_json")
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("short body")
            return json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
        except TimeoutError as exc:
            raise RequestError(408, "body_timeout") from exc
        except (ValueError, RecursionError) as exc:
            raise RequestError(400, "invalid_json") from exc

    def handle_operation(self, method):
        try:
            try:
                target = routes.target_for(self.path)
                if method == "GET":
                    asset = static.resolve(target.path)
                    if asset is not None:
                        mime, raw = asset
                        self.send_bytes(200, mime, raw)
                        return
                    status, data = routes.get(self.server.service, target)
                else:
                    status, data = routes.post(self.server.service, target, self.read_body())
            except RequestError as exc:
                status, data = exc.status, {"error": exc.code}
                if exc.extra:
                    data.update(exc.extra)
            self.send_bytes(status, "application/json", json.dumps(data, ensure_ascii=False).encode("utf-8"))
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            # Client departure does not cancel a write already admitted.
            return

    def do_GET(self):
        self.handle_operation("GET")

    def do_POST(self):
        self.handle_operation("POST")
