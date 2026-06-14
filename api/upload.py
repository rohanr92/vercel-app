from http.server import BaseHTTPRequestHandler
import json

"""Shared logic for the Mirakl -> Shopify Vercel functions."""
import os, re, csv, io, json, time
import requests

SHOP = os.environ.get("SHOPIFY_SHOP", "solomon-sage.myshopify.com")
CLIENT_ID = os.environ.get("SHOPIFY_CLIENT_ID", "")
CLIENT_SECRET = os.environ.get("SHOPIFY_CLIENT_SECRET", "")
API_VERSION = os.environ.get("SHOPIFY_API_VERSION", "2026-01")
PLACEHOLDER_EMAIL_DOMAIN = os.environ.get("PLACEHOLDER_EMAIL_DOMAIN", "marketplace.solomonandsage.com")
ORDER_TAG = os.environ.get("ORDER_TAG", "Nordstrom-Mirakl")

GRAPHQL_URL = f"https://{SHOP}/admin/api/{API_VERSION}/graphql.json"

COLUMN_ALIASES = {
    "order_number": ["Order number", "Order Number", "Commercial order line", "Order"],
    "first_name": ["Shipping address first name", "Shipping first name", "Customer first name"],
    "last_name": ["Shipping address last name", "Shipping last name", "Customer last name"],
    "company": ["Shipping address company", "Shipping company"],
    "street1": ["Shipping address street 1", "Shipping address street1", "Shipping street 1", "Shipping address 1"],
    "street2": ["Shipping address street 2", "Shipping address street2", "Shipping street 2", "Shipping address 2"],
    "zip": ["Shipping address zip", "Shipping zip", "Shipping address postcode", "Shipping postal code"],
    "city": ["Shipping address city", "Shipping city"],
    "state": ["Shipping address state", "Shipping state", "Shipping address province", "Shipping province"],
    "country": ["Shipping address country", "Shipping country"],
    "phone": ["Shipping address phone", "Shipping phone"],
    "details": ["Details", "Product", "Product title", "Offer description"],
    "offer_sku": ["Offer SKU", "Offer Sku", "SKU"],
    "store_sku": ["Store SKU", "Store Sku", "Shop SKU"],
    "quantity": ["Quantity", "Qty"],
    "unit_price": ["Unit price", "Unit Price", "Price"],
    "created": ["Date created", "Created", "Order date"],
    "deadline": ["Shipping deadline", "Ship by", "Expedition deadline"],
}


def clean(v):
    if v is None:
        return ""
    s = str(v).strip()
    return "" if s.lower() in ("null", "none", "unknown") else s


def _resolve(header_row):
    present = {h: i for i, h in enumerate(header_row) if h is not None}
    resolved = {}
    for key, aliases in COLUMN_ALIASES.items():
        resolved[key] = next((present[a] for a in aliases if a in present), None)
    missing = [r for r in ("order_number", "details", "unit_price") if resolved[r] is None]
    return resolved, missing


def parse_rows(rows):
    if not rows:
        return [], ["The file is empty."]
    resolved, missing = _resolve(rows[0])
    if missing:
        readable = {"order_number": "Order number", "details": "Details / product", "unit_price": "Unit price"}
        return [], [f"Missing required column(s): {', '.join(readable.get(m, m) for m in missing)}. Check the export format."]

    def g(r, key):
        i = resolved[key]
        return clean(r[i]) if i is not None and i < len(r) else ""

    grouped = {}
    for r in rows[1:]:
        num = g(r, "order_number")
        if not num:
            continue
        grouped.setdefault(num, []).append(r)

    parsed = []
    for num, lines in grouped.items():
        r0 = lines[0]
        country_raw = g(r0, "country")
        ship = {
            "firstName": g(r0, "first_name"), "lastName": g(r0, "last_name"),
            "company": g(r0, "company") or None,
            "address1": g(r0, "street1"), "address2": g(r0, "street2") or None,
            "zip": g(r0, "zip"), "city": g(r0, "city"), "provinceCode": g(r0, "state"),
            "countryCode": "US" if country_raw in ("USA", "US", "United States", "") else country_raw,
            "phone": g(r0, "phone") or None,
        }
        items = []
        for r in lines:
            title = re.sub(r"\s*\(Product SKU.*$", "", g(r, "details")).strip()
            try: price = float(g(r, "unit_price") or 0)
            except ValueError: price = 0.0
            try: qty = int(float(g(r, "quantity") or 1))
            except ValueError: qty = 1
            items.append({
                "title": title or "Custom item",
                "sku": g(r, "offer_sku") or g(r, "store_sku"),
                "quantity": qty,
                "priceSet": {"shopMoney": {"amount": f"{price:.2f}", "currencyCode": "USD"}},
                "requiresShipping": True, "taxable": False,
            })
        total = sum(float(i["priceSet"]["shopMoney"]["amount"]) * i["quantity"] for i in items)
        parsed.append({
            "mirakl_order": num,
            "email": f"{num.replace('-', '')}@{PLACEHOLDER_EMAIL_DOMAIN}",
            "ship": ship, "line_items": items,
            "created": g(r0, "created"), "ship_deadline": g(r0, "deadline"), "total": total,
        })
    return parsed, []


