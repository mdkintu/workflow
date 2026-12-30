from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("tasks", "0005_alter_taskrecurrencerule_options_and_more")]

    operations = [
        migrations.RemoveConstraint(
            model_name="taskrecurrencerule", name="unique_rule_per_creator_date"
        ),
        # The default only fills rows that already exist.
        migrations.AddField(
            model_name="taskrecurrencerule",
            name="title",
            field=models.CharField(default="Repeating task", max_length=120),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="taskrecurrencerule",
            name="description",
            field=models.TextField(blank=True, default="", max_length=1000),
            preserve_default=False,
        ),
        migrations.AddField(
            model_name="taskrecurrencerule",
            name="photo_required",
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name="taskrecurrencerule",
            name="reminder_lead_min",
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddConstraint(
            model_name="task",
            constraint=models.UniqueConstraint(
                fields=("recurrence_rule", "occurrence_start"), name="uniq_task_rule_occurrence"
            ),
        ),
    ]
