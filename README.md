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

# gpt-image-2 명시 지정(미지정 시 서버 기본 = gpt-image-2-codex)
python chatgpt_cli.py gen "수채화 고양이" --image-model gpt-image-2 -o cat.png

# 옵션
#   --effort 즉시|중간|높음   추론 수준(codex: low|medium|high, 기본 높음)
#   --size 1024x1024|auto     이미지 크기(codex)
#   --format png|jpeg|webp    출력 포맷(codex)
#   --image-model gpt-image-2 이미지 모델 명시(codex, 기본은 서버값 gpt-image-2-codex)
#   --backend web --hidden    브라우저 백엔드(창 화면 밖)
```

> 저장 위치 기본값은 `~/chatgpt-images`(OS별 홈). `CHATGPT_IMAGE_DIR` 환경변수 또는
> `-o`/`-d`로 덮어쓸 수 있다. macOS/Linux/Windows에서 동일하게 동작.
>
> `add_logo.py`(포스터 로고 타이포)는 Pillow가 필요하고(`pip install Pillow`),
> 한글 폰트를 OS별로 자동 탐색한다(mac: Apple SD Gothic Neo). `PILLOW_LOGO_FONT`로 강제 지정 가능.

## Notion 자동 업로드

`--notion` 플래그를 주면 생성한 이미지를 Notion 갤러리 DB에 바로 올린다.
(각 이미지 = DB 1행: 이미지 + 프롬프트 + 모델 + 생성일. `notion_upload.py`, stdlib만 사용)

기본 대상 DB: **필로우맨 - 기획 페이지 → 포스터 디자인 → 생성 이미지 repo (gpt-image-2)**

```bash
# 단일 생성 후 Notion 업로드
python chatgpt_cli.py gen "수채화 고양이" --image-model gpt-image-2 --notion

# 일괄 생성 후 각 장 업로드
python chatgpt_cli.py batch pillowman_prompts.txt --notion --parallel 3

# 옵션
#   --notion             생성 후 Notion 갤러리 DB에 업로드
#   --notion-db <id>     대상 DB id 덮어쓰기(기본: 위 repo)
#   --notion-title <제목> 행 제목 지정(기본: 프롬프트 앞부분)
```

**최초 1회 세팅**(독립 실행 CLI는 자체 Notion 토큰이 필요):

1. https://www.notion.so/my-integrations 에서 **내부 integration** 생성 → *Internal Integration Secret* 복사
2. 대상 DB(또는 상위 '포스터 디자인' 페이지)를 열고 `···` → **Connections** → 그 integration 연결
3. 토큰을 환경변수로:
   ```bash
   export NOTION_TOKEN='ntn_...'          # 또는 secret_...
   export NOTION_DATABASE='...'           # (선택) 기본 DB 바꿀 때
   ```

업로드만 따로 테스트: `python notion_upload.py out/001.png "프롬프트" gpt-image-2`

## 구성

| 파일 | 설명 |
|---|---|
| `chatgpt_cli.py` | CLI 진입점 (login / gen / batch, codex·web 라우팅, `--notion`) |
| `codex_backend.py` | codex-OAuth 백엔드 (HTTP, 의존성 없음) |
| `notion_upload.py` | Notion File Upload API 업로드 백엔드 (의존성 없음) |
| `prompts*.txt` | 예시 프롬프트 |

크레딧: codex 백엔드 방식은 [leeguooooo/chatgpt-imagegen](https://github.com/leeguooooo/chatgpt-imagegen) 참고.
