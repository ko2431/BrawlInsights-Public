"""管理者向け統計の指標の定義（docs/plans/admin_stats_plan_2026-12-06.md 14.2）。

画面・API・AI 向けの要約は、すべてここから作る。stats_daily の指標を足したら、ここにも足すこと。

- kind: 期間（週・月）にまとめるときの出し方を決める。
    flow（その日に起きた数。合計）/ snapshot（その時点の状態。期間の最後の日）/ gauge（1時間ごとの状態。平均）/
    stat（中央値など。平均＝目安）/ distinct（重複を除いた人数。日ごとの平均）/ cumulative（統計のリセットからの累計。前の日との差を合計）/
    ratio（計算で出す割合。分子・分母をそれぞれまとめてから割る）
- total: 内訳を選ばないときの値の出し方。row（内訳なしの行がある）/ sum（内訳の行を足す）/ none（足せない。最初の内訳ごとに出す）
- category: 閲覧の区分（6.8）。usage・community・economy・revenue・system
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

CATEGORIES: dict[str, str] = {
    "usage": "利用",
    "community": "掲示板・企画",
    "economy": "トークン経済",
    "revenue": "売上",
    "system": "運用・システム",
}

TABS: tuple[tuple[str, str, str], ...] = (
    # (キー, 名前, 区分。overview は区分なし＝見られる区分のものだけ出す)
    ("overview", "概要", ""),
    ("users", "ユーザー", "usage"),
    ("access", "アクセス", "usage"),
    ("features", "機能", "usage"),
    ("board", "掲示板", "community"),
    ("campaigns", "企画・大会", "community"),
    ("economy", "経済", "economy"),
    ("revenue", "売上", "revenue"),
    ("collection", "データ収集", "system"),
    ("system", "システム", "system"),
)

DIM_LABELS: dict[str, str] = {
    "platform": "プラットフォーム", "lang": "言語", "auth": "ログイン", "bot": "ボット", "route": "ページ",
    "status": "状態", "type": "種類", "deleted": "削除", "kind": "種類", "thread": "スレッドの種類",
    "reason": "理由", "currency": "通貨", "server": "サーバー", "bucket": "応答時間の幅", "country": "国・地域",
    "version": "バージョン", "group": "グループ", "provider": "提供元", "endpoint": "API", "result": "結果",
    "mode": "モード", "method": "方法", "via": "経路", "pay": "支払い", "state": "開始・延長", "q": "分位",
    "n": "数", "key": "項目", "table": "表", "task": "タスク", "category": "カテゴリー", "target": "対象",
    "action": "操作", "product": "商品", "source": "経路", "format": "形式", "official": "主催", "vote": "評価",
    "ticket": "チケット", "opt": "検索の指定",
}

VALUE_LABELS: dict[str, dict[str, str]] = {
    "platform": {"web": "Web", "ios": "iOS", "android": "Android", "app": "アプリ（OS 不明）"},
    "lang": {"ja": "日本語", "en": "英語"},
    "auth": {"in": "ログイン", "out": "未ログイン"},
    "bot": {"0": "人", "1": "ボット"},
    "deleted": {"0": "残っている", "1": "削除済み"},
    "ticket": {"0": "チケットなし", "1": "チケットを使用"},
    "official": {"0": "一般", "1": "Brawl Insights 主催"},
    "q": {"p50": "中央値", "p95": "95パーセンタイル"},
    "currency": {"token": "トークン", "ticket": "広告スキップチケット", "elixir": "エリクサー"},
    "pay": {"token": "トークン", "elixir": "エリクサー", "ad": "広告"},
    "state": {"start": "止まっていたのを開始", "extend": "延長"},
    "server": {"Parent": "親", "Child-1": "子"},
    "group": {"auto": "自動追跡", "active": "アクティブ", "inactive": "非アクティブ"},
    "provider": {"official": "公式 API", "meow": "MeowAPI", "bsinfo": "BSInfo"},
    "result": {"ok": "成功", "error": "エラー", "timeout": "タイムアウト", "gone": "無効な端末"},
    "status": {"success": "成功", "failed": "失敗", "interrupted": "中断"},
    "target": {"post": "投稿", "message": "メッセージ", "tournament": "大会"},
}

# 種類（type）は指標ごとに意味が違うので、指標の側で名前を持つ
POST_TYPES = {
    "team": "チーム募集", "friend": "フレンド募集", "club": "クラブ募集", "general": "雑談", "theme": "テーマ",
    "tournament_lobby": "大会のロビー", "tournament_match": "大会の試合", "tournament_notice": "大会のお知らせ",
    "tournament_team": "大会のチーム",
}
SETTING_KEYS = {
    "notification_badge": "通知のバッジ", "notification_message_mention": "通知: メンション", "notification_message_reaction": "通知: リアクション",
    "notification_message_reply": "通知: 返信", "notification_own_post_message": "通知: 自分の投稿へのメッセージ",
    "notification_participated_thread_message": "通知: 参加したスレッド", "notification_post_like": "通知: いいね",
    "notification_token_gift": "通知: トークンのギフト", "push_announcement": "プッシュ: お知らせ", "push_feedback": "プッシュ: フィードバック",
    "push_message_mention": "プッシュ: メンション", "push_message_reaction": "プッシュ: リアクション", "push_message_reply": "プッシュ: 返信",
    "push_own_post_message": "プッシュ: 自分の投稿へのメッセージ", "push_participated_thread_message": "プッシュ: 参加したスレッド",
    "push_post_like": "プッシュ: いいね", "push_subscribed_thread_message": "プッシュ: 通知をオンにしたスレッド",
    "push_token_gift": "プッシュ: トークンのギフト", "push_tournament_chat": "プッシュ: 大会のチャット",
    "push_tournament_notice": "プッシュ: 大会のお知らせ", "push_tournament_progress": "プッシュ: 大会の進行",
}
TUTORIAL_KEYS = {
    "view_main_profile": "本垢のプロフィールを見る", "bookmark_player": "プレイヤーをブックマーク", "join_tournament": "大会に参加",
    "use_pick_tool": "ピック提案ツールを使う", "generate_profile_image": "プロフィール画像を生成", "view_brawler_guide": "キャラクター図鑑を見る",
    "spend_tokens": "トークンを使う", "view_boards": "掲示板を見る", "board_team": "チーム募集", "board_friend": "フレンド募集",
    "board_club": "クラブ募集", "board_general": "雑談", "board_theme": "テーマ",
}
REWARD_KEYS = {
    "daily_login": "デイリーログイン", "basic_mission": "ベーシックミッション", "advance_mission": "アドバンスミッション",
    "ad_token": "リワード広告（トークン）", "ad_ticket": "リワード広告（チケット）", "minigame_ad": "リワード広告（ミニゲーム）",
    "app_login:ios": "アプリのログイン（iOS）", "app_login:android": "アプリのログイン（Android）", "giftcode": "ギフトコード",
    **{f"tutorial:{k}": f"チュートリアル: {v}" for k, v in {
        "view_main_profile": "本垢のプロフィール", "bookmark_player": "ブックマーク", "join_tournament": "大会に参加",
        "use_pick_tool": "ピック提案ツール", "generate_profile_image": "プロフィール画像", "view_brawler_guide": "キャラクター図鑑",
        "spend_tokens": "トークンを使う", "view_boards": "掲示板を見る"}.items()},
}
IMAGE_TYPES = {
    "standard_profile": "プロフィール", "power_progress": "パワーの進捗", "equipment_skins": "装備・スキン", "highest_trophies": "最高トロフィー",
    "current_trophies": "現在のトロフィー", "max_winstreak": "最大連勝", "current_winstreak": "現在の連勝", "legacy_mastery": "マスタリー（旧）",
}
REPORT_CATEGORIES = {
    "unpleasant_content": "不快な内容", "tos_violation": "規約違反", "spam": "スパム", "hateful_content": "差別的な内容",
    "tournament_host_absent": "大会: 主催者の不在", "tournament_fraud": "大会: 不正", "tournament_guideline": "大会: ガイドライン違反",
}
BATTLE_TYPES = {"ranked": "通常（トロフィー）", "soloRanked": "ガチバトル", "friendly": "フレンドバトル",
                "tournament": "大会", "challenge": "チャレンジ"}
TOKEN_REASONS = {
    "daily_login": "デイリーログイン", "tutorial_mission": "チュートリアルミッション", "basic_mission": "ベーシックミッション",
    "advance_mission": "アドバンスミッション", "app_login_mission": "アプリのログインミッション", "ad_reward": "リワード広告",
    "giveaway_prize": "事前応募型の賞品", "giveaway_entry": "事前応募型の応募", "minigame_prize": "ミニゲームの景品",
    "minigame_bonus": "ミニゲームのボーナス", "minigame_play": "ミニゲームのプレイ", "board_campaign_prize": "掲示板企画の賞品",
    "gift": "ギフト", "giftcode": "ギフトコード", "elixir_sale": "エリクサーの売却", "ticket_sale": "チケットの売却",
    "sell": "売却", "tournament_prize": "大会の賞品", "tournament_refund": "大会の返金", "tournament_deposit": "大会の預け入れ",
    "auto_track": "自動追跡", "battle_log_retention": "バトル履歴の保存期間", "history_slot": "閲覧履歴の枠",
    "bookmark_slot": "ブックマークの枠", "club_history_slot": "クラブの閲覧履歴の枠", "sub_account_slot": "サブアカウントの枠",
    "penalty": "ペナルティ", "board_repost": "掲示板のリポスト", "ticket_pack": "チケットパック", "profile_image": "プロフィール画像",
    "admin": "管理者による変更", "special_reward_link": "特別報酬リンク",
}


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    unit: str
    kind: str
    category: str
    tab: str
    total: str = "row"
    dims: tuple[str, ...] = ()
    desc: str = ""
    note: str = ""
    since: str = ""
    hourly: bool = False                       # stats_hourly にもある（毎時のカウンター・ゲージ）
    values: dict[str, dict[str, str]] = field(default_factory=dict)  # 内訳の値の名前（VALUE_LABELS より優先）
    derive: dict[str, Any] | None = None       # 計算で出す指標（stats_query が作る）

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key, "label": self.label, "unit": self.unit, "kind": self.kind, "category": self.category,
            "category_label": CATEGORIES.get(self.category, ""), "tab": self.tab, "total": self.total,
            "dims": [{"key": d, "label": DIM_LABELS.get(d, d), "values": {**VALUE_LABELS.get(d, {}), **self.values.get(d, {})}}
                     for d in self.dims],
            "desc": self.desc, "note": self.note, "since": self.since, "hourly": self.hourly,
            "derived": self.derive is not None,
        }


_M: list[Metric] = []


def _add(key, label, unit, kind, category, tab, **kw) -> None:
    _M.append(Metric(key, label, unit, kind, category, tab, **kw))


LIVE_1206 = "2026-12-06 01:47 から（計測を始めた日）"
LIVE_1207 = "2026-12-07 12:03 から（計測を始めた日）"
SNAP_1205 = "2026-12-05 から（毎日の記録）"
USAGE = "2025-05-23 から（旧来の usage_stats からコピー。UTC の日付で JST 16時ごろの値）"

# ---------- ユーザー（利用） ----------
_add("users.dau", "DAU（ログインして閲覧した人）", "人", "distinct", "usage", "users", dims=("platform", "lang"),
     desc="その日（JST）にログインした状態でページを開いた人の数。", since="2026-12-06 から（12-06 は 01:47 以降）",
     note="内訳のプラットフォームは1人が複数を使うと重なる。言語は今の設定。ログからの遡り（段階4）で過去も入る予定。")
_add("users.dau_pv", "ログインした人の PV", "回", "flow", "usage", "users", since="2026-12-06 から",
     desc="DAU に数えた人がその日に開いたページの数。")
_add("users.wau", "WAU（7日間）", "人", "distinct", "usage", "users", since="記録が7日そろってから",
     desc="その日までの7日間にログインして閲覧した人の数（重複を除く）。")
_add("users.mau", "MAU（30日間）", "人", "distinct", "usage", "users", since="記録が30日そろってから",
     desc="その日までの30日間にログインして閲覧した人の数（重複を除く）。")
_add("users.activity_days_recorded", "DAU の記録日数", "日", "snapshot", "usage", "users",
     desc="ユーザーごとの日々の記録が始まってからの日数。WAU・MAU が満ちたかの目安。")
_add("users.new", "新規登録", "人", "flow", "usage", "users", dims=("lang",), since="2025-07-01 から（DB から遡り）",
     desc="その日に作られたアカウントの数。", note="言語は今の設定（登録時ではない）。消されたアカウントは入らない。")
_add("users.total", "ユーザー数", "人", "snapshot", "usage", "users", dims=("lang",), since=USAGE,
     desc="無効を除いたアカウントの数。", note="2026-12-04 までは usage_stats（JST 16時ごろ）、12-05 以降は毎朝 4:10 の値。")
_add("users.invalid", "無効なユーザー", "人", "snapshot", "usage", "users", since=USAGE)
_add("users.delete_ads", "広告削除のユーザー", "人", "snapshot", "revenue", "revenue", since=USAGE,
     desc="広告削除を持っている（無効を除く）アカウントの数。")
_add("users.active30", "30日以内に来た人", "人", "snapshot", "usage", "users", since=SNAP_1205,
     desc="最後に閲覧したのが30日以内のアカウントの数（ログイン中の閲覧の最新の日時から）。")
_add("users.active30_delete_ads", "30日以内に来た広告削除の人", "人", "snapshot", "revenue", "revenue", since=SNAP_1205)
_add("users.pv_total", "ユーザーの PV の累計", "回", "snapshot", "usage", "users", since=USAGE,
     desc="ログインしたユーザーの PV の累計（無効を除く）。前の日との差がその日の PV の目安。")
for _key, _label in (("users.bookmarks", "ブックマークの数"), ("users.bookmark_limit", "ブックマークの上限"),
                     ("users.history", "閲覧履歴の件数"), ("users.history_limit", "閲覧履歴の表示の上限"),
                     ("users.club_bookmarks", "クラブのブックマークの数"), ("users.sub_accounts", "サブアカウントの数"),
                     ("users.sub_accounts_limit", "サブアカウントの上限")):
    _add(_key, f"{_label}の分布", "人", "snapshot", "usage", "users", total="none", dims=("n",), since=SNAP_1205,
         desc="30日以内に来た人を、数ごとに数えたもの。")
_add("users.bookmarks_at_limit", "ブックマークが上限の人", "人", "snapshot", "usage", "users", since=SNAP_1205)
_add("users.history_at_limit", "閲覧履歴が表示の上限の人", "人", "snapshot", "usage", "users", since=SNAP_1205,
     desc="閲覧履歴が表示の上限まで埋まっている人（上限を増やすと見える件数が増える人）。")
_add("users.setting_on", "通知の設定がオンの人", "人", "snapshot", "usage", "users", total="none", dims=("key",), since=SNAP_1205,
     desc="30日以内に来た人のうち、設定ごとにオンの人。", values={"key": SETTING_KEYS})
_add("users.tutorial_done", "チュートリアルの達成", "人", "snapshot", "usage", "users", total="none", dims=("key",), since=SNAP_1205,
     desc="チュートリアルミッションの項目ごとに、達成した人（無効を除く全員）。", values={"key": TUTORIAL_KEYS})
_add("user.login", "ログイン", "回", "flow", "usage", "users", total="sum", dims=("lang", "platform"), since=LIVE_1206, hourly=True)
_add("user.register", "アカウント作成", "回", "flow", "usage", "users", total="sum", dims=("lang", "platform"), since=LIVE_1206,
     hourly=True, desc="アカウント作成の処理が成功した回数（プラットフォーム別に分かる）。")
_add("push.devices", "プッシュの登録端末", "台", "snapshot", "usage", "users", total="sum", dims=("platform",), since=SNAP_1205)
_add("push.devices_active30", "30日以内に使われた端末", "台", "snapshot", "usage", "users", total="sum", dims=("platform",), since=SNAP_1205)
_add("push.users", "プッシュを登録した人", "人", "snapshot", "usage", "users", total="sum", dims=("platform",), since=SNAP_1205)

# ---------- アクセス（利用） ----------
_add("req.count", "リクエスト", "回", "flow", "usage", "access", total="sum",
     dims=("route", "platform", "lang", "auth", "bot"), since=LIVE_1206, hourly=True,
     desc="/ja・/en・/api/ja・/api/en のリクエストの数（フラグメント・ツールの API を含む）。",
     note="ボットは UA で判定（UA なしもボット）。ルート名が (none) はページに届く前に止めたもの・存在しないページ。")
_add("req.country", "国・地域", "回", "flow", "usage", "access", total="sum", dims=("country", "bot"), since=LIVE_1206, hourly=True,
     desc="Cloudflare の国のヘッダーから。XX は不明。")
_add("req.app_version", "アプリのバージョン", "回", "flow", "usage", "access", total="sum", dims=("version", "platform"),
     since=LIVE_1206, hourly=True, desc="アプリからのリクエストを、アプリのバージョンごとに数えたもの。")
_add("req.blocked", "ページに届く前に止めたリクエスト", "回", "flow", "system", "access", total="sum", dims=("reason", "bot"),
     since=LIVE_1207, hourly=True, values={"reason": {"bot_page": "ボットのプレイヤー等のページ", "integrity": "計測スクリプトの確認",
                                                     "ip_header": "不正な IP ヘッダー"}})
_add("search.count", "検索", "回", "flow", "usage", "access", total="sum", dims=("kind", "result", "opt"), since=LIVE_1206, hourly=True,
     values={"kind": {"player": "プレイヤー", "club": "クラブ"}, "result": {"hit": "あり", "zero": "0件", "timeout": "タイムアウト"},
             "opt": {"normal": "通常", "exact": "完全一致", "old": "旧名も含む"}})

# ---------- 機能（利用） ----------
_add("image.jobs", "画像生成", "件", "flow", "usage", "features", dims=("type", "platform", "lang", "ticket", "status"),
     since="2026-04-07 から（DB から遡り）", desc="プロフィール画像の生成の依頼の数。",
     values={"type": IMAGE_TYPES, "status": {"completed": "完了", "failed": "失敗", "queued": "待ち", "processing": "処理中", "expired": "期限切れ"}})
_add("image.users", "画像を生成した人", "人", "distinct", "usage", "features", since="2026-04-07 から（DB から遡り）",
     note="ログインしていない人の生成は入らない。")
_add("image.wait_seconds", "画像生成の待ち時間", "秒", "stat", "usage", "features", total="none", dims=("q",),
     since="2026-04-07 から（DB から遡り）", desc="依頼から処理が始まるまで（完了したもの）。")
_add("image.process_seconds", "画像生成の処理時間", "秒", "stat", "usage", "features", total="none", dims=("q",),
     since="2026-04-07 から（DB から遡り）", desc="処理が始まってから終わるまで（完了したもの）。")
_add("feature.auto_track", "自動追跡の延長", "回", "flow", "usage", "features", total="sum", dims=("pay", "state"), since=LIVE_1207, hourly=True)
_add("feature.auto_track_days", "自動追跡の延長の日数", "日", "flow", "usage", "features", total="sum", dims=("pay", "state"), since=LIVE_1207, hourly=True)
_add("feature.retention", "バトル履歴の保存期間の延長", "回", "flow", "usage", "features", total="sum", dims=("pay",), since=LIVE_1207, hourly=True)
_add("feature.retention_months", "保存期間の延長の月数", "か月", "flow", "usage", "features", total="sum", dims=("pay",), since=LIVE_1207, hourly=True)
_add("reward.claim", "報酬の受け取り", "回", "flow", "usage", "features", total="sum", dims=("key",), since=LIVE_1206, hourly=True,
     values={"key": REWARD_KEYS},
     desc="デイリー報酬・ミッション・リワード広告などの受け取り（ギフトコードは giftcode にまとめる）。",
     note="リワード広告を見た受け取りは収益の目安になる。")
_add("push.send", "プッシュの送信", "回", "flow", "usage", "features", total="sum", dims=("kind", "platform", "result"), since=LIVE_1206, hourly=True)
_add("media.uploads", "画像のアップロード", "件", "flow", "usage", "features", dims=("kind",), since="2026-10-30 から（DB から遡り）")
_add("push.announcements", "お知らせのプッシュ", "回", "flow", "usage", "features", since="2026-10-31 から（DB から遡り）")
_add("push.announcement_sent", "お知らせのプッシュの送信数", "通", "flow", "usage", "features", since="2026-10-31 から（DB から遡り）")
_add("push.announcement_failed", "お知らせのプッシュの失敗", "通", "flow", "usage", "features", since="2026-10-31 から（DB から遡り）")
_add("push.announcement_gone", "お知らせのプッシュの無効な端末", "通", "flow", "usage", "features", since="2026-10-31 から（DB から遡り）")
_add("account.player_events", "プレイヤーアカウントの登録・変更", "回", "flow", "usage", "features", dims=("action",),
     since="2026-10-03 から（DB から遡り）",
     values={"action": {"add_main": "メインを登録", "set_main": "メインを変更", "add_sub": "サブを追加", "set_sub": "サブを変更", "remove": "外す"}})

# ---------- 掲示板（掲示板・企画） ----------
_DB_0727 = "2025-07-27 から（DB から遡り）"
_add("board.posts", "投稿", "件", "flow", "community", "board", dims=("type", "deleted"), since=_DB_0727,
     values={"type": POST_TYPES}, note="削除は今の状態。大会の種類は大会の中のスレッド。")
_add("board.posters", "投稿した人", "人", "distinct", "community", "board", total="sum", dims=("auth",), since=_DB_0727,
     desc="ログインした人はユーザー、匿名は匿名 ID で重複を除いた数。", note="テーマのスレッド（自動で作る投稿）は入らない。")
_add("board.replied_24h", "24時間以内に返信が付いた投稿", "件", "flow", "community", "board", dims=("type",), since=_DB_0727,
     values={"type": POST_TYPES}, desc="投稿者以外から24時間以内に普通のメッセージが付いた投稿の数。",
     note="募集はゲーム内の招待リンクで完結することも多いので、低くても成立していないとは限らない。")
_add("board.first_reply_minutes", "最初の返信までの時間", "分", "stat", "community", "board", total="none", dims=("type", "q"),
     since=_DB_0727, values={"type": POST_TYPES}, desc="24時間以内に返信が付いた投稿の、最初の返信までの時間の中央値。")
_add("board.messages", "メッセージ", "件", "flow", "community", "board", dims=("thread", "kind", "deleted"), since=_DB_0727,
     values={"thread": POST_TYPES, "kind": {"message": "メッセージ", "token_gift": "トークンのギフト",
                                           "tournament_system": "大会の自動メッセージ", "warning": "警告"}})
_add("board.chatters", "メッセージを送った人", "人", "distinct", "community", "board", since=_DB_0727)
_add("board.reactions", "リアクション", "件", "flow", "community", "board", since="2025-07-28 から（DB から遡り）",
     note="取り消されると行が消えるので、取り消されなかった数。")
_add("board.votes", "投稿のいいね", "件", "flow", "community", "board", dims=("vote",), since="2026-03-28 から（DB から遡り）",
     note="取り消されると行が消えるので、取り消されなかった数。")
_add("board.reposts", "リポスト", "回", "flow", "community", "board", since="2026-10-24 から（DB から遡り）")
_add("board.repost_tokens", "リポストに使われたトークン", "トークン", "flow", "economy", "board", since="2026-10-24 から（DB から遡り）")
_add("board.gifts", "トークンのギフト", "回", "flow", "community", "board", since="2026-09-03 から（DB から遡り）")
_add("board.gift_tokens", "ギフトのトークン", "トークン", "flow", "economy", "board", since="2026-09-03 から（DB から遡り）")
_add("board.gift_fees", "ギフトの手数料", "トークン", "flow", "economy", "board", since="2026-09-03 から（DB から遡り）")
_add("board.gift_givers", "ギフトを贈った人", "人", "distinct", "community", "board", since="2026-09-03 から（DB から遡り）")
_add("board.posts_total", "投稿の累計（削除を除く）", "件", "snapshot", "community", "board", dims=("type",), since=USAGE,
     values={"type": POST_TYPES})
_add("board.messages_total", "メッセージの累計（削除を除く）", "件", "snapshot", "community", "board", since=USAGE)
_add("board.reactions_total", "リアクションの累計", "件", "snapshot", "community", "board", since=USAGE)
_add("moderation.reports", "通報", "件", "flow", "community", "board", dims=("category", "target"), since="2025-07-28 から（DB から遡り）",
     values={"category": REPORT_CATEGORIES})
_add("moderation.blocks", "ブロック", "件", "flow", "community", "board", since="2025-08-31 から（DB から遡り）",
     note="解除されると行が消えるので、解除されなかった数。")
_add("moderation.penalties", "ペナルティ", "件", "flow", "community", "board", dims=("kind",), since="2026-09-15 から（DB から遡り）",
     values={"kind": {"penalty": "ペナルティ", "warning": "警告", "decay": "自動の減少"}})
_add("feedback.new", "フィードバック", "件", "flow", "community", "board", dims=("type", "platform", "lang"),
     since="2025-07-02 から（DB から遡り）", note="プラットフォーム・言語は 2026-10 末から記録（それより前は (none)）。",
     values={"type": {"suggestion": "要望", "inquiry": "問い合わせ", "bug_report": "不具合", "message": "メッセージ"}})

# ---------- 企画・大会（掲示板・企画） ----------
_add("campaign.minigame_plays", "ミニゲームのプレイ", "回", "flow", "community", "campaigns", dims=("method",),
     since="2026-07-20 から（DB から遡り）", values={"method": {"ad": "広告", "token": "トークン"}}, note="管理者の試しは除く。")
_add("campaign.minigame_players", "ミニゲームをプレイした人", "人", "distinct", "community", "campaigns", since="2026-07-20 から（DB から遡り）")
_add("campaign.minigame_tokens", "ミニゲームに使われたトークン", "トークン", "flow", "economy", "campaigns", since="2026-07-20 から（DB から遡り）")
_add("campaign.minigame_tickets", "ミニゲームに使われたチケット", "枚", "flow", "economy", "campaigns", since="2026-07-20 から（DB から遡り）")
_add("campaign.minigame_bonus", "ミニゲームのボーナスの受け取り", "回", "flow", "community", "campaigns", since="2026-11-10 から（DB から遡り）")
_add("campaign.minigame_bonus_tokens", "ミニゲームのボーナスのトークン", "トークン", "flow", "economy", "campaigns", since="2026-11-10 から（DB から遡り）")
_add("minigame.play", "ミニゲームのプレイ（経路別）", "回", "flow", "community", "campaigns", total="sum", dims=("method", "via"),
     since=LIVE_1206, hourly=True, values={"via": {"rewarded_ad": "リワード広告", "ticket": "チケット", "delete_ads": "広告削除", "token": "トークン"}})
_add("campaign.giveaway_entries", "事前応募型の応募（口数）", "口", "flow", "community", "campaigns", since="2026-11-04 から（DB から遡り）",
     note="この指標だけ日付が UTC の日。")
_add("campaign.giveaway_entrants", "事前応募型に応募した人", "人", "distinct", "community", "campaigns", since="2026-11-04 から（DB から遡り）",
     note="日付は UTC の日。")
_add("campaign.giveaway_tokens", "事前応募型に使われたトークン", "トークン", "flow", "economy", "campaigns", since="2026-11-04 から（DB から遡り）",
     note="日付は UTC の日。")
_add("campaign.reward_link_claims", "特別報酬リンクの受け取り", "回", "flow", "community", "campaigns", dims=("source",),
     since="2026-09-20 から（DB から遡り）")
for _key, _label in (("tournament.created", "大会の作成"), ("tournament.published", "大会の公開"),
                     ("tournament.finished", "大会の終了"), ("tournament.cancelled", "大会の中止")):
    _add(_key, _label, "件", "flow", "community", "campaigns", dims=("format", "official"), since="2026-10-19 から（DB から遡り）")
_add("tournament.entries", "大会のエントリー", "件", "flow", "community", "campaigns", since="2026-10-19 から（DB から遡り）")
_add("tournament.checkins", "大会のチェックイン", "件", "flow", "community", "campaigns", since="2026-10-19 から（DB から遡り）")
_add("tournament.tokens", "大会のトークン", "トークン", "flow", "economy", "campaigns", dims=("kind",), since="2026-10-20 から（DB から遡り）",
     values={"kind": {"deposit": "預け入れ", "payout": "支払い", "refund": "返金", "fee": "手数料"}})

# ---------- 経済（トークン経済） ----------
for _key, _label, _unit in (("token.in", "トークンの発行", "トークン"), ("token.out", "トークンの消費", "トークン"),
                            ("ticket.in", "チケットの発行", "枚"), ("ticket.out", "チケットの消費", "枚"),
                            ("elixir.in", "エリクサーの発行", "エリクサー"), ("elixir.out", "エリクサーの消費", "エリクサー")):
    _add(_key, _label, _unit, "flow", "economy", "economy", total="sum", dims=("reason",), since=LIVE_1206, hourly=True,
         values={"reason": TOKEN_REASONS}, note="トランザクションの中で数える箇所は、まれに取り消されても数が残る。")
_add("economy.balance", "残高の合計", "", "snapshot", "economy", "economy", total="none", dims=("currency",), since=SNAP_1205)
_add("economy.holders", "持っている人", "人", "snapshot", "economy", "economy", total="none", dims=("currency",), since=SNAP_1205)
_add("economy.at_limit", "トークンが上限の人", "人", "snapshot", "economy", "economy", total="none", dims=("currency",), since=SNAP_1205)
_add("economy.balance_p50", "トークンの残高の中央値", "トークン", "snapshot", "economy", "economy", total="none", dims=("currency",),
     since=SNAP_1205, desc="30日以内に来た人の中央値。")
_add("economy.balance_p90", "トークンの残高の90パーセンタイル", "トークン", "snapshot", "economy", "economy", total="none",
     dims=("currency",), since=SNAP_1205, desc="30日以内に来た人の90パーセンタイル。")

# ---------- 売上 ----------
_add("purchase.events", "課金のイベント", "件", "flow", "revenue", "revenue", dims=("product", "type"), since="2026-03-18 から（DB から遡り）",
     values={"product": {"com.brawlinsights.remove_ads": "広告削除", "com.brawlinsights.support.tier1": "サポート1",
                         "com.brawlinsights.support.tier2": "サポート2", "com.brawlinsights.support.tier3": "サポート3"},
             "type": {"NON_RENEWING_PURCHASE": "購入", "TRANSFER": "移行"}},
     note="サンドボックスを除く。金額は商品ごとの価格から（段階5）。")
_add("purchase.users", "課金した人", "人", "distinct", "revenue", "revenue", since="2026-03-18 から（DB から遡り）")

# ---------- データ収集（運用・システム） ----------
_PU = "2026-12-06 01:47 から（それより前はログだけ）"
for _key, _label, _unit, _kind in (
    ("player_update.n", "プレイヤーアップデートの人数", "人", "flow"),
    ("player_update.new_battles", "見つかった新しいバトル", "件", "flow"),
    ("player_update.new_none", "新しいバトルなし", "人", "flow"),
    ("player_update.new_some", "新しいバトルあり", "人", "flow"),
    ("player_update.new_all", "25件すべて新しい（取りこぼしの可能性）", "人", "flow"),
    ("player_update.errors", "プレイヤーアップデートのエラー", "回", "flow"),
    ("player_update.seconds", "プレイヤーアップデートの処理時間の合計", "秒", "flow"),
    ("player_update.stage1", "段1（バトルログだけ）", "人", "flow"),
    ("player_update.stage2", "段2（プロフィールも）", "人", "flow"),
    ("player_update.stage3", "段3（外部 API も）", "人", "flow"),
):
    _add(_key, _label, _unit, _kind, "system", "collection", total="sum", dims=("group",), since=_PU, hourly=True)
_add("player_update.due", "プレイヤーアップデートの待ち", "人", "gauge", "system", "collection", since=_PU, hourly=True,
     desc="確認の時刻を過ぎて待っている人の数（1時間ごとの値）。")
_add("battles.saved", "保存したバトル", "件", "flow", "system", "collection", total="sum", dims=("type", "mode"), since=LIVE_1207,
     hourly=True, values={"type": BATTLE_TYPES}, note="プレイヤーアップデートとプレイヤーページを開いたときの保存の両方。")
_add("player.discovered", "新しく見つかったプレイヤー", "人", "flow", "system", "collection", total="sum", dims=("source",), since=LIVE_1206,
     hourly=True, values={"source": {"view": "ページを開いた", "bg": "裏の更新", "battle": "バトルの相手・味方"}})
_add("api.call", "外部 API の呼び出し", "回", "flow", "system", "collection", total="sum", dims=("provider", "endpoint", "result"),
     since=LIVE_1206, hourly=True, note="マップ周期など、API クライアントを通らない公式 API の呼び出しは入らない。")
_add("api.latency", "外部 API の応答時間の分布", "回", "flow", "system", "collection", total="sum", dims=("provider", "bucket"),
     since=LIVE_1206, hourly=True)
_add("players.total", "プレイヤー数", "人", "snapshot", "system", "collection", since=USAGE, note="COUNT がタイムアウトした日は推計。")
_add("players.viewed", "閲覧されたプレイヤー（レベル20以上）", "人", "snapshot", "system", "collection", since=USAGE)
_add("players.auto_acquire", "自動取得の対象（レベル30以上）", "人", "snapshot", "system", "collection", since=USAGE)
_add("players.invalid", "無効なプレイヤー", "人", "snapshot", "system", "collection", since=USAGE)
_add("players.inactive", "非アクティブのプレイヤー（レベル10）", "人", "snapshot", "system", "collection", since=USAGE)
_add("player_logs.total", "プレイヤーのログの数", "件", "snapshot", "system", "collection", since=USAGE, note="COUNT がタイムアウトした日は推計。")
_add("battles.total_estimate", "バトルの数（推計）", "件", "snapshot", "system", "collection", since=USAGE)
_add("clubs.total", "クラブ数", "件", "snapshot", "system", "collection", since=USAGE)

# ---------- システム（運用・システム） ----------
_add("req.server", "応答時間の分布（サーバー別）", "回", "flow", "system", "system", total="sum", dims=("server", "bucket"),
     since=LIVE_1206, hourly=True)
_add("req.latency", "応答時間の分布（ページ別）", "回", "flow", "system", "system", total="sum", dims=("route", "bucket"),
     since=LIVE_1206, hourly=True)
_add("req.error", "エラー", "回", "flow", "system", "system", total="sum", dims=("status", "route"), since=LIVE_1206, hourly=True)
for _key, _label, _unit in (("host.load1", "負荷（1分）", ""), ("host.load5", "負荷（5分）", ""), ("host.load15", "負荷（15分）", ""),
                            ("host.cpus", "CPU の数", ""), ("host.mem_total_bytes", "メモリ", "バイト"),
                            ("host.mem_available_bytes", "空いているメモリ", "バイト"), ("host.swap_total_bytes", "スワップ", "バイト"),
                            ("host.swap_free_bytes", "空いているスワップ", "バイト"), ("host.disk_total_bytes", "ディスク", "バイト"),
                            ("host.disk_used_bytes", "使っているディスク", "バイト")):
    _add(_key, _label, _unit, "gauge", "system", "system", total="none", dims=("server",), since=LIVE_1206, hourly=True)
for _key, _label, _unit, _kind in (
    ("db.size_bytes", "DB の容量", "バイト", "gauge"), ("db.connections", "DB の接続数", "", "gauge"),
    ("db.xact_commit_total", "DB のコミット", "回", "cumulative"), ("db.xact_rollback_total", "DB のロールバック", "回", "cumulative"),
    ("db.blks_read_total", "DB のディスク読み込み", "ブロック", "cumulative"), ("db.blks_hit_total", "DB のキャッシュのヒット", "ブロック", "cumulative"),
    ("db.temp_files_total", "DB の一時ファイル", "個", "cumulative"), ("db.temp_bytes_total", "DB の一時ファイルの容量", "バイト", "cumulative"),
    ("db.deadlocks_total", "DB のデッドロック", "回", "cumulative"),
    ("redis.used_memory", "Redis のメモリ", "バイト", "gauge"), ("redis.used_memory_rss", "Redis の実メモリ", "バイト", "gauge"),
    ("redis.used_memory_peak", "Redis のメモリの最大", "バイト", "gauge"), ("redis.connected_clients", "Redis の接続数", "", "gauge"),
    ("redis.keys", "Redis のキーの数", "個", "gauge"), ("redis.instantaneous_ops_per_sec", "Redis の処理数（毎秒）", "回", "gauge"),
    ("redis.keyspace_hits_total", "Redis のヒット", "回", "cumulative"), ("redis.keyspace_misses_total", "Redis のミス", "回", "cumulative"),
    ("redis.expired_keys_total", "Redis の期限切れ", "個", "cumulative"), ("redis.evicted_keys_total", "Redis の追い出し", "個", "cumulative"),
):
    _add(_key, _label, _unit, _kind, "system", "system", since=LIVE_1206, hourly=True,
         note="累計は統計のリセット（再起動など）からの値。グラフは前の日との差。" if _kind == "cumulative" else "")
_add("db.connections_by_state", "DB の接続（状態別）", "", "gauge", "system", "system", total="sum", dims=("state",), since=LIVE_1206, hourly=True,
     values={"state": {"active": "実行中", "idle": "待機", "idle in transaction": "トランザクション中の待機", "unknown": "不明"}})
_add("db.table_bytes", "表の容量", "バイト", "snapshot", "system", "system", total="sum", dims=("table",), since=SNAP_1205,
     note="10MB 以上の表だけ。")
_add("db.table_rows", "表の行数（推計）", "行", "snapshot", "system", "system", total="sum", dims=("table",), since=SNAP_1205)
_add("worker.runs", "ワーカーのタスクの実行", "回", "flow", "system", "system", dims=("task", "status"), since="2026-08-28 から（DB から遡り）",
     note="毎日のタスクだけ（短周期・常駐のタスクは数えられない）。")
_add("worker.seconds", "ワーカーのタスクの実行時間", "秒", "flow", "system", "system", dims=("task",), since="2026-08-28 から（DB から遡り）")

# ---------- 計算で出す指標 ----------
_add("calc.dau_mau", "DAU/MAU（定着度）", "%", "ratio", "usage", "users", total="row", since="MAU がそろってから",
     desc="MAU のうち、その日に来た人の割合。", derive={"op": "ratio", "num": "users.dau", "den": "users.mau"})
_add("calc.active_delete_ads", "30日以内に来た人のうち広告削除の割合", "%", "ratio", "revenue", "revenue", since=SNAP_1205,
     derive={"op": "ratio", "num": "users.active30_delete_ads", "den": "users.active30"})
_add("calc.reply_rate", "24時間以内の返信率", "%", "ratio", "community", "board", dims=("type",), since=_DB_0727, values={"type": POST_TYPES},
     desc="その日の投稿のうち、投稿者以外から24時間以内に返信が付いた割合（削除を含む）。",
     derive={"op": "ratio", "num": "board.replied_24h", "den": "board.posts"})
_add("calc.error_rate", "エラー率", "%", "ratio", "system", "system", since=LIVE_1206, hourly=True,
     desc="リクエストのうち 4xx・5xx の割合（ボットを含む）。", derive={"op": "ratio", "num": "req.error", "den": "req.count"})
_add("calc.latency", "応答時間", "ミリ秒", "stat", "system", "system", total="none", dims=("q", "server"), since=LIVE_1206, hourly=True,
     desc="応答時間の幅の数から求めた p50・p95（幅の中は直線で補う。目安）。", values={"q": {"p50": "中央値", "p95": "95パーセンタイル"}},
     derive={"op": "latency", "base": "req.server", "by": "server"})
_add("calc.route_latency", "ページ別の応答時間", "ミリ秒", "stat", "system", "system", total="none", dims=("q", "route"), since=LIVE_1206,
     hourly=True, derive={"op": "latency", "base": "req.latency", "by": "route"})
_add("calc.api_latency", "外部 API の応答時間", "ミリ秒", "stat", "system", "collection", total="none", dims=("q", "provider"),
     since=LIVE_1206, hourly=True, derive={"op": "latency", "base": "api.latency", "by": "provider"})

METRICS: dict[str, Metric] = {m.key: m for m in _M}
del _M


def get(key: str) -> Metric | None:
    return METRICS.get(key)


def visible_categories(user: Any) -> frozenset[str]:
    """このユーザーが見られる区分（管理者はすべて）。"""
    from app.core.admin_permissions import STATS_CATEGORY_PERMS, user_has_perm

    if getattr(user, "is_admin", False):
        return frozenset(CATEGORIES)
    return frozenset(cat for cat, perm in STATS_CATEGORY_PERMS.items() if user_has_perm(user, perm))


def catalog(categories: frozenset[str]) -> dict[str, Any]:
    tabs = [{"key": key, "label": label, "category": cat} for key, label, cat in TABS if not cat or cat in categories]
    return {
        "categories": {k: v for k, v in CATEGORIES.items() if k in categories},
        "tabs": tabs,
        "metrics": [m.as_dict() for m in METRICS.values() if m.category in categories],
    }
