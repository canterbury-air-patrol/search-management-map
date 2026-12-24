"""Keep pre-existing grants and credentials unchanged."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('tokens', '0004_tokenevent_apitoken_revoked_at')]

    operations = [
        migrations.AddField(
            model_name='apitoken',
            name='description',
            field=models.CharField(blank=True, default='', max_length=500),
        ),
    ]
