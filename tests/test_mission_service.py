"""デイリーミッションの割り当て（services/mission_service.py）のテスト。DB を使う。"""
import asyncio
import datetime
import random
from types import SimpleNamespace

import pytest

from app.services import mission_catalog as catalog
from app.services import mission_service as ms
from test_admin_stats import _ensure_users

UID, OTHER = 900201, 900202
NOW = datetime.datetime(2027, 3, 1, 3, 0, tzinfo=datetime.timezone.utc)
TODAY = NOW.date()


def user(**kw):
    return SimpleNamespace(**{"id": UID, "lang": "ja", "is_prohibit_posting": False, "is_prohibit_giveaway": False, **kw})


async def _clear(conn):
    await conn.execute("DELETE FROM user_daily_missions")
    await conn.execute("DELETE FROM user_feature_usage")
    await conn.execute("DELETE FROM posts WHERE host_id = ANY($1::int[]) OR type = 'theme'", [UID, OTHER])
    await conn.execute("DELETE FROM users WHERE id = ANY($1::int[])", [UID, OTHER])


@pytest.fixture
def events(monkeypatch):
    """開催中の企画・大会の有無だけ差し替える。"""
    state = {"giveaway": False, "tournament": False}

    async def fake(db, lang, now):
        return state["giveaway"], state["tournament"]

    monkeypatch.setattr(ms, "_open_events", fake)
    monkeypatch.setattr(ms, "_theme_count", {"at": 0.0, "count": 0})
    return state


async def _post(conn, type_="general", host=UID, days_ago=1):
    return await conn.fetchval(
        "INSERT INTO posts (type, host_id, host_ip, created_at) VALUES ($1, $2, '127.0.0.1', $3) RETURNING id",
        type_, host, NOW - datetime.timedelta(days=days_ago))


def test_mission_day_changes_at_9_in_japan():
    jst = datetime.timezone(datetime.timedelta(hours=9))
    assert ms.mission_day(datetime.datetime(2026, 12, 26, 8, 59, tzinfo=jst)) == datetime.date(2026, 12, 25)
    assert ms.mission_day(datetime.datetime(2026, 12, 26, 9, 0, tzinfo=jst)) == datetime.date(2026, 12, 26)


