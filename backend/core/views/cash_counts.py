"""End of day: notes every person holds, and cash taken to the bank."""
from collections import OrderedDict
from decimal import Decimal

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from ..activity import describe_changes, log_activity, snapshot
from ..dates import parse_day
from ..models import (
    CASH_NOTES,
    ActivityLog,
    Branch,
    CashAccount,
    CashCount,
    CashDeposit,
    RoleConstants,
)
from ..permissions import IsCashierOrAbove, IsManagerOrAbove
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


def _visible(request, model):
    """Rows of ``model`` for ``?from=&to=&user=&branch=`` (dates default to
    today). A cashier gets only their own, manager+ everyone's."""
    user = request.user
    today = timezone.localdate()
    start = parse_day(request.query_params.get('from') or today, 'from')
    end = parse_day(request.query_params.get('to') or today, 'to')
    if not 0 <= (end - start).days < MAX_DAYS:
        raise ValidationError({'to': f'Choose a range of 1 to {MAX_DAYS} days.'})
    rows = model.objects.for_business(user.business).filter(
        date__gte=start, date__lte=end
    ).select_related('user', 'branch')
    if user.role not in RoleConstants.MANAGER_AND_ABOVE:
        rows = rows.filter(user=user)
    for name in ('user', 'branch'):
        value = request.query_params.get(name)
        if not value:
            continue
        if not value.isdecimal():
            raise ValidationError({name: 'Enter an id.'})
        rows = rows.filter(**{f'{name}_id': value})
    return rows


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
        counts = list(_visible(request, CashCount))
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


class CashDepositInputSerializer(serializers.Serializer):
    branch = serializers.PrimaryKeyRelatedField(queryset=Branch.objects.none())
    date = serializers.DateField(required=False, allow_null=True)
    amount = serializers.DecimalField(
        max_digits=12, decimal_places=2, min_value=Decimal('0.01')
    )
    from_account = serializers.PrimaryKeyRelatedField(queryset=CashAccount.objects.none())
    to_account = serializers.PrimaryKeyRelatedField(queryset=CashAccount.objects.none())
    note = serializers.CharField(
        max_length=200, required=False, allow_blank=True, default=''
    )

    def __init__(self, *args, business, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['branch'].queryset = Branch.objects.for_business(business)
        accounts = CashAccount.objects.for_business(business).filter(is_active=True)
        self.fields['from_account'].queryset = accounts.filter(type=CashAccount.CASH)
        self.fields['to_account'].queryset = accounts.filter(type=CashAccount.BANK)


def _deposit_row(deposit):
    return OrderedDict(
        id=deposit.id,
        user=deposit.user_id,
        username=deposit.username,
        full_name=deposit.user.full_name if deposit.user else '',
        branch=deposit.branch_id,
        branch_name=deposit.branch.name,
        date=deposit.date,
        amount=f'{deposit.amount:.2f}',
        from_account=deposit.from_account_id,
        from_account_name=deposit.from_account.name,
        to_account=deposit.to_account_id,
        to_account_name=deposit.to_account.name,
        note=deposit.note,
        created_at=deposit.created_at,
    )


class CashDepositView(APIView):
    """``GET``/``POST /api/cash-deposits/`` (all staff).

    GET takes the same filters as cash counts. POST records cash the caller
    took to the bank: it lowers the CASH account and raises the BANK account.
    A past date needs manager+ and the business back-date limit.
    """

    permission_classes = [IsCashierOrAbove]

    def get(self, request):
        deposits = list(
            _visible(request, CashDeposit).select_related(
                'user', 'branch', 'from_account', 'to_account'
            )
        )
        total = sum((deposit.amount for deposit in deposits), Decimal(0))
        return Response({
            'results': [_deposit_row(deposit) for deposit in deposits],
            'total': f'{total:.2f}',
        })

    def post(self, request):
        user = request.user
        ser = CashDepositInputSerializer(data=request.data, business=user.business)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data
        day = _past_date(user, data.pop('date', None), 'date') or timezone.localdate()
        deposit = CashDeposit.objects.create(
            business=user.business, user=user, username=user.username,
            date=day, **data,
        )
        return Response(_deposit_row(deposit), status=status.HTTP_201_CREATED)


class CashDepositDetailView(APIView):
    """``DELETE /api/cash-deposits/{id}/`` (manager+): undo a wrong deposit."""

    permission_classes = [IsManagerOrAbove]

    @transaction.atomic
    def delete(self, request, pk):
        deposit = get_object_or_404(
            CashDeposit.objects.for_business(request.user.business)
            .select_for_update(), pk=pk,
        )
        details = (
            f'{deposit.from_account.name} → {deposit.to_account.name}; '
            f'branch {deposit.branch.name}'
        )
        label = str(deposit)
        deposit.delete()
        log_activity(
            request.user, ActivityLog.DELETE, 'CASH_DEPOSIT', record_id=pk,
            label=label, details=details,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)
