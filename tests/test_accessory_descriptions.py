"""アクセサリーの説明文に含まれるゲーム内の色指定タグ（<c00cc00>…</c>）の扱いを検証する。"""

from app.core.templating import bold_numbers
from app.services import bsinfoapi
from app.utils.utils import strip_game_color_tags


def test_strip_game_color_tags():
    assert strip_game_color_tags("HPが<c00cc00>60％</c>以下") == "HPが60％以下"
    assert strip_game_color_tags("<ccc0000>20%</c> less") == "20% less"
    assert strip_game_color_tags("<c2>赤</c>と<cff00ff00>緑</c>") == "赤と緑"
    # 色指定ではないものは残す
    assert strip_game_color_tags("<cool> <b>x</b>") == "<cool> <b>x</b>"
    assert strip_game_color_tags("") == ""
    assert strip_game_color_tags(None) is None


def test_bold_numbers_strips_tags_and_escapes():
    assert str(bold_numbers("チームメイトを<c00cc00>1600</c>回復")) == "チームメイトを<b>1600</b>回復"
    assert str(bold_numbers("Deal <c00cc00>15</c>% EXTRA DAMAGE below <c00cc00>50%</c>")) == (
        "Deal <b>15%</b> EXTRA DAMAGE below <b>50%</b>"
    )
    # 外部APIの文字列はエスケープする（実体参照の数字を太字にしない）
    assert str(bold_numbers("Byron&#39;s <x>1</x>")) == "Byron&#39;s &lt;x&gt;<b>1</b>&lt;/x&gt;"
    assert bold_numbers("") == ""
    assert bold_numbers(None) == ""


def test_merge_accessory_lists_strips_tags():
    merged = bsinfoapi._merge_brawler_accessory_lists(
        response_en={"brawler": {"starPowers": [{"id": 1, "name": "A", "desc": "Heal <c00cc00>540</c> HP"}]}},
        response_ja={"brawler": {"starPowers": [
            {"id": 1, "name": "あ", "desc": "HPが<c00cc00>540</c>回復", "buddy_desc": "<c00cc00>2</c>秒"},
        ]}},
        list_key="starPowers",
        include_cooldown=False,
        include_use_rate=False,
    )
    assert merged["1"]["description_ja"] == "HPが540回復"
    assert merged["1"]["description_en"] == "Heal 540 HP"
    assert merged["1"]["buddy_description_ja"] == "2秒"
    assert merged["1"]["buddy_description_en"] is None


def test_merge_gear_strips_tags():
    merged = bsinfoapi._merge_gear_responses(
        response_en={"item": {"id": 62000004, "name": "Shield", "desc": "Gain extra <c00cc00>900</c> HEALTH"}},
        response_ja=None,
    )
    assert merged["description_en"] == "Gain extra 900 HEALTH"


# [この部分は公開用リポジトリでは非公開にされています]
