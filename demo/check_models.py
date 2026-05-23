"""检测千问可用模型"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from app.config import settings
from openai import OpenAI

client = OpenAI(api_key=settings.api_key, base_url=settings.base_url)

models_to_try = [
    "qwen-plus",
    "qwen-turbo",
    "qwen-max",
    "qwen2.5-72b-instruct",
    "qwen2.5-32b-instruct",
    "qwen2.5-14b-instruct",
    "qwen2.5-7b-instruct",
    "qwen3-235b-a3b",
]

for model in models_to_try:
    try:
        r = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": "Hello"}],
            max_tokens=5,
        )
        print(f"  ✅ {model}: 可用 → {r.choices[0].message.content}")
        break
    except Exception as e:
        msg = str(e)
        if "model_not_found" in msg or "does not exist" in msg:
            print(f"  ❌ {model}: 不存在")
        else:
            print(f"  ⚠️ {model}: {msg[:100]}")
