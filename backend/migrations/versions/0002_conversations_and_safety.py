"""conversations, retained originals, PII and moderation metadata

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column(
            "pii_redactions", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'")
        ),
    )
    op.add_column(
        "documents",
        sa.Column("withheld_chunks", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column("document_blobs", sa.Column("extracted_text", sa.Text()))
    op.add_column(
        "chunks", sa.Column("withheld", sa.Boolean(), nullable=False, server_default="false")
    )
    op.add_column(
        "chunks",
        sa.Column(
            "moderation_flags", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'")
        ),
    )

    op.create_table(
        "conversations",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "guest_id",
            sa.UUID(),
            sa.ForeignKey("guests.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("summary", sa.Text()),
        sa.Column("summarized_messages", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_conversations_guest_id", "conversations", ["guest_id"])
    op.create_index("ix_conversations_updated_at", "conversations", ["updated_at"])

    op.create_table(
        "messages",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "conversation_id",
            sa.UUID(),
            sa.ForeignKey("conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("status", sa.String(32)),
        sa.Column("citations", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("details", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_messages_conversation_id", "messages", ["conversation_id"])


def downgrade() -> None:
    op.drop_table("messages")
    op.drop_table("conversations")
    op.drop_column("chunks", "moderation_flags")
    op.drop_column("chunks", "withheld")
    op.drop_column("document_blobs", "extracted_text")
    op.drop_column("documents", "withheld_chunks")
    op.drop_column("documents", "pii_redactions")
