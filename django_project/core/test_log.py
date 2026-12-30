import logging
import sys

from django.core import mail
from django.test import RequestFactory, SimpleTestCase, override_settings

from core.utils.log import BriefAdminEmailHandler


@override_settings(ADMINS=[('Admin', 'admin@example.com')])
class TestBriefAdminEmailHandler(SimpleTestCase):

    def emit(self, message, exc_info=None, **extra):
        record = logging.LogRecord(
            'django.request', logging.ERROR, __file__, 1, message, (),
            exc_info)
        record.__dict__.update(extra)
        BriefAdminEmailHandler().handle(record)
        self.assertEqual(len(mail.outbox), 1)
        return mail.outbox[0]

    def test_request_error(self):
        request = RequestFactory().get(
            '/admin/', {'token': 'query-secret'},
            HTTP_COOKIE='sessionid=cookie-secret')
        try:
            raise KeyError('value-secret')
        except KeyError:
            email = self.emit(
                'Internal Server Error: /admin/', sys.exc_info(),
                request=request, status_code=500)

        self.assertIn('Internal Server Error: /admin/', email.subject)
        for text in ('Method: GET', 'Status: 500', 'Exception: KeyError'):
            self.assertIn(text, email.body)
        for text in ('secret', 'Traceback', 'sessionid', 'DATABASES'):
            self.assertNotIn(text, email.body + email.subject)
        self.assertEqual(email.alternatives, [])

    def test_error_without_request(self):
        email = self.emit('Failed\nBcc: someone@example.com')
        self.assertNotIn('\n', email.subject)
        self.assertNotIn('Exception:', email.body)
