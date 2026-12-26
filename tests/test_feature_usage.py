"""使った機能の記録（ミッションの出し分け用。docs/plans/mission_plan_2026-12-26.md 10.4）のテスト。"""
import asyncio
import datetime
from types import SimpleNamespace

import pytest

from app.core import stats_middleware
from app.services import feature_usage
from test_admin_stats import FakeRedis

D = datetime.date


class Redis(FakeRedis):
    """hset の mapping も使えるようにする。"""

    async def hset(self, key, field=None, value=None, mapping=None):
        self.hashes.setdefault(key, {}).update(mapping or {field: str(value)})
        return 1


@pytest.fixture(autouse=True)
def clean_buffer(monkeypatch):
    monkeypatch.setattr(feature_usage, "_buffer", set())


def _scope(route, user_id=7, query=b""):
    return {"route": SimpleNamespace(name=route), "query_string": query,
            "state": {"current_user": SimpleNamespace(id=user_id) if user_id else None}}


def _noted():
    return {(uid, feature) for _, uid, feature in feature_usage._buffer}


@pytest.mark.parametrize("route,query,expected", [
    ("get_player_profile", b"", ("player_profile",)),
    ("get_player_battles", b"", ("player_battles",)),
    ("get_player_battles_fragment", b"tab=powerleague&page=1", ("player_battles", "player_ranked_battles")),
    ("get_player_battles", b"tab=analysis", ("player_battles", "player_battle_analysis")),
    ("custom_ranking", b"type=solo_victories&region=global", ("victories",)),
    ("custom_ranking", b"type=prestige", ()),  # 「旧〇〇」は対象にしない
    ("custom_ranking", b"", ()),
    ("chat_thread", b"from=theme", ()),  # スレッドの種類は、チャットの画面の側で見る
    ("pick_tool", b"", ("pick_tool",)),
    ("announcement_detail", b"", ("announcements",)),
    ("account_page", b"", ()),
    (None, b"", ()),
])
def test_features_of(route, query, expected):
    assert feature_usage.features_of(route, query) == expected


def test_all_routes_exist():
    """ルート名を変えたときに、記録が黙って止まらないようにする。"""
    from app.main import app
    names = {getattr(route, "name", None) for route in app.routes}
    used = set(feature_usage.ROUTE_FEATURES) | feature_usage._BATTLE_ROUTES | {"custom_ranking"}
    assert used <= names


def test_note_request_only_counts_successful_pages_of_logged_in_users():
    feature_usage.note_request(_scope("trophy_table"), 200)
    feature_usage.note_request(_scope("trophy_table"), 200)  # 同じ日の2回目は増えない
    feature_usage.note_request(_scope("map_rotation"), 404)
    feature_usage.note_request(_scope("map_rotation"), 302)
    feature_usage.note_request(_scope("map_rotation", user_id=None), 200)
    feature_usage.note_request(_scope("home"), 200)
    assert _noted() == {(7, "trophy_table")}
    assert len(feature_usage._buffer) == 1


@pytest.mark.asyncio
async def test_middleware_notes_after_response():
    async def app(scope, receive, send):
        scope["route"] = SimpleNamespace(name="all_maps")
        scope["state"]["current_user"] = SimpleNamespace(id=8)
        await send({"type": "http.response.start", "status": 200})

    async def send(_message):
        pass

    scope = {"type": "http", "path": "/ja/tools/all_maps", "headers": [], "state": {}, "query_string": b""}
    await stats_middleware.StatsMiddleware(app)(scope, None, send)
    assert _noted() == {(8, "all_maps")}


@pytest.mark.asyncio
async def test_flush_keeps_records_when_redis_fails(monkeypatch):
    class Broken(Redis):
        async def hset(self, *args, **kwargs):
            raise RuntimeError("送れない")

    feature_usage.note(7, "trophy_table")
    monkeypatch.setattr(feature_usage, "get_redis", lambda: None)
    await feature_usage.flush()
    assert _noted() == {(7, "trophy_table")}
    monkeypatch.setattr(feature_usage, "get_redis", lambda: Broken())
    await feature_usage.flush()
    assert _noted() == {(7, "trophy_table")}

    redis = Redis()
    monkeypatch.setattr(feature_usage, "get_redis", lambda: redis)
    await feature_usage.flush()
    assert not feature_usage._buffer
    assert [list(fields) for fields in redis.hashes.values()] == [["7:trophy_table"]]


