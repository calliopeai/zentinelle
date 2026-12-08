"""Seed Amazon Ergo model prices from the 2026-12-08 catalog."""
from decimal import Decimal

from django.db import migrations, router

from zentinelle.services.model_prices import (AS_OF_2026_12_08,
                                              CATALOG_2026_12_08_ADDITIONS,
                                              SOURCES)


def seed_prices(apps, schema_editor):
    alias = schema_editor.connection.alias
    AIModel = apps.get_model('zentinelle', 'AIModel')
    if not router.allow_migrate_model(alias, AIModel):
        return
    for model_id, slug, _name, input_price, output_price, _extra in CATALOG_2026_12_08_ADDITIONS:
        for row in AIModel.objects.using(alias).filter(provider__slug=slug, model_id=model_id):
            if (row.input_price_per_million, row.output_price_per_million) != (None, None):
                continue
            row.input_price_per_million = Decimal(input_price)
            row.output_price_per_million = Decimal(output_price)
            row.metadata = {**(row.metadata or {}), 'pricing': {'source': SOURCES[slug], 'as_of': AS_OF_2026_12_08}}
            row.save(update_fields=['input_price_per_million', 'output_price_per_million', 'metadata'])


class Migration(migrations.Migration):
    dependencies = [('zentinelle', '0074_contentrule_enforcement_out_of_the_model')]

    operations = [migrations.RunPython(seed_prices, migrations.RunPython.noop)]
