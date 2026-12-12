import json
from http.server import BaseHTTPRequestHandler

from . import routes, static
from .errors import RequestError
from .reads import STREAM_WRITE_TIMEOUT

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

    def send_stream(self, target):
        try:
            name, after = routes.get(self.server.service, target)
        except RequestError as exc:
            self.send_bytes(exc.status, "application/json",
                           json.dumps({"error": exc.code}, ensure_ascii=False).encode("utf-8"))
            return
        subscription, resume = self.server.service.open_subscription(name, after)
        # 网络写超时由写出线程转成慢端断开；应用层 outbox 负责 256 KiB 内存界限。
        self.request.settimeout(STREAM_WRITE_TIMEOUT)
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Connection", "close")
        self.end_headers()

        def emit(raw):
            # 流响应立刻离开发送缓冲，心跳与慢端断开才可被对端及时观察。
            self.wfile.write(raw)
            self.wfile.flush()

        try:
            emit(resume)
            self.server.service.pump(subscription, emit)
        except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
            self.server.service.retire(subscription, "client_gone")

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
            self.send_bytes(status, "application/json", json.dumps(data, ensure_ascii=False).encode("utf-8"))
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            # Client departure does not cancel a write already admitted.
            return

    def do_GET(self):
        try:
            target = routes.target_for(self.path)
            if target.path.startswith("/arc/lanes/") and target.path.endswith("/stream"):
                self.send_stream(target)
                return
        except RequestError as exc:
            self.send_bytes(exc.status, "application/json",
                           json.dumps({"error": exc.code}, ensure_ascii=False).encode("utf-8"))
            return
        self.handle_operation("GET")

    def do_POST(self):
        self.handle_operation("POST")
