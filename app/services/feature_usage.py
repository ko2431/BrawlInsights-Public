"""ユーザーが、どの機能を直近30日のどの日に使ったかの記録（docs/plans/mission_plan_2026-12-26.md 10.4）。

デイリーミッションの出し分け（あまり使っていない機能を出しやすくする）に使う。

- 記録するのは「機能の名前」と「日」だけで、どのプレイヤー・投稿を見たかは残さない。
- note_request は計測のミドルウェア（core/stats_middleware.py）から、応答の後に呼ぶ。プロセスのメモリに足すだけ（I/O なし）。
- Redis へは統計のカウンターと一緒にまとめて送り（flush）、DB へは5分ごとの user_view_sync で書く（sync_to_db）。
- 日はデイリーミッションと同じ UTC の日付（日本時間の朝9時で切り替わる）。
- 投稿・発言・いいね・画像の生成・プレゼント企画への参加は、それぞれのテーブルから分かるのでここでは記録しない。
"""
from __future__ import annotations

import asyncio
import datetime
from typing import Any
from urllib.parse import parse_qs

import asyncpg

from app.core.cache import get_redis, is_transient_redis_error, log_transient_redis_warning
from app.core.logger import logger
from app.services import stats_collector

USAGE_KEY = "user:features:{}"  # UTC の日ごとのハッシュ。フィールドは「ユーザーID:機能」
PENDING_KEY = "user:feature_batches"  # 取り分けて、まだ DB に書き終えていないまとまり
USAGE_TTL_SECONDS = 4 * 24 * 60 * 60
WINDOW_DAYS = 30  # days のビット数
KEEP_DAYS = 60  # 最後に使った日からこの日数を過ぎた行は消す（「使ったことがない」と同じ扱いになるため）
DAYS_TO_CLAIM = 3  # 今日・昨日・一昨日（worker が少し止まっていても拾えるように）
MAX_BUFFER = 50_000  # Redis に送れない間に、メモリにためる上限
SYNC_CHUNK = 2000

# [この部分は公開用リポジトリでは非公開にされています]
