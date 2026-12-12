"""Add saved_setups and saved_setup_items for TechFlow Setup Builder."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "f007_setup_builder"
down_revision = "f006_store_operations"
branch_labels = depends_on = None

OPTIONS = dict(mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_unicode_ci")
ID = mysql.BIGINT(unsigned=True)
QTY = mysql.INTEGER(unsigned=True)


def upgrade():
    op.create_table(
        "saved_setups",
        sa.Column("id", ID, primary_key=True, autoincrement=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column(
            "user_id",
            ID,
            sa.ForeignKey("users.id", name="fk_saved_setups_user_id_users", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("title", sa.String(150), nullable=False),
        sa.Column("description", sa.String(500)),
        sa.Column("budget_amount", sa.Numeric(14, 2)),
        sa.Column("is_public", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_featured", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("share_code", sa.String(32)),
        sa.UniqueConstraint("share_code", name="uq_saved_setups_share_code"),
        sa.CheckConstraint(
            "budget_amount IS NULL OR budget_amount >= 0",
            name="ck_saved_setups_budget_nonnegative",
        ),
        **OPTIONS,
    )
    op.create_index("ix_saved_setups_user_id", "saved_setups", ["user_id"])
    op.create_index("ix_saved_setups_user_updated", "saved_setups", ["user_id", "updated_at"])
    op.create_index("ix_saved_setups_featured_public", "saved_setups", ["is_featured", "is_public"])

    op.create_table(
        "saved_setup_items",
        sa.Column("id", ID, primary_key=True, autoincrement=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column(
            "setup_id",
            ID,
            sa.ForeignKey("saved_setups.id", name="fk_saved_setup_items_setup_id_saved_setups", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "product_id",
            ID,
            sa.ForeignKey("products.id", name="fk_saved_setup_items_product_id_products", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("quantity", QTY, nullable=False, server_default="1"),
        sa.CheckConstraint("quantity BETWEEN 1 AND 20", name="ck_saved_setup_items_valid_quantity"),
        sa.UniqueConstraint("setup_id", "product_id", name="uq_saved_setup_items_setup_product"),
        **OPTIONS,
    )
    op.create_index("ix_saved_setup_items_setup_id", "saved_setup_items", ["setup_id"])
    op.create_index("ix_saved_setup_items_product_id", "saved_setup_items", ["product_id"])


def downgrade():
    op.drop_table("saved_setup_items")
    op.drop_table("saved_setups")
