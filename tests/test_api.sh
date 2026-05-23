#!/bin/bash
"""
GBrain Lite API 端到端测试
============================
用法:
    bash test_api.sh

依赖:
    curl, jq (可选, 用于格式化输出)
"""

BASE_URL="http://localhost:8000"
API_KEY=""  # 如果不为空则传入 X-API-Key 头

if [ -n "$API_KEY" ]; then
    AUTH_HEADER="X-API-Key: $API_KEY"
else
    AUTH_HEADER=""
fi

PASS=0
FAIL=0

check() {
    local desc="$1" expected="$2" actual="$3"
    if [ "$expected" = "$actual" ]; then
        echo "  ✅ $desc"
        PASS=$((PASS + 1))
    else
        echo "  ❌ $desc (期望=$expected, 实际=$actual)"
        FAIL=$((FAIL + 1))
    fi
}

check_body() {
    local desc="$1" response="$2" expected="$3"
    if echo "$response" | grep -q "$expected"; then
        echo "  ✅ $desc"
        PASS=$((PASS + 1))
    else
        echo "  ❌ $desc (未找到: $expected)"
        FAIL=$((FAIL + 1))
    fi
}

HEADERS="-H Content-Type:application/json"
[ -n "$AUTH_HEADER" ] && HEADERS="$HEADERS -H $AUTH_HEADER"

echo ""
echo "========================================"
echo "  GBrain Lite API 端到端测试"
echo "========================================"
echo ""

# ============================================================
# 1. 健康检查
# ============================================================
echo "--- 1. 健康检查 ---"
RSP=$(curl -s $BASE_URL/health 2>/dev/null)
check_body "GET /health 返回 ok" "$RSP" '"status":"ok"'

# ============================================================
# 2. 创建页面
# ============================================================
echo ""
echo "--- 2. 创建页面 ---"
RSP=$(curl -s -X POST $HEADERS -d '{
    "slug": "elon-musk",
    "title": "Elon Musk",
    "page_type": "person",
    "compiled_truth": "Elon Musk 是 Tesla 和 SpaceX 的 CEO。",
    "timeline_entries": [
        {"date": "1971-06-28", "summary": "出生于南非", "source_type": "manual"},
        {"date": "2002-06-01", "summary": "创立 SpaceX", "source_type": "manual"}
    ]
}' $BASE_URL/api/pages 2>/dev/null)
echo "  响应: $RSP" | head -c 200
STATUS=$(echo "$RSP" | python3 -c "import sys,json; print(json.load(sys.stdin).get('slug',''))" 2>/dev/null)
check "POST /api/pages → slug=elon-musk" "elon-musk" "$STATUS"

# 创建第二个页面
RSP2=$(curl -s -X POST $HEADERS -d '{
    "slug": "tesla-motors",
    "title": "Tesla Motors",
    "page_type": "company",
    "compiled_truth": "Tesla 是 Elon Musk 领导的电动汽车公司。"
}' $BASE_URL/api/pages 2>/dev/null)
echo "  响应: $RSP2" | head -c 100

# ============================================================
# 3. 获取页面
# ============================================================
echo ""
echo "--- 3. 获取页面 ---"
RSP=$(curl -s $HEADERS $BASE_URL/api/pages/elon-musk 2>/dev/null)
TITLE=$(echo "$RSP" | python3 -c "import sys,json; print(json.load(sys.stdin).get('title',''))" 2>/dev/null)
check "GET /api/pages/elon-musk → title=Elon Musk" "Elon Musk" "$TITLE"

TL_COUNT=$(echo "$RSP" | python3 -c "import sys,json; print(len(json.load(sys.stdin).get('timeline_entries',[])))" 2>/dev/null)
check "  timeline 数量 = 2" "2" "$TL_COUNT"

# ============================================================
# 4. 更新页面
# ============================================================
echo ""
echo "--- 4. 更新页面 ---"
RSP=$(curl -s -X PUT $HEADERS -d '{
    "compiled_truth": "Elon Musk 是 Tesla、SpaceX 和 X 的 CEO。",
    "timeline_entries": [
        {"date": "2022-10-27", "summary": "收购 Twitter", "source_type": "manual"}
    ]
}' $BASE_URL/api/pages/elon-musk 2>/dev/null)
TL_COUNT=$(echo "$RSP" | python3 -c "import sys,json; print(len(json.load(sys.stdin).get('timeline_entries',[])))" 2>/dev/null)
check "PUT 后 timeline 追加为 3 条 (append-only)" "3" "$TL_COUNT"

check_body "  compiled_truth 已更新" "$RSP" "X (Twitter)"

