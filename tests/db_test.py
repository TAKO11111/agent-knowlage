"""验证数据库持久化修复"""
import urllib.request, json

def api(method, path, body=None):
    url = f"http://127.0.0.1:8000{path}"
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(url, data=data, method=method,
        headers={"Content-Type":"application/json"} if body else {})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())

# 1. 创建
s, d = api("POST", "/api/pages", {"slug":"hello","title":"Hello","page_type":"note","compiled_truth":"world"})
print(f"POST: {s} slug={d.get('slug')}")

# 2. 获取
s, d = api("GET", "/api/pages/hello")
print(f"GET:  {s} title={d.get('title')}")

# 3. 统计
s, d = api("GET", "/api/stats")
print(f"STATS: {s} pages={d.get('total_pages')}")
