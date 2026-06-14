from http.server import BaseHTTPRequestHandler
import json, base64
from _lib import read_bytes, parse_rows, json_response


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length)
            payload = json.loads(raw)
            filename = payload.get("filename", "upload.xlsx")
            data = base64.b64decode(payload.get("data_b64", ""))
            rows = read_bytes(filename, data)
            orders, warnings = parse_rows(rows)
            json_response(self, {
                "orders": orders, "warnings": warnings,
                "count": len(orders),
                "line_count": sum(len(o["line_items"]) for o in orders),
            })
        except Exception as e:
            json_response(self, {"error": str(e)}, 400)