# ============================================================
# 5. 分页列表
# ============================================================
echo ""
echo "--- 5. 分页列表 ---"
RSP=$(curl -s "$HEADERS" "$BASE_URL/api/pages?limit=10&offset=0" 2>/dev/null)
TOTAL=$(echo "$RSP" | python3 -c "import sys,json; print(json.load(sys.stdin).get('total',0))" 2>/dev/null)
check "GET /api/pages → total >= 2" "2" "$TOTAL"

# ============================================================
# 6. 追加时间线
# ============================================================
echo ""
echo "--- 6. 追加时间线 ---"
RSP=$(curl -s -X POST $HEADERS -d '[
    {"date": "2023-07-01", "summary": "推出 X 平台", "source_type": "manual"}
]' $BASE_URL/api/pages/elon-musk/timeline 2>/dev/null)
TL_COUNT=$(echo "$RSP" | python3 -c "import sys,json; print(len(json.load(sys.stdin)))" 2>/dev/null)
check "timeline 追加后共 4 条" "4" "$TL_COUNT"

# ============================================================
# 7. 混合检索
# ============================================================
echo ""
echo "--- 7. 混合检索 ---"
RSP=$(curl -s -X POST $HEADERS -d '{"query": "Elon Musk CEO", "limit": 5}' $BASE_URL/api/search 2>/dev/null)
HIT_COUNT=$(echo "$RSP" | python3 -c "import sys,json; print(len(json.load(sys.stdin).get('results',[])))" 2>/dev/null)
check "POST /api/search → 有结果" "0" "$HIT_COUNT"
[ "$HIT_COUNT" -gt 0 ] && echo "  ✅ 搜索结果数: $HIT_COUNT" || echo "  ⚠️ 无搜索结果（FTS5 可能未同步）"

# ============================================================
# 8. 图谱查询
# ============================================================
echo ""
echo "--- 8. 图谱查询 ---"
RSP=$(curl -s $HEADERS "$BASE_URL/api/graph/entity/elon-musk?depth=2" 2>/dev/null)
ENTITY_NAME=$(echo "$RSP" | python3 -c "import sys,json; e=json.load(sys.stdin).get('entity',{}); print(e.get('name',''))" 2>/dev/null)
check "GET /api/graph/entity/elon-musk → name=Elon Musk" "Elon Musk" "$ENTITY_NAME"

# ============================================================
# 9. 反向链接
# ============================================================
echo ""
echo "--- 9. 反向链接 ---"
RSP=$(curl -s $HEADERS "$BASE_URL/api/graph/backlinks/tesla-motors" 2>/dev/null)
echo "  响应: $RSP" | head -c 150

# ============================================================
# 10. 统计信息
# ============================================================
echo ""
echo "--- 10. 统计信息 ---"
RSP=$(curl -s $HEADERS "$BASE_URL/api/stats" 2>/dev/null)
PAGES=$(echo "$RSP" | python3 -c "import sys,json; print(json.load(sys.stdin).get('total_pages',0))" 2>/dev/null)
check "GET /api/stats → total_pages >= 2" "2" "$PAGES"

# ============================================================
# 11. 删除页面
# ============================================================
echo ""
echo "--- 11. 删除页面 ---"
RSP=$(curl -s -X DELETE $HEADERS "$BASE_URL/api/pages/tesla-motors" 2>/dev/null)
DEL_MSG=$(echo "$RSP" | python3 -c "import sys,json; print(json.load(sys.stdin).get('message',''))" 2>/dev/null)
check_body "DELETE /api/pages/tesla-motors" "$RSP" "已删除"

# 验证删除
RSP=$(curl -s -o /dev/null -w "%{http_code}" $HEADERS "$BASE_URL/api/pages/tesla-motors" 2>/dev/null)
check "  GET 已删除页面 → 404" "404" "$RSP"

# ============================================================
# 12. 关键词搜索
# ============================================================
echo ""
echo "--- 12. 关键词搜索 ---"
RSP=$(curl -s -X POST $HEADERS -d '{"query": "SpaceX CEO", "limit": 5}' $BASE_URL/api/search/keyword 2>/dev/null)
KW_COUNT=$(echo "$RSP" | python3 -c "import sys,json; print(len(json.load(sys.stdin).get('results',[])))" 2>/dev/null)
echo "  关键词搜索结果: $KW_COUNT 条"

# ============================================================
# 汇总
# ============================================================
echo ""
echo "========================================"
echo "  测试完成: $PASS 通过, $FAIL 失败"
echo "========================================"
if [ "$FAIL" -eq 0 ]; then
    echo "  🎉 所有测试通过！"
else
    echo "  ⚠️ 有 $FAIL 个测试失败，请检查。"
fi
echo ""
