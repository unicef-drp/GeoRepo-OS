# coding=utf-8
"""
GeoRepo.

.. note:: Unit tests for CommandExecution and execute_django_command task
"""

import os
from datetime import timedelta
from unittest import mock

from django.apps import apps
from django.conf import settings
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.core.management import (
    CommandError,
    call_command,
    get_commands
)
from django.test import TestCase
from django.utils import timezone

from core.admin import (
    CommandExecutionForm,
    duplicate_command_executions,
    rerun_command_executions
)
from core.management.commands.supervisor import WORKER_CHOICES
from core.models import CommandExecution
from core.tasks import execute_django_command


class CommandExecutionModelTest(TestCase):
    """Test CommandExecution model."""

    def test_create_command_execution(self):
        """Test creating a CommandExecution record."""
        execution = CommandExecution.objects.create(
            command_name='test_command',
            command_args=['arg1', 'arg2'],
            command_kwargs={'key1': 'value1'},
            celery_task_id='test-task-id-123',
            triggered_by='test_user'
        )

        self.assertEqual(execution.command_name, 'test_command')
        self.assertEqual(execution.command_args, ['arg1', 'arg2'])
        self.assertEqual(execution.command_kwargs, {'key1': 'value1'})
        self.assertEqual(execution.status, 'pending')
        self.assertEqual(execution.triggered_by, 'test_user')

    def test_duration_property(self):
        """Test duration calculation."""
        execution = CommandExecution.objects.create(
            command_name='test_command',
            celery_task_id='test-task-id-124',
            started_at=timezone.now(),
        )

        # No completed_at yet
        self.assertIsNone(execution.duration)

        # Add completed_at
        execution.completed_at = (
            execution.started_at + timedelta(seconds=65)
        )
        self.assertEqual(execution.duration, 65.0)

    def test_duration_display(self):
        """Test duration display formatting."""
        execution = CommandExecution.objects.create(
            command_name='test_command',
            celery_task_id='test-task-id-125',
        )

        # No duration
        self.assertEqual(execution.duration_display, 'N/A')

        # Seconds
        execution.started_at = timezone.now()
        execution.completed_at = (
            execution.started_at + timedelta(seconds=45)
        )
        self.assertEqual(execution.duration_display, '45.00s')

        # Minutes
        execution.completed_at = (
            execution.started_at + timedelta(seconds=120)
        )
        self.assertEqual(execution.duration_display, '2.00m')

        # Hours
        execution.completed_at = (
            execution.started_at + timedelta(seconds=7200)
        )
        self.assertEqual(execution.duration_display, '2.00h')

    def test_str_representation(self):
        """Test string representation."""
        execution = CommandExecution.objects.create(
            command_name='test_command',
            celery_task_id='test-task-id-126',
            status='success'
        )

        # String representation includes first 8 chars of task ID
        str_repr = str(execution)
        self.assertIn('test_command', str_repr)
        self.assertIn('success', str_repr)
        self.assertIn('test-tas', str_repr)

    def test_multiple_objects_with_empty_celery_id(self):
        """Test creating multiple objects with empty celery_task_id."""
        execution1 = CommandExecution.objects.create(
            command_name='test_command_1',
            celery_task_id='',
            triggered_by='user1'
        )
        execution2 = CommandExecution.objects.create(
            command_name='test_command_2',
            celery_task_id='',
            triggered_by='user2'
        )
        execution3 = CommandExecution.objects.create(
            command_name='test_command_3',
            celery_task_id='',
            triggered_by='user3'
        )

        self.assertEqual(
            CommandExecution.objects.filter(celery_task_id='').count(), 3
        )
        self.assertIsNotNone(execution1.id)
        self.assertIsNotNone(execution2.id)
        self.assertIsNotNone(execution3.id)

        self.assertNotEqual(execution1.id, execution2.id)
        self.assertNotEqual(execution1.id, execution3.id)
        self.assertNotEqual(execution2.id, execution3.id)


