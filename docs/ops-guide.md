# 운영 가이드 — btc-order (Demo MVP)

## 인프라 및 배포 아키텍처

- **웹 서버/도메인**: `https://btc-order.devfor.link`
- **리버스 프록시**: Traefik (`traefik_default` 외부 네트워크, Let's Encrypt TLS)
- **절전/오토스케일**: Sablier (`sablier-btc-order@file`, 유휴 1시간 시 자동 중지, 트래픽 유입 시 wakeup-ko 테마로 자동 기동)
- **데이터베이스**: PostgreSQL (`postgres_default` 외부 네트워크의 공유 postgres:18 인스턴스, DB명: `btc-order`, 유저: `btc-order`)
- **컨테이너 관리**: Portainer 스택 지원 (compose 파일 내 `env_file:` 경로 없이 Stack Environment Variables로 설정 주입)

---

## 실행 및 배포

### 1. Portainer 스택 배포 (Git Repository 방식 권장)
Portainer Web UI > Stacks > Add stack:
- **Build method**: `Repository` 선택
- **Repository URL**: `ssh://git@forgejo.dgst.me:2222/choihunchul/btc-order.git` (또는 HTTP URL 및 인증 정보)
- **Repository reference**: `refs/heads/main`
- **Compose path**: `docker-compose.yml`
- **Environment variables**: 필요한 환경변수(거래소 API 키, 텔레그램 토큰, 시크릿 등) 입력
- **Deploy the stack** 클릭
  - `pull_policy: build`가 지정되어 있어 Portainer가 Git 저장소 코드로 직접 이미지를 빌드하여 실행하며, 불필요한 외부 pull 오류가 발생하지 않습니다.
  - `env_file:` 경로가 없으므로 Portainer 환경변수가 정상 주입됩니다.
  - `restart: "no"`로 설정되어 Sablier에 의한 컨테이너 절전/재기동 라이프사이클이 정상 작동합니다.

### 2. 로컬 CLI 배포
```bash
cp .env.example .env   # 환경변수 설정
docker compose up -d --build
# app이 alembic upgrade head 후 uvicorn 기동 (Traefik 라우터 연결)
```

### 3. 로컬 개발 환경
```bash
# 호스트에서 직접 실행 시
DATABASE_URL="postgresql+psycopg://btc-order:<POSTGRES_PASSWORD>@127.0.0.1:5432/btc-order" uv run alembic upgrade head
DATABASE_URL="postgresql+psycopg://btc-order:<POSTGRES_PASSWORD>@127.0.0.1:5432/btc-order" uv run uvicorn app.main:app --reload
```

---

## 환경변수

| 변수 | 기본값 | 설명 |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg://btc-order:...@postgres:5432/btc-order` | SQLAlchemy 접속 URL (`postgresql://`로 시작 시 내부에서 자동으로 `postgresql+psycopg://`로 보정) |
| `POSTGRES_NETWORK` | `postgres_default` | 도커 PostgreSQL 외부 네트워크 이름 |
| `TRAEFIK_NETWORK` | `traefik_default` | 도커 Traefik 외부 네트워크 이름 |
| `TRAEFIK_HOST` | `btc-order.devfor.link` | 서비스 라우팅 호스트 도메인 |
| `API_SHARED_SECRET` | `dev-secret` | `POST /signals` 및 대시보드 인증 시크릿 |
| `DEMO_TRADING` | `true` | `true` = Demo/모의 모드 (기본). 거래소 키 미설정 시 FakeAdapter로 폴백 |
| `SNAPSHOT_INTERVAL_SEC` | `60` | 시세 스냅샷 수집 주기(초) |
| `SNAPSHOT_INST_IDS` | `BTC-USDT` | 수집 종목 목록 (쉼표 구분, 예: `BTC-USDT,ETH-USDT`) |
| `OKX_API_KEY/SECRET/PASSPHRASE` | `""` | OKX Demo Trading API 키 |
| `BITGET_API_KEY/SECRET/PASSPHRASE` | `""` | Bitget Demo API 키 |
| `ALERT_CHANNEL` | `none` | `none`/`telegram`/`email`/`all` |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | `""` | Telegram 알림 |
| `SMTP_HOST/PORT/USER/PASSWORD`, `MAIL_FROM`, `MAIL_TO` | `""` | 이메일 알림 |

---

## API

- `POST /signals` — 헤더 `X-API-Secret`. 필수: `signal_id, exchange(okx|bitget), instId, market(spot|swap), side, ordType, sz`, 선택: `px, reduceOnly, posSide, timeInForce`. `px/sz`는 문자열/정수만 허용.
- 중복 `signal_id` → `409 ignored_duplicate`, 재처리/재주문 없음
- `GET /` — `/dashboard`로 303 리다이렉트. `?secret=` 유효 시 쿠키 발급 후 클린 URL로 이동 (시크릿이 최종 URL/Referer에 남지 않음)
- `GET /api/dashboard/summary` — 카운터 JSON (인증 필요)
- `GET /dashboard*` — 홈/신호/주문/자산/오류 (HTMX 5초 갱신, DEMO 배지 상시)
  - 인증: `X-API-Secret` 헤더 또는 `?secret=` (httponly 쿠키 발급 후 시크릿 없는 클린 URL로 303 리다이렉트; `/api/dashboard*`는 200 응답에 쿠키 동봉)
- `GET /healthz` — 헬스체크 (Traefik/Sablier/도커 헬스체크 연동)

### 대시보드 데모 버튼 (모의 전용)

발표/시연용 버튼 — 대시보드 세션 쿠키 인증을 그대로 사용하며 `POST /dashboard/demo/*`로 동작합니다. 응답은 토스트 + 테이블 OOB 갱신(페이지 이동 없음).

- `/dashboard/signals`: **샘플 신호 보내기**(모달: 거래소/종목/방향/수량/가격, signal_id `demo-<uuid>` 자동생성, 기본값 OKX·BTC-USDT·limit buy·0.001·px=1 시세 이탈가 — **주문 유형은 limit만 노출**, `market`은 모달에서 제거하고 서버에서도 차단), **OKX+Bitget 동시 샘플**(venue별 개별 signal_id, 부분 실패 시 거래소명 표시), **중복 신호 테스트**(직전 signal_id 재전송 → `ignored_duplicate` 토스트)
- `/dashboard/orders`: **새로고침**(테이블 부분갱신 + 로딩 표시), **오픈 주문 취소**(최신 오픈 주문을 어댑터 cancel_order로 취소 → cancelled; 어댑터 미지원/오픈 주문 없음 시 사유 토스트)
- `/dashboard/errors`: **새로고침**
- `/dashboard/orders` (데모 전용): **오래된 주문 정리**(오픈 15분+ 경과 주문을 어댑터 cancel_order로 일괄 취소), **데모 데이터 초기화**(신호·주문·체결·상태이벤트 삭제, 시세 스냅샷 유지 — hx-confirm 확인 후 실행)
- 표시 규칙: 수량·가격은 `fmt_num`(뒷자리 0/지수표기 제거), Bitget 심볼은 `fmt_inst`로 `BTC-USDT` 형태 통일, 신호·주문 페이지 상단에 상태 범례 고정
- 자동 갱신: 신호·주문 테이블은 TanStack Table 클라이언트 렌더링 + `/api/dashboard/signals`·`/api/dashboard/orders` JSON 피드를 5초 폴링(전역 검색·거래소/상태 필터·헤더 정렬·페이지네이션 지원). 홈 최근신호·KPI·시세 테이블은 기존 HTMX 5초 폴링 유지
- `/dashboard/assets`: lightweight-charts 캔들 차트(OKX/Bitget 칩 + 1m/5m/15m/1H 칩, 크로스헤어 OHLC 레전드, 30초 갱신) — 데이터는 `GET /api/dashboard/candles?exchange&inst&bar`(공개 캔들 프록시, 키 불필요)
- 브라우저 알림: 상단 `브라우저 알림 ON/OFF`(localStorage) — `GET /api/dashboard/events`를 5초 폴링해 신호 done/중복무시, 주문 live/cancelled/filled, 피드 다운·복구를 Notification API로 표시. 기본 탭 숨김 시만, `항상 알림` 옵션 있음
- 인증 실패: `/dashboard*`는 한글 HTML 안내 페이지(8초 자동 재시도), `/api/*`는 JSON 401. `/docs`·`/redoc`·`/openapi.json` 비활성
- 시크릿 분리: `DASHBOARD_SECRET`(열람 전용 — `/dashboard*`·`/api/dashboard*`만 통과, `POST /signals` 401)과 `API_SHARED_SECRET`(주문 API 포함 전체)를 분리 설정 권장. `DASHBOARD_SECRET` 비우면 `API_SHARED_SECRET` 폴백 — 공유 링크 배포 시 반드시 별도 값 설정
- WebMCP (에이전트용 도구): 인증된 대시보드 페이지에서 `document.modelContext.registerTool`로 데모 도구 노출 — `list_signals`, `list_orders`, `send_sample_signal`(limit only), `send_dual_sample`, `test_duplicate_signal`, `cancel_open_order`(client_order_id 선택), `get_engine_status`, `get_ticker`. 헤더 배지가 상태를 표시 — 지원 브라우저는 `WebMCP 도구 N개 등록됨`(title에 도구 목록), 미지원은 `WebMCP 미지원` + 플래그/Origin Trial 안내. 테스트: Chrome의 WebMCP origin trial/flag 활성화 → 대시보드 접속 → DevTools WebMCP 패널에서 도구 목록·수동 호출 확인. 모든 도구는 데모 세션 가드(시장가 차단·열람 시크릿 trade 불가)를 그대로 공유
- 데모 ordType allowlist: `DEMO_TRADING=true`일 때 `POST /signals`는 `limit`·`post_only`만 허용 — `market`/`ioc`/`fok`는 어떤 시크릿으로도 400 (공유 링크가 폴백 시크릿과 동일해도 시장가 주문 불가). 라이브(`DEMO_TRADING=false`)에서는 제한 없음
- 공개 데모 접근: `DEMO_TRADING=true` + `DASHBOARD_PUBLIC=true`(기본)이면 대시보드·`/api/dashboard*`·데모 버튼이 **시크릿 없이** 열림 — 클라이언트엔 베어 URL만 전달. `?secret=`이 붙어 들어와도 URL에서 제거(303). `POST /signals`는 여전히 `API_SHARED_SECRET` 필요. 잠그려면 `DASHBOARD_PUBLIC=false`, 라이브 모드는 항상 비공개
- 홈: **시작하기 가이드**(① 샘플 신호 → ② 주문 확인 → ③ 취소 3단계 링크 + 고정 카피 `모의 · 체결 데모 아님 · 시세만 (잔고 미연동)` + 공유 문구 — 첫 방문자가 설명 없이 클릭 순서를 알 수 있게), 엔진 상태(`정상/워밍업`) + 버전 텍스트 표시, 엔진 미기동 시 `엔진 워밍업 중` 배너, KPI 카드 `/dashboard/_cards` 부분갱신(5초), DEMO/LIVE 배지는 `DEMO_TRADING` 반영

### 시세 스냅샷 수집

- 앱 기동 시 백그라운드 태스크(`snapshot_loop`)가 `SNAPSHOT_INTERVAL_SEC`(기본 60초)마다 설정된 모든 거래소 어댑터의 `get_ticker(instId)`를 호출해 `snapshots` 테이블에 `kind="ticker"`로 적재합니다.
- 수집 종목은 `SNAPSHOT_INST_IDS`(기본 `BTC-USDT`, 쉼표 구분 다중 지정 가능).
- 한 거래소 수집 실패 시 해당 종목만 스킵하고 나머지는 정상 적재 (에러는 로그로만).
- `payload.data`는 JSONB-safe하게 직렬화 — `Decimal` 등은 문자열로 변환.
- 시세는 **공개 API**(인증 불필요)라 거래소 키 없이도 실제 데이터를 수집합니다 — 수집기는 주문용 어댑터와 별개의 `build_market_adapters()`를 사용해 Demo 주문 모드(FakeAdapter)에서도 실시세가 쌓입니다. `FakeAdapter.get_ticker`는 테스트 전용 더미 데이터입니다.
- `/dashboard/assets`는 HTMX로 5초마다 자동 갱신되어 최신 스냅샷이 표시됩니다. 상단에 (거래소, 종목)별 `last` 가격 SVG 스파크라인(최근 ~120포인트)이 그려지고, ticker 행은 종목(instId) 컬럼 + `last/bidPx/askPx/vol24h` 요약으로 보이며 그 외 kind는 JSON 폴백입니다. 앱 종료 시 수집 태스크는 취소됩니다.

---

## 상태 머신 및 복구

- **신호**: `received → accepted → routed → done | failed`, `ignored_duplicate`
- **주문**: `created → live → partially_filled → filled | cancelled | failed | unknown`
- `unknown`: 응답 유실 후 거래소 조회 실패 상태. 재기동 시 복구 대사 대상 (절대 수동 재주문 금지)
- 재기동 시 `recover()`가 open/unknown 주문을 거래소 REST와 대사하고, 미완료 신호를 멱등하게 재구동합니다.

---

## QA 및 테스트

```bash
# 테스트는 반드시 전용 DB 사용 (conftest 가드: DB명에 test/_test/test_ 토큰 없으면 실행 거부).
# 실행마다 pytest_<uuid> 격리 스키마를 만들어 PGOPTIONS search_path로 그 안에서만 동작하고,
# 종료 시 스키마를 DROP — public 스키마는 건드리지 않음. 테스트 간 정리는 TRUNCATE.
#   docker exec postgres psql -U postgres -c "CREATE DATABASE btc_order_test OWNER \"btc-order\""
DATABASE_URL="postgresql+psycopg://btc-order:<POSTGRES_PASSWORD>@127.0.0.1:5432/btc_order_test" uv run pytest
# Traefik 엔드포인트 헬스체크
curl -k https://btc-order.devfor.link/healthz
```

---

## 데모/검수 환경 vs 상시 프로덕션 환경

- **현재 구성 (데모/검수용)**:
  - `sablier.enable=true`, `restart: "no"`
  - 1시간 동안 유휴 상태 시 컨테이너가 자동 정지되어 서버 리소스를 절약합니다.
  - 외부 트래픽 인입 시 한국어 대기 화면(`wakeup-ko`) 노출 후 수 초 내 자동 복구됩니다.
- **상시 프로덕션 전환 시**:
  - 실제 실시간 체결 처리 및 웹훅 지연 최소화를 위해 `sablier.enable=false`로 변경하고, `restart: unless-stopped`로 전환합니다.

---

## 보안 주의사항

- `.env` 파일은 절대 git에 커밋하지 않습니다 (.gitignore 확인).
- API 키 및 시크릿 토큰은 Portainer Stack Environment 변수 또는 호스트 `.env`를 통해서만 관리합니다.
- 운영 전환 시 `API_SHARED_SECRET`을 강력한 랜덤 문자열로 변경합니다.
