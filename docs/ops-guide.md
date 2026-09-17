# 운영 가이드 — btc-order (Demo MVP)

## 인프라 및 배포 아키텍처

- **웹 서버/도메인**: `https://btc-order.devfor.link`
- **리버스 프록시**: Traefik (`traefik_default` 외부 네트워크, Let's Encrypt TLS)
- **절전/오토스케일**: Sablier (`sablier-btc-order@file`, 유휴 1시간 시 자동 중지, 트래픽 유입 시 wakeup-ko 테마로 자동 기동)
- **데이터베이스**: PostgreSQL (`postgres_default` 외부 네트워크의 공유 postgres:18 인스턴스, DB명: `btc-order`, 유저: `btc-order`)
- **컨테이너 관리**: Portainer 스택 지원 (compose 파일 내 `env_file:` 경로 없이 Stack Environment Variables로 설정 주입)

---

## 실행 및 배포

### 1. Portainer 스택 배포
Portainer Web UI > Stacks > Add stack:
1. `docker-compose.yml` 내용을 웹 에디터에 붙여넣습니다.
2. `Environment variables` 섹션에 필요한 환경변수(거래소 API 키, 텔레그램 토큰, 시크릿 등)를 입력합니다.
3. Deploy the stack을 클릭합니다.
   - `pull_policy: never`가 설정되어 있어 외부 레지스트리 pull 시도 없이 로컬 이미지를 바로 사용합니다. (최초 1회 호스트에서 `docker compose build` 완료 필요)
   - `env_file:` 경로가 없으므로 Portainer에서 경로 오류 없이 정상 배포됩니다.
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
| `OKX_API_KEY/SECRET/PASSPHRASE` | `""` | OKX Demo Trading API 키 |
| `BITGET_API_KEY/SECRET/PASSPHRASE` | `""` | Bitget Demo API 키 |
| `ALERT_CHANNEL` | `none` | `none`/`telegram`/`email`/`all` |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | `""` | Telegram 알림 |
| `SMTP_HOST/PORT/USER/PASSWORD`, `MAIL_FROM`, `MAIL_TO` | `""` | 이메일 알림 |

---

## API

- `POST /signals` — 헤더 `X-API-Secret`. 필수: `signal_id, exchange(okx|bitget), instId, market(spot|swap), side, ordType, sz`, 선택: `px, reduceOnly, posSide, timeInForce`. `px/sz`는 문자열/정수만 허용.
- 중복 `signal_id` → `409 ignored_duplicate`, 재처리/재주문 없음
- `GET /api/dashboard/summary` — 카운터 JSON (인증 필요)
- `GET /dashboard*` — 홈/신호/주문/자산/오류 (HTMX 5초 갱신, DEMO 배지 상시)
  - 인증: `X-API-Secret` 헤더 또는 `?secret=` (최초 접속 시 httponly 쿠키 발급)
- `GET /healthz` — 헬스체크 (Traefik/Sablier/도커 헬스체크 연동)

---

## 상태 머신 및 복구

- **신호**: `received → accepted → routed → done | failed`, `ignored_duplicate`
- **주문**: `created → live → partially_filled → filled | cancelled | failed | unknown`
- `unknown`: 응답 유실 후 거래소 조회 실패 상태. 재기동 시 복구 대사 대상 (절대 수동 재주문 금지)
- 재기동 시 `recover()`가 open/unknown 주문을 거래소 REST와 대사하고, 미완료 신호를 멱등하게 재구동합니다.

---

## QA 및 테스트

```bash
DATABASE_URL="postgresql+psycopg://btc-order:<POSTGRES_PASSWORD>@127.0.0.1:5432/btc-order" uv run pytest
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