def read_bytes(filename, data):
    ext = os.path.splitext(filename)[1].lower()
    if ext in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True)
        return list(wb.active.values)
    elif ext == ".csv":
        text = data.decode("utf-8-sig", errors="replace")
        return [tuple(row) for row in csv.reader(io.StringIO(text))]
    raise ValueError("Unsupported file type. Upload a .xlsx or .csv export.")


# ---------- Shopify ----------
def get_token(retries=5):
    last = None
    for attempt in range(retries):
        try:
            resp = requests.post(
                f"https://{SHOP}/admin/oauth/access_token",
                headers={"Content-Type": "application/x-www-form-urlencoded", "Connection": "close"},
                data={"grant_type": "client_credentials", "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET},
                timeout=20)
            if not resp.ok:
                raise RuntimeError(f"Token error {resp.status_code}: {resp.text[:200]}")
            return resp.json()["access_token"]
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            last = e; time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Could not reach Shopify: {last}")


def gql(token, query, variables=None, retries=5):
    last = None
    for attempt in range(retries):
        try:
            resp = requests.post(GRAPHQL_URL,
                headers={"Content-Type": "application/json", "X-Shopify-Access-Token": token, "Connection": "close"},
                json={"query": query, "variables": variables or {}}, timeout=30)
            if resp.status_code == 429 or resp.status_code >= 500:
                time.sleep(1.5 * (attempt + 1)); continue
            return resp.json()
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout,
                requests.exceptions.ChunkedEncodingError) as e:
            last = e; time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Network failed: {last}")


def already_uploaded(token, mirakl_order):
    q = """query($q: String!){ orders(first:10, query:$q){ edges{ node{ id name cancelledAt } } } }"""
    data = gql(token, q, {"q": f"tag:'{mirakl_order}'"})
    try:
        return any(e["node"]["cancelledAt"] is None for e in data["data"]["orders"]["edges"])
    except (KeyError, TypeError):
        return False


ORDER_CREATE = """
mutation orderCreate($order: OrderCreateOrderInput!, $options: OrderCreateOptionsInput){
  orderCreate(order:$order, options:$options){ order{ id name } userErrors{ field message } }
}"""


def create_order(token, o):
    order_input = {
        "currency": "USD", "email": o["email"], "lineItems": o["line_items"],
        "shippingAddress": o["ship"], "billingAddress": o["ship"],
        "tags": [ORDER_TAG, o["mirakl_order"]],
        "note": f"Mirakl order {o['mirakl_order']} | Created {o['created']} | Ship by {o['ship_deadline']}",
        "customAttributes": [{"key": "mirakl_order_number", "value": o["mirakl_order"]}],
        "shippingLines": [{"title": "Standard", "priceSet": {"shopMoney": {"amount": "0.00", "currencyCode": "USD"}}}],
        "transactions": [{"kind": "SALE", "status": "SUCCESS",
            "amountSet": {"shopMoney": {"amount": f"{o['total']:.2f}", "currencyCode": "USD"}},
            "gateway": "Nordstrom Mirakl"}],
    }
    options = {"sendReceipt": False, "sendFulfillmentReceipt": False, "inventoryBehaviour": "BYPASS"}
    return gql(token, ORDER_CREATE, {"order": order_input, "options": options})


# ---------- history (Upstash Redis REST) ----------
def _redis_cfg():
    url = os.environ.get("KV_REST_API_URL") or os.environ.get("UPSTASH_REDIS_REST_URL")
    tok = os.environ.get("KV_REST_API_TOKEN") or os.environ.get("UPSTASH_REDIS_REST_TOKEN")
    return url, tok


def history_get():
    url, tok = _redis_cfg()
    if not url:
        return []
    try:
        r = requests.get(f"{url}/get/history",
                         headers={"Authorization": f"Bearer {tok}"}, timeout=10)
        val = r.json().get("result")
        return json.loads(val) if val else []
    except Exception:
        return []


def history_save(entry):
    url, tok = _redis_cfg()
    if not url:
        return
    try:
        hist = history_get()
        hist.insert(0, entry)
        hist = hist[:200]
        requests.post(f"{url}/set/history",
                      headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                      data=json.dumps(json.dumps(hist)), timeout=10)
    except Exception:
        pass


def json_response(handler, obj, status=200):
    body = json.dumps(obj).encode()
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)



class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        o = None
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
