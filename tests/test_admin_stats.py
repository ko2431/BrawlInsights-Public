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
        # 補完後の初日だけは遅延同期で再加算せず、別日と通常の累計は維持する。
        await conn.execute("INSERT INTO stats_daily(date,metric,dims,value,source) "
                           "VALUES('2026-12-06','backfill.cutover',repeat('a',128),1,'log')")
        _put_views(fake_redis, pv={"900001": "2"}, last_viewed={},
                   activity={"20261206": {"900001:web": "1"}, "20261205": {"900001:web": "1"}})
        await view_sync.sync_user_view_data_from_redis(conn)
        assert await conn.fetchval("SELECT pv_count FROM users WHERE id = 900001") == 4
        assert await conn.fetchval("SELECT pv FROM user_activity_daily WHERE date='2026-12-06' AND user_id=900001") == 1
        assert await conn.fetchval("SELECT pv FROM user_activity_daily WHERE date='2026-12-05' AND user_id=900001") == 2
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


# ---------- 段階2: ルートに届く前に止めたリクエスト・保存したバトル数（13.3） ----------
async def test_middleware_counts_blocked_reason(fake_redis):
    await _run_middleware(
        "/ja/player/ABC", state={"stats_block": "bot_page"}, route_name=None,
        headers=[(b"user-agent", b"Googlebot/2.1")], status=403,
    )
    keys = {(metric, dims) for (_, metric, dims) in stats_collector._counters}
    assert ("req.blocked", "bot=1;reason=bot_page") in keys
    assert ("req.error", "route=(none);status=403") in keys


async def test_insert_api_battle_counts_saved_battles(fake_redis, monkeypatch):
    from app.services import battle_log

    class Battle(SimpleNamespace):
        def __getattr__(self, name):
            return None

    class DB:
        def __init__(self, status):
            self.status = status

        async def execute(self, *args):
            return self.status

    async def no_mode(*args, **kwargs):
        return None

    monkeypatch.setattr(battle_log, "prepare_battle_mode_id", no_mode)
    battle = Battle(battle_mode="gemGrab", battle_type="soloRanked")
    assert await battle_log.insert_api_battle(DB("INSERT 0 1"), "#ABC", battle) is False
    assert await battle_log.insert_api_battle(DB("INSERT 0 0"), "#ABC", battle) is True  # 保存済みは数えない
    counts = {(metric, dims): v for (_, metric, dims), v in stats_collector._counters.items()}
    assert counts[("battles.saved", "mode=gemGrab;type=soloRanked")] == 1


# ---------- 段階2: その日に起きた件数（stats_flow。13.1） ----------
FLOW_DAY = datetime.date(2099, 1, 10)  # ほかのテストのデータ（今の日時）と混ざらない日


def _jst(day, hour, minute=0):
    return datetime.datetime.combine(day, datetime.time(hour, minute), tzinfo=stats_collector.JST)


@pytest.fixture
async def flow_rows(test_db_pool):
    """2099-01-10（JST）の投稿3件とメッセージ。A=900101 が投稿、B=900102 が返信。"""
    from app.services import stats_flow
    a, b = 900101, 900102
    async with test_db_pool.acquire() as conn:
        await _ensure_users(conn, [a, b])
        p1 = await conn.fetchval(
            "INSERT INTO posts (type, host_id, host_ip, created_at) VALUES ('team', $1, '127.0.0.1', $2) RETURNING id",
            a, _jst(FLOW_DAY, 10),
        )
        await conn.execute(
            "INSERT INTO posts (type, host_id, host_ip, created_at, is_deleted) VALUES ('team', $1, '127.0.0.1', $2, TRUE)",
            a, _jst(FLOW_DAY, 11),
        )
        p3 = await conn.fetchval(
            "INSERT INTO posts (type, host_anonymous_id, host_ip, created_at) VALUES ('friend', 'anon-1', '127.0.0.1', $1) RETURNING id",
            _jst(FLOW_DAY, 12),
        )
        for thread, user, moment in (
            (p1, a, _jst(FLOW_DAY, 10, 5)),            # 投稿者自身のメッセージは返信に数えない
            (p1, b, _jst(FLOW_DAY, 10, 30)),           # 30分後の返信
            (p3, b, _jst(FLOW_DAY, 14)),               # 120分後の返信
            (p3, b, _jst(FLOW_DAY, 12) + datetime.timedelta(hours=25)),  # 次の日のメッセージ
        ):
            await conn.execute(
                "INSERT INTO messages (thread_id, user_id, user_ip, created_at, message) VALUES ($1, $2, '127.0.0.1', $3, 'x')",
                thread, user, moment,
            )
        yield conn, stats_flow
        await conn.execute("DELETE FROM posts WHERE created_at >= '2099-01-01'")
        await conn.execute("DELETE FROM users WHERE id IN (900101, 900102)")
        await _clear_stats_tables(conn)


