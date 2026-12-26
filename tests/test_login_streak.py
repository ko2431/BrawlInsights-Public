"""連続ログイン（services/login_streak.py。docs/plans/mission_plan_2026-12-26.md 4章）のテスト。"""
import asyncio
import datetime

import pytest

from app.services import login_streak as ls
from test_admin_stats import _ensure_users

UID, OTHER = 900301, 900302
D = datetime.date
NOW = datetime.datetime.now(datetime.timezone.utc).replace(hour=3)
TODAY = NOW.date()


def ago(n):
    return TODAY - datetime.timedelta(days=n)


def at(offset):
    return NOW + datetime.timedelta(days=offset)


# ---------------------------------------------------------------- 額
def test_rewards():
    expected = {1: 5, 6: 5, 7: 20, 8: 5, 14: 30, 15: 5, 21: 5, 22: 40, 28: 5, 30: 50, 35: 5, 40: 50, 45: 5, 50: 50, 90: 50,
                100: 100, 110: 50, 200: 100, 365: 5, 1000: 100}
    assert {d: ls.reward_for(d) for d in expected} == expected
    assert [ls.next_milestone(d) for d in (1, 7, 14, 22, 30, 40, 99, 100)] == [7, 14, 22, 30, 40, 50, 100, 110]


def test_total_matches_the_plan():
    """毎日来たときの増える分（通常日の5との差）は、最初の100日で485、その後は100日ごとに500。"""
    extra = [ls.reward_for(d) - ls.DAILY_REWARD for d in range(1, 301)]
    assert (sum(extra[:100]), sum(extra[100:200]), sum(extra[200:300])) == (485, 500, 500)


# ---------------------------------------------------------------- 日数
def S(days, last, **kw):
    return ls.Streak(days, kw.pop("best", days), last, **kw)


def test_advance():
    none = frozenset()
    assert ls.advance(None, TODAY, none) == S(1, TODAY)
    assert ls.advance(S(6, ago(1)), TODAY, none) == S(7, TODAY)
    same = S(6, TODAY)
    assert ls.advance(same, TODAY, none) is same
    # 1〜3日休んだ7日以上の記録は復活できる
    for missed in (1, 2, 3):
        assert ls.advance(S(12, ago(missed + 1)), TODAY, none) == S(
            1, TODAY, best=12, lost_days=12, lost_last_date=ago(missed + 1), returned_on=TODAY)
    assert ls.advance(S(12, ago(5)), TODAY, none) == S(1, TODAY, best=12)  # 4日休んだ
    assert ls.advance(S(6, ago(2)), TODAY, none) == S(1, TODAY, best=6)  # 7日未満


def test_lost_record_is_kept_until_the_day_after_return():
    lost = dict(lost_days=12, lost_last_date=ago(4), returned_on=ago(1))
    kept = ls.advance(S(1, ago(1), best=12, **lost), TODAY, frozenset())
    assert (kept.days, kept.lost_days) == (2, 12)
    late = dict(lost, returned_on=ago(2))
    assert ls.advance(S(2, ago(1), best=12, **late), TODAY, frozenset()).lost_days is None


def test_free_days_do_not_break_the_streak():
    free = frozenset({ago(1), ago(2)})
    assert ls.advance(S(12, ago(3)), TODAY, free) == S(13, TODAY)  # 障害の日は日数に足さないが、途切れもしない
    row = ls.advance(S(12, ago(4)), TODAY, free)
    assert row.days == 1 and ls.restore_offer(row, TODAY, free).cost == 30  # 休んだのは1日だけ


def test_run_before():
    none = frozenset()
    assert ls.run_before([], TODAY, none) is None and ls.run_before([TODAY], TODAY, none) is None
    assert ls.run_before([ago(1), ago(2), ago(3), ago(5)], TODAY, none) == S(3, ago(1))
    assert ls.run_before([ago(1), ago(2), ago(4)], TODAY, frozenset({ago(3)})) == S(3, ago(1))
    assert ls.run_before([ago(3), ago(4)], TODAY, none) == S(2, ago(3))


def test_restore_offer():
    row = S(1, TODAY, best=12, lost_days=12, lost_last_date=ago(3), returned_on=TODAY)
    assert ls.restore_offer(row, TODAY, frozenset()) == ls.Restore(12, 13, 2, 60, TODAY + datetime.timedelta(days=1))
    second = S(2, TODAY, best=12, lost_days=12, lost_last_date=ago(4), returned_on=ago(1))
    assert ls.restore_offer(second, TODAY, frozenset()).days == 14
    expired = S(3, TODAY, best=12, lost_days=12, lost_last_date=ago(5), returned_on=ago(2))
    assert ls.restore_offer(expired, TODAY, frozenset()) is None
    assert ls.restore_offer(S(5, TODAY), TODAY, frozenset()) is None and ls.restore_offer(None, TODAY, frozenset()) is None


