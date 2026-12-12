"""Add SePay payment fields on sales_orders and payment_transactions table."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = 'f007_sepay_payments'
down_revision = 'f006_store_operations'
branch_labels = depends_on = None

OPTIONS = dict(mysql_engine='InnoDB', mysql_charset='utf8mb4', mysql_collate='utf8mb4_unicode_ci')
ID = mysql.BIGINT(unsigned=True)


def upgrade():
    op.add_column('sales_orders', sa.Column('payment_method', sa.String(20), nullable=False, server_default='cod'))
    op.add_column('sales_orders', sa.Column('payment_status', sa.String(20), nullable=False, server_default='unpaid'))
    op.add_column('sales_orders', sa.Column('payment_code', sa.String(32)))
    op.add_column('sales_orders', sa.Column('paid_amount', sa.Numeric(14, 2), nullable=False, server_default='0'))
    op.add_column('sales_orders', sa.Column('paid_at', sa.DateTime()))
    op.add_column('sales_orders', sa.Column('payment_expires_at', sa.DateTime()))
    op.create_check_constraint(op.f('ck_sales_orders_valid_payment_method'), 'sales_orders', "payment_method IN ('cod', 'sepay')")
    op.create_check_constraint(op.f('ck_sales_orders_valid_payment_status'), 'sales_orders',
                               "payment_status IN ('unpaid', 'pending', 'paid', 'expired', 'refund_pending', 'refunded')")
    op.create_check_constraint(op.f('ck_sales_orders_paid_amount_nonnegative'), 'sales_orders', 'paid_amount >= 0')
    op.create_index('ix_sales_orders_payment_status', 'sales_orders', ['payment_status'])
    op.create_unique_constraint('uq_sales_orders_payment_code', 'sales_orders', ['payment_code'])

    op.create_table(
        'payment_transactions',
        sa.Column('id', ID, primary_key=True),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('CURRENT_TIMESTAMP')),
        sa.Column('sepay_id', ID, nullable=False),
        sa.Column('order_id', ID, sa.ForeignKey('sales_orders.id', name='fk_payment_transactions_order_id_sales_orders',
                                                ondelete='RESTRICT'), nullable=True),
        sa.Column('gateway', sa.String(60), nullable=False),
        sa.Column('account_number', sa.String(40), nullable=False),
        sa.Column('sub_account', sa.String(40)),
        sa.Column('reference_code', sa.String(100)),
        sa.Column('payment_code', sa.String(32)),
        sa.Column('content', sa.String(500)),
        sa.Column('transfer_type', sa.String(10), nullable=False),
        sa.Column('transfer_amount', sa.Numeric(14, 2), nullable=False),
        sa.Column('transaction_at', sa.DateTime()),
        sa.Column('match_status', sa.String(20), nullable=False, server_default='matched'),
        sa.Column('note', sa.String(255)),
        sa.CheckConstraint("transfer_type IN ('in', 'out')", name=op.f('ck_payment_transactions_valid_transfer_type')),
        sa.CheckConstraint('transfer_amount >= 0', name=op.f('ck_payment_transactions_transfer_amount_nonnegative')),
        sa.CheckConstraint("match_status IN ('matched', 'amount_mismatch', 'unmatched', 'ignored')",
                           name=op.f('ck_payment_transactions_valid_match_status')),
        sa.UniqueConstraint('sepay_id', name='uq_payment_transactions_sepay_id'),
        **OPTIONS,
    )
    op.create_index('ix_payment_transactions_order_id', 'payment_transactions', ['order_id'])
    op.create_index('ix_payment_transactions_payment_code', 'payment_transactions', ['payment_code'])
    op.create_index('ix_payment_transactions_match_status', 'payment_transactions', ['match_status'])


def downgrade():
    op.drop_index('ix_payment_transactions_match_status', table_name='payment_transactions')
    op.drop_index('ix_payment_transactions_payment_code', table_name='payment_transactions')
    op.drop_index('ix_payment_transactions_order_id', table_name='payment_transactions')
    op.drop_table('payment_transactions')

    op.drop_constraint('uq_sales_orders_payment_code', 'sales_orders', type_='unique')
    op.drop_index('ix_sales_orders_payment_status', table_name='sales_orders')
    op.drop_constraint(op.f('ck_sales_orders_paid_amount_nonnegative'), 'sales_orders', type_='check')
    op.drop_constraint(op.f('ck_sales_orders_valid_payment_status'), 'sales_orders', type_='check')
    op.drop_constraint(op.f('ck_sales_orders_valid_payment_method'), 'sales_orders', type_='check')
    op.drop_column('sales_orders', 'payment_expires_at')
    op.drop_column('sales_orders', 'paid_at')
    op.drop_column('sales_orders', 'paid_amount')
    op.drop_column('sales_orders', 'payment_code')
    op.drop_column('sales_orders', 'payment_status')
    op.drop_column('sales_orders', 'payment_method')
