"""管理者向け統計の累計。早朝の重いタスクとして表を1つずつ読み、前日分を直接記録する。"""
from __future__ import annotations

import asyncio
import datetime
from typing import Any

import asyncpg

from app.core.logger import logger
from app.db.db import is_transient_pg_error
from app.services.stats_collector import set_daily
from app.services.stats_jobs import jst_yesterday

# プレイヤーと投稿は内訳も1回の走査で数える。自動取得対象は旧統計と同じく無効分も含む。
_COUNTS = {
    "players": """
        SELECT count(*) FILTER (WHERE NOT is_invalid) AS "players.total",
               count(*) FILTER (WHERE NOT is_invalid AND level >= 20) AS "players.viewed",
               count(*) FILTER (WHERE level >= 30) AS "players.auto_acquire",
               count(*) FILTER (WHERE is_invalid) AS "players.invalid",
               count(*) FILTER (WHERE NOT is_invalid AND level = 10) AS "players.inactive"
        FROM players
    """,
    "player_logs": 'SELECT count(*) AS "player_logs.total" FROM player_logs',
    "clubs": 'SELECT count(*) AS "clubs.total" FROM clubs WHERE NOT is_invalid',
    "posts": """
        SELECT count(*) AS "board.posts_total",
               count(*) FILTER (WHERE type = 'team') AS team,
               count(*) FILTER (WHERE type = 'friend') AS friend,
               count(*) FILTER (WHERE type = 'club') AS club,
               count(*) FILTER (WHERE type = 'general') AS general
        FROM posts WHERE NOT is_deleted
    """,
    "messages": 'SELECT count(*) AS "board.messages_total" FROM messages WHERE NOT is_deleted',
    "reactions": 'SELECT count(*) AS "board.reactions_total" FROM reactions',
}


async def _count(db: asyncpg.Connection, table: str) -> dict[str, int]:
    # タイムアウト後も同じ接続で推計・次の集計を続けられるよう、表ごとに区切る。
    async with db.transaction():
        await db.execute("SET LOCAL max_parallel_workers_per_gather = 1")
        await db.execute("SET LOCAL statement_timeout = '45s'")
        return dict(await db.fetchrow(_COUNTS[table]))


async def _estimate(db: asyncpg.Connection, table: str) -> dict[str, int]:
    """直近のANALYZE等による行数と、無効フラグ・レベルの分布から推計する。"""
    total = await db.fetchval(
        "SELECT reltuples::bigint FROM pg_class WHERE oid = $1::regclass", f"public.{table}"
    )
    if total is None or total < 0:
        raise RuntimeError(f"行数を推計する統計情報がありません (table={table})")
    if table == "player_logs":
        return {"player_logs.total": total}

    rows = await db.fetch("""
        SELECT attname, most_common_vals::text::text[] AS vals, most_common_freqs AS freqs
        FROM pg_stats
        WHERE schemaname = 'public' AND tablename = 'players' AND NOT inherited
          AND attname IN ('level', 'is_invalid')
    """)
    freq = {r["attname"]: dict(zip(r["vals"] or [], r["freqs"] or [], strict=True)) for r in rows}
    invalid = freq.get("is_invalid", {})
    levels = freq.get("level", {})
    if not invalid or not levels:
        raise RuntimeError("プレイヤーの内訳を推計する統計情報がありません")
    # どちらも非NULL列。無効かどうかとレベルは独立と仮定する。
    p_valid = invalid.get("f", 1 - invalid.get("t", 0))
    valid = round(total * p_valid)
    return {
        "players.total": valid,
        "players.viewed": round(valid * sum(p for level, p in levels.items() if int(level) >= 20)),
        "players.auto_acquire": round(total * sum(p for level, p in levels.items() if int(level) >= 30)),
        "players.invalid": total - valid,
        "players.inactive": round(valid * levels.get("10", 0)),
    }


async def stats_daily_totals_task(db: asyncpg.Connection, ctx=None, *, day: datetime.date | None = None) -> dict[str, Any]:
    """失敗した表があれば他の表を記録してから失敗を返し、日次の追い実行に任せる。"""
    day = day or jst_yesterday()
    # 追い実行では同じ対象日で書き込み済みの表を数え直さない。
    checkpoint = ctx.get_checkpoint() if ctx is not None else {}
    if checkpoint.get("day") != day.isoformat():
        checkpoint = {}
    completed = set(checkpoint.get("completed", []))
    estimated = list(checkpoint.get("estimated", []))
    written = checkpoint.get("rows", 0)
    failed: list[str] = []
    for table in _COUNTS:
        if table in completed:
            continue
        if ctx is not None and ctx.should_stop:
            raise asyncio.CancelledError
        try:
            source = "live"
            try:
                counts = await _count(db, table)
            except (TimeoutError, asyncpg.QueryCanceledError):
                if table not in ("players", "player_logs"):
                    raise
                counts = await _estimate(db, table)
                source = "estimate"
                logger.warning(f"累計の集計がタイムアウトしたため推計しました (day={day}, table={table})")
            rows = [
                ("board.posts_total", {"type": key}, value) if table == "posts" and key != "board.posts_total"
                else (key, {}, value)
                for key, value in counts.items()
            ]
            n = await set_daily(db, day, rows, source=source)
            written += n
            if n and source == "estimate":
                estimated.append(table)
            completed.add(table)
            if ctx is not None:
                await ctx.save_checkpoint(day=day.isoformat(), completed=sorted(completed), estimated=estimated, rows=written)
        except Exception as e:
            if is_transient_pg_error(e):
                raise  # ワーカーで接続を取り直し、保存済みの表の続きから再開する
            failed.append(table)
            logger.error(f"累計の記録に失敗しました (day={day}, table={table}): {e}", exc_info=True)
    if failed:
        raise RuntimeError(f"累計の一部を記録できませんでした (day={day}, tables={','.join(failed)})")
    logger.info(f"累計を記録しました (day={day}, rows={written}, estimated={estimated})")
    return {"day": day.isoformat(), "rows": written, "estimated": estimated}
