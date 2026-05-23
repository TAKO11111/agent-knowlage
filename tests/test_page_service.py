"""
集成测试 — 验证 PageService 所有核心功能
"""
import asyncio
import logging
import sys

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stdout,
)

# 禁用 SQLAlchemy 的 echo 日志（默认开启会刷屏）
import app.database as db_mod
db_mod.engine.echo = False  # type: ignore[attr-defined]


async def main():
    from app.database import AsyncSessionLocal, init_db
    from app.services.page_service import PageService
    from app.models import PageCreate, PageUpdate, TimelineEntryCreate

    # 初始化数据库
    await init_db()

    async with AsyncSessionLocal() as session:
        service = PageService(session)

        # ==================================================================
        # 1. 测试创建页面
        # ==================================================================
        print("\n" + "=" * 60)
        print("📝 测试 1: 创建页面 (create_page)")
        print("=" * 60)

        page_data = PageCreate(
            slug="elon-musk",
            title="Elon Musk",
            page_type="person",
            compiled_truth="## 概述\nElon Musk 是 Tesla 和 SpaceX 的 CEO。\n\n## 教育\n曾就读于宾夕法尼亚大学，获得物理学和经济学双学位。\n\n## 职业生涯\n1995年创立 Zip2，1999年出售给 Compaq。\n2002年创立 SpaceX。\n2004年投资 Tesla 并加入董事会。",
            timeline_entries=[
                TimelineEntryCreate(
                    date="1971-06-28",
                    summary="出生于南非比勒陀利亚",
                    source_type="manual",
                ),
                TimelineEntryCreate(
                    date="1995-01-01",
                    summary="创立 Zip2",
                    source_type="manual",
                ),
                TimelineEntryCreate(
                    date="2002-06-01",
                    summary="创立 SpaceX",
                    source_type="manual",
                ),
                TimelineEntryCreate(
                    date="2004-04-01",
                    summary="投资 Tesla，加入董事会",
                    source_type="manual",
                ),
            ],
        )

        page = await service.create_page(page_data)
        print(f"✅ 创建成功: {page}")
        print(f"   ID: {page.id}")
        print(f"   Slug: {page.slug}")
        print(f"   关联 timeline 条目数: {len(page.timeline_entries)}")
        assert len(page.timeline_entries) == 4

        # ==================================================================
        # 2. 测试读取页面
        # ==================================================================
        print("\n" + "=" * 60)
        print("📖 测试 2: 读取页面 (get_page)")
        print("=" * 60)

        retrieved = await service.get_page("elon-musk")
        print(f"✅ 读取成功: {retrieved}")
        print(f"   标题: {retrieved.title}")
        print(f"   类型: {retrieved.page_type}")
        print(f"   compiled_truth 长度: {len(retrieved.compiled_truth or '')} 字符")

        # 显示 timeline
        print(f"   Timeline 条目 ({len(retrieved.timeline_entries)} 条):")
        for entry in retrieved.timeline_entries:
            print(f"     - [{entry.date}] {entry.summary[:50]}")
        assert len(retrieved.timeline_entries) == 4

        # 测试读取不存在的页面
        not_found = await service.get_page("non-existent")
        assert not_found is None, "不存在的页面应返回 None"
        print("✅ 不存在的页面正确返回 None")

        # ==================================================================
        # 3. 测试更新页面（append-only timeline）
        # ==================================================================
        print("\n" + "=" * 60)
        print("🔄 测试 3: 更新页面 (update_page)")
        print("=" * 60)

        update_data = PageUpdate(
            compiled_truth="## 概述\nElon Musk 是 Tesla、SpaceX 和 X (Twitter) 的 CEO。\n\n## 教育\n曾就读于宾夕法尼亚大学。\n\n## 职业生涯\n1995年创立 Zip2。\n2002年创立 SpaceX。\n2004年投资 Tesla。\n2022年收购 Twitter。",
            timeline_entries=[
                TimelineEntryCreate(
                    date="2022-10-27",
                    summary="完成对 Twitter 的收购，交易金额 440 亿美元",
                    source_type="manual",
                ),
            ],
        )

        updated = await service.update_page("elon-musk", update_data)
        print(f"✅ 更新成功: {updated.title}")

        # 验证 timeline 是 append-only（旧的 4 条 + 新的 1 条 = 5 条）
        tl_count = len(updated.timeline_entries)
        print(f"   Timeline 条目数: {tl_count}（应为 5，append-only 追加）")
        assert tl_count == 5, f"Timeline 应为 5 条，实际 {tl_count} 条"

        # 验证旧的 timeline 还在
        summaries = [e.summary for e in updated.timeline_entries]
        assert any("出生于南非比勒陀利亚" in s for s in summaries), "旧的 timeline 不应被删除"
        assert any("完成对 Twitter 的收购" in s for s in summaries), "新的 timeline 应被追加"
        print("✅ 验证通过：旧 timeline 保留，新 timeline 追加")

        # 验证 compiled_truth 已更新
        assert "X (Twitter)" in updated.compiled_truth, "compiled_truth 应包含更新内容"
        print("✅ compiled_truth 已正确更新")

        # ==================================================================
        # 4. 测试列表分页
        # ==================================================================
        print("\n" + "=" * 60)
        print("📋 测试 4: 分页列表 (list_pages)")
        print("=" * 60)

        # 创建几个不同类型的页面
        for p_data in [
            PageCreate(slug="tesla", title="Tesla", page_type="company", compiled_truth="电动汽车公司"),
            PageCreate(slug="spacex", title="SpaceX", page_type="company", compiled_truth="太空探索技术公司"),
            PageCreate(slug="ai-safety", title="AI Safety", page_type="note", compiled_truth="AI 安全研究与实践"),
        ]:
            await service.create_page(p_data)

        # 全部页面
        all_pages, total = await service.list_pages(limit=10, offset=0)
        print(f"   全部页面: {total} 个")
        for p in all_pages:
            print(f"     - [{p.page_type}] {p.slug}: {p.title}")

        # 按类型过滤
        company_pages, company_total = await service.list_pages(
            page_type="company", limit=10, offset=0
        )
        print(f"   公司类型: {company_total} 个")
        for p in company_pages:
            print(f"     - {p.slug}: {p.title}")

        # 分页测试
        page1, t1 = await service.list_pages(limit=2, offset=0)
        page2, t2 = await service.list_pages(limit=2, offset=2)
        print(f"   第 1 页: {len(page1)} 条 / 第 2 页: {len(page2)} 条")
        assert len(page1) == 2
        assert len(page2) == 2
        print("✅ 分页正确")

        # ==================================================================
        # 5. 测试删除页面
        # ==================================================================
        print("\n" + "=" * 60)
        print("🗑️ 测试 5: 删除页面 (delete_page)")
        print("=" * 60)

        deleted = await service.delete_page("ai-safety")
        print(f"   删除结果: {deleted}")
        assert deleted is True

        # 验证已删除
        gone = await service.get_page("ai-safety")
        assert gone is None
        print("✅ 页面已不存在")

        # 测试删除不存在的页面
        not_deleted = await service.delete_page("non-existent")
        assert not_deleted is False
        print("✅ 不存在的页面删除返回 False")

        # ==================================================================
        # 全部通过
        # ==================================================================
        print("\n" + "=" * 60)
        print("🎉 所有测试通过！")
        print("=" * 60)

        # 最终统计
        all_p, total_p = await service.list_pages(limit=100, offset=0)
        print(f"\n最终数据库统计:")
        print(f"  - 页面总数: {total_p}")
        print(f"  - 页面列表:")
        for p in all_p:
            print(f"    [{p.page_type}] {p.slug}: {p.title}")


if __name__ == "__main__":
    asyncio.run(main())
