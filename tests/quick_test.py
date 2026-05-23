"""Quick API smoke test"""
import urllib.request, json

BASE = "http://127.0.0.1:8000"

def req(method, path, body=None):
    url = BASE + path
    data = json.dumps(body).encode() if body else None
    r = urllib.request.Request(url, data=data, method=method,
                                headers={"Content-Type":"application/json"} if body else {})
    try:
        resp = urllib.request.urlopen(r, timeout=15)
        return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())

# Create
s, d = req("POST", "/api/pages", {"slug":"hello","title":"Hello","page_type":"note","compiled_truth":"world"})
print(f"CREATE: {s} slug={d.get('slug')}")

# Get
s, d = req("GET", "/api/pages/hello")
print(f"GET:    {s} title={d.get('title')}")

# List
s, d = req("GET", "/api/pages")
print(f"LIST:   {s} total={d.get('total')} items={len(d.get('items',[]))}")

# Stats
s, d = req("GET", "/api/stats")
print(f"STATS:  {s} pages={d.get('total_pages')}")
