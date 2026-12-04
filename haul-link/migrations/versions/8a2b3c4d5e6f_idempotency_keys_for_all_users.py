"""idempotency keys for shippers and carriers

Revision ID: 8a2b3c4d5e6f
Revises: 7c1d2e3f4a5b
Create Date: 2026-12-02 21:00:00.000000

Shippers now send keys too (when posting a load), so the key belongs to a user,
not only to a carrier.
"""
from typing import Sequence, Union

from alembic import op


revision: str = '8a2b3c4d5e6f'
down_revision: Union[str, Sequence[str], None] = '7c1d2e3f4a5b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint('idempotency_keys_carrier_id_fkey', 'idempotency_keys', type_='foreignkey')
    op.alter_column('idempotency_keys', 'carrier_id', new_column_name='user_id')


def downgrade() -> None:
    op.execute("DELETE FROM idempotency_keys WHERE user_id NOT IN (SELECT id FROM carriers)")
    op.alter_column('idempotency_keys', 'user_id', new_column_name='carrier_id')
    op.create_foreign_key('idempotency_keys_carrier_id_fkey', 'idempotency_keys',
                          'carriers', ['carrier_id'], ['id'])
