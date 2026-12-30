"""Logging backend for django-easy-audit."""
from django.contrib.contenttypes.models import ContentType
from easyaudit.backends import ModelBackend

from core.utils.audit import (
    SENSITIVE_FIELDS,
    mask_changed_fields,
    mask_object_json
)


class MaskedModelBackend(ModelBackend):
    """Store audit events without the values of sensitive fields."""

    def crud(self, crud_info):
        content_type = ContentType.objects.get_for_id(
            crud_info['content_type_id'])
        fields = SENSITIVE_FIELDS.get(content_type.natural_key())
        if fields:
            crud_info = {
                **crud_info,
                'object_json_repr': mask_object_json(
                    crud_info.get('object_json_repr'), fields),
                'changed_fields': mask_changed_fields(
                    crud_info.get('changed_fields'), fields),
            }
        return super().crud(crud_info)
