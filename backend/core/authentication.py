"""JWT login that also records attendance.

The SPA sends ``X-Shop-Device`` only from a registered shop computer and only
while somebody is using it. Each such request stamps the signed-in user's row
for today with the server's time.
"""
import hashlib
import logging
from datetime import timedelta

from django.utils import timezone
from rest_framework_simplejwt.authentication import JWTAuthentication

from .models import AttendanceDay, ShopDevice

DEVICE_HEADER = 'X-Shop-Device'

#: ``last_seen`` is not rewritten more often than this.
WRITE_EVERY = timedelta(minutes=1)

logger = logging.getLogger(__name__)


def hash_device_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


def record_attendance(user, token):
    """Stamp today's row, if ``token`` is a shop computer of the user's business."""
    if not token or user.business_id is None:
        return
    device = ShopDevice.objects.filter(
        business_id=user.business_id, is_active=True,
        token_hash=hash_device_token(token),
    ).first()
    if device is None:
        return
    now = timezone.now()
    row, created = AttendanceDay.objects.get_or_create(
        user=user, date=timezone.localdate(now),
        defaults={
            'business_id': user.business_id, 'device': device,
            'first_seen': now, 'last_seen': now,
        },
    )
    if not created and now - row.last_seen >= WRITE_EVERY:
        AttendanceDay.objects.filter(pk=row.pk).update(last_seen=now)


class AttendanceJWTAuthentication(JWTAuthentication):
    def authenticate(self, request):
        result = super().authenticate(request)
        if result is not None:
            try:
                record_attendance(result[0], request.headers.get(DEVICE_HEADER))
            except Exception:  # attendance must never block the request
                logger.exception('Could not record attendance')
        return result
