"""ユーザー名の規則（登録・名前の変更・入力中の判定で共通）。

- clean_username: 保存する名前に整える（エラーにせず直す）。前後の空白・見えない文字・制御文字を取り除き、空白の連続を1つにまとめる。
- username_key: 「同じ名前」かを比べるための形（users.name_key）。全角・半角（NFKC）と大文字・小文字をそろえる。
  カタカナとひらがなは別の名前のまま。既存の名前（整える前のもの）にもそのまま使える（中で clean_username を通す）。
- check_username: 使えない名前かどうか（DB を読まないもの）。重複は user_service.is_user_name_used で最後に確かめる。

既存の名前はそのまま残し、ログインは完全一致のまま。ここを変えたら、users.name_key を埋め直すマイグレーションが要る。
"""
from __future__ import annotations

import re
import unicodedata

from app.core.ng_words import NG_WORDS

USERNAME_MIN_LENGTH = 2
USERNAME_MAX_LENGTH = 32
USERNAME_INPUT_MAX_LENGTH = 200  # 整える前の入力の上限（見えない文字を含んでも、整えたあとで32文字以内なら通すため）

# 空白に見える文字（空白として扱う）: ハングルの埋め字・点字の空白
_BLANK_LIKE = frozenset({0x3164, 0x2800, 0x115F, 0x1160, 0xFFA0})
_ZWJ = 0x200D
_TAG_CHARS = range(0xE0020, 0xE0080)  # 旗の絵文字（🏴󠁧󠁢󠁥󠁮󠁧󠁿）の部品
_VARIATION_SELECTORS = (range(0xFE00, 0xFE10), range(0xE0100, 0xE01F0))
_WHITESPACE_RUN_RE = re.compile(r"\s{2,}")


def _is_variation_selector(cp: int) -> bool:
    return any(cp in r for r in _VARIATION_SELECTORS)


def clean_username(name: str) -> str:
    """保存する名前に整える。見えない文字は本人にも見えず直しようがないので、エラーにせず取り除く。
    絵文字の部品（絵文字の間の ZWJ・異体字セレクタ・旗のタグ文字）は残す。全角の空白は残す（連続は1つに）。"""
    chars: list[str] = []
    text = name or ""
    for i, ch in enumerate(text):
        cp = ord(ch)
        if cp in _BLANK_LIKE or (ch.isspace() and ch != "　"):
            chars.append(" ")
        elif ch == "　":
            chars.append(ch)
        elif cp == _ZWJ:
            # 絵文字をつなぐときだけ残す（すぐ後が絵文字・記号）。文字の間に挟んだものは取り除く
            nxt = text[i + 1] if i + 1 < len(text) else ""
            if nxt and unicodedata.category(nxt) == "So":
                chars.append(ch)
        elif cp in _TAG_CHARS:
            chars.append(ch)
        elif unicodedata.category(ch) in ("Cc", "Cf"):
            continue  # 制御文字・ゼロ幅スペース・文字の向きを変える文字など
        else:
            chars.append(ch)
    cleaned = "".join(chars)
    cleaned = _WHITESPACE_RUN_RE.sub(lambda m: m.group(0)[0], cleaned)
    return cleaned.strip()


def username_key(name: str) -> str:
    """「同じ名前」かを比べるための形。整えた名前を NFKC にし、絵文字の部品を除き、小文字にして空白をそろえる。
    例: Tom・tom・Ｔｏｍ・𝓣𝓸𝓶・「tom 」はどれも「tom」。"""
    text = unicodedata.normalize("NFKC", clean_username(name))
    text = "".join(
        ch for ch in text
        if not (ord(ch) == _ZWJ or ord(ch) in _TAG_CHARS or _is_variation_selector(ord(ch)) or unicodedata.category(ch) in ("Cc", "Cf"))
    )
    text = re.sub(r"\s+", " ", text.lower())
    return text.strip()


def _compact(key: str) -> str:
    """文字と数字だけにする（運営などを名乗る名前・NGワードの判定用）。「【公式】」「運営！」「死・ね」も中身で比べる。"""
    return "".join(ch for ch in key if unicodedata.category(ch)[0] in "LNM")


# 運営などを名乗る名前（記号・空白を除いて完全一致）。管理者（is_admin）は使える
_RESERVED_EXACT = frozenset(_compact(username_key(w)) for w in (
    "運営", "公式", "管理者", "管理人", "運営チーム", "公式運営",
    "admin", "administrator", "official", "staff", "スタッフ", "moderator", "Supercell",
))
# サービス名は含むだけで使えない（「Brawl Insights運営」「BrawlInsights公式」など）
_RESERVED_CONTAINS = tuple(_compact(username_key(w)) for w in ("Brawl Insights",))
_NG_WORDS_COMPACT = tuple(w for w in (_compact(username_key(w)) for w in NG_WORDS) if w)

# メールアドレスの形（名前の中にあれば。空白を除いて比べる）と、「@」のすぐ後によく使われるメールのドメイン名
_EMAIL_RE = re.compile(r"[a-z0-9._%+\-]+@[a-z0-9\-]+(?:\.[a-z0-9\-]+)*\.[a-z]{2,}")
_MAIL_DOMAIN_RE = re.compile(
    r"@(?:gmail|googlemail|icloud|yahoo|ymail|outlook|hotmail|aol|protonmail|proton|docomo|ezweb|i\.softbank|softbank)(?![a-z0-9])"
)


def looks_like_email(key: str) -> bool:
    text = key.replace(" ", "")
    return bool(_EMAIL_RE.search(text) or _MAIL_DOMAIN_RE.search(text))


def check_username(cleaned: str, *, allow_reserved: bool = False) -> str | None:
    """使えない名前ならエラーの種類を返す（DB は読まない）。cleaned は clean_username を通したもの。
    種類: too_short / too_long / numeric / at_start / email / unavailable"""
    key = username_key(cleaned)
    if len(cleaned) < USERNAME_MIN_LENGTH or len(key) < USERNAME_MIN_LENGTH:
        return "too_short"
    if len(cleaned) > USERNAME_MAX_LENGTH:
        return "too_long"
    if key.replace(" ", "").isdecimal():
        return "numeric"  # ユーザーIDと見分けにくい
    if key[:1] == "@":
        return "at_start"  # 全角の「＠」も NFKC で「@」になる
    if looks_like_email(key):
        return "email"
    compact = _compact(key)
    if any(w in compact for w in _NG_WORDS_COMPACT):
        return "unavailable"
    if not allow_reserved and (compact in _RESERVED_EXACT or any(w in compact for w in _RESERVED_CONTAINS)):
        return "unavailable"
    return None


_MESSAGES = {
    "too_short": ("ユーザー名は2文字以上で入力してください", "Username must be at least 2 characters"),
    "too_long": ("ユーザー名は32文字以下で入力してください", "Username must be 32 characters or less"),
    "numeric": ("数字のみのユーザー名は使用できません", "Usernames can't be numbers only"),
    "at_start": ("「@」から始まるユーザー名は使用できません", "Usernames can't start with \"@\""),
    "email": ("ユーザー名は公開されます。メールアドレスは使用できません。", "Usernames are public. Email addresses can't be used."),
    "unavailable": ("このユーザー名は使用できません", "This username can't be used"),
    "taken": ("このユーザー名は使用されています", "This username is already taken"),
}


def username_error_message(code: str, lang: str) -> str:
    ja, en = _MESSAGES.get(code, _MESSAGES["unavailable"])
    return ja if lang == "ja" else en
