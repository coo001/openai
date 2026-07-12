#!/usr/bin/env python3
"""
chatgpt_cli — ChatGPT 웹 세션을 CLI로 몰아 이미지 생성.

주의: OpenAI 이용약관(자동화/스크래핑 금지) 위반 소지가 있고, 계정 정지 위험이 있다.
본인 계정/본인 책임으로만 사용할 것. 대량 호출일수록 탐지/밴 위험이 커진다.

사용법:
  python chatgpt_cli.py login                       # 1회: 브라우저 떠서 수동 로그인
  python chatgpt_cli.py gen "수채화 고양이" -o cat.png
  python chatgpt_cli.py batch prompts.txt -d out    # 한 줄당 1프롬프트, 랜덤 딜레이
"""
from __future__ import annotations  # PEP 604(str | None) 어노테이션을 Python 3.9에서도 허용

import argparse
import base64
import os
import random
import sys
import time
from pathlib import Path

# playwright는 web 백엔드에서만 필요. codex 백엔드(기본)는 stdlib만 쓰므로
# playwright 미설치 환경에서도 돌아가도록 import를 소프트하게 처리한다.
try:
    from playwright.sync_api import sync_playwright, Error as PWError, TimeoutError as PWTimeout
except ImportError:
    PWError = PWTimeout = Exception

    def sync_playwright(*_a, **_k):
        raise SystemExit(
            "web 백엔드에는 playwright가 필요합니다:\n"
            "  pip install playwright && python -m playwright install chromium\n"
            "(codex 백엔드는 '--backend codex'로 playwright 없이 동작합니다)"
        )

import codex_backend
from concurrent.futures import ThreadPoolExecutor, as_completed

# Windows 콘솔(cp949)에서 한글/em-dash 출력 시 UnicodeEncodeError 크래시 방지
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

CHATGPT_URL = "https://chatgpt.com/"
PROFILE_DIR = str(Path(__file__).parent / "chrome-profile")

# 생성 이미지 기본 저장 위치(코드 repo와 분리). 환경변수로 덮어쓰기 가능.
# 기본값은 OS별 홈 아래(~/chatgpt-images). CHATGPT_IMAGE_DIR로 덮어쓸 수 있다.
IMAGE_DIR = Path(
    os.environ.get("CHATGPT_IMAGE_DIR", str(Path.home() / "chatgpt-images"))
)


def _ts():
    return time.strftime("%Y%m%d-%H%M%S")

# 셀렉터는 ChatGPT UI가 바뀌면 깨질 수 있다. 그때는 여기만 고치면 됨.
SEL_INPUT = "#prompt-textarea"
SEL_SEND = 'button[data-testid="send-button"]'
SEL_STOP = 'button[data-testid="stop-button"]'
SEL_ASSISTANT = '[data-message-author-role="assistant"]'
# 생성/첨부 이미지 URL 패턴 (아바타·UI 아이콘 제외용)
GEN_IMG_PATTERNS = ("backend-api/estuary/content", "oaiusercontent.com", "/backend-api/files/")

LAUNCH_ARGS = ["--disable-blink-features=AutomationControlled"]


def _launch(p, headless: bool, hidden: bool = False):
    """영속 프로필로 컨텍스트 생성. 실제 Chrome 우선, 없으면 번들 Chromium.

    hidden=True: 창을 화면 밖으로 보내 안 보이게(=headful이라 Cloudflare 통과).
    headless=True는 Cloudflare 챌린지에 막히니 대량 자동화엔 hidden 권장.
    """
    args = list(LAUNCH_ARGS)
    if hidden:
        headless = False  # hidden은 headful 전제
        args += ["--window-position=-2400,-2400", "--window-size=1280,900"]
    common = dict(
        user_data_dir=PROFILE_DIR,
        headless=headless,
        args=args,
        viewport={"width": 1280, "height": 900},
    )
    try:
        return p.chromium.launch_persistent_context(channel="chrome", **common)
    except Exception:
        return p.chromium.launch_persistent_context(**common)


def _page(ctx):
    return ctx.pages[0] if ctx.pages else ctx.new_page()


def _is_logged_in(ctx) -> bool:
    for c in ctx.cookies():
        if "session-token" in c.get("name", "") and c.get("value"):
            return True
    return False


