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


# ---------------------------------------------------------------- 達成・受け取り
@pytest.fixture
def on(monkeypatch):
    """公開後の状態にする。Redis は使わず、状態は毎回 DB から作る。"""
    monkeypatch.setattr(ms.settings, "MISSION_RENEWAL_ENABLED", True)

    async def nothing(*args, **kwargs):
        return None

    for name in ("get_cache", "set_cache", "delete_cache"):
        monkeypatch.setattr(ms, name, nothing)


async def _give(conn, *keys, day=None, uid=UID):
    """割り当てを決め打ちする。"""
    for key in keys:
        await conn.execute(
            "INSERT INTO user_daily_missions (date, user_id, slot, mission) VALUES ($1, $2, $3, $4)",
            day or ms.mission_day(), uid, catalog.MISSIONS[key].slot, key)


async def _setup(conn, *keys):
    await _clear(conn)
    await _ensure_users(conn, [UID, OTHER])
    await conn.execute("DELETE FROM main_account_reward_claims")
    await conn.execute("UPDATE users SET tokens = 0, token_limit = NULL WHERE id = ANY($1::int[])", [UID, OTHER])
    await _give(conn, *keys)
    from app.services.user_service import get_user
    return await get_user(conn, UID)


async def _now_post(conn, type_="general", host=OTHER):
    return await conn.fetchval("INSERT INTO posts (type, host_id, host_ip) VALUES ($1, $2, '127.0.0.1') RETURNING id", type_, host)


@pytest.mark.parametrize("text,expected", [
    ("なし", True), ("よろ", True), ("OK", True), ("12", True), ("ありがとう！", True),
    ("あ", False), ("h", False), (".", False), ("ああああ", False), ("www", False), ("ｗｗｗ", False), ("あー", False),
    ("😭", False), ("👍🏻👍🏻", False), ("！？", False), ("草", False), ("  あ  ", False), ("", False), (None, False),
])
def test_is_meaningful(text, expected):
    assert ms.is_meaningful(text) is expected


def test_empty_comment_is_allowed_only_for_recruitment():
    assert ms.is_meaningful("", allow_empty=True) and ms.is_meaningful(None, allow_empty=True)
    assert not ms.is_meaningful("あ", allow_empty=True)


