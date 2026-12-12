"""agent outbound transport: hashed agent tokens, plugins, enrollment tokens

Agents now open an outbound WebSocket to the backend instead of exposing an HTTP
port, so `agents.port` goes away. Agent tokens are stored hashed (`token_hash`),
agents report their plugins, and new agents enroll with one-time tokens.

Revision ID: 20261212_ag1
Revises: 8787526a5472
Create Date: 2026-12-12
"""

from __future__ import annotations

import hashlib

import sqlalchemy as sa
from sqlalchemy import inspect

from alembic import op

# revision identifiers, used by Alembic.
revision = "20261212_ag1"
down_revision = "8787526a5472"
branch_labels = None
depends_on = None


def _index_names(inspector, table: str) -> set[str]:
    return {index["name"] for index in inspector.get_indexes(table)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())

    # A fresh database is bootstrapped from the current models by the first
    # migration, so every step below only runs on databases that need it.
    if "agents" in tables:
        columns = {column["name"] for column in inspector.get_columns("agents")}

        legacy_schema = "token_hash" not in columns or "token" in columns or "port" in columns
        if "token_hash" not in columns:
            op.add_column("agents", sa.Column("token_hash", sa.String(length=64), nullable=True))
            if "token" in columns:
                agents = sa.table(
                    "agents",
                    sa.column("id", sa.Uuid()),
                    sa.column("token", sa.String()),
                    sa.column("token_hash", sa.String()),
                )
                rows = bind.execute(sa.select(agents.c.id, agents.c.token)).fetchall()
                for agent_id, token in rows:
                    bind.execute(
                        agents.update()
                        .where(agents.c.id == agent_id)
                        .values(token_hash=hashlib.sha256((token or "").encode()).hexdigest())
                    )

        if "plugins" not in columns:
            op.add_column("agents", sa.Column("plugins", sa.JSON(), nullable=True))

        if "ix_agents_token" in _index_names(inspector, "agents"):
            op.drop_index("ix_agents_token", table_name="agents")

        if legacy_schema:
            with op.batch_alter_table("agents") as batch_op:
                batch_op.alter_column(
                    "token_hash", existing_type=sa.String(length=64), nullable=False
                )
                if "token" in columns:
                    batch_op.drop_column("token")
                if "port" in columns:
                    batch_op.drop_column("port")

        inspector = inspect(bind)
        if "ix_agents_token_hash" not in _index_names(inspector, "agents"):
            op.create_index("ix_agents_token_hash", "agents", ["token_hash"], unique=True)

    if "agent_enrollment_tokens" not in tables:
        op.create_table(
            "agent_enrollment_tokens",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("token_hash", sa.String(length=64), nullable=False),
            sa.Column("created_by_id", sa.Uuid(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("agent_id", sa.Uuid(), nullable=True),
            sa.ForeignKeyConstraint(["created_by_id"], ["users.id"]),
            sa.ForeignKeyConstraint(["agent_id"], ["agents.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index(
            "ix_agent_enrollment_tokens_token_hash",
            "agent_enrollment_tokens",
            ["token_hash"],
            unique=True,
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    tables = set(inspector.get_table_names())

    if "agent_enrollment_tokens" in tables:
        op.drop_table("agent_enrollment_tokens")

    if "agents" not in tables:
        return

    # Clear agent tokens cannot be recovered from their hashes: agents enrolled
    # under this revision must register again after a downgrade.
    columns = {column["name"] for column in inspector.get_columns("agents")}
    if "ix_agents_token_hash" in _index_names(inspector, "agents"):
        op.drop_index("ix_agents_token_hash", table_name="agents")
    with op.batch_alter_table("agents") as batch_op:
        if "token" not in columns:
            batch_op.add_column(sa.Column("token", sa.String(), nullable=False, server_default=""))
        if "port" not in columns:
            batch_op.add_column(
                sa.Column("port", sa.Integer(), nullable=False, server_default="18080")
            )
        if "plugins" in columns:
            batch_op.drop_column("plugins")
        if "token_hash" in columns:
            batch_op.drop_column("token_hash")
    op.create_index("ix_agents_token", "agents", ["token"], unique=False)
