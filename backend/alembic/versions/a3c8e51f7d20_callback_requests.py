"""Support callback requests."""
from alembic import op
import sqlalchemy as sa

revision = "a3c8e51f7d20"
down_revision = "f1a7c3d90b52"
branch_labels = None
depends_on = None


def upgrade():
    if sa.inspect(op.get_bind()).has_table("callback_requests"):
        return
    op.create_table(
        "callback_requests",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("preferred_date", sa.Date(), nullable=False),
        sa.Column("time_window", sa.String(20), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("topic", sa.String(30), nullable=False, server_default="forwarding"),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="new"),
        sa.Column("created_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_callback_requests_user_id", "callback_requests", ["user_id"])


def downgrade():
    op.drop_table("callback_requests")
