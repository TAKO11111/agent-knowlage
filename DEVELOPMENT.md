# GBrain Lite — 开发架构文档

## 一、项目定位

GBrain Lite 是一个**轻量级知识图谱引擎**，核心能力是 "知识输入 → 实体提取 → 语义索引 → 混合检索 → 图谱查询" 的完整链路。不依赖任何图数据库（Neo4j 等），全部基于 SQLite + 向量嵌入实现。

### 适用场景
- 个人知识库（第二大脑）
- 企业竞品情报分析
- 投研文档智能检索
- 轻量级 RAG（检索增强生成）后端

---

## 二、整体架构

```
┌─────────────────────────────────────────────────────────────┐
│                     Client / Agent                           │
│         (HTTP REST / Python SDK / 千问 LLM)                  │
└─────────────────────────┬───────────────────────────────────┘
                          │
┌─────────────────────────▼───────────────────────────────────┐
│                    FastAPI 路由层 (routers/)                  │
│   pages.py  │  search.py  │  graph.py  │  stats.py           │
│   CRUD+TL    混合检索      图谱查询       统计               │
└─────────────────────────┬───────────────────────────────────┘
                          │
┌─────────────────────────▼───────────────────────────────────┐
│                   中间件 (middleware)                         │
│   CORS  │  请求日志  │  API Key 认证  │  速率限制(60/min)     │
└─────────────────────────┬───────────────────────────────────┘
                          │ Depends(get_db)
┌─────────────────────────▼───────────────────────────────────┐
│                  业务逻辑层 (services/)                       │
│                                                              │
│  page_service.py    实体提取+嵌入生成+CRUD                    │
│  search_service.py  FTS5关键词 + 向量搜索 + RRF 融合          │
│  graph_service.py   5种关系检测 + 递归CTE遍历 + 反向链接      │
│  entity_extractor.py 零LLM实体提取(标记语法/实体字典/正则)    │
│  embedding_service.py 千问API封装 + 余弦相似度 + 向量存储     │
└─────────────────────────┬───────────────────────────────────┘
                          │
┌─────────────────────────▼───────────────────────────────────┐
│                  数据模型层 (models.py + database.py)         │
│                                                              │
│  SQLAlchemy 2.0 异步 ORM                                     │
│  ┌─────────┐ ┌──────────┐ ┌────────┐ ┌───────────────┐      │
│  │  pages  │ │timeline  │ │entities│ │page_embeddings│      │
│  │  (核心) │ │_entries  │ │(图谱)  │ │(向量, BLOB)   │      │
│  └────┬────┘ └────┬─────┘ └───┬────┘ └───────┬───────┘      │
│       └───────┬───┘     ┌─────┘               │              │
│               │         │                      │              │
│         ┌─────▼─────────▼──────┐               │              │
│         │     relations        │               │              │
│         │   (图谱的边, 5种类型) │               │              │
│         └──────────────────────┘               │              │
│                                               │              │
│  SQLite FTS5 (page_fts) ◄──── 触发器同步 ──── pages          │
│  bm25() 全文检索                               │              │
│                                               │              │
│  SQLite 递归 CTE ──── 多层级图谱遍历 ──────────────┘          │
└──────────────────────────────────────────────────────────────┘
```

---

## 三、核心设计决策

### 3.1 为什么用 SQLite 而不是 Neo4j/PostgreSQL？

| 维度 | SQLite + FTS5 | Neo4j | PostgreSQL |
|------|:---:|:---:|:---:|
| 部署复杂度 | ⭐ 零配置 | ⭐⭐⭐ 需要服务 | ⭐⭐ |
| 启动速度 | 毫秒级 | 秒级 | 秒级 |
| 中文 FTS | ⚠️ 需扩展 | 不适用 | ✅ 支持 |
| 递归查询 | ✅ CTE | ✅ 原生 | ✅ CTE |
| 适合规模 | < 10万实体 | 任意规模 | 任意规模 |

结论：**MVP 阶段优先用 SQLite 快速验证**，后续可按需迁移。

