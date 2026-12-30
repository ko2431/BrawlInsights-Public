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

import datetime
from dataclasses import dataclass, field
from typing import Any

from app.services import mission_catalog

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
    "status": "状態", "type": "種類", "deleted": "削除", "kind": "種類", "thread": "スレッド種別",
    "reason": "理由", "currency": "通貨", "server": "サーバー", "bucket": "応答時間区分", "country": "国・地域",
    "version": "バージョン", "group": "グループ", "provider": "提供元", "endpoint": "API", "result": "結果",
    "mode": "モード", "method": "方法", "via": "経路", "pay": "支払い", "state": "開始・延長", "q": "分位",
    "n": "件数", "key": "項目", "table": "テーブル", "task": "タスク", "category": "カテゴリー", "target": "対象",
    "action": "操作", "product": "商品", "source": "経路", "format": "形式", "official": "主催", "vote": "評価",
    "ticket": "チケット", "opt": "検索条件", "mission": "ミッション", "slot": "枠", "days": "連続日数", "missed": "休んだ日数",
}

VALUE_LABELS: dict[str, dict[str, str]] = {
    "platform": {"web": "Web", "ios": "iOS", "android": "Android", "app": "アプリ（OS不明）"},
    "lang": {"ja": "日本語", "en": "英語"},
    "auth": {"in": "ログイン", "out": "未ログイン"},
    "bot": {"0": "人", "1": "ボット"},
    "deleted": {"0": "未削除", "1": "削除済み"},
    "ticket": {"0": "チケットなし", "1": "チケット使用"},
    "official": {"0": "一般", "1": "Brawl Insights主催"},
    "q": {"p50": "中央値", "p95": "95パーセンタイル"},
    "currency": {"token": "トークン", "ticket": "広告スキップチケット", "elixir": "エリクサー"},
    "pay": {"token": "トークン", "elixir": "エリクサー", "ad": "広告"},
    "state": {"start": "新規開始", "extend": "延長"},
    "server": {"Parent": "親", "Child-1": "子"},
    "group": {"auto": "自動追跡", "active": "アクティブ", "inactive": "非アクティブ"},
    "provider": {"official": "公式API", "meow": "MeowAPI", "bsinfo": "BSInfo"},
    "result": {"ok": "成功", "error": "エラー", "timeout": "タイムアウト", "gone": "無効な端末"},
    "status": {"success": "成功", "failed": "失敗", "interrupted": "中断"},
    "target": {"post": "投稿", "message": "メッセージ", "tournament": "大会"},
}

# 種類（type）は指標ごとに意味が違うので、指標の側で名前を持つ
POST_TYPES = {
    "team": "チーム募集", "friend": "フレンド募集", "club": "クラブ募集", "general": "雑談", "theme": "テーマ",
    "tournament_lobby": "大会ロビー", "tournament_match": "大会試合", "tournament_notice": "大会のお知らせ",
    "tournament_team": "大会チーム",
}
SETTING_KEYS = {
    "notification_badge": "通知バッジ", "notification_message_mention": "通知: メンション", "notification_message_reaction": "通知: リアクション",
    "notification_message_reply": "通知: 返信", "notification_own_post_message": "通知: 自分の投稿へのメッセージ",
    "notification_participated_thread_message": "通知: 参加スレッド", "notification_post_like": "通知: いいね",
    "notification_token_gift": "通知: トークンギフト", "push_announcement": "プッシュ: お知らせ", "push_feedback": "プッシュ: フィードバック",
    "push_message_mention": "プッシュ: メンション", "push_message_reaction": "プッシュ: リアクション", "push_message_reply": "プッシュ: 返信",
    "push_own_post_message": "プッシュ: 自分の投稿へのメッセージ", "push_participated_thread_message": "プッシュ: 参加スレッド",
    "push_post_like": "プッシュ: いいね", "push_subscribed_thread_message": "プッシュ: 通知オンのスレッド",
    "push_token_gift": "プッシュ: トークンギフト", "push_tournament_chat": "プッシュ: 大会チャット",
    "push_tournament_notice": "プッシュ: 大会のお知らせ", "push_tournament_progress": "プッシュ: 大会進行",
}
TUTORIAL_KEYS = {
    "view_main_profile": "メインアカウントのプロフィール閲覧", "bookmark_player": "プレイヤーのブックマーク", "join_tournament": "大会参加",
    "use_pick_tool": "ピック提案ツールの利用", "generate_profile_image": "プロフィール画像の生成", "view_brawler_guide": "キャラクター図鑑の閲覧",
    "spend_tokens": "トークンの消費", "view_boards": "掲示板の閲覧", "board_team": "チーム募集", "board_friend": "フレンド募集",
    "board_club": "クラブ募集", "board_general": "雑談", "board_theme": "テーマ",
}
REWARD_KEYS = {
    "daily_login": "デイリーログイン", "basic_mission": "日替わりミッション1（旧ベーシック）", "advance_mission": "日替わりミッション2（旧アドバンス）",
    "ad_token": "リワード広告（トークン）", "ad_ticket": "リワード広告（チケット）", "minigame_ad": "リワード広告（ミニゲーム）",
    "app_login:ios": "アプリログイン（iOS）", "app_login:android": "アプリログイン（Android）", "giftcode": "ギフトコード",
    "token_spend": "トークンを使って獲得",
    **{f"tutorial:{k}": f"チュートリアル: {v}" for k, v in {
        "view_main_profile": "メインアカウントのプロフィール", "bookmark_player": "ブックマーク", "join_tournament": "大会参加",
        "use_pick_tool": "ピック提案ツール", "generate_profile_image": "プロフィール画像", "view_brawler_guide": "キャラクター図鑑",
        "spend_tokens": "トークン消費", "view_boards": "掲示板閲覧"}.items()},
}
IMAGE_TYPES = {
    "standard_profile": "プロフィール", "power_progress": "パワー進捗", "equipment_skins": "装備・スキン", "highest_trophies": "最高トロフィー",
    "current_trophies": "現在のトロフィー", "max_winstreak": "最大連勝", "current_winstreak": "現在の連勝", "legacy_mastery": "マスタリー（旧）",
}
REPORT_CATEGORIES = {
    "unpleasant_content": "不快な内容", "tos_violation": "規約違反", "spam": "スパム", "hateful_content": "差別的な内容",
    "tournament_host_absent": "大会: 主催者不在", "tournament_fraud": "大会: 不正", "tournament_guideline": "大会: ガイドライン違反",
}
BATTLE_TYPES = {"ranked": "通常（トロフィー）", "soloRanked": "ガチバトル", "friendly": "フレンドバトル",
                "tournament": "大会", "challenge": "チャレンジ"}
