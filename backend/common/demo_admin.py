"""Who may mark a connection as a demo environment.

DEMO_ADMIN_EMAILS is a comma-separated list. Empty means nobody, which is
the self-hosted default. The hosted install sets the addresses it trusts.
"""
import os


def demo_admin_emails():
    raw = os.environ.get('DEMO_ADMIN_EMAILS', '')
    return {email.strip().lower() for email in raw.split(',') if email.strip()}


def can_set_demo_flag(email):
    normalized = (email or '').strip().lower()
    return bool(normalized) and normalized in demo_admin_emails()
