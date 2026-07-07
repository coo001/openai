#!/usr/bin/env python3
"""스트림 전체를 훑어 실제 이미지 모델(gpt-image-*)이 어디든 노출되는지 확인."""
import json
import time
import codex_backend as cb

auth = cb._load_auth()
access, account_id, version = (*cb._extract_token(auth)[:2], cb._version())

tool = {"type": "image_generation", "output_format": "png", "quality": "high"}
payload = {
    "model": "gpt-5.5", "stream": True,
    "instructions": "You are an image generation assistant.",
    "input": [{"type": "message", "role": "user", "content": [
        {"type": "input_text", "text": "Use the image_generation tool to render a small green leaf on white. Only the image."}]}],
    "tools": [tool], "tool_choice": "auto", "parallel_tool_calls": False, "store": False,
    "reasoning": {"effort": "low", "summary": "auto"},
    "include": ["reasoning.encrypted_content"], "text": {"verbosity": "low"},
}

models = set()
img_hits = []
types = {}


def walk(o):
    if isinstance(o, dict):
        for k, v in o.items():
            if k == "model" and isinstance(v, str):
                models.add(v)
            walk(v)
    elif isinstance(o, list):
        for x in o:
            walk(x)


deadline = time.monotonic() + 150
for evt in cb._stream(cb._headers(access, account_id, version), payload, deadline, 150):
    t = evt.get("type", "?")
    types[t] = types.get(t, 0) + 1
    walk(evt)
    s = json.dumps(evt)
    if "gpt-image" in s:
        img_hits.append(t)

print("event types:", json.dumps(types))
print("all 'model' values seen:", sorted(models))
print("events containing 'gpt-image':", img_hits or "(none)")
