"""
导入演示文档到 GBrain API
用法: python demo/import_docs.py
"""
import http.client
import json
import os
import glob
import re
import time

HOST = "127.0.0.1"
PORT = 8000
DOCS_DIR = os.path.join(os.path.dirname(__file__), "demo")

def api(method, path, body=None):
    c = http.client.HTTPConnection(HOST, PORT, timeout=60)
    if body:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        c.request(method, path, data, {"Content-Type":"application/json; charset=utf-8"})
    else:
        c.request(method, path)
    r = c.getresponse()
    status = r.status
    text = r.read().decode("utf-8")
    c.close()
    return status, json.loads(text) if text else {}

def import_markdown(filepath):
    """读取 .md 文件，提取标题和正文，调用 API 创建页面。"""
    with open(filepath, "r", encoding="utf-8") as f:
        content = f.read()

    # 从文件名生成 URL 安全 slug（仅小写字母、数字、连字符）
    basename = os.path.splitext(os.path.basename(filepath))[0]
    # 中文字符转拼音式 slug：映射表
    SLUG_MAP = {
        "mRNA疫苗技术": "mrna-vaccine",
        "AI药物发现": "ai-drug-discovery",
        "蚂蚁集团": "ant-group",
        "区块链金融": "blockchain-finance",
    }
    slug = SLUG_MAP.get(basename, basename.lower())
    slug = re.sub(r'[^a-z0-9]', '-', slug)
    slug = re.sub(r'-+', '-', slug).strip('-')

    # 提取标题（第一个 # 行）
    title = basename
    for line in content.split("\n"):
        if line.startswith("# ") and not line.startswith("## "):
            title = line.strip("# ").strip()
            break

    # 页码类型推断
    page_type = "note"
    if any(kw in content for kw in ["CEO", "创始人", "毕业于"]):
        page_type = "person"
    if any(kw in content for kw in ["公司", "集团", "银行", "实验室", "平台"]):
        page_type = "company"

    # 提取时间线 (| 时间 | 事件 | 格式的表格行)
    timeline = []
    for line in content.split("\n"):
        if line.startswith("|") and "|" in line[1:]:
            parts = [p.strip() for p in line.split("|") if p.strip()]
            if len(parts) >= 2:
                date, summary = parts[0], parts[1]
                if re.match(r'^\d{4}', date):
                    timeline.append({"date": date, "summary": summary, "source_type": "markdown"})

    # 构建请求体
    payload = {
        "slug": slug,
        "title": title,
        "page_type": page_type,
        "compiled_truth": content,
        "timeline_entries": timeline,
    }

    s, d = api("POST", "/api/pages", payload)
    if s == 201:
        print(f"  ✅ 已导入: {title} (slug={slug}, type={page_type}, tl={len(timeline)})")
    elif s == 409:
        print(f"  ⏭️ 已存在: {title}")
    else:
        print(f"  ❌ 导入失败: {title} status={s} detail={d.get('detail','')}")
    return s == 201

def main():
    print("=" * 60)
    print("  导入演示文档到 GBrain")
    print("=" * 60)

    # 检查服务
    s, _ = api("GET", "/health")
    if s != 200:
        print(f"❌ 服务未运行 (http://{HOST}:{PORT})")
        return
    print(f"✅ 服务运行中\n")

    # 搜索当前目录和 demo 目录
    search_dirs = [os.getcwd(), os.path.join(os.getcwd(), "demo")]
    md_files = []
    for d in search_dirs:
        for f in glob.glob(os.path.join(d, "*.md")):
            # 排除 README 等
            if os.path.basename(f).startswith("README"):
                continue
            md_files.append(f)

    if not md_files:
        print("❌ 未找到 .md 文件")
        return

    print(f"找到 {len(md_files)} 个 .md 文件:\n")

    success = 0
    failed = 0
    for fp in sorted(md_files):
        if import_markdown(fp):
            success += 1
        else:
            failed += 1
        time.sleep(1)  # 避免嵌入 API 限流

    # 统计导入后状态
    s, d = api("GET", "/api/stats")
    print(f"\n{'='*60}")
    print(f"  导入完成: {success} 成功, {failed} 失败")
    print(f"  数据库状态: pages={d.get('total_pages')}, "
          f"entities={d.get('total_entities')}, "
          f"relations={d.get('total_relations')}")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
