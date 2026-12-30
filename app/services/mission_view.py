"""アカウントタブに出すデイリーミッション・連続ログインの表示の準備（docs/plans/mission_plan_2026-12-26.md 7章）。"""
from __future__ import annotations

import datetime
import math
from typing import Any

import asyncpg
from fastapi import Request

from app.services import login_streak, mission_service, token_spend_service
from app.services import mission_catalog as catalog

# [この部分は公開用リポジトリでは非公開にされています]
