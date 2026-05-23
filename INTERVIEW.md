# GBrain Lite — 面试准备手册

> 用这个项目求职时，面试官可能从 **架构设计**、**技术选型**、**算法原理**、**工程实践** 四个维度提问。以下整理了 30+ 个高频问题及回答要点。

---

## 一、项目背景类

### Q1: 这个项目解决了什么问题？

**回答要点：**
- 信息过载时代，知识分散在文档/网页/笔记中，缺乏关联
- GBrain 实现"输入 → 实体提取 → 语义索引 → 图谱关联 → 智能检索"的闭环
- 核心创新：**零 LLM 调用**构建知识图谱（纯字符串匹配），极大降低运营成本

### Q2: 为什么叫 GBrain？和市面上其他知识库有什么区别？

| 对比项 | GBrain Lite | Notion | Obsidian | Roam |
|--------|:-----------:|:------:|:--------:|:----:|
| 知识图谱 | ✅ 结构化实体-关系 | ❌ 无 | ⚠️ 插件 | ✅ |
| 语义搜索 | ✅ 向量+关键词RRF | ❌ 纯关键词 | ❌ 纯关键词 | ❌ |
| 实体自动提取 | ✅ 标记语法+规则 | ❌ 手动 | ❌ 手动 | ❌ |
| 离线可用 | ✅ SQLite | ❌ SaaS | ✅ | ❌ |
| 成本 | 0元 | 订阅制 | 免费 | 订阅制 |

### Q3: 项目的技术栈选型是怎么考虑的？

**回答框架：**
- **FastAPI**：异步高性能，自动生成 OpenAPI 文档，类型安全
- **SQLAlchemy 2.0**：异步 ORM，与 FastAPI 的 Depends 天然集成
- **SQLite + FTS5**：零配置，适合 MVP 快速验证
- **aiosqlite**：SQLite 的异步驱动
- **千问 DashScope**：国内可访问，OpenAI 兼容接口，text-embedding-v3 有 1024 维

---

## 二、架构设计类

### Q4: 分层架构是怎么设计的？为什么这样分层？

```
路由层 (routers/)        → 负责 HTTP 协议适配
业务层 (services/)        → 纯业务逻辑，不感知 HTTP
数据模型层 (models/db)    → ORM + Pydantic 双重契约
```

**理由：**
1. 替换 Web 框架时只需改路由层
2. 业务逻辑可独立测试（不依赖 FastAPI）
3. Pydantic 模型同时做请求校验和 API 文档生成

### Q5: 为什么用 services/ 目录而不是把所有逻辑写在 router 里？

**可测试性**：services 可以直接接收 AsyncSession 进行单元测试
**复用性**：demo/agent.py 也可以调用相同的 service 逻辑
**分离关注点**：路由层关注 HTTP 状态码，业务层关注数据一致性

### Q6: 依赖注入 (get_db) 是怎么设计的？有什么需要注意的？

```python
async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()  # 必须显式 commit！
        except Exception:
            await session.rollback()
        finally:
            await session.close()
```

**面试考点：**
- `AsyncSession` 的 `async with` 不会自动 commit，很多人踩坑
- `onupdate=func.now()` 是 server-side，Python 侧不会自动刷新值
- `expire_on_commit=False` 避免提交后对象过期
- savepoint (`begin_nested()`) 用于隔离子事务（如实体提取失败不影响主事务）

### Q7: 中间件链是怎么组织的？性能影响如何？

```
请求 → CORS → 请求日志(≈0.001ms) → API Key 校验(≈0.001ms) → 限流(≈0.01ms) → 路由
```

所有中间件都是纯 CPU 操作，总开销 < 0.1ms，可忽略不计。

限流使用**滑动窗口计数器**（`defaultdict(list[float])`），每 IP 60次/分钟。单机适用，分布式需迁移到 Redis。

---

## 三、数据库与 ORM

### Q8: SQLAlchemy 异步模式的关键点有哪些？

**必答清单：**
1. 用 `create_async_engine` 替代 `create_engine`
2. 用 `async_sessionmaker` 替代 `sessionmaker`
3. 所有数据库操作前加 `await`
4. 关系加载用 `selectinload`（避免 async 下的懒加载问题）
5. `MissingGreenlet` 错误：在 async 上下文中试图同步懒加载

### Q9: 六张表的关系是怎么设计的？

```sql
pages (1) ──── (N) timeline_entries    -- 时间线
pages (1) ──── (N) page_embeddings     -- 向量嵌入
entities (1) ── (N) relations (N) ──── entities   -- 知识图谱
page_fts (FTS5 虚拟表，通过触发器与 pages 同步)
```

**面试考点：** 为什么关系表存了 source/target 两份外键？
- 支持**有向图**：works_at 和 invested_in 方向不同
- 递归 CTE 可以正向（出边）和反向（入边）遍历

### Q10: FTS5 虚拟表为什么要用触发器同步？

```sql
-- content=pages 表示 FTS5 不复制数据，只建索引
-- 但需要触发器手动保持同步
CREATE VIRTUAL TABLE page_fts USING fts5(
    title, compiled_truth,
    content=pages,           -- 外部内容表
    content_rowid=id         -- 映射到 pages.id
);
```