def _src(stats_flow, name):
    return next(s for s in stats_flow.sources() if s.name == name)


@pytest.mark.asyncio(loop_scope="session")
async def test_flow_counts_posts_replies_and_messages(flow_rows):
    conn, stats_flow = flow_rows
    posts = await stats_flow.collect(conn, _src(stats_flow, "posts"), FLOW_DAY, FLOW_DAY)
    v = posts[FLOW_DAY]
    assert v[("board.posts", "")] == 3
    assert v[("board.posts", "deleted=0;type=team")] == 1
    assert v[("board.posts", "deleted=1;type=team")] == 1
    assert v[("board.posters", "auth=in")] == 1 and v[("board.posters", "auth=out")] == 1
    assert v[("board.replied_24h", "")] == 2
    assert v[("board.replied_24h", "type=team")] == 1
    assert v[("board.first_reply_minutes", "q=p50;type=team")] == 30
    assert v[("board.first_reply_minutes", "q=p50;type=friend")] == 120

    messages = await stats_flow.collect(conn, _src(stats_flow, "messages"), FLOW_DAY, FLOW_DAY + datetime.timedelta(days=2))
    assert messages[FLOW_DAY][("board.messages", "")] == 3
    assert messages[FLOW_DAY][("board.messages", "deleted=0;kind=message;thread=team")] == 2
    assert messages[FLOW_DAY][("board.chatters", "")] == 2
    assert messages[FLOW_DAY + datetime.timedelta(days=1)][("board.messages", "")] == 1
    # 何も無い日も、件数・人数の内訳なしの行は 0 で書く（内訳ありの行は書かない）
    empty = messages[FLOW_DAY + datetime.timedelta(days=2)]
    assert empty == {("board.messages", ""): 0, ("board.chatters", ""): 0}


@pytest.mark.asyncio(loop_scope="session")
async def test_id_range_finds_the_day(flow_rows, monkeypatch):
    conn, stats_flow = flow_rows
    monkeypatch.setattr(stats_flow, "ID_RANGE_MARGIN", 0)
    ids = [r["id"] for r in await conn.fetch("SELECT id FROM messages WHERE created_at >= '2099-01-01' ORDER BY id")]
    lo, hi = await stats_flow.id_range(conn, "messages", "created_at", *stats_flow.jst_day_bounds(FLOW_DAY))
    assert (lo, hi) == (ids[0], ids[3])  # 次の日のメッセージの手前まで


@pytest.mark.asyncio(loop_scope="session")
async def test_flow_run_source_replaces_rows_and_skips_days_before_first(flow_rows):
    conn, stats_flow = flow_rows
    src = stats_flow.Source(
        "test_posts", "posts", "created_at", "SELECT '2099-01-10'::date",
        (stats_flow.Agg("board.posts", "count(*)", dims=(("type", "type"),)),),
    )
    # 消えるはずの古い行（今は無い内訳）と、ほかの指標の行
    await stats_collector.set_daily(conn, FLOW_DAY, [("board.posts", {"type": "club"}, 9), ("users.total", {}, 5)])
    written = await stats_flow.run_source(conn, src, FLOW_DAY - datetime.timedelta(days=1), FLOW_DAY + datetime.timedelta(days=1), source="db")
    rows = {
        (r["date"], r["metric"], r["dims"]): (r["value"], r["source"])
        for r in await conn.fetch("SELECT date, metric, dims, value, source FROM stats_daily WHERE date >= '2099-01-01'")
    }
    assert written == 4
    assert rows[(FLOW_DAY, "board.posts", "")] == (3, "db")
    assert rows[(FLOW_DAY, "board.posts", "type=team")] == (2, "db")
    assert (FLOW_DAY, "board.posts", "type=club") not in rows
    assert rows[(FLOW_DAY, "users.total", "")] == (5, "live")  # ほかの指標は消さない
    assert rows[(FLOW_DAY + datetime.timedelta(days=1), "board.posts", "")] == (0, "db")
    assert not any(date < FLOW_DAY for date, _, _ in rows)  # 最初の行の日より前は書かない


