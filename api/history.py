from http.server import BaseHTTPRequestHandler
import json
from _lib import history_get, history_save, json_response


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        json_response(self, history_get())

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            entry = json.loads(self.rfile.read(length)).get("entry")
            if entry:
                history_save(entry)
            json_response(self, {"ok": True})
        except Exception as e:
            json_response(self, {"error": str(e)}, 400)