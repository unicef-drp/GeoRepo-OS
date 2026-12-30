import os
import re
import mimetypes
from datetime import datetime, timezone
from django.contrib import admin, messages
from django.contrib.admin.widgets import AdminFileWidget
from django.db.models.fields.files import FileField
from django import forms
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.urls import path, re_path, reverse
from django.http import (
    HttpResponseRedirect,
    HttpResponse,
    Http404,
    FileResponse,
    StreamingHttpResponse
)
from django.utils.safestring import mark_safe
from django.utils.html import format_html
from tinymce.widgets import TinyMCE
from dashboard.models import (
    LayerFile,
    LayerUploadSession,
    EntityUploadStatus,
    EntityUploadStatusLog,
    LayerConfig,
    BoundaryComparison,
    Notification,
    Maintenance,
    BatchReview,
    STARTED,
    REVIEWING,
    EntitiesUserConfig,
    TempUsage,
    PrivacyLevel,
    LayerUploadSessionActionLog,
    BatchEntityEdit,
    StorageLog,
    LogFile,
    BlobExportRequest,
    CleanupDirectoryLog
)
from georepo.models import TemporaryTilingConfig
from georepo.utils.layers import fetch_layer_file_metadata
from georepo.utils.directory_helper import convert_size
from georepo.utils.azure_blob_storage import StorageContainerClient


class OverrideURLFileWidget(AdminFileWidget):
    def render(self, name, value, attrs=None, renderer=None):
        ori_output = super(OverrideURLFileWidget, self).render(
            name, value, attrs, renderer)
        result = re.sub(r"(.+)<a href=.+>(.+)<\/a>(.+)", r"\1 \2 \3",
                        ori_output)
        output = [result]
        return mark_safe(''.join(output))


@admin.action(description='Calculate Layer File Metadata')
def fetch_layer_file_metadata_action(modeladmin, request, queryset):
    for layer_file in queryset:
        fetch_layer_file_metadata(layer_file)


class LayerFileAdmin(admin.ModelAdmin):
    list_display = ('meta_id', 'name', 'upload_date', 'level', 'processed',
                    'feature_count', 'layer_type')
    formfield_overrides = {
        FileField: {'widget': OverrideURLFileWidget},
    }
    actions = [fetch_layer_file_metadata_action]


@admin.action(description='Validate entity upload')
def validate_entity_upload(modeladmin, request, queryset):
    from georepo.tasks import validate_ready_uploads
    for entity_upload in queryset:
        # revert status to STARTED
        entity_upload.status = STARTED
        entity_upload.comparison_data_ready = False
        entity_upload.boundary_comparison_summary = None
        entity_upload.progress = ''
        entity_upload.logs = ''
        entity_upload.started_at = datetime.now()
        entity_upload.summaries = None
        entity_upload.error_report = None
        entity_upload.save()
        task = validate_ready_uploads.apply_async(
            (entity_upload.id,),
            queue='validation'
        )
        entity_upload.task_id = task.id
        entity_upload.save(update_fields=['task_id'])


@admin.action(description='Run comparison boundary')
def run_comparison_boundary_action(modeladmin, request, queryset):
    from dashboard.tasks import run_comparison_boundary
    for entity_upload in queryset:
        entity_upload.status = REVIEWING
        entity_upload.save()
        run_comparison_boundary.apply_async(
            (entity_upload.id,),
            queue='validation'
        )


@admin.action(description='Patch upload summaries stats')
def run_patch_upload_summaries_stats(modeladmin, request, queryset):
    from dashboard.tasks import patch_summaries_stat_by_upload_session
    for upload_session in queryset:
        patch_summaries_stat_by_upload_session.delay(upload_session.id)


class LayerUploadSessionAdmin(admin.ModelAdmin):
    list_display = ('id', 'source', 'status', 'started_at', 'modified_at')
    actions = [run_patch_upload_summaries_stats]


class EntityUploadAdmin(admin.ModelAdmin):
    search_fields = [
        'upload_session__source',
        'upload_session__dataset__label',
        'revised_entity_id',
        'revised_entity_name'
    ]
    actions = [validate_entity_upload, run_comparison_boundary_action]
    list_display = ('upload_session', 'get_dataset', 'started_at',
                    'status', 'get_entity',
                    'revised_entity_id', 'revised_entity_name',
                    'comparison_data_ready')
    raw_id_fields = (
        'original_geographical_entity',
        'revised_geographical_entity',
    )
    autocomplete_fields = (
        'original_geographical_entity',
        'revised_geographical_entity'
    )
    readonly_fields = ['started_at']
    formfield_overrides = {
        FileField: {'widget': OverrideURLFileWidget},
    }
    list_filter = ["status", "comparison_data_ready",
                   "upload_session__dataset"]

    def get_dataset(self, obj):
        return obj.upload_session.dataset

    get_dataset.short_description = 'Dataset'
    get_dataset.admin_order_field = 'upload_session__dataset'

    def get_entity(self, obj):
        return (
            obj.revised_geographical_entity if
            obj.revised_geographical_entity else
            obj.original_geographical_entity
        )

    get_entity.short_description = 'Entity'
    get_dataset.admin_order_field = 'revised_geographical_entity'