### 3.2 为什么不用 LLM 做实体提取？

```
对比维度        | 本方案(正则+字典) | LLM方案
────────────────┼─────────────────┼──────────
每次调用成本    | 0元             | ~0.01元
延迟             | <1ms           | 1-3秒
结果确定性       | 100%            | 可能有幻觉
处理1000文档     | 0.1秒           | >30分钟
可维护性         | 规则需手动更新  | 需做 prompt 工程
```

核心原则：**高频、确定性操作用规则引擎，低频、模糊操作用 LLM**。

### 3.3 RRF (k=60) 为什么比加权平均好？

```
传统加权平均：
  score = w1 * bm25_score + w2 * cosine_sim
  问题: bm25 是 (-∞, 0]，cosine 是 [0, 1]，分数不可直接比较

RRF 融合:
  score(d) = Σ 1/(k + rank_m(d))
  优点: 只看排名，不看原始分数，天然跨方法可比
```

k=60 来自 Cormack et al. 2019，是一个经过大量实验验证的保守值。

### 3.4 compiled_truth + timeline 双段结构

```
compiled_truth (聚合真相)
  ───────────
  可被覆盖、修正、重写
  类似 Wikipedia "条目正文"

timeline (证据链)
  ───────────
  严格 APPEND-ONLY，不可删除/修改
  类似 Wikipedia "编辑历史 + 参考文献"
```

为什么 timeline 必须 append-only？
- **可溯源**：每条知识都能追溯到原始证据
- **抗篡改**：即使 compiled_truth 被错误修改，原始证据链完整
- **增量演进**：新证据追加 → AI 自动重写 compiled_truth

---

## 四、数据流详解

### 4.1 页面创建流程

```
POST /api/pages
  │
  ├── 1. PageService.create_page()
  │     ├── 检查 slug 唯一性
  │     ├── INSERT page
  │     ├── INSERT timeline_entries (如有)
  │     ├── 实体提取 (savepoint 隔离)
  │     └── 嵌入生成 (savepoint 隔离)
  │
  ├── 2. EntityExtractor.extract()
  │     ├── (1) 解析 [[type:slug]] / @Type(Name) 标记语法
  │     ├── (2) 在 EntityDict 中查找已知实体
  │     └── (3) 关键词正则匹配 (兜底)
  │
  ├── 3. GraphService.detect_relations()
  │     ├── 匹配 5 种关系模式
  │     ├── 创建目标实体 (如不存在)
  │     └── 创建 Relation 边
  │
  ├── 4. EmbeddingService.generate_embeddings()
  │     ├── 调用千问 text-embedding-v3 API
  │     └── 存入 page_embeddings 表 (BLOB)
  │
  └── 5. FTS5 触发器自动同步 (数据库层)
        └── pages_ai 触发器: INSERT → 同步 page_fts
```

### 4.2 混合检索流程

```
POST /api/search { query: "mRNA 疫苗公司" }
  │
  ├── 1. 生成查询向量
  │     └── EmbeddingService.generate_embedding(query)
  │
  ├── 2. 并行执行 (asyncio.gather)
  │     ├── keyword_search()
  │     │     └── FTS5 MATCH + bm25() 排序
  │     └── vector_search()
  │           └── 遍历所有 embedding → 余弦相似度 → top-k
  │
  ├── 3. RRF 融合
  │     └── score = Σ 1/(60 + rank_i)
  │
  └── 4. 排序去重 → 返回 top-N
```

### 4.3 图谱遍历流程

```
GET /api/graph/related/ant-group?depth=2&direction=outgoing
  │
  └── SQLite 递归 CTE:
      WITH RECURSIVE graph_traversal AS (
          -- 初始: ant-group 的直接关系
          SELECT e.*, 1 AS depth FROM relations r
          JOIN entities e ON e.id = r.target_entity_id
          WHERE r.source_entity_id = (SELECT id FROM entities WHERE slug='ant-group')
          UNION ALL
          -- 递归: 继续延伸
          SELECT e.*, gt.depth + 1 FROM graph_traversal gt
          JOIN relations r ON r.source_entity_id = (SELECT id FROM entities WHERE slug=gt.slug)
          JOIN entities e ON e.id = r.target_entity_id
          WHERE gt.depth < 2
      )
      SELECT DISTINCT * FROM graph_traversal ORDER BY depth;
```

