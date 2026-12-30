from unittest.mock import patch, MagicMock

import requests
from django.test import SimpleTestCase, override_settings

from georepo.utils.celery_helper import get_task_status, TASK_NOT_FOUND


@override_settings(FLOWER_USER='flower', FLOWER_PASSWORD='secret')
@patch('georepo.utils.celery_helper.requests.get')
class TestGetTaskStatus(SimpleTestCase):

    def make_response(self, status_code, data=None):
        response = requests.Response()
        response.status_code = status_code
        response.json = MagicMock(return_value=data)
        return response

    def test_sends_credentials(self, mock_get):
        mock_get.return_value = self.make_response(
            200, {'state': 'SUCCESS'})
        self.assertEqual(get_task_status('task-1'), 'SUCCESS')
        self.assertTrue(mock_get.call_args.args[0].endswith('/task-1'))
        self.assertEqual(
            mock_get.call_args.kwargs['auth'], ('flower', 'secret'))
        self.assertIsNotNone(mock_get.call_args.kwargs['timeout'])

    def test_task_not_found(self, mock_get):
        mock_get.return_value = self.make_response(404)
        self.assertEqual(get_task_status('task-1'), TASK_NOT_FOUND)

    def test_rejected_credentials(self, mock_get):
        mock_get.return_value = self.make_response(401)
        with self.assertRaisesRegex(RuntimeError, '401'):
            get_task_status('task-1')

    def test_connection_errors(self, mock_get):
        for error in (
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout
        ):
            with self.subTest(error=error):
                mock_get.side_effect = error()
                with self.assertRaisesRegex(
                    RuntimeError, 'Unable to connect'
                ):
                    get_task_status('task-1')
