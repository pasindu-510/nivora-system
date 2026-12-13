"""Attendance: shop computers and each employee's first/last use per day."""
import secrets
from collections import OrderedDict

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from ..activity import log_activity
from ..authentication import hash_device_token
from ..models import ActivityLog, AttendanceDay, ShopDevice, User
from ..permissions import IsBusinessAdmin

#: Longest range one request may ask for.
MAX_DAYS = 92


def _device_row(device):
    return OrderedDict(
        id=device.id, name=device.name, created_at=device.created_at,
    )


class ShopDeviceView(APIView):
    """``GET``/``POST /api/shop-devices/`` (business_admin).

    Registering returns the device's secret ``token`` once; the browser keeps it.
    """

    permission_classes = [IsBusinessAdmin]

    def get(self, request):
        devices = ShopDevice.objects.for_business(request.user.business).filter(
            is_active=True
        )
        return Response([_device_row(d) for d in devices])

    @transaction.atomic
    def post(self, request):
        name = str(request.data.get('name') or '').strip()
        if not name or len(name) > 100:
            raise ValidationError({'name': 'Enter a name of up to 100 characters.'})
        token = secrets.token_urlsafe(32)
        device = ShopDevice.objects.create(
            business=request.user.business, name=name,
            token_hash=hash_device_token(token), registered_by=request.user,
        )
        log_activity(
            request.user, ActivityLog.EDIT, 'SHOP_DEVICE', record_id=device.pk,
            label=name, details='registered as a shop computer',
        )
        return Response(
            {**_device_row(device), 'token': token},
            status=status.HTTP_201_CREATED,
        )


class ShopDeviceDetailView(APIView):
    """``DELETE /api/shop-devices/{id}/`` — stop counting that computer."""

    permission_classes = [IsBusinessAdmin]

    @transaction.atomic
    def delete(self, request, pk):
        device = get_object_or_404(
            ShopDevice, pk=pk, business=request.user.business, is_active=True
        )
        device.is_active = False
        device.save(update_fields=['is_active', 'updated_at'])
        log_activity(
            request.user, ActivityLog.DELETE, 'SHOP_DEVICE', record_id=device.pk,
            label=device.name, details='removed from shop computers',
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class AttendancePingView(APIView):
    """``POST /api/attendance/ping/`` — "someone is still working".

    Authentication does the recording; there is nothing else to do.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        return Response(status=status.HTTP_204_NO_CONTENT)


class AttendanceView(APIView):
    """``GET /api/attendance/?from=&to=&user=`` (business_admin).

    One row per person per day, newest day first. Both dates default to today;
    for a single day, active users with no record are listed too.
    """

    permission_classes = [IsBusinessAdmin]

    def get(self, request):
        business = request.user.business
        today = timezone.localdate()
        start = self._date(request, 'from', today)
        end = self._date(request, 'to', today)
        if not 0 <= (end - start).days < MAX_DAYS:
            raise ValidationError(
                {'to': f'Choose a range of 1 to {MAX_DAYS} days.'}
            )

        records = AttendanceDay.objects.for_business(business).filter(
            date__gte=start, date__lte=end
        ).select_related('user', 'device').order_by('-date', 'first_seen')
        users = User.objects.filter(business=business, is_active=True)
        user_id = request.query_params.get('user')
        if user_id:
            if not user_id.isdecimal():
                raise ValidationError({'user': 'Enter an id.'})
            records = records.filter(user_id=user_id)
            users = users.filter(pk=user_id)

        rows = [self._row(r.user, r.date, r) for r in records]
        if start == end:
            seen = {row['user_id'] for row in rows}
            rows += [
                self._row(user, start, None)
                for user in users.order_by('username') if user.pk not in seen
            ]
        return Response(rows)

    @staticmethod
    def _date(request, name, default):
        raw = request.query_params.get(name)
        if not raw:
            return default
        try:
            value = parse_date(raw)
        except ValueError:
            value = None
        if value is None:
            raise ValidationError({name: 'Use YYYY-MM-DD.'})
        return value

    @staticmethod
    def _row(user, date, record):
        return OrderedDict(
            user_id=user.pk,
            username=user.username,
            full_name=user.full_name,
            role=user.role,
            date=date,
            start=record.first_seen if record else None,
            end=record.last_seen if record else None,
            minutes=int(
                (record.last_seen - record.first_seen).total_seconds() // 60
            ) if record else None,
            device=record.device.name if record and record.device else '',
        )
