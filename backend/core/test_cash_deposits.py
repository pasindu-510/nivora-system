"""Cash taken to the bank: moves money between two accounts."""
from datetime import timedelta
from decimal import Decimal

from django.utils import timezone
from rest_framework.test import APITestCase

from .models import (
    ActivityLog, Branch, Business, CashAccount, CashDeposit, Item, RoleConstants,
    StockLot, User,
)
from .services import account_balances, record_sale

URL = '/api/cash-deposits/'


class CashDepositTests(APITestCase):
    def setUp(self):
        self.biz = Business.objects.create(name='Dep Co', is_active=True)
        self.branch = Branch.objects.create(business=self.biz, name='Main')
        self.admin = self._user('cd_admin', RoleConstants.BUSINESS_ADMIN)
        self.manager = self._user('cd_mgr', RoleConstants.MANAGER)
        self.cashier = self._user('cd_cash', RoleConstants.CASHIER)
        self.till = self._account('Till', CashAccount.CASH, '1000')
        self.bank = self._account('Bank', CashAccount.BANK, '50')
        self.today = timezone.localdate()

    def _user(self, username, role):
        return User.objects.create_user(
            username=username, password='testpass1234', role=role,
            business=self.biz, branch=self.branch,
        )

    def _account(self, name, type_, opening='0', **kwargs):
        return CashAccount.objects.create(
            business=self.biz, name=name, type=type_,
            opening_balance=Decimal(opening), **kwargs)

    def _deposit(self, user, days_ago=None, /, **body):
        # Fresh instance: the cached business carries the back-date limit.
        self.client.force_authenticate(User.objects.get(pk=user.pk))
        if days_ago is not None:
            body['date'] = (self.today - timedelta(days=days_ago)).isoformat()
        return self.client.post(URL, {
            'branch': self.branch.id, 'amount': '300.50',
            'from_account': self.till.id, 'to_account': self.bank.id, **body,
        }, format='json')

    def _balances(self):
        balances = account_balances(self.biz)
        return balances[self.till.id], balances[self.bank.id]

    def test_every_role_can_deposit_and_balances_move(self):
        for number, user in enumerate((self.cashier, self.manager, self.admin), 1):
            res = self._deposit(user, note='Slip 7')
            self.assertEqual(res.status_code, 201, res.data)
            self.assertEqual(res.data['amount'], '300.50')
            self.assertEqual(res.data['user'], user.id)
            self.assertEqual(res.data['date'], self.today)
            moved = Decimal('300.50') * number
            self.assertEqual(self._balances(), (1000 - moved, 50 + moved))

    def test_balance_sheet_cash_total_is_unchanged(self):
        self._deposit(self.cashier)
        self.client.force_authenticate(self.admin)
        sheet = self.client.get('/api/reports/balance-sheet/').data
        self.assertEqual(sheet['assets']['cash'], Decimal('1050'))

    def test_invalid_deposits_are_rejected(self):
        closed = self._account('Old bank', CashAccount.BANK, is_active=False)
        cases = [
            {'amount': '0'}, {'amount': '-1'}, {'amount': '1.005'}, {'amount': 'x'},
            {'from_account': self.bank.id}, {'to_account': self.till.id},
            {'to_account': closed.id}, {'to_account': None}, {'branch': None},
            {'note': 'x' * 201},
        ]
        for body in cases:
            self.assertEqual(self._deposit(self.manager, **body).status_code, 400, body)
        self.assertFalse(CashDeposit.objects.exists())

    def test_backdating_follows_the_business_limit(self):
        for limit, user, days_ago, expected in [
            (0, self.manager, 1, 400), (3, self.manager, 3, 201),
            (3, self.admin, 4, 400), (None, self.cashier, 1, 400),
            (None, self.admin, -1, 400), (0, self.cashier, 0, 201),
        ]:
            self.biz.backdate_limit_days = limit
            self.biz.save(update_fields=['backdate_limit_days'])
            res = self._deposit(user, days_ago)
            self.assertEqual(res.status_code, expected, (limit, days_ago))

    def test_cashier_lists_only_their_own(self):
        self._deposit(self.manager, amount='100')
        self._deposit(self.cashier, amount='20')
        self._deposit(self.cashier, amount='5')
        res = self.client.get(URL)
        self.assertEqual({r['user'] for r in res.data['results']}, {self.cashier.id})
        self.assertEqual(res.data['total'], '25.00')
        self.client.force_authenticate(self.manager)
        res = self.client.get(URL)
        self.assertEqual((len(res.data['results']), res.data['total']), (3, '125.00'))

    def test_removing_puts_the_money_back_and_is_logged(self):
        pk = self._deposit(self.cashier).data['id']
        self.assertEqual(self.client.delete(f'{URL}{pk}/').status_code, 403)
        self.client.force_authenticate(self.manager)
        self.assertEqual(self.client.delete(f'{URL}{pk}/').status_code, 204)
        self.assertEqual(self._balances(), (1000, 50))
        log = ActivityLog.objects.get(record_type='CASH_DEPOSIT')
        self.assertEqual(log.record_id, pk)
        self.assertIn('300.50', log.label)
        self.assertIn('Till → Bank', log.details)
        self.assertEqual(self.client.delete(f'{URL}{pk}/').status_code, 404)

    def test_account_with_deposits_cannot_be_deleted(self):
        self._deposit(self.cashier)
        self.client.force_authenticate(self.admin)
        for account in (self.till, self.bank):
            res = self.client.delete(f'/api/cash-accounts/{account.id}/')
            self.assertEqual(res.status_code, 400)

    def test_deposit_survives_deleting_the_user(self):
        self._deposit(self.cashier)
        self.cashier.delete()
        self.client.force_authenticate(self.manager)
        row = self.client.get(URL).data['results'][0]
        self.assertEqual((row['user'], row['username']), (None, 'cd_cash'))

    def test_installment_cash_enters_the_account_and_can_be_deposited(self):
        item = Item.objects.create(
            business=self.biz, code='F1', name='Fan', selling_price=Decimal('200'),
            stock_quantity=5)
        StockLot.objects.create(
            business=self.biz, branch=self.branch, item=item, quantity_total=5,
            quantity_remaining=5, unit_cost=Decimal('10'), source=StockLot.OPENING)
        sale = record_sale(
            business=self.biz, branch=self.branch, created_by=self.cashier,
            lines=[{'item': item, 'quantity': 1}], is_single_payment=False,
            down_payment=Decimal('0'), number_of_installments=2)
        self.client.force_authenticate(self.cashier)
        res = self.client.post(f'/api/sales/{sale.id}/pay_installment/', {
            'installment': sale.installments.order_by('number').first().id,
            'amount': '60', 'method': 'CASH', 'cash_account': self.till.id,
        }, format='json')
        self.assertEqual(res.status_code, 200, res.data)
        self.assertEqual(self._balances(), (1060, 50))
        self._deposit(self.cashier, amount='60')
        self.assertEqual(self._balances(), (1000, 110))