TOKEN_REASONS = {
    "daily_login": "デイリーログイン", "tutorial_mission": "チュートリアルミッション", "basic_mission": "ベーシックミッション",
    "daily_mission": "デイリーミッション（日替わり）", "streak_restore": "連続ログインの復活", "token_spend": "トークンを使って獲得",
    "advance_mission": "アドバンスミッション", "app_login_mission": "アプリログインミッション", "ad_reward": "リワード広告",
    "ad_ticket_as_tokens": "リワード広告（トークン換算）", "giveaway_prize": "事前応募型の賞品",
    "giveaway_prize_as_tokens": "事前応募型の賞品（トークン換算）", "giveaway_entry": "事前応募型の応募",
    "minigame_prize": "ミニゲームの景品", "minigame_bonus": "ミニゲームのボーナス", "minigame_play": "ミニゲームのプレイ",
    "board_campaign_prize": "掲示板企画の賞品", "gift": "ギフト", "giftcode": "ギフトコード",
    "elixir_sale": "エリクサー売却", "ticket_sale": "チケット売却", "sell": "売却",
    "tournament_prize": "大会の賞品", "tournament_prize_official": "公式大会の賞品",
    "tournament_refund": "大会の返金", "tournament_deposit": "大会の預け入れ",
    "auto_track": "自動追跡", "battle_log_retention": "バトル履歴の保存期間", "history_slot": "閲覧履歴の枠",
    "bookmark_slot": "ブックマークの枠", "club_bookmark_slot": "クラブブックマークの枠", "club_history_slot": "クラブ閲覧履歴の枠", "sub_account_slot": "サブアカウントの枠",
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
    dim_labels: dict[str, str] = field(default_factory=dict)         # 内訳キー名の指標固有上書き（DIM_LABELS より優先）
    derive: dict[str, Any] | None = None       # 計算で出す指標（stats_query が作る）
    hidden: bool = False                       # 汎用カードの自動表示対象から除外するか（派生指標の元データ・固定スペック等）

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key, "label": self.label, "unit": self.unit, "kind": self.kind, "category": self.category,
            "category_label": CATEGORIES.get(self.category, ""), "tab": self.tab, "total": self.total,
            "dims": [{"key": d, "label": self.dim_labels.get(d, DIM_LABELS.get(d, d)),
                      "values": {**VALUE_LABELS.get(d, {}), **self.values.get(d, {})}}
                     for d in self.dims],
            "desc": self.desc, "note": self.note, "since": self.since, "hourly": self.hourly,
            "derived": self.derive is not None, "hidden": self.hidden,
        }


_M: list[Metric] = []


def _add(key, label, unit, kind, category, tab, **kw) -> None:
    _M.append(Metric(key, label, unit, kind, category, tab, **kw))


LIVE_1206 = "2026-12-06 01:47から（計測開始）"
LIVE_1207 = "2026-12-07 12:03から（計測開始）"
SNAP_1205 = "2026-12-05から（日次スナップショット）"
USAGE = "2025-05-23から（旧統計は当日16時頃、移行後は翌朝の集計時点。いずれもJST）"
LARGE_COUNT_NOTE = "集計がタイムアウトした場合は推計値。旧統計では実測と推計の区別がありません。"

# ---------- ユーザー（利用） ----------
_add("users.dau", "DAU（ログイン閲覧ユーザー）", "人", "distinct", "usage", "users", dims=("platform", "lang"),
     desc="当日（JST）にログイン状態でページを閲覧したユーザー数", since="2026-12-06 01:47から実測。それ以前はログ復元済みの日のみ",
     note="プラットフォーム内訳は1人が複数端末を使うと重複します。言語は現在の設定値です。")
_add("users.dau_pv", "ログインユーザーのPV", "回", "flow", "usage", "users", since="2026-12-06 01:47から実測。それ以前はログ復元済みの日のみ",
     desc="DAU対象ユーザーが当日に閲覧したページ数")
_add("users.wau", "WAU（7日間）", "人", "distinct", "usage", "users", since="7日分のデータ蓄積後",
     desc="当日までの7日間にログイン状態で閲覧した重複除外ユーザー数")
_add("users.mau", "MAU（30日間）", "人", "distinct", "usage", "users", since="30日分のデータ蓄積後",
     desc="当日までの30日間にログイン状態で閲覧した重複除外ユーザー数")
_add("users.activity_days_recorded", "DAU記録日数", "日", "snapshot", "usage", "users",
     desc="日次アクティビティ記録開始からの経過日数。WAU・MAUの集計期間を満たしたかの目安です。")
_add("users.new", "アカウント作成（日別）", "人", "flow", "usage", "users", dims=("lang",), since="2025-07-01から（DB集計）",
     desc="当日に作成されたアカウント数", note="言語は現在の設定値（作成時ではありません）。削除済みアカウントは含まれません。")
_add("users.total", "ユーザー数", "人", "snapshot", "usage", "users", dims=("lang",), since=USAGE,
     desc="無効アカウントを除いた総ユーザー数", note="2026-12-04以前は旧統計データ（JST16時頃）、12-05以降は毎朝4:10の集計値")
