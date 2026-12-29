"""
Usage tracking service for AI token usage and costs.
"""
import logging
from decimal import Decimal
from typing import Optional

from django.utils import timezone

from zentinelle.models.usage import UsageMetric
from zentinelle.services.model_aliases import normalize_model_id

logger = logging.getLogger(__name__)
MODEL_PRICING_VERSION = 'catalog-2026-12-08'
MILLION = Decimal(1000000)

_PROVIDER_ALIASES = {
    'aws_bedrock': 'bedrock',
}

# Standard provider prompt-cache multipliers relative to base input rate when a
# model entry does not specify explicit cache_read / cache_write prices.
_DEFAULT_CACHE_MULTIPLIERS = {
    'anthropic': (Decimal('0.10'), Decimal('1.25')),
    'bedrock': (Decimal('0.10'), Decimal('1.25')),
    'openai': (Decimal('0.50'), Decimal('1.00')),
    'openrouter': (Decimal('0.50'), Decimal('1.00')),
    'google': (Decimal('0.25'), Decimal('1.00')),
}


def canonical_provider(provider: str) -> str:
    """Normalize provider aliases (e.g. aws_bedrock -> bedrock)."""
    if not isinstance(provider, str):
        return ''
    slug = provider.strip().lower()
    return _PROVIDER_ALIASES.get(slug, slug)


def _catalog():
    from zentinelle.services.model_prices import CATALOG
    return {model_id: {'provider': provider, 'input': Decimal(input_price), 'output': Decimal(output_price),
                       **extra}
            for model_id, provider, _name, input_price, output_price, extra in CATALOG}


# Shipped prices by exact model ID (services/model_prices.py).
MODEL_PRICING = _catalog()


def _registry_pricing(model, provider):
    """The registry's price for an exact model ID, or None.

    A provider-specific row wins. Without one, the highest price any provider
    lists for the ID is used, so an ambiguous ID is never under-priced.
    """
    from zentinelle.models.model_registry import AIModel
    rows = [row for row in AIModel.objects.select_related('provider').filter(model_id=model)
            if row.input_price_per_million is not None and row.output_price_per_million is not None]
    if provider:
        provider_slugs = {provider}
        if provider == 'bedrock':
            provider_slugs.add('aws_bedrock')
        rows = [row for row in rows if row.provider.slug in provider_slugs] or rows
    if not rows:
        return None
    row = max(rows, key=lambda r: (canonical_provider(r.provider.slug) == provider,
                                   r.input_price_per_million + r.output_price_per_million))
    pricing = {'input': row.input_price_per_million, 'output': row.output_price_per_million,
               'provider': canonical_provider(row.provider.slug), 'source': 'registry'}
    # Long-context, cache, and scheduled prices were published with the catalog's
    # base price; they apply only while the registry still holds that price.
    shipped = MODEL_PRICING.get(model)
    if shipped and (shipped['input'], shipped['output']) == (pricing['input'], pricing['output']):
        for key in ('long_context', 'schedule', 'cache_read', 'cache_write'):
            if shipped.get(key):
                pricing[key] = shipped[key]
    return pricing


def _lookup_pricing(model: str, provider: str):
    """Exact-match lookup in the model registry, falling back to the shipped catalog."""
    pricing = None
    try:
        pricing = _registry_pricing(model, provider)
    except Exception:
        # Pricing must remain usable during bootstrap and when the registry
        # database is temporarily unavailable.
        logger.warning('Model registry unavailable; pricing %s from the shipped catalog', model)
    if pricing is None:
        pricing = MODEL_PRICING.get(model)
    return pricing


def resolve_model_pricing(model: str, provider: str = '', at=None):
    """The price of a model ID, or None when the model is unpriced.

    The one pricing resolver: admission, reconciliation, metering, alerts and
    the dashboards all price through it. The model registry is authoritative;
    the shipped catalog prices a model the registry has no price for. Exact
    model IDs are matched first; if absent, canonical provider normalization
    (Bedrock ARNs/cross-region IDs, OpenRouter/Vertex prefixes, rolling
    `-latest` aliases) is checked before treating the model as unpriced.
    There is no fuzzy substring matching: an unpriced model has unknown cost,
    never $0.

    Returns {'input', 'output'} in USD per 1M tokens, plus 'long_context' when
    the provider prices long prompts higher. A published scheduled price is
    applied once its date is reached.
    """
    if not isinstance(model, str) or not model:
        return None
    provider = canonical_provider(provider)
    pricing = _lookup_pricing(model, provider)
    if pricing is None:
        normalized = normalize_model_id(model, provider)
        if normalized and normalized != model:
            pricing = _lookup_pricing(normalized, provider)
    if pricing is None:
        return None
    pricing = {**pricing, 'input': Decimal(str(pricing['input'])), 'output': Decimal(str(pricing['output']))}
    today = (at or timezone.now()).date().isoformat()
    for change in sorted(pricing.pop('schedule', None) or [], key=lambda c: c['from']):
        if today >= change['from']:
            pricing['input'], pricing['output'] = Decimal(str(change['input'])), Decimal(str(change['output']))
            pricing.pop('long_context', None)
    return pricing


