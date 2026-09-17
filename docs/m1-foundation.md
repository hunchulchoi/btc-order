# M1 — 영속성·신호 입구·상태 머신

대상 이슈: BTCORDER-4, BTCORDER-5, BTCORDER-6
작성: 2026-09-17

## 스택

- Python 3.12 (uv), FastAPI, SQLAlchemy 2, Alembic, psycopg, pydantic-settings
- Postgres 16 (docker-compose, postgres:16-alpine)

## 스키마 (BTCORDER-4)

| 테이블 | 목적 | 주요 제약 |
|---|---|---|
| signals | 수신 신호 원문+상태 | `signal_id` UNIQUE, `created_at` 인덱스 |
| orders | 거래소 주문 | `client_order_id` UNIQUE, `signal_id` FK |
| fills | 체결 단위 이력 | `order_id` FK, `ts` 인덱스 |
| error_events | 오류 이벤트 | signal/order FK nullable |
| signal_state_events | 상태 전이 로그 | signal FK |
| snapshots | 잔고·포지션 스냅샷 (2차 예비) | - |

- UTC `timestamptz` 전부, `raw_json` JSONB, 제약명 결정적 (naming convention)
- 마이그레이션: `387954940c3b initial schema`, `signal_state_events`

## 신호 입구 (BTCORDER-5)

`POST /signals`

- 인증: `X-API-Secret` 헤더, `hmac.compare_digest` 상수시간 비교
- 의무 필드: `signal_id, exchange(okx|bitget), instId, market(spot|swap), side, ordType, px?, sz`
- 선택: `reduceOnly, posSide, timeInForce`
- 성공: `201 {signal_id, status:"received"}`
- 중복: `409 {signal_id, status:"ignored_duplicate"}` — 두 번째 row 생성 없음 (유니크 제약 + 사전 조회 + IntegrityError 폴백)
- 요청 추적: `x-request-id` 응답 헤더

## 상태 머신 (BTCORDER-6)

```
received → accepted → routed → done
    │          │         │
    │          └→ failed ┘
    └→ ignored_duplicate (terminal)
```

- 전이 표: `app/domain/signal_state.py`
- 모든 전이 `signal_state_events`에 actor/reason/UTC 시각 저장 (원자적 커밋)
- 불법 전이 → `InvalidTransition`, 상태 불변 (행 단위 `SELECT FOR UPDATE` 락)
- 중복 수신: 원본 상태 보존, `409 ignored_duplicate` 응답만 반환 (재시도 시 유효 신호 취소 방지)
- 금액/수량은 `Numeric(36,18)` + `Decimal` (JSON float 입력 422 거부, 문자열/정수만)
- `limit`/`post_only` 주문은 `px > 0` 필수 (Pydantic validator)
- 빈 시크릿 설정/헤더는 항상 401

## 테스트

21 passed: 마이그레이션 up/down, 중복 거부, 인덱스/제약, API 인증·검증·멱등, 상태 전이·불법 전이·중복 종료.

## 다음 (M2)

- BTCORDER-7: asyncio 주문 엔진 스켈레톤 + 거래소별 큐
- BTCORDER-8: 멱등 — signal_id + 결정적 clientOrderId
- BTCORDER-9: 재시작 복구 + REST 대사
