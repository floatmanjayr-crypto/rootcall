"""Call handling mode, alert preferences and alert de-duplication."""
from alembic import op
import sqlalchemy as sa

revision = "b7d2f4a91c36"
down_revision = "a3c8e51f7d20"
branch_labels = None
depends_on = None


def _columns(table):
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade():
    config = _columns("rootcall_configs")
    first_run = "call_handling_mode" not in config
    if "call_handling_mode" not in config:
        op.add_column("rootcall_configs", sa.Column(
            "call_handling_mode", sa.String(), nullable=False, server_default="screen_and_notify"))
    if "email_alerts_enabled" not in config:
        op.add_column("rootcall_configs", sa.Column(
            "email_alerts_enabled", sa.Boolean(), nullable=False, server_default=sa.true()))
    if "sms_hide_details" not in config:
        op.add_column("rootcall_configs", sa.Column(
            "sms_hide_details", sa.Boolean(), nullable=False, server_default=sa.true()))
    if "transfer_number" not in config:
        op.add_column("rootcall_configs", sa.Column("transfer_number", sa.String(), nullable=True))
    if "live_transfer_enabled" not in config:
        op.add_column("rootcall_configs", sa.Column(
            "live_transfer_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
    if first_run:
        # Existing customers keep what they have today: their screening agent already connects
        # callers who pass screening to their phone. They can switch to notify-only in Settings.
        op.get_bind().execute(sa.text(
            "UPDATE rootcall_configs SET call_handling_mode = 'screen_and_transfer', "
            "transfer_number = client_cell, live_transfer_enabled = :on "
            "WHERE client_cell IS NOT NULL AND client_cell <> ''"), {"on": True})
    if "owner_notified_at" not in _columns("calls"):
        op.add_column("calls", sa.Column("owner_notified_at", sa.DateTime(), nullable=True))


def downgrade():
    op.drop_column("calls", "owner_notified_at")
    op.drop_column("rootcall_configs", "live_transfer_enabled")
    op.drop_column("rootcall_configs", "transfer_number")
    op.drop_column("rootcall_configs", "sms_hide_details")
    op.drop_column("rootcall_configs", "email_alerts_enabled")
    op.drop_column("rootcall_configs", "call_handling_mode")
