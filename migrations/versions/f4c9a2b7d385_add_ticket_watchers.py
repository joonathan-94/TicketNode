"""add ticket watchers

Revision ID: f4c9a2b7d385
Revises: e3b8f1a6c294
Create Date: 2026-12-31 00:00:00.000000

"""
import sqlalchemy as sa
from alembic import op

revision = "f4c9a2b7d385"
down_revision = "e3b8f1a6c294"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "tickets_observadores",
        sa.Column("ticket_id", sa.BigInteger(), nullable=False),
        sa.Column("usuario_id", sa.BigInteger(), nullable=False),
        sa.ForeignKeyConstraint(["ticket_id"], ["tickets.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["usuario_id"], ["usuarios.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("ticket_id", "usuario_id"),
    )
    op.create_index(
        "ix_tickets_observadores_usuario_id", "tickets_observadores", ["usuario_id"]
    )


def downgrade():
    op.drop_table("tickets_observadores")
