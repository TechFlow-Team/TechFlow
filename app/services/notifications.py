"""SMTP delivery and a transactional outbox for order and support notices."""
import smtplib
import ssl
from datetime import timedelta
from email.message import EmailMessage

from flask import current_app
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.extensions import db
from app.models import EmailNotice, User
from app.models.base import utc_now


def mail_enabled():
    config = current_app.config
    return bool(config['SMTP_HOST'] and config['SMTP_FROM'] and config['PUBLIC_BASE_URL'])


def send_mail(recipient, subject, body):
    config = current_app.config
    message = EmailMessage()
    message['From'] = config['SMTP_FROM']
    message['To'] = recipient
    message['Subject'] = subject
    message.set_content(body)
    context = ssl.create_default_context()
    with smtplib.SMTP(config['SMTP_HOST'], config['SMTP_PORT'], timeout=8) as smtp:
        smtp.starttls(context=context)
        if config['SMTP_USER']:
            smtp.login(config['SMTP_USER'], config['SMTP_PASSWORD'])
        smtp.send_message(message)


def queue_notice(session, user_id, subject, body, *, path):
    if mail_enabled():
        session.add(EmailNotice(user_id=user_id, subject=subject,
                               body=f'{body}\n\n{current_app.config["PUBLIC_BASE_URL"]}{path}'))


def deliver_notices(limit):
    sent = 0
    for _ in range(limit):
        with Session(db.engine) as session, session.begin():
            now = utc_now()
            notice = session.scalar(select(EmailNotice).where(
                EmailNotice.sent_at.is_(None), EmailNotice.attempts < 8,
                or_(EmailNotice.next_attempt.is_(None), EmailNotice.next_attempt <= now),
            ).order_by(EmailNotice.id).limit(1).with_for_update(skip_locked=True))
            if not notice:
                break
            recipient = session.get(User, notice.user_id)
            if not recipient or not recipient.is_active or not recipient.email:
                notice.attempts = 8
                continue
            try:
                send_mail(recipient.email, notice.subject, notice.body)
            except (OSError, ValueError, smtplib.SMTPException):
                notice.attempts += 1
                notice.next_attempt = now + timedelta(minutes=2 ** notice.attempts)
            else:
                notice.sent_at = now
                sent += 1
    return sent