class EntityUploadStatusAdmin(admin.ModelAdmin):
    list_display = (
        'layer_upload_session',
        'entity_upload_status'
    )
    raw_id_fields = (
        'layer_upload_session',
        'entity_upload_status'
    )


class LayerConfigAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'level', 'created_by', 'created_at')


class BoundaryComparisonAdmin(admin.ModelAdmin):
    list_display = (
        'main_boundary',
        'comparison_boundary',
        'geometry_overlap_new'
    )
    raw_id_fields = (
        'main_boundary',
        'comparison_boundary'
    )


class NotificationAdmin(admin.ModelAdmin):
    list_display = ('id', 'type', 'recipient', 'created_at')


class MaintenanceModelForm(forms.ModelForm):
    message = forms.CharField(widget=TinyMCE(attrs={'cols': 80, 'rows': 30}))

    class Meta:
        model = Maintenance
        fields = ['message', 'scheduled_from_date',
                  'scheduled_end_date']


class MaintenanceAdmin(admin.ModelAdmin):
    change_list_template = "maintenance_changelist.html"
    form = MaintenanceModelForm
    list_display = ('id', 'scheduled_from_date',
                    'scheduled_end_date', 'created_by',
                    'created_at')

    def get_urls(self):
        urls = super().get_urls()
        my_urls = [
            path('goto_flower/', self.redirect_to_flower),
        ]
        return my_urls + urls

    def redirect_to_flower(self, request):
        return HttpResponseRedirect('/flower/')

    def save_model(self, request, obj, form, change):
        obj.created_by = request.user
        super().save_model(request, obj, form, change)


class BatchReviewAdmin(admin.ModelAdmin):
    list_display = (
        'review_by',
        'is_approve',
        'status',
        'started_at',
        'finished_at',
        'progress'
    )


@admin.action(description='Clear old sessions')
def clear_old_sessions(modeladmin, request, queryset):
    from dashboard.tasks import clear_dashboard_dataset_session
    clear_dashboard_dataset_session.delay()
    modeladmin.message_user(
        request,
        'Old sessions have been cleared!',
        messages.SUCCESS
    )


class EntitiesUserConfigAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'dataset', 'uuid',
                    'created_at', 'updated_at')
    actions = [clear_old_sessions]


class PrivacyLevelAdmin(admin.ModelAdmin):
    list_display = ('privacy_level', 'label')


class TemporaryTilingConfigAdmin(admin.ModelAdmin):
    list_display = ('session', 'zoom_level', 'level',
                    'simplify_tolerance', 'created_at')


@admin.action(description='Clear Old Export Data')
def clear_old_exported_data(modeladmin, request, queryset):
    from dashboard.tasks import remove_old_exported_data
    remove_old_exported_data.delay()
    modeladmin.message_user(
        request,
        '/media/export_data/ directory will be cleared in background!',
        messages.SUCCESS
    )


@admin.action(description='Clear Temp Directory')
def clear_temp_directory_action(modeladmin, request, queryset):
    from dashboard.tasks import clear_temp_directory
    clear_temp_directory.delay()
    modeladmin.message_user(
        request,
        'Temporary directory will be cleared in background!',
        messages.SUCCESS
    )


@admin.action(description='Calculate Size Temp Directory')
def calculate_temp_directory_action(modeladmin, request, queryset):
    from dashboard.tasks import calculate_temp_directory
    calculate_temp_directory.delay()
    modeladmin.message_user(
        request,
        'Temporary directory will be calculated in background!',
        messages.SUCCESS
    )


