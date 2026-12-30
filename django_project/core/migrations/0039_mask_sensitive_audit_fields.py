from django.conf import settings
from django.db import migrations

from core.utils.audit import (
    SENSITIVE_FIELDS,
    mask_changed_fields,
    mask_object_json
)


def mask_audit_events(apps, schema_editor):
    """Remove passwords and API keys from existing audit events."""
    if 'easyaudit' not in settings.INSTALLED_APPS:
        return
    CRUDEvent = apps.get_model('easyaudit', 'CRUDEvent')
    ContentType = apps.get_model('contenttypes', 'ContentType')
    db_alias = schema_editor.connection.alias
    for (app_label, model), fields in SENSITIVE_FIELDS.items():
        content_type = ContentType.objects.using(db_alias).filter(
            app_label=app_label, model=model
        ).first()
        if content_type is None:
            continue
        events = CRUDEvent.objects.using(db_alias).filter(
            content_type_id=content_type.id
        ).only('id', 'object_json_repr', 'changed_fields')
        for event in events.iterator():
            object_json = mask_object_json(event.object_json_repr, fields)
            changed_fields = mask_changed_fields(event.changed_fields, fields)
            if (
                object_json != event.object_json_repr or
                changed_fields != event.changed_fields
            ):
                CRUDEvent.objects.using(db_alias).filter(id=event.id).update(
                    object_json_repr=object_json,
                    changed_fields=changed_fields
                )


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0038_commandexecution_and_more'),
        ('contenttypes', '0002_remove_content_type_name'),
    ]
    if 'easyaudit' in settings.INSTALLED_APPS:
        dependencies.append(('easyaudit', '__latest__'))

    operations = [
        migrations.RunPython(mask_audit_events, migrations.RunPython.noop),
    ]