3 个触发器：
- `pages_ai` (AFTER INSERT) → 新增行加入索引
- `pages_ad` (AFTER DELETE) → 删除行从索引移除
- `pages_au` (AFTER UPDATE) → 先删旧索引，再插新索引

### Q11: 中文搜索效果不好怎么解决？

**当前问题：** FTS5 的 `unicode61` 分词器对中文按单字切分

**面试中可展示的方案：**

```python
# 方案 A: 应用层用 jieba 分词后构造 FTS5 查询
import jieba
words = jieba.lcut("mRNA疫苗公司")  # ["mRNA", "疫苗", "公司"]
query = " AND ".join(f'"{w}"*' for w in words)
# → '"mRNA"* AND "疫苗"* AND "公司"*'

# 方案 B: 迁移到 PostgreSQL + zhparser
# 方案 C: 用 Elasticsearch 替换 FTS5
```

---

## 四、混合检索 (RRF)

### Q12: RRF 的数学公式是什么？为什么 k=60？

```
score(d) = Σ_{m ∈ methods} 1/(k + rank_m(d))
```

**面试推导：**

| 文档 | 关键词排名 | 向量排名 | RRF 分数 (k=60) |
|------|:---------:|:--------:|:---------------:|
| A | 1 | 2 | 1/61 + 1/62 = 0.0325 |
| C | 3 | 1 | 1/63 + 1/61 = 0.0323 |
| B | 2 | - | 1/62 = 0.0161 |
| D | - | 3 | 1/63 = 0.0159 |

k=60 来自 **Cormack et al. 2019**。k 越大，低排名结果权重越高；k 越小，只有 top 结果有显著权重。

### Q13: 为什么不用加权平均融合？

**核心原因：分数不可比**
- FTS5 的 bm25() 返回负分（越接近 0 越相关），范围 `[-∞, 0]`
- 余弦相似度范围 `[0, 1]`
- 加权平均需要先做 min-max 归一化，但对离群值敏感
- **RRF 只看排名，不看原始分数，天然跨方法可比**

### Q14: 向量搜索是怎么实现的？性能怎么样？

```python
# 当前实现：全量遍历 O(n)
for emb in all_embeddings:
    vec = emb.get_embedding()
    score = cosine_similarity(query_vec, vec)
    page_scores[emb.page_id] = max(page_scores.get(emb.page_id, 0), score)

# 性能: <500 页面可用，>500 需 Faiss/USearch
```

优化方向：
- 先用 FTS5 关键词过滤候选集（`keyword_limit=20`）
- 再对候选集做向量重排
- 数据量大时切到 Faiss (Facebook) 或 USearch (Unum)

### Q15: 异步并行是怎么实现的？

```python
# 关键词搜索和向量搜索并行执行
keyword_task = cls.keyword_search(db, query, limit=limit)
vector_task = cls.vector_search(db, query_embedding, limit=limit)
keyword_results, vector_results = await asyncio.gather(keyword_task, vector_task)
```

面试加分点：提到 `asyncio.gather` 的异常处理（`return_exceptions=True`）和超时控制。

---

## 五、知识图谱

### Q16: 实体提取的三种方式分别是什么？优先级怎么定？

```
优先级 1: 标记语法 [[person:elon-musk]] / @Company(Tesla)
  → 用户显式声明，最高可信度

优先级 2: 实体字典匹配 (EntityDict)
  → 数据库中已有实体，避免重复创建

优先级 3: 关键词正则
  → 兜底方案，召回但不保证准确
```

### Q17: 为什么不全部用 LLM 提取实体？

**面试要体现工程思维：**

```
                | 规则引擎       | LLM
  ──────────────┼───────────────┼──────────
  1000 条成本   | 0 元          | ~10 元
  1000 条耗时   | 0.1 秒        | >30 分钟
  确定性        | 100%          | 可能幻觉
  可调试性      | 日志可追查     | 黑盒
```

**结论**：高频确定用规则，低频模糊用 LLM。本项目定位为"高频知识管理"，所以选择零 LLM 方案。

### Q18: 图的递归查询用 CTE 是怎么实现的？

```sql
WITH RECURSIVE graph_traversal AS (
    -- 锚点：直接关联
    SELECT e.*, 1 AS depth FROM relations r
    JOIN entities e ON e.id = r.target_entity_id
    WHERE r.source_entity_id = :start_id

    UNION ALL

    -- 递归步：继续延伸
    SELECT e.*, gt.depth + 1 FROM graph_traversal gt
    JOIN relations r ON r.source_entity_id = e.id
    JOIN entities e ON e.id = r.target_entity_id
    WHERE gt.depth < :max_depth
)
SELECT DISTINCT * FROM graph_traversal;
```

面试要点：SQLite 默认递归深度限制为 100，代码中限制 `max_depth ≤ 5`。

---

## 六、工程实践

### Q19: 实体提取中的 savepoint 隔离是怎么做的？为什么需要？