@pytest.mark.asyncio(loop_scope="session")
async def test_nothing_happens_before_release(test_db_pool):
    async with test_db_pool.acquire() as conn:
        user_ = await _setup(conn, "trophy_table", "post_any")
        assert await ms.record(conn, user_, ("post_any",)) is None
        assert await ms.complete_from_page(conn, user_, "trophy_table") is None
        assert await ms.claim(conn, user_, ms.mission_day(), 1) == "expired"
        assert await conn.fetchval("SELECT count(*) FROM user_daily_missions WHERE done_at IS NOT NULL") == 0
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_view_then_claim(test_db_pool, on):
    async with test_db_pool.acquire() as conn:
        user_ = await _setup(conn, "trophy_table", "cost_calc")
        today = ms.mission_day()
        assert await ms.claim(conn, user_, today, 1) == "not_done"
        assert await ms.complete_from_page(conn, user_, "map_rotation") is None  # 今日のミッションではない
        assert await ms.complete_from_page(conn, user_, "trophy_table") == 1
        assert await ms.complete_from_page(conn, user_, "trophy_table") is None  # 2回目は知らせない
        assert await ms.complete_from_page(conn, user_, "cost_calc") == 2
        assert user_.tokens == 0  # 自動では付与しない
        assert await ms.claim(conn, user_, today, 1) == "success"
        assert await ms.claim(conn, user_, today, 1) == "claimed"
        assert (user_.tokens, (await ms.load_state(conn, user_)).claimable) == (catalog.REWARD, 1)
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_likes_count_distinct_posts_of_others(test_db_pool, on):
    async with test_db_pool.acquire() as conn:
        user_ = await _setup(conn, "trophy_table", "like_general")
        mission = catalog.MISSIONS["like_general"]

        async def like(post):
            await conn.execute("INSERT INTO post_votes (post_id, user_id, vote_type) VALUES ($1, $2, 1)", post, UID)
            return await ms.record(conn, user_, ("like_general", "like_theme"))

        posts = [await _now_post(conn) for _ in range(5)]
        for post in posts[:4]:
            assert await like(post) is None
        for _ in range(3):  # 同じ投稿の付け外し
            await conn.execute("DELETE FROM post_votes WHERE post_id = $1", posts[0])
            assert await like(posts[0]) is None
        assert await like(await _now_post(conn, host=UID)) is None  # 自分の投稿
        assert await like(await _now_post(conn, "theme", None)) is None  # 別の掲示板
        assert await ms.progress(conn, UID, mission, ms.mission_day()) == 4
        assert await like(posts[4]) == 1
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_reactions_count_distinct_messages(test_db_pool, on):
    async with test_db_pool.acquire() as conn:
        user_ = await _setup(conn, "trophy_table", "react_chat")
        thread, lobby = await _now_post(conn), await _now_post(conn, "tournament_lobby")

        async def message(thread_id, author):
            return await conn.fetchval("INSERT INTO messages (thread_id, user_id, user_ip, message) VALUES ($1, $2, '127.0.0.1', 'x') RETURNING id",
                                       thread_id, author)

        async def react(message_id, emoji="👍"):
            await conn.execute("INSERT INTO reactions (message_id, user_id, emoji) VALUES ($1, $2, $3)", message_id, UID, emoji)
            return await ms.record(conn, user_, ("react_chat",))

        first = await message(thread, OTHER)
        assert await react(first) is None and await react(first, "🎉") is None  # 同じメッセージに2種類
        assert await react(await message(thread, UID)) is None  # 自分のメッセージ
        assert await react(await message(thread, OTHER)) is None
        assert await react(await message(lobby, OTHER)) == 1  # 大会のチャットも数える
        await _clear(conn)


def test_chat_keys():
    assert ms.chat_keys("team") == ("chat_any",)
    assert ms.chat_keys("general") == ("chat_any", "chat_general")
    assert ms.chat_keys("theme") == ms.chat_keys("brawler_guide") == ("chat_any", "chat_theme")
    assert ms.chat_keys("tournament_lobby") == ()  # 大会のチャットは含めない


