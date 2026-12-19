"""add_tournament_host_absences

大会開催ツールの、運営のチェックインをしなかった主催者への対応（docs/plans/tournament_plan_2026-10-03.md の 13.22・D73）。
主催者の欠席の記録（tournament_host_absences）と、チェックインの締切の前の運営のチェックインの再通知の時刻
（tournaments.staff_reminded_at）を足す。欠席は、適用の後に開始した大会から数える（さかのぼらない。HA13）。

Revision ID: c4e7a91d2f60
Revises: 095255f33f21
Create Date: 2026-12-17 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'c4e7a91d2f60'
down_revision: Union[str, Sequence[str], None] = '095255f33f21'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.create_table(
        'tournament_host_absences',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('tournament_id', sa.Integer(), nullable=False),
        sa.Column('host_user_id', sa.Integer(), nullable=False),
        sa.Column('kind', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('notified_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('acknowledged_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('reason', sa.Text(), nullable=True),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('waived_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('waived_by_user_id', sa.Integer(), nullable=True),
        sa.Column('lifted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('lifted_by_user_id', sa.Integer(), nullable=True),
        sa.CheckConstraint("kind IN ('no_checkin', 'cancelled_no_staff')", name='ck_tournament_host_absences_kind'),
        sa.CheckConstraint("reason IS NULL OR reason IN ('forgot', 'urgent', 'trouble', 'other')",
                           name='ck_tournament_host_absences_reason'),
        sa.ForeignKeyConstraint(['tournament_id'], ['tournaments.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['host_user_id'], ['users.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['waived_by_user_id'], ['users.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['lifted_by_user_id'], ['users.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('tournament_id', name='uq_tournament_host_absences_tournament'),
    )
    op.create_index('idx_tournament_host_absences_host', 'tournament_host_absences', ['host_user_id', 'created_at'])
    op.create_index('idx_tournament_host_absences_pending', 'tournament_host_absences', ['id'],
                    postgresql_where=sa.text('notified_at IS NULL'))
    op.add_column('tournaments', sa.Column('staff_reminded_at', sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('tournaments', 'staff_reminded_at')
    op.drop_index('idx_tournament_host_absences_pending', table_name='tournament_host_absences')
    op.drop_index('idx_tournament_host_absences_host', table_name='tournament_host_absences')
    op.drop_table('tournament_host_absences')
