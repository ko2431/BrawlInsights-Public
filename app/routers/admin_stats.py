"""管理者向け統計の API（docs/plans/admin_stats_plan_2026-12-06.md 14.3）。

ルートの権限は page.stats.view（admin_permissions.resolve_admin_route_permission）。
指標ごとの区分（利用・掲示板・企画・トークン経済・売上・運用・システム）は、ここで確かめて見られないものは返さない。
"""
from __future__ import annotations

import datetime

import asyncpg
from fastapi import APIRouter, Body, Depends, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from app.core.admin_permissions import PERM_STATS_ANNOTATE, user_has_perm
from app.core.templating import templates
from app.db.db import get_shared_db
from app.routers.admin import enforce_admin_route_permission
from app.services import stats_query, stats_registry
from app.services.admin_audit_service import record_admin_audit
from app.utils.utils import get_remote_ip
from app.services.stats_collector import JST

router = APIRouter(
    prefix="/{lang}/admin",
    tags=["Admin Stats"],
    dependencies=[Depends(enforce_admin_route_permission)],
)

DEFAULT_DAYS = 90
MAX_DAYS = {"hour": 31, "day": 3660, "week": 3660, "month": 3660}
MAX_METRICS = 12


def _today() -> datetime.date:
    return datetime.datetime.now(JST).date()


def _parse_date(text: str | None, default: datetime.date) -> datetime.date:
    if not text:
        return default
    try:
        return datetime.date.fromisoformat(text)
    except ValueError as e:
        raise stats_query.QueryError(f"日付の形式が正しくありません（YYYY-MM-DD）: {text}") from e


def _error(message: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"success": False, "message": message}, status_code=status)


@router.get("/stats", name="admin_stats")
async def admin_stats(request: Request, lang: str):
    """統計データのページ。数字はブラウザから下の API で読む（区分の権限で見られないものは返さない）。"""
    return templates.TemplateResponse("admin/stats.html", {"request": request, "lang": lang, "current_page": "account"})


@router.get("/api/stats/catalog", name="admin_stats_catalog")
async def admin_stats_catalog(request: Request):
    user = request.state.current_user
    categories = stats_registry.visible_categories(user)
    return JSONResponse({
        "success": True, **stats_registry.catalog(categories),
        "can_annotate": user_has_perm(user, PERM_STATS_ANNOTATE),
    })


@router.get("/api/stats/series", name="admin_stats_series")
async def admin_stats_series(
    request: Request,
    metric: str = Query(..., description="指標のキー。カンマ区切りで複数（12個まで）"),
    from_: str | None = Query(None, alias="from"),
    to: str | None = Query(None),
    grain: str = Query("day"),
    by: str | None = Query(None),
    where: str | None = Query(None, description="key:value をカンマ区切りで"),
    top: int = Query(10),
    format: str = Query("json"),
):
    categories = stats_registry.visible_categories(request.state.current_user)
    keys = [k.strip() for k in metric.split(",") if k.strip()][:MAX_METRICS]
    try:
        if not keys:
            raise stats_query.QueryError("指標を指定してください")
        if grain not in stats_query.GRAINS:
            raise stats_query.QueryError(f"粒度の指定が正しくありません: {grain}")
        end = _parse_date(to, _today())
        start = _parse_date(from_, end - datetime.timedelta(days=DEFAULT_DAYS - 1))
        if start > end:
            raise stats_query.QueryError("開始日は終了日以前を指定してください")
        if (end - start).days + 1 > MAX_DAYS[grain]:
            raise stats_query.QueryError(f"期間が長すぎます（{grain}は最大{MAX_DAYS[grain]}日間まで）")
        conditions = stats_query.parse_where(where)
        for key in keys:
            definition = stats_registry.get(key)
            if definition is None:
                raise stats_query.QueryError(f"指標が見つかりません: {key}")
            if definition.category not in categories:
                return _error(f"この指標を閲覧する権限がありません: {key}", 403)
        results = await stats_query.cached_series_batch(
            keys, start, end, grain=grain, by=by or None, where=conditions, top=top,
        )
    except stats_query.QueryError as e:
        return _error(str(e))
    if format == "csv":
        return PlainTextResponse(stats_query.to_csv(results), media_type="text/csv; charset=utf-8")
    return JSONResponse({"success": True, "results": results})


@router.get("/api/stats/annotations", name="admin_stats_annotations")
async def admin_stats_annotations(
    from_: str | None = Query(None, alias="from"),
    to: str | None = Query(None),
    db: asyncpg.Connection = Depends(get_shared_db),
):
    try:
        end = _parse_date(to, _today())
        start = _parse_date(from_, end - datetime.timedelta(days=DEFAULT_DAYS - 1))
    except stats_query.QueryError as e:
        return _error(str(e))
    return JSONResponse({"success": True, "annotations": await stats_query.annotations(db, start, end)})


@router.post("/api/stats/annotations", name="admin_stats_annotation_save")
async def admin_stats_annotation_save(
    request: Request,
    payload: dict = Body(...),
    db: asyncpg.Connection = Depends(get_shared_db),
):
    """注釈を足す・直す（手で足したものだけ）。権限は page.stats.annotate（ルートの権限で確認済み）。"""
    user = request.state.current_user
    try:
        saved = await stats_query.save_annotation(db, payload, getattr(user, "id", None))
    except stats_query.QueryError as e:
        return _error(str(e))
    action = "編集" if payload.get("id") else "追加"
    await record_admin_audit(
        db, user, "stats.annotation.save", summary=f"統計の注釈を{action}しました: {saved['title']}",
        target_type="stats_annotation", target_id=saved["id"], payload=saved, ip=get_remote_ip(request),
    )
    return JSONResponse({"success": True, "annotation": saved})


@router.post("/api/stats/annotations/delete", name="admin_stats_annotation_delete")
async def admin_stats_annotation_delete(
    request: Request,
    payload: dict = Body(...),
    db: asyncpg.Connection = Depends(get_shared_db),
):
    user = request.state.current_user
    try:
        raw_id = payload.get("id")
        if raw_id is None or raw_id == "":
            raise stats_query.QueryError("注釈IDを指定してください")
        deleted = await stats_query.delete_annotation(db, int(raw_id))
    except (stats_query.QueryError, ValueError, TypeError) as e:
        return _error(str(e) if isinstance(e, stats_query.QueryError) else "注釈IDの形式が正しくありません")
    await record_admin_audit(
        db, user, "stats.annotation.delete", summary=f"統計の注釈を削除しました: {deleted['title']}",
        target_type="stats_annotation", target_id=deleted["id"], payload=deleted, ip=get_remote_ip(request),
    )
    return JSONResponse({"success": True})
