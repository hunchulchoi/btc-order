# M3/M4 — OKX·Bitget 어댑터

대상 이슈: BTCORDER-10, 11, 12, 13
작성: 2026-09-17

## 공통

- `ExchangeAdapter` Protocol (`app/adapters/base.py`): `place_order / get_order_by_client_id(inst_id?) / get_open_orders / cancel_order`
- 표준 `OrderResult.status`: `live | partially_filled | filled | cancelled`
- 예외: `ExchangeError`(명확한 거절, code/sCode), `ResponseLost`(타임아웃·응답 유실 → blind retry 금지)
- 테스트: `httpx.MockTransport`로 요청/헤더/파싱 검증 (실거래 키 불필요)

## OKX (`app/adapters/okx.py`)

- 시세: `GET /api/v5/market/ticker` → `{instId, last, bidPx, askPx, vol24h, ts}`
- 주문: `POST /api/v5/trade/order` (tdMode: spot→cash, swap→cross), 조회 `GET /api/v5/trade/order?clOrdId=`, 대기 `orders-pending`, 취소 `cancel-order`
- 인증: `OK-ACCESS-KEY/SIGN/TIMESTAMP/PASSPHRASE`, HMAC-SHA256(ts+method+path+body)
- Demo: 헤더 `x-simulated-trading: 1`

## Bitget (`app/adapters/bitget.py`)

- 시세: `GET /api/v2/spot/market/tickers?symbol=` → 동일 dict 형태로 정규화
- 주문: `POST /api/v2/spot/trade/place-order` (orderType, force gtc/normal, clientOid), 조회 `orderInfo?clientOid=`, 대기 `unfilled-orders`, 취소 `cancel-order`
- 인증: `ACCESS-KEY/SIGN/TIMESTAMP/PASSPHRASE`, HMAC-SHA256(ms_ts+METHOD+path+body)
- Demo: 헤더 `paptrading: 1`
- MVP는 spot만 지원 (swap 시그널 → ExchangeError UNSUPPORTED)

## 남은 것 (실계정 연동 시)

- Demo API 키 발급 (OKX: Demo Trading API, Bitget: KYC 필요 여부 확인)
- Private WS 채널 (주문 push) — 현재는 REST 대사 기반
- Bitget spot market buy는 quote 수량 변환 정책 확정 필요