@pytest.mark.asyncio
async def test_cancelled_flush_is_sent_at_shutdown(monkeypatch):
    """送っている途中で終了が始まっても、終了時の最後の送信で残りが送られる。"""
    started = asyncio.Event()

    class Slow(Redis):
        async def hset(self, *args, **kwargs):
            started.set()
            await asyncio.sleep(60)

    feature_usage.note(7, "trophy_table")
    monkeypatch.setattr(feature_usage, "get_redis", lambda: Slow())
    task = asyncio.create_task(feature_usage.flush())
    await started.wait()
    feature_usage.note(7, "all_maps")  # 送っている間に足された分
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    redis = Redis()
    monkeypatch.setattr(feature_usage, "get_redis", lambda: redis)
    await feature_usage.flush()
    assert {f for fields in redis.hashes.values() for f in fields} == {"7:trophy_table", "7:all_maps"}


def test_buffer_has_a_limit(monkeypatch):
    monkeypatch.setattr(feature_usage, "MAX_BUFFER", 2)
    for uid in (1, 2, 3):
        feature_usage.note(uid, "trophy_table")
    assert len(feature_usage._buffer) == 2


@pytest.mark.asyncio(loop_scope="session")
async def test_write_usage_keeps_days_of_last_30(test_db_pool):
    async with test_db_pool.acquire() as conn:
        await conn.execute("DELETE FROM user_feature_usage")

        async def write(day):
            await feature_usage.write_usage(conn, day, [(1, "x")])
            row = await conn.fetchrow("SELECT last_date, days, xmin::text AS v FROM user_feature_usage WHERE user_id = 1")
            return row["last_date"], row["days"], row["v"]

        assert (await write(D(2026, 12, 1)))[:2] == (D(2026, 12, 1), 0b1)
        day, days, version = await write(D(2026, 12, 3))
        assert (day, days) == (D(2026, 12, 3), 0b101)
        assert await write(D(2026, 12, 3)) == (day, days, version)  # 同じ日の2回目は行を書き換えない
        assert (await write(D(2026, 12, 2)))[:2] == (D(2026, 12, 3), 0b111)  # 遅れて届いた前の日
        assert (await write(D(2026, 12, 31)))[:2] == (D(2026, 12, 31), 1 | 0b11 << 28)  # 12-01 は30日の外
        assert (await write(D(2026, 12, 1)))[:2] == (D(2026, 12, 31), 1 | 0b11 << 28)  # 30日より前は足さない
        assert (await write(D(2027, 3, 1)))[:2] == (D(2027, 3, 1), 1)
        await conn.execute("DELETE FROM user_feature_usage")


@pytest.mark.asyncio(loop_scope="session")
async def test_sync_to_db_and_cleanup(test_db_pool):
    now = datetime.datetime(2026, 12, 27, 0, 3, tzinfo=datetime.timezone.utc)
    redis = Redis()
    redis.hashes["user:features:20261226"] = {"1:all_maps": "1", "2:all_maps": "1"}
    redis.hashes["user:features:20261227"] = {"1:all_maps": "1", "壊れた行": "1", "x:all_maps": "1"}
    async with test_db_pool.acquire() as conn:
        await conn.execute("DELETE FROM user_feature_usage")
        assert await feature_usage.sync_to_db(conn, redis, now) == 3
        assert not redis.hashes and not any(redis.sets.values())  # 書き終えたら消える
        rows = await conn.fetch("SELECT user_id, last_date, days FROM user_feature_usage ORDER BY user_id")
        assert [tuple(r) for r in rows] == [(1, D(2026, 12, 27), 0b11), (2, D(2026, 12, 26), 0b1)]
        assert await feature_usage.sync_to_db(conn, redis, now) == 0

        await conn.execute("UPDATE user_feature_usage SET last_date = (now() AT TIME ZONE 'UTC')::date - 61 WHERE user_id = 1")
        await conn.execute("UPDATE user_feature_usage SET last_date = (now() AT TIME ZONE 'UTC')::date - 60 WHERE user_id = 2")
        assert await feature_usage.cleanup(conn) == 1
        await conn.execute("DELETE FROM user_feature_usage")


@pytest.mark.asyncio
async def test_failed_usage_sync_does_not_break_view_sync(monkeypatch):
    from app.background_tasks import tasks
    called = []

    async def views(db):
        called.append("views")

    async def broken(db, r):
        raise RuntimeError("書けない")

    monkeypatch.setattr(tasks, "sync_user_view_data_from_redis", views)
    monkeypatch.setattr(tasks, "get_redis", lambda: Redis())
    monkeypatch.setattr(feature_usage, "sync_to_db", broken)
    await tasks.sync_user_views_task(None)
    assert called == ["views"]