class TempUsageAdmin(admin.ModelAdmin):
    list_display = ('report_date', 'get_total_size', 'get_report')
    readonly_fields = ['report_file']
    actions = [clear_temp_directory_action, calculate_temp_directory_action,
               clear_old_exported_data]

    def get_urls(self):
        urls = super(TempUsageAdmin, self).get_urls()
        urls += [
            re_path(r'^download-file/(?P<pk>\d+)$',
                    self.admin_site.admin_view(self.download_file),
                    name='dashboard_tempusage_download-file'),
        ]
        return urls

    def get_total_size(self, obj: TempUsage):
        return convert_size(obj.total_size)

    get_total_size.short_description = 'Directory Size'
    get_total_size.admin_order_field = 'total_size'

    def get_report(self, obj: TempUsage):
        if obj.report_file:
            return format_html(
                '<a href="{}">Download file</a>',
                reverse('admin:dashboard_tempusage_download-file',
                        args=[obj.pk])
            )
        return '-'

    get_report.short_description = 'Report'
    get_report.admin_order_field = 'report_file'

    # add custom view function that downloads the file
    def download_file(self, request, pk):
        if not self.has_view_permission(request):
            raise PermissionDenied
        # generate dynamic file content using object pk
        temp_usage = TempUsage.objects.get(id=pk)
        response = HttpResponse(temp_usage.report_file,
                                content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="report.csv"'
        return response


class LayerUploadSessionActionLogAdmin(admin.ModelAdmin):
    list_display = ('session', 'action', 'status', 'started_at',
                    'finished_at')
    list_filter = ('session', 'action', 'status')


class BatchEntityEditAdmin(admin.ModelAdmin):
    list_display = ('dataset', 'uuid', 'task_id', 'status',
                    'total_count', 'success_count',
                    'submitted_on', 'submitted_by',
                    'started_at', 'finished_at')
    list_filter = ('dataset', 'status')


class StorageLogAdmin(admin.ModelAdmin):
    list_display = ('date_time',)


def list_log_files(parent_dir, max_depth=2):
    """Get list of log files from parent_dir."""
    log_files = []
    file_extensions = {'.log', '.txt', '.status'}

    try:
        # Use scandir for better performance than os.walk
        for entry in os.scandir(parent_dir):
            if entry.is_file():
                if any(ext in entry.name for ext in file_extensions):
                    try:
                        stat = entry.stat()
                        file_size = stat.st_size
                        created_on = datetime.fromtimestamp(
                            stat.st_ctime,
                            tz=timezone.utc
                        )
                        log_files.append((entry.path, file_size, created_on))
                    except (OSError, PermissionError):
                        continue
            elif entry.is_dir() and max_depth > 0:
                # Recursively scan subdirectories with depth limit
                try:
                    log_files.extend(list_log_files(entry.path, max_depth - 1))
                except (OSError, PermissionError):
                    continue

    except (OSError, PermissionError):
        # Handle permission errors on parent directory
        pass
    return log_files


@admin.action(description='Delete logs files from filesystem')
def delete_selected_logs_file(modeladmin, request, queryset):
    """Delete selected log files from filesystem.

    :param modeladmin: The ModelAdmin instance
    :type modeladmin: ModelAdmin
    :param request: The HttpRequest object
    :type request: HttpRequest
    :param queryset: QuerySet of selected LogFile instances
    :type queryset: QuerySet
    """
    for instance in queryset:
        # rows can be created without model validation
        if not instance.is_in_logs_directory:
            modeladmin.message_user(
                request,
                f'Skipped {instance.path}: not in the logs directory.',
                level=messages.ERROR
            )
            continue
        if os.path.exists(instance.path):
            try:
                os.remove(instance.path)
            except OSError:
                pass


class LogFileAdmin(admin.ModelAdmin):
    list_display = (
        'filename', 'get_total_size', 'created_on', 'download_link')
    actions = ['refresh_log_files', delete_selected_logs_file]

    def download_link(self, obj):
        return format_html(
            '<a href="{}">Download</a>',
            reverse('admin:dashboard_download_log_file',
                    args=[obj.pk])
        )
    download_link.short_description = 'Download Log File'

    def get_total_size(self, obj):
        return convert_size(obj.size)

    get_total_size.short_description = 'Size'
    get_total_size.admin_order_field = 'size'

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            re_path(
                r'^download-log-file/(?P<pk>\d+)$',
                self.admin_site.admin_view(self.download_log_file),
                name='dashboard_download_log_file'
            ),
        ]
        return custom_urls + urls

    def download_log_file(self, request, pk):
        if not self.has_view_permission(request):
            raise PermissionDenied
        try:
            log_file = LogFile.objects.get(pk=pk)
            # rows can be created without model validation
            if not log_file.is_in_logs_directory:
                raise Http404("Log file not found")
            file_path = log_file.path
            file_handle = open(file_path, 'rb')

            # Use FileResponse for efficient streaming
            response = FileResponse(
                file_handle,
                content_type=mimetypes.guess_type(file_path)[0]
            )
            response['Content-Disposition'] = (
                f'attachment; filename="{log_file.filename()}"'
            )
            return response
        except Http404:
            raise
        except LogFile.DoesNotExist:
            raise Http404("Log file not found")
        except Exception as e:
            return HttpResponse(f"Error: {e}", status=500)

    def refresh_log_files(self, request, queryset):
        """Refresh log file list."""
        LogFile.objects.all().delete()

        # Insert new log files
        new_log_files = list_log_files(settings.LOGS_DIRECTORY)
        log_entries = [
            LogFile(path=path, size=size, created_on=created_on)
            for path, size, created_on in new_log_files
        ]
        LogFile.objects.bulk_create(log_entries)

        # Send a success message
        self.message_user(
            request,
            "Log files have been refreshed.",
            level=messages.SUCCESS
        )

        # Redirect back to the log file list page
        return HttpResponseRedirect(request.get_full_path())

    refresh_log_files.short_description = "Refresh log files"


