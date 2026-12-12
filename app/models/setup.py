from sqlalchemy.dialects.mysql import BIGINT, INTEGER

from app.extensions import db
from app.models.base import Record, TABLE_OPTIONS, Timestamps, foreign_id


class SavedSetup(Record, Timestamps, db.Model):
    __tablename__ = "saved_setups"
    __table_args__ = (
        db.CheckConstraint("budget_amount IS NULL OR budget_amount >= 0", name="budget_nonnegative"),
        db.Index("ix_saved_setups_user_updated", "user_id", "updated_at"),
        db.Index("ix_saved_setups_featured_public", "is_featured", "is_public"),
        TABLE_OPTIONS,
    )
    user_id = foreign_id("users.id")
    title = db.Column(db.String(150), nullable=False)
    description = db.Column(db.String(500))
    budget_amount = db.Column(db.Numeric(14, 2))
    is_public = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    is_featured = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    share_code = db.Column(db.String(32), unique=True)
    user = db.relationship("User")
    items = db.relationship(
        "SavedSetupItem",
        back_populates="setup",
        order_by="SavedSetupItem.id",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class SavedSetupItem(Record, db.Model):
    __tablename__ = "saved_setup_items"
    __table_args__ = (
        db.CheckConstraint("quantity BETWEEN 1 AND 20", name="valid_quantity"),
        db.UniqueConstraint("setup_id", "product_id", name="uq_saved_setup_items_setup_product"),
        TABLE_OPTIONS,
    )
    setup_id = db.Column(
        BIGINT(unsigned=True),
        db.ForeignKey("saved_setups.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    product_id = foreign_id("products.id")
    quantity = db.Column(INTEGER(unsigned=True), nullable=False, default=1, server_default="1")
    setup = db.relationship("SavedSetup", back_populates="items")
    product = db.relationship("Product")
