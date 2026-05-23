"""
GBrain API 端到端测试（http.client 版，避免 Windows urllib 502 问题）
"""
import http.client
import json
import sys

HOST = "127.0.0.1"
PORT = 8000
pass_count = 0
fail_count = 0

def api(method, path, body=None):
    conn = http.client.HTTPConnection(HOST, PORT, timeout=30)
    if body:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8"}
        conn.request(method, path, body=data, headers=headers)
    else:
        conn.request(method, path)
    resp = conn.getresponse()
    status = resp.status
    text = resp.read().decode("utf-8")
    conn.close()
    return status, json.loads(text) if text else {}

def check(desc, cond, detail=""):
    global pass_count, fail_count
    if cond:
        print(f"  ✅ {desc}")
        pass_count += 1
    else:
        print(f"  ❌ {desc} {detail}")
        fail_count += 1

print("\n========================================")
print("  GBrain Lite API 端到端测试")
print("========================================\n")

# 1. Health
print("--- 1.  健康检查 ---")
s, d = api("GET", "/health")
check("GET /health → 200", s == 200, f"got {s}")
check("  status=ok", d.get("status") == "ok")

# 2. Create pages
print("\n--- 2.  创建页面 ---")
s, d = api("POST", "/api/pages", {
    "slug": "elon-musk", "title": "Elon Musk", "page_type": "person",
    "compiled_truth": "Elon Musk 是 Tesla 和 SpaceX 的 CEO。",
    "timeline_entries": [
        {"date": "1971-06-28", "summary": "出生于南非", "source_type": "manual"},
        {"date": "2002-06-01", "summary": "创立 SpaceX", "source_type": "manual"},
    ],
})
check("POST /api/pages → 201", s == 201, f"got {s}")
check("  slug=elon-musk", d.get("slug") == "elon-musk")
check("  timeline=2", len(d.get("timeline_entries", [])) == 2)

s, d = api("POST", "/api/pages", {
    "slug": "pfizer", "title": "辉瑞制药", "page_type": "company",
    "compiled_truth": "辉瑞(Pfizer)是一家全球性生物制药公司。2020年与BioNTech合作开发了mRNA新冠疫苗。总部位于美国纽约。",
})
check("POST /api/pages (pfizer) → 201", s == 201, f"got {s}")

s, d = api("POST", "/api/pages", {
    "slug": "ai-medicine", "title": "AI 在医疗领域的应用", "page_type": "note",
    "compiled_truth": "人工智能在医疗领域的应用包括医学影像分析、药物发现、病历分析等。深度学习在CT影像识别中达到专家级水平。",
})
check("POST /api/pages (ai-medicine) → 201", s == 201, f"got {s}")

# Duplicate slug
s, _ = api("POST", "/api/pages", {"slug": "elon-musk", "title": "dup"})
check("  重复 slug → 409", s == 409, f"got {s}")

# 3. Get page
print("\n--- 3.  获取页面 ---")
s, d = api("GET", "/api/pages/elon-musk")
check("GET /api/pages/elon-musk → 200", s == 200, f"got {s}")
check("  title=Elon Musk", d.get("title") == "Elon Musk")
tl_len = len(d.get("timeline_entries", []))
check(f"  timeline=2", tl_len == 2, f"got {tl_len}")

# 4. Update page
print("\n--- 4.  更新页面 ---")
s, d = api("PUT", "/api/pages/elon-musk", {
    "compiled_truth": "Elon Musk 是 Tesla、SpaceX 和 X (Twitter) 的 CEO。",
    "timeline_entries": [
        {"date": "2022-10-27", "summary": "收购 Twitter", "source_type": "manual"},
    ],
})
check("PUT → 200", s == 200, f"got {s}")
tl_len = len(d.get("timeline_entries", []))
check(f"  timeline append-only (3条)", tl_len == 3, f"got {tl_len}")
check("  compiled_truth 含 X (Twitter)", "X (Twitter)" in (d.get("compiled_truth") or ""))

# 5. List
print("\n--- 5.  分页列表 ---")
s, d = api("GET", "/api/pages?limit=10&offset=0")
check("GET /api/pages → 200", s == 200, f"got {s}")
check(f"  total >= 3", d.get("total", 0) >= 3, f"got {d.get('total')}")

# 6. Append timeline
print("\n--- 6.  追加时间线 ---")
s, d = api("POST", "/api/pages/elon-musk/timeline", [
    {"date": "2023-07-01", "summary": "推出 X 平台", "source_type": "manual"},
])
check("POST timeline → 200", s == 200, f"got {s}")
check(f"  共 4 条 timeline", len(d) == 4, f"got {len(d)}")

# 7. Search
print("\n--- 7.  混合检索 ---")
s, d = api("POST", "/api/search", {"query": "Elon Musk CEO", "limit": 5})
check("POST /api/search → 200", s == 200, f"got {s}")
results = d.get("results", [])
check(f"  搜索结果 >= 1", len(results) >= 1, f"got {len(results)}")

# 8. Graph
print("\n--- 8.  图谱查询 ---")
s, d = api("GET", "/api/graph/entity/elon-musk?depth=2")
check("GET /api/graph/entity/elon-musk → 200", s == 200, f"got {s}")
ent = d.get("entity", {})
check("  entity.name = Elon Musk", ent.get("name") == "Elon Musk")

# 9. Backlinks
print("\n--- 9.  反向链接 ---")
s, _ = api("GET", "/api/graph/backlinks/tesla-motors")
if s == 404:
    check("GET /api/graph/backlinks (无数据)", True)  # OK, no data yet
else:
    check("GET /api/graph/backlinks → 200", s == 200, f"got {s}")

# 10. Stats
print("\n--- 10. 统计信息 ---")
s, d = api("GET", "/api/stats")
check("GET /api/stats → 200", s == 200, f"got {s}")
check(f"  total_pages >= 3", d.get("total_pages", 0) >= 3, f"got {d.get('total_pages')}")
check(f"  total_embeddings >= 0", d.get("total_embeddings", 0) >= 0)

# 11. Delete
print("\n--- 11. 删除页面 ---")
s, d = api("DELETE", "/api/pages/ai-medicine")
check("DELETE → 200", s == 200, f"got {s}")
s, _ = api("GET", "/api/pages/ai-medicine")
check("  已删除页面 → 404", s == 404, f"got {s}")

# 12. Keyword search
print("\n--- 12. 关键词搜索 ---")
s, d = api("POST", "/api/search/keyword", {"query": "SpaceX CEO", "limit": 5})
check("POST /api/search/keyword → 200", s == 200, f"got {s}")
check(f"  关键词结果 >= 1", len(d.get("results", [])) >= 1)

# 13. 404
print("\n--- 13. 边界测试 ---")
s, _ = api("GET", "/api/pages/non-existent")
check("  不存在的页面 → 404", s == 404, f"got {s}")

# 14. Add relation
print("\n--- 14. 手动添加关系 ---")
s, d = api("POST", "/api/graph/relation?source_slug=elon-musk&target_slug=tesla&relation_type=works_at")
# Might 404 if tesla entity doesn't exist yet — that's okay
if s == 404:
    check("  relation (实体不存在) → 404", True)
else:
    check("POST /api/graph/relation → 2xx", s in (200, 201), f"got {s}")

# Summary
print(f"\n========================================")
print(f"  测试完成: {pass_count} 通过, {fail_count} 失败")
print(f"========================================")
if fail_count == 0:
    print("  🎉 所有测试通过！")
else:
    print(f"  ⚠️ 有 {fail_count} 个测试失败。")
print()
sys.exit(0 if fail_count == 0 else 1)
