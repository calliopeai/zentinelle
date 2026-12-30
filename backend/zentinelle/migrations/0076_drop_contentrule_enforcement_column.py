"""Drop the legacy ContentRule.enforcement column (#416).

Migration 0074 removed `enforcement` from Django's model state while keeping
the database column (with a `log_only` database default) so pods on 1.4.0
could keep selecting it during rolling upgrades and rollbacks.

Now that no pod runs a release prior to #396, drop the column itself. The
reverse restores the exact column definition 0074 left behind (`varchar(20)
NOT NULL DEFAULT 'log_only'`) so rolling back through 0074 -> 0073 still
re-derives legacy enforcement values from `action`.
"""
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('zentinelle', '0075_seed_amazon_ergo_prices'),
    ]

    operations = [
        migrations.RunSQL(
            sql='ALTER TABLE zentinelle_contentrule DROP COLUMN IF EXISTS enforcement;',
            reverse_sql=(
                "ALTER TABLE zentinelle_contentrule "
                "ADD COLUMN IF NOT EXISTS enforcement varchar(20) NOT NULL DEFAULT 'log_only';"
            ),
            hints={'model_name': 'contentrule'},
        ),
    ]
