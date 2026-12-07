"""画面内の通知（B-122 フェーズ2）: 掲示板・運営からの通知の文面、まとめる単位、見ている印とプッシュを止める判定。"""
import time

import pytest

from app.core import cache as cache_module
from app.services import live_notify
from app.services import push_rules as rules

BOARD_KINDS = [*rules.BOARD_SETTING_KEYS, rules.BOARD_WARNING]


class FakePipeline:
    def __init__(self, redis):
        self.redis = redis
        self.ops = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __getattr__(self, name):
        def queue(*args, **kwargs):
            self.ops.append((name, args, kwargs))
        return queue

    async def execute(self):
        results = [await getattr(self.redis, name)(*args, **kwargs) for name, args, kwargs in self.ops]
        self.ops = []
        return results


class FakeRedis:
    def __init__(self):
        self.data = {}
        self.subscribed = set()
        self.published = []

    def pipeline(self, transaction=False):
        return FakePipeline(self)

    async def set(self, key, value, ex=None):
        self.data[key] = value

    async def get(self, key):
        return self.data.get(key)

    async def zadd(self, key, mapping):
        self.data.setdefault(key, {}).update(mapping)

    async def zrem(self, key, member):
        self.data.get(key, {}).pop(member, None)

    async def zremrangebyscore(self, key, low, high):
        z = self.data.get(key, {})
        for member in [m for m, score in z.items() if score <= high]:
            z.pop(member)

    async def zcount(self, key, low, high):
        return sum(1 for score in self.data.get(key, {}).values() if score >= low)

    async def expire(self, key, seconds):
        return True

    async def pubsub_numsub(self, *channels):
        return [(c.encode(), 1 if c in self.subscribed else 0) for c in channels]

    async def publish(self, channel, data):
        self.published.append((channel, data))
        return 1


@pytest.fixture
def redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(cache_module, "redis_pool", fake)
    return fake


@pytest.mark.parametrize("kind", BOARD_KINDS)
def test_every_board_kind_has_toast_parts(kind):
    for lang in ("ja", "en"):
        head, _ = live_notify.board_parts(kind, lang, actor="ねむ", post_type="team", text="よろしく", amount=500,
                                          warning_on="message", emoji="👍")
        assert head, (kind, lang)


def test_board_parts_wording():
    assert live_notify.board_parts("message_reply", "ja", actor="かい", text="ナイス")[0] == "かいさんがリプライしました"
    assert live_notify.board_parts("own_post_message", "ja", actor="ねむ", post_type="team", text="今から入れます") == (
        "ねむさんがあなたのチーム募集にコメントしました", "今から入れます")
    assert live_notify.board_parts("participated_thread_message", "en", actor="Piyo", post_type="team")[0] == (
        "Piyo commented on a team post you joined")
    assert live_notify.board_parts("subscribed_thread_message", "ja", actor="ぴよ", post_type="general")[0] == (
        "ぴよさんが通知オンのスレッドにコメントしました")
    assert live_notify.board_parts("token_gift", "ja", actor="ゆず", amount=1500)[0] == "ゆずさんが1,500トークンを贈りました"
    assert live_notify.board_parts("message_reaction", "ja", actor="かい", text="ありがとう", emoji="👍")[1] == "👍 ありがとう"
    # 警告: 見出しは対象で出し分け、本文は決まった一言（警告文は出さない）
    assert live_notify.board_parts(rules.BOARD_WARNING, "ja", warning_on="post") == (
        "投稿に警告が届いています", "内容を確認してください。")
    assert live_notify.board_parts(rules.BOARD_WARNING, "en", warning_on=None)[0] == "You received a warning"
    # 本文は長ければ切る
    assert len(live_notify.board_parts("message_reply", "ja", actor="a", text="あ" * 300)[1]) == live_notify.BODY_MAX_CHARS


def test_grouped_head_has_count_slot():
    assert live_notify.grouped_head("participated_thread_message", "team", "ja") == "参加したチーム募集に新しいメッセージが{n}件"
    assert live_notify.grouped_head("own_post_message", "general", "en") == "{n} new messages in your general board post"
    # 知らない種類の投稿は「スレッド」
    assert live_notify.thread_label("participated_thread_message", "tournament_lobby", "ja") == "参加したスレッド"


