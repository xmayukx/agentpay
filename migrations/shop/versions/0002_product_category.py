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
    # The sample products sold before the Caliburn catalogue. Kept for old orders, not for sale.
    op.execute(
        "UPDATE products SET active = false WHERE id IN "
        "('shoe-road', 'shoe-trail', 'socks-run', 'bottle', 'gift-card')"
    )


def downgrade() -> None:
    op.drop_column("products", "category")
