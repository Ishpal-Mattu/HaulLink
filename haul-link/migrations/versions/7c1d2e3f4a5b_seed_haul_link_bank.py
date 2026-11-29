"""seed the HaulLink bank account

Revision ID: 7c1d2e3f4a5b
Revises: 355f42f107fa
Create Date: 2026-11-27 12:00:00.000000

"""
from typing import Sequence, Union

from alembic import op


# revision identifiers, used by Alembic.
revision: str = '7c1d2e3f4a5b'
down_revision: Union[str, Sequence[str], None] = '355f42f107fa'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """HaulLink's bank account"""
    op.execute("INSERT INTO haul_link_bank (name, account_number, routing_number, balance) "
               "VALUES ('HaulLink Chequing Account', '004812345678', '021000021', 0)")


def downgrade() -> None:
    op.execute("DELETE FROM haul_link_bank")
