"""devices: optional MAC address, choice of online check

Only Wake-on-LAN needs a device's MAC address. Devices driven by another
power method (e.g. a Redfish BMC) can instead take their online status from
the plugin's power state.

Revision ID: 20261213_pw2
Revises: 20261213_pw1
Create Date: 2026-12-13
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy import inspect

from alembic import op

# revision identifiers, used by Alembic.
revision = "20261213_pw2"
down_revision = "20261213_pw1"
branch_labels = None
depends_on = None


def _device_columns() -> dict[str, dict]:
    inspector = inspect(op.get_bind())
    if "devices" not in inspector.get_table_names():
        return {}
    return {column["name"]: column for column in inspector.get_columns("devices")}


def upgrade() -> None:
    # A fresh database is bootstrapped from the current models by the first
    # migration, so only change what is not there yet.
    columns = _device_columns()
    if not columns:
        return

    if "online_check" not in columns:
        op.add_column(
            "devices",
            sa.Column("online_check", sa.String(length=16), nullable=False, server_default="ping"),
        )
    if not columns["mac_address"]["nullable"]:
        with op.batch_alter_table("devices") as batch_op:
            batch_op.alter_column("mac_address", existing_type=sa.String(), nullable=True)


def downgrade() -> None:
    columns = _device_columns()
    if not columns:
        return
    bind = op.get_bind()
    devices = sa.table("devices", sa.column("mac_address", sa.String()))
    if bind.execute(
        sa.select(sa.func.count()).select_from(devices).where(devices.c.mac_address.is_(None))
    ).scalar():
        raise RuntimeError("Some devices have no MAC address; give them one before downgrading.")
    with op.batch_alter_table("devices") as batch_op:
        batch_op.alter_column("mac_address", existing_type=sa.String(), nullable=False)
        if "online_check" in columns:
            batch_op.drop_column("online_check")
