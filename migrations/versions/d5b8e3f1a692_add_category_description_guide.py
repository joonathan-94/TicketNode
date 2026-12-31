"""add category description guide

Revision ID: d5b8e3f1a692
Revises: c4a7d2e9f581
Create Date: 2026-12-31

"""
import sqlalchemy as sa
from alembic import op

revision = "d5b8e3f1a692"
down_revision = "c4a7d2e9f581"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("categorias", sa.Column("plantilla_descripcion", sa.Text(), nullable=True))


def downgrade():
    op.drop_column("categorias", "plantilla_descripcion")