def cmd_login(args):
    wait_s = args.wait
    with sync_playwright() as p:
        ctx = _launch(p, headless=False)
        page = _page(ctx)
        page.goto(CHATGPT_URL, wait_until="domcontentloaded")
        print(f"\n[!] 뜬 Chrome 창에서 로그인해라. (최대 {wait_s}s 대기, 로그인 감지되면 자동 저장·종료)")
        print("    (Plus 이상 계정이어야 이미지 생성이 의미 있게 동작함)")
        deadline = time.time() + wait_s
        ok = False
        try:
            while time.time() < deadline:
                if _is_logged_in(ctx):
                    ok = True
                    break
                time.sleep(2.0)
        except PWError:
            # 창이 닫혔어도 로그인 후라면 쿠키는 디스크에 남아있다 → 아래서 재확인
            pass
        try:
            time.sleep(2.0)  # 쿠키 디스크 flush 여유
            ctx.close()
        except PWError:
            pass
    print("[OK] 세션 저장됨:" if ok else "[WARN] 로그인 미확인(창을 일찍 닫았거나 미로그인):", PROFILE_DIR)


def _all_img_srcs(page) -> set:
    return set(
        page.eval_on_selector_all(
            "img", "els => els.map(e => e.currentSrc || e.src).filter(Boolean)"
        )
    )


def _is_gen_img(src: str) -> bool:
    return any(pat in src for pat in GEN_IMG_PATTERNS)


def _wait_generation_done(page, timeout_s: int):
    """전송 후 응답이 끝날 때까지(=stop 버튼 사라질 때까지) 대기."""
    deadline = time.time() + timeout_s
    # stop 버튼이 잠깐 떴다 사라지는 흐름. 우선 떴는지 잠깐 보고, 사라질 때까지 기다림.
    while time.time() < deadline:
        if page.query_selector(SEL_STOP) is None:
            # 이미 끝났거나 아직 시작 안 함 — 짧게 더 보고 종료 간주
            time.sleep(1.5)
            if page.query_selector(SEL_STOP) is None:
                return
        time.sleep(1.0)


def _grab_new_image(page, before: set, timeout_s: int) -> str | None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        for src in _all_img_srcs(page) - before:
            if _is_gen_img(src):
                return src
        time.sleep(1.0)
    return None


def _download(page, src: str) -> bytes:
    """페이지 컨텍스트(=세션 쿠키)로 이미지 fetch → base64 → bytes."""
    data_url = page.evaluate(
        """async (src) => {
            const r = await fetch(src);
            const b = await r.blob();
            return await new Promise(res => {
                const fr = new FileReader();
                fr.onloadend = () => res(fr.result);
                fr.readAsDataURL(b);
            });
        }""",
        src,
    )
    b64 = data_url.split(",", 1)[1]
    return base64.b64decode(b64)


EFFORT_LEVELS = ("즉시", "중간", "높음")  # ChatGPT '추론 수준' 옵션 (Plus 기준 최대=높음)
# web의 한글 라벨 → codex(responses) reasoning effort 매핑
EFFORT_MAP = {"즉시": "low", "중간": "medium", "높음": "high", "none": "low"}


def _set_effort(page, level: str) -> bool:
    """입력창 '추론 수준' 드롭다운에서 level 선택. 실패해도 생성은 진행(소프트)."""
    try:
        dd = None
        for cur in ("높음", "중간", "즉시"):  # 현재 떠있는 라벨로 버튼 식별
            loc = page.get_by_role("button", name=cur)
            if loc.count() > 0:
                dd = loc.first
                break
        if dd is None:
            return False
        dd.click()
        time.sleep(0.7)
        opt = page.get_by_role("menuitemradio", name=level)
        if opt.count() == 0:
            opt = page.get_by_role("menuitem", name=level)
        opt.first.click()
        time.sleep(0.4)
        return True
    except Exception:
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        return False


def _generate_one(page, prompt: str, raw: bool, timeout_s: int, effort: str | None = None) -> bytes:
    text = prompt if raw else f"Generate an image: {prompt}"
    before = _all_img_srcs(page)

    box = page.wait_for_selector(SEL_INPUT, timeout=30_000)
    if effort and effort != "none":
        ok = _set_effort(page, effort)
        if not ok:
            print(f"  [warn] 추론수준 '{effort}' 설정 실패(무시하고 진행)")
    box.click()
    page.keyboard.insert_text(text)
    time.sleep(0.4)

    send = page.query_selector(SEL_SEND)
    if send:
        send.click()
    else:
        page.keyboard.press("Enter")

    time.sleep(2.0)  # 생성 시작 여유
    _wait_generation_done(page, timeout_s)
    src = _grab_new_image(page, before, timeout_s=60)
    if not src:
        raise RuntimeError("생성된 이미지를 못 찾음 (셀렉터 변경/생성 실패/한도 초과 가능)")
    return _download(page, src)


def _model_label(args):
    """업로드 메타에 남길 모델명. codex는 실제 서버 모델(gpt-image-2-codex) 기준."""
    if args.backend == "codex":
        return args.image_model or "gpt-image-2-codex"
    return "web"


