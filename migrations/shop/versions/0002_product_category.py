"""product category

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "products", sa.Column("category", sa.String(length=50), server_default="", nullable=False)
    )


def downgrade() -> None:
    op.drop_column("products", "category")
