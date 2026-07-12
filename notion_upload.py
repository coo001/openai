#!/usr/bin/env python3
"""Notion 업로드 백엔드: 생성 이미지를 Notion 갤러리 DB에 자동 업로드.

의존성 없음(stdlib만). Notion File Upload API(단일 파트, ≤20MB)를 그대로 사용:
  1) POST /v1/file_uploads            → file_upload id 발급
  2) POST /v1/file_uploads/{id}/send  → 실제 파일 바이트 전송(multipart)
  3) POST /v1/pages                   → DB에 행 생성(cover=썸네일, Files 속성=원본)

준비물(1회):
  - Notion 내부 integration 생성 → Internal Integration Secret 발급
    (https://www.notion.so/my-integrations)
  - 대상 DB(또는 상위 '포스터 디자인' 페이지)를 그 integration과 '연결(Connect)'
  - 환경변수 NOTION_TOKEN=<secret> 설정

환경변수:
  NOTION_TOKEN     (필수)  integration secret
  NOTION_DATABASE  (선택)  기본 업로드 대상 DB id (CLI --notion-db로 덮어씀)
  NOTION_VERSION   (선택)  API 버전(기본 2022-06-28)
"""
import json
import os
import urllib.request
import urllib.error
import uuid
from datetime import date

API_BASE = "https://api.notion.com/v1"
NOTION_VERSION = os.environ.get("NOTION_VERSION", "2022-06-28")

# 포스터 디자인 → '생성 이미지 repo (gpt-image-2)' 갤러리 DB (기본 대상)
DEFAULT_DATABASE = os.environ.get("NOTION_DATABASE", "0662400add464a4188e3ee0a0e1e2be7")

# DB 스키마 속성명(생성 시 그대로 사용). DB를 바꾸면 여기만 맞추면 됨.
PROP_TITLE = "이름"
PROP_PROMPT = "프롬프트"
PROP_MODEL = "모델"
PROP_DATE = "생성일"
PROP_FILENAME = "파일명"
PROP_FILES = "이미지"

_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


class NotionError(RuntimeError):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def mime_for(suffix_or_name: str) -> str:
    """확장자(또는 파일명)로 MIME 추정. 미상이면 image/png."""
    s = suffix_or_name.lower()
    for ext, mime in _MIME.items():
        if s.endswith(ext):
            return mime
    return "image/png"


def _token() -> str:
    tok = os.environ.get("NOTION_TOKEN")
    if not tok:
        raise NotionError(
            "NOTION_TOKEN 환경변수가 없습니다. Notion integration secret을 설정하세요.\n"
            "  1) https://www.notion.so/my-integrations 에서 integration 생성\n"
            "  2) 대상 DB/페이지를 해당 integration과 Connect\n"
            "  3) export NOTION_TOKEN=<secret>"
        )
    return tok


def _headers(extra=None):
    h = {
        "Authorization": f"Bearer {_token()}",
        "Notion-Version": NOTION_VERSION,
    }
    if extra:
        h.update(extra)
    return h


def _post_json(path: str, body: dict, timeout=60) -> dict:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"{API_BASE}{path}", data=data, method="POST",
        headers=_headers({"Content-Type": "application/json"}),
    )
    return _send(req, timeout)


def _send(req, timeout) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")
        msg = body[:600]
        try:
            msg = json.loads(body).get("message", msg)
        except Exception:
            pass
        raise NotionError(f"HTTP {e.code}: {msg}", status=e.code)
    except urllib.error.URLError as e:
        raise NotionError(f"네트워크 오류: {e.reason}")


def _multipart(field_name: str, filename: str, content_type: str, payload: bytes):
    """단일 파일 multipart/form-data 본문과 Content-Type 헤더를 만든다."""
    boundary = "----chatgptcli" + uuid.uuid4().hex
    pre = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode("utf-8")
    post = f"\r\n--{boundary}--\r\n".encode("utf-8")
    return pre + payload + post, f"multipart/form-data; boundary={boundary}"


