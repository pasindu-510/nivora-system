"""Security hardening: login lockout, API docs access, password rules,
deactivated-business logo writes, production secret-key guard."""
import os
import subprocess
import sys
from pathlib import Path

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase

from .models import Branch, Business, RoleConstants, User

PASSWORD = 'testpass1234'


def _business(name='Sec Co'):
    return Business.objects.create(name=name, is_active=True)


def _user(username, role, business, **extra):
    return User.objects.create_user(
        username=username, password=PASSWORD, role=role, business=business, **extra
    )


@override_settings(LOGIN_MAX_FAILURES=3, LOGIN_LOCKOUT_SECONDS=900)
class ApiLoginLockoutTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.biz = _business()
        _user('owner', RoleConstants.BUSINESS_ADMIN, self.biz)

    def _login(self, password, username='owner'):
        return self.client.post(
            reverse('api-login'),
            {'username': username, 'password': password},
            format='json',
        )

    def test_locks_after_max_failures_even_with_right_password(self):
        for _ in range(3):
            self.assertEqual(self._login('wrong').status_code, status.HTTP_400_BAD_REQUEST)
        resp = self._login(PASSWORD)
        self.assertEqual(resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertIn('Too many failed login attempts', resp.data['detail'])

    def test_username_case_and_spaces_share_one_counter(self):
        for name in ('owner', 'OWNER', ' Owner '):
            self._login('wrong', username=name)
        self.assertEqual(self._login(PASSWORD).status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_success_clears_the_counter(self):
        self._login('wrong')
        self._login('wrong')
        self.assertEqual(self._login(PASSWORD).status_code, status.HTTP_200_OK)
        self._login('wrong')
        self._login('wrong')
        self.assertEqual(self._login(PASSWORD).status_code, status.HTTP_200_OK)

    def test_other_usernames_are_not_affected(self):
        _user('cashier', RoleConstants.CASHIER, self.biz)
        for _ in range(3):
            self._login('wrong')
        self.assertEqual(
            self._login(PASSWORD, username='cashier').status_code, status.HTTP_200_OK
        )

    def test_missing_fields_do_not_count(self):
        for _ in range(5):
            self.client.post(reverse('api-login'), {'username': 'owner'}, format='json')
        self.assertEqual(self._login(PASSWORD).status_code, status.HTTP_200_OK)

    def test_deactivated_business_is_not_counted_as_a_wrong_password(self):
        self.biz.is_active = False
        self.biz.save()
        for _ in range(4):
            self.assertEqual(self._login(PASSWORD).status_code, status.HTTP_400_BAD_REQUEST)
        self.biz.is_active = True
        self.biz.save()
        self.assertEqual(self._login(PASSWORD).status_code, status.HTTP_200_OK)


@override_settings(LOGIN_MAX_FAILURES=3, LOGIN_LOCKOUT_SECONDS=900)
class AdminLoginLockoutTests(TestCase):
    def setUp(self):
        cache.clear()
        User.objects.create_superuser(
            username='root', password=PASSWORD, role=RoleConstants.SUPER_ADMIN
        )
        self.url = reverse('admin:login')

    def _login(self, password):
        return self.client.post(self.url, {'username': 'root', 'password': password})

    def test_right_password_logs_in(self):
        self.assertEqual(self._login(PASSWORD).status_code, 302)

    def test_locks_after_max_failures(self):
        for _ in range(3):
            self.assertEqual(self._login('wrong').status_code, 200)
        resp = self._login(PASSWORD)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp['Location'], self.url)
        self.assertNotIn('_auth_user_id', self.client.session)


class ApiDocsAccessTests(APITestCase):
    def setUp(self):
        self.biz = _business()

    def test_anonymous_gets_no_schema_or_docs(self):
        for name in ('schema', 'swagger-ui'):
            resp = self.client.get(reverse(name))
            self.assertIn(resp.status_code, (401, 403), name)

    def test_business_staff_gets_no_schema(self):
        self.client.force_authenticate(_user('owner', RoleConstants.BUSINESS_ADMIN, self.biz))
        self.assertEqual(self.client.get(reverse('schema')).status_code, 403)

    def test_platform_staff_session_sees_docs(self):
        User.objects.create_superuser(
            username='root', password=PASSWORD, role=RoleConstants.SUPER_ADMIN
        )
        self.client.login(username='root', password=PASSWORD)
        self.assertEqual(self.client.get(reverse('schema')).status_code, 200)
        self.assertEqual(self.client.get(reverse('swagger-ui')).status_code, 200)


class PasswordRulesTests(APITestCase):
    def setUp(self):
        self.biz = _business()
        self.branch = Branch.objects.create(business=self.biz, name='Main')
        self.admin = _user('owner', RoleConstants.BUSINESS_ADMIN, self.biz)
        self.client.force_authenticate(self.admin)

    def _create(self, username, password):
        return self.client.post(
            reverse('user-list'),
            {'username': username, 'password': password, 'role': RoleConstants.CASHIER},
            format='json',
        )

    def test_common_password_rejected(self):
        resp = self._create('nimal', 'password123')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('password', resp.data)

    def test_numeric_password_rejected(self):
        resp = self._create('nimal', '73829104')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_password_like_username_rejected(self):
        resp = self._create('kasunperera', 'kasunperera1')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_strong_password_accepted(self):
        resp = self._create('nimal', 'Blue-Kettle-4821')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

    def test_reset_to_weak_password_rejected(self):
        staff = _user('saman', RoleConstants.CASHIER, self.biz)
        resp = self.client.patch(
            reverse('user-detail', kwargs={'pk': staff.pk}),
            {'password': '12345678'}, format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        staff.refresh_from_db()
        self.assertTrue(staff.check_password(PASSWORD))

    def test_update_without_password_still_works(self):
        staff = _user('saman', RoleConstants.CASHIER, self.biz)
        resp = self.client.patch(
            reverse('user-detail', kwargs={'pk': staff.pk}),
            {'full_name': 'Saman Kumara'}, format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)


class DeactivatedBusinessLogoTests(APITestCase):
    def test_logo_write_refused(self):
        biz = _business()
        admin = _user('owner', RoleConstants.BUSINESS_ADMIN, biz)
        biz.is_active = False
        biz.save()
        self.client.force_authenticate(admin)
        self.assertEqual(self.client.delete(reverse('business-logo')).status_code, 403)
        self.assertEqual(self.client.get(reverse('business-logo')).status_code, 403)


class SecretKeyGuardTests(TestCase):
    """settings.py refuses to load with MySQL and the development key."""

    def _load_settings(self, **env):
        backend = Path(__file__).resolve().parent.parent
        child_env = {
            k: v for k, v in os.environ.items()
            if k not in ('DJANGO_SECRET_KEY', 'DB_ENGINE')
        }
        child_env.update(env)
        return subprocess.run(
            [sys.executable, '-c', 'import shopapi.settings'],
            cwd=backend, env=child_env, capture_output=True, text=True,
        )

    def test_mysql_without_key_refuses_to_start(self):
        result = self._load_settings(DB_ENGINE='mysql', DJANGO_SECRET_KEY='')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('DJANGO_SECRET_KEY is not set', result.stderr)

    def test_mysql_with_key_loads(self):
        result = self._load_settings(DB_ENGINE='mysql', DJANGO_SECRET_KEY='x' * 50)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_local_sqlite_without_key_loads(self):
        result = self._load_settings(DJANGO_SECRET_KEY='')
        self.assertEqual(result.returncode, 0, result.stderr)