_add("users.invalid", "無効ユーザー数", "人", "snapshot", "usage", "users", since=USAGE)
_add("users.delete_ads", "広告削除ユーザー数", "人", "snapshot", "revenue", "revenue", since=USAGE,
     desc="広告削除が有効なアカウント数（無効アカウントを除く）")
_add("users.active30", "過去30日間のアクティブユーザー", "人", "snapshot", "usage", "users", since=SNAP_1205,
     desc="最終閲覧日時が30日以内のアカウント数")
_add("users.active30_delete_ads", "過去30日間の広告削除アクティブユーザー", "人", "snapshot", "revenue", "revenue", since=SNAP_1205)
_add("users.pv_total", "ユーザーPV累計", "回", "snapshot", "usage", "users", since=USAGE,
     desc="ログインユーザーのPV累計（無効アカウントを除く）。前日との差が日次PVの目安です。")
for _key, _label in (("users.bookmarks", "ブックマーク数"), ("users.bookmark_limit", "ブックマーク上限"),
                     ("users.history", "閲覧履歴件数"), ("users.history_limit", "閲覧履歴の表示上限"),
                     ("users.club_bookmarks", "クラブブックマーク数"), ("users.sub_accounts", "サブアカウント数"),
                     ("users.sub_accounts_limit", "サブアカウント上限")):
    _add(_key, f"{_label}の分布", "人", "snapshot", "usage", "users", total="none", dims=("n",), since=SNAP_1205,
         desc="過去30日間のアクティブユーザーを件数別に集計")
_add("users.bookmarks_at_limit", "ブックマーク上限到達ユーザー", "人", "snapshot", "usage", "users", since=SNAP_1205)
_add("users.history_at_limit", "閲覧履歴の表示上限到達ユーザー", "人", "snapshot", "usage", "users", since=SNAP_1205,
     desc="閲覧履歴が表示上限に達しているユーザー（上限拡張で表示件数が増える対象）")
_add("users.setting_on", "通知設定オンのユーザー", "人", "snapshot", "usage", "users", total="none", dims=("key",), since=SNAP_1205,
     desc="過去30日間のアクティブユーザーのうち各通知設定がオンの人数", values={"key": SETTING_KEYS})
_add("users.tutorial_done", "チュートリアル達成", "人", "snapshot", "usage", "users", total="none", dims=("key",), since=SNAP_1205,
     desc="チュートリアルミッション各項目を達成したユーザー数（無効アカウントを除く）", values={"key": TUTORIAL_KEYS})
_add("user.login", "ログイン", "回", "flow", "usage", "users", total="sum", dims=("lang", "platform"), since=LIVE_1206, hourly=True)
_add("user.register", "アカウント作成（プラットフォーム別）", "回", "flow", "usage", "users", total="sum", dims=("lang", "platform"), since=LIVE_1206,
     hourly=True, desc="アカウント作成処理が成功した回数（プラットフォーム別に計測）")
_add("push.devices", "プッシュ登録端末", "台", "snapshot", "usage", "users", total="sum", dims=("platform",), since=SNAP_1205)
_add("push.devices_active30", "過去30日間のアクティブ登録端末", "台", "snapshot", "usage", "users", total="sum", dims=("platform",), since=SNAP_1205)
_add("push.users", "プッシュ登録ユーザー", "人", "snapshot", "usage", "users", total="sum", dims=("platform",), since=SNAP_1205)

# ---------- アクセス（利用） ----------
_add("req.count", "リクエスト", "回", "flow", "usage", "access", total="sum",
     dims=("route", "platform", "lang", "auth", "bot"), since=LIVE_1206, hourly=True,
     desc="/ja・/en・/api/ja・/api/enのリクエスト数（フラグメント・ツールAPIを含む）",
     note="ボットはUAで判定されます（UAなしもボット扱い）。ルート名(none)は到達前の遮断または存在しないページです。")
_add("req.country", "国・地域", "回", "flow", "usage", "access", total="sum", dims=("country", "bot"), since=LIVE_1206, hourly=True,
     desc="Cloudflareの国コードヘッダーに基づく集計（XXは不明）")
_add("req.app_version", "アプリバージョン", "回", "flow", "usage", "access", total="sum", dims=("version", "platform"),
     since=LIVE_1206, hourly=True, desc="アプリからのリクエストをバージョン別に集計")
_add("req.blocked", "到達前に遮断したリクエスト", "回", "flow", "system", "system", total="sum", dims=("reason", "bot"),
     since=LIVE_1207, hourly=True, values={"reason": {"bot_page": "ボットによるプレイヤーページ等のアクセス", "integrity": "計測スクリプト確認",
                                                     "ip_header": "不正なIPヘッダー"}})
_add("search.count", "検索", "回", "flow", "usage", "access", total="sum", dims=("kind", "result", "opt"), since=LIVE_1206, hourly=True,
     values={"kind": {"player": "プレイヤー", "club": "クラブ"}, "result": {"hit": "ヒットあり", "zero": "0件", "timeout": "タイムアウト"},
             "opt": {"normal": "通常", "exact": "完全一致", "old": "旧名を含む"}})

# ---------- 機能（利用） ----------
_add("image.jobs", "画像生成", "件", "flow", "usage", "features", dims=("type", "platform", "lang", "ticket", "status"),
     since="2026-04-07から（DB集計）", desc="プロフィール画像生成のリクエスト件数",
     values={"type": IMAGE_TYPES, "status": {"completed": "完了", "failed": "失敗", "queued": "待機中", "processing": "処理中", "expired": "期限切れ"}})
_add("image.users", "画像生成ユーザー", "人", "distinct", "usage", "features", since="2026-04-07から（DB集計）",
     note="未ログインユーザーによる生成は含まれません")
_add("image.wait_seconds", "画像生成の待ち時間", "秒", "stat", "usage", "features", total="none", dims=("q",),
     since="2026-04-07から（DB集計）", desc="リクエスト作成から処理開始までの所要時間（完了分のみ）")
