"""URL の言語コードの確認。"""
from fastapi import HTTPException

SUPPORTED_LANGS = ("ja", "en")


async def require_supported_lang(lang: str) -> None:
    """対応外の言語コードの URL を404にする。APIRouter の dependencies に付ける（DB接続などより先に実行される）。"""
    if lang not in SUPPORTED_LANGS:
        raise HTTPException(status_code=404, detail="Unsupported language.")
