from http.server import HTTPServer
from socketserver import ThreadingMixIn

from .httpio import Handler


class Server(ThreadingMixIn, HTTPServer):
    request_queue_size = 96

    def __init__(self, address, service):
        self.service = service
        super().__init__(address, Handler)
