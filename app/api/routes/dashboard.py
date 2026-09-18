import json
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session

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


templates.env.filters["snap_summary"] = _snapshot_summary

_CHART_COLORS = {"okx": "#3DDC97", "bitget": "#5BA8FF"}


def _ticker_charts(snapshots, width=600, height=80, pad=6, max_pts=120):
    """Group ticker snapshots into per-(exchange, instId) SVG sparklines."""
    series: dict[tuple[str, str], list[float]] = {}
    for s in snapshots:
        p = s.payload or {}
        last = (p.get("data") or {}).get("last")
        try:
            v = float(last)
        except (TypeError, ValueError):
            continue
        series.setdefault((s.exchange, p.get("instId", "?")), []).append(v)
    charts = []
    for (exchange, inst_id), vals in sorted(series.items()):
        vals = vals[:max_pts][::-1]  # chronological
        lo, hi = min(vals), max(vals)
        span = (hi - lo) or 1.0
        n = len(vals)
        pts = " ".join(
            f"{pad + i * (width - 2 * pad) / max(n - 1, 1):.1f},"
            f"{height - pad - (v - lo) / span * (height - 2 * pad):.1f}"
            for i, v in enumerate(vals)
        )
        charts.append({
            "label": f"{exchange} {inst_id}", "points": pts,
            "color": _CHART_COLORS.get(exchange, "#8B9BB0"),
            "last": vals[-1], "lo": lo, "hi": hi,
            "w": width, "h": height,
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


@html.get("/dashboard")
def home(request: Request, session: Session = Depends(get_session)):
    signals = session.execute(
        select(Signal).order_by(Signal.created_at.desc()).limit(20)
    ).scalars().all()
    return templates.TemplateResponse(request, "home.html", {
        "summary": _summary(session), "signals": signals,
    })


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
