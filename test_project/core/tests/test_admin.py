import json

from django.contrib import admin
from django.contrib.auth.models import User
from django.contrib.messages.storage.fallback import FallbackStorage
from django.test import RequestFactory, TestCase

from djangoql.admin import DjangoQLSearchMixin

from ..models import Book


try:
    from django.core.urlresolvers import reverse
except ImportError:  # Django 2.0
    from django.urls import reverse


TOGGLE_JS_PATH = 'djangoql/js/completion_admin_toggle.js'


class GetSearchFieldsAdmin(DjangoQLSearchMixin, admin.ModelAdmin):
    def get_search_fields(self, request):
        return ('name',)


class RequestUserSearchFieldsAdmin(DjangoQLSearchMixin, admin.ModelAdmin):
    def get_search_fields(self, request):
        if request.user.is_superuser:
            return ('name',)
        return ('author__username',)


class DefaultSearchAdmin(DjangoQLSearchMixin, admin.ModelAdmin):
    pass


class LegacySearchModeToggleAdmin(DjangoQLSearchMixin, admin.ModelAdmin):
    search_fields = ('name',)

    def search_mode_toggle_enabled(self):
        return True


class VarArgsSearchModeToggleAdmin(DjangoQLSearchMixin, admin.ModelAdmin):
    search_fields = ('name',)

    def search_mode_toggle_enabled(self, *args):
        return True


class RaisingTypeErrorAdmin(DjangoQLSearchMixin, admin.ModelAdmin):
    search_fields = ('name',)

    def search_mode_toggle_enabled(self, request=None):
        raise TypeError('boom')


class DjangoQLAdminTest(TestCase):
    def setUp(self):
        self.credentials = {'username': 'test', 'password': 'lol'}
        User.objects.create_superuser(email='herp@derp.rr', **self.credentials)

    def get_json(self, url, status=200, **kwargs):
        response = self.client.get(url, **kwargs)
        self.assertEqual(status, response.status_code)
        try:
            return json.loads(response.content.decode('utf8'))
        except ValueError:
            self.fail('Not a valid json')

    def test_introspections(self):
        url = reverse('admin:core_book_djangoql_introspect')
        # unauthorized request should be redirected
        response = self.client.get(url)
        self.assertEqual(302, response.status_code)
        self.assertTrue(self.client.login(**self.credentials))
        # authorized request should be served
        introspections = self.get_json(url)
        self.assertEqual('core.book', introspections['current_model'])
        for model in ('core.book', 'auth.user', 'auth.group'):
            self.assertIn(model, introspections['models'])

    def test_introspection_suggestion_api_url(self):
        self.assertTrue(self.client.login(**self.credentials))
        for app in ['admin', 'zaibatsu']:
            url = reverse('%s:auth_user_djangoql_introspect' % app)
            introspections = self.get_json(url)
            self.assertEqual(
                reverse('%s:auth_user_djangoql_suggestions' % app),
                introspections['suggestions_api_url'],
            )

    def test_djangoql_syntax_help(self):
        for app in ['admin', 'zaibatsu']:
            url = reverse('%s:djangoql_syntax_help' % app)
            # unauthorized request should be redirected
            response = self.client.get(url)
            self.assertEqual(302, response.status_code)
            self.assertTrue(self.client.login(**self.credentials))
            # authorized request should be served
            response = self.client.get(url)
            self.assertEqual(200, response.status_code)
            self.client.logout()

    def test_suggestions(self):
        url = reverse('admin:core_book_djangoql_suggestions')
        # unauthorized request should be redirected
        response = self.client.get(url)
        self.assertEqual(302, response.status_code)
        # authorize for the next checks
        self.assertTrue(self.client.login(**self.credentials))

        # field parameter is mandatory
        r = self.get_json(url, status=400)
        self.assertEqual(r.get('error'), '"field" parameter is required')

        # check for unknown fields
        r = self.get_json(url, status=400, data={'field': 'gav'})
        self.assertEqual(r.get('error'), 'Unknown field: gav')
        r = self.get_json(url, status=400, data={'field': 'x.y'})
        self.assertEqual(r.get('error'), 'Unknown model: core.x')
        r = self.get_json(url, status=400, data={'field': 'auth.user.lol'})
        self.assertEqual(r.get('error'), 'Unknown field: lol')

        # field with choices
        r = self.get_json(url, data={'field': 'genre'})
        self.assertEqual(r, {
            'page': 1,
            'has_next': False,
            'items': ['Drama', 'Comics', 'Other'],
        })

        # test that search is working
        r = self.get_json(url, data={'field': 'genre', 'search': 'o'})
        self.assertEqual(r, {
            'page': 1,
            'has_next': False,
            'items': ['Comics', 'Other'],
        })

        # ensure that page parameter is checked correctly
        r = self.get_json(url, status=400, data={'field': 'genre', 'page': 'x'})
        self.assertEqual(
            r.get('error'),
            "invalid literal for int() with base 10: 'x'",
        )
        r = self.get_json(url, status=400, data={'field': 'genre', 'page': '0'})
        self.assertEqual(
            r.get('error'),
            'page must be an integer starting from 1',
        )

        # check that paging after results end works correctly
        r = self.get_json(url, data={'field': 'genre', 'page': 2})
        self.assertEqual(r, {
            'page': 2,
            'has_next': False,
            'items': [],
        })

    def test_query(self):
        url = reverse('admin:core_book_changelist') + '?q=price=0'
        self.assertTrue(self.client.login(**self.credentials))
        response = self.client.get(url)
        # There should be no error at least
        self.assertEqual(200, response.status_code)