def price_tokens(pricing, input_tokens, output_tokens, cache_read_tokens=0, cache_write_tokens=0):
    """(input cost, output cost) in USD for one request at a resolved price.

    A request whose total input is above a long-context threshold is priced at
    the long-context rate in full, as the providers bill it. Prompt cache reads
    and writes are priced at their explicit per-model tier rates when present,
    else standard provider cache multipliers relative to the input rate.
    """
    total_input = input_tokens + cache_read_tokens + cache_write_tokens
    rates = pricing
    tier = pricing.get('long_context')
    if tier and total_input > int(tier['above_input_tokens']):
        rates = tier
    base_input_rate = Decimal(str(rates['input']))
    output_rate = Decimal(str(rates['output']))

    provider = canonical_provider(pricing.get('provider', ''))
    default_read_mult, default_write_mult = _DEFAULT_CACHE_MULTIPLIERS.get(
        provider, (Decimal('1.00'), Decimal('1.00'))
    )
    cache_read_rate = (
        Decimal(str(rates['cache_read'])) if rates.get('cache_read') is not None
        else (Decimal(str(pricing['cache_read'])) if pricing.get('cache_read') is not None
              else base_input_rate * default_read_mult)
    )
    cache_write_rate = (
        Decimal(str(rates['cache_write'])) if rates.get('cache_write') is not None
        else (Decimal(str(pricing['cache_write'])) if pricing.get('cache_write') is not None
              else base_input_rate * default_write_mult)
    )

    input_cost = (
        Decimal(input_tokens) * base_input_rate
        + Decimal(cache_read_tokens) * cache_read_rate
        + Decimal(cache_write_tokens) * cache_write_rate
    ) / MILLION
    output_cost = Decimal(output_tokens) * output_rate / MILLION
    return input_cost, output_cost


class UsageTrackingService:
    @staticmethod
    def calculate_cost(model: str, input_tokens: int, output_tokens: int,
                       provider: str = '', cache_read_tokens: int = 0,
                       cache_write_tokens: int = 0) -> tuple[Optional[Decimal], Optional[Decimal]]:
        """Cost of a call, or (None, None) when the model is unpriced.

        An unpriced model's cost is unknown, not zero: callers record it as
        unknown so it is never shown or budgeted as free.
        """
        pricing = resolve_model_pricing(model, provider)
        if not pricing:
            return None, None
        return price_tokens(
            pricing, input_tokens, output_tokens,
            cache_read_tokens=cache_read_tokens,
            cache_write_tokens=cache_write_tokens,
        )

    @classmethod
    def record_usage(
        cls,
        tenant_id: str,
        user_identifier: str,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        request_id: str = '',
        endpoint=None,
        deployment_id_ext: str = '',
        occurred_at=None,
        metadata: dict = None,
        cache_read_tokens: int = 0,
        cache_write_tokens: int = 0,
    ):
        """Record AI usage and calculate costs."""
        occurred_at = occurred_at or timezone.now()
        provider = canonical_provider(provider)

        input_cost, output_cost = cls.calculate_cost(
            model, input_tokens, output_tokens, provider,
            cache_read_tokens=cache_read_tokens,
            cache_write_tokens=cache_write_tokens,
        )

        # Combine into metadata for the UsageMetric record
        combined_metadata = metadata or {}
        if input_cost is None:
            logger.warning('No price for model %r (provider %r); usage recorded with unknown cost', model, provider)
            combined_metadata.update({
                'pricing': 'unpriced',
                'calculated_input_cost': None,
                'calculated_output_cost': None,
                'total_estimated_cost': None,
            })
        else:
            combined_metadata.update({
                'calculated_input_cost': float(input_cost),
                'calculated_output_cost': float(output_cost),
                'total_estimated_cost': float(input_cost + output_cost),
            })

        return UsageMetric.record_ai_usage(
            organization=tenant_id,
            user_identifier=user_identifier,
            provider=provider,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            request_id=request_id,
            cache_read_tokens=cache_read_tokens,
            cache_write_tokens=cache_write_tokens,
            endpoint=endpoint,
            deployment=deployment_id_ext,
            occurred_at=occurred_at,
            metadata=combined_metadata
        )
