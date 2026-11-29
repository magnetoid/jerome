"""glossary: the terms a translated book must render the same way

Revision ID: 0015
Revises: 0014
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "glossary_terms",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "book_id", sa.Integer(), sa.ForeignKey("books.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("target", sa.String(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("kind", sa.String(), server_default="term", nullable=False),
        sa.Column("status", sa.String(), server_default="active", nullable=False),
        sa.Column("origin", sa.String(), server_default="manual", nullable=False),
        sa.Column("created_by", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "kind IN ('person', 'place', 'organisation', 'title', 'term')",
            name="ck_glossary_terms_kind",
        ),
        sa.CheckConstraint("status IN ('suggested', 'active')", name="ck_glossary_terms_status"),
        sa.CheckConstraint("origin IN ('manual', 'ai', 'copied')", name="ck_glossary_terms_origin"),
        sa.UniqueConstraint("book_id", "source", name="uq_glossary_terms_book_source"),
    )


def downgrade() -> None:
    op.drop_table("glossary_terms")
