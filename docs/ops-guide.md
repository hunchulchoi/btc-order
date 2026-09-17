# 운영 가이드 — btc-order (Demo MVP)

## 실행

```bash
cp .env.example .env   # 값 채우기 (없으면 .env 직접 작성)
docker compose up -d --build
# app이 alembic upgrade head 후 uvicorn 기동 (포트 8000)
```

로컬 개발:

```bash
docker compose up -d postgres
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
```

## 환경변수 (.env)

| 변수 | 설명 |
|---|---|
| `DATABASE_URL` | SQLAlchemy URL. 컨테이너 내부는 compose가 `@postgres:5432`로 덮어씀 |
| `API_SHARED_SECRET` | `POST /signals` 인증 시크릿 (`X-API-Secret` 헤더) |
| `DEMO_TRADING` | `true` = Demo/모의 모드 (기본). 거래소 키 없으면 FakeAdapter로 폴백 |
| `OKX_API_KEY/SECRET/PASSPHRASE` | OKX Demo Trading API 키 |
| `BITGET_API_KEY/SECRET/PASSPHRASE` | Bitget Demo API 키 |
| `ALERT_CHANNEL` | `none`/`telegram`/`email`/`all` |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Telegram 알림 |
| `SMTP_HOST/PORT/USER/PASSWORD`, `MAIL_FROM`, `MAIL_TO` | 이메일 알림 |

## API

- `POST /signals` — 헤더 `X-API-Secret`. 필수: `signal_id, exchange(okx|bitget), instId, market(spot|swap), side, ordType, sz`, 선택 `px(limit/post_only 필수), reduceOnly, posSide, timeInForce`. `px/sz`는 문자열/정수만 (float 거부)
- 중복 `signal_id` → `409 ignored_duplicate`, 재처리/재주문 없음
- `GET /api/dashboard/summary` — 카운터 JSON (인증 필요)
- `GET /dashboard*` — 홈/신호/주문/자산/오류 (HTMX 5초 갱신, DEMO 배지 상시)
  - 인증: `X-API-Secret` 헤더 또는 `?secret=` (최초 접속 시 httponly 쿠키 발급)
  - compose는 `127.0.0.1` 바인드 — 외부 노출 시 리버스 프록시 + 인증 필수
- `GET /healthz`

## 상태

- 신호: `received → accepted → routed → done | failed`, `ignored_duplicate`
- 주문: `created → live → partially_filled → filled | cancelled | failed | unknown`
- `unknown` = 응답 유실 후 거래소 조회도 없음 → 재기동 시 복구 대사 대상. 절대 수동 재주문하지 말 것 (중복 위험)

## 복구

- 재기동 시 `recover()`가 open/unknown 주문을 거래소 REST와 대사, 미완료 신호를 멱등 재구동
- kill -9 후에도 `signal_id`/`client_order_id` 유니크로 중복 주문 방지

## QA

```bash
uv run pytest                    # 60+ 단위/통합 테스트 (Postgres 필요)
uv run python scripts/e2e_demo.py  # 떠있는 앱 대상 E2E 검수
```

## 보안

- API 키는 `.env`에만. gitignore 확인. 출금 권한 없는 키 사용, 거래소 측 IP 화이트리스트 권장
- `API_SHARED_SECRET`은 운영 시 강한 값으로 교체 (`dev-secret-change-me` 금지)
