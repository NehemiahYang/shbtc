# 성현벧엘교회 앱 (shbtc-app)

성현벧엘교회의 **새벽 말씀 배달 · 교인 소통 앱**을 실제 서버에 올리고 안드로이드 APK로 만들기 위한 저장소입니다.
Flask(Python) + SQLite 서버 하나와, 그 서버에 접속하는 안드로이드 앱(Capacitor)으로 이루어져 있습니다.

- 화면 : `index.html` (교인용 앱 화면 전체)
- 서버 : `app.py` (말씀·게시판·댓글·기도·달란트 API, SQLite 저장)
- 앱 껍데기 : `mobile/` (Capacitor — 같은 화면을 안드로이드 앱으로 감쌈)
- APK 자동 빌드 : `.github/workflows/build-apk.yml`

---

## 1. 서버 올리기 (Render — 가장 간단)

### 방법 A. 블루프린트로 한 번에 (권장)

1. [render.com](https://render.com) 가입 → **New +** → **Blueprint**
2. 이 저장소(`NehemiahYang/shbtc`)를 고르면 `render.yaml` 을 읽어 서버와 디스크를 그대로 만듭니다.
   `render.yaml` 은 **Starter 플랜 + 영구 디스크 1GB** 운영 설정입니다 — 결제 카드가 등록되어 있어야 만들 수 있습니다(요금은 아래 '요금' 안내 참고).
   이때 담임목사 비밀번호(`PASTOR_INIT_PASSWORD`)와 담임목사 가입 코드(`PASTOR_SIGNUP_CODE`)를 입력하라고 나옵니다 — 2번 항목을 보고 정하세요.
3. 몇 분 뒤 `https://shbtc-app.onrender.com` 같은 주소가 생깁니다.
4. 주소 뒤에 `/healthz` 를 붙여 `{"ok":true,...}` 가 보이면 서버가 살아 있는 것입니다.

### 방법 B. 손으로 만들기

1. **New +** → **Web Service** → 이 저장소 선택
2. 설정
   - Runtime : **Python**
   - Build Command : `pip install -r requirements.txt`
   - Start Command : `gunicorn app:app --bind 0.0.0.0:$PORT --workers 2 --threads 4 --timeout 60`
   - Health Check Path : `/healthz`
3. 환경변수
   - `DATA_DIR` = `/var/data` (**디스크를 붙였을 때만.** 디스크 없이 무료로 쓰면 넣지 마세요 — 앱 폴더의 `church.sqlite3` 에 저장됩니다)
   - `PYTHON_VERSION` = `3.12.6`
   - `SEED_DEMO` = `1` (예시 교인·예시 글로 시작) 또는 `0` (빈 교회로 시작)
   - `PASTOR_INIT_PASSWORD` = 담임목사 첫 비밀번호 (8자 이상, 직접 정합니다 — 2번 항목)
   - `PASTOR_SIGNUP_CODE` = 담임목사 가입 확인 코드 (교회 내부에서만 공유, 2번 항목)
4. **Disk** → Add Disk : Name `shbtc-data`, Mount Path `/var/data`, Size `1GB` (Starter 플랜 이상에서만 가능)

> **요금 — Starter 플랜 + 디스크 1GB**
> 이 저장소의 `render.yaml` 은 운영 설정입니다 : Starter 플랜(월 $7) + 영구 디스크 1GB(월 $0.25).
> 교인 글·계정이 디스크(`/var/data`)에 남아 재배포·재시작해도 사라지지 않고, 15분 미접속으로 잠들지도 않습니다.
> 화면만 잠깐 확인하고 싶을 때는 `render.yaml` 에서 `plan: free` 로 내리고 `disk:` 블록과 `DATA_DIR` 을 빼면 결제 카드 없이 배포됩니다(대신 재배포 때마다 데이터가 지워집니다).
> 서버를 켜 두는 시간에 따라 요금이 조금 더 나올 수 있으니 Render **Billing** 화면에서 확인하세요.

### 다른 호스팅도 됩니다

- **Railway** : New Project → Deploy from GitHub → 같은 저장소, 같은 Build/Start 명령, 그리고 **Volume** 을 `/var/data` 에 붙이고 `DATA_DIR=/var/data`.
- **Fly.io / VPS** : `git clone` 후 `pip install -r requirements.txt` → `gunicorn app:app --bind 0.0.0.0:8000`. SQLite 파일이 지워지지 않는 폴더를 `DATA_DIR` 로 지정.
- 로컬에서 먼저 보기 :

  ```bash
  pip install -r requirements.txt
  python3 app.py            # http://127.0.0.1:5099
  # 또는
  PORT=5099 gunicorn app:app --bind 0.0.0.0:5099
  ```

서버는 `GET /` 에서 화면(`index.html`)을, `GET /church.jpg` · `GET /logo.jpg` 에서 사진을 함께 내려 줍니다.
API 는 모두 `/api/...` 아래에 있습니다.

### 접근 권한 (누가 무엇을 볼 수 있나)

첫 접속은 로그인 화면이 아니라 **오늘의 새벽 말씀**으로 열립니다. 로그인은 상단 `로그인` 버튼이나 설정에서 언제든 할 수 있습니다.

| 화면 · 기능 | 비로그인 방문자 | 로그인한 교인 |
| --- | --- | --- |
| 새벽 말씀 읽기 · 찬송 듣기 | O | O |
| 은혜 · 아멘 반응 | O (브라우저마다 한 번) | O (달란트 +10) |
| 묵상 댓글 | O (이름 선택 · 비우면 익명) | O (본인 이름 · 달란트 +10) |
| 기도요청 · 질문있어요 목록 | O | O |
| 기도요청 글쓰기 | O (이름 선택 · 비우면 익명) | O (익명 번호 · 달란트 +20) |
| 🔒 비공개(잠금) 기도요청 | X (작성 불가 · 목록에도 안 보임) | 작성자 본인과 담임목사만 |
| 기도할게요 · 공감이 돼요 | O | O |
| 기도요청 댓글 | X (로그인 안내 · API 401) | O |
| 기도요청 글 삭제 | X | 담임목사만 (`/api/board/delete`) |
| 와닿는 말씀 저장 | X (로그인 안내) | O (+ 저장한 말씀 모아보기) |
| 교인 게시판 | X (로그인 안내 · `/api/load` 의 `posts` 는 빈 배열) | O |
| 내 달란트 · 저장한 말씀 | X (로그인 안내) | O |

비로그인 반응의 중복은 브라우저마다 발급되는 익명 키(`X-Guest` 헤더 · `shbtc_guest` 쿠키)로 막습니다. 교인 게시판 관련 `/api/board/post`(community) · `/api/post`(community) · `/api/board/comment` 는 로그인 없으면 401 을 돌려줍니다.

---

## 2. 환경변수와 첫 담임목사 계정

이 저장소에는 **비밀번호·인증 코드가 들어 있지 않습니다.** 서버는 아래 두 값을 환경변수로만 받습니다.

| 환경변수 | 쓰임 | 없으면 |
| --- | --- | --- |
| `PASTOR_INIT_PASSWORD` | 담임목사 계정(`yanghw`)의 첫 비밀번호 | 알려진 기본 비밀번호를 만들지 않습니다. 담임목사 계정은 비밀번호가 비어 있어 로그인할 수 없습니다. |
| `PASTOR_SIGNUP_CODE` | 담임목사로 회원가입할 때 입력하는 확인 코드 | 담임목사 가입이 막힙니다(성도 가입은 그대로 됩니다). |

### 값을 넣는 곳

- **블루프린트로 만들 때 (방법 A)** : `render.yaml` 에 두 값이 `sync: false` 로 들어 있어, Blueprint 를 만드는 화면에서 값을 직접 입력하라고 묻습니다. 여기서 넣은 값이 환경변수로 저장됩니다.
- **손으로 만든 서비스 (방법 B)** : Render 대시보드 → 서비스 선택 → **Environment** → Add Environment Variable → 두 값을 넣고 저장합니다.
- **값 고르기**
  - `PASTOR_INIT_PASSWORD` : 8자 이상. 다른 곳에서 쓰지 않는 새 비밀번호를 권합니다. (8자보다 짧으면 서버가 무시하고 담임목사 계정을 만들지 않습니다.)
  - `PASTOR_SIGNUP_CODE` : 교회 안에서만 공유하는 긴 임의의 문자열. 성도들에게는 알려 주지 마세요.
- 값을 바꾸면 저장(재배포) 뒤부터 새 값이 적용됩니다. 단, **이미 비밀번호가 있는 담임목사 계정은 환경변수로 덮어쓰지 않습니다** — 앱에서 바꾼 비밀번호를 배포가 지우지 않도록 하기 위해서입니다.

### 처음 로그인

1. 배포할 때 `PASTOR_INIT_PASSWORD` 를 정해 두면, 첫 접속 때 담임목사 계정 `yanghw` 가 그 비밀번호로 만들어집니다. (`SEED_DEMO=1` 이면 예시 교인·예시 글도 함께 생깁니다.)
2. 아이디 `yanghw` (또는 등록된 휴대폰 번호)와 그 비밀번호로 로그인합니다.
3. 첫 로그인 뒤에는 **앱 → 내 정보 → 비밀번호 변경** 에서 새 비밀번호로 바꾸는 것을 권합니다.
4. 예시 교인 계정(`eunhye`, `junho` …)은 화면 확인용이며 로그인할 수 없는 비밀번호로 만들어집니다. 실제 교인은 각자 회원가입합니다.

### 담임목사 계정을 직접 만들고 싶다면

`SEED_DEMO=0` (빈 교회) 으로 배포한 뒤, 앱의 **회원가입**에서 아이디·비밀번호·이름·휴대폰 번호를 넣고 **담임목사**를 고르고, `PASTOR_SIGNUP_CODE` 에 넣어 둔 코드를 입력하면 첫 담임목사 계정이 만들어집니다.

### 비밀번호를 잊었을 때

- 앱 로그인 화면의 **비밀번호 찾기** 에서 아이디(`yanghw`)와 등록된 휴대폰 번호를 넣으면 새 비밀번호를 정할 수 있습니다.
- 처음부터 다시 시작하려면: Render → 서비스 → Environment 에서 `PASTOR_INIT_PASSWORD` 를 새 값으로 바꾸고, 디스크의 `church.sqlite3` 를 지운 뒤 재배포합니다. (교인 글도 함께 사라지니 먼저 백업하세요.) 디스크를 쓰는 지금 설정에서는 **재배포해도 데이터가 그대로 남습니다.**

---

## 3. 안드로이드 APK 만들기

### 방법 A. GitHub Actions 에서 (서버만 있으면 바로)

1. GitHub 저장소 → **Actions** → 왼쪽 **안드로이드 APK 빌드** → **Run workflow**
2. `server_url` 에 1번에서 만든 서버 주소를 넣습니다. 예: `https://shbtc-app.onrender.com`
   - 앱 이름·패키지 ID 는 그대로 두어도 됩니다. (패키지 ID `kr.or.shbtc.app` 은 한 번 정하면 바꾸지 마세요. 나중에 앱을 업데이트할 때 같은 ID 여야 덮어 설치됩니다.)
3. 15~25분쯤 뒤 실행이 끝나면, 그 실행 화면 아래 **Artifacts → shbtc-app-apk** 에서 `shbtc-app.apk` 를 내려받습니다.
4. 카카오톡·문자·교회 홈페이지로 이 파일을 교인분들께 보내면, 휴대폰에서 **출처를 알 수 없는 앱 설치 허용** 후 설치됩니다.
   (아이콘은 교회 로고, 실행 화면은 크림색 바탕에 로고로 만들어집니다.)

### 방법 B. 내 컴퓨터에서

준비물 : Node.js 20 이상, JDK 21, Android SDK

```bash
cd mobile
npm install
SERVER_URL=https://shbtc-app.onrender.com node scripts/configure.mjs
npx cap add android
cp -R android-res/. android/app/src/main/res/
cd android && ./gradlew assembleDebug
# 결과 : mobile/android/app/build/outputs/apk/debug/app-debug.apk
```

Android Studio 로 열어 보고 싶으면 `npx cap open android` 를 쓰면 됩니다.

> 지금 만들어지는 것은 **debug APK** 입니다. 교인분들께 파일로 나눠 주는 용도로는 충분합니다.
> Google Play 스토어에 올리려면 서명 키(keystore)를 따로 만들어 `release` 빌드로 올려야 하고, 이때 패키지 ID 와 서명 키를 잃어버리면 업데이트가 불가능하니 안전하게 보관해야 합니다.

---

## 4. 폴더 구조

```
app.py                     서버 (Flask + SQLite) — 화면·이미지도 함께 내려 줌
index.html                 교인용 앱 화면 (한 파일에 모두 들어 있음)
church.jpg, logo.jpg       교회 사진 · 로고
fonts/                     웹폰트 (마루 부리 400·600·700 — 큰 제목·말씀 본문용)
requirements.txt           서버에 필요한 파이썬 패키지
Procfile                   gunicorn 실행 명령 (Heroku 계열)
render.yaml                Render 블루프린트
mobile/                    Capacitor 안드로이드 앱 껍데기
  capacitor.config.json    앱 ID·이름·접속 서버 주소 (빌드할 때 다시 씀)
  scripts/configure.mjs    서버 주소를 설정 파일에 써 넣는 스크립트
  www/index.html           서버에 연결이 안 될 때 보이는 안내 화면
  android-res/             앱 아이콘·스플래시 이미지 (mipmap/drawable)
nextgen.py                 주일학교 「말씀 탐험대」 서버 (/nextgen · /api/nextgen/...)
nextgen.html               주일학교 화면 (한 파일 — 제목 Jua · 본문 NanumSquareRound)
nextgen_seed.json          주일학교 주간 본문·퀴즈·퍼즐·주중 미션 자료 (설교문이 확인된 주일까지, DB에 없는 주간만 더함)
fonts/nextgen/             주일학교 글꼴 (Jua-Regular · NanumSquareRound Regular/Bold, woff2)
tools/make_icons.py        logo.jpg 로 아이콘·스플래시를 다시 만드는 스크립트
.github/workflows/build-apk.yml   GitHub Actions APK 빌드
```

데이터베이스 파일(`church.sqlite3`)과 `.env` 같은 비밀 값은 `.gitignore` 로 제외되어 있습니다. **저장소에 절대 올리지 마세요.**

## 5. 운영 메모

- **보안** : 비밀번호·인증 코드는 Render(또는 쓰는 호스팅)의 환경변수에만 두세요. `render.yaml` 에는 값이 아니라 `sync: false` 자리만 있습니다. 저장소에 값을 적어 커밋하면 공개 저장소이므로 누구나 볼 수 있습니다.
- **백업** : 모든 교인 글·계정은 서버의 `DATA_DIR/church.sqlite3`(DATA_DIR 을 두지 않으면 앱 폴더의 `church.sqlite3`) 한 파일에 있습니다. 이 파일만 복사해 두면 백업이 됩니다. (백업할 때는 서버를 잠시 멈추거나 `sqlite3 church.sqlite3 ".backup backup.sqlite3"` 를 쓰세요.)
- **사진** : 게시판 사진은 DB 안에 저장됩니다(장당 150KB 이하). 디스크 1GB 면 사진 5천 장 남짓입니다.
- **요금·플랜** : 지금은 Starter 플랜 + 디스크 1GB(월 $7.25 선)입니다. 무료 웹 서비스는 15분쯤 접속이 없으면 잠들고 다음 접속에 30초쯤 걸리며, 디스크를 붙일 수 없어 재배포 때마다 글이 지워집니다 — 교인들이 매일 아침 말씀을 보는 앱이라면 Starter 를 쓰세요.
- **주소가 바뀌면** : 서버 주소가 바뀌면 APK 를 다시 만들어 배포해야 합니다. (앱은 정해진 서버 주소로 접속합니다.)
- **글꼴** : 본문·버튼은 Pretendard(무료 웹폰트, jsDelivr에서 불러옴), 큰 제목과 말씀 본문·구절·기도문은 마루 부리(네이버 한글한글 아름답게)입니다. 마루 부리는 `fonts/` 안의 파일을 먼저 쓰고, 없으면 네이버 CDN에서 받습니다. 글꼴 파일을 바꾸려면 `fonts/`의 파일을 갈아 끼우고 `app.py` 의 `STATIC_FILES` 목록도 함께 고치세요.
- **말씀 예약 발행** : 담임목사로 로그인하면 날짜·시간을 정해 새벽 6시에 말씀이 올라오도록 예약할 수 있습니다.

### 버전과 업데이트 내역 (v1.5.0 부터 · 지금은 v1.5.4)

앱 화면의 버전 표시와 「업데이트 내역」(스플래시 아래 `ver 1.5.4 · 성현벧엘교회 | 업데이트 내역 ▾`, 설정의 「업데이트 내역」)은 모두 `index.html` 한 파일 안에서 관리합니다. 화면에 버전을 보여 주는 곳은 여러 곳이지만, 고칠 곳은 두 군데뿐입니다.

1. `index.html` 의 `const APP_VERSION = '1.5.4';` — 설정 화면·업데이트 내역 창의 버전 글자는 모두 이 값을 씁니다.
2. 같은 파일 스플래시의 `<span>ver 1.5.4 · 성현벧엘교회</span>` — 첫 화면은 앱이 뜨기 전에 보이는 글자라 파일에 직접 적혀 있습니다.
3. `CHANGELOG` 배열 맨 위에 그 버전 항목을 하나 더합니다(`ver`, `date`, `ko`, `en`, `latest:true`). 바로 아래 항목의 `latest:true` 는 지웁니다.

- 영어 화면의 버전 글자는 `I18N_PATTERNS` 의 규칙(`ver 1.5.1 · Sung Hyun Bethel Church` 등)이 숫자를 그대로 살려 바꿔 주므로, 버전을 올릴 때 영어 문구를 따로 고치지 않아도 됩니다.
- 커밋하고 `main` 에 푸시하면 Render 가 자동으로 다시 배포합니다(1~2분). 배포 뒤 스플래시 아래 알약 버튼을 눌러 새 항목이 맨 위에 `최신` 배지로 보이는지 확인하세요.
- 버전 번호는 앞자리는 크게 바뀐 개편, 가운데는 새 기능, 끝자리는 문구·오류 수정에 씁니다(v1.5.0 → v1.5.1 → v1.6.0).

## 6. 검색 노출 (네이버 · 구글 SEO)

네이버·구글에서 "성현벧엘교회", "관악구 새벽 말씀", "생명의 삶 큐티" 같은 검색으로 앱이 보이도록 서버가 아래 주소를 함께 내려 줍니다.

| 주소 | 내려 주는 것 |
| --- | --- |
| `GET /robots.txt` | 크롤러 안내(`Allow: /`, `Disallow: /api/`)와 sitemap 주소 |
| `GET /sitemap.xml` | 첫 화면(매일 갱신) + 발행된 새벽 말씀 `/sermon/<날짜>` 목록 |
| `GET /` | 오늘 화면(평일: 최신 새벽 말씀 · 토·일: 이번 주 주일 주보)에 맞춘 `<title>` · description · keywords · og · canonical + 본문 요약 |
| `GET /sermon/<날짜>` | 그 날의 말씀 화면(같은 앱). 발행된 말씀이 없는 날짜면 최신 말씀으로 폴백 |
| `GET /jubo` · `GET /jubo/<날짜>` | 인쇄 주보 2쪽 웹진 뷰어(공개). 스마트처치 주보 사진 2장을 그대로 불러와 1쪽/2쪽으로 넘겨 봅니다. 특별 절기(성탄·송구영신) 순서지도 날짜로 열립니다 |
| `GET /api/jubo` | 저장된 주보 목록 + 최신 주보의 사진 주소(JSON) |
| `GET /special/<날짜>` | 특별 절기 예배 말씀 배달 — 성탄 감사 예배(`2026-12-25`) · 송구영신 예배(`2026-12-31`) 전용 화면 |
| `GET /assets/bulletins/<날짜>/page1.webp` · `page2.webp` | 특별 절기 예배 순서지 그림(앱에 함께 담은 파일) |

- **본문 요약(`#seo-ssr-summary`)** : 자바스크립트를 실행하지 않는 크롤러(네이버 Yeti 등)도 말씀 본문·찬송·핵심 구절·묵상·기도와 주일 예배 안내를 읽을 수 있도록, 서버가 실제 글자로 함께 내려 줍니다. 브라우저는 앱이 뜨는 순간 이 덩어리를 지우므로 화면에 중복되거나 깜빡이지 않습니다.
- **소유권 확인** : 서치어드바이저·서치 콘솔에서 받은 값을 환경변수에 넣으면 `<head>` 에 자동으로 나갑니다. 환경변수를 넣지 않아도 `app.py` 의 기본값(`NAVER_SITE_VERIFICATION_DEFAULT`, `GOOGLE_SITE_VERIFICATION_DEFAULT`)으로 두 태그가 그대로 나갑니다.
  - `NAVER_SITE_VERIFICATION` → `<meta name="naver-site-verification" content="...">`
  - `GOOGLE_SITE_VERIFICATION` → `<meta name="google-site-verification" content="...">`
  - `PUBLIC_SITE_URL` (선택) : 주소가 `https://shbtc-app.onrender.com` 이 아닐 때 canonical·sitemap 에 쓸 주소.
- **검색 키워드** : `app.py` 의 `SEO_KEYWORDS` 목록이 `<meta name="keywords">` 로 나갑니다. 낱말을 더하거나 빼려면 그 목록만 고치면 됩니다.
- **방문 통계** : 검색 로봇(`Yeti`, `Googlebot`, `Bingbot` 등)과 점검 도구의 요청은 `Today N명`(순 방문자)에 세지 않습니다(`NO_VISIT_UA_RE`). 직접 확인할 때는 `X-No-Visit: 1` 헤더나 `?nolog=1` 을 붙이세요.

## 6-1. 주보 웹진 (`/jubo`)

- 주보 사진은 서버 디스크에 저장하지 않습니다. `sunday_bulletins.image_urls_json` 에는 스마트처치 S3 주소 문자열만 담고, 뷰어의 `<img src>` 가 그 주소를 직접 불러옵니다.
- 주소를 뽑는 곳은 `smartchurch_bulletin_image_urls()` — 상세 페이지 본문(`content-html`) 안의 `online_weekly/` 이미지 가운데 앞의 두 장(1면·2면)입니다. 교회 로고·네이버 지도는 주소에 `online_weekly/` 가 없어 자연스럽게 빠집니다.
- 저장된 주보가 여럿이면 뷰어 위쪽에 날짜 고르기 드롭다운이 생깁니다(`/jubo/<날짜>`). 없는 날짜로 들어오면 최신 주보로 보냅니다.
- 화면 파일은 저장소 루트의 `jubo.html` 입니다. 디자인·동작은 `work/jubo_viewer/template.html` 에서 왔고, 교인용이라 관리(파일 올리기) 화면은 뺐습니다.
- 서버가 켜진 뒤 한 번, 사진 주소가 비어 있는 최근 주보 몇 편을 스마트처치에서 다시 읽어 주소만 채우는 보강 작업을 뒤에서 돌립니다(`backfill_bulletin_images`). 담임목사님이 `주보 새로 가져오기` 를 누를 때도 함께 채워집니다.
- 검색 등록 순서: ① 네이버 서치어드바이저 / 구글 서치 콘솔에 사이트 추가 → ② 소유권 확인(환경변수) → ③ `sitemap.xml` 제출 → ④ `robots.txt` 확인.
- **특별 절기 예배 순서지** : 성탄 감사 예배·송구영신 예배처럼 절기에만 드리는 특별 예배 순서지는 `assets/bulletins/<날짜>/page1.webp`(표지) · `page2.webp`(예배 순서)로 앱에 담습니다. `app.py` 의 `SPECIAL_BULLETINS` 에 날짜별 제목·드롭다운 이름·OG 문구를 적어 두었고, 그 폴더에 그림 두 장이 있는 날짜만 `/jubo` 목록에 나타납니다. 드롭다운에는 `2026년 12월 25일 (성탄 감사 예배)` 처럼 보이고, 날짜를 비운 기본 `/jubo` 는 특별 순서지보다 **주일 주보 중 가장 최근 것**(예: `2026-12-20`)을 엽니다. `2026-12-31` 송구영신 예배 순서지는 `assets/bulletins/2026-12-31/` 에 `page1.webp` · `page2.webp` 만 넣으면 순서지 버튼과 목록이 저절로 켜집니다. 화면에 실리는 그림 주소에는 파일 내용 해시(`/assets/bulletins/2026-12-31/page2.webp?v=…`)가 붙으므로, 같은 이름의 그림 파일을 수정본으로 바꿔 커밋하면 30일 캐시에 가리지 않고 새 그림이 바로 보입니다.

## 6-1-1. 특별 절기 예배 말씀 배달 (`/special/<날짜>`)

평일 새벽 말씀 배달(`/`)과 예약 말씀(`sermons`)은 전혀 건드리지 않고, 절기에만 드리는 특별 예배 말씀을 같은 다섯 영역(본문·찬송·핵심 구절 / 도입 인사 / 묵상 포인트 1·2 / 함께 드리는 기도 / 마무리 축복·서명)으로 전하는 전용 화면입니다. 서버가 `special.html` 한 장에 내용을 채워 내려 줍니다.

| 주소 | 내용 |
| --- | --- |
| `GET /special/2026-12-25` | 성탄 감사 예배 말씀 배달 — 누가복음 2장 25~32절 「내 눈이 주의 구원을 보았사오니」, 상단·중간 `📄 성탄 감사 예배 순서지 보기` → `/jubo/2026-12-25` |
| `GET /special/2026-12-31` | 송구영신 예배 말씀 배달 — 누가복음 2장 36~38절 「감사와 기도의 자리로 여는 새해」, 순서지는 준비 중 안내(그림이 들어오면 버튼으로 바뀜) |

- 글·본문·기도 제목은 `app.py` 의 `SPECIAL_SERVICES` 한 곳에서 고치면 됩니다. 설교문 원문은 `work/special_2026/` 에 있습니다.
- 성경 본문 전문은 싣지 않고 본문 배지를 누르면 갓피아 성경으로 연결하며, 하단에 대한성서공회 저작권 안내를 둡니다.
- 두 화면은 서로 `▶ 이어지는 송구영신 예배 말씀 보기` · `◀ 지난 성탄 감사 예배 말씀 보기` 로 이어지고, `공유하기`(모바일 공유 창) · `링크 복사` · `성현벧엘교회 웹앱으로` 버튼이 있습니다.
- 이 화면은 방문 통계(`Today N명`)를 올리지 않습니다.


## 6-1-2. 주일 예배 준비 화면 — 항목별 수정 · 소식 전문 노출

토요일·주일 첫 화면 「주일 예배 준비 화면」(`sunday_bulletins`)에서 담임목사님이 주보 내용을 그 자리에서 고칩니다.

- **항목별 「수정」 버튼** : 담임목사(`yanghw`, `role='pastor'`)로 로그인한 한국어 화면에서만 보입니다(일반 교인·비로그인·영어 화면에는 없습니다). 예배 시간·장소, 말씀 본문, 설교 제목·설교자, 핵심 메시지, 교회 주요 소식 및 일정의 각 항목을 누르면 그 자리에 입력칸과 `저장`·`취소`가 열립니다.
- **저장 API** : `POST /api/admin/sunday-bulletin/update` — `{"sunday_date":"2026-12-20","fields":{"passage":"…"}}` 또는 `{"sunday_date":"…","news_index":0,"news":{"title":"…","body":"…"}}`. 기존 `X-Token` 담임목사 검증(`_bulletin_pastor`)을 그대로 쓰고, 보낸 칸만 바꿔 저장합니다. 저장 뒤 화면은 `refreshBoth()` 로 새로고침 없이 바로 바뀝니다. `주보 새로 가져오기`(동기화)를 누르면 스마트처치 원문으로 덮어쓰니, 수정한 내용을 지키려면 동기화를 누르지 않습니다.
- **전문 그대로 노출** : 「교회 주요 소식 및 일정」은 줄 수 제한·`더보기`/`접기` 없이 모든 소식이 길이와 상관없이 처음부터 끝까지 전문 그대로 보입니다. 각 소식의 본문은 제목·내용·줄 수 제한 없이 `bulletinNewsItem()` 이 `p.b` 로 그대로 그립니다(2026-12-19 담임목사님 지시로 `더보기` 기능과 `always_full` 분기를 모두 제거).


## 6-2. 주일학교 「말씀 탐험대」 (`/nextgen`)

주일 오후 3코스(말씀 퀴즈 · 말씀 순서 퍼즐 · 짝꿍 미션)와 주중 말씀 미션을 서버 DB에 기록하는 아이들 화면입니다. 교인 앱 아래쪽 다섯 번째 탭 **🌱 가족 성경 탐험**(영어 화면 `Family Bible Exploration`)으로 들어갑니다.

| 주소 | 하는 일 |
| --- | --- |
| `GET /nextgen` | 아이·가정 화면 (로그인 전에는 가정 시작 화면) |
| `GET /nextgen/fonts/<파일>` | Jua · NanumSquareRound woff2 (서버가 직접 내려 줌) |
| `POST /api/nextgen/start` | 아이 이름 + 부모님 전화번호 + 가족 확인 코드 4자리로 시작(처음이면 새 가정) |
| `GET /api/nextgen/state` | 그 아이의 진행·달란트·주간 자료 |
| `POST /api/nextgen/quiz/answer` | 퀴즈 정답 판정·달란트 (정답은 서버가 확인) |
| `POST /api/nextgen/course/done` | 퍼즐·짝꿍 완료 (한 번만 적립) · 3코스 완주 스탬프 |
| `POST /api/nextgen/mission/step` · `/mission/note` · `/mission/verify` | 주중 미션 1~3단계 · 한 줄 소감 · 부모님 인증(+15) |
| `POST /api/nextgen/week/bonus` · `/week/bonus/claim` | 주일+주중 완주 보너스 사다리타기 — 판 만들기(5/3/2/1/1 섞기) · 고른 출발 자리로 서버가 도착지를 계산해 적립(한 주일 1회) |
| `POST /api/nextgen/admin/login` | 담임목사(`yanghw`) 관리자 로그인 |
| `GET /api/nextgen/admin/overview` | 가정·아이별 달란트·완주 현황, 최근 내역, 주간 자료 |
| `POST /api/nextgen/admin/redeem` · `/admin/redeem/undo` | 상품 교환만큼 달란트 차감 · 차감 되돌리기 |
| `POST /api/nextgen/admin/lesson` · `/admin/lesson/toggle` | 새 주간 본문 추가·수정 · 공개/숨김 |
| `POST /api/nextgen/admin/child/delete` | 아이 기록 삭제(잘못 만든 계정·시험용 가정 정리, 가정에 남은 아이가 없으면 가정도 정리) |

- **DB 표** : `nextgen_families`(전화번호·가족 확인 코드·연결된 교인 계정), `nextgen_children`, `nextgen_sessions`, `nextgen_lessons`, `nextgen_course_done`, `nextgen_quiz_answers`, `nextgen_missions`, `nextgen_talents`, `nextgen_ladder_rounds`(사다리타기 판) — 모두 `DATA_DIR/church.sqlite3` 안에 함께 저장됩니다.
- **가정 묶음** : 같은 부모님 전화번호로 들어온 형제·자매는 한 가정으로 묶이고, 기기에서 아이를 바꿔 볼 수 있습니다. 어른 앱(`users`)에 같은 번호가 있으면 「교인 가정 연결」로 이어 줍니다.
- **달란트** : `nextgen_talents` 한 통장에 적립(+)/차감(−)이 모두 남습니다. 상품 교환은 담임목사만 할 수 있고, 남은 달란트보다 큰 금액은 서버가 거절합니다. 아이 화면 「내 달란트」에는 `간식 교환 (-10 달란트)` 처럼 사유와 함께 보입니다.
- **관리자** : 화면 오른쪽 위 🔒(관리자), 또는 가정으로 들어오기 전 시작 화면의 「관리자로 들어가기」 → 담임목사 계정(`yanghw`)으로 로그인. 어른 앱에 이미 담임목사로 로그인되어 있으면 자동으로 인식합니다. 아이·부모 세션으로는 관리자 API가 401로 막힙니다. 가정으로 들어오지 않은 채 관리자 화면만 열 수도 있고, 그 화면에서 「← 가정 시작 화면으로」로 돌아옵니다.
- **글꼴** : 제목·배지·큰 숫자는 Jua(배민 주아체), 본문·보기·버튼은 NanumSquareRound(나눔스퀘어라운드, fallback Pretendard) — 둘 다 상업용 무료입니다. 파일은 `fonts/nextgen/` 에 있고 `/nextgen/fonts/...` 로 내려 줍니다.
- **주간 공개 규칙** : 기본 활성 주간은 오늘(Asia/Seoul) 기준 **가장 최근에 지난(또는 오늘인) 주일**입니다. 아이·가정 화면 위쪽 주간 탭에는 **기본 활성 주간 1개 + 다가오는 주일 최대 2개 = 3개**만 나오고, 아직 주일이 오지 않은 주간은 탭에 🔒로 보이며 본문·퀴즈 대신 「12/20 주일 아침에 오픈 됩니다.」 안내만 보입니다. 그 주간의 퀴즈·퍼즐·미션 API도 서버가 403(`week_locked`)으로 막습니다. 담임목사 관리자 화면의 주간 목록에는 드러나지 않은 주간까지 전부 나옵니다.
- **초기 자료** : `nextgen_seed.json`(2026-01-11 ~ 2026-12-27, 45주 — 2026년 지난 주일 42주와 2026-12-13 롬 15:13 · 2026-12-20 벧전 1:3-4 · 2026-12-27 계 22:20-21)는 서버가 뜰 때마다 한 번 읽어, **DB에 없는 주간만 `INSERT OR IGNORE`로 더합니다**. 이미 있는 주간과 관리자 화면에서 고친 자료는 그대로 둡니다. 설교문이 아직 없는 미래 주일 자료는 넣지 않습니다. 2026-12-27 · 2027-01-03 · 2027-01-10 주간은 2026-12-18에 시드와 운영 DB에서 내렸고(서버가 뜬 뒤 처음 한 번 지우는 정리 마이그레이션 `remove_unwritten_future_weeks_v1` — 아이들의 활동 기록이 남아 있는 주간은 지우지 않고 숨김만 합니다), 이후 새 주간은 설교문과 주보가 확인된 뒤 시드(`nextgen_seed.json` · `nextgen_seed_en.json`)에 더해 배포하거나 관리자 화면에서 더합니다(퀴즈·퍼즐·주중 미션은 지난 주간에서 복사).
- **방문 수** : `/nextgen` 은 교인 앱의 `Today N명` 방문 수에 세지 않습니다.
- **KO / EN (v1.5.1)** : 시작 화면과 화면 위쪽에 `KO | EN` 알약 버튼이 있습니다. 고른 언어는 새벽 말씀 앱과 같은 열쇠(`localStorage` 의 `shbtc.lang`)에 저장되어 두 앱이 함께 바뀝니다.
  - 화면 글자는 `nextgen.html` 안의 `I18N` 사전(한국어 → English)을 거쳐 그립니다. JS 로 그리는 화면은 `H()`, 미리 적어 둔 화면(#start·머리·탭·시트·모달)은 `applyStaticI18n()`, 서버가 내려 주는 문구는 `T()` 가 바꿉니다. 숫자·이름이 섞인 문장은 `I18N_PATTERNS` 규칙이 맡습니다.
  - 주간 본문·퀴즈·퍼즐·주중 미션의 영어 자료는 **`nextgen_seed_en.json`**(주간 id 별 1:1, 성경 본문은 ESV)에 따로 있습니다. 서버는 `?lang=en` 요청에만 이 자료를 `enAll` 로 실어 보냅니다(한국어 화면 응답은 그대로).
  - 사전·영어 자료를 고친 뒤에는 `python3 tools/apply_nextgen_i18n.py`(사전 재생성 + `H()` 감싸기), `python3 tools/check_nextgen_js.py`(문법 확인)를 돌립니다. `python3 tools/check_nextgen_en.py --play` 는 390×844 화면으로 영어 화면을 한 바퀴 돌며 **남은 한국어와 JS 오류**를 모아 줍니다(로컬 크로미움 필요).
  - 관리자 화면에서 새로 만든 주간처럼 영어 자료가 없는 주간은 영어 화면에서도 **한국어 본문 그대로** 보입니다(영어 UI + 한국어 본문). 영어로 함께 쓰시려면 `nextgen_seed_en.json` 에 같은 id 로 항목을 더하면 됩니다.
- **한 주에 한 번만 적립 — 주일 말씀 퀴즈 (v1.5.3)** : 한 주일(`lesson_id`)에 한 아이가 말씀 퀴즈를 한 번 마치면(`nextgen_course_done` 의 `course="quiz"`), 트랙을 바꾸어 다시 풀어도 `/quiz/answer` 가 `award=0`, 콤보 보너스 0, `closed=true` 로만 답합니다. 새싹(3문항) 다음 줄기·열매(5문항)로 옮기면 4·5번 문항이 처음 보는 번호라 예전에는 여기서 +2·콤보 +1이 더 쌓였습니다. 만점 2배(`quiz_perfect`)도 코스를 처음 마친 그 자리에서만 지급합니다. 화면(`nextgen.html`)은 완료한 주일의 퀴즈 카드에 「복습 · 적립 없음」을 보여 주고, 주일 성경탐험 위쪽에 「이번 주 말씀 퀴즈는 완료했어요 / ✓ 퀴즈 달란트 적립 완료」 안내를 띄웁니다(퍼즐·짝꿍 미션은 그대로 참여).
- **주일+주중 완주 보너스 (v1.5.2)** : 주중 성경탐험의 마지막 완료 버튼(부모님 인증 · 내 확인 코드)을 눌렀을 때 그 주일의 주일 성경탐험 3코스를 아직 마치지 않았다면, 부모님 인증보다 먼저 안내 팝업이 뜹니다 — 「주일 성경탐험 하러 가기」(주일 탭으로 이동) 또는 「주일 성경탐험하지 않고 이대로 끝내기」(그대로 인증 진행). 주일 3코스 + 주중 미션을 모두 마치면 축하 사다리타기 게임이 열리고 5/3/2/1/1 달란트 중 도착한 곳만큼 쌓입니다.  
  판(가로줄)과 목적지 보상 섞기는 서버가 만들고(`nextgen_ladder_rounds`), 클라이언트는 「출발 번호 + 판 토큰」만 보냅니다. 지급액은 서버가 가로줄을 따라 계산한 도착지의 보상이라 클라이언트가 숫자로 조작할 수 없고, `dedupe = weekbonus:{아이}:{주일}` 로 **한 주일에 한 번**만 쌓입니다(새로고침·다시 완료해도 중복 없음). 적립 내역 이름은 `주일+주중 완주 보너스 (사다리타기)`(영어 `Sunday + Weekday Completion Bonus (Ladder)`), 아이콘 🪜 입니다.
- **짝꿍 미션 보너스 (v1.5.1)** : 함께 완성하면 역할(✋ 이긴 사람 · 도전자 / 💡 진 사람 · 힌트 도우미)과 상관없이 「짝꿍 미션 완성 +10」과 「힌트 도우미 협동 보너스 +10」이 함께 쌓입니다(같은 주일·같은 아이에게 한 번만, dedupe 유지). 달란트 적립 기준 표에는 `짝꿍 미션 협동 보너스 (힌트 도우미에게) +10`, 적립 내역에는 `짝꿍 미션 협동 보너스` 로 남습니다. 예전에 `동생이 스스로 해냈어요` 로 저장된 내역은 화면에서 지금 문구로 바꿔 보여 줍니다.

## 6-3. 와닿는 말씀 저장 · 비공개 기도요청 · 갓피아 본문 링크

### 와닿는 말씀 저장 (즐겨찾기 · 모아보기)

- 말씀 카드 아래의 **「와닿는 말씀 저장」** 버튼(저장되면 「저장한 말씀」)을 누르면 그날 말씀을 저장합니다. 비로그인 방문자가 누르면 로그인 안내가 나옵니다.
- 저장한 말씀은 **내 달란트 → 「저장한 말씀」** 에 날짜 최근 순으로 모입니다. 누르면 그 말씀을 다시 읽고, 「해제」로 저장을 풀 수 있습니다. 말씀이 내려간 뒤에도 저장할 때 담아 둔 본문·핵심 구절은 그대로 보입니다.
- DB 표는 `sermon_bookmarks`(user_id · sermon_id · sermon_date · title · passage · verse · body · created_at, `UNIQUE(user_id, sermon_id)`). 저장할 때 그 순간의 날짜·제목(묵상 포인트 첫 머리글)·본문·핵심 구절을 함께 담습니다.
- API : `POST /api/sermon/bookmark` `{sermon_id | date, on}` (토글 · `on` 생략 가능) · `GET /api/bookmarks` · `/api/me` 의 `bookmarks` · `/api/load` 의 `my.saved`(버튼 상태).

### 기도요청 공개 / 비공개(잠금)

- 글쓰기 화면에 **「공개 범위」 → 「전체 공개」 / 「🔒 비공개 (목사님과 나만 보기)」** 선택이 있습니다(기본 전체 공개). 비공개는 로그인한 교인만 쓸 수 있고, 비로그인 작성 요청은 401 로 막습니다.
- DB `posts.is_private`(0/1). 예전 DB에는 `ensure_db()` 가 `ALTER TABLE posts ADD COLUMN is_private INTEGER DEFAULT 0` 으로 칸만 더하므로 기존 글은 그대로 공개로 남습니다.
- **서버 권한** : 비공개 글은 ① 작성자 본인 ② 담임목사(`role='pastor'` 또는 아이디 `yanghw`)에게만 보입니다. `/api/load`·`/api/refresh` 목록과 `anon_counts` 에서 빠지고, 모르는 사람이 `/api/post?id=` 로 열거나 `/api/board/comment`·`/api/board/react` 로 손대면 404 로 답해 글이 있다는 사실조차 알리지 않습니다.
- 비공개 글에는 작성자·담임목사 화면에 **🔒 비공개** 배지가 붙습니다.
- 담임목사는 글 상세 화면의 **삭제** 로 글을 지울 수 있습니다(`POST /api/board/delete`, 댓글·기도 반응도 함께 정리).

### 갓피아 성경 본문 링크 (저작권)

- 성경 본문 전문은 DB에 저장하지 않습니다. 본문 표기(`고린도후서 12장 1~10절`, `미가 4:1~5`, `시편 143편 8절` 등)를 파싱해 갓피아 성경 읽기 페이지로 새 창에서 엽니다.
- 주소 틀 : `https://www.godpia.com/read/reading.asp?ver=gae&vol={vol}&chap={chap}&sec={sec}&goSec=gae_{vol}_{chap}_{sec}`
- 권명·약어 → `vol` 은 `index.html` 의 `BIBLE_BOOKS`(66권, 창 `gen` … 고후 `2co` · 요일 `1jn` · 계 `rev`). 본문 칩을 누르거나 **「📖 갓피아에서 본문 전체 읽기 ↗」** 를 누르면 열립니다. 해석하지 못하는 문자열은 `https://www.godpia.com/read/reading.asp` 로 안전하게 보냅니다.
- 본문 표기가 있는 곳: 오늘의 말씀 카드 · 날짜별 말씀(`/sermon/<날짜>`) · 토요일 주간 말씀 슬라이드.

## 7. 한/영 (KO / EN) 화면
- 상단 오른쪽의 `KO | EN` 버튼으로 언어를 바꿉니다. 고른 언어는 그 기기의 `localStorage`(`shbtc.lang`)에 남아 새로고침해도 유지됩니다.
- 화면 문구·버튼·안내문·입력창 안내는 `index.html` 안의 사전(`I18N`)을 거쳐 바뀝니다. 문구를 더하거나 고칠 때는 그 사전에 `'한국어': 'English'` 한 줄을 넣으면 됩니다(사전에 없으면 한국어 그대로 나옵니다).
- 말씀·댓글·게시글 본문은 서버가 번역해 내려 줍니다. 화면이 `api/...?lang=en` 으로 요청하면 `app.py` 가 `translations` 표(문장별 캐시)와 `sermons.en_cache`(말씀 한 편의 영어 칸)를 먼저 보고, 없는 것만 번역합니다.
- 번역 경로: Google 공개 번역(clients5) → translate.googleapis.com → MyMemory. 성경 구절은 bible-api.com(World English Bible, 공개역)에서 바로 받고, 2026-12-11 고린도후서 11장 2절은 NIV 문구를 코드에 두었습니다(`VERSE_KNOWN`).
- 네트워크가 막히면 원문(한국어)을 그대로 보여 주고, 180초 동안 번역을 쉬었다가 다시 시도합니다. 화면이 비거나 늦어지지 않습니다.
- 담임목사가 말씀을 저장할 때 영어 번역을 미리 만들어 두어(`TRANS_WARM=0` 으로 끌 수 있음) 첫 영어 화면이 느리지 않습니다.
