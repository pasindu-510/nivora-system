"""End-of-day cash count: notes per user, branch and day."""
from datetime import timedelta

from django.utils import timezone
from rest_framework.test import APITestCase

from .models import ActivityLog, Branch, Business, CashCount, RoleConstants, User

URL = '/api/cash-counts/'


class CashCountTests(APITestCase):
    def setUp(self):
        self.biz = Business.objects.create(name='Count Co', is_active=True)
        self.branch = Branch.objects.create(business=self.biz, name='Main')
        self.admin = self._user('cc_admin', RoleConstants.BUSINESS_ADMIN)
        self.manager = self._user('cc_mgr', RoleConstants.MANAGER)
        self.cashier = self._user('cc_cash', RoleConstants.CASHIER)
        self.today = timezone.localdate()

    def _user(self, username, role):
        return User.objects.create_user(
            username=username, password='testpass1234', role=role,
            business=self.biz, branch=self.branch,
        )

    def _limit(self, days):
        self.biz.backdate_limit_days = days
        self.biz.save(update_fields=['backdate_limit_days'])

    def _save(self, user, days_ago=None, /, **body):
        # Fresh instance: the cached business carries the back-date limit.
        self.client.force_authenticate(User.objects.get(pk=user.pk))
        if days_ago is not None:
            body['date'] = (self.today - timedelta(days=days_ago)).isoformat()
        return self.client.post(
            URL, {'branch': self.branch.id, **body}, format='json')

    def test_every_role_can_count_today(self):
        for user in (self.cashier, self.manager, self.admin):
            res = self._save(
                user, note_10=1, note_20=1, note_50=1, note_100=1,
                note_500=1, note_1000=1, note_2000=1, note_5000=1)
            self.assertEqual(res.status_code, 201, res.data)
            self.assertEqual(res.data['total'], '8680.00')
            self.assertEqual(res.data['date'], self.today)
            self.assertEqual(res.data['user'], user.id)

    def test_cashier_can_send_today_but_never_another_day(self):
        self.assertEqual(self._save(self.cashier, 0).status_code, 201)
        for limit in (0, 5, None):
            self._limit(limit)
            for days_ago in (1, -1):
                res = self._save(self.cashier, days_ago, note_10=1)
                self.assertEqual(res.status_code, 400, (limit, days_ago))
                self.assertIn('date', res.data)
        self.assertEqual(CashCount.objects.count(), 1)

    def test_manager_and_admin_backdate_only_within_the_limit(self):
        cases = [(0, 1, 400), (3, 3, 201), (3, 4, 400), (None, 400, 201),
                 (None, -1, 400)]
        for user in (self.manager, self.admin):
            for limit, days_ago, expected in cases:
                self._limit(limit)
                res = self._save(user, days_ago, note_10=1)
                self.assertEqual(res.status_code, expected, (limit, days_ago))

    def test_saving_again_replaces_the_count_and_is_logged(self):
        first = self._save(self.cashier, note_100=2, note_500=1)
        second = self._save(self.cashier, note_100=5)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.data['id'], first.data['id'])
        self.assertEqual(second.data['total'], '500.00')
        log = ActivityLog.objects.get(record_type='CASH_COUNT')
        self.assertIn('note 100: 2 → 5', log.details)
        self.assertIn('note 500: 1 → 0', log.details)
        # Saving the same figures is not a change.
        self._save(self.cashier, note_100=5)
        self.assertEqual(ActivityLog.objects.count(), 1)

    def test_count_always_belongs_to_the_caller(self):
        res = self._save(self.cashier, user=self.manager.id, note_10=1)
        self.assertEqual(res.data['user'], self.cashier.id)

    def test_invalid_counts_are_rejected(self):
        for value in (-1, 1.5, 100001, 'x', None):
            res = self._save(self.cashier, note_50=value)
            self.assertEqual(res.status_code, 400, value)
        self.client.force_authenticate(self.cashier)
        self.assertEqual(self.client.post(URL, {}, format='json').status_code, 400)
        self.assertFalse(CashCount.objects.exists())

    def test_cashier_reads_only_their_own_counts(self):
        self._save(self.manager, note_1000=1)
        self._save(self.cashier, note_100=1)
        self.client.force_authenticate(self.cashier)
        res = self.client.get(URL)
        self.assertEqual([r['user'] for r in res.data['results']], [self.cashier.id])
        self.assertEqual(res.data['total'], '100.00')
        res = self.client.get(URL, {'user': self.manager.id})
        self.assertEqual(res.data['results'], [])

    def test_manager_sees_everyone_with_total_and_filters(self):
        self._limit(None)
        self._save(self.manager, 2, note_5000=1)
        self._save(self.manager, note_1000=1)
        self._save(self.cashier, note_100=1)
        self.client.force_authenticate(self.manager)
        res = self.client.get(URL)
        self.assertEqual(len(res.data['results']), 2)
        self.assertEqual(res.data['total'], '1100.00')
        res = self.client.get(URL, {'user': self.cashier.id})
        self.assertEqual(res.data['total'], '100.00')
        start = (self.today - timedelta(days=2)).isoformat()
        res = self.client.get(URL, {'from': start, 'branch': self.branch.id})
        self.assertEqual(res.data['total'], '6100.00')
        for params in ({'from': 'x'}, {'user': 'x'}, {'from': '2020-01-01'}):
            self.assertEqual(self.client.get(URL, params).status_code, 400, params)

    def test_count_survives_deleting_the_user(self):
        self._save(self.cashier, note_100=1)
        self.cashier.delete()
        self.client.force_authenticate(self.manager)
        row = self.client.get(URL).data['results'][0]
        self.assertEqual((row['user'], row['username']), (None, 'cc_cash'))