class SearchModeToggleTestCase(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = User.objects.create_superuser(
            username='test',
            email='herp@derp.rr',
            password='lol',
        )
        self.murder = Book.objects.create(
            name='Murder',
            author=self.user,
        )
        Book.objects.create(
            name='Comedy',
            author=self.user,
        )

    def make_request(self, data=None, with_user=True):
        request = self.factory.get('/admin/core/book/', data or {})
        request.session = {}
        request._messages = FallbackStorage(request)
        if with_user:
            request.user = self.user
        return request

    def test_get_search_fields_enables_toggle(self):
        model_admin = GetSearchFieldsAdmin(Book, admin.site)
        request = self.make_request()
        self.assertTrue(model_admin.search_mode_toggle_enabled(request))
        self.assertTrue(model_admin.search_mode_toggle_enabled())
        self.assertIn(TOGGLE_JS_PATH, str(model_admin.media))

    def test_get_search_fields_search_results(self):
        model_admin = GetSearchFieldsAdmin(Book, admin.site)
        queryset = Book.objects.all()
        request = self.make_request()
        results, _ = model_admin.get_search_results(
            request,
            queryset,
            'Murder',
        )
        self.assertEqual(list(results), [self.murder])

        request = self.make_request({'q-l': 'on'})
        results, _ = model_admin.get_search_results(
            request,
            queryset,
            'name="Murder"',
        )
        self.assertEqual(list(results), [self.murder])

    def test_request_user_search_fields(self):
        model_admin = RequestUserSearchFieldsAdmin(Book, admin.site)
        request = self.make_request()
        self.assertTrue(model_admin.search_mode_toggle_enabled(request))
        results, _ = model_admin.get_search_results(
            request,
            Book.objects.all(),
            'Murder',
        )
        self.assertEqual(list(results), [self.murder])
        # media has no request: falls back instead of crashing
        self.assertNotIn(TOGGLE_JS_PATH, str(model_admin.media))

    def test_request_user_search_fields_attribute_error(self):
        model_admin = RequestUserSearchFieldsAdmin(Book, admin.site)
        request = self.make_request(with_user=False)
        with self.assertRaises(AttributeError):
            model_admin.search_mode_toggle_enabled(request)
        with self.assertRaises(AttributeError):
            model_admin.get_search_results(
                request,
                Book.objects.all(),
                'Murder',
            )

    def test_default_search_admin(self):
        model_admin = DefaultSearchAdmin(Book, admin.site)
        request = self.make_request()
        self.assertFalse(model_admin.search_mode_toggle_enabled())
        self.assertFalse(model_admin.search_mode_toggle_enabled(request))
        self.assertNotIn(TOGGLE_JS_PATH, str(model_admin.media))
        results, _ = model_admin.get_search_results(
            request,
            Book.objects.all(),
            'name="Murder"',
        )
        self.assertEqual(list(results), [self.murder])

    def test_legacy_search_mode_toggle_enabled(self):
        model_admin = LegacySearchModeToggleAdmin(Book, admin.site)
        queryset = Book.objects.all()
        request = self.make_request()
        results, _ = model_admin.get_search_results(
            request,
            queryset,
            'Murder',
        )
        self.assertEqual(list(results), [self.murder])

        request = self.make_request({'q-l': 'on'})
        results, _ = model_admin.get_search_results(
            request,
            queryset,
            'name="Murder"',
        )
        self.assertEqual(list(results), [self.murder])
        self.assertIn(TOGGLE_JS_PATH, str(model_admin.media))

    def test_varargs_search_mode_toggle_enabled(self):
        model_admin = VarArgsSearchModeToggleAdmin(Book, admin.site)
        request = self.make_request()
        results, _ = model_admin.get_search_results(
            request,
            Book.objects.all(),
            'Murder',
        )
        self.assertEqual(list(results), [self.murder])

    def test_search_mode_toggle_type_error_propagates(self):
        model_admin = RaisingTypeErrorAdmin(Book, admin.site)
        request = self.make_request()
        with self.assertRaises(TypeError):
            model_admin.get_search_results(
                request,
                Book.objects.all(),
                'Murder',
            )
