from django.contrib.auth.models import Permission
from django.core.files.base import ContentFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from dashboard.models import TempUsage
from georepo.tests.model_factories import UserF


class AdminDownloadPermissionTest(TestCase):
    """Test that admin downloads need a staff user with view permission."""

    downloads = [
        ('dashboard_tempusage_download-file', 'view_tempusage'),
        ('dashboard_download_blob_request_file', 'view_blobexportrequest'),
        ('dashboard_download_log_file', 'view_logfile'),
    ]

    def test_refused(self):
        for name, _ in self.downloads:
            url = reverse(f'admin:{name}', args=[1])
            with self.subTest(url=url):
                self.client.logout()
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn('login', response.url)
                self.client.force_login(UserF.create(is_staff=False))
                self.assertEqual(self.client.get(url).status_code, 302)
                self.client.force_login(UserF.create(is_staff=True))
                self.assertEqual(self.client.get(url).status_code, 403)

    def login_with_permission(self, codename):
        user = UserF.create(is_staff=True)
        user.user_permissions.add(Permission.objects.get(codename=codename))
        self.client.force_login(user)

    def test_temp_usage_allowed(self):
        usage = TempUsage(report_date=timezone.now(), total_size=1)
        usage.report_file.save('report.csv', ContentFile(b'a,b'))
        self.addCleanup(usage.report_file.delete, save=False)
        self.login_with_permission('view_tempusage')
        response = self.client.get(
            reverse('admin:dashboard_tempusage_download-file',
                    args=[usage.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b'a,b')

    def test_blob_export_allowed(self):
        """Test that the view passes the checks and looks up the request."""
        self.login_with_permission('view_blobexportrequest')
        response = self.client.get(
            reverse('admin:dashboard_download_blob_request_file', args=[0]))
        self.assertEqual(response.status_code, 404)
