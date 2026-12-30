import base64
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser, User
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, override_settings
from revproxy.views import ProxyView

from dashboard.views.flower_proxy_view import FlowerProxyView


@override_settings(FLOWER_USER='flower', FLOWER_PASSWORD='secret')
class TestFlowerProxyView(SimpleTestCase):

    def send_request(self, user, **headers):
        request = RequestFactory().get('/flower/', **headers)
        request.user = user
        return FlowerProxyView.as_view()(request, path='flower/')

    def test_adds_credentials_for_superuser(self):
        captured = {}

        def fake_dispatch(view, request, path):
            captured.update(view.get_request_headers())
            return HttpResponse()

        with patch.object(ProxyView, 'dispatch', fake_dispatch):
            # credentials sent by the browser must be replaced
            self.send_request(
                User(username='admin', is_superuser=True),
                HTTP_AUTHORIZATION='Token browser'
            )
        expected = base64.b64encode(b'flower:secret').decode()
        self.assertEqual(captured['Authorization'], f'Basic {expected}')

    def test_rejects_other_users(self):
        with patch.object(ProxyView, 'dispatch') as mock_dispatch:
            with self.assertRaises(PermissionDenied):
                self.send_request(User(username='user'))
            response = self.send_request(AnonymousUser())
            self.assertEqual(response.status_code, 302)
            mock_dispatch.assert_not_called()
