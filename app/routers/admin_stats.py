"""管理者向け統計の API（docs/plans/admin_stats_plan_2026-12-06.md 14.3）。

管理画面のセッションと統計専用トークンのいずれかで認証する。
閲覧区分は認証時に決定し、カタログ・時系列・レポートに共通で適用する。
"""
from __future__ import annotations

import datetime

import asyncpg
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field

from app.core.admin_permissions import PERM_STATS_ANNOTATE, user_has_perm
from app.core.templating import templates
from app.db.db import get_shared_db
from app.routers.admin import enforce_admin_route_permission
from app.services import stats_access, stats_query, stats_registry, stats_report
from app.services.admin_audit_service import record_admin_audit
from app.utils.utils import get_remote_ip
from app.services.stats_collector import JST

# [この部分は公開用リポジトリでは非公開にされています]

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
    return templates.TemplateResponse("admin/stats.html", {
        "request": request, "lang": lang, "current_page": "account",
        "manage_tokens": request.state.current_user.is_admin, "stats_categories": stats_registry.CATEGORIES,
        "token_days": stats_access.LIFETIMES, "token_limit": stats_access.PER_MINUTE,
    })


@router.get("/api/stats/catalog", name="admin_stats_catalog")
async def admin_stats_catalog(request: Request):
    categories = request.state.stats_categories
    return JSONResponse({
        "success": True, **stats_registry.catalog(categories),
        "can_annotate": not request.state.stats_token and user_has_perm(request.state.current_user, PERM_STATS_ANNOTATE),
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
    categories = request.state.stats_categories
    keys = [k.strip() for k in metric.split(",") if k.strip()]
    try:
        if not keys:
            raise stats_query.QueryError("指標を指定してください")
        if len(keys) > MAX_METRICS:
            raise stats_query.QueryError(f"指標は{MAX_METRICS}件まで指定できます")
        if grain not in stats_query.GRAINS:
            raise stats_query.QueryError(f"粒度の指定が正しくありません: {grain}")
        end = _parse_date(to, _today())
        if not 2000 <= end.year <= 2100:
            raise stats_query.QueryError("終了日の指定が正しくありません")
        start = _parse_date(from_, end - datetime.timedelta(days=DEFAULT_DAYS - 1))
        if start > end:
            raise stats_query.QueryError("開始日は終了日以前を指定してください")
        if (end - start).days + 1 > MAX_DAYS[grain]:
            raise stats_query.QueryError(f"期間が長すぎます（{grain}は最大{MAX_DAYS[grain]}日間まで）")
        conditions = stats_query.parse_where(where)
        if len(conditions) > 10:
            raise stats_query.QueryError("絞り込み条件は10件まで指定できます")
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


@router.get("/api/stats/report.md", name="admin_stats_report")
async def admin_stats_report(
    request: Request, from_: str | None = Query(None, alias="from"), to: str | None = None,
):
    categories = request.state.stats_categories
    if not categories:
        return _error("閲覧できる統計がありません", 403)
    latest = stats_report.latest_day(datetime.datetime.now(JST))
    try:
        end = _parse_date(to, latest)
        if end > latest or end.year < 2000:
            return _error(f"終了日は日次集計の対象日（{latest}）以前を指定してください")
        start = _parse_date(from_, end - datetime.timedelta(days=6))
    except stats_query.QueryError as e:
        return _error(str(e))
    if not 1 <= (end - start).days + 1 <= stats_report.MAX_DAYS:
        return _error(f"期間は1〜{stats_report.MAX_DAYS}日間で指定してください")
    return PlainTextResponse(await stats_report.report(categories, start, end), media_type="text/markdown")


# [この部分は公開用リポジトリでは非公開にされています]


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