_add("image.process_seconds", "画像生成の処理時間", "秒", "stat", "usage", "features", total="none", dims=("q",),
     since="2026-04-07から（DB集計）", desc="処理開始から完了までの所要時間（完了分のみ）")
_add("feature.auto_track", "自動追跡の延長", "回", "flow", "usage", "features", total="sum", dims=("pay", "state"), since=LIVE_1207, hourly=True)
_add("feature.auto_track_days", "自動追跡の延長日数", "日", "flow", "usage", "features", total="sum", dims=("pay", "state"), since=LIVE_1207, hourly=True)
_add("feature.retention", "バトル履歴保存期間の延長", "回", "flow", "usage", "features", total="sum", dims=("pay",), since=LIVE_1207, hourly=True)
_add("feature.retention_months", "保存期間の延長月数", "か月", "flow", "usage", "features", total="sum", dims=("pay",), since=LIVE_1207, hourly=True)
_add("reward.claim", "報酬の受け取り", "回", "flow", "usage", "features", total="sum", dims=("key",), since=LIVE_1206, hourly=True,
     values={"key": REWARD_KEYS},
     desc="デイリー報酬・ミッション・リワード広告等の受取回数（ギフトコードはgiftcodeに集約）",
     note="リワード広告経由の受取回数は広告収益の目安になります")
_MISSION_NAMES = {m.key: m.ja for m in mission_catalog.MISSIONS.values()}
_MISSION_SLOTS = {"1": "見る", "2": "使う・参加する"}
_MISSION_SINCE = "新しいデイリーミッションの公開日から（DB集計）"
_MISSION_NOTE = "日付はUTC基準（朝9時区切り）です。達成と受け取りは翌日まで増えるため、直近の値は後から変わります。"
for _key, _label, _desc in (
    ("mission.assigned", "ミッションの割り当て", "その日に来た人に割り当てたデイリーミッション（日替わりの2つ）の件数"),
    ("mission.done", "ミッションの達成", "割り当てたデイリーミッションのうち、達成された件数"),
    ("mission.claimed", "ミッションの受け取り", "達成したデイリーミッションのうち、報酬が受け取られた件数"),
):
    _add(_key, _label, "件", "flow", "usage", "features", dims=("mission", "slot"), since=_MISSION_SINCE, note=_MISSION_NOTE, desc=_desc,
         values={"mission": _MISSION_NAMES, "slot": _MISSION_SLOTS})
_add("mission.users", "ミッションを達成したユーザー", "人", "distinct", "usage", "features", since=_MISSION_SINCE, note=_MISSION_NOTE)
_add("streak.users", "連続ログインの日数", "人", "snapshot", "usage", "features", total="none", dims=("days",), since="新しいデイリーミッションの公開日から",
     desc="前日に来たユーザーの連続ログイン日数の分布",
     values={"days": {"1": "1日", "2-6": "2〜6日", "7-13": "7〜13日", "14-29": "14〜29日", "30-99": "30〜99日", "100+": "100日以上"}})
_add("streak.milestone", "連続ログインのボーナス", "回", "flow", "usage", "features", total="sum", dims=("days",), hourly=True,
     since="新しいデイリーミッションの公開日から", desc="節目の日にボーナスを付与した回数")
_add("streak.restore", "連続ログインの復活", "回", "flow", "usage", "features", total="sum", dims=("missed",), hourly=True,
     since="新しいデイリーミッションの公開日から", desc="途切れた記録をトークンで復活した回数（内訳は休んだ日数）")
_SPEND_STEPS = {"1": "30トークン", "2": "100トークン", "3": "200トークン"}  # token_spend_service.STEPS とそろえる
for _key, _label, _desc in (
    ("token_spend.reached", "「トークンを使って獲得」の達成", "期間中の対象の消費が各段階に届いた回数"),
    ("token_spend.claimed", "「トークンを使って獲得」の受け取り", "各段階の報酬が受け取られた回数"),
):
    _add(_key, _label, "回", "flow", "usage", "features", total="sum", dims=("step",), hourly=True, since="初回の開催から", desc=_desc,
         values={"step": _SPEND_STEPS})
_add("push.send", "プッシュ送信", "回", "flow", "usage", "features", total="sum", dims=("kind", "platform", "result"), since=LIVE_1206, hourly=True)
_add("media.uploads", "画像アップロード", "件", "flow", "usage", "features", dims=("kind",), since="2026-10-30から（DB集計）")
_add("push.announcements", "お知らせプッシュ配信", "回", "flow", "usage", "features", since="2026-10-31から（DB集計）")
_add("push.announcement_sent", "お知らせプッシュ送信数", "通", "flow", "usage", "features", since="2026-10-31から（DB集計）")
_add("push.announcement_failed", "お知らせプッシュ失敗数", "通", "flow", "usage", "features", since="2026-10-31から（DB集計）")
_add("push.announcement_gone", "お知らせプッシュ無効端末数", "通", "flow", "usage", "features", since="2026-10-31から（DB集計）")
_add("account.player_events", "プレイヤーアカウント登録・変更", "回", "flow", "usage", "features", dims=("action",),
     since="2026-10-03から（DB集計）",
     values={"action": {"add_main": "メイン登録", "set_main": "メイン変更", "add_sub": "サブ追加", "set_sub": "サブ変更", "remove": "解除"}})

# ---------- 掲示板（掲示板・企画） ----------
_DB_0727 = "2025-07-27から（DB集計）"
_add("board.posts", "投稿", "件", "flow", "community", "board", dims=("type", "deleted"), since=_DB_0727,
     values={"type": POST_TYPES}, note="削除フラグは現在の状態です。大会種別は大会内スレッドを示します。")
_add("board.posters", "投稿ユーザー", "人", "distinct", "community", "board", total="sum", dims=("auth",), since=_DB_0727,
     desc="ログインユーザーはユーザーID、未ログインは匿名IDで重複除外した人数", note="自動作成されるテーマスレッドは含まれません")
