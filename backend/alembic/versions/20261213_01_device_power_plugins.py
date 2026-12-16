"""device power plugins: plugin name, settings and encrypted secrets per device

Devices can be driven by any agent plugin (Wake-on-LAN stays the default),
e.g. "redfish" for servers with an iDRAC or iLO BMC.

Revision ID: 20261213_pw1
Revises: 20261212_ag1
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy import inspect

from alembic import op

# revision identifiers, used by Alembic.
revision = "20261213_pw1"
down_revision = "20261212_ag1"
branch_labels = None
depends_on = None


def _device_columns() -> set[str]:
    inspector = inspect(op.get_bind())
    if "devices" not in inspector.get_table_names():
        return set()
    return {column["name"] for column in inspector.get_columns("devices")}


def upgrade() -> None:
    # A fresh database is bootstrapped from the current models by the first
    # migration, so only add what is missing.
    columns = _device_columns()
    if not columns:
        return

    if "power_plugin" not in columns:
        op.add_column(
            "devices",
            sa.Column("power_plugin", sa.String(length=64), nullable=False, server_default="wol"),
        )
    if "power_config" not in columns:
        op.add_column("devices", sa.Column("power_config", sa.JSON(), nullable=True))
        devices = sa.table("devices", sa.column("power_config", sa.JSON()))
        op.get_bind().execute(devices.update().values(power_config={}))
    if "power_secrets_encrypted" not in columns:
        op.add_column("devices", sa.Column("power_secrets_encrypted", sa.Text(), nullable=True))


def downgrade() -> None:
    columns = _device_columns()
    with op.batch_alter_table("devices") as batch_op:
        for column in ("power_secrets_encrypted", "power_config", "power_plugin"):
            if column in columns:
                batch_op.drop_column(column)
