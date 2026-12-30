# coding=utf-8
"""
GeoRepo.

.. note:: Models for tracking Django management command executions
"""

import json

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

__all__ = ['CommandExecution']


def validate_command_name(value):
    """Validate that a command is listed in ALLOWED_EXECUTION_COMMANDS.

    :param value: Management command name.
    :type value: str
    :raises ValidationError: If the command is not allowed.
    """
    if value not in settings.ALLOWED_EXECUTION_COMMANDS:
        raise ValidationError(
            'Command "%(value)s" is not allowed to be executed.',
            code='command_not_allowed',
            params={'value': value}
        )


class CommandExecution(models.Model):
    """Track execution of a Django management command run via celery."""

    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('running', 'Running'),
        ('success', 'Success'),
        ('failed', 'Failed'),
        ('retrying', 'Retrying'),
    ]

    # Command details
    command_name = models.CharField(
        max_length=255,
        db_index=True,
        validators=[validate_command_name]
    )
    command_args = models.JSONField(default=list, blank=True)
    command_kwargs = models.JSONField(default=dict, blank=True)

    # Celery tracking
    celery_task_id = models.CharField(
        null=True, blank=True,
        max_length=255, db_index=True
    )

    # Status tracking
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending',
        db_index=True
    )

    # Output capture
    stdout = models.TextField(blank=True)
    stderr = models.TextField(blank=True)
    error_message = models.TextField(blank=True)

    # Timing
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    # Metadata
    triggered_by = models.CharField(max_length=255, blank=True)
    retry_count = models.IntegerField(default=0)

    class Meta:  # noqa: D106
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['-created_at', 'status']),
            models.Index(fields=['command_name', '-created_at']),
        ]

    def __str__(self):
        """Return a readable representation of the execution."""
        if self.celery_task_id:
            return (
                f'{self.command_name} - {self.status} '
                f'({self.celery_task_id[:8]})'
            )
        return f'{self.command_name} - {self.status}'

    def clean(self):
        """Validate the arguments of an allowed command.

        :raises ValidationError: If the arguments are not allowed.
        """
        super().clean()
        allowed_args = settings.ALLOWED_EXECUTION_COMMANDS.get(
            self.command_name
        )
        # validate_command_name reports a command that is not allowed
        if allowed_args is None or self.is_command_allowed:
            return
        raise ValidationError(
            'These arguments are not allowed. Leave the keyword arguments '
            'empty and use one of: %(allowed)s',
            code='arguments_not_allowed',
            params={
                'allowed': ', '.join(json.dumps(args) for args in allowed_args)
            }
        )

    @property
    def is_command_allowed(self):
        """Check whether the command and its arguments can be executed.

        :return: True if both are listed in ALLOWED_EXECUTION_COMMANDS.
        :rtype: bool
        """
        allowed_args = settings.ALLOWED_EXECUTION_COMMANDS.get(
            self.command_name, []
        )
        return (
            not self.command_kwargs and
            (self.command_args or []) in allowed_args
        )

    @property
    def duration(self):
        """Calculate execution duration in seconds.

        :return: Duration in seconds, or None if not yet completed.
        :rtype: float or None
        """
        if self.started_at and self.completed_at:
            return (self.completed_at - self.started_at).total_seconds()
        return None

    @property
    def duration_display(self):
        """Return a human-readable duration.

        :return: Duration formatted as seconds, minutes, or hours.
        :rtype: str
        """
        duration = self.duration
        if duration is None:
            return 'N/A'

        if duration < 60:
            return f'{duration:.2f}s'
        elif duration < 3600:
            return f'{duration / 60:.2f}m'
        else:
            return f'{duration / 3600:.2f}h'
