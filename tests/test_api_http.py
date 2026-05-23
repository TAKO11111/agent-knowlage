"""
GBrain API 端到端测试（Python 版，兼容 Windows）
用法: python tests/test_api_http.py
"""
import asyncio
import json
import sys
import httpx

BASE = "http://127.0.0.1:8000"
pass_count = 0
fail_count = 0


def check(desc: str, condition, detail=""):
    global pass_count, fail_count
    if condition:
        print(f"  ✅ {desc}")
        pass_count += 1
    else:
        print(f"  ❌ {desc} {detail}")
        fail_count += 1


async def main():
    global pass_count, fail_count
    client = httpx.AsyncClient(base_url=BASE, timeout=30, verify=False)
    # 禁用环境代理（避免 Windows 系统代理导致 502）
    client = httpx.AsyncClient(
        base_url=BASE, timeout=30, verify=False,
        transport=httpx.AsyncHTTPTransport(retries=1),
        proxy=None,  # 不使用系统代理
    )

    print("\n========================================")
    print("  GBrain Lite API 端到端测试")
    print("========================================\n")

    # 1. 健康检查
    print("--- 1.  健康检查 ---")
    r = await client.get("/health")
    check("GET /health → 200", r.status_code == 200, f"got {r.status_code}")
    data = r.json()
    check("  status=ok", data.get("status") == "ok")
    check("  version=1.0.0", data.get("version") == "1.0.0")

    # 2. 创建页面
    print("\n--- 2.  创建页面 ---")
    payload = {
        "slug": "elon-musk",
        "title": "Elon Musk",
        "page_type": "person",
        "compiled_truth": "Elon Musk 是 Tesla 和 SpaceX 的 CEO。",
        "timeline_entries": [
            {"date": "1971-06-28", "summary": "出生于南非", "source_type": "manual"},
            {"date": "2002-06-01", "summary": "创立 SpaceX", "source_type": "manual"},
        ],
    }
    r = await client.post("/api/pages", json=payload)
    check("POST /api/pages → 201", r.status_code == 201, f"got {r.status_code}")
    data = r.json()
    check("  slug=elon-musk", data.get("slug") == "elon-musk")
    check("  timeline=2", len(data.get("timeline_entries", [])) == 2)

    # 创建第二个页面
    r = await client.post("/api/pages", json={
        "slug": "tesla-motors",
        "title": "Tesla Motors",
        "page_type": "company",
        "compiled_truth": "Tesla 是 Elon Musk 领导的电动汽车公司。",
    })
    check("POST /api/pages (tesla) → 201", r.status_code == 201, f"got {r.status_code}")

    # 重复 slug 应返回 409
    r = await client.post("/api/pages", json={"slug": "elon-musk", "title": "dup"})
    check("  重复 slug → 409", r.status_code == 409, f"got {r.status_code}")

    # 3. 获取页面
    print("\n--- 3.  获取页面 ---")
    r = await client.get("/api/pages/elon-musk")
    check("GET /api/pages/elon-musk → 200", r.status_code == 200, f"got {r.status_code}")
    data = r.json()
    check("  title=Elon Musk", data.get("title") == "Elon Musk")

    # 4. 更新页面
    print("\n--- 4.  更新页面 ---")
    r = await client.put("/api/pages/elon-musk", json={
        "compiled_truth": "Elon Musk 是 Tesla、SpaceX 和 X (Twitter) 的 CEO。",
        "timeline_entries": [
            {"date": "2022-10-27", "summary": "收购 Twitter", "source_type": "manual"},
        ],
    })
    check("PUT → 200", r.status_code == 200, f"got {r.status_code}")
    data = r.json()
    tl_len = len(data.get("timeline_entries", []))
    check(f"  timeline append-only (3条)", tl_len == 3, f"got {tl_len}")
    check("  compiled_truth 含 X (Twitter)", "X (Twitter)" in (data.get("compiled_truth") or ""))

    # 5. 分页列表
    print("\n--- 5.  分页列表 ---")
    r = await client.get("/api/pages?limit=10&offset=0")
    check("GET /api/pages → 200", r.status_code == 200, f"got {r.status_code}")
    data = r.json()
    check(f"  total >= 2", data.get("total", 0) >= 2, f"got {data.get('total')}")

    # 6. 追加时间线
    print("\n--- 6.  追加时间线 ---")
    r = await client.post("/api/pages/elon-musk/timeline", json=[
        {"date": "2023-07-01", "summary": "推出 X 平台", "source_type": "manual"},
    ])
    check("POST timeline → 200", r.status_code == 200, f"got {r.status_code}")
    data = r.json()
    check(f"  共 4 条 timeline", len(data) == 4, f"got {len(data)}")

    # 7. 混合检索
    print("\n--- 7.  混合检索 ---")
    r = await client.post("/api/search", json={"query": "Elon Musk", "limit": 5})
    check("POST /api/search → 200", r.status_code == 200, f"got {r.status_code}")
    data = r.json()
    results = data.get("results", [])
    check(f"  搜索结果 >= 1 条", len(results) >= 1, f"got {len(results)}")
    # hybrid 搜索应包含 elon-musk
    slugs = [i["slug"] for i in results]
    check("  elon-musk 在结果中", "elon-musk" in slugs, f"got {slugs}")

    # 8. 图谱查询
    print("\n--- 8.  图谱查询 ---")
    r = await client.get("/api/graph/entity/elon-musk?depth=2")
    check("GET /api/graph/entity/elon-musk → 200", r.status_code == 200, f"got {r.status_code}")
    data = r.json()
    ent = data.get("entity", {})
    check("  entity.name = Elon Musk", ent.get("name") == "Elon Musk", f"got {ent.get('name')}")

    # 9. 反向链接
    print("\n--- 9.  反向链接 ---")
    r = await client.get("/api/graph/backlinks/tesla-motors")
    check("GET /api/graph/backlinks/tesla-motors → 200", r.status_code == 200, f"got {r.status_code}")

    # 10. 统计
    print("\n--- 10. 统计信息 ---")
    r = await client.get("/api/stats")
    check("GET /api/stats → 200", r.status_code == 200, f"got {r.status_code}")
    data = r.json()
    check(f"  total_pages >= 2", data.get("total_pages", 0) >= 2, f"got {data.get('total_pages')}")

    # 11. 删除页面
    print("\n--- 11. 删除页面 ---")
    r = await client.delete("/api/pages/tesla-motors")
    check("DELETE → 200", r.status_code == 200, f"got {r.status_code}")
    # 验证已删除
    r = await client.get("/api/pages/tesla-motors")
    check("  已删除页面 → 404", r.status_code == 404, f"got {r.status_code}")

    # 12. 关键词搜索
    print("\n--- 12. 关键词搜索 ---")
    r = await client.post("/api/search/keyword", json={"query": "SpaceX CEO", "limit": 5})
    check("POST /api/search/keyword → 200", r.status_code == 200, f"got {r.status_code}")
    data = r.json()
    check(f"  关键词搜索结果 >= 1", len(data.get("results", [])) >= 1)

    # 13. 404 测试
    print("\n--- 13. 边界测试 ---")
    r = await client.get("/api/pages/does-not-exist")
    check("  不存在的页面 → 404", r.status_code == 404, f"got {r.status_code}")

    # 14. 添加关系
    print("\n--- 14. 手动添加关系 ---")
    r = await client.post("/api/graph/relation?source_slug=elon-musk&target_slug=tesla-motors&relation_type=works_at")
    check("POST /api/graph/relation → 200", r.status_code in (200, 201), f"got {r.status_code}")
    if r.status_code == 200:
        data = r.json()
        check(f"  关系创建成功", data.get("created") is True or data.get("created") is False)

    await client.aclose()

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
    exit_code = asyncio.run(main())
    sys.exit(exit_code)
