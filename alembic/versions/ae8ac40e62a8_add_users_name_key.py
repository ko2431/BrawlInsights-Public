"""add users name_key

ユーザー名の「同じ名前」の判定（大文字・小文字や全角・半角だけが違う名前を使えなくする）のため、
users.name_key（app/core/username_rules.username_key の形）と、そのインデックスを足す。
既存の重複（本番で約2,000組）があるので一意にはしない。既存の名前はそのまま。

- 列の追加は値なし（NULL）なので、表の書き換えは起きない（ロックは一瞬。lock_timeout 5秒）。
- 既存の行は Python で計算し、id 順に 2,000 行ずつ別々のトランザクションで埋める（users を長くロックしない）。
- インデックスは CONCURRENTLY で作る。

Revision ID: ae8ac40e62a8
Revises: a7c3e9d1f2b4
Create Date: 2026-12-08 21:23:06.811298

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'ae8ac40e62a8'
down_revision: Union[str, Sequence[str], None] = 'a7c3e9d1f2b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BATCH_SIZE = 2000


def upgrade() -> None:
    """Upgrade schema."""
    from app.core.username_rules import username_key

    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column('users', sa.Column('name_key', sa.Text(), nullable=True))

    with op.get_context().autocommit_block():
        bind = op.get_bind()
        bind.execute(sa.text("SET lock_timeout = '5s'"))
        last_id = 0
        while True:
            rows = bind.execute(
                sa.text("SELECT id, name FROM users WHERE id > :last_id ORDER BY id LIMIT :limit"),
                {"last_id": last_id, "limit": BATCH_SIZE},
            ).fetchall()
            if not rows:
                break
            ids = [r.id for r in rows]
            names = [r.name for r in rows]
            keys = [username_key(r.name) for r in rows]
            # 読んでから書くまでの間に名前が変わった行は飛ばす（その人が次に保存したときに User.update が埋める）
            bind.execute(
                sa.text(
                    "UPDATE users AS u SET name_key = v.k "
                    "FROM unnest(CAST(:ids AS integer[]), CAST(:names AS text[]), CAST(:keys AS text[])) AS v(id, n, k) "
                    "WHERE u.id = v.id AND u.name = v.n AND u.name_key IS DISTINCT FROM v.k"
                ),
                {"ids": ids, "names": names, "keys": keys},
            )
            last_id = ids[-1]
        bind.execute(sa.text("RESET lock_timeout"))
        op.create_index('idx_users_name_key', 'users', ['name_key'], unique=False, postgresql_concurrently=True)


def downgrade() -> None:
    """Downgrade schema."""
    with op.get_context().autocommit_block():
        op.drop_index('idx_users_name_key', table_name='users', postgresql_concurrently=True)
    op.drop_column('users', 'name_key')