_add("board.replied_24h", "24時間以内に返信が付いた投稿", "件", "flow", "community", "board", dims=("type",), since=_DB_0727,
     values={"type": POST_TYPES}, desc="投稿者以外から24時間以内に通常メッセージが付いた投稿数",
     note="募集はゲーム内招待リンクで完結する場合も多いため、返信率のみで成立可否は判断できません")
_add("board.first_reply_minutes", "初回返信までの時間", "分", "stat", "community", "board", total="none", dims=("type", "q"),
     since=_DB_0727, values={"type": POST_TYPES}, desc="24時間以内に返信が付いた投稿における初回返信までの時間の中央値")
_add("board.messages", "メッセージ", "件", "flow", "community", "board", dims=("thread", "kind", "deleted"), since=_DB_0727,
     values={"thread": POST_TYPES, "kind": {"message": "メッセージ", "token_gift": "トークンギフト",
                                           "tournament_system": "大会システムメッセージ", "warning": "警告"}})
_add("board.chatters", "メッセージ送信ユーザー", "人", "distinct", "community", "board", since=_DB_0727)
_add("board.reactions", "リアクション", "件", "flow", "community", "board", since="2025-07-28から（DB集計）",
     note="取り消されたリアクションはレコードが削除されるため、未取消分のみ集計されます")
_add("board.votes", "投稿のいいね", "件", "flow", "community", "board", dims=("vote",), since="2026-03-28から（DB集計）",
     note="取り消された評価はレコードが削除されるため、未取消分のみ集計されます")
_add("board.reposts", "リポスト", "回", "flow", "community", "board", since="2026-10-24から（DB集計）")
_add("board.repost_tokens", "リポスト消費トークン", "トークン", "flow", "economy", "economy", since="2026-10-24から（DB集計）")
_add("board.gifts", "トークンギフト", "回", "flow", "community", "board", since="2026-09-03から（DB集計）")
_add("board.gift_tokens", "ギフト送付トークン", "トークン", "flow", "economy", "economy", since="2026-09-03から（DB集計）")
_add("board.gift_fees", "ギフト手数料", "トークン", "flow", "economy", "economy", since="2026-09-03から（DB集計）")
_add("board.gift_givers", "ギフト送付ユーザー", "人", "distinct", "community", "board", since="2026-09-03から（DB集計）")
_add("board.posts_total", "投稿累計（削除を除く）", "件", "snapshot", "community", "board", dims=("type",), since=USAGE,
     values={"type": POST_TYPES})
_add("board.messages_total", "メッセージ累計（削除を除く）", "件", "snapshot", "community", "board", since=USAGE)
_add("board.reactions_total", "リアクション累計", "件", "snapshot", "community", "board", since=USAGE)
_add("moderation.reports", "通報", "件", "flow", "community", "board", dims=("category", "target"), since="2025-07-28から（DB集計）",
     values={"category": REPORT_CATEGORIES})
_add("moderation.blocks", "ブロック", "件", "flow", "community", "board", since="2025-08-31から（DB集計）",
     note="解除されたブロックはレコードが削除されるため、未解除分のみ集計されます")
_add("moderation.penalties", "ペナルティ", "件", "flow", "community", "board", dims=("kind",), since="2026-09-15から（DB集計）",
     values={"kind": {"penalty": "ペナルティ", "warning": "警告", "decay": "自動軽減"}})
_add("feedback.new", "フィードバック", "件", "flow", "community", "board", dims=("type", "platform", "lang"),
     since="2025-07-02から（DB集計）", note="プラットフォーム・言語は2026-10末から記録（それ以前は(none)）",
     values={"type": {"suggestion": "要望", "inquiry": "問い合わせ", "bug_report": "不具合", "message": "メッセージ"}})

# ---------- 企画・大会（掲示板・企画） ----------
_add("campaign.minigame_plays", "ミニゲームプレイ", "回", "flow", "community", "campaigns", dims=("method",),
     since="2026-07-20から（DB集計）", values={"method": {"ad": "広告", "token": "トークン"}}, note="管理者によるテストプレイは除外")
_add("campaign.minigame_players", "ミニゲームプレイユーザー", "人", "distinct", "community", "campaigns", since="2026-07-20から（DB集計）")
_add("campaign.minigame_tokens", "ミニゲーム消費トークン", "トークン", "flow", "economy", "economy", since="2026-07-20から（DB集計）")
_add("campaign.minigame_tickets", "ミニゲーム消費チケット", "枚", "flow", "economy", "economy", since="2026-07-20から（DB集計）")
_add("campaign.minigame_bonus", "ミニゲームボーナス受取", "回", "flow", "community", "campaigns", since="2026-11-10から（DB集計）")
_add("campaign.minigame_bonus_tokens", "ミニゲームボーナストークン", "トークン", "flow", "economy", "economy", since="2026-11-10から（DB集計）")
_add("minigame.play", "ミニゲームプレイ（経路別）", "回", "flow", "community", "campaigns", total="sum", dims=("method", "via"),
     since=LIVE_1206, hourly=True, values={"via": {"rewarded_ad": "リワード広告", "ticket": "チケット", "delete_ads": "広告削除", "token": "トークン"}})
_add("campaign.giveaway_entries", "事前応募型の応募（口数）", "口", "flow", "community", "campaigns", since="2026-11-04から（DB集計）",
     note="この指標のみ日付基準はUTCです")
_add("campaign.giveaway_entrants", "事前応募型の応募ユーザー", "人", "distinct", "community", "campaigns", since="2026-11-04から（DB集計）",
     note="日付基準はUTCです")
_add("campaign.giveaway_tokens", "事前応募型の消費トークン", "トークン", "flow", "economy", "economy", since="2026-11-04から（DB集計）",
     note="日付基準はUTCです")
_add("campaign.reward_link_claims", "特別報酬リンク受取", "回", "flow", "community", "campaigns", dims=("source",),
     since="2026-09-20から（DB集計）")
