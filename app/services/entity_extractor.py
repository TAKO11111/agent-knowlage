"""
实体提取器 — 不调用 LLM，纯字符串匹配构建知识图谱
====================================================

设计原则
--------
GBrain 的核心特色是「零 LLM 调用」构建知识图谱。
这意味着所有实体和关系的识别都基于：
1. 显式标记语法（推荐用户使用）
2. 关键词正则匹配（兜底方案）
3. 已有实体字典匹配（避免重复）

为什么不调用 LLM？
- 成本：LLM API 按 token 计费，知识图谱构建是高频操作
- 可预测：字符串匹配结果 100% 确定，不会出现幻觉
- 速度：毫秒级 vs LLM 秒级延迟
- 隐私：文本不需要发送到外部 API

缺点：
- 召回率低：只能识别预设模式，无法理解隐含语义
- 维护成本：需要持续更新关键词库和正则规则
- 无法处理歧义：比如 "苹果" 是水果还是公司
"""

import logging
import re
from typing import Optional

logger = logging.getLogger(__name__)


# ======================================================================
# 1. 实体标记语法解析
# ======================================================================
#
# GBrain 支持两种显式标记语法，用户可在 compiled_truth 中嵌入：
#
#   Wiki 风格： [[person:elon-musk]]    → 实体类型 + slug
#   AT 风格：   @Person(Elon Musk)      → 实体类型 + 显示名
#
# 支持的类型关键字：
#   person / people / p
#   company / org / organization
#   concept / topic / t
#   event / e
#

# 标记语法正则
# 匹配 [[type:slug]] 或 [[type:name]] 以及 @Type(Name)
MARKUP_RE = re.compile(
    r"""
    \[\[                                 # 开标签 [[
        (\w+)                            # 类型 (person/company/...)
        \s*:\s*                           # 冒号分隔
        ([^\]]+)                         # slug 或名称
    \]\]                                 # 闭标签 ]]
    |
    @                                    # AT 符号
    (\w+)                                # 类型 (Person/Company/...)
    \s*\(                                # 开括号 (
        ([^)]+)                          # 名称
    \)                                   # 闭括号 )
    """,
    re.VERBOSE | re.IGNORECASE,
)

# 类型关键字 → 标准实体类型映射
TYPE_ALIASES: dict[str, str] = {
    "person": "person",
    "people": "person",
    "p": "person",
    "company": "company",
    "org": "company",
    "organization": "company",
    "concept": "concept",
    "topic": "concept",
    "t": "concept",
    "event": "event",
    "e": "event",
}


def parse_markup(text: str) -> list[dict]:
    """
    从文本中解析显式标记语法，提取实体。

    返回:
        [{"name": "...", "slug": "...", "entity_type": "...", "matched_by": "markup"}, ...]
    """
    results = []
    seen = set()

    for match in MARKUP_RE.finditer(text):
        # [[type:slug]] 模式
        if match.group(1):
            raw_type = match.group(1).strip().lower()
            raw_name = match.group(2).strip()
        # @Type(Name) 模式
        else:
            raw_type = match.group(3).strip().lower()
            raw_name = match.group(4).strip()

        entity_type = TYPE_ALIASES.get(raw_type, "concept")
        # 生成标准化 slug
        slug = _to_slug(raw_name)

        key = (slug, entity_type)
        if key not in seen:
            seen.add(key)
            results.append({
                "name": raw_name,
                "slug": slug,
                "entity_type": entity_type,
                "matched_by": "markup",
            })

    return results


# ======================================================================
# 2. 全局实体字典（缓存数据库中的已知实体）
# ======================================================================

