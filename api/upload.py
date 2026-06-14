from http.server import BaseHTTPRequestHandler
import json
from _lib import get_token, already_uploaded, create_order, json_response


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            o = json.loads(self.rfile.read(length)).get("order")
            if not o:
                return json_response(self, {"error": "No order provided."}, 400)

            token = get_token()
            label = f"{o['ship']['firstName']} {o['ship']['lastName']}".strip()

            if already_uploaded(token, o["mirakl_order"]):
                return json_response(self, {"order": o["mirakl_order"], "name": label,
                    "status": "skipped", "detail": "Already in Shopify",
                    "shopify": None, "total": o["total"]})

            data = create_order(token, o)
            r = data["data"]["orderCreate"]
            if r["userErrors"]:
                msg = "; ".join(f"{e.get('field')}: {e['message']}" for e in r["userErrors"])
                return json_response(self, {"order": o["mirakl_order"], "name": label,
                    "status": "failed", "detail": msg, "shopify": None, "total": o["total"]})

            return json_response(self, {"order": o["mirakl_order"], "name": label,
                "status": "created", "detail": "Order created",
                "shopify": r["order"]["name"], "total": o["total"]})
        except Exception as e:
            try:
                json_response(self, {"order": o.get("mirakl_order", "?"), "name": "",
                    "status": "failed", "detail": str(e)[:200], "shopify": None,
                    "total": o.get("total", 0)})
            except Exception:
                json_response(self, {"error": str(e)}, 500)
