from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('mentor', '0001_initial'),
    ]

    operations = [
        # Messages written in the same instant (a greeting and the prompt after it) share a
        # timestamp; the id breaks the tie so they keep the order they were created in.
        migrations.AlterModelOptions(
            name='message',
            options={'ordering': ['created_at', 'id']},
        ),
        # Client-generated idempotency key for "create conversation" requests.
        migrations.AddField(
            model_name='conversation',
            name='creation_key',
            field=models.CharField(blank=True, max_length=64, null=True),
        ),
    ]
