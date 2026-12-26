"""連続ログインの日数・ボーナス・復活（docs/plans/mission_plan_2026-12-26.md 4章）。

- 日はデイリーミッションと同じ UTC の日付（日本時間の朝9時で切り替わる）。
- 節目の日は、通常日の5トークンがボーナスの額に置き換わる（上乗せではない）。どちらも自動で付与する。
- 記録が途切れても、休んだ日が3日以内・7日以上の記録なら、戻った日の翌日の終わりまでトークンで復活できる。
- サーバー障害などの日（login_free_days）は、来ていなくても休んだことにしない。登録より先に来て途切れた記録も、
  次に来たとき・アカウントタブを開いたときに自動でつなげる（無料。7日未満の記録・期限の後でも）。
- 所持上限で付与できなかった日は、その日のうちに上限を下回れば付与し直す。
- 記録がまだない人は、初めて来たときに user_activity_daily（2025-07-11 から）の利用日を引き継ぐ。
- 公開するまでは settings.MISSION_RENEWAL_ENABLED が False で、main.py が今の毎日ログイン（5トークン）を付与する。
"""
from __future__ import annotations

import datetime
import time
from dataclasses import dataclass
from typing import Any

import asyncpg

from app.core.cache import delete_cache
from app.core.logger import logger
from app.services import main_account_reward_service, stats_collector
from app.services.mission_service import mission_day

DAILY_REWARD = 5
RESTORE_COST = 30  # 復活に使うトークン（休んだ1日につき）
RESTORE_MAX_MISSED = 3
RESTORE_MIN_DAYS = 7  # これより短い記録は復活の対象にしない
LIMIT = "limit"  # reward_status: 所持上限で付与できなかった（同じ日のうちは付与し直す）

# [この部分は公開用リポジトリでは非公開にされています]
