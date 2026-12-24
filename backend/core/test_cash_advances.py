"""Cash advances: expenses in the built-in "Cash Advance (Refill)" category.

Cash taken from a drawer that is to be put back. It lowers the drawer at
once, is refilled in one or more parts, and is never counted as a cost.
"""
from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from .models import (
    Branch,
    Business,
    CashAccount,
    Expense,
    ExpenseCategory,
    RoleConstants,
    User,
)
from .services import account_balances, refill_category


def _user(username, role, business, branch):
    return User.objects.create_user(
        username=username, password='testpass1234',
        role=role, business=business, branch=branch,
    )


class CashAdvanceTests(APITestCase):
    def setUp(self):
        self.biz = Business.objects.create(name='Advance Co', is_active=True)
        self.branch = Branch.objects.create(business=self.biz, name='Main')
        self.admin = _user('adv_admin', RoleConstants.BUSINESS_ADMIN, self.biz, self.branch)
        self.manager = _user('adv_mgr', RoleConstants.MANAGER, self.biz, self.branch)
        self.cashier = _user('adv_cash', RoleConstants.CASHIER, self.biz, self.branch)
        self.drawer = CashAccount.objects.create(
            business=self.biz, name='Drawer', opening_balance=Decimal('10000.00'),
        )
        self.normal = ExpenseCategory.objects.create(business=self.biz, name='Transport')

    def _advance(self, amount='5000.00'):
        self.client.force_authenticate(self.manager)
        resp = self.client.post('/api/expenses/', {
            'category': refill_category(self.biz).id,
            'description': 'Cash for 2 days',
            'amount': amount,
            'cash_account': self.drawer.id,
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        return resp.data

    def _refill(self, expense_id, amount, **extra):
        return self.client.post(
            f'/api/expenses/{expense_id}/refill/',
            {'amount': amount, **extra}, format='json',
        )

    def _balance(self):
        return account_balances(self.biz)[self.drawer.id]

    # ── category ─────────────────────────────────────────────────────────
    def test_category_list_includes_built_in_refill_category(self):
        self.client.force_authenticate(self.manager)
        resp = self.client.get('/api/expense-categories/')
        rows = resp.data['results'] if isinstance(resp.data, dict) else resp.data
        refill = [r for r in rows if r['is_refill']]
        self.assertEqual(len(refill), 1)
        self.assertEqual(refill[0]['name'], 'Cash Advance (Refill)')
        # Listing again does not create a second one.
        self.client.get('/api/expense-categories/')
        self.assertEqual(
            ExpenseCategory.objects.filter(
                business=self.biz, system_key=ExpenseCategory.REFILL
            ).count(), 1,
        )

    def test_built_in_category_cannot_be_renamed_or_deleted(self):
        category = refill_category(self.biz)
        self.client.force_authenticate(self.admin)
        url = f'/api/expense-categories/{category.id}/'
        resp = self.client.patch(url, {'name': 'Other'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        resp = self.client.delete(url)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        category.refresh_from_db()
        self.assertEqual(category.name, 'Cash Advance (Refill)')

    def test_is_refill_cannot_be_set_through_the_api(self):
        self.client.force_authenticate(self.admin)
        resp = self.client.post(
            '/api/expense-categories/',
            {'name': 'Sneaky', 'is_refill': True}, format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertFalse(resp.data['is_refill'])

    # ── advance and refill ───────────────────────────────────────────────
    def test_advance_lowers_drawer_and_refills_put_it_back(self):
        advance = self._advance('5000.00')
        self.assertTrue(advance['is_refill'])
        self.assertEqual(advance['refill_status'], 'PENDING')
        self.assertEqual(advance['refill_pending'], '5000.00')
        self.assertEqual(self._balance(), Decimal('5000.00'))

        resp = self._refill(advance['id'], '3000.00', note='Part back')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['refill_status'], 'PARTIAL')
        self.assertEqual(resp.data['refilled_amount'], '3000.00')
        self.assertEqual(resp.data['refill_pending'], '2000.00')
        self.assertEqual(resp.data['refills'][0]['recorded_by'], self.manager.id)
        self.assertEqual(self._balance(), Decimal('8000.00'))

        resp = self._refill(advance['id'], '2000.00')
        self.assertEqual(resp.data['refill_status'], 'REFILLED')
        self.assertEqual(self._balance(), Decimal('10000.00'))

    def test_cannot_refill_more_than_pending(self):
        advance = self._advance('5000.00')
        self._refill(advance['id'], '4000.00')
        resp = self._refill(advance['id'], '1000.01')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('1000.00', resp.data['detail'])

    def test_normal_expense_cannot_be_refilled(self):
        expense = Expense.objects.create(
            business=self.biz, category=self.normal, description='Bus',
            amount=Decimal('100.00'), expense_date=timezone.localdate(),
            cash_account=self.drawer,
        )
        self.client.force_authenticate(self.manager)
        resp = self._refill(expense.id, '50.00')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_refill_date_rules(self):
        advance = self._advance()
        tomorrow = timezone.localdate() + timedelta(days=1)
        resp = self._refill(advance['id'], '10.00', refill_date=tomorrow.isoformat())
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

        Expense.objects.filter(pk=advance['id']).update(expense_date=timezone.localdate())
        self.biz.backdate_limit_days = None
        self.biz.save(update_fields=['backdate_limit_days'])
        yesterday = timezone.localdate() - timedelta(days=1)
        resp = self._refill(advance['id'], '10.00', refill_date=yesterday.isoformat())
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('before the advance', resp.data['detail'])

    def test_cashier_cannot_refill(self):
        advance = self._advance()
        self.client.force_authenticate(self.cashier)
        resp = self._refill(advance['id'], '100.00')
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_other_business_cannot_refill(self):
        advance = self._advance()
        other = Business.objects.create(name='Other', is_active=True)
        intruder = _user(
            'adv_intruder', RoleConstants.MANAGER, other,
            Branch.objects.create(business=other, name='X'),
        )
        self.client.force_authenticate(intruder)
        resp = self._refill(advance['id'], '100.00')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_edit_cannot_undercut_refills_or_change_category(self):
        advance = self._advance('5000.00')
        self._refill(advance['id'], '3000.00')
        url = f"/api/expenses/{advance['id']}/"
        resp = self.client.patch(url, {'amount': '2999.99'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        resp = self.client.patch(url, {'category': self.normal.id}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        other_drawer = CashAccount.objects.create(business=self.biz, name='Drawer 2')
        resp = self.client.patch(url, {'cash_account': other_drawer.id}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        # Re-sending the same account (as the edit form does) is fine.
        resp = self.client.patch(url, {'cash_account': self.drawer.id}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        resp = self.client.patch(url, {'amount': '3000.00'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['refill_status'], 'REFILLED')

    def test_refill_status_filter(self):
        open_one = self._advance('1000.00')
        done = self._advance('500.00')
        self._refill(done['id'], '500.00')
        Expense.objects.create(
            business=self.biz, category=self.normal, description='Bus',
            amount=Decimal('100.00'), expense_date=timezone.localdate(),
        )

        def ids(value):
            resp = self.client.get('/api/expenses/', {'refill_status': value})
            rows = resp.data['results'] if isinstance(resp.data, dict) else resp.data
            return {r['id'] for r in rows}

        self.assertEqual(ids('pending'), {open_one['id']})
        self.assertEqual(ids('refilled'), {done['id']})

    # ── reports ──────────────────────────────────────────────────────────
    def test_advances_are_not_a_cost_and_show_as_asset(self):
        advance = self._advance('5000.00')
        self._refill(advance['id'], '1000.00')
        Expense.objects.create(
            business=self.biz, category=self.normal, description='Bus',
            amount=Decimal('100.00'), expense_date=timezone.localdate(),
            cash_account=self.drawer,
        )

        profit = self.client.get(reverse('report-profit')).data
        self.assertEqual(Decimal(str(profit['expenses'])), Decimal('100.00'))

        sheet = self.client.get(reverse('report-balance-sheet')).data
        self.assertEqual(Decimal(str(sheet['assets']['cash_advances'])), Decimal('4000.00'))

        summary = self.client.get(reverse('dashboard-summary')).data
        self.assertEqual(Decimal(str(summary['cash_advances_pending'])), Decimal('4000.00'))

        dash = self.client.get('/api/dashboard/').data
        self.assertEqual(Decimal(str(dash['expense_month'])), Decimal('100.00'))
