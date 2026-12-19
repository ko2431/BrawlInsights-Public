"""キャラクターのタイプ。定義の順序を全画面の表示順に使う。"""
from typing import Any

import asyncpg

from app.core.cache import get_cache, set_cache

CLASSES = {
    90000000: ("タンク", "Tank"),
    90000001: ("アサシン", "Assassin"),
    90000002: ("サポート", "Support"),
    90000003: ("コントローラー", "Controller"),
    90000004: ("アタッカー", "Damage Dealer"),
    90000005: ("スナイパー", "Marksman"),
    90000006: ("グレネーディア", "Artillery"),
}
CLASS_CACHE = "brawlers:classes:v1"


def class_name(cid: int | None, lang: str) -> str:
    ja, en = CLASSES.get(cid, ("未設定", "Unassigned"))
    return ja if lang == "ja" else en


async def class_map(db: asyncpg.Connection) -> dict[str, int]:
    """個人データや統計キャッシュには複製せず、表示時に一括で対応付ける。"""
    mapping = await get_cache(CLASS_CACHE)
    if mapping is None:
        rows = await db.fetch("SELECT id, class_id FROM brawlers WHERE class_id IS NOT NULL")
        mapping = {str(r["id"]): r["class_id"] for r in rows if r["class_id"] in CLASSES}
        await set_cache(CLASS_CACHE, mapping, ttl=600)
    return mapping


async def sort_by_class(brawlers: list[Any], db: asyncpg.Connection) -> None:
    mapping = await class_map(db)
    order = {cid: i for i, cid in enumerate(CLASSES)}

    def brawler_id(b):
        return b.id if hasattr(b, "id") else b.brawler_id

    for b in brawlers:
        b.class_id = mapping.get(str(brawler_id(b)))
    brawlers.sort(key=lambda b: (order.get(b.class_id, len(order)), b.rarity or 99, brawler_id(b)))
