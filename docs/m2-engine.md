# M2 — 주문 엔진·멱등·재시작 복구

대상 이슈: BTCORDER-7, BTCORDER-8, BTCORDER-9
작성: 2026-09-17

## 멱등성 (BTCORDER-8)

- `client_order_id = "bo" + sha256(f"{exchange}:{signal_id}")[:30]` — 결정적, 32자, 거래소 안전 문자셋
- 주문 흐름: 로컬 DB 조회 → 거래소 GET by client id → `created` row 선점(INSERT claim, IntegrityError → 기존 반환) → place. **blind retry 금지**
- `ResponseLost`(응답 유실): 재전송 대신 client id 조회 3회 지수 백오프로 확정 → 있으면 영속화, 없으면 `unknown` (복구 대사 대상, 유령 체결 방지)
- `ExchangeError`(명확한 거절): order `failed` + `error_events` 기록

## 엔진 (BTCORDER-7)

```
submit(signal_id) → resolve exchange → per-exchange asyncio.Queue
worker(exchange): TokenBucket.acquire() → place_order → 상태 전이
```

- `ExchangeQueues`: 거래소별 FIFO — 타 거래소 지연이 head-of-line block 안 함
- `TokenBucket(rate, capacity)`: rate limiter (엔진 파라미터 rate_per_sec/burst)
- 신호 흐름: `received → accepted → routed → done | failed`
- 워커 크래시 → `error_events` + signal `failed` (가능 시)
- `stop()`: 큐 drain → worker cancel (graceful)

## 재시작 복구 (BTCORDER-9)

`recover(session_factory, adapters)`:

- 거래소별 병렬 복구 (gather) + TokenBucket rate limit + 항목별 예외 격리
1. 대사 대상 주문 (`created|live|partially_filled|unknown`)을 `get_order_by_client_id`로 대사
   - remote `filled/cancelled` → 로컬 동기화 (status, filled_sz, exchange_order_id)
   - remote 없음 → `failed` + `NOT_FOUND_ON_EXCHANGE` 이벤트
2. 미완료 신호 (`received|accepted|routed`) 재구동 — place는 멱등이라 중복 없음
   - kill -9 mid-order 후 재기동해도 duplicate place 없음

## 어댑터

`app/adapters/base.py` — `ExchangeAdapter` Protocol: `place_order / get_order_by_client_id / get_open_orders / cancel_order`. 테스트용 `FakeAdapter` 인메모리 구현. M3/M4에서 OKX·Bitget 실구현.

## 테스트

37 passed. 커버: 결정적 client id, 재시도 시 place 1회, 응답 유실 복구, 거래소 격리, rate limit 대기, graceful shutdown, 실패 기록, 대사(filled/cancelled/missing), routed-무주문 재구동, 중복 recovery 안전.

## 다음 (M3/M4)

- BTCORDER-10/12: OKX·Bitget 공개 시세 어댑터
- BTCORDER-11/13: Demo 주문 어댑터 (x-simulated-trading / paptrading)