@pytest.mark.asyncio(loop_scope="session")
async def test_context_of_a_new_user(test_db_pool, events):
    async with test_db_pool.acquire() as conn:
        await _clear(conn)
        await _ensure_users(conn, [UID])
        ctx = await ms.build_context(conn, user(), NOW)
        assert (ctx.today, ctx.lang, ctx.persona, ctx.usage, ctx.recent) == (TODAY, "ja", "none", {}, {})
        assert ctx.flags == {"can_post", "not_in_giveaway"}  # テーマ掲示板がないので theme_likes_left は付かない
        events.update(giveaway=True, tournament=True)
        ctx = await ms.build_context(conn, user(is_prohibit_posting=True, lang="en"), NOW)
        assert ctx.lang == "en" and ctx.flags == {"not_in_giveaway", "giveaway_open", "public_tournament"}
        assert "giveaway_open" not in (await ms.build_context(conn, user(is_prohibit_giveaway=True), NOW)).flags
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_context_reads_how_the_user_uses_boards(test_db_pool, events):
    async with test_db_pool.acquire() as conn:
        await _clear(conn)
        await _ensure_users(conn, [UID, OTHER])
        post = await _post(conn, host=OTHER)
        old = await _post(conn, host=UID, days_ago=31)  # 30日より前の投稿は数えない
        assert (await ms.build_context(conn, user(), NOW)).persona == "none"

        await conn.execute("INSERT INTO user_feature_usage VALUES ($1, 'board_team', $2, 1)", UID, TODAY - datetime.timedelta(days=2))
        assert (await ms.build_context(conn, user(), NOW)).persona == "reader"
        await conn.execute("DELETE FROM user_feature_usage")
        await conn.execute("INSERT INTO post_votes (post_id, user_id, vote_type, created_at) VALUES ($1, $2, 1, $3)", post, UID, NOW)
        assert (await ms.build_context(conn, user(), NOW)).persona == "reader"

        await conn.execute("INSERT INTO messages (thread_id, user_id, user_ip, created_at, message) VALUES ($1, $2, '127.0.0.1', $3, 'x')",
                           old, UID, NOW - datetime.timedelta(days=3))
        ctx = await ms.build_context(conn, user(), NOW)
        assert ctx.persona == "talker" and "chatted" in ctx.flags
        await conn.execute("DELETE FROM messages WHERE user_id = $1", UID)
        await _post(conn)
        ctx = await ms.build_context(conn, user(), NOW)
        assert ctx.persona == "talker" and "chatted" not in ctx.flags  # 投稿だけの人
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_theme_likes_and_images(test_db_pool, events):
    async with test_db_pool.acquire() as conn:
        await _clear(conn)
        await _ensure_users(conn, [UID])
        themes = [await _post(conn, "theme", host=None) for _ in range(ms.THEME_LIKES_MARGIN)]
        assert "theme_likes_left" in (await ms.build_context(conn, user(), NOW)).flags
        await conn.execute("INSERT INTO post_votes (post_id, user_id, vote_type, created_at) VALUES ($1, $2, 1, $3)",
                           themes[0], UID, NOW - datetime.timedelta(days=60))
        assert "theme_likes_left" not in (await ms.build_context(conn, user(), NOW)).flags

        for hours in (24, 25, 48, 24 * 40):  # 昨日2回・一昨日・40日前
            await conn.execute(
                """INSERT INTO image_generation_jobs (user_id, player_tag, platform, lang, image_type, orientation, created_at)
                   VALUES ($1, '#X', 'web', 'ja', 'max_winstreak', 'portrait', $2)""", UID, NOW - datetime.timedelta(hours=hours))
        usage = (await ms.build_context(conn, user(), NOW)).usage
        assert usage == {"image:max_winstreak": (TODAY - datetime.timedelta(days=1), 0b11)}
        await conn.execute("DELETE FROM image_generation_jobs WHERE user_id = $1", UID)
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_ensure_today_fixes_two_missions(test_db_pool, events):
    async with test_db_pool.acquire() as conn:
        await _clear(conn)
        await _ensure_users(conn, [UID])
        first = await ms.ensure_today(conn, user(), NOW, random.Random(1))
        assert [a.slot for a in first] == [1, 2] and all(a.mission and a.mission.slot == a.slot for a in first)
        assert await ms.ensure_today(conn, user(), NOW, random.Random(99)) == first  # 選び直さない

        tomorrow = await ms.ensure_today(conn, user(), NOW + datetime.timedelta(days=1), random.Random(1))
        assert not {a.key for a in first} & {a.key for a in tomorrow}  # 前の日と同じものは出ない
        both = await ms.fetch_assigned(conn, UID, [TODAY, TODAY + datetime.timedelta(days=1)])
        assert both == tomorrow + first
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_simultaneous_first_visits_get_the_same_missions(test_db_pool, events):
    async with test_db_pool.acquire() as conn:
        await _clear(conn)
        await _ensure_users(conn, [UID])

    async def visit(seed):
        async with test_db_pool.acquire() as c:
            return await ms.ensure_today(c, user(), NOW, random.Random(seed))

    results = await asyncio.gather(*(visit(seed) for seed in range(5)))
    assert all(r == results[0] and len(r) == 2 for r in results)
    async with test_db_pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM user_daily_missions") == 2
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_open_events_uses_current_campaigns_and_tournaments(test_db_pool):
    async with test_db_pool.acquire() as conn:
        assert await ms._open_events(conn, "ja", NOW) == (False, False)


@pytest.mark.asyncio(loop_scope="session")
async def test_cleanup_and_unknown_mission(test_db_pool):
    async with test_db_pool.acquire() as conn:
        await _clear(conn)
        await conn.execute(
            """INSERT INTO user_daily_missions (date, user_id, slot, mission) SELECT (now() AT TIME ZONE 'UTC')::date - d, $1, 1, 'gone'
               FROM unnest(ARRAY[0, 30, 31, 90]) d""", UID)
        assert await ms.cleanup(conn) == 2
        rows = await ms.fetch_assigned(conn, UID, [datetime.datetime.now(datetime.timezone.utc).date()])
        assert rows[0].key == "gone" and rows[0].mission is None
        await _clear(conn)


def test_every_enabled_mission_can_appear():
    """条件がすべてそろった人には、60種のどれも出うる。"""
    ctx = catalog.Context(today=TODAY, persona="talker", flags=frozenset(
        {"can_post", "chatted", "theme_likes_left", "giveaway_open", "not_in_giveaway", "public_tournament"}))
    rng = random.Random(5)
    seen = {m.key for _ in range(6000) for m in catalog.choose_day(ctx, rng).values()}
    assert seen == {k for k, m in catalog.MISSIONS.items() if m.enabled}
