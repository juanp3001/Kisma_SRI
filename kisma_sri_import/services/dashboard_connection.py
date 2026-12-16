"""Classify the existing Dashboard credential without contacting SRI.

A cached consultation or an authorized provider token is not necessarily a
reusable portal login. Do not copy or return credentials from this helper.
"""


def is_neutralized(value):
    return str(value or '').strip().lower() in ('true', '1', 'yes')


def connection_state(*, neutralized, installed, vat, saved, pending, last_attempt):
    if is_neutralized(neutralized):
        return 'neutralized'
    if not installed:
        return 'missing_dashboard'
    if not isinstance(vat, str) or len(vat.strip()) != 13 or not vat.strip().isascii() or not vat.strip().isdigit():
        return 'invalid_ruc'
    if not saved:
        return 'missing_credential'
    if pending:
        return 'pending'
    if last_attempt == 'reauthorize':
        return 'reauthorize'
    return 'ready'