def upload_bytes(data: bytes, filename: str, content_type: str, timeout=120) -> str:
    """File Upload 생성 + 파일 전송 → 완료된 file_upload id 반환."""
    created = _post_json("/file_uploads", {
        "filename": filename,
        "content_type": content_type,
    })
    upload_id = created.get("id")
    if not upload_id:
        raise NotionError(f"file_upload id 미발급: {json.dumps(created)[:300]}")

    body, ctype = _multipart("file", filename, content_type, data)
    req = urllib.request.Request(
        f"{API_BASE}/file_uploads/{upload_id}/send", data=body, method="POST",
        headers=_headers({"Content-Type": ctype}),
    )
    sent = _send(req, timeout)
    if sent.get("status") not in (None, "uploaded"):
        raise NotionError(f"파일 전송 상태 이상: {sent.get('status')}")
    return upload_id


def _rich(text: str):
    return {"rich_text": [{"type": "text", "text": {"content": (text or "")[:1900]}}]}


def create_db_row(database_id, title, prompt, model, filename, date_str,
                  cover_upload_id, file_upload_id, block_upload_id, timeout=60) -> str:
    """DB에 이미지 1행 생성. cover=갤러리 썸네일, Files 속성=원본, 본문=이미지 블록.

    cover를 file_upload로 세팅하는 건 워크스페이스/버전에 따라 거부될 수 있어,
    실패 시 cover 없이 자동 재시도한다(썸네일은 갤러리 카드 미리보기 설정으로 대체).
    페이지 URL 반환.
    """
    props = {
        PROP_TITLE: {"title": [{"type": "text", "text": {"content": (title or filename)[:200]}}]},
        PROP_PROMPT: _rich(prompt),
        PROP_MODEL: _rich(model),
        PROP_FILENAME: _rich(filename),
        PROP_DATE: {"date": {"start": date_str}},
        PROP_FILES: {"files": [{
            "type": "file_upload", "name": filename,
            "file_upload": {"id": file_upload_id},
        }]},
    }
    children = [{
        "object": "block", "type": "image",
        "image": {"type": "file_upload", "file_upload": {"id": block_upload_id}},
    }]
    base = {
        "parent": {"database_id": database_id},
        "properties": props,
        "children": children,
    }
    try:
        page = _post_json("/pages", {**base, "cover": {
            "type": "file_upload", "file_upload": {"id": cover_upload_id}}}, timeout)
    except NotionError as e:
        if e.status != 400:
            raise
        page = _post_json("/pages", base, timeout)  # cover 없이 재시도
    return page.get("url", "(url 없음)")


def upload_image(data: bytes, filename: str, prompt: str = "", model: str = "",
                 database_id: str = None, content_type: str = None,
                 title: str = None, created: str = None) -> str:
    """이미지 bytes를 Notion 갤러리 DB에 업로드하고 페이지 URL 반환.

    cover(썸네일)·Files 속성·본문 블록은 각각 별도 file_upload로 올린다
    (file_upload는 첨부 지점당 1회 사용이 안전하므로 3회 업로드).
    """
    _token()  # 조기 실패
    database_id = database_id or DEFAULT_DATABASE
    content_type = content_type or mime_for(filename)
    date_str = created or date.today().isoformat()

    cover_id = upload_bytes(data, filename, content_type)
    file_id = upload_bytes(data, filename, content_type)
    block_id = upload_bytes(data, filename, content_type)
    return create_db_row(
        database_id, title or (prompt[:60] if prompt else filename),
        prompt, model, filename, date_str, cover_id, file_id, block_id,
    )


if __name__ == "__main__":
    import sys
    from pathlib import Path

    if len(sys.argv) < 2:
        print("사용: python notion_upload.py <이미지파일> [프롬프트] [모델]")
        raise SystemExit(2)
    p = Path(sys.argv[1])
    prompt = sys.argv[2] if len(sys.argv) > 2 else ""
    model = sys.argv[3] if len(sys.argv) > 3 else "gpt-image-2-codex"
    url = upload_image(p.read_bytes(), filename=p.name, prompt=prompt, model=model)
    print("[OK] Notion:", url)
