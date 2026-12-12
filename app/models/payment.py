from sqlalchemy.dialects.mysql import BIGINT

from app.extensions import db
from app.models.base import Record, TABLE_OPTIONS, foreign_id


class PaymentTransaction(Record, db.Model):
    __tablename__ = "payment_transactions"
    __table_args__ = (
        db.CheckConstraint("transfer_type IN ('in', 'out')", name="valid_transfer_type"),
        db.CheckConstraint("transfer_amount >= 0", name="transfer_amount_nonnegative"),
        db.CheckConstraint("match_status IN ('matched', 'amount_mismatch', 'unmatched', 'ignored')", name="valid_match_status"),
        TABLE_OPTIONS,
    )
    sepay_id = db.Column(BIGINT(unsigned=True), nullable=False, unique=True)
    order_id = foreign_id("sales_orders.id", nullable=True)
    gateway = db.Column(db.String(60), nullable=False)
    account_number = db.Column(db.String(40), nullable=False)
    sub_account = db.Column(db.String(40))
    reference_code = db.Column(db.String(100))
    payment_code = db.Column(db.String(32), index=True)
    content = db.Column(db.String(500))
    transfer_type = db.Column(db.String(10), nullable=False)
    transfer_amount = db.Column(db.Numeric(14, 2), nullable=False)
    transaction_at = db.Column(db.DateTime)
    match_status = db.Column(db.String(20), nullable=False, default="matched", server_default="matched", index=True)
    note = db.Column(db.String(255))
    order = db.relationship("SalesOrder", back_populates="payment_transactions")
