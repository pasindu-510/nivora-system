"""Brute-force protection for password logins (API and Django admin).

Failed attempts are counted per username (not per IP: behind the shared
host's proxy every client can appear to come from the same address, and a
per-IP limit would lock out a whole shop). After ``LOGIN_MAX_FAILURES``
failures inside ``LOGIN_LOCKOUT_SECONDS`` that username is refused until the
window expires. A successful login clears the counter.

The counter lives in the default cache. Production uses a file-based cache
(settings.CACHES) so every Passenger worker process sees the same count.
"""
import hashlib

from django.conf import settings
from django.core.cache import cache

KEY_PREFIX = 'login-failures:'


def _key(username):
    normalized = (username or '').strip().lower()
    return KEY_PREFIX + hashlib.sha256(normalized.encode()).hexdigest()


def is_locked(username):
    """True when this username has used up its failed attempts."""
    return cache.get(_key(username), 0) >= settings.LOGIN_MAX_FAILURES


def record_failure(username):
    """Count one failed attempt; the window starts at the first failure."""
    key = _key(username)
    if cache.add(key, 1, settings.LOGIN_LOCKOUT_SECONDS):
        return
    try:
        cache.incr(key)
    except ValueError:  # expired between add() and incr()
        cache.add(key, 1, settings.LOGIN_LOCKOUT_SECONDS)


def reset(username):
    cache.delete(_key(username))


def lockout_message():
    minutes = max(1, settings.LOGIN_LOCKOUT_SECONDS // 60)
    return (
        'Too many failed login attempts for this account. '
        f'Try again in {minutes} minutes.'
    )
