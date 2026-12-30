"""Mask sensitive model fields in django-easy-audit events."""
import json

MASK = '********'

# (app_label, model) -> fields that must never reach the audit table
SENSITIVE_FIELDS = {
    ('auth', 'user'): ('password',),
    ('core', 'sitepreferences'): ('maptiler_api_key',),
}


def _mask(value):
    if isinstance(value, list):
        return [_mask(item) for item in value]
    return MASK if value else value


def _mask_json(text, fields, get_values):
    """Mask fields in JSON text, returning it untouched if nothing changed."""
    if not text or not any(field in text for field in fields):
        return text
    try:
        data = json.loads(text)
    except ValueError:
        # cannot tell where the secret is, so drop the whole text
        return MASK
    changed = False
    for values in get_values(data):
        for field in fields:
            if field in values:
                masked = _mask(values[field])
                changed = changed or masked != values[field]
                values[field] = masked
    return json.dumps(data) if changed else text


def mask_object_json(text, fields):
    """Mask fields in CRUDEvent.object_json_repr."""
    return _mask_json(
        text, fields,
        lambda data: [obj['fields'] for obj in data]
    )


def mask_changed_fields(text, fields):
    """Mask old and new values in CRUDEvent.changed_fields."""
    return _mask_json(
        text, fields,
        lambda data: [data] if isinstance(data, dict) else []
    )
