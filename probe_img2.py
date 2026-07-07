#!/usr/bin/env python3
"""gpt-image-2 가용성 프로브: 기본 응답 메타 확인 + image_generation 툴에 model 지정 시도."""
import json
import time
import codex_backend as cb

auth = cb._load_auth()
access, account_id, refresh = cb._extract_token(auth)
version = cb._version()


def run(label, image_model=None, main_model="gpt-5.5"):
    tool = {"type": "image_generation", "output_format": "png", "quality": "high"}
    if image_model:
        tool["model"] = image_model
    payload = {
        "model": main_model,
        "stream": True,
        "instructions": "You are an image generation assistant.",
        "input": [{"type": "message", "role": "user", "content": [
            {"type": "input_text",
             "text": "Use the image_generation tool to render a small blue ceramic cup on white. Output only the image."}]}],
        "tools": [tool],
        "tool_choice": "auto",
        "parallel_tool_calls": False,
        "store": False,
        "reasoning": {"effort": "low", "summary": "auto"},
        "include": ["reasoning.encrypted_content"],
        "text": {"verbosity": "low"},
    }
    deadline = time.monotonic() + 150
    try:
        data, meta = cb._post_for_image(cb._headers(access, account_id, version), payload, deadline, 150)
        print(f"[{label}] OK {len(data)}b  meta={json.dumps(meta, ensure_ascii=False)[:600]}")
    except Exception as e:
        print(f"[{label}] ERR {str(e)[:500]}")


run("default(이미지모델 미지정)")
run("tool.model=gpt-image-2", image_model="gpt-image-2")
run("tool.model=gpt-image-1", image_model="gpt-image-1")