# ---------- B-127: 旧統計を介さない累計 ----------
async def test_daily_totals_replaces_legacy_task(monkeypatch):
    from app.background_tasks import scheduler, task_registry, task_runner
    from app.services import stats_totals

    task = task_registry.get_task("stats_daily_totals")
    assert task.kind == task_registry.TaskKind.DAILY_HEAVY and task.once_per_day and task.needs_db
    assert (task.cron_hour_utc, task.cron_minute_utc) == (19, 15)
    assert task_runner._get_handler(task.key) is stats_totals.stats_daily_totals_task
    isolated = scheduler.AsyncIOScheduler(timezone=datetime.timezone.utc)
    monkeypatch.setattr(scheduler, "scheduler", isolated)
    await scheduler.setup_scheduler()
    job = isolated.get_job(task.key)
    assert job.args == (task.key,)
    midnight = _jst(FLOW_DAY, 0)
    assert job.trigger.get_next_fire_time(None, midnight) == _jst(FLOW_DAY, 4, 15)
    for key in ("app_usage_stats", "usage_stats"):
        assert not any(key in job.args for job in isolated.get_jobs())
        assert task_registry.get_task(key) is None
        assert task_runner._get_handler(key) is None
        assert key in task_runner.LEGACY_TASK_NAME_JA


@pytest.mark.asyncio(loop_scope="session")
async def test_direct_daily_totals(flow_rows, monkeypatch):
    from app.services import stats_totals
    conn, stats_flow = flow_rows

    async def forbidden(*args, **kwargs):
        pytest.fail("日次タスクから旧統計をコピーしてはいけない")

    monkeypatch.setattr(stats_flow, "copy_usage_stats", forbidden)
    async with conn.transaction():
        await conn.execute("""
            CREATE TEMP TABLE players (level int, is_invalid bool) ON COMMIT DROP;
            INSERT INTO players VALUES (0,false),(10,false),(20,false),(30,false),(30,true),(10,true);
            CREATE TEMP TABLE player_logs ON COMMIT DROP AS SELECT generate_series(1,7);
            CREATE TEMP TABLE clubs (is_invalid bool) ON COMMIT DROP;
            INSERT INTO clubs VALUES (false),(false),(true);
            UPDATE users SET pv_count = 12, is_invalid = (id = 900102) WHERE id IN (900101, 900102);
            UPDATE messages SET is_deleted = true WHERE user_id = 900101 AND created_at >= '2099-01-01';
        """)
        pv = await conn.fetchval("SELECT sum(pv_count) FROM users WHERE NOT is_invalid")
        await stats_jobs.stats_daily_snapshot_task(conn, day=FLOW_DAY)
        assert not await conn.fetchval("SELECT 1 FROM stats_daily WHERE date=$1 AND metric='players.total'", FLOW_DAY)
        for _ in range(2):
            result = await stats_totals.stats_daily_totals_task(conn, day=FLOW_DAY)
            assert result == {"day": FLOW_DAY.isoformat(), "rows": 14, "estimated": []}
        values = {
            (r["metric"], r["dims"]): (r["value"], r["source"])
            for r in await conn.fetch("SELECT * FROM stats_daily WHERE date=$1", FLOW_DAY)
        }
        assert values["users.pv_total", ""] == (pv, "live")
        assert values["battles.total_estimate", ""] == values["db.table_rows", "table=battles"]
        assert values["battles.total_estimate", ""][1] == "estimate"
        assert values["players.total", ""] == (4, "live")
        assert values["players.viewed", ""] == (2, "live")
        assert values["players.auto_acquire", ""] == (2, "live")
        assert values["players.invalid", ""] == (2, "live")
        assert values["players.inactive", ""] == (1, "live")
        assert values["player_logs.total", ""] == (7, "live")
        assert values["clubs.total", ""] == (2, "live")
        assert values["board.posts_total", ""] == (2, "live")
        assert values["board.posts_total", "type=team"] == (1, "live")
        assert values["board.posts_total", "type=friend"] == (1, "live")
        assert values["board.posts_total", "type=general"] == (0, "live")
        assert values["board.messages_total", ""] == (3, "live")
        assert values["board.reactions_total", ""] == (0, "live")
        assert not await conn.fetchval("SELECT 1 FROM usage_stats WHERE date=$1", FLOW_DAY)