class ExecuteDjangoCommandTaskTest(TestCase):
    """Test execute_django_command celery task."""

    @mock.patch('core.tasks.command_execution.call_command')
    def test_execute_django_command_captures_output(
        self, mock_call_command
    ):
        """Test that the task properly captures stdout/stderr."""
        execution = CommandExecution.objects.create(
            command_name='supervisor',
            command_args=['status'],
            command_kwargs={},
            celery_task_id='test-task-id-127',
            triggered_by='test_user'
        )

        def mock_call_cmd(cmd_name, *args, **kwargs):
            stdout = kwargs.get('stdout')
            if stdout:
                stdout.write('celery-worker RUNNING\n')

        mock_call_command.side_effect = mock_call_cmd

        # Use apply() to bypass Celery and execute synchronously with a
        # mocked request/task id.
        execute_django_command.apply(
            args=[execution.id],
            task_id='celery-task-123'
        )

        execution.refresh_from_db()

        self.assertEqual(execution.status, 'success')
        self.assertIn('celery-worker RUNNING', execution.stdout)
        self.assertIsNotNone(execution.started_at)
        self.assertIsNotNone(execution.completed_at)
        self.assertEqual(execution.celery_task_id, 'celery-task-123')

    @mock.patch('core.tasks.command_execution.call_command')
    def test_execute_django_command_marks_failed_after_retries(
        self, mock_call_command
    ):
        """Test that the task marks execution as failed after retries."""
        execution = CommandExecution.objects.create(
            command_name='supervisor',
            command_args=['restart', 'celery-worker'],
            command_kwargs={},
            celery_task_id='test-task-id-128',
            triggered_by='test_user'
        )

        mock_call_command.side_effect = Exception('unknown worker')

        # apply() runs the task eagerly/synchronously, so retries raised
        # via self.retry() are executed inline until max_retries is hit.
        execute_django_command.apply(
            args=[execution.id],
            task_id='celery-task-129'
        )

        execution.refresh_from_db()

        self.assertEqual(execution.status, 'failed')
        self.assertIn('unknown worker', execution.error_message)
        self.assertIsNotNone(execution.completed_at)
        # initial attempt + 3 retries all increment retry_count
        self.assertEqual(execution.retry_count, 4)


