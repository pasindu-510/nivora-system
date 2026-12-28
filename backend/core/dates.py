"""Calendar-day filters for datetime columns, in the shop's time zone.

Do not use ``<field>__date``, ``TruncDay`` or ``TruncMonth`` on a
``DateTimeField``: on MySQL they rely on ``CONVERT_TZ``, which returns NULL
when the server has no time zone tables (usual on shared hosting), so queries
silently match nothing (B-26). Compare against local-midnight datetimes
instead; those are converted to UTC in Python.
"""
from datetime import date, datetime, time, timedelta

from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework.exceptions import ValidationError


def parse_day(value, name):
    if isinstance(value, date):
        return value
    try:
        parsed = parse_date(value)
    except ValueError:  # well formed but impossible, e.g. 2026-02-30
        parsed = None
    if parsed is None:
        raise ValidationError({name: 'Use YYYY-MM-DD.'})
    return parsed


def day_start(day, name='date'):
    """Aware datetime at local midnight of ``day`` (date or YYYY-MM-DD)."""
    return timezone.make_aware(datetime.combine(parse_day(day, name), time.min))


def day_end(day, name='date'):
    """Aware datetime at local midnight after ``day`` (exclusive upper bound)."""
    return day_start(parse_day(day, name) + timedelta(days=1))


def filter_local_dates(queryset, field, start=None, end=None):
    """Keep rows whose ``field`` falls on the local days ``start``..``end``."""
    if start:
        queryset = queryset.filter(**{f'{field}__gte': day_start(start, 'from')})
    if end:
        queryset = queryset.filter(**{f'{field}__lt': day_end(end, 'to')})
    return queryset
