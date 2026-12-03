"""Dokümantasyon: documents written in the ERP and their pictures.

Revision ID: 0016_documents
Revises: 0015_assembly_scans
Create Date: 2026-12-03
"""
import sqlalchemy as sa
from alembic import op

from app.models import DocImage, Document

revision = "0016_documents"
down_revision = "0015_assembly_scans"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 0001 builds a fresh database from the models, so the tables may already be there
    bind = op.get_bind()
    for model in (Document, DocImage):
        if not sa.inspect(bind).has_table(model.__tablename__):
            model.__table__.create(bind)


def downgrade() -> None:
    op.drop_table("doc_images")
    op.drop_table("documents")
