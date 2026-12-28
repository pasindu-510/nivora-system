"""End-of-day cash count: how many of each note every person holds."""
from collections import OrderedDict

from django.db import transaction
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from ..activity import describe_changes, log_activity, snapshot
from ..dates import parse_day
from ..models import CASH_NOTES, ActivityLog, Branch, CashCount, RoleConstants
from ..permissions import IsCashierOrAbove
from ..serializers import _past_date

#: Longest range one request may ask for.
MAX_DAYS = 92
#: Far above any real count; keeps a typo out of the totals.
MAX_NOTES = 100000


class CashCountInputSerializer(serializers.Serializer):
    branch = serializers.PrimaryKeyRelatedField(queryset=Branch.objects.none())
    date = serializers.DateField(required=False, allow_null=True)

    def __init__(self, *args, business, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['branch'].queryset = Branch.objects.for_business(business)
        for value in CASH_NOTES:
            self.fields[f'note_{value}'] = serializers.IntegerField(
                min_value=0, max_value=MAX_NOTES, default=0
            )


def _row(count):
    row = OrderedDict(
        id=count.id,
        user=count.user_id,
        username=count.username,
        full_name=count.user.full_name if count.user else '',
        branch=count.branch_id,
        branch_name=count.branch.name,
        date=count.date,
    )
    for value in CASH_NOTES:
        row[f'note_{value}'] = getattr(count, f'note_{value}')
    row['total'] = f'{count.total:.2f}'
    row['updated_at'] = count.updated_at
    return row


class CashCountView(APIView):
    """``GET``/``POST /api/cash-counts/`` (all staff).

    GET ``?from=&to=&user=&branch=`` (dates default to today): a cashier gets
    only their own counts, manager+ everyone's.
    POST saves the caller's own count for a branch and day, replacing the one
    already there. A past date needs manager+ and the business back-date limit.
    """

    permission_classes = [IsCashierOrAbove]

    def get(self, request):
        user = request.user
        today = timezone.localdate()
        start = parse_day(request.query_params.get('from') or today, 'from')
        end = parse_day(request.query_params.get('to') or today, 'to')
        if not 0 <= (end - start).days < MAX_DAYS:
            raise ValidationError(
                {'to': f'Choose a range of 1 to {MAX_DAYS} days.'}
            )
        counts = CashCount.objects.for_business(user.business).filter(
            date__gte=start, date__lte=end
        ).select_related('user', 'branch')
        if user.role not in RoleConstants.MANAGER_AND_ABOVE:
            counts = counts.filter(user=user)
        for name in ('user', 'branch'):
            value = request.query_params.get(name)
            if not value:
                continue
            if not value.isdecimal():
                raise ValidationError({name: 'Enter an id.'})
            counts = counts.filter(**{f'{name}_id': value})
        counts = list(counts)
        return Response({
            'results': [_row(count) for count in counts],
            'total': f'{sum(count.total for count in counts):.2f}',
        })

    @transaction.atomic
    def post(self, request):
        user = request.user
        ser = CashCountInputSerializer(data=request.data, business=user.business)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        day = _past_date(user, data.pop('date', None), 'date') or timezone.localdate()
        branch = data.pop('branch')

        count, created = CashCount.objects.select_for_update().get_or_create(
            user=user, branch=branch, date=day,
            defaults={'business': user.business, 'username': user.username, **data},
        )
        if not created:
            before = snapshot(count)
            for name, value in data.items():
                setattr(count, name, value)
            details = describe_changes(before, snapshot(count))
            if details:
                count.save()
                log_activity(
                    user, ActivityLog.EDIT, 'CASH_COUNT', record_id=count.pk,
                    label=count, details=details,
                )
        return Response(
            _row(count),
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )
