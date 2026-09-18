"""Demo-only dashboard actions (Plane #20-24).

Presenters click buttons instead of curl: sample signals, duplicate
replay, latest open-order cancel. All routes live under /dashboard/* so
the DashboardAuthMiddleware session cookie applies; responses are HTML
fragments with an OOB table swap so the page updates in place.
"""

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.api.routes.dashboard import templates
from app.config import settings
from app.db.models import Fill, Order, Signal, SignalStateEvent
from app.db.session import get_session
from app.schemas.signal import SignalIn
from app.services.order_service import OPEN_STATUSES
from app.services.signal_service import ingest_signal

router = APIRouter(default_response_class=HTMLResponse)

# far-from-market defaults so demo orders never fill
DEMO_DEFAULTS = {"inst_id": "BTC-USDT", "side": "buy", "ord_type": "limit",
                 "sz": "0.001", "px": "1"}

# open orders older than this are considered stale leftovers, not live demos
STALE_ORDER_MINUTES = 15


def _recent_signals(session: Session):
    return session.execute(
        select(Signal).order_by(Signal.created_at.desc()).limit(100)
    ).scalars().all()


def _recent_orders(session: Session):
    return session.execute(
        select(Order).order_by(Order.created_at.desc()).limit(100)
    ).scalars().all()


async def _submit_one(request, session, *, venue: str, form) -> tuple[str, bool]:
    inst = form.get("inst_id") or DEMO_DEFAULTS["inst_id"]
    if venue == "bitget":
        inst = inst.replace("-", "")
    sid = f"demo-{uuid.uuid4().hex[:12]}"
    payload = SignalIn(
        signal_id=sid, exchange=venue, instId=inst, market="spot",
        side=form.get("side") or DEMO_DEFAULTS["side"],
        ordType=form.get("ord_type") or DEMO_DEFAULTS["ord_type"],
        px=(form.get("px") or DEMO_DEFAULTS["px"])
           if (form.get("ord_type") or "limit") != "market" else None,
        sz=form.get("sz") or DEMO_DEFAULTS["sz"],
    )
    signal, created = ingest_signal(session, payload)
    if created:
        engine = getattr(request.app.state, "engine", None)
        if engine is not None:
            await engine.submit(signal.signal_id)
        ids = getattr(request.app.state, "last_demo_signal_ids", [])
        request.app.state.last_demo_signal_ids = ids + [sid]
    return f"{venue}:{sid}", created


def _toast(request, session, kind: str, msg: str, table: str = "signals"):
    ctx = {"request": request, "kind": kind, "msg": msg,
           "signals": _recent_signals(session), "orders": _recent_orders(session),
           "table": table}
    return templates.TemplateResponse(request, "_demo_toast.html", ctx)


@router.post("/dashboard/demo/signal")
async def demo_signal(request: Request, session: Session = Depends(get_session)):
    form = await request.form()
    if form.get("ord_type") == "market":
        return _toast(request, session, "warn",
                      "시장가 주문은 데모 UI에서 차단됩니다 — 지정가만 사용하세요")
    venue = form.get("venue", "okx")
    venues = ["okx", "bitget"] if venue == "both" else [venue]
    results, failures = [], []
    for v in venues:
        try:
            label, _ = await _submit_one(request, session, venue=v, form=form)
            results.append(label)
        except Exception as e:
            failures.append(f"{v}: {e}")
    if failures:
        msg = f"모의 샘플 일부 실패 — {'; '.join(failures)}"
        if results:
            msg += f" (성공: {', '.join(results)})"
        return _toast(request, session, "warn", msg)
    return _toast(request, session, "ok",
                  f"모의 샘플 신호 접수 — {', '.join(results)}")


