#!/usr/bin/env python3
"""Codex-OAuth 백엔드: 브라우저 없이 ChatGPT 구독으로 이미지 생성.

chatgpt.com/backend-api/codex/responses 에 ~/.codex/auth.json(=codex login)의
OAuth 토큰으로 직접 요청 → SSE에서 base64 이미지 추출. Cloudflare/창 없음(headless OK).

주의:
- 비공식 내부 엔드포인트. OpenAI가 언제든 막거나 계정 제재 가능.
- Codex-usage 미터를 소비함(무료 이미지 한도가 아님).
leeguooooo/chatgpt-imagegen 의 codex 백엔드(text→image)를 충실히 포팅.
"""
import base64
import json
import os
import re
import sys
import time
import uuid
import urllib.request
import urllib.parse
import urllib.error
from pathlib import Path

CODEX_BACKEND = "https://chatgpt.com/backend-api/codex/responses"
OAUTH_TOKEN_URL = "https://auth.openai.com/oauth/token"
OAUTH_CLIENT_ID = "app_EMoamEEZ73f0CkXaXp7hrann"  # Codex CLI의 공개 client id
FALLBACK_VERSION = "0.130.0"
AUTH_PATH = Path.home() / ".codex" / "auth.json"
VERSION_PATH = Path.home() / ".codex" / "version.json"

DEFAULT_MODEL = os.environ.get("CHATGPT_IMAGEGEN_MODEL", "gpt-5.5")
DEFAULT_TIMEOUT = 300
DEFAULT_STALL = 120.0


class CodexError(RuntimeError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def _load_auth():
    if not AUTH_PATH.exists():
        raise CodexError(
            f"{AUTH_PATH} 없음. Codex CLI 설치(`npm i -g @openai/codex`) 후 `codex login` 먼저."
        )
    return json.loads(AUTH_PATH.read_text(encoding="utf-8"))


def _extract_token(auth):
    """(access_token, account_id, refresh_token). OAuth tokens 블록만 사용(OPENAI_API_KEY는 무시)."""
    tokens = auth.get("tokens")
    if not isinstance(tokens, dict):
        return None, None, None
    g = lambda k: tokens.get(k) if isinstance(tokens.get(k), str) else None
    return g("access_token"), g("account_id"), g("refresh_token")


def _version():
    floor = FALLBACK_VERSION
    try:
        if VERSION_PATH.exists():
            v = json.loads(VERSION_PATH.read_text(encoding="utf-8")).get("latest_version")
            if isinstance(v, str) and re.fullmatch(r"\d+\.\d+\.\d+", v):
                pv = tuple(int(p) for p in v.split("."))
                pf = tuple(int(p) for p in floor.split("."))
                return v if pv >= pf else floor
    except Exception:
        pass
    return floor


def _headers(token, account_id, version):
    sid = str(uuid.uuid4())
    h = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
        "Accept": "text/event-stream",
        "Connection": "Keep-Alive",
        "version": version,
        "session_id": sid,
        "x-client-request-id": sid,
        "User-Agent": f"codex_cli_rs/{version} (Windows NT 10.0; x64) chatgpt-imagegen",
        "originator": "codex_cli_rs",
    }
    if account_id:
        h["chatgpt-account-id"] = account_id
    return h


def _payload(prompt, size, output_format, model, effort, quality, image_model=None):
    user_text = (
        "Use the image_generation tool to render the following. "
        f"Request: {prompt}. Output format: {output_format}."
    )
    if size and size != "auto":
        user_text += f" Size: {size}."
    if quality and quality != "auto":
        user_text += f" Image quality: {quality}."
    user_text += " Do not include explanatory text — produce only the image."

    image_tool = {"type": "image_generation", "output_format": output_format}
    if size and size != "auto":
        image_tool["size"] = size
    if quality and quality != "auto":
        image_tool["quality"] = quality
    # 이미지 모델 명시 지정(예: gpt-image-2). None이면 서버 기본값을 그대로 사용
    # (관측상 서버 기본은 gpt-image-2-codex).
    if image_model:
        image_tool["model"] = image_model

    return {
        "model": model,
        "stream": True,
        "instructions": "You are an image generation assistant.",
        "input": [
            {"type": "message", "role": "user",
             "content": [{"type": "input_text", "text": user_text}]}
        ],
        "tools": [image_tool],
        "tool_choice": "auto",
        "parallel_tool_calls": False,
        "store": False,
        "reasoning": {"effort": effort, "summary": "auto"},
        "include": ["reasoning.encrypted_content"],
        "text": {"verbosity": "low"},
    }