class EntityDict:
    """
    全局实体字典，缓存数据库中已有的实体。

    用于在提取时快速匹配已知实体，避免重复创建。
    可通过 load() 从数据库刷新。

    用法:
        await EntityDict.load(db)         # 从数据库加载
        EntityDict.lookup("elon-musk")    # 按 slug 查找
        EntityDict.search("Tesla")        # 按名称模糊搜索
    """

    _entities: dict[str, dict] = {}       # slug → entity_info
    _name_index: dict[str, str] = {}      # name → slug
    _loaded: bool = False

    @classmethod
    async def load(cls, db_session) -> None:
        """
        从数据库加载所有已知实体到缓存。
        应在服务启动时或数据变更后调用。
        """
        from sqlalchemy import select
        from app.database import Entity

        result = await db_session.execute(select(Entity))
        entities = result.scalars().all()

        cls._entities.clear()
        cls._name_index.clear()

        for ent in entities:
            info = {
                "id": ent.id,
                "name": ent.name,
                "slug": ent.slug,
                "entity_type": ent.entity_type,
            }
            cls._entities[ent.slug] = info
            cls._name_index[ent.name.lower()] = ent.slug

        cls._loaded = True
        logger.info(f"实体字典已加载: {len(entities)} 个实体")

    @classmethod
    def lookup(cls, slug: str) -> Optional[dict]:
        """按 slug 查找实体。"""
        return cls._entities.get(slug)

    @classmethod
    def search(cls, name: str) -> Optional[dict]:
        """按名称（模糊匹配）查找实体。"""
        key = name.strip().lower()
        slug = cls._name_index.get(key)
        if slug:
            return cls._entities.get(slug)
        return None

    @classmethod
    def search_fuzzy(cls, name: str) -> list[dict]:
        """
        模糊搜索：返回名称中包含关键词的所有实体。

        例如 search_fuzzy("Tesla") 会匹配 "Tesla", "Tesla Motors"
        """
        key = name.lower()
        results = []
        for slug, info in cls._entities.items():
            if key in info["name"].lower():
                results.append(info)
        return results

    @classmethod
    def all(cls) -> dict[str, dict]:
        """返回所有实体的副本。"""
        return dict(cls._entities)

    @classmethod
    def is_loaded(cls) -> bool:
        return cls._loaded

    @classmethod
    def add_to_cache(cls, entity) -> None:
        """将新创建的实体加入缓存（避免重复查询数据库）。"""
        info = {
            "id": entity.id,
            "name": entity.name,
            "slug": entity.slug,
            "entity_type": entity.entity_type,
        }
        cls._entities[entity.slug] = info
        cls._name_index[entity.name.lower()] = entity.slug


# ======================================================================
# 3. 关键词正则匹配（兜底方案）
# ======================================================================

# 关系关键词 → 提取的目标角色名、关系类型、源实体类型
# 每条: (pattern, relation_type, source_type, capture_group)
RELATION_KEYWORDS: list[tuple[re.Pattern, str, str, int]] = [
    # works_at（就职）
    (re.compile(r"(?:是|现任|担任)\s*(.+?)\s*(?:的)?\s*CEO", re.IGNORECASE), "works_at", "person", 1),
    (re.compile(r"CEO\s*(?:of|at|兼)\s*(.+?)(?:[。，,.]|$)", re.IGNORECASE), "works_at", "person", 1),
    (re.compile(r"(?:工作|任职|就职)\s*(?:于|在|at)\s*(.+?)(?:[。，,.]|$)", re.IGNORECASE), "works_at", "person", 1),
    (re.compile(r"入职\s*(.+?)(?:[。，,.]|$)", re.IGNORECASE), "works_at", "person", 1),
    (re.compile(r"works?\s*at\s+(.+?)(?:[.,;]|$)", re.IGNORECASE), "works_at", "person", 1),

    # invested_in（投资）
    (re.compile(r"投资\s*(?:了)?\s*(.+?)(?:[。，,.]|$)", re.IGNORECASE), "invested_in", "person", 1),
    (re.compile(r"invested?\s*in\s+(.+?)(?:[.,;]|$)", re.IGNORECASE), "invested_in", "person", 1),

    # founded（创立）
    (re.compile(r"(?:创立|创建|创办|成立)\s*(?:了)?\s*(?:的)?\s*(.+?)(?:[。，,.]|$)", re.IGNORECASE), "founded", "person", 1),
    (re.compile(r"found(?:ed)?\s+(.+?)(?:[.,;]|$)", re.IGNORECASE), "founded", "person", 1),

    # advises（顾问）
    (re.compile(r"(?:担任|作为)\s*(.+?)\s*(?:的)?\s*(?:顾问|董事)", re.IGNORECASE), "advises", "person", 1),
    (re.compile(r"顾问\s*(?:于|of|at)\s*(.+?)(?:[。，,.]|$)", re.IGNORECASE), "advises", "person", 1),
    (re.compile(r"(?:顾问|董事)\s*(?:委员会)?\s*(?:成员)?", re.IGNORECASE), "advises", "person", 0),

    # attended（参会、就读）
    (re.compile(r"毕业于\s*(.+?(?:大学|学院|学校))", re.IGNORECASE), "attended", "person", 1),
    (re.compile(r"就读\s*(?:于|at)\s*(.+?)(?:[。，,.]|$)", re.IGNORECASE), "attended", "person", 1),
    (re.compile(r"(?:参加|参与|出席)\s*(?:了)?\s*(.+?)(?:[。，,.]|$)", re.IGNORECASE), "attended", "person", 1),
]


