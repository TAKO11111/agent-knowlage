"""验证图谱和搜索效果"""
import http.client, json

HOST = "127.0.0.1"
PORT = 8000

def api(m, p, b=None):
    c = http.client.HTTPConnection(HOST, PORT, timeout=30)
    if b:
        d = json.dumps(b, ensure_ascii=False).encode("utf-8")
        c.request(m, p, d, {"Content-Type": "application/json; charset=utf-8"})
    else:
        c.request(m, p)
    r = c.getresponse()
    t = r.read().decode("utf-8")
    c.close()
    return r.status, json.loads(t) if t else {}

# 1. 验证蚂蚁集团的图谱
print("=" * 60)
print("  蚂蚁集团知识图谱")
print("=" * 60)
s, d = api("GET", "/api/graph/entity/ant-group?depth=2")
e = d.get("entity", {})
print(f"实体: {e.get('name')} ({e.get('entity_type')})")
print(f"出边: {len(d.get('outgoing', []))} 条")
for o in d.get("outgoing", []):
    print(f"  → {o['name']} [{o['relation_type']}] (depth={o['depth']})")
print(f"入边: {len(d.get('incoming', []))} 条")
for i in d.get("incoming", []):
    print(f"  ← {i['name']} [{i['relation_type']}]")

# 2. 混合搜索测试
print("\n" + "=" * 60)
print("  混合检索演示")
print("=" * 60)

tests = [
    "mRNA 疫苗 公司",
    "区块链 金融 投资",
    "AI 药物 发现",
    "谁投资了蚂蚁集团",
]

for q in tests:
    s, d = api("POST", "/api/search", {"query": q, "limit": 5})
    results = d.get("results", [])
    print(f"\n🔍 查询: \"{q}\" → {len(results)} 条结果")
    for r in results:
        print(f"  [{r['score']:.4f}] {r['title']} ({r['match_type']})")

# 3. 关键词搜索对比
print("\n" + "=" * 60)
print("  关键词搜索对比（无语义理解）")
print("=" * 60)
q = "投资公司"
s, d = api("POST", "/api/search/keyword", {"query": q, "limit": 5})
results = d.get("results", [])
print(f"🔍 关键词 \"{q}\" → {len(results)} 条")
for r in results:
    print(f"  [{r['score']:.4f}] {r['title']}")

# 混合搜索同查询
s, d = api("POST", "/api/search", {"query": q, "limit": 5})
results = d.get("results", [])
print(f"\n🔍 混合搜索 \"{q}\" → {len(results)} 条")
for r in results:
    print(f"  [{r['score']:.4f}] {r['title']} ({r['match_type']})")

# 4. 统计
print("\n" + "=" * 60)
print("  数据库统计")
print("=" * 60)
s, d = api("GET", "/api/stats")
print(f"pages={d['total_pages']}, entities={d['total_entities']}, "
      f"relations={d['total_relations']}, embeddings={d['total_embeddings']}")
print(f"页面类型: {d['pages_by_type']}")
print(f"关系类型: {d['relations_by_type']}")
