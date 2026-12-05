"""add admin stats tables

管理者向け統計の刷新（docs/plans/admin_stats_plan_2026-12-06.md 10.1・12.2）の表を足す。
stats_daily（日ごと）・stats_hourly（1時間ごと・90日）・stats_annotations（注釈）・user_activity_daily（DAU の元）・
stats_batches（Redis から取り分けて書いたまとまりの記録。二重に足さないため）。
どれも新しい空の表で、ほかの表への外部キーも置かないので、既存の表のロックは取らない。

Revision ID: a7c3e9d1f2b4
Revises: 3dab75401b11
Create Date: 2026-12-06 02:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a7c3e9d1f2b4'
down_revision: Union[str, Sequence[str], None] = '3dab75401b11'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'stats_daily',
        sa.Column('date', sa.Date(), nullable=False),
        sa.Column('metric', sa.Text(), nullable=False),
        sa.Column('dims', sa.Text(), server_default='', nullable=False),
        sa.Column('value', sa.Float(), nullable=False),
        sa.Column('source', sa.Text(), server_default='live', nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('date', 'metric', 'dims', name='pk_stats_daily'),
    )
    op.create_index('ix_stats_daily_metric_date', 'stats_daily', ['metric', 'date'], unique=False)

    op.create_table(
        'stats_hourly',
        sa.Column('hour', sa.DateTime(timezone=True), nullable=False),
        sa.Column('metric', sa.Text(), nullable=False),
        sa.Column('dims', sa.Text(), server_default='', nullable=False),
        sa.Column('value', sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint('hour', 'metric', 'dims', name='pk_stats_hourly'),
    )
    op.create_index('ix_stats_hourly_metric_hour', 'stats_hourly', ['metric', 'hour'], unique=False)

    op.create_table(
        'stats_annotations',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('start_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('end_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('kind', sa.Text(), nullable=False),
        sa.Column('title', sa.Text(), nullable=False),
        sa.Column('detail', sa.Text(), nullable=True),
        sa.Column('source', sa.Text(), server_default='manual', nullable=False),
        sa.Column('ref', sa.Text(), nullable=True),
        sa.Column('created_by', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('ref'),
    )
    op.create_index('ix_stats_annotations_start_at', 'stats_annotations', ['start_at'], unique=False)

    op.create_table(
        'user_activity_daily',
        sa.Column('date', sa.Date(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('pv', sa.Integer(), server_default='0', nullable=False),
        sa.Column('platforms', sa.SmallInteger(), server_default='0', nullable=False),
        sa.PrimaryKeyConstraint('date', 'user_id', name='pk_user_activity_daily'),
    )
    op.create_index('ix_user_activity_daily_user_id_date', 'user_activity_daily', ['user_id', 'date'], unique=False)

    op.create_table(
        'stats_batches',
        sa.Column('batch', sa.Text(), nullable=False),
        sa.Column('kind', sa.Text(), nullable=False),
        sa.Column('processed_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('batch'),
    )
    op.create_index('ix_stats_batches_processed_at', 'stats_batches', ['processed_at'], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('ix_stats_batches_processed_at', table_name='stats_batches')
    op.drop_table('stats_batches')
    op.drop_index('ix_user_activity_daily_user_id_date', table_name='user_activity_daily')
    op.drop_table('user_activity_daily')
    op.drop_index('ix_stats_annotations_start_at', table_name='stats_annotations')
    op.drop_table('stats_annotations')
    op.drop_index('ix_stats_hourly_metric_hour', table_name='stats_hourly')
    op.drop_table('stats_hourly')
    op.drop_index('ix_stats_daily_metric_date', table_name='stats_daily')
    op.drop_table('stats_daily')