@pytest.mark.asyncio(loop_scope="session")
@pytest.mark.parametrize("timed_out", ["players", "player_logs"])
async def test_daily_totals_timeout_isolated_and_exact_wins(test_db_pool, monkeypatch, timed_out):
    from app.services import stats_totals

    async with test_db_pool.acquire() as conn:
        await _clear_stats_tables(conn)
        await _ensure_users(conn, [])
        # 最頻値を取得できるよう、各レベルを複数行ずつ用意する。
        await conn.execute("""
            INSERT INTO players (tag, name, icon_id, current_trophies, highest_trophies, season_trophies,
                average_highest_trophies, average_power, max_power_brawlers, gadgets, star_powers, gears,
                team_victories, solo_victories, duo_victories, unlocked_brawlers, max_tier_brawlers,
                previous_names, previous_clubs, level, is_invalid)
            SELECT '#STATSEST' || i, 'stats test', 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, '{}', '{}',
                   (i % 4) * 10, i % 5 = 0
            FROM generate_series(1, 40) i;
            ANALYZE players;
            ANALYZE player_logs;
        """)
        expected = await stats_totals._count(conn, "players")
        assert await stats_totals._estimate(conn, "players") == expected
        original = stats_totals._count

        async def timeout(db, table):
            if table == timed_out:
                async with db.transaction():
                    await db.execute("SET LOCAL statement_timeout = '10ms'")
                    await db.execute("SELECT pg_sleep(1)")
            return await original(db, table)

        async def sources():
            return {r["metric"]: r["source"] for r in await conn.fetch("SELECT * FROM stats_daily WHERE date=$1", FLOW_DAY)}

        monkeypatch.setattr(stats_totals, "_count", timeout)
        result = await stats_totals.stats_daily_totals_task(conn, day=FLOW_DAY)
        assert result["estimated"] == [timed_out]
        for metric, source in (await sources()).items():
            assert source == ("estimate" if metric.startswith(timed_out + ".") else "live")
        monkeypatch.setattr(stats_totals, "_count", original)
        await stats_totals.stats_daily_totals_task(conn, day=FLOW_DAY)
        monkeypatch.setattr(stats_totals, "_count", timeout)
        result = await stats_totals.stats_daily_totals_task(conn, day=FLOW_DAY)
        assert not result["estimated"]
        assert set((await sources()).values()) == {"live"}
        await conn.execute("DELETE FROM players WHERE tag LIKE '#STATSEST%'")
        await _clear_stats_tables(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_daily_totals_partial_failure_retries(test_db_pool, monkeypatch):
    from app.services import stats_totals

    checkpoint = {}

    async def save(**kwargs):
        checkpoint.update(kwargs)

    ctx = SimpleNamespace(should_stop=False, get_checkpoint=checkpoint.copy, save_checkpoint=save)
    async with test_db_pool.acquire() as conn:
        await _clear_stats_tables(conn)
        with monkeypatch.context() as patch:
            patch.setitem(stats_totals._COUNTS, "players", "SELECT 1/0")
            with pytest.raises(RuntimeError, match="players"):
                await stats_totals.stats_daily_totals_task(conn, ctx, day=FLOW_DAY)
            assert await conn.fetchval("SELECT count(*) FROM stats_daily WHERE date=$1", FLOW_DAY) == 9
        # 成功済みのログ数をもう一度数えようとしたら失敗する。
        with monkeypatch.context() as patch:
            patch.setitem(stats_totals._COUNTS, "player_logs", "SELECT 1/0")
            result = await stats_totals.stats_daily_totals_task(conn, ctx, day=FLOW_DAY)
            assert result["rows"] == 14
        assert await conn.fetchval("SELECT count(*) FROM stats_daily WHERE date=$1", FLOW_DAY) == 14
        # 翌日はチェックポイントを引き継がない。
        tomorrow = FLOW_DAY + datetime.timedelta(days=1)
        await stats_totals.stats_daily_totals_task(conn, ctx, day=tomorrow)
        assert await conn.fetchval("SELECT count(*) FROM stats_daily WHERE date=$1", tomorrow) == 14
        await _clear_stats_tables(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_snapshot_estimate_source_and_csv(test_db_pool):
    from app.services import stats_query

    async with test_db_pool.acquire() as conn:
        await _clear_stats_tables(conn)
        for i, source in enumerate(("live", "estimate", "live")):
            await stats_collector.set_daily(conn, QDAY + datetime.timedelta(days=i), [("players.total", {}, 100 + i)], source=source)
        d2, d3 = QDAY + datetime.timedelta(days=1), QDAY + datetime.timedelta(days=2)
        daily = await stats_query.series(conn, "players.total", QDAY, d3)
        assert [p[2] for p in daily["series"][0]["points"]] == ["live", "estimate", "live"]
        assert ',101.0,estimate' in stats_query.to_csv([daily])
        for grain in ("week", "month"):
            for end, expected in ((d2, [101, "estimate"]), (d3, [102, "live"])):
                data = await stats_query.series(conn, "players.total", QDAY, end, grain=grain)
                assert data["series"][0]["points"][0][1:] == expected
        await _clear_stats_tables(conn)


# ---------- 段階2: usage_stats の写し（13.2） ----------
@pytest.mark.asyncio(loop_scope="session")
async def test_copy_usage_stats_keeps_live_rows(test_db_pool):
    from app.services import stats_flow
    d1, d2 = datetime.date(2099, 2, 1), datetime.date(2099, 2, 2)
    async with test_db_pool.acquire() as conn:
        await _clear_stats_tables(conn)
        for day, users in ((d1, 100), (d2, 110)):
            await conn.execute(
                """INSERT INTO usage_stats (date, users, ja_users, en_users, invalid_users, delete_ads_users, total_user_pv_count,
                       players, viewed_players, acquire_automatically_players, invalid_players, inactive_players, player_logs,
                       battles, clubs, posts, messages, reactions)
                   VALUES ($1, $2, 90, 10, 3, 2, 1000, 5000, 4000, 3000, 7, 100, 9000, 123456, 50, 0, 0, 0)""",
                day, users,
            )
        # d2 は段階1の毎日の記録（live）がある
        await stats_collector.set_daily(conn, d2, [("users.total", {}, 111)])
        await stats_collector.set_daily(conn, d2, [("users.pv_total", {}, 1234)])
        await stats_collector.set_daily(conn, d2, [("player_logs.total", {}, 9999)], source="estimate")
        await stats_flow.copy_usage_stats(conn, d1, d2)
        rows = {
            (r["date"], r["metric"], r["dims"]): (r["value"], r["source"])
            for r in await conn.fetch("SELECT date, metric, dims, value, source FROM stats_daily")
        }
        assert rows[(d1, "users.total", "")] == (100, "db")
        assert rows[(d1, "users.total", "lang=ja")] == (90, "db")
        assert rows[(d2, "users.total", "")] == (111, "live")      # 毎日の記録が始まった後は写さない
        assert (d2, "users.total", "lang=ja") not in rows
        assert rows[(d2, "players.total", "")] == (5000, "db")      # 未記録のものは写す
        assert rows[(d2, "users.pv_total", "")] == (1234, "live")
        assert rows[(d2, "player_logs.total", "")] == (9999, "estimate")
        assert (d1, "board.posts_total", "") not in rows             # 0 は「記録なし」
        await conn.execute("DELETE FROM usage_stats WHERE date >= '2099-01-01'")
        await _clear_stats_tables(conn)


# ---------- 段階2: 計測の前の日の DAU は書かない・WAU は7日そろってから（AS15） ----------
@pytest.mark.asyncio(loop_scope="session")
async def test_activity_rows_wait_for_recorded_days(test_db_pool):
    first = datetime.date(2099, 3, 1)
    async with test_db_pool.acquire() as conn:
        await _clear_stats_tables(conn)
        # 計測の前の日に「0」が書かれていた
        await stats_collector.set_daily(conn, first - datetime.timedelta(days=1), [("users.dau", {}, 0), ("users.mau", {}, 0)])
        for i in range(7):
            await conn.execute(
                "INSERT INTO user_activity_daily (date, user_id, pv, platforms) VALUES ($1, $2, 1, 1)",
                first + datetime.timedelta(days=i), 950 + i,
            )
        assert await stats_jobs.write_activity(conn, first - datetime.timedelta(days=1)) == 0
        assert await conn.fetchval("SELECT count(*) FROM stats_daily WHERE date = $1", first - datetime.timedelta(days=1)) == 0

        await stats_jobs.write_activity(conn, first + datetime.timedelta(days=5))
        await stats_jobs.write_activity(conn, first + datetime.timedelta(days=6))
        rows = {(r["date"], r["metric"]): r["value"] for r in await conn.fetch("SELECT date, metric, value FROM stats_daily WHERE dims = ''")}
        day6, day7 = first + datetime.timedelta(days=5), first + datetime.timedelta(days=6)
        assert rows[(day6, "users.dau")] == 1 and (day6, "users.wau") not in rows
        assert rows[(day7, "users.wau")] == 7 and (day7, "users.mau") not in rows
        assert rows[(day7, "users.activity_days_recorded")] == 7
        await _clear_stats_tables(conn)


# ---------- 段階3a: 定義の一覧と時系列（14.2・14.3） ----------
def test_registry_categories_and_permissions():
    from app.core import admin_permissions as ap
    from app.services import stats_registry

    assert all(m.category in stats_registry.CATEGORIES for m in stats_registry.METRICS.values())
    assert all(m.kind in ("flow", "snapshot", "gauge", "stat", "distinct", "cumulative", "ratio") for m in stats_registry.METRICS.values())
    admin = SimpleNamespace(is_admin=True)
    sub = SimpleNamespace(is_admin=False, is_sub_admin=True, admin_permissions=["page.stats.usage"])
    assert stats_registry.visible_categories(admin) == frozenset(stats_registry.CATEGORIES)
    assert stats_registry.visible_categories(sub) == frozenset({"usage"})  # 親（page.stats.view）は自動で付く
    tabs = {t["key"] for t in stats_registry.catalog(frozenset({"usage"}))["tabs"]}
    assert tabs == {"overview", "users", "access", "features"}
    assert ap.resolve_admin_route_permission("GET", "/ja/admin/api/stats/series") == ap.PERM_STATS_VIEW
    assert ap.resolve_admin_route_permission("POST", "/ja/admin/api/stats/annotations") == ap.PERM_STATS_ANNOTATE


def test_latency_percentile_interpolates_within_bucket():
    from app.services import stats_query

    assert stats_query._percentile({"50": 50, "100": 50}, 0.5) == 50
    assert stats_query._percentile({"50": 50, "100": 50}, 0.75) == 75
    assert stats_query._percentile({}, 0.5) is None


QDAY = datetime.date(2099, 4, 6)  # 月曜日


@pytest.mark.asyncio(loop_scope="session")
async def test_series_groups_filters_and_weeks(test_db_pool):
    from app.services import stats_query

    d = lambda i: QDAY + datetime.timedelta(days=i)  # noqa: E731
    async with test_db_pool.acquire() as conn:
        await _clear_stats_tables(conn)
        for i in range(8):
            await stats_collector.set_daily(conn, d(i), [
                ("req.count", "auth=out;bot=0;lang=ja;platform=ios;route=home", 10),
                ("req.count", "auth=out;bot=0;lang=ja;platform=web;route=home", 5),
                ("req.count", "auth=out;bot=1;lang=ja;platform=web;route=(none)", 100),
                ("users.total", {}, 1000 + i),
                ("req.server", "bucket=50;server=Parent", 80), ("req.server", "bucket=100;server=Parent", 20),
                ("db.xact_commit_total", {}, 100 * i if i != 5 else 3),  # 5日目にリセット
            ])
        # 内訳と絞り込み（ボットを除いたプラットフォーム別）
        r = await stats_query.series(conn, "req.count", d(0), d(1), by="platform", where=(("bot", "0"),))
        assert {s["key"]: s["points"][0][1] for s in r["series"]} == {"ios": 10, "web": 5}
        assert r["first"] == d(0).isoformat()
        # 合計（内訳の行を足す）と、上位1つ＋その他
        r = await stats_query.series(conn, "req.count", d(0), d(0), by="platform", top=1)
        assert [(s["key"], s["points"][0][1]) for s in r["series"]] == [("web", 105), ("(other)", 10)]
        # 週: 件数は合計、スナップショットは最後の日
        r = await stats_query.series(conn, "req.count", d(0), d(7), grain="week")
        assert [p[1] for p in r["series"][0]["points"]] == [115 * 7, 115]
        r = await stats_query.series(conn, "users.total", d(0), d(7), grain="week")
        assert [p[1] for p in r["series"][0]["points"]] == [1006, 1007]
        # 応答時間の分位（幅の数から）
        r = await stats_query.series(conn, "calc.latency", d(0), d(0))
        assert {s["key"]: s["points"][0][1] for s in r["series"]} == {"p50": 31.25, "p95": 87.5}
        # 累計は前の日との差（リセットの日は出さない）
        r = await stats_query.series(conn, "db.xact_commit_total", d(0), d(7))
        assert [p[1] for p in r["series"][0]["points"]] == [None, 100, 100, 100, 100, None, 597, 100]
        with pytest.raises(stats_query.QueryError):
            await stats_query.series(conn, "req.count", d(0), d(1), by="unknown")
        await _clear_stats_tables(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_series_ratio_and_zero_fill(test_db_pool):
    from app.services import stats_query

    async with test_db_pool.acquire() as conn:
        await _clear_stats_tables(conn)
        await stats_collector.set_daily(conn, QDAY, [
            ("board.posts", {}, 10), ("board.posts", "deleted=0;type=team", 10), ("board.replied_24h", {}, 2),
            ("board.replied_24h", "type=team", 2), ("req.count", "auth=in;bot=0;lang=ja;platform=web;route=home", 3),
        ])
        await stats_collector.set_daily(conn, QDAY + datetime.timedelta(days=2), [("req.count", "auth=in;bot=0;lang=ja;platform=web;route=home", 4)])
        r = await stats_query.series(conn, "calc.reply_rate", QDAY, QDAY, by="type")
        assert r["series"][0]["key"] == "team" and r["series"][0]["points"][0][1] == 20
        # 毎時のカウンターは起きなかった日に行が無いので、記録の始まりから値のある最後の日までは 0 で埋める
        r = await stats_query.series(conn, "req.count", QDAY - datetime.timedelta(days=1), QDAY + datetime.timedelta(days=3))
        assert [(p[1], p[2]) for p in r["series"][0]["points"]] == [(None, None), (3, "live"), (0, "fill"), (4, "live"), (None, None)]
        await _clear_stats_tables(conn)


# ---------- 段階3c: 注釈の追加・編集・削除（手で足したものだけ） ----------
@pytest.mark.asyncio(loop_scope="session")
async def test_manual_annotations_can_be_saved_and_deleted(test_db_pool):
    from app.services import stats_query

    async with test_db_pool.acquire() as conn:
        await _clear_stats_tables(conn)
        saved = await stats_query.save_annotation(conn, {"kind": "game_update", "title": "新キャラ", "start": "2099-05-01T12:00"}, None)
        notes = await stats_query.annotations(conn, datetime.date(2099, 5, 1), datetime.date(2099, 5, 1))
        assert [(n["title"], n["source"], n["start"]) for n in notes] == [("新キャラ", "manual", "2099-05-01T12:00")]
        await stats_query.save_annotation(conn, {"id": saved["id"], "kind": "outage", "title": "障害", "start": "2099-05-01 13:00", "end": "2099-05-01 14:00"}, None)
        assert (await stats_query.annotations(conn, datetime.date(2099, 5, 1), datetime.date(2099, 5, 1)))[0]["kind"] == "outage"
        with pytest.raises(stats_query.QueryError):
            await stats_query.save_annotation(conn, {"kind": "outage", "title": "x", "start": "2099-05-02 10:00", "end": "2099-05-01 10:00"}, None)
        # 自動で記録した注釈は編集・削除できない
        await stats_jobs.add_annotation(conn, start_at=datetime.datetime(2099, 5, 3, tzinfo=datetime.timezone.utc), kind="release", title="Ver", ref="release:test")
        auto_id = await conn.fetchval("SELECT id FROM stats_annotations WHERE ref = 'release:test'")
        with pytest.raises(stats_query.QueryError):
            await stats_query.delete_annotation(conn, auto_id)
        await stats_query.delete_annotation(conn, saved["id"])
        assert await conn.fetchval("SELECT count(*) FROM stats_annotations WHERE source = 'manual'") == 0
        await _clear_stats_tables(conn)


def test_registry_tabs_match_categories():
    from app.services import stats_registry

    tab_cat = {key: cat for key, _, cat in stats_registry.TABS}
    for m in stats_registry.METRICS.values():
        assert tab_cat[m.tab] == m.category, f"{m.key}: tab={m.tab}({tab_cat[m.tab]}) != category={m.category}"


@pytest.mark.asyncio(loop_scope="session")
async def test_cumulative_first_day_diff_and_input_validation(test_db_pool):
    from app.services import stats_query

    d = lambda i: QDAY + datetime.timedelta(days=i)  # noqa: E731
    async with test_db_pool.acquire() as conn:
        await _clear_stats_tables(conn)
        for i in range(4):
            await stats_collector.set_daily(conn, d(i), [
                ("db.xact_commit_total", {}, 100 * (i + 1)),
                ("req.server", "bucket=50;server=Parent", 10),
            ])
        # d(0) に前日データがあるので、d(1)〜d(3) 指定時は初日 d(1) も欠損せず差分 100 が出る
        r = await stats_query.series(conn, "db.xact_commit_total", d(1), d(3))
        assert [p[1] for p in r["series"][0]["points"]] == [100, 100, 100]
        # 不正な分位指定は 500 ではなく QueryError
        for bad_q in ("abc", "p0", "p100", "p999"):
            with pytest.raises(stats_query.QueryError):
                await stats_query.series(conn, "calc.latency", d(0), d(1), where=(("q", bad_q),))
        # 不正な注釈IDは QueryError
        with pytest.raises(stats_query.QueryError):
            await stats_query.save_annotation(conn, {"id": "not-an-int", "kind": "outage", "title": "x", "start": "2099-05-01T12:00"}, None)
        await _clear_stats_tables(conn)


async def test_cached_series_batch_skips_db_on_full_cache_hit(monkeypatch):
    from app.services import stats_query

    sample = {"metric": "users.total", "series": []}
    store: dict[str, str] = {}

    class CacheRedis:
        async def get(self, key):
            return store.get(key)

        async def set(self, key, val, ex=None):
            store[key] = val

    monkeypatch.setattr(stats_query, "get_redis", lambda: CacheRedis())
    await stats_query.set_cached_series(sample, "users.total", QDAY, QDAY, grain="day", by=None, where=(), top=10)

    def fail_acquire():
        raise AssertionError("キャッシュヒット時はDB接続を取得してはいけない")

    monkeypatch.setattr(stats_query, "acquire_shared_db", fail_acquire)
    results = await stats_query.cached_series_batch(["users.total"], QDAY, QDAY, grain="day", by=None, where=(), top=10)
    assert results == [sample]


# [この部分は公開用リポジトリでは非公開にされています]


# [この部分は公開用リポジトリでは非公開にされています]


@pytest.mark.asyncio(loop_scope="session")
async def test_restored_access_series(test_db_pool):
    from app.services import stats_query
    start = datetime.date(2025, 7, 7)
    end = start + datetime.timedelta(days=2)
    async with test_db_pool.acquire() as db:
        await _clear_stats_tables(db)
        for d, n in ((start, 10), (end, 30)):
            await stats_collector.set_daily(db, d, [
                ("log.requests", "auth=unobserved;bot=0;lang=ja;platform=unobserved;route=home", n),
                ("log.server", "bucket=50;server=parent", n),
                ("log.status_count", "route=home", n),
                ("req.count", "route=home", 500),
            ], source="log")
        await stats_collector.set_daily(db, end, [("log.errors", "route=home;status=404", 2)], source="log")
        await stats_collector.set_daily(db, start + datetime.timedelta(days=1), [("log.requests", "route=home", 999)])

        async def read(metric, **kw):
            return (await stats_query.series(db, metric, start, end, **kw))["series"]
        result, = await read("log.requests", by="auth")
        assert result["label"] == "未観測"
        assert result["points"] == [["2025-07-07", 10, "log"], ["2025-07-08", None, None], ["2025-07-09", 30, "log"]]
        assert not await read("log.requests", where=(("platform", "ios"),))
        errors, = await read("log.errors")
        assert [x[1] for x in errors["points"]] == [0, None, 2]
        for metric, value in [("log.requests", 40), ("log.error_rate", 5), ("log.response_time", 25)]:
            item, = await read(metric, grain="week", **({"where": (("q", "p50"),)} if metric == "log.response_time" else {}))
            assert item["points"] == [["2025-07-07", value, "log"]]
            assert item["partial"] == ["2025-07-07"]
        switch = datetime.date(2025, 8, 4)
        await stats_collector.set_daily(db, switch, [
            ("log.requests", "platform=ios;route=home", 3),
            ("log.requests", "platform=unobserved;route=home", 7),
        ], source="log")
        total = await stats_query.series(db, "log.requests", switch, switch)
        assert "partial" not in total["series"][0]
        for kw in ({"by": "platform"}, {"where": (("platform", "ios"),)}):
            filtered = await stats_query.series(db, "log.requests", switch, switch, **kw)
            assert filtered["series"] and all(x["partial"] == ["2025-08-04"] for x in filtered["series"])
        outside = datetime.date(2026, 12, 6)
        await stats_collector.set_daily(db, outside, [("log.requests", "route=home", 999)], source="log")
        assert not (await stats_query.series(db, "log.requests", outside, outside))["series"]
        with pytest.raises(stats_query.QueryError):
            await read("log.requests", grain="hour")
        await _clear_stats_tables(db)


# [この部分は公開用リポジトリでは非公開にされています]
