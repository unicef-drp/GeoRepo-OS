"""Admin classes for django-easy-audit, imported only when it is installed."""
from django.contrib import admin
from easyaudit.admin import (
    CRUDEventAdmin as BaseCRUDEventAdmin,
    LoginEventAdmin as BaseLoginEventAdmin,
    RequestEventAdmin as BaseRequestEventAdmin
)
from easyaudit.models import CRUDEvent, LoginEvent, RequestEvent

from core.mixins.audit import AuditContentTypeMixin, AuditUserMixin


class CRUDEventAdmin(
    AuditContentTypeMixin, AuditUserMixin, BaseCRUDEventAdmin
):
    """Admin class for CRUDEvent model."""


class LoginEventAdmin(AuditUserMixin, BaseLoginEventAdmin):
    """Admin class for LoginEvent model."""


class RequestEventAdmin(AuditUserMixin, BaseRequestEventAdmin):
    """Admin class for RequestEvent model."""


for audit_model, audit_admin in (
    (CRUDEvent, CRUDEventAdmin),
    (LoginEvent, LoginEventAdmin),
    (RequestEvent, RequestEventAdmin),
):
    # easyaudit settings can hide these models from the admin
    if admin.site.is_registered(audit_model):
        admin.site.unregister(audit_model)
        admin.site.register(audit_model, audit_admin)
