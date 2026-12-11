from sqlalchemy.dialects.mysql import BIGINT, INTEGER

from app.extensions import db
from app.models.base import Record, TABLE_OPTIONS, foreign_id


class ReturnRequest(Record, db.Model):
    __tablename__ = 'return_requests'
    __table_args__ = (
        db.CheckConstraint("status IN ('pending', 'received', 'rejected')", name='valid_status'),
        TABLE_OPTIONS,
    )
    order_id = foreign_id('sales_orders.id')
    user_id = foreign_id('users.id')
    handled_by = foreign_id('users.id', nullable=True)
    status = db.Column(db.String(20), nullable=False, default='pending', server_default='pending')
    reason = db.Column(db.String(500), nullable=False)
    resolution = db.Column(db.String(500))
    resolved_at = db.Column(db.DateTime)
    restocked = db.Column(db.Boolean, nullable=False, default=False, server_default=db.false())
    order = db.relationship('SalesOrder')


class StockCount(Record, db.Model):
    __tablename__ = 'stock_counts'
    __table_args__ = (
        db.CheckConstraint("status IN ('pending', 'approved', 'rejected')", name='valid_status'),
        TABLE_OPTIONS,
    )
    product_id = foreign_id('products.id')
    created_by = foreign_id('users.id')
    reviewed_by = foreign_id('users.id', nullable=True)
    counted = db.Column(INTEGER(unsigned=True), nullable=False)
    recorded = db.Column(INTEGER(unsigned=True), nullable=False)
    reason = db.Column(db.String(255), nullable=False)
    status = db.Column(db.String(20), nullable=False, default='pending', server_default='pending')
    reviewed_at = db.Column(db.DateTime)
    movement_id = db.Column(BIGINT(unsigned=True))
    product = db.relationship('Product')


class SupportRead(db.Model):
    __tablename__ = 'support_reads'
    __table_args__ = (TABLE_OPTIONS,)
    user_id = db.Column(BIGINT(unsigned=True), db.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    conversation_id = db.Column(BIGINT(unsigned=True), db.ForeignKey('support_conversations.id', ondelete='CASCADE'), primary_key=True)
    seen_at = db.Column(db.DateTime, nullable=False)


class EmailNotice(Record, db.Model):
    __tablename__ = 'email_notices'
    __table_args__ = (db.Index('ix_email_notices_delivery', 'sent_at', 'next_attempt'), TABLE_OPTIONS)
    user_id = foreign_id('users.id')
    subject = db.Column(db.String(150), nullable=False)
    body = db.Column(db.Text, nullable=False)
    attempts = db.Column(db.Integer, nullable=False, default=0, server_default='0')
    next_attempt = db.Column(db.DateTime)
    sent_at = db.Column(db.DateTime)
