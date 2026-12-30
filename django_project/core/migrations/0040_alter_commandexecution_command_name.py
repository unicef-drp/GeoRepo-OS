from django.db import migrations, models

import core.models.command_execution


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0039_mask_sensitive_audit_fields'),
    ]

    operations = [
        migrations.AlterField(
            model_name='commandexecution',
            name='command_name',
            field=models.CharField(
                db_index=True,
                max_length=255,
                validators=[
                    core.models.command_execution.validate_command_name
                ],
            ),
        ),
    ]