@pytest.mark.asyncio(loop_scope="session")
async def test_deleting_the_post_undoes_the_mission_until_claimed(test_db_pool, on):
    async with test_db_pool.acquire() as conn:
        user_ = await _setup(conn, "trophy_table", "post_any")
        today = ms.mission_day()
        post = await _now_post(conn, host=UID)
        assert await ms.record(conn, user_, ("post_any",), ref_id=post) == 1
        await ms.undo_deleted(conn, UID, message_id=post)  # 同じ番号の発言が消えても関係ない
        assert (await ms.load_state(conn, user_)).claimable == 1
        await ms.undo_deleted(conn, UID, post_id=post)
        assert (await ms.load_state(conn, user_)).claimable == 0

        again = await _now_post(conn, host=UID)
        assert await ms.record(conn, user_, ("post_any",), ref_id=again) == 1  # 別の投稿でもう一度達成できる
        await conn.execute("UPDATE posts SET is_deleted = TRUE WHERE id = $1", again)  # 運営の削除など
        assert await ms.claim(conn, user_, today, 2) == "not_done"

        third = await _now_post(conn, host=UID)
        assert await ms.record(conn, user_, ("post_any",), ref_id=third) == 1
        assert await ms.claim(conn, user_, today, 2) == "success"
        await ms.undo_deleted(conn, UID, post_id=third)  # 受け取った後は取り消さない
        assert (await ms.fetch_assigned(conn, UID, [today]))[1].claimed_at is not None
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_yesterdays_reward_can_be_claimed_until_the_end_of_today(test_db_pool, on):
    async with test_db_pool.acquire() as conn:
        user_ = await _setup(conn, "trophy_table", "cost_calc")
        today = ms.mission_day()
        for days in (1, 2):
            await _give(conn, "all_maps", day=today - datetime.timedelta(days=days))
        await conn.execute("UPDATE user_daily_missions SET done_at = now() WHERE mission IN ('all_maps', 'trophy_table')")
        await _give(conn, "box_simulator", day=today - datetime.timedelta(days=1))  # 昨日の未達成は出さない
        state = await ms.load_state(conn, user_)
        assert [(i.date, i.key, i.status) for i in state.items] == [
            (today, "trophy_table", ms.DONE), (today, "cost_calc", ms.TODO), (today - datetime.timedelta(days=1), "all_maps", ms.DONE)]
        assert state.claimable == 2 and [i.key for i in state.unfinished] == ["cost_calc"]
        assert await ms.claim(conn, user_, today - datetime.timedelta(days=2), 1) == "expired"
        assert await ms.claim(conn, user_, today - datetime.timedelta(days=1), 1) == "success"
        assert await ms.claim(conn, user_, today, 1) == "success"  # 昨日と今日の枠は別
        assert user_.tokens == 2 * catalog.REWARD
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_linked_account_and_token_limit(test_db_pool, on):
    async with test_db_pool.acquire() as conn:
        from app.services.user_service import get_user
        user_ = await _setup(conn, "trophy_table", "cost_calc")
        await _give(conn, "trophy_table", uid=OTHER)
        await conn.execute("UPDATE user_daily_missions SET done_at = now()")
        today = ms.mission_day()
        other = await get_user(conn, OTHER)  # 同じタグを登録している（_ensure_users）

        await conn.execute("UPDATE users SET token_limit = 5, tokens = 5 WHERE id = $1", UID)
        assert await ms.claim(conn, user_, today, 1) == "limit"
        assert (await ms.fetch_assigned(conn, UID, [today]))[0].claimed_at is None  # 期限までは残る
        assert await ms.claim(conn, other, today, 1) == "success"  # 上限で失敗した分は、枠を使っていない
        assert await ms.claim(conn, user_, today, 1) == "other_account"
        state = await ms.load_state(conn, user_)
        assert [i.status for i in state.items] == [ms.BLOCKED, ms.DONE] and state.claimable == 1
        await conn.execute("DELETE FROM main_account_reward_claims")
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_no_notice_when_another_account_claimed_after_the_state_was_cached(test_db_pool, on, monkeypatch):
    async with test_db_pool.acquire() as conn:
        user_ = await _setup(conn, "trophy_table", "cost_calc")
        stale = await ms.load_state(conn, user_)
        await conn.execute(
            "INSERT INTO main_account_reward_claims (main_account, reward_key, period, count, last_user_id) VALUES ($1, $2, $3, 1, $4)",
            user_.main_account, ms.REWARD_KEYS[1], ms.mission_day().isoformat(), OTHER)
        assert await ms._mark_done(conn, user_, stale.unfinished[0], None, None) is None
        assert await ms._mark_done(conn, user_, stale.unfinished[1], None, None) == 1
        await conn.execute("DELETE FROM main_account_reward_claims")
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_double_click_gives_the_reward_once(test_db_pool, on):
    from app.services.user_service import get_user
    async with test_db_pool.acquire() as conn:
        await _setup(conn, "trophy_table", "cost_calc")
        await conn.execute("UPDATE user_daily_missions SET done_at = now()")

    async def press():
        async with test_db_pool.acquire() as c:
            return await ms.claim(c, await get_user(c, UID), ms.mission_day(), 1)

    results = await asyncio.gather(*(press() for _ in range(4)))
    async with test_db_pool.acquire() as conn:
        assert sorted(results) == ["claimed"] * 3 + ["success"]
        assert await conn.fetchval("SELECT tokens FROM users WHERE id = $1", UID) == catalog.REWARD
        await conn.execute("DELETE FROM main_account_reward_claims")
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_image_mission_checks_the_job(test_db_pool, on):
    async with test_db_pool.acquire() as conn:
        user_ = await _setup(conn, "trophy_table", "image_max_winstreak")

        async def job(type_, status):
            return await conn.fetchval(
                """INSERT INTO image_generation_jobs (user_id, player_tag, platform, lang, image_type, orientation, status)
                   VALUES ($1, '#X', 'web', 'ja', $2, 'portrait', $3) RETURNING id""", UID, type_, status)

        key = "image_max_winstreak"
        assert await ms.complete_from_page(conn, user_, key) is None
        assert await ms.complete_from_page(conn, user_, key, await job("max_winstreak", "processing")) is None
        assert await ms.complete_from_page(conn, user_, key, await job("highest_trophies", "completed")) is None
        assert await ms.complete_from_page(conn, user_, key, await job("max_winstreak", "completed")) == 1
        await conn.execute("DELETE FROM image_generation_jobs WHERE user_id = $1", UID)
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_server_judged_missions_cannot_be_completed_from_the_page(test_db_pool, on):
    async with test_db_pool.acquire() as conn:
        user_ = await _setup(conn, "trophy_table", "post_any")
        assert await ms.complete_from_page(conn, user_, "post_any") is None
        assert await ms.complete_from_page(conn, user_, "no_such_mission") is None
        await _clear(conn)


