"""stripe ids for shippers and carriers

Revision ID: 9b3c4d5e6f7a
Revises: 8a2b3c4d5e6f
Create Date: 2026-12-03 13:00:00.000000

Stripe now keeps the balances (HaulLink's own Stripe account and each carrier's
connected account), so the carriers.balance column and the haul_link_bank table go away.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = '9b3c4d5e6f7a'
down_revision: Union[str, Sequence[str], None] = '8a2b3c4d5e6f'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('shippers', sa.Column('stripe_customer_id', sa.String(length=255), nullable=True))
    op.add_column('shippers', sa.Column('stripe_payment_method_id', sa.String(length=255), nullable=True))
    op.add_column('carriers', sa.Column('stripe_account_id', sa.String(length=255), nullable=True))
    op.add_column('carriers', sa.Column('stripe_onboarded', sa.Boolean(), 
                                        server_default=sa.text('false'), nullable=False))
    op.drop_column('carriers', 'balance')
    op.drop_table('haul_link_bank')


def downgrade() -> None:
    op.create_table('haul_link_bank',
    sa.Column('id', sa.UUID(as_uuid=False), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('name', sa.String(length=200), nullable=False),
    sa.Column('account_number', sa.String(length=20), nullable=False),
    sa.Column('routing_number', sa.String(length=9), nullable=False),
    sa.Column('balance', sa.Numeric(precision=19, scale=4), server_default='0', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.execute("INSERT INTO haul_link_bank (name, account_number, routing_number, balance) "
               "VALUES ('HaulLink Chequing Account', '004812345678', '021000021', 0)")
    op.add_column('carriers', sa.Column('balance', sa.Numeric(precision=19, scale=4),
                                        server_default='0', nullable=False))
    op.create_check_constraint('balance_nonnegative', 'carriers', 'balance >= 0')
    op.drop_column('carriers', 'stripe_onboarded')
    op.drop_column('carriers', 'stripe_account_id')
    op.drop_column('shippers', 'stripe_payment_method_id')
    op.drop_column('shippers', 'stripe_customer_id')
