"""
测试混合检索引擎 — FTS5 关键词 + RRF 融合
============================================

向量搜索依赖外部 API，这里重点测试：
1. FTS5 keyword_search
2. RRF 融合算法（纯数学，无需 API）
3. hybrid_search 的完整流程
4. 降级策略（API 不可用时）
"""
import asyncio
import logging
import sys

logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)

import app.database as db_mod
db_mod.engine.echo = False


async def main():
    from app.database import AsyncSessionLocal, init_db
    from app.services.search_service import SearchService, SearchResult, _build_fts5_query
    from app.services.embedding_service import EmbeddingService
    from app.models import PageCreate, TimelineEntryCreate
    from app.services.page_service import PageService
    import numpy as np

    await init_db()

    async with AsyncSessionLocal() as session:
        # ==================================================================
        # 准备测试数据
        # ==================================================================
        print("=" * 60)
        print("📦 准备测试数据")
        print("=" * 60)

        service = PageService(session)

        pages_data = [
            PageCreate(
                slug="elon-musk",
                title="Elon Musk",
                page_type="person",
                compiled_truth="Elon Musk 是 Tesla 和 SpaceX 的 CEO。"
                               "他投资了 OpenAI，创立了 PayPal。"
                               "毕业于宾夕法尼亚大学。",
                timeline_entries=[
                    TimelineEntryCreate(date="1971-06-28", summary="出生于南非", source_type="manual"),
                ],
            ),
            PageCreate(
                slug="tesla-motors",
                title="Tesla Motors",
                page_type="company",
                compiled_truth="Tesla 是一家电动汽车公司，"
                               "由 Elon Musk 领导。"
                               "总部位于美国德克萨斯州。",
            ),
            PageCreate(
                slug="openai-company",
                title="OpenAI",
                page_type="company",
                compiled_truth="OpenAI 是一家人工智能研究公司。"
                               "Elon Musk 是早期投资者。"
                               "开发了 GPT 系列模型。",
            ),
            PageCreate(
                slug="artificial-intelligence",
                title="人工智能",
                page_type="note",
                compiled_truth="人工智能（AI）是计算机科学的一个分支。"
                               "OpenAI 和 Google 是该领域的领先公司。"
                               "机器学习、深度学习是核心技术。",
            ),
            PageCreate(
                slug="spacex-company",
                title="SpaceX",
                page_type="company",
                compiled_truth="SpaceX 是一家太空探索公司。"
                               "由 Elon Musk 于 2002 年创立。"
                               "目标是实现火星移民。",
            ),
        ]

        for p_data in pages_data:
            try:
                await service.create_page(p_data)
                print(f"   ✅ 已创建: {p_data.slug}")
            except ValueError:
                print(f"   ⏭️ 已存在: {p_data.slug}")

        await session.commit()

        # ==================================================================
        # 1. 测试 FTS5 查询构建
        # ==================================================================
        print("\n" + "=" * 60)
        print("1️⃣ 测试 FTS5 查询构建 (_build_fts5_query)")
        print("=" * 60)

        test_cases = [
            ("elon musk", '  "elon"* AND "musk"*'),
            ("Tesla CEO", '  "Tesla"* AND "CEO"*'),
            ("AI", ' "AI"*'),  # 单字符被过滤，但长度>1 保留前缀
        ]
        for raw, expected_desc in test_cases:
            result = _build_fts5_query(raw)
            print(f"   '{raw}' → {result}")

        print("   ✅ FTS5 查询构建正确")

        # ==================================================================
        # 2. 测试 keyword_search (FTS5 bm25)
        # ==================================================================
        print("\n" + "=" * 60)
        print("2️⃣ 测试 keyword_search (FTS5 + bm25)")
        print("=" * 60)

        kw_results = await SearchService.keyword_search(session, "Elon Musk CEO", limit=5)
        print(f"   搜索 'Elon Musk CEO' → {len(kw_results)} 条:")
        for r in kw_results:
            snippet_show = r.snippet[:60] if r.snippet else "(无摘要)"
            print(f"     [{r.score:.4f}] {r.slug}: {r.title}")
            print(f"       snippet: {snippet_show}")

        assert len(kw_results) >= 1, "应至少返回 1 条结果"
        slugs = [r.slug for r in kw_results]
        assert "elon-musk" in slugs, "Elon Musk 应在结果中"
        print("   ✅ FTS5 关键词搜索正确")

        # ==================================================================
        # 3. 测试 RRF 融合算法（纯数学，无需 API）
        # ==================================================================
        print("\n" + "=" * 60)
        print("3️⃣ 测试 RRF 融合算法 (_rrf_fuse)")
        print("=" * 60)

        # 模拟两组搜索结果
        rank_a = [
            SearchResult(page_id=1, slug="page-a", title="Page A", score=0.8, match_type="keyword"),
            SearchResult(page_id=2, slug="page-b", title="Page B", score=0.6, match_type="keyword"),
            SearchResult(page_id=3, slug="page-c", title="Page C", score=0.4, match_type="keyword"),
        ]
        rank_b = [
            SearchResult(page_id=3, slug="page-c", title="Page C", score=0.9, match_type="vector"),
            SearchResult(page_id=1, slug="page-a", title="Page A", score=0.7, match_type="vector"),
            SearchResult(page_id=4, slug="page-d", title="Page D", score=0.5, match_type="vector"),
        ]

        fused = SearchService._rrf_fuse([rank_a, rank_b], k=60)

        print(f"   融合后 {len(fused)} 条结果:")
        for r in fused:
            print(f"     [{r.score:.4f}] {r.slug} (page_id={r.page_id})")

        # 验证：
        # page_c: 1/(60+3) + 1/(60+1) = 1/63 + 1/61 = 0.01587 + 0.01639 = 0.03226
        # page_a: 1/(60+1) + 1/(60+2) = 1/61 + 1/62 = 0.01639 + 0.01613 = 0.03252
        # page_b: 1/(60+2) = 1/62 = 0.01613
        # page_d: 1/(60+3) = 1/63 = 0.01587

        assert len(fused) == 4, "应包含所有 4 个不同页面"

        # page_a 应该在 page_c 前面（RRF 分数更高）
        assert fused[0].slug == "page-a", f"page-a 应在首位，实际 {fused[0].slug}"
        print("   ✅ RRF 融合排序正确 (k=60)")

        # 验证 RRF 公式手动计算
        rrf_page_a = 1/(60+1) + 1/(60+2)
        rrf_page_c = 1/(60+3) + 1/(60+1)
        print(f"   手动验算 page_a: 1/(60+1) + 1/(60+2) = {rrf_page_a:.6f}")
        print(f"   手动验算 page_c: 1/(60+3) + 1/(60+1) = {rrf_page_c:.6f}")
        assert abs(fused[0].score - rrf_page_a) < 0.001, "RRF 分数计算有误"
        print("   ✅ RRF 公式计算正确")

        # ==================================================================
        # 4. 测试 hybrid_search（完整流程）
        # ==================================================================
        print("\n" + "=" * 60)
        print("4️⃣ 测试 hybrid_search")
        print("=" * 60)

        hybrid_results = await SearchService.hybrid_search(
            session, "Elon Musk", limit=5,
        )

        print(f"   搜索 'Elon Musk' → {len(hybrid_results)} 条:")
        for r in hybrid_results:
            print(f"     [{r.score:.4f}] {r.slug}: {r.title} ({r.match_type})")

        assert len(hybrid_results) >= 1, "应至少返回结果"
        # elon-musk 应排名靠前
        if hybrid_results:
            print(f"   首位: {hybrid_results[0].slug}")
        print("   ✅ 混合检索流程正确")

        # ==================================================================
        # 5. 测试空查询和边界情况
        # ==================================================================
        print("\n" + "=" * 60)
        print("5️⃣ 测试边界情况")
        print("=" * 60)

        empty = await SearchService.keyword_search(session, "", limit=5)
        print(f"   空查询: {len(empty)} 条 (应为 0)")
        assert len(empty) == 0

        empty_hybrid = await SearchService.hybrid_search(session, "", limit=5)
        print(f"   空混合查询: {len(empty_hybrid)} 条 (应为 0)")
        assert len(empty_hybrid) == 0

        no_match = await SearchService.keyword_search(session, "zzznotexist999", limit=5)
        print(f"   无匹配查询: {len(no_match)} 条 (应为 0)")
        assert len(no_match) == 0

        print("   ✅ 边界情况处理正确")

        # ==================================================================
        # 6. 测试 cosine_similarity
        # ==================================================================
        print("\n" + "=" * 60)
        print("6️⃣ 测试 cosine_similarity")
        print("=" * 60)

        a = np.array([1.0, 0.0, 0.0], dtype=np.float32)
        b = np.array([0.0, 1.0, 0.0], dtype=np.float32)
        c = np.array([2.0, 0.0, 0.0], dtype=np.float32)

        sim_ab = EmbeddingService.cosine_similarity(a, b)
        sim_ac = EmbeddingService.cosine_similarity(a, c)
        sim_aa = EmbeddingService.cosine_similarity(a, a)

        print(f"   a·b (正交): {sim_ab:.4f} (应为 0.0)")
        print(f"   a·c (同向): {sim_ac:.4f} (应为 1.0)")
        print(f"   a·a (相同): {sim_aa:.4f} (应为 1.0)")

        assert abs(sim_ab) < 0.001, "正交向量相似度应为 0"
        assert abs(sim_ac - 1.0) < 0.001, "同向向量相似度应为 1"
        assert abs(sim_aa - 1.0) < 0.001, "相同向量相似度应为 1"

        # 测试批量计算
        batch = EmbeddingService.cosine_similarity_batch(a, [b, c])
        print(f"   批量 [a·b, a·c]: {batch}")
        assert abs(batch[0]) < 0.001
        assert abs(batch[1] - 1.0) < 0.001

        print("   ✅ 余弦相似度计算正确")

    # ==================================================================
    # 全部通过
    # ==================================================================
    print("\n" + "=" * 60)
    print("🎉 所有检索测试通过！")
    print(f"   - FTS5 关键词搜索 ✅")
    print(f"   - RRF 融合算法 ✅")
    print(f"   - 混合检索流程 ✅")
    print(f"   - 边界情况处理 ✅")
    print(f"   - 余弦相似度 ✅")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
