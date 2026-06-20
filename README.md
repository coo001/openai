# chatgptimage

ChatGPT 구독 계정으로 **API 키 없이** 이미지를 생성하는 CLI. 두 가지 백엔드:

- **`codex`** (기본, 권장) — `~/.codex/auth.json`의 ChatGPT OAuth 토큰으로
  `chatgpt.com/backend-api/codex/responses`에 직접 요청. 브라우저·Cloudflare 없음(headless).
  병렬 생성 가능. **Codex-usage 미터를 소비**함.
- **`web`** — Playwright로 로그인된 Chrome 세션을 직접 조작. Cloudflare 통과를 위해
  창을 띄움(또는 화면 밖 `--hidden`). 느리고 잘 깨지지만 무료 이미지 한도를 씀.

> ⚠️ **경고 / 면책**
> 이건 OpenAI의 **비공식 내부 엔드포인트**를 사용하며, 이용약관(자동화/스크래핑 금지)에
> 어긋날 수 있다. **계정 정지 위험**이 있고, OpenAI가 언제든 막을 수 있다.
> 본인 계정·본인 책임의 개인/학습 용도로만 사용할 것. 공개 서비스 백엔드로 쓰지 말 것.

## 설치

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt   # web 백엔드용 playwright
.venv/Scripts/python -m playwright install chromium        # web 백엔드만 필요
```

- **codex 백엔드**: 의존성 없음(stdlib만). Codex CLI 로그인 필요:
  `npm i -g @openai/codex && codex login`
- **web 백엔드**: playwright + 1회 로그인(`python chatgpt_cli.py login`)

## 사용법

```bash
# 단일 (codex 기본)
python chatgpt_cli.py gen "수채화 고양이" -o cat.png

# 일괄 (한 줄당 1프롬프트)
python chatgpt_cli.py batch prompts.txt -d out

# 병렬 (동시 N개, 권장 ≤4)
python chatgpt_cli.py batch prompts6.txt -d out --parallel 3

# 옵션
#   --effort 즉시|중간|높음   추론 수준(codex: low|medium|high, 기본 높음)
#   --size 1024x1024|auto     이미지 크기(codex)
#   --format png|jpeg|webp    출력 포맷(codex)
#   --backend web --hidden    브라우저 백엔드(창 화면 밖)
```

## 구성

| 파일 | 설명 |
|---|---|
| `chatgpt_cli.py` | CLI 진입점 (login / gen / batch, codex·web 라우팅) |
| `codex_backend.py` | codex-OAuth 백엔드 (HTTP, 의존성 없음) |
| `prompts*.txt` | 예시 프롬프트 |

크레딧: codex 백엔드 방식은 [leeguooooo/chatgpt-imagegen](https://github.com/leeguooooo/chatgpt-imagegen) 참고.
