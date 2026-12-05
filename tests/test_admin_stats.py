"""管理者向け統計の段階1（docs/plans/admin_stats_plan_2026-12-06.md 10章）のテスト。"""
import datetime
from types import SimpleNamespace

import pytest

from app.core import stats_middleware
from app.services import stats_collector, stats_jobs


class FakePipeline:
    def __init__(self, redis):
        self.redis = redis
        self.calls = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __getattr__(self, name):
        def queue(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            return self
        return queue

    async def execute(self, raise_on_error=True):
        out = []
        for name, args, kwargs in self.calls:
            try:
                out.append(await getattr(self.redis, name)(*args, **kwargs))
            except KeyError as e:
                if raise_on_error:
                    raise
                out.append(e)
        self.calls = []
        return out


class FakeRedis:
    """stats_collector と user_view_sync が使うコマンドだけ。値は本物と同じく bytes で返す。"""

    def __init__(self):
        self.hashes: dict[str, dict[str, str]] = {}
        self.sets: dict[str, set[str]] = {}
        self.strings: dict[str, str] = {}

    def pipeline(self, transaction=False):
        return FakePipeline(self)

    async def hincrbyfloat(self, key, field, amount):
        h = self.hashes.setdefault(key, {})
        h[field] = repr(float(h.get(field, 0)) + float(amount))
        return h[field]

    async def hincrby(self, key, field, amount):
        h = self.hashes.setdefault(key, {})
        h[field] = str(int(h.get(field, 0)) + int(amount))
        return int(h[field])

    async def hset(self, key, field, value):
        self.hashes.setdefault(key, {})[field] = str(value)
        return 1

    async def hsetnx(self, key, field, value):
        h = self.hashes.setdefault(key, {})
        if field in h:
            return 0
        h[field] = str(value)
        return 1

    async def hgetall(self, key):
        return {k.encode(): v.encode() for k, v in self.hashes.get(key, {}).items()}

    async def expire(self, key, seconds):
        return True

    async def exists(self, key):
        return int(key in self.hashes or key in self.sets or key in self.strings)

    async def rename(self, src, dst):
        if src not in self.hashes:
            raise KeyError("no such key")
        self.hashes[dst] = self.hashes.pop(src)
        return True

    async def sadd(self, key, *members):
        self.sets.setdefault(key, set()).update(members)
        return len(members)

    async def srem(self, key, *members):
        self.sets.get(key, set()).difference_update(members)
        return len(members)

    async def smembers(self, key):
        return {m.encode() for m in self.sets.get(key, set())}

    async def delete(self, *keys):
        for key in keys:
            self.hashes.pop(key, None)
            self.sets.pop(key, None)
            self.strings.pop(key, None)
        return len(keys)

    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self.strings:
            return None
        self.strings[key] = value
        return True


@pytest.fixture
def fake_redis(monkeypatch):
    redis = FakeRedis()
    monkeypatch.setattr(stats_collector, "get_redis", lambda: redis)
    stats_collector._reset_for_tests()
    yield redis
    stats_collector._reset_for_tests()


# ---------- 内訳の文字列 ----------
def test_dims_key_sorts_and_cleans():
    assert stats_collector.dims_key({"route": "a;b", "auth": "in", "x": None}) == "auth=in;route=a_b;x=(none)"
    assert stats_collector.dims_key({}) == ""
    assert stats_collector.parse_dims("auth=in;route=home") == {"auth": "in", "route": "home"}


def test_incr_caps_keys_per_hour(fake_redis, monkeypatch):
    monkeypatch.setattr(stats_collector, "MAX_KEYS_PER_HOUR", 2)
    stats_collector.incr("m", route="a")
    stats_collector.incr("m", route="b")
    stats_collector.incr("m", route="c")  # 上限を超えたので (other) にまとまる
    stats_collector.incr("m", 2, route="a")  # 既にある種類は上限に関係なく足せる
    values = {(metric, dims): v for (_, metric, dims), v in stats_collector._counters.items()}
    assert values == {("m", "route=a"): 3.0, ("m", "route=b"): 1.0, ("m", stats_collector.OTHER): 1.0}


async def test_key_cap_does_not_count_the_same_key_twice_after_flush(fake_redis, monkeypatch):
    # 送信のたびに同じ種類を数え直すと、1時間の途中で上限に達してしまう
    monkeypatch.setattr(stats_collector, "MAX_KEYS_PER_HOUR", 1)
    for _ in range(3):
        stats_collector.incr("m", route="a")
        await stats_collector.flush()
    label = next(iter(fake_redis.sets[stats_collector.HOURS_KEY]))
    assert fake_redis.hashes[stats_collector.COUNTER_KEY.format(label)] == {"m|route=a": "3.0"}


def test_record_api_call_labels(fake_redis):
    stats_collector.record_api_call("official", "players/%23ABC/battlelog", 200, 0.08)
    stats_collector.record_api_call("official", "players/%23ABC", 429, 0.02)
    stats_collector.record_api_call("meow", "player/ABC", None, 10.0, failure="timeout")
    keys = {(metric, dims) for (_, metric, dims) in stats_collector._counters}
    assert ("api.call", "endpoint=battlelog;provider=official;result=ok") in keys
    assert ("api.call", "endpoint=players;provider=official;result=429") in keys
    assert ("api.call", "endpoint=player;provider=meow;result=timeout") in keys
    assert ("api.latency", "bucket=100;provider=official") in keys
    assert ("api.latency", "bucket=inf;provider=meow") in keys


def test_record_currency_skips_zero(fake_redis):
    stats_collector.record_currency("in", "giveaway_prize", tokens=30, tickets=0, elixirs=2)
    values = {(metric, dims): v for (_, metric, dims), v in stats_collector._counters.items()}
    assert values == {("token.in", "reason=giveaway_prize"): 30.0, ("elixir.in", "reason=giveaway_prize"): 2.0}


# ---------- ミドルウェア ----------
async def _run_middleware(path, *, state, route_name, headers, status=200):
    async def app(scope, receive, send):
        scope.setdefault("state", {}).update(state)
        if route_name:
            scope["route"] = SimpleNamespace(name=route_name)
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def receive():
        return {"type": "http.request"}

    async def send(message):
        pass

    scope = {"type": "http", "path": path, "headers": headers}
    await stats_middleware.StatsMiddleware(app)(scope, receive, send)


async def test_middleware_counts_page(fake_redis):
    await _run_middleware(
        "/api/ja/player/profile/ABC",
        state={"platform": "ios", "current_user": object(), "app_client_version": "15.2"},
        route_name="get_profile_fragment",
        headers=[(b"user-agent", b"Mozilla/5.0 BrawlInsightsApp/15.2"), (b"cf-ipcountry", b"JP")],
    )
    keys = {(metric, dims) for (_, metric, dims) in stats_collector._counters}
    assert ("req.count", "auth=in;bot=0;lang=ja;platform=ios;route=get_profile_fragment") in keys
    assert ("req.country", "bot=0;country=JP") in keys
    assert ("req.app_version", "platform=ios;version=15.2") in keys
    assert not any(metric == "req.error" for metric, _ in keys)


async def test_middleware_counts_bot_and_404(fake_redis):
    await _run_middleware(
        "/en/unknown", state={}, route_name=None, headers=[(b"user-agent", b"Googlebot/2.1")], status=404,
    )
    keys = {(metric, dims) for (_, metric, dims) in stats_collector._counters}
    assert ("req.count", "auth=out;bot=1;lang=en;platform=web;route=(none)") in keys
    assert ("req.error", "route=(none);status=404") in keys
    assert ("req.country", "bot=1;country=XX") in keys


async def test_middleware_ignores_other_paths(fake_redis):
    await _run_middleware("/static/a.css", state={}, route_name=None, headers=[])
    await _run_middleware("/jabber", state={}, route_name=None, headers=[])
    assert stats_collector._counters == {}


# ---------- Redis → DB ----------
async def _clear_stats_tables(conn):
    await conn.execute("DELETE FROM stats_batches")
    await conn.execute("DELETE FROM stats_hourly")
    await conn.execute("DELETE FROM stats_daily")
    await conn.execute("DELETE FROM user_activity_daily")
    await conn.execute("DELETE FROM stats_annotations")


@pytest.mark.asyncio(loop_scope="session")  # テスト用DBのプール（セッションで共有）と同じループで動かす
async def test_flush_and_rollup_write_hourly_and_daily(fake_redis, test_db_pool):
    async with test_db_pool.acquire() as conn:
        await _clear_stats_tables(conn)
        stats_collector.incr("token.in", 5, reason="daily_login")
        stats_collector.gauge("redis.keys", 100)
        await stats_collector.flush()
        assert stats_collector._counters == {}
        later = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=2)

        # まだ終わっていない時間は移さない
        result = await stats_collector.rollup(conn)
        assert result["hours"] == 0

        result = await stats_collector.rollup(conn, now=later)
        assert result["hours"] == 1
        assert fake_redis.sets.get(stats_collector.HOURS_KEY) == set()
        assert fake_redis.sets.get(stats_collector.ROLLUP_PENDING_KEY) == set()
        assert not [k for k in fake_redis.hashes if k.startswith("stats:")]  # 書き終えたら Redis から消える

        # 同じ時間にもう一度届いた分は足され、ゲージは上書きされる
        stats_collector.incr("token.in", 3, reason="daily_login")
        stats_collector.gauge("redis.keys", 120)
        await stats_collector.flush()
        await stats_collector.rollup(conn, now=later)

        hourly = {r["metric"]: r["value"] for r in await conn.fetch("SELECT metric, value FROM stats_hourly")}
        assert hourly == {"token.in": 8.0, "redis.keys": 120.0}
        daily = await conn.fetch("SELECT date, metric, dims, value, source FROM stats_daily ORDER BY metric")
        assert [(r["metric"], r["dims"], r["value"], r["source"]) for r in daily] == [
            ("redis.keys", "", 120.0, "live"),
            ("token.in", "reason=daily_login", 8.0, "live"),
        ]
        await _clear_stats_tables(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_rollup_keeps_batch_when_db_fails_and_never_double_counts(fake_redis, test_db_pool):
    class BrokenDB:
        def transaction(self):
            raise RuntimeError("db down")

    stats_collector.incr("req.count", 1, route="home")
    await stats_collector.flush()
    later = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=2)
    with pytest.raises(RuntimeError):
        await stats_collector.rollup(BrokenDB(), now=later)
    # 取り分けたまま Redis に残っているので、次の回で続きから書ける
    assert len(fake_redis.sets[stats_collector.ROLLUP_PENDING_KEY]) == 1

    async with test_db_pool.acquire() as conn:
        await _clear_stats_tables(conn)
        # DB には書けたが、Redis から消す前に止まった場合: 次の回はまとまりの記録を見て足さずに消すだけ
        batch = (await stats_collector.pending_batches(fake_redis, stats_collector.ROLLUP_PENDING_KEY))[0]
        data = await stats_collector.read_batch(fake_redis, stats_collector.ROLLUP_PENDING_KEY, batch)
        hour = stats_collector.hour_from_label(next(iter(data)).rsplit(":", 1)[1])
        async with conn.transaction():
            assert await stats_collector.mark_batch(conn, batch, "rollup")
            await stats_collector.write_hour(conn, hour, stats_collector._decode(next(iter(data.values()))), {})
        result = await stats_collector.rollup(conn, now=later)
        assert result == {"hours": 0, "rows": 0, "skipped": 1, "deleted_hourly": 0}
        assert await conn.fetchval("SELECT value FROM stats_hourly WHERE metric = 'req.count'") == 1.0
        assert fake_redis.sets[stats_collector.ROLLUP_PENDING_KEY] == set()
        await _clear_stats_tables(conn)