def _maybe_notion(args, data, prompt, out_path):
    """--notion이 켜져 있으면 생성 이미지를 Notion 갤러리 DB에 업로드(실패는 소프트)."""
    if not getattr(args, "notion", False):
        return
    try:
        import notion_upload
        url = notion_upload.upload_image(
            data, filename=out_path.name, prompt=prompt,
            model=_model_label(args), database_id=args.notion_db,
            content_type=notion_upload.mime_for(out_path.name),
            title=(args.notion_title or None),
        )
        print(f"    ↳ Notion 업로드: {url}")
    except Exception as e:
        print(f"    ↳ [notion 실패] {e}", file=sys.stderr)


def cmd_gen(args):
    out = Path(args.out) if args.out else IMAGE_DIR / f"gen-{_ts()}.{args.format}"
    out.parent.mkdir(parents=True, exist_ok=True)
    if args.backend == "codex":
        data = codex_backend.generate_image(
            args.prompt, size=args.size, output_format=args.format,
            effort=EFFORT_MAP.get(args.effort, "high"), quality=args.quality,
            timeout=args.timeout, image_model=args.image_model)
        out.write_bytes(data)
        print("[OK]", out, f"({len(data)} bytes) [codex]")
        _maybe_notion(args, data, args.prompt, out)
        return

    with sync_playwright() as p:
        ctx = _launch(p, headless=args.headless, hidden=args.hidden)
        page = _page(ctx)
        page.goto(CHATGPT_URL, wait_until="domcontentloaded")
        try:
            data = _generate_one(page, args.prompt, args.raw, args.timeout, args.effort)
            out.write_bytes(data)
            print("[OK]", out, f"({len(data)} bytes) [web]")
            _maybe_notion(args, data, args.prompt, out)
        finally:
            ctx.close()


def cmd_batch(args):
    prompts = [
        ln.strip()
        for ln in Path(args.file).read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.startswith("#")
    ]
    outdir = Path(args.dir) if args.dir else IMAGE_DIR / f"batch-{_ts()}"
    outdir.mkdir(parents=True, exist_ok=True)
    print(f"[i] {len(prompts)}개 프롬프트 (backend={args.backend}) → {outdir}")

    if args.backend == "codex":
        eff = EFFORT_MAP.get(args.effort, "high")

        def _gen_one(idx, prompt):
            data = codex_backend.generate_image(
                prompt, size=args.size, output_format=args.format,
                effort=eff, quality=args.quality, timeout=args.timeout,
                image_model=args.image_model)
            fp = outdir / f"{idx:03d}.{args.format}"
            fp.write_bytes(data)
            _maybe_notion(args, data, prompt, fp)
            return idx, fp, len(data), prompt

        if args.parallel > 1:
            print(f"[i] 병렬 {args.parallel}개 동시 실행 (codex)")
            with ThreadPoolExecutor(max_workers=args.parallel) as ex:
                futs = {ex.submit(_gen_one, i, p): i for i, p in enumerate(prompts, 1)}
                for fut in as_completed(futs):
                    i = futs[fut]
                    try:
                        idx, fp, n, prompt = fut.result()
                        print(f"[OK] {idx}/{len(prompts)} {fp} ({n}b) - {prompt[:40]}")
                    except Exception as e:
                        print(f"[FAIL] {i}/{len(prompts)} - {e}", file=sys.stderr)
            return

        for i, prompt in enumerate(prompts, 1):
            try:
                idx, fp, n, _ = _gen_one(i, prompt)
                print(f"[OK] {idx}/{len(prompts)} {fp} ({n}b) - {prompt[:40]}")
            except Exception as e:
                print(f"[FAIL] {i}/{len(prompts)} - {e}", file=sys.stderr)
            if i < len(prompts):
                delay = random.uniform(args.min_delay, args.max_delay)
                print(f"    ...{delay:.0f}s 대기")
                time.sleep(delay)
        return

    with sync_playwright() as p:
        ctx = _launch(p, headless=args.headless, hidden=args.hidden)
        page = _page(ctx)
        page.goto(CHATGPT_URL, wait_until="domcontentloaded")
        try:
            for i, prompt in enumerate(prompts, 1):
                try:
                    data = _generate_one(page, prompt, args.raw, args.timeout, args.effort)
                    fp = outdir / f"{i:03d}.png"
                    fp.write_bytes(data)
                    print(f"[OK] {i}/{len(prompts)} {fp} — {prompt[:40]}")
                    _maybe_notion(args, data, prompt, fp)
                except Exception as e:
                    print(f"[FAIL] {i}/{len(prompts)} — {e}", file=sys.stderr)
                if i < len(prompts):
                    delay = random.uniform(args.min_delay, args.max_delay)
                    print(f"    ...{delay:.0f}s 대기")
                    time.sleep(delay)
        finally:
            ctx.close()


