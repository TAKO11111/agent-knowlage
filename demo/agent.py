"""
GBrain Qwen3.6 Agent
=====================
用千问大模型+GBrain混合检索实现智能问答。

流程:
  用户提问
    → GBrain 混合检索 (/api/search) 获取相关上下文
    → Qwen3.6 基于上下文生成答案
    → 显示引用来源

对比: 同时展示关键词搜索的结果以突出语义理解差异。

用法:
  python demo/agent.py "mRNA 疫苗是什么原理？"
  python demo/agent.py "蚂蚁集团和阿里巴巴什么关系？"
  python demo/agent.py "区块链在金融领域有哪些应用？"
"""

import http.client
import json
import sys
import os

# 添加项目根到路径
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.config import settings

HOST = "127.0.0.1"
PORT = 8000


# ======================================================================
# 1. GBrain API 调用
# ======================================================================

def gbrain_api(method, path, body=None):
    """调用 GBrain REST API。"""
    c = http.client.HTTPConnection(HOST, PORT, timeout=30)
    if body:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        c.request(method, path, data, {"Content-Type": "application/json; charset=utf-8"})
    else:
        c.request(method, path)
    r = c.getresponse()
    text = r.read().decode("utf-8")
    c.close()
    return json.loads(text) if text else {}


def hybrid_search(query: str, limit: int = 5) -> list[dict]:
    """混合检索（FTS5 + 向量 + RRF）。"""
    data = gbrain_api("POST", "/api/search", {"query": query, "limit": limit})
    return data.get("results", [])


def keyword_search(query: str, limit: int = 5) -> list[dict]:
    """纯关键词检索（FTS5）。"""
    data = gbrain_api("POST", "/api/search/keyword", {"query": query, "limit": limit})
    return data.get("results", [])


def get_page(slug: str) -> dict:
    """获取页面详情。"""
    data = gbrain_api("GET", f"/api/pages/{slug}")
    return data


def get_entity_graph(slug: str) -> dict:
    """获取实体图谱。"""
    data = gbrain_api("GET", f"/api/graph/entity/{slug}?depth=2")
    return data


# ======================================================================
# 2. Qwen3.6 LLM 调用
# ======================================================================

def call_qwen(prompt: str, system_prompt: str = "") -> str:
    """
    调用千问 Qwen3.6 模型。

    使用 OpenAI 兼容接口，通过 settings 中的 api_key 和 base_url 访问。
    """
    try:
        from openai import OpenAI
    except ImportError:
        return "[错误: 请安装 openai: pip install openai]"

    if not settings.api_key:
        return "[错误: api_key 未配置，请在 .env 中设置]"

    client = OpenAI(
        api_key=settings.api_key,
        base_url=settings.base_url,
    )

    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    try:
        response = client.chat.completions.create(
            model=settings.chat_model,  # 千问对话模型 (当前: qwen-plus)
            messages=messages,
            temperature=0.3,
            max_tokens=1000,
        )
        return response.choices[0].message.content
    except Exception as e:
        return f"[调用千问 API 失败: {e}]"


# ======================================================================
# 3. 构建 Agent 上下文
# ======================================================================

def build_context(results: list[dict]) -> str:
    """将搜索结果格式化为 LLM 上下文。"""
    if not results:
        return "（未找到相关信息）"

    chunks = []
    for i, r in enumerate(results, 1):
        slug = r.get("slug", "")
        page = get_page(slug) if slug else {}
        title = page.get("title", r.get("title", ""))
        content = page.get("compiled_truth", "") or ""

        # 截取前 500 字符
        snippet = content[:500] if content else ""
        chunks.append(
            f"[{i}] {title}\n"
            f"路径: {slug}\n"
            f"内容: {snippet}...\n"
        )
    return "\n---\n".join(chunks)


def build_kg_context(results: list[dict]) -> str:
    """从搜索结果中提取知识图谱关系。"""
    lines = []
    for r in results[:3]:
        slug = r.get("slug", "")
        graph = get_entity_graph(slug)
        entity = graph.get("entity")
        if not entity:
            continue
        lines.append(f"实体: {entity['name']} ({entity['entity_type']})")
        for o in graph.get("outgoing", [])[:3]:
            lines.append(f"  → {o['name']} [{o['relation_type']}]")
        for i in graph.get("incoming", [])[:3]:
            lines.append(f"  ← {i['name']} [{i['relation_type']}]")
    return "\n".join(lines)


