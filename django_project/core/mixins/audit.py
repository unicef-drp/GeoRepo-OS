"""Mixins for the django-easy-audit admin classes.

django-easy-audit reads users and content types from dictionaries that are
filled only when the current process renders the changelist, so its detail page
can fail. This module does not import easyaudit because the test settings do
not install it.
"""
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType


class AuditUserMixin:
    """Find the event user without relying on the changelist."""

    @admin.display(description='User')
    def get_user(self, obj):
        user = getattr(self, 'users_by_id', {}).get(obj.user_id)
        if user is None and obj.user_id is not None:
            user = get_user_model().objects.filter(id=obj.user_id).first()
        return user


class AuditContentTypeMixin:
    """Find the event content type without relying on the changelist."""

    @admin.display(description='Content Type')
    def get_content_type(self, obj):
        try:
            return ContentType.objects.get_for_id(obj.content_type_id)
        except ContentType.DoesNotExist:
            return None