def main():
    ap = argparse.ArgumentParser(description="ChatGPT 웹 세션 기반 이미지 생성 CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)

    lg = sub.add_parser("login", help="Chrome 띄워 수동 로그인(1회, 자동감지)")
    lg.add_argument("--wait", type=int, default=600, help="로그인 대기 최대초")
    lg.set_defaults(func=cmd_login)

    g = sub.add_parser("gen", help="단일 이미지 생성")
    g.add_argument("prompt")
    g.add_argument("-o", "--out", default=None, help="저장 경로(기본: 이미지폴더/gen-<시각>.png)")
    g.add_argument("--backend", choices=["codex", "web"], default="codex",
                   help="codex=OAuth 토큰(브라우저X, 기본) / web=브라우저 자동화")
    g.add_argument("--size", default="auto", help="codex: 이미지 크기(예 1024x1024, auto)")
    g.add_argument("--format", default="png", choices=["png", "jpeg", "webp"], help="codex 출력 포맷")
    g.add_argument("--quality", default="high", choices=["auto", "low", "medium", "high"],
                   help="codex: 이미지 화질(기본=high 최고급)")
    g.add_argument("--raw", action="store_true", help="(web) 프롬프트 그대로 전송")
    g.add_argument("--headless", action="store_true", help="(web) 완전 headless(Cloudflare 막힘, 비권장)")
    g.add_argument("--hidden", action="store_true", help="(web) 창을 화면 밖으로(안 보임+통과)")
    g.add_argument("--effort", default="높음", help="추론 수준 즉시/중간/높음(기본=최대) 또는 none")
    g.add_argument("--image-model", default=None,
                   help="codex: 이미지 모델 명시(예 gpt-image-2). 미지정 시 서버 기본(gpt-image-2-codex)")
    g.add_argument("--notion", action="store_true",
                   help="생성 후 Notion 갤러리 DB에 업로드(NOTION_TOKEN 필요)")
    g.add_argument("--notion-db", default=None, help="업로드 대상 Notion DB id(기본: notion_upload의 DB)")
    g.add_argument("--notion-title", default=None, help="Notion 행 제목(기본: 프롬프트 앞부분)")
    g.add_argument("--timeout", type=int, default=240, help="생성 대기 최대초")
    g.set_defaults(func=cmd_gen)

    b = sub.add_parser("batch", help="파일에서 여러 프롬프트 일괄")
    b.add_argument("file")
    b.add_argument("-d", "--dir", default=None, help="저장 폴더(기본: 이미지폴더/batch-<시각>/)")
    b.add_argument("--backend", choices=["codex", "web"], default="codex",
                   help="codex=OAuth 토큰(브라우저X, 기본) / web=브라우저 자동화")
    b.add_argument("--size", default="auto", help="codex: 이미지 크기(예 1024x1024, auto)")
    b.add_argument("--format", default="png", choices=["png", "jpeg", "webp"], help="codex 출력 포맷")
    b.add_argument("--quality", default="high", choices=["auto", "low", "medium", "high"],
                   help="codex: 이미지 화질(기본=high 최고급)")
    b.add_argument("--raw", action="store_true", help="(web) 프롬프트 그대로 전송")
    b.add_argument("--headless", action="store_true", help="(web) 완전 headless(비권장)")
    b.add_argument("--hidden", action="store_true", help="(web) 창을 화면 밖으로(안 보임+통과)")
    b.add_argument("--effort", default="높음", help="추론 수준 즉시/중간/높음(기본=최대) 또는 none")
    b.add_argument("--image-model", default=None,
                   help="codex: 이미지 모델 명시(예 gpt-image-2). 미지정 시 서버 기본(gpt-image-2-codex)")
    b.add_argument("--notion", action="store_true",
                   help="생성 후 각 이미지를 Notion 갤러리 DB에 업로드(NOTION_TOKEN 필요)")
    b.add_argument("--notion-db", default=None, help="업로드 대상 Notion DB id(기본: notion_upload의 DB)")
    b.add_argument("--notion-title", default=None, help="Notion 행 제목(기본: 프롬프트 앞부분)")
    b.add_argument("--parallel", type=int, default=1, help="codex: 동시 생성 수(권장 ≤4)")
    b.add_argument("--timeout", type=int, default=240)
    b.add_argument("--min-delay", type=float, default=20.0, help="배치 간 최소 대기초(순차 모드)")
    b.add_argument("--max-delay", type=float, default=45.0, help="배치 간 최대 대기초")
    b.set_defaults(func=cmd_batch)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
