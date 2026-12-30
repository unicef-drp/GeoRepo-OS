import os
import tempfile
from unittest import mock

from django.contrib import admin
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from dashboard.admin import delete_selected_logs_file
from dashboard.models import LogFile
from georepo.tests.model_factories import UserF


class LogFileAdminTest(TestCase):
    """Test that the admin only touches files in the logs directory."""

    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.logs_dir = os.path.join(temp_dir.name, 'logs')
        # shares the prefix of the logs directory
        other_dir = os.path.join(temp_dir.name, 'logs-other')
        os.mkdir(self.logs_dir)
        os.mkdir(other_dir)
        settings_override = override_settings(LOGS_DIRECTORY=self.logs_dir)
        settings_override.enable()
        self.addCleanup(settings_override.disable)

        self.log_path = self.write(os.path.join(self.logs_dir, 'a.log'))
        self.secret_path = self.write(os.path.join(other_dir, 'secret.log'))
        link_path = os.path.join(self.logs_dir, 'link.log')
        os.symlink(self.secret_path, link_path)
        self.refused_paths = [
            self.secret_path,
            os.path.join(self.logs_dir, '..', 'logs-other', 'secret.log'),
            link_path,
        ]
        self.superuser = UserF.create(is_superuser=True, is_staff=True)

    def write(self, path):
        with open(path, 'w') as file:
            file.write('content')
        return path

    def create_log(self, path):
        return LogFile.objects.create(
            path=path, size=7, created_on=timezone.now())

    def download(self, log_file):
        return self.client.get(
            reverse('admin:dashboard_download_log_file', args=[log_file.pk]))

    def test_download(self):
        self.client.force_login(self.superuser)
        response = self.download(self.create_log(self.log_path))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b''.join(response.streaming_content), b'content')

    def test_download_needs_permission(self):
        log_file = self.create_log(self.log_path)
        self.assertEqual(self.download(log_file).status_code, 302)
        self.client.force_login(UserF.create(is_staff=False))
        self.assertEqual(self.download(log_file).status_code, 302)
        self.client.force_login(UserF.create(is_staff=True))
        self.assertEqual(self.download(log_file).status_code, 403)

    def test_paths_outside_logs_directory(self):
        self.client.force_login(self.superuser)
        for path in self.refused_paths:
            with self.subTest(path=path):
                log_file = self.create_log(path)
                with self.assertRaises(ValidationError):
                    log_file.full_clean()
                self.assertEqual(self.download(log_file).status_code, 404)

    def test_delete_files(self):
        for path in [self.log_path, *self.refused_paths]:
            self.create_log(path)
        delete_selected_logs_file(
            mock.Mock(spec=admin.ModelAdmin), None, LogFile.objects.all())
        self.assertFalse(os.path.exists(self.log_path))
        self.assertTrue(os.path.exists(self.secret_path))