def _state(*keys):
    return ms.State(TODAY, tuple(ms.Item(TODAY, catalog.MISSIONS[k].slot, k, ms.TODO) for k in keys))


@pytest.mark.parametrize("keys,route,query,extra,expected", [
    (("trophy_table", "cost_calc"), "trophy_table", b"", (), {"pages": [{"key": "trophy_table", "judge": "view"}], "server": False}),
    (("trophy_table", "cost_calc"), "cost_calc", b"", (), {"pages": [{"key": "cost_calc", "judge": "operate"}], "server": False}),
    (("trophy_table", "cost_calc"), "home", b"", (), None),
    (("trophy_table", "like_general"), "home", b"", (), {"pages": [], "server": True}),
    (("player_ranked_battles", "cost_calc"), "get_player_battles", b"", (),
     {"pages": [{"key": "player_ranked_battles", "judge": "view", "tab": "powerleague"}], "server": False}),
    (("player_battles", "cost_calc"), "get_player_battles", b"tab=trophy", (), {"pages": [{"key": "player_battles", "judge": "view"}], "server": False}),
    (("victories", "cost_calc"), "custom_ranking", b"type=duo_victories", (), {"pages": [{"key": "victories", "judge": "view"}], "server": False}),
    (("victories", "cost_calc"), "custom_ranking", b"type=play_time", (), None),
    (("theme_thread", "cost_calc"), "chat_thread", b"", ("theme_thread",), {"pages": [{"key": "theme_thread", "judge": "view"}], "server": False}),
    (("giveaway", "cost_calc"), "account_page", b"", (), {"pages": [{"key": "giveaway", "judge": "view", "tab": "codes"}], "server": False}),
    (("trophy_table", "image_max_winstreak"), "profile_image_tool", b"", (),
     {"pages": [{"key": "image_max_winstreak", "judge": "result"}], "server": False}),
    (("brawler_guide", "random_brawler"), "random_brawler", b"", (), {"pages": [{"key": "random_brawler", "judge": "result"}], "server": False}),
    (("brawler_guide", "random_brawler"), "brawler_guide_menu", b"", (), None),  # 図鑑のトップでは達成しない
])
def test_watch_config(keys, route, query, extra, expected):
    assert ms.watch_config(_state(*keys), route, query, extra) == expected


def test_watch_config_ignores_finished_missions():
    done = ms.State(TODAY, tuple(ms.Item(TODAY, i.slot, i.key, ms.DONE) for i in _state("trophy_table", "like_general").items))
    assert ms.watch_config(done, "trophy_table") is None and ms.watch_config(None, "trophy_table") is None


# ---------------------------------------------------------------- 画面に渡すもの
class _Request:
    """url_for だけの代わり。"""

    def url_for(self, name, **params):
        from app.main import app
        return SimpleNamespace(path=str(app.url_path_for(name, **params)))


