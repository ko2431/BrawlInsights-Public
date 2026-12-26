"""連続ログインで、休んだことにしない日（サーバー障害など）の管理。管理者だけが使う（docs/plans/mission_plan_2026-12-26.md 4章）。"""
from __future__ import annotations

import datetime

import asyncpg
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.core.logger import logger
from app.core.templating import templates
from app.db.db import get_shared_db
from app.routers.admin import _notify_admin_action, enforce_admin_route_permission, get_current_active_user
from app.services import login_streak
from app.services.mission_service import mission_day
from app.services.user_service import User

router = APIRouter(
    prefix="/{lang}/admin/login-free-days",
    tags=["Admin Login Free Days"],
    dependencies=[Depends(enforce_admin_route_permission)],
)

WEEKDAYS = "月火水木金土日"


class FreeDayAdd(BaseModel):
    date: datetime.date
    note: str = Field(min_length=1, max_length=100)


class FreeDayDelete(BaseModel):
    date: datetime.date


def _label(day: datetime.date) -> str:
    end = day + datetime.timedelta(days=1)
    return f"{day:%Y/%m/%d}（{WEEKDAYS[day.weekday()]}）朝9時〜{end.month}/{end.day} 朝9時"


@router.get("", name="admin_login_free_days")
async def admin_login_free_days(
    request: Request,
    lang: str,
    db: asyncpg.Connection = Depends(get_shared_db),
    current_user: User = Depends(get_current_active_user),
):
    rows = await db.fetch(
        """SELECT d.date, d.note, u.name AS created_by FROM login_free_days d LEFT JOIN users u ON u.id = d.created_by
           ORDER BY d.date DESC""")
    return templates.TemplateResponse("admin/login_free_days.html", {
        "request": request, "lang": lang, "current_page": "account", "today": mission_day().isoformat(),
        "days": [{"date": r["date"].isoformat(), "label": _label(r["date"]), "note": r["note"], "created_by": r["created_by"] or "-"} for r in rows],
    })


@router.post("/add", name="admin_add_login_free_day")
async def admin_add_login_free_day(
    payload: FreeDayAdd,
    db: asyncpg.Connection = Depends(get_shared_db),
    current_user: User = Depends(get_current_active_user),
):
    note = payload.note.strip()
    if not note:
        return JSONResponse({"success": False, "message": "理由を入力してください"}, status_code=400)
    if payload.date > mission_day():
        return JSONResponse({"success": False, "message": "先の日付は登録できません"}, status_code=400)
    try:
        added = await db.fetchval(
            "INSERT INTO login_free_days (date, note, created_by) VALUES ($1, $2, $3) ON CONFLICT (date) DO NOTHING RETURNING date",
            payload.date, note, current_user.id)
    except asyncpg.PostgresError as e:
        logger.error(f"休んだことにしない日の登録中にデータベースエラーが発生しました: {e}", exc_info=True)
        return JSONResponse({"success": False, "message": "登録中にエラーが発生しました"}, status_code=500)
    if added is None:
        return JSONResponse({"success": False, "message": "この日は登録済みです"}, status_code=400)
    login_streak.clear_free_days_cache()
    await _notify_admin_action(
        db, current_user, "login_free_day_added", "連続ログインの対象外の日を追加しました",
        f"管理者操作 / {payload.date} を追加（{note}）", {"date": payload.date.isoformat(), "note": note})
    return {"success": True, "message": "登録しました（全体への反映は最大5分後）"}


@router.post("/delete", name="admin_delete_login_free_day")
async def admin_delete_login_free_day(
    payload: FreeDayDelete,
    db: asyncpg.Connection = Depends(get_shared_db),
    current_user: User = Depends(get_current_active_user),
):
    deleted = await db.fetchval("DELETE FROM login_free_days WHERE date = $1 RETURNING date", payload.date)
    if deleted is None:
        return JSONResponse({"success": False, "message": "この日は登録されていません"}, status_code=404)
    login_streak.clear_free_days_cache()
    await _notify_admin_action(
        db, current_user, "login_free_day_deleted", "連続ログインの対象外の日を削除しました",
        f"管理者操作 / {payload.date} を削除", {"date": payload.date.isoformat()})
    return {"success": True, "message": "削除しました"}
