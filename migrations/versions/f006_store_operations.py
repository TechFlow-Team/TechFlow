"""Add reservations, delivery, returns, counts, catalog data and account recovery."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = 'f006_store_operations'
down_revision = 'f005_client_index'
branch_labels = depends_on = None

OPTIONS = dict(mysql_engine='InnoDB', mysql_charset='utf8mb4', mysql_collate='utf8mb4_unicode_ci')
ID = mysql.BIGINT(unsigned=True)
QTY = mysql.INTEGER(unsigned=True)


def foreign(table, column, target, nullable=False):
    return sa.Column(column, ID, sa.ForeignKey(target, name=f'fk_{table}_{column}_{target.split(".")[0]}',
                                              ondelete='RESTRICT'), nullable=nullable)


def record():
    return (sa.Column('id', ID, primary_key=True),
            sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('CURRENT_TIMESTAMP')))


def upgrade():
    op.add_column('products', sa.Column('reserved_quantity', QTY, nullable=False, server_default='0'))
    op.create_check_constraint(op.f('ck_products_reserved_within_stock'), 'products', 'reserved_quantity <= stock_quantity')
    op.add_column('products', sa.Column('specifications', sa.JSON()))
    op.add_column('products', sa.Column('gallery', sa.JSON()))
    op.add_column('categories', sa.Column('specification_fields', sa.JSON()))
    op.add_column('sales_orders', sa.Column('stock_reserved', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('sales_orders', sa.Column('carrier', sa.String(80)))
    op.add_column('sales_orders', sa.Column('tracking_number', sa.String(100)))
    op.add_column('sales_orders', sa.Column('estimated_delivery', sa.Date()))
    op.create_index('ix_sales_orders_status_completed_at', 'sales_orders', ['status', 'completed_at'])
    op.create_index('ix_sales_orders_creator_order_date', 'sales_orders', ['created_by', 'order_date'])
    op.add_column('sales_order_items', sa.Column('unit_cost_snapshot', sa.Numeric(14, 2)))
    op.add_column('users', sa.Column('session_version', sa.Integer(), nullable=False, server_default='0'))
    op.add_column('users', sa.Column('password_reset_digest', sa.String(64)))
    op.create_unique_constraint('uq_users_password_reset_digest', 'users', ['password_reset_digest'])
    op.add_column('users', sa.Column('password_reset_at', sa.DateTime()))

    op.create_table('return_requests', *record(),
        foreign('return_requests', 'order_id', 'sales_orders.id'),
        foreign('return_requests', 'user_id', 'users.id'),
        foreign('return_requests', 'handled_by', 'users.id', nullable=True),
        sa.Column('status', sa.String(20), nullable=False, server_default='pending'),
        sa.Column('reason', sa.String(500), nullable=False),
        sa.Column('resolution', sa.String(500)),
        sa.Column('resolved_at', sa.DateTime()),
        sa.Column('restocked', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.CheckConstraint("status IN ('pending', 'received', 'rejected')", name=op.f('ck_return_requests_valid_status')),
        **OPTIONS)
    op.create_table('stock_counts', *record(),
        foreign('stock_counts', 'product_id', 'products.id'),
        foreign('stock_counts', 'created_by', 'users.id'),
        foreign('stock_counts', 'reviewed_by', 'users.id', nullable=True),
        sa.Column('recorded', QTY, nullable=False),
        sa.Column('counted', QTY, nullable=False),
        sa.Column('reason', sa.String(255), nullable=False),
        sa.Column('status', sa.String(20), nullable=False, server_default='pending'),
        sa.Column('reviewed_at', sa.DateTime()),
        sa.Column('movement_id', ID),
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected')", name=op.f('ck_stock_counts_valid_status')),
        **OPTIONS)
    op.create_table('support_reads',
        sa.Column('user_id', ID, sa.ForeignKey('users.id', ondelete='CASCADE', name='fk_support_reads_user_id_users'),
                  primary_key=True),
        sa.Column('conversation_id', ID, sa.ForeignKey('support_conversations.id', ondelete='CASCADE',
                  name='fk_support_reads_conversation_id_support_conversations'), primary_key=True),
        sa.Column('seen_at', sa.DateTime(), nullable=False), **OPTIONS)
    op.create_table('email_notices', *record(),
        foreign('email_notices', 'user_id', 'users.id'),
        sa.Column('subject', sa.String(150), nullable=False),
        sa.Column('body', sa.Text(), nullable=False),
        sa.Column('attempts', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('next_attempt', sa.DateTime()),
        sa.Column('sent_at', sa.DateTime()), **OPTIONS)
    for table, columns in (
        ('return_requests', ('order_id', 'user_id', 'handled_by')),
        ('stock_counts', ('product_id', 'created_by', 'reviewed_by')),
        ('email_notices', ('user_id',)),
    ):
        for column in columns:
            op.create_index(f'ix_{table}_{column}', table, [column])
    op.create_index('ix_email_notices_delivery', 'email_notices', ['sent_at', 'next_attempt'])


def downgrade():
    for table in ('email_notices', 'support_reads', 'stock_counts', 'return_requests'):
        op.drop_table(table)
    op.drop_constraint('uq_users_password_reset_digest', 'users', type_='unique')
    op.drop_index('ix_sales_orders_creator_order_date', table_name='sales_orders')
    op.drop_index('ix_sales_orders_status_completed_at', table_name='sales_orders')
    op.drop_constraint(op.f('ck_products_reserved_within_stock'), 'products', type_='check')
    for table, columns in (
        ('users', ('password_reset_at', 'password_reset_digest', 'session_version')),
        ('sales_order_items', ('unit_cost_snapshot',)),
        ('sales_orders', ('estimated_delivery', 'tracking_number', 'carrier', 'stock_reserved')),
        ('categories', ('specification_fields',)),
        ('products', ('gallery', 'specifications', 'reserved_quantity')),
    ):
        for column in columns:
            op.drop_column(table, column)