def _refresh_token(refresh_token, timeout=30):
    data = urllib.parse.urlencode({
        "client_id": OAUTH_CLIENT_ID,
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "scope": "openid profile email",
    }).encode("utf-8")
    req = urllib.request.Request(OAUTH_TOKEN_URL, data=data, method="POST", headers={
        "Accept": "application/json",
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": f"codex_cli_rs/{FALLBACK_VERSION} chatgpt-imagegen",
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")
        err = ""
        try:
            err = json.loads(body).get("error", "")
        except Exception:
            pass
        if err == "invalid_grant":
            raise CodexError("refresh_token 만료 — `codex login` 재실행 필요.", status=e.code)
        raise CodexError(f"token refresh 실패: HTTP {e.code} ({err})", status=e.code)


def _persist(original, refreshed):
    tokens = original.setdefault("tokens", {})
    for k in ("access_token", "refresh_token", "id_token"):
        if isinstance(refreshed.get(k), str):
            tokens[k] = refreshed[k]
    original["last_refresh"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    tmp = AUTH_PATH.with_name(".auth.tmp")
    tmp.write_text(json.dumps(original, indent=2), encoding="utf-8")
    os.replace(tmp, AUTH_PATH)  # os.replace는 Windows에서도 원자적


def _stream(headers, body, deadline, stall):
    req = urllib.request.Request(
        CODEX_BACKEND, data=json.dumps(body).encode("utf-8"),
        headers=headers, method="POST",
    )
    initial = max(1.0, min(30.0, deadline - time.monotonic()))
    resp = urllib.request.urlopen(req, timeout=initial)
    try:  # per-read 타임아웃을 stall로 완화(SSE 중간 침묵 대비)
        resp.fp.raw._sock.settimeout(min(stall, max(1.0, deadline - time.monotonic())))
    except Exception:
        pass
    buf = []
    try:
        for raw in resp:
            if time.monotonic() >= deadline:
                raise CodexError("stream이 전체 타임아웃 초과")
            line = raw.decode("utf-8", errors="ignore").rstrip("\r\n")
            if line == "":
                if not buf:
                    continue
                payload = "\n".join(buf)
                buf = []
                if payload == "[DONE]":
                    return
                try:
                    yield json.loads(payload)
                except Exception:
                    pass
            elif line.startswith("data:"):
                c = line[len("data:"):]
                if c.startswith(" "):
                    c = c[1:]
                buf.append(c)
            # : (comment), event:, id: 등은 무시
    finally:
        resp.close()


def _post_for_image(headers, payload, deadline, stall):
    image_b64 = None
    item_meta = {}
    seen = {}
    fail = None
    try:
        for evt in _stream(headers, payload, deadline, stall):
            t = evt.get("type", "?")
            seen[t] = seen.get(t, 0) + 1
            if t in ("error", "response.failed"):
                d = None
                r = evt.get("response")
                if isinstance(r, dict) and isinstance(r.get("error"), dict):
                    d = r["error"].get("message") or r["error"].get("code")
                if isinstance(evt.get("error"), dict):
                    d = evt["error"].get("message") or d
                d = d or evt.get("message") or evt.get("code")
                if d:
                    fail = str(d)
            if t == "response.output_item.done":
                item = evt.get("item")
                if (isinstance(item, dict) and item.get("type") == "image_generation_call"
                        and isinstance(item.get("result"), str)):
                    image_b64 = item["result"]
                    item_meta = {k: v for k, v in item.items() if k != "result"}
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")
        raise CodexError(f"HTTP {e.code}: {body[:600]}", status=e.code)
    except urllib.error.URLError as e:
        raise CodexError(f"네트워크 오류: {e.reason}")

    if not image_b64:
        evs = ", ".join(sorted(seen)) or "(none)"
        if fail:
            raise CodexError(f"백엔드 생성 실패: {fail} (events: {evs})")
        raise CodexError(f"이미지 미반환 (events: {evs})")
    return base64.b64decode(image_b64, validate=True), item_meta


def generate_image(prompt, size="auto", output_format="png", model=DEFAULT_MODEL,
                   effort="high", quality="high", timeout=DEFAULT_TIMEOUT, stall=DEFAULT_STALL,
                   image_model=None):
    """프롬프트 → 이미지 bytes. 실패 시 CodexError.

    image_model: image_generation 툴에 쓸 이미지 모델을 명시 지정(예: 'gpt-image-2').
                 None이면 서버 기본값(관측상 gpt-image-2-codex)을 사용.
    """
    auth = _load_auth()
    access, account_id, refresh = _extract_token(auth)
    if not access:
        raise CodexError(
            "~/.codex/auth.json에 ChatGPT OAuth access_token 없음. `codex login` 필요."
        )
    version = _version()
    payload = _payload(prompt, size, output_format, model, effort, quality, image_model)
    deadline = time.monotonic() + timeout

    def _call(tok):
        return _post_for_image(_headers(tok, account_id, version), payload, deadline, stall)

    try:
        data, meta = _call(access)
    except CodexError as e:
        if e.status in (401, 403) and refresh:
            refreshed = _refresh_token(refresh)
            new = refreshed.get("access_token")
            if isinstance(new, str) and new:
                try:
                    _persist(auth, refreshed)
                except Exception:
                    pass
                data, meta = _call(new)
            else:
                raise
        else:
            raise

    if meta.get("quality") or meta.get("size"):
        print(f"[codex] applied quality={meta.get('quality')} size={meta.get('size')}",
              file=sys.stderr)
    return data


if __name__ == "__main__":
    import sys
    p = sys.argv[1] if len(sys.argv) > 1 else "a red origami crane on black background"
    out = sys.argv[2] if len(sys.argv) > 2 else "codex_out.png"
    data = generate_image(p)
    Path(out).write_bytes(data)
    print(f"[OK] {out} ({len(data)} bytes)")