class AllowedCommandsTest(TestCase):
    """Test that only allowed commands can be executed."""

    refused_commands = [
        'shell',
        'migrate',
        'flush',
        'clean_orphan_obj_perms',
        'load_gpkg_file',
        'celery_health',
        '',
    ]

    def test_allowed_commands_belong_to_project(self):
        """Test that allowed commands exist in the project apps."""
        commands = get_commands()
        for name in settings.ALLOWED_EXECUTION_COMMANDS:
            with self.subTest(command=name):
                self.assertIn(name, commands)
                app_path = apps.get_app_config(commands[name]).path
                self.assertEqual(
                    os.path.dirname(app_path),
                    os.path.dirname(apps.get_app_config('core').path)
                )

    @mock.patch('core.tasks.command_execution.call_command')
    def test_task_refuses_command(self, mock_call_command):
        """Test that the task fails a refused command without retrying."""
        for name in self.refused_commands:
            with self.subTest(command=name):
                execution = CommandExecution.objects.create(
                    command_name=name
                )
                execute_django_command.apply(
                    args=[execution.id],
                    task_id='celery-task-130'
                )
                execution.refresh_from_db()
                self.assertEqual(execution.status, 'failed')
                self.assertIn('not allowed', execution.error_message)
                self.assertIsNone(execution.started_at)
                self.assertIsNotNone(execution.completed_at)
                self.assertEqual(execution.retry_count, 0)
        mock_call_command.assert_not_called()

    def test_model_validation(self):
        """Test that full_clean checks the command name."""
        CommandExecution(
            command_name='supervisor', command_args=['status']
        ).full_clean()
        with self.assertRaises(ValidationError) as context:
            CommandExecution(command_name='shell').full_clean()
        self.assertIn('command_name', context.exception.message_dict)

    def test_admin_form(self):
        """Test that the admin form only accepts allowed commands."""
        data = {
            'command_args': '["status"]',
            'command_kwargs': '{}',
            'status': 'pending',
            'retry_count': 0,
        }
        form = CommandExecutionForm({**data, 'command_name': 'supervisor'})
        self.assertTrue(form.is_valid(), form.errors)
        for name in self.refused_commands:
            with self.subTest(command=name):
                form = CommandExecutionForm({**data, 'command_name': name})
                self.assertFalse(form.is_valid())
                self.assertIn('command_name', form.errors)

    @mock.patch('core.admin.execute_django_command.delay')
    def test_admin_actions_skip_refused_commands(self, mock_delay):
        """Test that duplicate and re-run skip refused commands."""
        allowed = CommandExecution.objects.create(
            command_name='supervisor', command_args=['status']
        )
        CommandExecution.objects.create(command_name='shell')
        queryset = CommandExecution.objects.filter(
            id__in=list(CommandExecution.objects.values_list('id', flat=True))
        )

        for action in (
            rerun_command_executions,
            duplicate_command_executions,
        ):
            with self.subTest(action=action.__name__):
                modeladmin = mock.Mock(spec=admin.ModelAdmin)
                action(modeladmin, None, queryset)
                levels = [
                    call.kwargs['level']
                    for call in modeladmin.message_user.call_args_list
                ]
                self.assertCountEqual(levels, ['success', 'error'])

        mock_delay.assert_called_once_with(execution_id=allowed.id)
        self.assertEqual(
            CommandExecution.objects.filter(command_name='supervisor').count(),
            2
        )
        self.assertEqual(
            CommandExecution.objects.filter(command_name='shell').count(), 1
        )

    refused_arguments = [
        ([], {}),
        (['status', '--config', '/proc/self/environ'], {}),
        (['status', '--config=/proc/self/environ'], {}),
        (['status'], {'config': '/proc/self/environ'}),
        (['restart'], {}),
        (['restart', 'unknown'], {}),
        ('status', {}),
        ({'status': 1}, {}),
    ]

    @mock.patch('core.tasks.command_execution.call_command')
    def test_task_refuses_arguments(self, mock_call_command):
        """Test that the task refuses arguments that are not listed."""
        for args, kwargs in self.refused_arguments:
            with self.subTest(args=args, kwargs=kwargs):
                execution = CommandExecution.objects.create(
                    command_name='supervisor',
                    command_args=args,
                    command_kwargs=kwargs
                )
                execute_django_command.apply(args=[execution.id])
                execution.refresh_from_db()
                self.assertEqual(execution.status, 'failed')
                self.assertIn('not allowed', execution.error_message)
                self.assertEqual(execution.stderr, '')
                with self.assertRaises(ValidationError):
                    execution.full_clean()
        mock_call_command.assert_not_called()

    def test_admin_form_refuses_arguments(self):
        """Test that the admin form reports arguments that are not listed."""
        form = CommandExecutionForm({
            'command_name': 'supervisor',
            'command_args': '["status", "--config", "/etc/passwd"]',
            'command_kwargs': '{}',
            'status': 'pending',
            'retry_count': 0,
        })
        self.assertFalse(form.is_valid())
        self.assertIn('not allowed', str(form.non_field_errors()))

    def test_supervisor_arguments_match_command(self):
        """Test that each worker of the command can be restarted."""
        self.assertCountEqual(
            settings.ALLOWED_EXECUTION_COMMANDS['supervisor'],
            [['status']] + [['restart', name] for name in WORKER_CHOICES]
        )

    def test_supervisor_has_no_config_option(self):
        """Test that the config file of supervisorctl cannot be changed."""
        with self.assertRaises(CommandError):
            call_command('supervisor', 'status', '--config', '/etc/passwd')