@pytest.mark.asyncio(loop_scope="session")
async def test_view_rows(test_db_pool, on):
    from app.services import login_streak, mission_view
    async with test_db_pool.acquire() as conn:
        user_ = await _setup(conn, "player_ranked_battles", "like_general")
        await _give(conn, "image_max_winstreak", day=ms.mission_day() - datetime.timedelta(days=1))
        await conn.execute("UPDATE user_daily_missions SET done_at = now() WHERE mission = 'image_max_winstreak'")
        view = await mission_view.build(_Request(), conn, user_, "ja")
        assert view["streak"] is None  # まだ今日の来訪を数えていない
        first, second = view["today"]
        assert first["href"] == f"/ja/player/battles/{user_.main_account[1:]}?tab=powerleague"
        assert (second["href"], second["progress"], second["status"]) == ("/ja/boards/general", "0/5", "todo")
        assert [r["status"] for r in view["yesterday"]] == ["done"] and view["claimable"] == 1 and len(view["marks"]) == 1

        await login_streak.visit(conn, user_)
        streak = (await mission_view.build(_Request(), conn, user_, "en"))["streak"]
        assert (streak["days"], streak["reward"], streak["next_days"], streak["next_reward"], streak["left"]) == (1, 5, 7, 20, 6)
        assert (streak["line"]["first"], streak["line"]["last"], streak["line"]["bonus"]["100"]) == (1, 100, 100)
        await conn.execute("DELETE FROM user_login_streaks WHERE user_id = $1", UID)
        await conn.execute("DELETE FROM main_account_reward_claims")
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_every_mission_has_a_link(test_db_pool, on):
    from app.services import mission_view
    async with test_db_pool.acquire() as conn:
        user_ = await _setup(conn)
        hrefs = {m.key: await mission_view._href(_Request(), conn, user_, m, "en") for m in catalog.MISSIONS.values()}
        assert all(h.startswith("/en") or h == "#giveaway" for h in hrefs.values())
        assert hrefs["club_profile"] == "/en#club-search"  # 所属クラブがない
        assert hrefs["max_winstreak"] == "/en/stats/ranking/custom?type=max_winstreak"
        await _clear(conn)


def test_login_free_days_page_is_for_admins_only():
    from app.core import admin_permissions as ap
    for method, path in (("GET", ""), ("POST", "/add"), ("POST", "/delete")):
        assert ap.resolve_admin_route_permission(method, f"/ja/admin/login-free-days{path}") == "admin"


@pytest.mark.asyncio(loop_scope="session")
async def test_stats_are_counted_from_the_tables(test_db_pool, on):
    from app.services import stats_flow, stats_jobs, stats_registry
    async with test_db_pool.acquire() as conn:
        await _setup(conn, "trophy_table", "cost_calc")
        await _give(conn, "trophy_table", uid=OTHER)
        await conn.execute("UPDATE user_daily_missions SET done_at = now()")
        await conn.execute("UPDATE user_daily_missions SET claimed_at = now() WHERE user_id = $1", OTHER)
        await conn.execute("DELETE FROM stats_daily WHERE metric LIKE 'mission.%'")
        source = next(x for x in stats_flow.sources() if x.name == "missions")
        assert set(source.metrics) <= {m.key for m in stats_registry.METRICS.values()}
        await stats_flow.run_source(conn, source, ms.mission_day(), ms.mission_day(), source="live")
        rows = {(r["metric"], r["dims"]): r["value"] for r in await conn.fetch("SELECT metric, dims, value FROM stats_daily WHERE metric LIKE 'mission.%'")}
        assert rows[("mission.assigned", "")] == 3 and rows[("mission.claimed", "")] == 1 and rows[("mission.users", "")] == 2
        assert rows[("mission.done", "mission=trophy_table;slot=1")] == 2
        await conn.execute("DELETE FROM stats_daily WHERE metric LIKE 'mission.%'")

        await conn.execute("INSERT INTO user_login_streaks (user_id, days, best, last_date) VALUES ($1, 8, 8, $3), ($2, 120, 120, $3)", UID, OTHER, ms.mission_day())
        assert {(r[1]["days"], r[2]) for r in await stats_jobs._streak_rows(conn, ms.mission_day())} == {("7-13", 1), ("100+", 1)}
        await conn.execute("DELETE FROM user_login_streaks")
        await _clear(conn)
