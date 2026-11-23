"""Record which legal agreements each customer accepted."""
from alembic import op
import sqlalchemy as sa

revision = "f1a7c3d90b52"
down_revision = "e254ab76f430"
branch_labels = None
depends_on = None


def upgrade():
    if sa.inspect(op.get_bind()).has_table("legal_acceptances"):
        return
    op.create_table(
        "legal_acceptances",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("document_key", sa.String(40), nullable=False),
        sa.Column("version", sa.String(20), nullable=False),
        sa.Column("text_sha256", sa.String(64), nullable=False),
        sa.Column("accepted_at", sa.DateTime(), nullable=False),
        sa.Column("ip_address", sa.String(64), nullable=True),
        sa.Column("user_agent", sa.String(300), nullable=True),
        sa.Column("method", sa.String(30), nullable=False, server_default="checkbox"),
        sa.UniqueConstraint("user_id", "document_key", "version", name="uq_legal_acceptance"),
    )
    op.create_index("ix_legal_acceptances_user_id", "legal_acceptances", ["user_id"])


def downgrade():
    # Acceptance records are legal evidence; keep them when rolling back code.
    pass