@router.post("/dashboard/demo/duplicate")
async def demo_duplicate(request: Request, session: Session = Depends(get_session)):
    ids = getattr(request.app.state, "last_demo_signal_ids", [])
    if not ids:
        return _toast(request, session, "info",
                      "재전송할 신호가 없습니다 — 먼저 샘플 신호를 보내세요")
    sid = ids[-1]
    orig = session.execute(
        select(Signal).where(Signal.signal_id == sid)
    ).scalar_one_or_none()
    if orig is None:
        return _toast(request, session, "info", f"{sid} 원본을 찾을 수 없음")
    payload = SignalIn(
        signal_id=sid, exchange=orig.exchange, instId=orig.inst_id,
        market=orig.market, side=orig.side, ordType=orig.ord_type,
        px=orig.px, sz=orig.sz,
    )
    _, created = ingest_signal(session, payload)
    if created:
        return _toast(request, session, "warn", f"{sid} 중복이 신규 생성됨 — 버그!")
    return _toast(request, session, "info", f"중복 무시 (ignored_duplicate) — {sid}")


@router.post("/dashboard/demo/cancel-latest")
async def demo_cancel_latest(request: Request, session: Session = Depends(get_session)):
    form = await request.form()
    oid = form.get("client_order_id")
    if oid:
        order = session.execute(
            select(Order).where(Order.client_order_id == oid)
        ).scalar_one_or_none()
        if order is not None and order.status not in OPEN_STATUSES:
            order = None
    else:
        order = session.execute(
            select(Order).where(Order.status.in_(OPEN_STATUSES))
            .order_by(Order.created_at.desc()).limit(1)
        ).scalar_one_or_none()
    if order is None:
        return _toast(request, session, "info",
                      "취소할 오픈 주문이 없습니다", table="orders")
    adapters = getattr(request.app.state, "adapters", {})
    adapter = adapters.get(order.exchange)
    cancel = getattr(adapter, "cancel_order", None)
    if cancel is None:
        return _toast(request, session, "warn",
                      f"{order.exchange} 어댑터에 취소 기능이 없습니다",
                      table="orders")
    try:
        result = await cancel(order.client_order_id, inst_id=order.inst_id)
    except Exception as e:
        return _toast(request, session, "warn",
                      f"취소 실패 — {e}", table="orders")
    order.status = result.status if result else "cancelled"
    session.commit()
    return _toast(request, session, "ok",
                  f"모의 주문 취소 — {order.client_order_id[:12]}… → {order.status}",
                  table="orders")


@router.post("/dashboard/demo/cleanup-orders")
async def demo_cleanup_orders(request: Request, session: Session = Depends(get_session)):
    """Cancel stale open orders (e.g. old e2e leftovers) so first-time
    visitors don't see confusing price-0 live rows."""
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=STALE_ORDER_MINUTES)
    stale = session.execute(
        select(Order)
        .where(Order.status.in_(OPEN_STATUSES | {"unknown"}))
        .where(Order.created_at < cutoff)
    ).scalars().all()
    if not stale:
        return _toast(request, session, "info",
                      "정리할 오래된 오픈 주문이 없습니다", table="orders")
    adapters = getattr(request.app.state, "adapters", {})
    done, failed = 0, []
    for o in stale:
        cancel = getattr(adapters.get(o.exchange), "cancel_order", None)
        try:
            result = await cancel(o.client_order_id, inst_id=o.inst_id) if cancel else None
            o.status = result.status if result else "cancelled"
            done += 1
        except Exception as e:
            failed.append(f"{o.client_order_id[:12]}…: {e}")
    session.commit()
    msg = f"오래된 오픈 주문 정리 — {done}건 취소"
    if failed:
        msg += f", {len(failed)}건 실패 ({'; '.join(failed)})"
    return _toast(request, session, "ok" if not failed else "warn", msg,
                  table="orders")


@router.post("/dashboard/demo/reset")
async def demo_reset(request: Request, session: Session = Depends(get_session)):
    """Wipe demo signals/orders — demo mode only, keeps market snapshots."""
    if not settings.demo_trading:
        return _toast(request, session, "warn",
                      "데모 모드에서만 사용할 수 있습니다", table="orders")
    session.execute(delete(Fill))
    session.execute(delete(Order))
    session.execute(delete(SignalStateEvent))
    session.execute(delete(Signal))
    session.commit()
    request.app.state.last_demo_signal_ids = []
    return _toast(request, session, "ok",
                  "데모 데이터 초기화 완료 — 신호·주문을 모두 삭제했습니다",
                  table="orders")