def test_board_message_shapes():
    thread = live_notify.board_message("participated_thread_message", actor="ぴよ", face="/static/f.webp",
                                       post_type="team", post_id=10, message_id=20, text="あと1人")
    assert thread["group"] == "t10"
    assert thread["from"] == "ぴよ"
    assert thread["href"]["ja"] == "/ja/boards/chat/10?from=notifications&message_id=20"
    assert thread["href"]["en"].startswith("/en/")
    assert thread["face"] == "/static/f.webp" and thread["art"] == "ui/comment.png"
    reply = live_notify.board_message("message_reply", actor="かい", post_id=10, message_id=21)
    assert "group" not in reply  # リプライ・メンション・いいねなどは1件ずつ
    reaction = live_notify.board_message("message_reaction", actor="かい", face="/f", post_id=10, message_id=21)
    assert reaction["icon"] == "heart" and "art" not in reaction
    warning = live_notify.board_message(rules.BOARD_WARNING, post_id=10, message_id=22, warning_on="message")
    assert warning["icon"] == "warn" and warning["urgent"] and warning["danger"]
    assert "face" not in warning


def test_staff_messages():
    reply = live_notify.feedback_reply_message(5, "ありがとうございます")
    assert reply["src"] == "staff" and reply["plain"] and reply["face"] == live_notify.STAFF_FACE
    assert reply["href"]["en"] == "/en/account?feedback=5#feedback-history"
    result = live_notify.campaign_result_message("12月の掲示板企画", "December Board Giveaway")
    assert result["head"]["ja"] == "12月の掲示板企画の結果が発表されました"
    assert result["href"]["ja"] == "/ja/account#board-campaign"


def test_shown_in_app():
    assert rules.shown_in_app({"src": "board"})
    assert rules.shown_in_app({"src": "tn"})
    assert rules.shown_in_app({"src": "direct", "push": {"ja": {"kind": "feedback_reply"}}})
    # お知らせの試し送り・管理者通知は、画面内に出さないので止めない
    assert not rules.shown_in_app({"src": "direct", "push": {"ja": {"kind": "announcement"}}})
    assert not rules.shown_in_app({"src": "admin"})


@pytest.mark.asyncio
async def test_visible_marks(redis):
    await live_notify.set_visible(1, "a", True)
    await live_notify.set_visible(2, "b", True)
    assert await live_notify.visible_user_ids([1, 2, 3]) == {1, 2}
    # 見えなくなった接続は消える。ほかの接続（別のタブ）が見ていれば、見ているまま
    await live_notify.set_visible(1, "c", True)
    await live_notify.set_visible(1, "a", False)
    assert await live_notify.visible_user_ids([1]) == {1}
    await live_notify.set_visible(1, "c", False)
    assert await live_notify.visible_user_ids([1]) == set()
    # 期限の切れた印（止まった画面）は数えない。次に書くときに消える
    redis.data[live_notify.VISIBLE_KEY.format(2)]["b"] = time.time() - 1
    assert await live_notify.visible_user_ids([2]) == set()
    await live_notify.set_visible(2, "d", True)
    assert set(redis.data[live_notify.VISIBLE_KEY.format(2)]) == {"d"}


def test_notify_websocket_path_is_proxied():
    # 本番の Nginx が WebSocket として通すのは ^/(ja|en)/(boards|tournaments)/ws/ だけ
    import re
    from app.routers import notify
    paths = [r.path for r in notify.router.routes]
    assert paths == ["/{lang}/boards/ws/notify"]
    assert re.match(r"^/(ja|en)/(boards|tournaments)/ws/", paths[0].replace("{lang}", "ja"))


@pytest.mark.asyncio
async def test_board_active_flag(redis):
    assert not await live_notify.is_board_active(7)
    await live_notify.mark_board_active(7)
    assert await live_notify.is_board_active(7)
    await live_notify.mark_board_active(None)  # ゲストは何もしない


@pytest.mark.asyncio
async def test_publish_only_to_listeners(redis):
    redis.subscribed = {live_notify.channel(1)}
    await live_notify.publish([1, 2], live_notify.feedback_reply_message(5, "x"))
    assert [c for c, _ in redis.published] == [live_notify.channel(1)]
    # つないでいなければ、中身を作らずに終わる（DB に触れない）
    await live_notify.publish_board(None, recipient_user_id=2, notification_type="message_reply", actor_user_id=9)
    assert len(redis.published) == 1
