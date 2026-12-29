"""Canonical provider model-ID normalization (#572).

Pure Python, zero database dependencies. Normalizes provider-prefixed,
cross-region, ARN-wrapped, version-suffixed, and rolling alias model
identifiers into canonical catalog slugs so pricing lookup works across
AWS Bedrock, OpenRouter, Google Vertex AI, Anthropic, OpenAI, and Gemini
without fuzzy substring matching.
"""
from __future__ import annotations

import re

# AWS Bedrock cross-region inference profile prefixes.
_BEDROCK_REGION_PREFIXES = (
    'us.',
    'eu.',
    'ap.',
    'global.',
)

# AWS Bedrock foundation model vendor prefixes.
_BEDROCK_VENDOR_PREFIXES = (
    'anthropic.',
    'amazon.',
    'meta.',
    'mistral.',
    'deepseek.',
    'cohere.',
    'ai21.',
    'stability.',
)

# OpenRouter / Vertex / gateway path prefixes (ordered longest-first).
_PATH_PREFIXES = (
    'publishers/google/models/',
    'publishers/anthropic/models/',
    'publishers/meta/models/',
    'publishers/mistralai/models/',
    'models/',
    'anthropic/',
    'openai/',
    'google/',
    'mistralai/',
    'deepseek/',
    'meta-llama/',
    'amazon/',
    'cohere/',
    'x-ai/',
)

# Bedrock ARN prefix: arn:aws[-partition]:bedrock:<region>:<account>:<resource>/<model-id>
_BEDROCK_ARN_RE = re.compile(
    r'^arn:aws(?:-[a-z-]+)?:bedrock:[^:]*:[^:]*:(?:foundation-model|inference-profile)/'
)

# Vertex AI full resource path: projects/<p>/locations/<l>/publishers/<pub>/models/<model>
_VERTEX_RESOURCE_RE = re.compile(
    r'^projects/[^/]+/locations/[^/]+/publishers/[^/]+/models/'
)

# Trailing Bedrock version suffixes such as `-v1:0`, `-v2:0`, `:0`.
_BEDROCK_VERSION_SUFFIX_RE = re.compile(r'(?:-v\d+:\d+|:\d+|-v\d+)$')

# Canonical alias mappings for rolling `-latest` / `-exp` provider tags.
MODEL_ALIASES: dict[str, str] = {
    'claude-3-5-sonnet-latest': 'claude-3-5-sonnet-20241022',
    'claude-3-5-haiku-latest': 'claude-3-5-haiku-20241022',
    'claude-sonnet-4-latest': 'claude-sonnet-4-20250514',
    'claude-opus-4-latest': 'claude-opus-4-20250514',
    'claude-sonnet-4-5-latest': 'claude-sonnet-4-5-20250929',
    'claude-opus-4-5-latest': 'claude-opus-4-5-20251101',
    'claude-haiku-4-5-latest': 'claude-haiku-4-5-20251001',
    'claude-sonnet-4-6-latest': 'claude-sonnet-4-6',
    'claude-opus-4-6-latest': 'claude-opus-4-6',
    'gpt-4o-latest': 'gpt-4o',
    'chatgpt-4o-latest': 'gpt-4o',
    'gpt-4o-mini-latest': 'gpt-4o-mini',
    'gemini-2.5-pro-exp': 'gemini-2.5-pro',
    'gemini-2.5-pro-latest': 'gemini-2.5-pro',
    'gemini-2.5-flash-latest': 'gemini-2.5-flash',
}


def normalize_model_id(model: str, provider: str = '') -> str:
    """Return the canonical catalog model slug for a provider model identifier.

    Strips whitespace, lowercases, unwraps Bedrock ARNs / cross-region & vendor
    prefixes / version suffixes, strips OpenRouter and Vertex path prefixes,
    and resolves known rolling aliases (e.g. `-latest`, `-exp`).

    Returns an empty string for empty or non-string inputs.
    """
    if not isinstance(model, str):
        return ''
    slug = model.strip().lower()
    if not slug:
        return ''

    # 1. Unwrap Bedrock ARNs and full Vertex AI resource paths.
    slug = _BEDROCK_ARN_RE.sub('', slug)
    slug = _VERTEX_RESOURCE_RE.sub('', slug)

    # 2. Strip OpenRouter / Vertex relative path prefixes.
    for prefix in _PATH_PREFIXES:
        if slug.startswith(prefix):
            slug = slug[len(prefix):]
            break

    # 3. Strip Bedrock cross-region prefix (e.g. `us.`, `eu.`, `ap.`, `global.`).
    for prefix in _BEDROCK_REGION_PREFIXES:
        if slug.startswith(prefix):
            slug = slug[len(prefix):]
            break

    # 4. Strip Bedrock vendor prefix (e.g. `anthropic.`, `amazon.`, `meta.`).
    for prefix in _BEDROCK_VENDOR_PREFIXES:
        if slug.startswith(prefix):
            slug = slug[len(prefix):]
            break

    # 5. Strip trailing Bedrock version suffixes (`-v1:0`, `-v2:0`, `:0`).
    slug = _BEDROCK_VERSION_SUFFIX_RE.sub('', slug)

    # 6. Resolve known rolling provider aliases.
    slug = MODEL_ALIASES.get(slug, slug)

    return slug