# ---------------------------------------------------------------- DB
async def _clear(conn):
    ids = [UID, OTHER]
    for table in ("user_login_streaks", "user_activity_daily"):
        await conn.execute(f"DELETE FROM {table} WHERE user_id = ANY($1::int[])", ids)
    await conn.execute("DELETE FROM main_account_reward_claims")
    await conn.execute("DELETE FROM login_free_days")
    await conn.execute("DELETE FROM users WHERE id = ANY($1::int[])", ids)
    ls.clear_free_days_cache()


async def _users(conn, tokens=0):
    from app.services.user_service import get_user
    await _clear(conn)
    await _ensure_users(conn, [UID, OTHER])
    await conn.execute("UPDATE users SET tokens = $1, token_limit = NULL WHERE id = ANY($2::int[])", tokens, [UID, OTHER])
    return await get_user(conn, UID), await get_user(conn, OTHER)


async def _set(conn, days, last, uid=UID, **kw):
    await conn.execute("INSERT INTO user_login_streaks (user_id, days, best, last_date) VALUES ($1, $2, $2, $3)", uid, days, last)


async def _tokens(conn, uid=UID):
    return await conn.fetchval("SELECT tokens FROM users WHERE id = $1", uid)


@pytest.mark.asyncio(loop_scope="session")
async def test_visits_over_a_week(test_db_pool):
    async with test_db_pool.acquire() as conn:
        user, _ = await _users(conn)
        bonuses = []
        for day in range(7):
            streak, bonus = await ls.visit(conn, user, at(day))
            again, bonus_again = await ls.visit(conn, user, at(day) + datetime.timedelta(hours=5))
            assert again == streak and not bonus_again  # 同じ日の2回目は何も起きない
            bonuses.append(bonus)
        assert (streak.days, streak.best, streak.reward, streak.reward_status) == (7, 7, 20, "success")
        assert bonuses == [False] * 6 + [True]
        assert await _tokens(conn) == 6 * 5 + 20
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_history_is_taken_over_on_the_first_visit(test_db_pool):
    async with test_db_pool.acquire() as conn:
        user, other = await _users(conn)
        await conn.execute(
            "INSERT INTO user_activity_daily (date, user_id, pv) SELECT $1::date - d, $2, 1 FROM generate_series(0, 98) d WHERE d <> 40",
            TODAY, UID)
        await conn.execute("INSERT INTO user_activity_daily (date, user_id, pv) SELECT $1::date - d, $2, 1 FROM generate_series(3, 20) d", TODAY, OTHER)
        streak, bonus = await ls.visit(conn, user, NOW)
        assert (streak.days, bonus) == (40, True)  # 40日前が抜けているので、今日で40日目
        streak, _ = await ls.visit(conn, other, NOW)
        assert (streak.days, streak.best, streak.lost_days) == (1, 18, 18)  # 引き継いだ時点で途切れていても復活できる
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_outage_days_are_read_from_the_table(test_db_pool):
    async with test_db_pool.acquire() as conn:
        user, _ = await _users(conn)
        await conn.execute("INSERT INTO login_free_days (date, note) VALUES ($1, '障害')", ago(1))
        await _set(conn, 9, ago(2))
        assert (await ls.visit(conn, user, NOW))[0].days == 10
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_linked_account_and_limit_still_count_the_day(test_db_pool):
    async with test_db_pool.acquire() as conn:
        user, other = await _users(conn)  # 2人は同じタグを登録している
        await _set(conn, 6, ago(1))
        await ls.visit(conn, other, NOW)
        streak, bonus = await ls.visit(conn, user, NOW)
        assert (streak.days, streak.reward, streak.reward_status, bonus) == (7, 0, "other_account", False)
        assert await _tokens(conn) == 0
        await conn.execute("UPDATE users SET token_limit = 0 WHERE id = $1", UID)
        streak, bonus = await ls.visit(conn, user, at(1))
        assert (streak.days, streak.reward_status, bonus) == (8, "limit", False)
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_switching_day_does_not_pay_twice(test_db_pool):
    """旧方式の5トークンを受け取った後で切り替わった日。日数は数え、二重には付与しない。"""
    from app.services import main_account_reward_service as rewards
    async with test_db_pool.acquire() as conn:
        user, _ = await _users(conn, tokens=5)
        await conn.execute(
            "INSERT INTO main_account_reward_claims (main_account, reward_key, period, count, last_user_id) VALUES ($1, $2, $3, 1, $4)",
            user.main_account, rewards.REWARD_DAILY_LOGIN, TODAY.isoformat(), UID)
        streak, _ = await ls.visit(conn, user, NOW)
        assert (streak.days, streak.reward, streak.reward_status) == (1, 5, "success") and await _tokens(conn) == 5
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_simultaneous_first_pages(test_db_pool):
    from app.services.user_service import get_user
    async with test_db_pool.acquire() as conn:
        await _users(conn)
        await conn.execute("INSERT INTO user_activity_daily (date, user_id, pv) SELECT $1::date - d, $2, 1 FROM generate_series(1, 6) d", TODAY, UID)

    async def open_page():
        async with test_db_pool.acquire() as c:
            return await ls.visit(c, await get_user(c, UID), NOW)

    results = await asyncio.gather(*(open_page() for _ in range(5)))
    async with test_db_pool.acquire() as conn:
        assert {s.days for s, _ in results} == {7} and sum(bonus for _, bonus in results) == 1
        row = await ls.fetch(conn, UID)
        assert (row.reward, row.reward_status, await _tokens(conn)) == (20, "success", 20)
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_restore_on_the_day_of_return(test_db_pool):
    async with test_db_pool.acquire() as conn:
        user, _ = await _users(conn, tokens=100)
        await _set(conn, 12, ago(3))
        await ls.visit(conn, user, NOW)  # +5
        result, offer = await ls.restore(conn, user, NOW)
        assert (result, offer.days, offer.cost) == ("success", 13, 60)
        row = await ls.fetch(conn, UID)
        assert (row.days, row.best, row.lost_days, row.reward) == (13, 13, None, 5)
        assert await _tokens(conn) == user.tokens == 100 + 5 - 60
        assert await ls.restore(conn, user, NOW) == ("none", None)  # 2回はできない
        assert (await ls.visit(conn, user, at(1)))[0].reward == 30  # 次の日は14日目
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_restore_pays_the_difference_of_milestones(test_db_pool):
    async with test_db_pool.acquire() as conn:
        user, _ = await _users(conn, tokens=100)
        await _set(conn, 13, ago(2))
        await ls.visit(conn, user, NOW)  # 復活すると、今日が14日目
        await ls.restore(conn, user, NOW)
        assert await _tokens(conn) == 100 + 30 - 30 and (await ls.fetch(conn, UID)).reward == 30

        # 戻った日が節目で、次の日に復活した
        user, _ = await _users(conn, tokens=100)
        await _set(conn, 13, ago(3))
        await ls.visit(conn, user, at(-1))
        await ls.visit(conn, user, NOW)
        result, offer = await ls.restore(conn, user, NOW)
        assert (result, offer.days) == ("success", 15)
        assert await _tokens(conn) == 100 + 30 + 5 - 30 and (await ls.fetch(conn, UID)).reward == 5
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_restore_fails_without_side_effects(test_db_pool):
    async with test_db_pool.acquire() as conn:
        user, _ = await _users(conn, tokens=10)
        await _set(conn, 12, ago(2))
        await ls.visit(conn, user, NOW)
        before = await ls.fetch(conn, UID)
        result, offer = await ls.restore(conn, user, NOW)
        assert (result, offer.cost) == ("not_enough_tokens", 30)
        assert await ls.fetch(conn, UID) == before and await _tokens(conn) == 15
        await conn.execute("UPDATE users SET tokens = 500 WHERE id = $1", UID)
        assert (await ls.restore(conn, user, at(1)))[0] == "none"  # 今日まだ数えていない
        await ls.visit(conn, user, at(1))
        await ls.visit(conn, user, at(2))
        assert (await ls.restore(conn, user, at(2)))[0] == "none"  # 期限切れ
        await _clear(conn)


@pytest.mark.asyncio(loop_scope="session")
async def test_double_click_restores_once(test_db_pool):
    from app.services.user_service import get_user
    async with test_db_pool.acquire() as conn:
        user, _ = await _users(conn, tokens=500)
        await _set(conn, 12, ago(2))
        await ls.visit(conn, user, NOW)

    async def press():
        async with test_db_pool.acquire() as c:
            return (await ls.restore(c, await get_user(c, UID), NOW))[0]

    results = await asyncio.gather(*(press() for _ in range(4)))
    async with test_db_pool.acquire() as conn:
        assert sorted(results) == ["none"] * 3 + ["success"] and await _tokens(conn) == 500 + 5 - 30
        await _clear(conn)
