"""
测试实体提取器 + 图服务的核心功能
"""
import asyncio
import logging
import sys

logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)

import app.database as db_mod
db_mod.engine.echo = False


async def main():
    from app.database import AsyncSessionLocal, init_db
    from app.services.entity_extractor import (
        EntityExtractor,
        EntityDict,
        parse_markup,
        extract_keyword_entities,
    )
    from app.services.graph_service import GraphService

    await init_db()

    # ==================================================================
    # 1. 测试标记语法解析
    # ==================================================================
    print("=" * 60)
    print("1️⃣ 测试标记语法 (parse_markup)")
    print("=" * 60)

    text1 = "[[person:elon-musk]] 是 @Company(Tesla) 的 CEO，投资了 @Company(SpaceX)。"
    result1 = parse_markup(text1)
    print(f"   输入: {text1}")
    print(f"   提取到 {len(result1)} 个实体:")
    for r in result1:
        print(f"     - {r['name']} ({r['slug']}) [{r['entity_type']}] via {r['matched_by']}")
    assert len(result1) == 3, f"应提取 3 个实体，实际 {len(result1)}"
    assert result1[0]["slug"] == "elon-musk"
    assert result1[1]["slug"] == "tesla"
    print("   ✅ 标记语法解析正确")

    # ==================================================================
    # 2. 测试关键词正则提取
    # ==================================================================
    print("\n" + "=" * 60)
    print("2️⃣ 测试关键词正则 (extract_keyword_entities)")
    print("=" * 60)

    text2 = "张三创立了字节跳动，担任CEO，投资了 OpenAI。同时毕业于清华大学。"
    result2 = extract_keyword_entities(text2)
    print(f"   输入: {text2}")
    print(f"   提取到 {len(result2)} 个实体:")
    for r in result2:
        print(f"     - {r['name']} ({r['slug']}) rel={r['relation_type']}")
    # "字节跳动" from "创立了字节跳动"
    # "OpenAI" from "投资了 OpenAI"
    # "清华大学" from "毕业于清华大学"
    assert any("字节跳动" in r["name"] for r in result2), "应提取到字节跳动"
    assert any("OpenAI" in r["name"] for r in result2), "应提取到 OpenAI"
    assert any("清华大学" in r["name"] for r in result2), "应提取到清华大学"
    print("   ✅ 关键词正则提取正确")

    # ==================================================================
    # 3. 测试统一提取入口（同步版）
    # ==================================================================
    print("\n" + "=" * 60)
    print("3️⃣ 测试统一提取 (extract_sync)")
    print("=" * 60)

    text3 = "李四（[[person:li-si]]）是 @Company(NewCo) 的 CTO，毕业于北京大学。"
    result3 = EntityExtractor.extract_sync(text3)
    print(f"   输入: {text3}")
    print(f"   提取到 {len(result3)} 个实体:")
    for r in result3:
        print(f"     - {r['name']} ({r['slug']}) [{r.get('entity_type','?')}] via {r.get('matched_by','?')}")
    # 标记语法：[[person:li-si]] 和 @Company(NewCo) → 2 个
    # 关键词："北京大学" → 1 个
    # 总共 3 个（去重后）
    assert len(result3) >= 2, f"应至少 2 个实体"
    print("   ✅ 统一提取正确")

    # ==================================================================
    # 4. 测试 GraphService 关系检测与添加
    # ==================================================================
    print("\n" + "=" * 60)
    print("4️⃣ 测试 GraphService")
    print("=" * 60)

    async with AsyncSessionLocal() as session:
        # 先确保实体字典已加载
        await EntityDict.load(session)

        # 创建测试实体
        from app.database import Entity, Relation

        # 创建李四实体
        li_si = Entity(name="李四", slug="li-si", entity_type="person")
        session.add(li_si)
        await session.flush()
        EntityDict.add_to_cache(li_si)

        graph = GraphService(session)

        # 4a. 手动添加关系
        result_add = await graph.add_relation("li-si", "tesla", "works_at")
        print(f"   添加关系: {result_add}")
        assert result_add is not None
        assert result_add["created"] is True

        # 再次添加（幂等）
        result_dup = await graph.add_relation("li-si", "tesla", "works_at")
        print(f"   重复添加: {result_dup}")
        assert result_dup["created"] is False
        print("   ✅ 关系添加 (add_relation) 正确，幂等性验证通过")

        # 4b. 从文本检测关系
        text4 = "李四是 NewCo 的 CEO，投资了 OpenAI。"
        detected = await graph.detect_relations(text4, "li-si")
        print(f"   检测到 {len(detected)} 条关系:")
        for d in detected:
            print(f"     - {d['source_slug']} --{d['relation_type']}--> {d['target_slug']} ({d['target_name']})")
        # 应该检测到：works_at + invested_in
        types = [d["relation_type"] for d in detected]
        assert "works_at" in types, "应检测到 works_at"
        assert "invested_in" in types, "应检测到 invested_in"
        print("   ✅ 关系检测 (detect_relations) 正确")

        # 4c. 查询出边（单层）
        outgoing = await graph.get_related_entities(
            "li-si", direction="outgoing", depth=1
        )
        print(f"\n   li-si 的出边 ({len(outgoing)} 条):")
        for o in outgoing:
            print(f"     - [{o['relation_type']}] -> {o['name']} ({o['slug']}) depth={o['depth']}")
        assert len(outgoing) >= 2, f"应至少 2 条出边"
        print("   ✅ 出边查询正确")

        # 4d. 查询入边（反向链接）
        incoming = await graph.get_related_entities(
            "tesla", direction="incoming", depth=1
        )
        print(f"\n   Tesla 的入边 ({len(incoming)} 条):")
        for i in incoming:
            print(f"     - [{i['relation_type']}] <- {i['name']} ({i['slug']})")
        assert len(incoming) >= 1, "Tesla 应至少有 1 条入边"
        print("   ✅ 入边查询正确")

        # 4e. 反向链接查询
        backlinks = await graph.get_backlinks("tesla")
        print(f"\n   Tesla 的反向链接 ({len(backlinks)} 条):")
        for b in backlinks:
            print(f"     - [{b['relation_type']}] from {b['source_name']} ({b['source_slug']})")
        assert len(backlinks) >= 1
        print("   ✅ 反向链接查询正确")

        # 4f. 完整图谱查询
        full_graph = await graph.get_entity_graph("li-si", depth=2)
        print(f"\n   li-si 完整图谱:")
        print(f"     实体: {full_graph['entity']}")
        print(f"     出边: {len(full_graph['outgoing'])} 条")
        print(f"     入边: {len(full_graph['incoming'])} 条")
        assert full_graph["entity"] is not None
        print("   ✅ 完整图谱查询正确")

    # ==================================================================
    # 全部通过
    # ==================================================================
    print("\n" + "=" * 60)
    print("🎉 所有新模块测试通过！")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