---

## 五、关键技术实现

### 5.1 SQLAlchemy 异步模式

```python
# 引擎
engine = create_async_engine("sqlite+aiosqlite:///./gbrain.db")

# 会话工厂
AsyncSessionLocal = async_sessionmaker(engine, class_=AsyncSession)

# 依赖注入 (FastAPI)
async def get_db():
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()      # 显式提交
        except Exception:
            await session.rollback()    # 异常回滚
        finally:
            await session.close()       # 关闭连接
```

关键注意点：
- `async with session:` 不会自动 commit，需显式调用
- `onupdate=func.now()` 是 server-side，flush 后不会自动回读，建议用 Python callable: `onupdate=datetime.now`
- `begin_nested()` 创建 savepoint，用于隔离子事务

### 5.2 FTS5 中文搜索优化

当前使用 `unicode61` 分词器，对中文按单字切分。优化方向：

```sql
-- 方案1: 安装 jieba 分词扩展
CREATE VIRTUAL TABLE page_fts USING fts5(
    title, compiled_truth,
    tokenize='unicode61 remove_diacritics 2'
);

-- 方案2: 应用层分词（推荐）
-- 用 jieba 分词后，将空格分隔的词传入 MATCH
query = "mRNA 疫苗 公司"
words = jieba.lcut(query)  # ["mRNA", "疫苗", "公司"]
fts5_query = " AND ".join(f'"{w}"*' for w in words)
```

### 5.3 嵌入向量存储

```python
# 存储
def set_embedding(self, vector: np.ndarray) -> None:
    self.embedding_blob = vector.astype(np.float32).tobytes()

# 读取
def get_embedding(self) -> np.ndarray:
    return np.frombuffer(self.embedding_blob, dtype=np.float32)
```

维度: 1024 (千问 text-embedding-v3)
大小: 4KB/条 (1024 × 4 bytes)

---

## 六、部署与扩展

### 6.1 当前限制

| 限制 | 原因 | 改进方向 |
|------|------|---------|
| 中文搜索弱 | FTS5 unicode61 按字切分 | 集成 jieba 或换 Elasticsearch |
| 向量搜索 O(n) | 全量遍历，<500条可用 | 接入 Faiss / usearch |
| SQLite 单机 | 不支持分布式 | 迁移到 PostgreSQL + pgvector |
| 无用户系统 | MVP 阶段简化 | 加 JWT + users 表 |

### 6.2 扩展路线图

```
Phase 1 (当前): SQLite + FTS5 + 规则提取 → 单机可用
Phase 2:       PostgreSQL + pgvector → 中文 FTS + 向量索引
Phase 3:       Faiss ANN 索引 → 百万级向量搜索
Phase 4:       Celery 异步任务 → 批量导入 + 定时重算
```

---

## 七、项目文件一览

```
app/
├── main.py                  FastAPI 主入口 + 中间件
├── config.py                配置管理 (pydantic-settings)
├── database.py              SQLAlchemy ORM + FTS5 + get_db()
├── models.py                Pydantic 请求/响应模型
├── routers/
│   ├── pages.py             CRUD + Timeline 端点
│   ├── search.py            混合检索端点
│   ├── graph.py             图谱查询端点
│   └── stats.py             统计端点
└── services/
    ├── page_service.py      页面业务逻辑
    ├── search_service.py    FTS5 + 向量 + RRF 融合
    ├── graph_service.py     关系检测 + 图谱遍历
    ├── entity_extractor.py  零LLM实体提取
    └── embedding_service.py 向量生成 + 相似度
tests/                       测试套件
demo/                        演示文档 + Agent
```
