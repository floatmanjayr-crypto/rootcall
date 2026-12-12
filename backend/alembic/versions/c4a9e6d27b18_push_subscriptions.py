"""Phone notification subscriptions."""
from alembic import op
import sqlalchemy as sa

revision = "c4a9e6d27b18"
down_revision = "b7d2f4a91c36"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if "push_alerts_enabled" not in {c["name"] for c in inspector.get_columns("rootcall_configs")}:
        op.add_column("rootcall_configs", sa.Column(
            "push_alerts_enabled", sa.Boolean(), nullable=False, server_default=sa.true()))
    if "push_subscriptions" in inspector.get_table_names():
        return
    op.create_table(
        "push_subscriptions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False, index=True),
        sa.Column("endpoint", sa.Text(), nullable=False, unique=True),
        sa.Column("p256dh", sa.String(200), nullable=False),
        sa.Column("auth", sa.String(100), nullable=False),
        sa.Column("user_agent", sa.String(300), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("last_success_at", sa.DateTime(), nullable=True),
    )


def downgrade():
    op.drop_column("rootcall_configs", "push_alerts_enabled")
    op.drop_table("push_subscriptions")
