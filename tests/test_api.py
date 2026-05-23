"""
GBrain API 端到端测试（urllib 版，兼容 Windows）
用法: python tests/test_api.py
"""
import json
import sys
import urllib.request
import urllib.error

BASE = "http://127.0.0.1:8000"
pass_count = 0
fail_count = 0


def api(method: str, path: str, body=None):
    """发送 HTTP 请求并返回 (status, data_dict)。"""
    url = f"{BASE}{path}"
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"Content-Type": "application/json"} if body else {},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            text = resp.read().decode()
            status = resp.status
            return status, json.loads(text) if text else {}
    except urllib.error.HTTPError as e:
        status = e.code
        text = e.read().decode()
        try:
            return status, json.loads(text) if text else {}
        except json.JSONDecodeError:
            return status, {"detail": text}
    except Exception as e:
        return 0, {"detail": str(e)}


def check(desc: str, condition, detail=""):
    global pass_count, fail_count
    if condition:
        print(f"  ✅ {desc}")
        pass_count += 1
    else:
        print(f"  ❌ {desc} {detail}")
        fail_count += 1


def main():
    global pass_count, fail_count

    print("\n========================================")
    print("  GBrain Lite API 端到端测试")
    print("========================================\n")

    # 1. 健康检查
    print("--- 1.  健康检查 ---")
    s, data = api("GET", "/health")
    check("GET /health → 200", s == 200, f"got {s}")
    check("  status=ok", data.get("status") == "ok")
    check("  version=1.0.0", data.get("version") == "1.0.0")

    # 2. 创建页面
    print("\n--- 2.  创建页面 ---")
    s, data = api("POST", "/api/pages", {
        "slug": "elon-musk",
        "title": "Elon Musk",
        "page_type": "person",
        "compiled_truth": "Elon Musk 是 Tesla 和 SpaceX 的 CEO。",
        "timeline_entries": [
            {"date": "1971-06-28", "summary": "出生于南非", "source_type": "manual"},
            {"date": "2002-06-01", "summary": "创立 SpaceX", "source_type": "manual"},
        ],
    })
    check("POST /api/pages → 201", s == 201, f"got {s}")
    check("  slug=elon-musk", data.get("slug") == "elon-musk")
    check("  timeline=2", len(data.get("timeline_entries", [])) == 2)

    # 创建第二个页面
    s, data = api("POST", "/api/pages", {
        "slug": "tesla-motors",
        "title": "Tesla Motors",
        "page_type": "company",
        "compiled_truth": "Tesla 是 Elon Musk 领导的电动汽车公司。",
    })
    check("POST /api/pages (tesla) → 201", s == 201, f"got {s}")

    # 重复 slug
    s, data = api("POST", "/api/pages", {"slug": "elon-musk", "title": "dup"})
    check("  重复 slug → 409", s == 409, f"got {s}")

    # 3. 获取页面
    print("\n--- 3.  获取页面 ---")
    s, data = api("GET", "/api/pages/elon-musk")
    check("GET /api/pages/elon-musk → 200", s == 200, f"got {s}")
    check("  title=Elon Musk", data.get("title") == "Elon Musk")
    tl_len = len(data.get("timeline_entries", []))
    check(f"  timeline=2", tl_len == 2, f"got {tl_len}")

    # 4. 更新页面
    print("\n--- 4.  更新页面 ---")
    s, data = api("PUT", "/api/pages/elon-musk", {
        "compiled_truth": "Elon Musk 是 Tesla、SpaceX 和 X (Twitter) 的 CEO。",
        "timeline_entries": [
            {"date": "2022-10-27", "summary": "收购 Twitter", "source_type": "manual"},
        ],
    })
    check("PUT → 200", s == 200, f"got {s}")
    tl_len = len(data.get("timeline_entries", []))
    check(f"  timeline append-only (3条)", tl_len == 3, f"got {tl_len}")
    check("  compiled_truth 含 X (Twitter)", "X (Twitter)" in (data.get("compiled_truth") or ""))

    # 5. 分页列表
    print("\n--- 5.  分页列表 ---")
    s, data = api("GET", "/api/pages?limit=10&offset=0")
    check("GET /api/pages → 200", s == 200, f"got {s}")
    check(f"  total >= 2", data.get("total", 0) >= 2, f"got {data.get('total')}")

    # 6. 追加时间线
    print("\n--- 6.  追加时间线 ---")
    s, data = api("POST", "/api/pages/elon-musk/timeline", [
        {"date": "2023-07-01", "summary": "推出 X 平台", "source_type": "manual"},
    ])
    check("POST timeline → 200", s == 200, f"got {s}")
    check(f"  共 4 条 timeline", len(data) == 4, f"got {len(data)}")

    # 7. 混合检索
    print("\n--- 7.  混合检索 ---")
    s, data = api("POST", "/api/search", {"query": "Elon Musk", "limit": 5})
    check("POST /api/search → 200", s == 200, f"got {s}")
    results = data.get("results", [])
    check(f"  搜索结果 >= 1 条", len(results) >= 1, f"got {len(results)}")
    slugs = [i["slug"] for i in results]
    if "elon-musk" in slugs:
        check("  elon-musk 在结果中", True)
    else:
        check(f"  elon-musk 在结果中 (实际: {slugs})", False)

    # 8. 图谱查询
    print("\n--- 8.  图谱查询 ---")
    s, data = api("GET", "/api/graph/entity/elon-musk?depth=2")
    check("GET /api/graph/entity/elon-musk → 200", s == 200, f"got {s}")
    ent = data.get("entity", {})
    check("  entity.name = Elon Musk", ent.get("name") == "Elon Musk", f"got {ent.get('name')}")

    # 9. 反向链接
    print("\n--- 9.  反向链接 ---")
    s, _ = api("GET", "/api/graph/backlinks/tesla-motors")
    check("GET /api/graph/backlinks/tesla-motors → 200", s == 200, f"got {s}")

    # 10. 统计
    print("\n--- 10. 统计信息 ---")
    s, data = api("GET", "/api/stats")
    check("GET /api/stats → 200", s == 200, f"got {s}")
    check(f"  total_pages >= 2", data.get("total_pages", 0) >= 2, f"got {data.get('total_pages')}")

    # 11. 删除页面
    print("\n--- 11. 删除页面 ---")
    s, data = api("DELETE", "/api/pages/tesla-motors")
    check("DELETE → 200", s == 200, f"got {s}")
    # 验证已删除
    s, _ = api("GET", "/api/pages/tesla-motors")
    check("  已删除页面 → 404", s == 404, f"got {s}")

    # 12. 关键词搜索
    print("\n--- 12. 关键词搜索 ---")
    s, data = api("POST", "/api/search/keyword", {"query": "SpaceX CEO", "limit": 5})
    check("POST /api/search/keyword → 200", s == 200, f"got {s}")
    check(f"  关键词搜索结果 >= 1", len(data.get("results", [])) >= 1)

    # 13. 404 测试
    print("\n--- 13. 边界测试 ---")
    s, _ = api("GET", "/api/pages/does-not-exist")
    check("  不存在的页面 → 404", s == 404, f"got {s}")

    # 14. 添加关系
    print("\n--- 14. 手动添加关系 ---")
    s, data = api("POST", "/api/graph/relation?source_slug=elon-musk&target_slug=tesla-motors&relation_type=works_at")
    check("POST /api/graph/relation → 2xx", s in (200, 201), f"got {s}")

    # 汇总
    print(f"\n========================================")
    print(f"  测试完成: {pass_count} 通过, {fail_count} 失败")
    print(f"========================================")
    if fail_count == 0:
        print("  🎉 所有测试通过！")
    else:
        print(f"  ⚠️ 有 {fail_count} 个测试失败。")
    print()

    return 0 if fail_count == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