for _key, _label in (("tournament.created", "大会作成"), ("tournament.published", "大会公開"),
                     ("tournament.finished", "大会終了"), ("tournament.cancelled", "大会中止")):
    _add(_key, _label, "件", "flow", "community", "campaigns", dims=("format", "official"), since="2026-10-19から（DB集計）")
_add("tournament.entries", "大会エントリー", "件", "flow", "community", "campaigns", since="2026-10-19から（DB集計）")
_add("tournament.checkins", "大会チェックイン", "件", "flow", "community", "campaigns", since="2026-10-19から（DB集計）")
_add("tournament.tokens", "大会トークン取引", "トークン", "flow", "economy", "economy", dims=("kind",), since="2026-10-20から（DB集計）",
     values={"kind": {"deposit": "預け入れ", "payout": "支払い", "refund": "返金", "fee": "手数料"}})

# ---------- 経済（トークン経済） ----------
for _key, _label, _unit in (("token.in", "トークン発行", "トークン"), ("token.out", "トークン消費", "トークン"),
                            ("ticket.in", "チケット発行", "枚"), ("ticket.out", "チケット消費", "枚"),
                            ("elixir.in", "エリクサー発行", "エリクサー"), ("elixir.out", "エリクサー消費", "エリクサー")):
    _add(_key, _label, _unit, "flow", "economy", "economy", total="sum", dims=("reason",), since=LIVE_1206, hourly=True,
         values={"reason": TOKEN_REASONS}, note="トランザクション内で計測している箇所は、まれにロールバックされても件数が残ります")
_add("economy.balance", "残高合計", "", "snapshot", "economy", "economy", total="none", dims=("currency",), since=SNAP_1205)
_add("economy.holders", "保有ユーザー数", "人", "snapshot", "economy", "economy", total="none", dims=("currency",), since=SNAP_1205)
_add("economy.at_limit", "トークン上限到達ユーザー", "人", "snapshot", "economy", "economy", total="none", dims=("currency",), since=SNAP_1205)
_add("economy.balance_p50", "トークン残高の中央値", "トークン", "snapshot", "economy", "economy", total="none", dims=("currency",),
     since=SNAP_1205, desc="過去30日間のアクティブユーザーにおける中央値")
_add("economy.balance_p90", "トークン残高の90パーセンタイル", "トークン", "snapshot", "economy", "economy", total="none",
     dims=("currency",), since=SNAP_1205, desc="過去30日間のアクティブユーザーにおける90パーセンタイル")

# ---------- 売上 ----------
_add("purchase.events", "課金イベント", "件", "flow", "revenue", "revenue", dims=("product", "type"), since="2026-03-18から（DB集計）",
     values={"product": {"com.brawlinsights.remove_ads": "広告削除", "com.brawlinsights.support.tier1": "サポート1",
                         "com.brawlinsights.support.tier2": "サポート2", "com.brawlinsights.support.tier3": "サポート3"},
             "type": {"NON_RENEWING_PURCHASE": "購入", "TRANSFER": "移行"}},
     note="サンドボックス環境は除外されます")
_add("purchase.users", "課金ユーザー", "人", "distinct", "revenue", "revenue", since="2026-03-18から（DB集計）")

# ---------- データ収集（運用・システム） ----------
_PU = "2026-12-06 01:47から（それ以前はログのみ）"
for _key, _label, _unit, _kind in (
    ("player_update.n", "プレイヤーアップデート対象人数", "人", "flow"),
    ("player_update.new_battles", "新規取得バトル", "件", "flow"),
    ("player_update.new_none", "新規バトルなし", "人", "flow"),
    ("player_update.new_some", "新規バトルあり", "人", "flow"),
    ("player_update.new_all", "25件すべて新規（取得漏れの可能性）", "人", "flow"),
    ("player_update.errors", "プレイヤーアップデートエラー", "回", "flow"),
    ("player_update.seconds", "プレイヤーアップデート合計処理時間", "秒", "flow"),
    ("player_update.stage1", "段階1（バトルログのみ）", "人", "flow"),
    ("player_update.stage2", "段階2（プロフィール含む）", "人", "flow"),
    ("player_update.stage3", "段階3（外部API含む）", "人", "flow"),
):
    _add(_key, _label, _unit, _kind, "system", "collection", total="sum", dims=("group",), since=_PU, hourly=True)
_add("player_update.due", "プレイヤーアップデート待機数", "人", "gauge", "system", "collection", since=_PU, hourly=True,
     desc="次回確認時刻を過ぎて待機しているプレイヤー数（1時間ごとの値）")
_add("battles.saved", "保存バトル数", "件", "flow", "system", "collection", total="sum", dims=("type", "mode"), since=LIVE_1207,
     hourly=True, values={"type": BATTLE_TYPES}, note="プレイヤーアップデートとページ閲覧時の保存を合算")
_add("player.discovered", "新規発見プレイヤー", "人", "flow", "system", "collection", total="sum", dims=("source",), since=LIVE_1206,
     hourly=True, values={"source": {"view": "ページ閲覧", "bg": "バックグラウンド更新", "battle": "バトル参加者"}})
_add("api.call", "外部API呼び出し", "回", "flow", "system", "collection", total="sum", dims=("provider", "endpoint", "result"),
     since=LIVE_1206, hourly=True, note="マップ周期などAPIクライアントを経由しない公式API呼び出しは含まれません")
_add("api.latency", "外部API応答時間の分布", "回", "flow", "system", "collection", total="sum", dims=("provider", "bucket"),
     since=LIVE_1206, hourly=True, hidden=True)