class BlobExportRequestAdmin(admin.ModelAdmin):
    list_display = (
        'path', 'get_total_size', 'status', 'submitted_on',
        'download_link'
    )
    actions = ['trigger_blob_export']
    ordering = ['-submitted_on']

    def download_link(self, obj):
        return format_html(
            '<a href="{}">Download</a>',
            reverse('admin:dashboard_download_blob_request_file',
                    args=[obj.pk])
        )
    download_link.short_description = 'Download Output'

    def get_total_size(self, obj):
        if obj.size is None:
            return '-'
        return convert_size(obj.size)

    get_total_size.short_description = 'Size'
    get_total_size.admin_order_field = 'size'

    def get_urls(self):
        urls = super().get_urls()
        custom_urls = [
            re_path(
                r'^download-blob-request-file/(?P<pk>\d+)$',
                self.admin_site.admin_view(self.download_request_file),
                name='dashboard_download_blob_request_file'
            ),
        ]
        return custom_urls + urls

    def download_request_file(self, request, pk):
        if not self.has_view_permission(request):
            raise PermissionDenied
        try:
            request_file = BlobExportRequest.objects.get(id=pk)
            if settings.USE_AZURE and StorageContainerClient:
                bc = StorageContainerClient.get_blob_client(
                    blob=request_file.output_path
                )
                download_stream = bc.download_blob(
                    max_concurrency=2,
                    validate_content=False
                )
                response = StreamingHttpResponse(
                    download_stream.chunks(),
                    status=200,
                    content_type='application/zip'
                )
                response['Content-Type'] = 'gzip'
                response['Content-Length'] = download_stream.size
                response['Content-Disposition'] = (
                    f'attachment; filename={str(request_file.uuid)}.zip'
                )
                return response
            else:
                raise NotImplementedError(
                    "Azure Storage is not configured."
                )
        except BlobExportRequest.DoesNotExist:
            raise Http404("Output file not found")
        except Exception as e:
            return HttpResponse(f"Error: {e}", status=500)

    def trigger_blob_export(self, request, queryset):
        """Trigger blob export for selected requests."""
        from dashboard.tasks.maintenance import run_blob_export_request
        for obj in queryset:
            # Trigger the blob export task
            task = run_blob_export_request.delay(obj.id)
            obj.task_id = task.id
            obj.save(update_fields=['task_id'])
        self.message_user(
            request,
            "Blob export triggered for selected requests.",
            level=messages.SUCCESS
        )

    trigger_blob_export.short_description = "Trigger Export Task"


class CleanupDirectoryLogAdmin(admin.ModelAdmin):
    list_display = (
        'date_time', 'storage_path', 'usage_percentage', 'deleted_files_count'
    )


admin.site.register(LayerFile, LayerFileAdmin)
admin.site.register(LayerUploadSession, LayerUploadSessionAdmin)
admin.site.register(EntityUploadStatus, EntityUploadAdmin)
admin.site.register(EntityUploadStatusLog, EntityUploadStatusAdmin)
admin.site.register(LayerConfig, LayerConfigAdmin)
admin.site.register(BoundaryComparison, BoundaryComparisonAdmin)
admin.site.register(Notification, NotificationAdmin)
admin.site.register(Maintenance, MaintenanceAdmin)
admin.site.register(BatchReview, BatchReviewAdmin)
admin.site.register(EntitiesUserConfig, EntitiesUserConfigAdmin)
admin.site.register(TemporaryTilingConfig, TemporaryTilingConfigAdmin)
admin.site.register(TempUsage, TempUsageAdmin)
admin.site.register(PrivacyLevel, PrivacyLevelAdmin)
admin.site.register(LayerUploadSessionActionLog,
                    LayerUploadSessionActionLogAdmin)
admin.site.register(BatchEntityEdit, BatchEntityEditAdmin)
admin.site.register(StorageLog, StorageLogAdmin)
admin.site.register(LogFile, LogFileAdmin)
admin.site.register(BlobExportRequest, BlobExportRequestAdmin)
admin.site.register(CleanupDirectoryLog, CleanupDirectoryLogAdmin)
