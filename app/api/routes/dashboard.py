import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.db.models import ErrorEvent, Order, Signal, Snapshot
from app.db.session import get_session
from app.services.order_service import OPEN_STATUSES

templates = Jinja2Templates(directory=Path(__file__).parent.parent.parent / "templates")


def _snapshot_summary(s: Snapshot) -> str:
    p = s.payload or {}
    if s.kind == "ticker":
        d = p.get("data") or {}
        parts = [f"last={d.get('last', '—')}"]
        for k in ("bidPx", "askPx", "vol24h"):
            if d.get(k) is not None:
                parts.append(f"{k}={d[k]}")
        return "  ".join(parts)
    return json.dumps(p, ensure_ascii=False, sort_keys=True)


_QUOTE_CCYS = ("USDT", "USDC", "USD", "KRW")


def _fmt_num(v) -> str:
    """Decimal → plain readable string: no trailing zeros, no exponent form."""
    if v is None:
        return "—"
    try:
        s = format(Decimal(str(v)).normalize(), "f")
    except (InvalidOperation, ValueError):
        return str(v)
    return s


def _fmt_inst(v) -> str:
    """Display symbols uniformly: Bitget's BTCUSDT → BTC-USDT."""
    if not v or "-" in v:
        return v or "—"
    for q in _QUOTE_CCYS:
        if v.endswith(q) and len(v) > len(q):
            return f"{v[:-len(q)]}-{q}"
    return v


templates.env.filters["snap_summary"] = _snapshot_summary
templates.env.filters["fmt_num"] = _fmt_num
templates.env.filters["fmt_inst"] = _fmt_inst
templates.env.globals["demo_mode"] = lambda: settings.demo_trading

_CHART_COLORS = {"okx": "#3DDC97", "bitget": "#5BA8FF"}


def _ticker_charts(snapshots, width=900, height=220, pad=10, max_pts=120):
    """Group ticker snapshots into one chart per instId, exchange lines
    overlaid on a shared y-scale with a gradient area fill."""
    grouped: dict[str, dict[str, list[float]]] = {}
    for s in snapshots:
        p = s.payload or {}
        last = (p.get("data") or {}).get("last")
        try:
            v = float(last)
        except (TypeError, ValueError):
            continue
        grouped.setdefault(p.get("instId", "?"), {}).setdefault(s.exchange, []).append(v)
    charts = []
    for inst_id, by_ex in sorted(grouped.items()):
        all_vals = [v for vals in by_ex.values() for v in vals[:max_pts]]
        lo, hi = min(all_vals), max(all_vals)
        span = (hi - lo) or 1.0

        def y(v):
            return height - pad - (v - lo) / span * (height - 2 * pad)

        series = []
        for ex, vals in sorted(by_ex.items()):
            vals = vals[:max_pts][::-1]  # chronological
            n = len(vals)
            xs = [pad + i * (width - 2 * pad) / max(n - 1, 1) for i in range(n)]
            line = " ".join(f"{x:.1f},{y(v):.1f}" for x, v in zip(xs, vals))
            series.append({
                "exchange": ex, "color": _CHART_COLORS.get(ex, "#8B9BB0"),
                "last": vals[-1], "points": line,
                "area": f"{xs[0]:.1f},{height} {line} {xs[-1]:.1f},{height}",
            })
        charts.append({
            "label": inst_id, "lo": lo, "hi": hi, "w": width, "h": height,
            "grid": [pad + i * (height - 2 * pad) / 4 for i in range(5)],
            "series": series,
        })
    return charts

router = APIRouter()
html = APIRouter(default_response_class=HTMLResponse)


def _summary(session: Session) -> dict:
    sig_total = session.execute(select(func.count(Signal.id))).scalar_one()
    ord_total = session.execute(select(func.count(Order.id))).scalar_one()
    ord_open = session.execute(
        select(func.count(Order.id)).where(Order.status.in_(OPEN_STATUSES | {"unknown"}))
    ).scalar_one()
    ord_failed = session.execute(
        select(func.count(Order.id)).where(Order.status == "failed")
    ).scalar_one()
    err_total = session.execute(select(func.count(ErrorEvent.id))).scalar_one()
    return {
        "signals": {"total": sig_total},
        "orders": {"total": ord_total, "open": ord_open, "failed": ord_failed},
        "errors": err_total,
    }


@router.get("/api/dashboard/summary")
def api_summary(session: Session = Depends(get_session)):
    return _summary(session)


@router.get("/api/dashboard/candles")
async def api_candles(request: Request, exchange: str = "okx",
                      inst: str = "BTC-USDT", bar: str = "1m"):
    adapter = getattr(request.app.state, "market_adapters", {}).get(exchange)
    get_candles = getattr(adapter, "get_candles", None)
    if get_candles is None:
        from fastapi import HTTPException

        raise HTTPException(status_code=400,
                            detail=f"unknown exchange: {exchange}")
    try:
        rows = await get_candles(inst, bar)
    except Exception as e:
        from fastapi import HTTPException

        raise HTTPException(status_code=502, detail=str(e)) from e
    return [
        {"time": r["ts"] // 1000, "open": str(r["o"]), "high": str(r["h"]),
         "low": str(r["l"]), "close": str(r["c"]),
         "volume": str(r["vol"]) if r.get("vol") is not None else None}
        for r in rows
    ]


@html.get("/dashboard")
def home(request: Request, session: Session = Depends(get_session)):
    signals = session.execute(
        select(Signal).order_by(Signal.created_at.desc()).limit(20)
    ).scalars().all()
    engine = getattr(request.app.state, "engine", None)
    engine_status = "ok" if getattr(engine, "_running", False) else "waking"
    return templates.TemplateResponse(request, "home.html", {
        "summary": _summary(session), "signals": signals,
        "engine_status": engine_status, "app_version": settings.app_version,
    })


@html.get("/dashboard/_cards")
def cards_partial(request: Request, session: Session = Depends(get_session)):
    return templates.TemplateResponse(request, "_cards.html",
                                      {"summary": _summary(session)})


@html.get("/dashboard/signals")
def signals_page(request: Request, session: Session = Depends(get_session)):
    signals = session.execute(
        select(Signal).order_by(Signal.created_at.desc()).limit(100)
    ).scalars().all()
    return templates.TemplateResponse(request, "signals.html", {"signals": signals})


@html.get("/dashboard/orders")
def orders_page(request: Request, session: Session = Depends(get_session)):
    orders = session.execute(
        select(Order).order_by(Order.created_at.desc()).limit(100)
    ).scalars().all()
    return templates.TemplateResponse(request, "orders.html", {"orders": orders})


@html.get("/dashboard/errors")
def errors_page(request: Request, session: Session = Depends(get_session)):
    errors = session.execute(
        select(ErrorEvent).order_by(ErrorEvent.created_at.desc()).limit(100)
    ).scalars().all()
    return templates.TemplateResponse(request, "errors.html", {"errors": errors})


@html.get("/dashboard/assets")
def assets_page(request: Request, session: Session = Depends(get_session)):
    snapshots = session.execute(
        select(Snapshot).order_by(Snapshot.created_at.desc()).limit(50)
    ).scalars().all()
    tickers = session.execute(
        select(Snapshot).where(Snapshot.kind == "ticker")
        .order_by(Snapshot.created_at.desc()).limit(480)
    ).scalars().all()
    return templates.TemplateResponse(request, "assets.html", {
        "snapshots": snapshots, "charts": _ticker_charts(tickers),
    })
