"""A category must never cause silent loss of support message text."""
from html import escape

import pytest
from sqlalchemy import func, select

from app.extensions import db
from app.models import SupportConversation, SupportMessage
from test_auth import auth_client
from test_backlog import as_user, order_for, people, post


@pytest.mark.parametrize('category', ['Đơn hàng', 'Kỹ thuật', 'Thanh toán', 'Bảo hành', 'Khác'])
def test_category_limit_rejects_without_truncation_and_preserves_form(auth_client, people, category):
    identifier = order_for(people)
    as_user(auth_client, people['client'])
    prefix = 'Danh mục: ' + category + '\n\n'
    maximum = 2000 - len(prefix)
    subject = 'Hỏi <bảo hành>'
    body = 'ộ' * (maximum - 9) + 'END-MARKER'
    assert len(body) == maximum + 1
    data = dict(subject=subject, body=body, category=category, order_id=str(identifier))
    response = post(auth_client, '/support/new', **data)
    assert response.status_code == 422
    assert f'nội dung tối đa {maximum} ký tự' in response.text
    assert escape(subject) in response.text and body in response.text
    assert f'value="{category}" selected' in response.text
    assert f'value="{identifier}" selected' in response.text
    assert db.session.scalar(select(func.count()).select_from(SupportConversation).where(
        SupportConversation.user_id == people['client']['id'])) == 0
    assert db.session.scalar(select(func.count()).select_from(SupportMessage).where(
        SupportMessage.user_id == people['client']['id'])) == 0
    data['body'] = body[1:]
    assert post(auth_client, '/support/new', **data).status_code == 303
    db.session.rollback()
    saved = db.session.scalar(select(SupportMessage).where(SupportMessage.user_id == people['client']['id']))
    assert saved.body == prefix + data['body']
    assert len(saved.body) == 2000 and saved.body.endswith('END-MARKER')


def test_message_without_category_keeps_full_2000_characters(auth_client, people):
    as_user(auth_client, people['client'])
    body = 'x' * 1990 + 'END-MARKER'
    assert post(auth_client, '/support/new', subject='Hỏi', body=body).status_code == 303
    db.session.rollback()
    assert db.session.scalar(select(SupportMessage.body).where(SupportMessage.user_id == people['client']['id'])) == body