_add("players.total", "プレイヤー数", "人", "snapshot", "system", "collection", since=USAGE, note=LARGE_COUNT_NOTE)
_add("players.viewed", "閲覧済みプレイヤー（レベル20以上）", "人", "snapshot", "system", "collection", since=USAGE, note=LARGE_COUNT_NOTE)
_add("players.auto_acquire", "自動取得対象プレイヤー（レベル30以上）", "人", "snapshot", "system", "collection", since=USAGE, note=LARGE_COUNT_NOTE)
_add("players.invalid", "無効プレイヤー", "人", "snapshot", "system", "collection", since=USAGE, note=LARGE_COUNT_NOTE)
_add("players.inactive", "非アクティブプレイヤー（レベル10）", "人", "snapshot", "system", "collection", since=USAGE, note=LARGE_COUNT_NOTE)
_add("player_logs.total", "プレイヤーログ数", "件", "snapshot", "system", "collection", since=USAGE, note=LARGE_COUNT_NOTE)
_add("battles.total_estimate", "バトル数（推計）", "件", "snapshot", "system", "collection", since=USAGE)
_add("clubs.total", "クラブ数", "件", "snapshot", "system", "collection", since=USAGE)

# ---------- システム（運用・システム） ----------
_add("req.server", "応答時間の分布（サーバー別）", "回", "flow", "system", "system", total="sum", dims=("server", "bucket"),
     since=LIVE_1206, hourly=True, hidden=True)
_add("req.latency", "応答時間の分布（ページ別）", "回", "flow", "system", "system", total="sum", dims=("route", "bucket"),
     since=LIVE_1206, hourly=True, hidden=True)
_add("req.error", "エラー", "回", "flow", "system", "system", total="sum", dims=("status", "route"),
     dim_labels={"status": "ステータス"}, since=LIVE_1206, hourly=True)
for _key, _label, _unit, _hidden in (
    ("host.load1", "負荷（1分）", "", False), ("host.load5", "負荷（5分）", "", False), ("host.load15", "負荷（15分）", "", False),
    ("host.cpus", "CPU数", "", True), ("host.mem_total_bytes", "総メモリ", "バイト", True),
    ("host.mem_available_bytes", "利用可能メモリ", "バイト", False), ("host.swap_total_bytes", "総スワップ", "バイト", True),
    ("host.swap_free_bytes", "空きスワップ", "バイト", False), ("host.disk_total_bytes", "総ディスク容量", "バイト", True),
    ("host.disk_used_bytes", "使用ディスク容量", "バイト", False),
):
    _add(_key, _label, _unit, "gauge", "system", "system", total="none", dims=("server",), since=LIVE_1206, hourly=True, hidden=_hidden)
for _key, _label, _unit, _kind in (
    ("db.size_bytes", "DB容量", "バイト", "gauge"), ("db.connections", "DB接続数", "", "gauge"),
    ("db.xact_commit_total", "DBコミット", "回", "cumulative"), ("db.xact_rollback_total", "DBロールバック", "回", "cumulative"),
    ("db.blks_read_total", "DBディスク読み込み", "ブロック", "cumulative"), ("db.blks_hit_total", "DBキャッシュヒット", "ブロック", "cumulative"),
    ("db.temp_files_total", "DB一時ファイル数", "個", "cumulative"), ("db.temp_bytes_total", "DB一時ファイル容量", "バイト", "cumulative"),
    ("db.deadlocks_total", "DBデッドロック", "回", "cumulative"),
    ("redis.used_memory", "Redisメモリ", "バイト", "gauge"), ("redis.used_memory_rss", "Redis実メモリ（RSS）", "バイト", "gauge"),
    ("redis.used_memory_peak", "Redisピークメモリ", "バイト", "gauge"), ("redis.connected_clients", "Redis接続数", "", "gauge"),
    ("redis.keys", "Redisキー数", "個", "gauge"), ("redis.instantaneous_ops_per_sec", "Redis処理数（毎秒）", "回", "gauge"),
    ("redis.keyspace_hits_total", "Redisヒット", "回", "cumulative"), ("redis.keyspace_misses_total", "Redisミス", "回", "cumulative"),
    ("redis.expired_keys_total", "Redis期限切れキー", "個", "cumulative"), ("redis.evicted_keys_total", "Redisエビクション数", "個", "cumulative"),
):
    _add(_key, _label, _unit, _kind, "system", "system", since=LIVE_1206, hourly=True,
         note="累計値は統計リセット（再起動等）からの積算です。グラフは前点との差分を表示します。" if _kind == "cumulative" else "")
_add("db.connections_by_state", "DB接続数（状態別）", "", "gauge", "system", "system", total="sum", dims=("state",), since=LIVE_1206, hourly=True,
     values={"state": {"active": "実行中", "idle": "待機", "idle in transaction": "トランザクション内待機", "unknown": "不明"}})
_add("db.table_bytes", "テーブル容量", "バイト", "snapshot", "system", "system", total="sum", dims=("table",), since=SNAP_1205,
     note="10MB以上のテーブルのみ")
_add("db.table_rows", "テーブル行数（推計）", "行", "snapshot", "system", "system", total="sum", dims=("table",), since=SNAP_1205)
_add("worker.runs", "ワーカータスク実行回数", "回", "flow", "system", "system", dims=("task", "status"), since="2026-08-28から（DB集計）",
     note="日次タスクのみ集計されます（短周期・常駐タスクは対象外）")
_add("worker.seconds", "ワーカータスク実行時間", "秒", "flow", "system", "system", dims=("task",), since="2026-08-28から（DB集計）")

# ---------- 計算で出す指標 ----------
_add("calc.dau_mau", "DAU/MAU（定着度）", "%", "ratio", "usage", "users", total="row", since="MAUのデータ蓄積後",
     desc="MAUのうち当日に閲覧したユーザーの割合", derive={"op": "ratio", "num": "users.dau", "den": "users.mau"})
_add("calc.active_delete_ads", "アクティブユーザーにおける広告削除率", "%", "ratio", "revenue", "revenue", since=SNAP_1205,
     derive={"op": "ratio", "num": "users.active30_delete_ads", "den": "users.active30"})
