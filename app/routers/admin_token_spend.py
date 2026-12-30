"""期間限定の「トークンを使って獲得」の期間の管理。管理者だけが使う（docs/plans/mission_plan_2026-12-26.md 13章）。"""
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
from app.services import token_spend_service
from app.services.user_service import User

router = APIRouter(
    prefix="/{lang}/admin/token-spend",
    tags=["Admin Token Spend"],
    dependencies=[Depends(enforce_admin_route_permission)],
)

JST = datetime.timezone(datetime.timedelta(hours=9))
WEEKDAYS = "月火水木金土日"


class EventSave(BaseModel):
    starts_at: datetime.datetime  # 日本時間（タイムゾーンなし。datetime-local の値）
    days: int = Field(ge=1, le=14)
    event_id: int | None = None


class EventTarget(BaseModel):
    event_id: int


def _label(at: datetime.datetime) -> str:
    at = at.astimezone(JST)
    return f"{at:%Y/%m/%d}（{WEEKDAYS[at.weekday()]}）{at:%H:%M}"


def _next_start(now: datetime.datetime) -> datetime.datetime:
    """入力欄の初めの値。次の朝9時。"""
    at = now.astimezone(JST).replace(hour=9, minute=0, second=0, microsecond=0)
    return at if at > now else at + datetime.timedelta(days=1)


@router.get("", name="admin_token_spend")
async def admin_token_spend(
    request: Request,
    lang: str,
    db: asyncpg.Connection = Depends(get_shared_db),
    current_user: User = Depends(get_current_active_user),
):
    now = datetime.datetime.now(datetime.timezone.utc)
    events = []
    for e in await token_spend_service.list_events(db):
        deadline = token_spend_service.deadline_of(e["ends_at"])
        state = ("scheduled" if e["starts_at"] > now else "live" if e["ends_at"] > now else "claim" if deadline > now else "ended")
        events.append({
            **e, "state": state, "start_label": _label(e["starts_at"]), "end_label": _label(e["ends_at"]), "deadline_label": _label(deadline),
            "start_input": f"{e['starts_at'].astimezone(JST):%Y-%m-%dT%H:%M}", "days": max(1, round((e["ends_at"] - e["starts_at"]).total_seconds() / 86400)),
        })
    giveaways = [
        {"label": f"第{r['round_no']}回（{_label(r['starts_at'])} 開始）", "value": f"{r['starts_at'].astimezone(JST):%Y-%m-%dT%H:%M}"}
        for r in await db.fetch("SELECT round_no, starts_at FROM giveaway_campaigns WHERE starts_at > $1 ORDER BY starts_at LIMIT 3", now)
    ]
    return templates.TemplateResponse("admin/token_spend.html", {
        "request": request, "lang": lang, "current_page": "account", "events": events, "giveaways": giveaways,
        "steps": token_spend_service.STEPS, "reward": token_spend_service.REWARD, "default_days": token_spend_service.DEFAULT_DAYS,
        "default_start": f"{_next_start(now):%Y-%m-%dT%H:%M}",
    })


async def _run(action, failure: str):
    """登録・変更の処理を行い、できない理由・エラーを応答にする。成功なら None。"""
    try:
        await action
    except token_spend_service.ScheduleError as e:
        return JSONResponse({"success": False, "message": str(e)}, status_code=400)
    except asyncpg.PostgresError as e:
        logger.error(f"「トークンを使って獲得」の期間の{failure}中にデータベースエラーが発生しました: {e}", exc_info=True)
        return JSONResponse({"success": False, "message": f"{failure}中にエラーが発生しました"}, status_code=500)
    return None


@router.post("/save", name="admin_save_token_spend")
async def admin_save_token_spend(
    payload: EventSave,
    db: asyncpg.Connection = Depends(get_shared_db),
    current_user: User = Depends(get_current_active_user),
):
    starts_at = payload.starts_at.replace(tzinfo=JST)
    ends_at = starts_at + datetime.timedelta(days=payload.days)
    verb = "登録" if payload.event_id is None else "変更"
    if error := await _run(token_spend_service.save_event(db, starts_at, ends_at, current_user.id, payload.event_id), verb):
        return error
    period = f"{_label(starts_at)} 〜 {_label(ends_at)}"
    await _notify_admin_action(
        db, current_user, "token_spend_saved", f"「トークンを使って獲得」の期間を{verb}しました", f"管理者操作 / {period}",
        {"event_id": payload.event_id, "starts_at": starts_at.isoformat(), "ends_at": ends_at.isoformat()})
    return {"success": True, "message": f"{verb}しました"}


@router.post("/delete", name="admin_delete_token_spend")
async def admin_delete_token_spend(
    payload: EventTarget,
    db: asyncpg.Connection = Depends(get_shared_db),
    current_user: User = Depends(get_current_active_user),
):
    if error := await _run(token_spend_service.delete_event(db, payload.event_id), "取り消し"):
        return error
    await _notify_admin_action(
        db, current_user, "token_spend_deleted", "「トークンを使って獲得」の期間を取り消しました", f"管理者操作 / ID {payload.event_id}",
        {"event_id": payload.event_id})
    return {"success": True, "message": "取り消しました"}


@router.post("/finish", name="admin_finish_token_spend")
async def admin_finish_token_spend(
    payload: EventTarget,
    db: asyncpg.Connection = Depends(get_shared_db),
    current_user: User = Depends(get_current_active_user),
):
    if error := await _run(token_spend_service.finish_event(db, payload.event_id), "終了"):
        return error
    await _notify_admin_action(
        db, current_user, "token_spend_finished", "「トークンを使って獲得」を途中で終了しました", f"管理者操作 / ID {payload.event_id}",
        {"event_id": payload.event_id})
    return {"success": True, "message": "終了しました"}