async def test_flush_restores_when_redis_is_down(monkeypatch):
    stats_collector._reset_for_tests()
    monkeypatch.setattr(stats_collector, "get_redis", lambda: None)
    stats_collector.incr("m")
    await stats_collector.flush()
    assert sum(stats_collector._counters.values()) == 1.0
    stats_collector._reset_for_tests()


# ---------- 5分ごとの閲覧の同期（user_activity_daily） ----------
def _put_views(redis, *, pv, last_viewed, activity):
    redis.hashes["user:pv_counts"] = dict(pv)
    redis.hashes["user:last_viewed"] = dict(last_viewed)
    for day, fields in activity.items():
        redis.hashes[f"user:activity:{day}"] = dict(fields)


@pytest.fixture
def view_sync(fake_redis, monkeypatch):
    from app.background_tasks import tasks
    monkeypatch.setattr(tasks, "get_redis", lambda: fake_redis)

    class FixedDatetime(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.datetime(2026, 12, 5, 15, 5, tzinfo=datetime.timezone.utc).astimezone(tz)  # JST 12-06 0:05

    monkeypatch.setattr(tasks.datetime, "datetime", FixedDatetime)
    return tasks


async def _ensure_users(conn, ids):
    # users.main_account は players への外部キーなので、テスト用のプレイヤーを1人だけ作る
    await conn.execute(
        """INSERT INTO players (tag, name, icon_id, current_trophies, highest_trophies, season_trophies,
               average_highest_trophies, average_power, max_power_brawlers, gadgets, star_powers, gears,
               team_victories, solo_victories, duo_victories, unlocked_brawlers, max_tier_brawlers, previous_names, previous_clubs)
           VALUES ('#STATSTEST', 'stats test', 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, '{}'::jsonb, '{}'::jsonb)
           ON CONFLICT (tag) DO NOTHING"""
    )
    for uid in ids:
        await conn.execute(
            """INSERT INTO users (id, name, password, lang, main_account, secret_questions, registration_datetime, last_viewd_datetime)
               VALUES ($1::int, 'stats_test_' || $1::int::text, 'x', 'ja', '#STATSTEST', '[]'::jsonb, now(), now())
               ON CONFLICT (id) DO UPDATE SET pv_count = 0""",
            uid,
        )


@pytest.mark.asyncio(loop_scope="session")
async def test_user_view_sync_splits_days_and_platforms(fake_redis, view_sync, test_db_pool):
    async with test_db_pool.acquire() as conn:
        await _clear_stats_tables(conn)
        await _ensure_users(conn, [900001, 900002])
        # 900001: JST 12-05 23:59 に iOS、12-06 0:01 に Web（同期は 0:05）。900002: 12-06 に Web だけ
        _put_views(
            fake_redis,
            pv={"900001": "2", "900002": "1"},
            last_viewed={"900001": "2026-12-05 15:01:00Z", "900002": "2026-12-05 15:02:00Z"},
            activity={"20261205": {"900001:ios": "1"}, "20261206": {"900001:web": "1", "900002:web": "1"}},
        )
        await view_sync.sync_user_view_data_from_redis(conn)
        assert not [k for k in fake_redis.hashes if k.startswith("user:")]  # 書き終えたら消える

        rows = await conn.fetch("SELECT date, user_id, pv, platforms FROM user_activity_daily ORDER BY date, user_id")
        assert [(r["date"].isoformat(), r["user_id"], r["pv"], r["platforms"]) for r in rows] == [
            ("2026-12-05", 900001, 1, 2),  # 前日の iOS の分が残る
            ("2026-12-06", 900001, 1, 1),
            ("2026-12-06", 900002, 1, 1),
        ]
        assert await conn.fetchval("SELECT pv_count FROM users WHERE id = 900001") == 2
        await conn.execute("DELETE FROM users WHERE id IN (900001, 900002)")
        await _clear_stats_tables(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_user_view_sync_retry_does_not_double_count(fake_redis, view_sync, test_db_pool, monkeypatch):
    async with test_db_pool.acquire() as conn:
        await _clear_stats_tables(conn)
        monkeypatch.setattr(view_sync, "_VIEW_SYNC_CHUNK", 1)  # 1人ずつに分けて、2回目の UPDATE だけ失敗させる
        await _ensure_users(conn, [900001, 900002])
        _put_views(
            fake_redis,
            pv={"900001": "1", "900002": "1"},
            last_viewed={"900001": "2026-12-05 15:01:00Z", "900002": "2026-12-05 15:02:00Z"},
            activity={"20261206": {"900001:web": "1", "900002:web": "1"}},
        )

        class FlakyConn:
            """2回目の UPDATE users だけ失敗させる（ほかは本物の接続に渡す）。"""

            def __init__(self, conn):
                self.conn = conn
                self.updates = 0

            def __getattr__(self, name):
                return getattr(self.conn, name)

            async def execute(self, query, *args, **kwargs):
                if query.lstrip().startswith("UPDATE users AS u"):
                    self.updates += 1
                    if self.updates == 2:
                        raise RuntimeError("2回目の UPDATE だけ失敗")
                return await self.conn.execute(query, *args, **kwargs)

        with pytest.raises(RuntimeError):
            await view_sync.sync_user_view_data_from_redis(FlakyConn(conn))
        # 1回目の UPDATE も取り消され、まとまりは Redis に残っている
        assert await conn.fetchval("SELECT sum(pv_count) FROM users WHERE id IN (900001, 900002)") == 0
        assert len(fake_redis.sets["user:view_batches"]) == 1

        await view_sync.sync_user_view_data_from_redis(conn)
        assert await conn.fetchval("SELECT sum(pv_count) FROM users WHERE id IN (900001, 900002)") == 2
        assert await conn.fetchval("SELECT sum(pv) FROM user_activity_daily") == 2
        await conn.execute("DELETE FROM users WHERE id IN (900001, 900002)")
        await _clear_stats_tables(conn)


# ---------- 毎日の記録 ----------
@pytest.mark.asyncio(loop_scope="session")  # テスト用DBのプール（セッションで共有）と同じループで動かす
async def test_daily_snapshot_runs_without_errors(test_db_pool):
    async with test_db_pool.acquire() as conn:
        await _clear_stats_tables(conn)
        await conn.execute(
            "INSERT INTO user_activity_daily (date, user_id, pv, platforms) VALUES ($1, 901, 4, 2), ($1, 902, 1, 1)",
            datetime.date(2026, 12, 5),
        )
        result = await stats_jobs.stats_daily_snapshot_task(conn, day=datetime.date(2026, 12, 5))
        assert result["failed"] == []
        values = {
            (r["metric"], r["dims"]): r["value"]
            for r in await conn.fetch("SELECT metric, dims, value FROM stats_daily WHERE date = '2026-12-05'")
        }
        assert values[("users.dau", "")] == 2
        assert values[("users.dau", "platform=ios")] == 1
        assert values[("users.dau_pv", "")] == 5
        assert ("users.total", "") in values
        assert ("economy.balance", "currency=token") in values
        # バージョン履歴が注釈に写る（2回流しても増えない）
        n1 = await conn.fetchval("SELECT count(*) FROM stats_annotations WHERE kind = 'release'")
        await stats_jobs.sync_auto_annotations(conn)
        assert n1 > 0 and await conn.fetchval("SELECT count(*) FROM stats_annotations WHERE kind = 'release'") == n1
        await _clear_stats_tables(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_daily_snapshot_fails_when_a_part_fails(test_db_pool, monkeypatch):
    async def broken(*args, **kwargs):
        raise RuntimeError("DAU の集計だけ失敗")

    monkeypatch.setattr(stats_jobs, "_activity_rows", broken)
    async with test_db_pool.acquire() as conn:
        await _clear_stats_tables(conn)
        with pytest.raises(RuntimeError, match="activity"):
            await stats_jobs.stats_daily_snapshot_task(conn, day=datetime.date(2026, 12, 5))
        # ほかの記録は書けている（追い実行で上書きされる）
        assert await conn.fetchval("SELECT count(*) FROM stats_daily WHERE metric = 'users.total'") >= 1
        await _clear_stats_tables(conn)


# ---------- 実際のアプリを通したときに、いちばん外側のミドルウェアからルート名とプラットフォームが読めること ----------
@pytest.mark.asyncio(loop_scope="session")
async def test_middleware_sees_route_and_state_through_the_app(fake_redis, client):
    await client.get("/ja/terms", headers={"User-Agent": "Mozilla/5.0 (iPhone) BrawlInsightsApp/15.3"})
    keys = {(metric, dims) for (_, metric, dims) in stats_collector._counters}
    assert ("req.count", "auth=out;bot=0;lang=ja;platform=ios;route=terms") in keys
    assert ("req.app_version", "platform=ios;version=15.3") in keys
