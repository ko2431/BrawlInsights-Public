"""ユーザー名の規則（app/core/username_rules.py）のテスト。例は本番の名前の傾向（2026-12-08 の調査）から。"""
import pytest

from app.core.username_rules import check_username, clean_username, username_error_message, username_key


@pytest.mark.parametrize("raw, cleaned", [
    (" tom ", "tom"),
    ("To​m", "Tom"),  # ゼロ幅スペース
    ("iam  sota", "iam sota"),
    ("ブ　ロ　ス　タ", "ブ　ロ　ス　タ"),  # 全角の空白1つは残す
    ("ブ　　ロ", "ブ　ロ"),
    ("ブロスタㅤㅤㅤ", "ブロスタ"),  # ハングルの埋め字は空白として扱う
    ("ㅤㅤ", ""),
    ("‎‎", ""),
    ("⠀⠀ ⠀ ⠀", ""),
    ("kazu❤️‍🔥", "kazu❤️‍🔥"),  # 絵文字の間の ZWJ は残す
    ("りゆ(⁠・⁠o⁠・⁠)", "りゆ(・o・)"),  # iOS の顔文字キーボードが入れる U+2060
    ("ライト‪✝︎", "ライト✝︎"),
    ("a\x8d\x81b", "ab"),
])
def test_clean_username(raw, cleaned):
    assert clean_username(raw) == cleaned


@pytest.mark.parametrize("name", ["Tom", "tom", "TOM", "Ｔｏｍ", "𝓣𝓸𝓶", " tom ", "To​m", "tom️"])
def test_username_key_same(name):
    assert username_key(name) == "tom"


def test_username_key_keeps_kana_distinct():
    assert username_key("トム") != username_key("とむ")
    assert username_key("iam  sota") == username_key("IAM SOTA")


@pytest.mark.parametrize("name, code", [
    ("a", "too_short"),
    ("☺︎", "too_short"),  # 異体字セレクタを除くと1文字
    ("a" * 33, "too_long"),
    ("1234", "numeric"),
    ("１２３４", "numeric"),
    ("12 34", "numeric"),
    ("@Tyrol", "at_start"),
    ("＠伴侶", "at_start"),
    ("xxx@gmail.com", "email"),
    ("XXX＠GMAIL．COM", "email"),
    ("y.m.k3212@icloud.comこうた", "email"),
    ("shotmn5125@gmail.com2", "email"),
    ("daito@icloud", "email"),
    ("i.hazuki@Gmail .com", "email"),
    ("死ね", "unavailable"),
    ("死・ね", "unavailable"),
    ("野獣先輩114514", "unavailable"),
    ("運営", "unavailable"),
    ("【公式】", "unavailable"),
    ("運営！", "unavailable"),
    ("ADMIN", "unavailable"),
    ("Supercell", "unavailable"),
    ("Brawl_Insights", "unavailable"),
    ("BrawlInsights公式", "unavailable"),
    ("Nathanbrawlinsights", "unavailable"),
])
def test_check_username_rejects(name, code):
    assert check_username(clean_username(name)) == code


@pytest.mark.parametrize("name", [
    "Tom", "あこ姐@ARK", "みるく@", "G@me", "#1234", "1234a", "B-BASE運営", "Faker【公式】", "adminharu",
    "supercellの豚汁", "ブ　ロ　ス　タ", "kazu❤️‍🔥", "🏴󠁧󠁢󠁳󠁣󠁴󠁿の人", "a" * 32,
])
def test_check_username_accepts(name):
    assert check_username(clean_username(name)) is None


def test_admin_can_use_reserved_but_not_ng_words():
    assert check_username("運営", allow_reserved=True) is None
    assert check_username("Brawl Insights", allow_reserved=True) is None
    assert check_username("死ね", allow_reserved=True) == "unavailable"
    assert check_username("1234", allow_reserved=True) == "numeric"


def test_error_messages():
    assert username_error_message("taken", "ja") == "このユーザー名は使用されています"
    assert username_error_message("email", "ja") == "ユーザー名は公開されます。メールアドレスは使用できません。"
    assert username_error_message("numeric", "en") == "Usernames can't be numbers only"