# ======================================================================
# 4. Agent 主流程
# ======================================================================

def agent_answer(question: str) -> dict:
    """
    Agent 主流程：
    1. 混合检索获取上下文
    2. 关键词检索获取对比
    3. 构建图谱上下文
    4. 调用千问生成答案
    """
    # 1. 混合检索
    hybrid_results = hybrid_search(question, limit=5)
    hybrid_ctx = build_context(hybrid_results)
    kg_ctx = build_kg_context(hybrid_results)

    # 2. 关键词检索（对比用）
    kw_results = keyword_search(question, limit=5)
    kw_titles = [r.get("title", "") for r in kw_results]

    # 3. 构建 system prompt
    system = (
        "你是 GBrain 知识图谱助手，使用以下检索结果回答用户问题。\n"
        "请基于提供的上下文给出准确、简洁的答案。\n"
        "如果上下文不足以回答问题，请明确说明。\n"
        "回答最后请附上引用来源的序号。"
    )

    # 4. 构建 user prompt
    prompt = f"""用户问题: {question}

## 检索结果
{hybrid_ctx}

## 知识图谱关系
{kg_ctx}

请基于以上信息回答问题。"""

    # 5. 调用千问
    answer = call_qwen(prompt, system)

    return {
        "question": question,
        "answer": answer,
        "sources": [
            {"slug": r["slug"], "title": r.get("title", ""), "score": r["score"]}
            for r in hybrid_results
        ],
        "keyword_only_results": kw_titles,
    }


# ======================================================================
# 5. 对比演示
# ======================================================================

def demo_compare(question: str):
    """对比展示关键词搜索 vs 混合搜索 vs Agent 回答。"""
    print("\n" + "=" * 70)
    print(f"  🔍 问题: \"{question}\"")
    print("=" * 70)

    # 关键词搜索
    kw = keyword_search(question, 5)
    print(f"\n📌 纯关键词搜索 (FTS5 bm25):")
    if kw:
        for r in kw:
            print(f"  [{r['score']:.4f}] {r.get('title', '?')}")
    else:
        print(f"  ❌ 无匹配 - 关键词搜索找不到语义相关结果")

    # 混合搜索
    hy = hybrid_search(question, 5)
    print(f"\n📌 混合检索 (FTS5 + 向量 + RRF):")
    if hy:
        for r in hy:
            source = ""
            if kw_slug := r.get("slug"):
                page = get_page(kw_slug)
                if page.get("page_type"):
                    source = f" [{page.get('page_type')}]"
            print(f"  [{r['score']:.4f}] {r.get('title', '?')}{source}")
    else:
        print(f"  ❌ 无结果")

    # Agent 回答
    print(f"\n📌 Agent (千问 Qwen3.6):")
    result = agent_answer(question)
    print(f"  {result['answer'][:600]}")

    if result.get("sources"):
        print(f"\n📚 引用来源:")
        for s in result["sources"]:
            print(f"  - {s['title']} (score={s['score']:.4f})")


# ======================================================================
# 入口
# ======================================================================

if __name__ == "__main__":
    # 检查服务
    try:
        gbrain_api("GET", "/health")
    except Exception:
        print("❌ GBrain API 服务未运行！请先启动: uvicorn app.main:app --port 8000")
        sys.exit(1)

    # 获取问题
    if len(sys.argv) > 1:
        question = " ".join(sys.argv[1:])
        demo_compare(question)
    else:
        # 默认演示
        print("=" * 70)
        print("  GBrain + Qwen3.6 Agent 演示")
        print("  用法: python demo/agent.py \"你的问题\"")
        print("=" * 70)

        demo_questions = [
            "mRNA 疫苗技术是谁开发的？",
            "蚂蚁集团的核心业务是什么？",
            "AI 在药物发现中有什么用？",
            "区块链如何改变金融？",
        ]
        for q in demo_questions:
            demo_compare(q)