```python
async def _extract_and_create_entities(self, page):
    try:
        async with self.db.begin_nested():  # 创建 savepoint
            # 实体提取逻辑...
    except Exception as e:
        logger.warning(f"实体提取失败，已回滚至 savepoint: {e}")
        # 主事务不受影响！
```

**为什么需要？** 实体提取中的 `flush()` 可能因 slug 冲突而失败，如果没有 savepoint，整个请求的事务都会被回滚，页面创建/更新也跟着失败。

### Q20: 项目是如何测试的？

| 层级 | 工具 | 覆盖内容 |
|------|------|---------|
| 单元测试 | pytest | 实体提取、RRF 算法、余弦相似度 |
| 集成测试 | pytest + httpx | 页面 CRUD、图谱遍历、搜索 |
| API 测试 | http.client | 所有端点端到端 |
| 性能 | 暂无 | 需要补充 |

### Q21: BOM 问题遇到过吗？怎么解决的？

**典型 Windows 坑**：`.env` 文件被 VS Code 保存时自动加了 UTF-8 BOM（`\ufeff`），导致 `pydantic-settings` 读取 `base_url` 时变量名变成了 `\ufeffbase_url`。

**解决**：`python -c "content = open('.env','r',encoding='utf-8-sig').read(); open('.env','w',encoding='utf-8').write(content)"`

### Q22: Windows 上 Python HTTP 客户端 502 问题？

**现象**：`urllib.request` 和 `httpx` 访问本地 FastAPI 返回 502，但 `curl.exe` 正常。

**原因**：Windows 的代理自动检测（WinHTTP）与 Python 的 `urllib` 冲突。解决方案：改用 `http.client` 并显式指定 `HTTPConnection`。

---

## 七、扩展与优化

### Q23: 如果要支持百万级数据，架构怎么改？

```mermaid
flowchart LR
    A[客户端] --> B[FastAPI]
    B --> C[PostgreSQL+pgvector]
    B --> D[Faiss ANN 索引]
    B --> E[Redis 缓存]
    B --> F[Celery 异步任务]
```

- **数据库**：SQLite → PostgreSQL（支持并发写 + pgvector 向量索引）
- **搜索引擎**：FTS5 → Elasticsearch（中文分词更好）
- **向量搜索**：全量遍历 → Faiss IVF 索引（毫秒级）
- **异步任务**：同步 API → Celery + RabbitMQ 处理批量导入

### Q24: embedded_truth 和 timeline 为什么要分开？

**面试中展现产品思维：**

```
场景：你收集到一条新信息 "某公司 2024 年估值 100 亿"
  timeline: 追加记录 {date: 2024, summary: "估值100亿", source: "新闻A"}
  compiled_truth: 更新为 "估值100亿"

一个月后，新信息 "某公司 2024 年实际估值 50 亿"
  timeline: 追加记录 {date: 2024, summary: "实际估值50亿", source: "审计报告"}
  compiled_truth: 更新为 "估值50亿"

→ 旧信息没有被删除，只是被新信息"修正"
→ 任何时候都可以回溯到原始证据
→ AI 可以根据完整的 timeline 重新合成 best answer
```

---

## 八、速查表

### 常见面试问题分类

| 类别 | 问题 | 难度 |
|------|------|:----:|
| 项目背景 | 解决了什么问题？和竞品区别？ | ⭐ |
| 架构设计 | 为什么分层？为什么用 SQLite？ | ⭐⭐ |
| 算法原理 | RRF 怎么融合？k=60 怎么来的？ | ⭐⭐⭐ |
| 数据库 | FTS5 原理？CTE 递归？异步 ORM？ | ⭐⭐⭐ |
| 知识图谱 | 实体提取方案？为什么不用 LLM？ | ⭐⭐ |
| 工程实践 | Savepoint 隔离？Windows 兼容性？ | ⭐⭐ |
| 扩展设计 | 百万级怎么搞？分布式改造？ | ⭐⭐⭐⭐ |

### 必背概念

```
RRF        = Reciprocal Rank Fusion, 倒数排名融合
FTS5       = Full-Text Search 5, SQLite 全文检索引擎
CTE        = Common Table Expression, 公用表表达式
BOM        = Byte Order Mark, 字节顺序标记（Windows 编码坑）
savepoint  = SQL 保存点, 子事务隔离
BM25       = Best Matching 25, 经典排序函数
ANN        = Approximate Nearest Neighbor, 近似最近邻搜索
selectinload = SQLAlchemy 预加载策略, 避免 N+1
```

### SOA（Star Observation Action）回答模板

面试中回答技术问题建议用 SOA 模板：

1. **S**ituation：当时遇到了什么问题
2. **O**bservation：我观察到了什么现象
3. **A**ction：我采取了什么行动/方案
4. **R**esult：取得了什么效果/结果

**举例**（回答"RRF 为什么比加权平均好"）：

> **S**：混合检索需要融合 FTS5 的关键词分数和余弦相似度
> **O**：bm25 返回负分 [-∞, 0]，余弦 [0, 1]，直接加权不可比
> **A**：研究了 RRF 算法，采用 rank-based 融合，k=60
> **R**：避免了分数归一化问题，系统对单方法失效有鲁棒性