def extract_keyword_entities(text: str) -> list[dict]:
    """
    通过关键词正则匹配从文本中提取候选实体。

    返回:
        [{"name": "...", "relation_type": "...", "matched_by": "keyword"}, ...]
    """
    if not text:
        return []

    results = []
    seen = set()

    for pattern, rel_type, src_type, group_idx in RELATION_KEYWORDS:
        for match in pattern.finditer(text):
            # 有些模式没有捕获组（group_idx=0 表示全匹配）
            if group_idx == 0:
                continue
            raw_name = _clean_name(match.group(group_idx))
            if not raw_name or raw_name in seen:
                continue
            seen.add(raw_name)
            results.append({
                "name": raw_name,
                "slug": _to_slug(raw_name),
                "relation_type": rel_type,
                "source_type": src_type,
                "matched_by": "keyword",
            })

    return results


# ======================================================================
# 4. 统一的实体提取入口
# ======================================================================

class EntityExtractor:
    """
    实体提取器 — 整合三种提取方式。

    优先级:
        1. 标记语法 [[...]] / @(...)  —— 显式声明，最高优先级
        2. 实体字典匹配                —— 已知实体名匹配
        3. 关键词正则匹配              —— 兜底方案
    """

    @staticmethod
    async def extract(
        db_session,
        text: str,
    ) -> list[dict]:
        """
        从文本中提取所有实体，去重后返回。

        流程:
        1. 解析标记语法
        2. 关键词正则匹配
        3. 合并结果，去重

        Args:
            db_session: 数据库会话（用于加载实体字典）
            text: 待提取文本

        Returns:
            [{"name", "slug", "entity_type", "matched_by", "relation_type"}, ...]
        """
        if not text:
            return []

        # 确保实体字典已加载
        if not EntityDict.is_loaded():
            await EntityDict.load(db_session)

        all_found: list[dict] = []

        # 1. 标记语法提取（最高优先级）
        markup_results = parse_markup(text)
        all_found.extend(markup_results)

        # 2. 关键词正则提取
        keyword_results = extract_keyword_entities(text)
        for kr in keyword_results:
            # 尝试在实体字典中匹配
            known = EntityDict.search(kr["name"])
            if known:
                # 使用已知实体的 slug 和类型覆盖
                kr["slug"] = known["slug"]
                kr["entity_type"] = known["entity_type"]
                kr["matched_by"] = "entity_dict"
            all_found.append(kr)

        # 3. 去重（按 (slug, entity_type) 去重，保留第一个出现的结果）
        seen = set()
        deduped = []
        for item in all_found:
            key = (item.get("slug", ""), item.get("entity_type", ""))
            if key not in seen and key[0]:
                seen.add(key)
                deduped.append(item)

        return deduped

    @staticmethod
    def extract_sync(text: str) -> list[dict]:
        """
        同步版本：仅使用标记语法和关键词匹配，不查数据库。

        适用于无需实体字典的场景（如测试或批量预处理）。
        """
        if not text:
            return []

        results = []
        results.extend(parse_markup(text))
        results.extend(extract_keyword_entities(text))

        # 去重
        seen = set()
        deduped = []
        for item in results:
            key = (item.get("slug", ""), item.get("entity_type", ""))
            if key not in seen and key[0]:
                seen.add(key)
                deduped.append(item)
        return deduped


# ======================================================================
# 5. 辅助函数
# ======================================================================

def _to_slug(name: str) -> str:
    """将实体名转为 URL 友好的 slug。"""
    slug = re.sub(r'[^a-z0-9\u4e00-\u9fff]+', '-', name.lower()).strip('-')
    if not slug:
        slug = f"entity-{abs(hash(name)) & 0xffffff}"
    return slug


def _clean_name(raw: str) -> str:
    """清洗实体名称：去除尾部标点、空格。"""
    name = raw.strip()
    name = name.rstrip(".,;:!?、，。；：！？）)】〕》」』】　　 ")
    if len(name) > 100:
        name = name[:100]
    return name
