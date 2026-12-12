"""統計閲覧用トークンの管理テーブルを追加

Revision ID: 095255f33f21
Revises: ae8ac40e62a8
Create Date: 2026-12-13 03:25:08.041488

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# [この部分は公開用リポジトリでは非公開にされています]