_add("calc.reply_rate", "24時間以内の返信率", "%", "ratio", "community", "board", dims=("type",), since=_DB_0727, values={"type": POST_TYPES},
     desc="当日投稿のうち投稿者以外から24時間以内に返信が付いた割合（削除済みを含む）",
     derive={"op": "ratio", "num": "board.replied_24h", "den": "board.posts"})
_add("calc.mission_done_rate", "ミッションの達成率", "%", "ratio", "usage", "features", dims=("mission", "slot"), since=_MISSION_SINCE,
     values={"mission": _MISSION_NAMES, "slot": _MISSION_SLOTS}, note=_MISSION_NOTE,
     desc="割り当てたデイリーミッションのうち達成された割合", derive={"op": "ratio", "num": "mission.done", "den": "mission.assigned"})
_add("calc.error_rate", "エラー率", "%", "ratio", "system", "system", since=LIVE_1206, hourly=True,
     desc="全リクエストにおける4xx・5xxの割合（ボットを含む）", derive={"op": "ratio", "num": "req.error", "den": "req.count"})
_add("calc.latency", "応答時間", "ミリ秒", "stat", "system", "system", total="none", dims=("q", "server"), since=LIVE_1206, hourly=True,
     desc="応答時間区分の件数から線形補間で算出したp50・p95の目安値", values={"q": {"p50": "中央値", "p95": "95パーセンタイル"}},
     derive={"op": "latency", "base": "req.server", "by": "server"})
_add("calc.route_latency", "ページ別応答時間", "ミリ秒", "stat", "system", "system", total="none", dims=("q", "route"), since=LIVE_1206,
     hourly=True, derive={"op": "latency", "base": "req.latency", "by": "route"})
_add("calc.api_latency", "外部API応答時間", "ミリ秒", "stat", "system", "collection", total="none", dims=("q", "provider"),
     since=LIVE_1206, hourly=True, derive={"op": "latency", "base": "api.latency", "by": "provider"})

# 実測とは対象経路が異なるため、復元結果を専用の系列として登録する。
LOG_START = datetime.date(2025, 7, 4)
LOG_END = datetime.date(2026, 12, 5)
LOG_SINCE = f"{LOG_START}〜{LOG_END}の復元済みの日のみ"
LOG_NOTE = "日英のアクセスログに残る範囲のみ。実測とは対象経路が異なります。"
LOG_VALUES = {
    "route": {"(unknown)": "不明なページ"},
    "auth": {"unobserved": "未観測"},
    "platform": {"unobserved": "未観測", "unknown": "不明"},
    "bot": {"unknown": "判定不能", "0": "ボット判定なし"},
    "server": {"parent": "親", "child": "子"},
    "origin": {"none": "参照元なし", "internal": "サイト内", "invalid": "解析不能", "other": "その他の外部サイト",
               "google": "Google", "yahoo": "Yahoo!", "bing": "Bing", "youtube": "YouTube",
               "x": "X", "discord": "Discord"},
}
for _key, _label, _desc in (
    ("requests", "リクエスト", "日英の経路へのリクエスト数（ボットを含む）"),
    ("pageviews", "ページPV", "既知の画面へのGETで2xxを返した回数（ボットを含む）"),
):
    _add("log." + _key, _label + "（ログ復元）", "回", "flow", "usage", "access", total="sum",
         dims=("route", "platform", "lang", "auth", "bot"), values=LOG_VALUES, since=LOG_SINCE, desc=_desc,
         note=LOG_NOTE + " 7/10以前のログイン状態と端末記録開始前の端末は未観測です。短縮されたUAではボットを判定できない場合があります。")
_add("log.referrer", "参照元（ログ復元）", "回", "flow", "usage", "access", total="sum",
     dims=("origin",), dim_labels={"origin": "参照元"}, values=LOG_VALUES, since="2025-07-11〜2026-12-05の復元済みの日のみ",
     desc="ページPVの参照元別件数", note="参照元なしには参照元が送信されなかった場合も含まれます。")
_add("log.players_viewed", "閲覧されたプレイヤー（ログ復元）", "件", "distinct", "usage", "access",
     since="2025-07-11〜2026-12-05の復元済みの日のみ", desc="プロフィール・バトル履歴・推移で閲覧されたタグの1日あたりの重複除外数",
     note="週・月は記録のある日の日平均です。取得の成功や実在は保証されません。")
for _key, _label, _dims in (
    ("latency", "応答時間の分布（ページ別）", ("route", "bucket")),
    ("server", "応答時間の分布（サーバー別）", ("server", "bucket")),
    ("status_count", "HTTP応答数", ("route",)),
    ("errors", "HTTPエラー", ("route", "status")),
):
    _add("log." + _key, _label + "（ログ復元）", "回", "flow", "system", "system", total="sum",
         dims=_dims, values=LOG_VALUES, since=LOG_SINCE, hidden=_key != "errors", note=LOG_NOTE)
_add("log.error_rate", "HTTPエラー率（ログ復元）", "%", "ratio", "system", "system",
     dims=("route",), values=LOG_VALUES, since=LOG_SINCE, desc="復元したHTTP応答に占める4xx・5xxの割合",
     note=LOG_NOTE, derive={"op": "ratio", "num": "log.errors", "den": "log.status_count"})
for _key, _label, _base, _dim in (
    ("response_time", "応答時間", "server", "server"),
    ("route_time", "ページ別応答時間", "latency", "route"),
):
    _add("log." + _key, _label + "（ログ復元）", "ミリ秒", "stat", "system", "system", total="none",
         dims=("q", _dim), values=LOG_VALUES, since=LOG_SINCE, desc="復元した応答時間の分布から求めた分位の概算",
         note=LOG_NOTE + " 内訳別の既定値は95パーセンタイルです。",
         derive={"op": "latency", "base": "log." + _base, "by": _dim})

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
        "log_range": {"from": str(LOG_START), "to": str(LOG_END)} if categories & {"usage", "system"} else None,
        "metrics": [m.as_dict() for m in METRICS.values() if m.category in categories],
    }
