"""Unit tests for canonical model-ID normalization (#572) and cluster-internal ALLOWED_HOSTS (#556)."""
from __future__ import annotations

import os
import subprocess
import sys
from decimal import Decimal
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from django.http.request import validate_host

from config.settings.base import (CLUSTER_INTERNAL_HOSTS,
                                  append_cluster_internal_hosts)
from zentinelle.services.model_aliases import normalize_model_id
from zentinelle.services.usage_tracking import resolve_model_pricing

BACKEND = Path(__file__).resolve().parents[2]


class ModelAliasNormalizationTest(TestCase):
    """Pure unit tests for normalize_model_id (#572)."""

    def test_bedrock_cross_region_and_vendor_ids(self):
        cases = {
            'us.anthropic.claude-sonnet-4-6-20250514-v1:0': 'claude-sonnet-4-6-20250514',
            'eu.amazon.nova-pro-v1:0': 'nova-pro',
            'ap.mistral.mistral-large-2407-v1:0': 'mistral-large-2407',
            'global.deepseek.deepseek-r1-v1:0': 'deepseek-r1',
            'meta.llama3-3-70b-instruct-v2:0': 'llama3-3-70b-instruct',
            'anthropic.claude-sonnet-4-6:0': 'claude-sonnet-4-6',
            'arn:aws:bedrock:us-east-1:123456789012:inference-profile/us.anthropic.claude-sonnet-4-20250514-v1:0': (
                'claude-sonnet-4-20250514'
            ),
            'arn:aws:bedrock:us-west-2::foundation-model/anthropic.claude-haiku-4-5-20251001-v1:0': (
                'claude-haiku-4-5-20251001'
            ),
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_model_id(raw, 'bedrock'), expected)

    def test_openrouter_and_vertex_path_prefixes(self):
        cases = {
            'anthropic/claude-sonnet-4-6': 'claude-sonnet-4-6',
            'openai/gpt-4o': 'gpt-4o',
            'google/gemini-2.5-pro': 'gemini-2.5-pro',
            'mistralai/mistral-large': 'mistral-large',
            'deepseek/deepseek-r1': 'deepseek-r1',
            'publishers/google/models/gemini-2.5-pro': 'gemini-2.5-pro',
            'projects/acme-prod/locations/us-central1/publishers/google/models/gemini-2.5-flash': (
                'gemini-2.5-flash'
            ),
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_model_id(raw), expected)

    def test_rolling_latest_and_exp_aliases(self):
        cases = {
            'claude-3-5-sonnet-latest': 'claude-3-5-sonnet-20241022',
            'claude-3-5-haiku-latest': 'claude-3-5-haiku-20241022',
            '  GPT-4o-Latest  ': 'gpt-4o',
            'gemini-2.5-pro-exp': 'gemini-2.5-pro',
            'anthropic/claude-3-5-haiku-latest': 'claude-3-5-haiku-20241022',
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_model_id(raw), expected)

    def test_unknown_and_empty_inputs(self):
        self.assertEqual(normalize_model_id(''), '')
        self.assertEqual(normalize_model_id('   '), '')
        self.assertEqual(normalize_model_id(None), '')  # type: ignore[arg-type]
        self.assertEqual(normalize_model_id('custom-internal-model'), 'custom-internal-model')
        self.assertEqual(normalize_model_id('gemini-2.5-pro-002'), 'gemini-2.5-pro-002')
        self.assertEqual(normalize_model_id('gpt-4o-custom'), 'gpt-4o-custom')

    def test_pricing_fallback_prices_prefixed_and_aliased_models(self):
        # Catalog fallback works without DB access when registry lookup raises or returns None.
        with patch('zentinelle.services.usage_tracking._registry_pricing', return_value=None):
            bedrock = resolve_model_pricing('us.anthropic.claude-sonnet-4-20250514-v1:0', 'bedrock')
            self.assertIsNotNone(bedrock)
            self.assertEqual((bedrock['input'], bedrock['output']), (Decimal('3'), Decimal('15')))

            openrouter = resolve_model_pricing('anthropic/claude-sonnet-4-6', 'openrouter')
            self.assertIsNotNone(openrouter)
            self.assertEqual((openrouter['input'], openrouter['output']), (Decimal('3'), Decimal('15')))

            vertex = resolve_model_pricing('publishers/google/models/gemini-2.5-pro', 'google')
            self.assertIsNotNone(vertex)
            self.assertEqual((vertex['input'], vertex['output']), (Decimal('1.25'), Decimal('10')))

            alias = resolve_model_pricing('gpt-4o-latest', 'openai')
            self.assertIsNotNone(alias)
            self.assertEqual((alias['input'], alias['output']), (Decimal('2.50'), Decimal('10')))

            # Exact-match regional catalog entry still wins over normalized fallback.
            ergo_us = resolve_model_pricing('us.amazon.ergo-1.0', 'bedrock')
            self.assertIsNotNone(ergo_us)
            self.assertEqual((ergo_us['input'], ergo_us['output']), (Decimal('1.10'), Decimal('3.30')))

            # Unrelated custom suffixes remain unpriced.
            self.assertIsNone(resolve_model_pricing('gpt-4o-custom'))
            self.assertIsNone(resolve_model_pricing('gemini-2.5-pro-002'))


class ClusterInternalAllowedHostsTest(TestCase):
    """Tests for cluster-internal DNS ALLOWED_HOSTS support (#556)."""

    def test_enabled_by_default_accepts_cluster_internal_hosts(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('ZENTINELLE_ALLOW_CLUSTER_INTERNAL_HOSTS', None)
            hosts = append_cluster_internal_hosts(['api.example.com'])

        for suffix in CLUSTER_INTERNAL_HOSTS:
            self.assertIn(suffix, hosts)

        self.assertTrue(validate_host('zentinelle.default.svc.cluster.local', hosts))
        self.assertTrue(validate_host('backend.prod.svc', hosts))
        self.assertTrue(validate_host('zentinelle.ecs.local', hosts))
        self.assertTrue(validate_host('backend.zentinelle.internal', hosts))
        self.assertTrue(validate_host('api.example.com', hosts))
        self.assertFalse(validate_host('evil.example.com', hosts))
        self.assertFalse(validate_host('svc.cluster.local.evil.com', hosts))

    def test_disabled_when_env_var_is_false(self):
        for falsy in ('false', 'False', '0', 'no', 'off'):
            with self.subTest(value=falsy), patch.dict(
                os.environ, {'ZENTINELLE_ALLOW_CLUSTER_INTERNAL_HOSTS': falsy}
            ):
                hosts = append_cluster_internal_hosts(['api.example.com'])
                self.assertEqual(hosts, ['api.example.com'])
                self.assertFalse(validate_host('zentinelle.default.svc.cluster.local', hosts))
                self.assertFalse(validate_host('backend.zentinelle.internal', hosts))

    def test_wildcard_allowed_hosts_is_left_unchanged(self):
        with patch.dict(os.environ, {'ZENTINELLE_ALLOW_CLUSTER_INTERNAL_HOSTS': 'true'}):
            self.assertEqual(append_cluster_internal_hosts(['*']), ['*'])

    def test_base_settings_respect_env_flag(self):
        probe = (
            'from config.settings import base; '
            'print(".svc.cluster.local" in base.ALLOWED_HOSTS, ".internal" in base.ALLOWED_HOSTS)'
        )
        for flag, expected in (('true', 'True True'), ('false', 'False False')):
            with self.subTest(flag=flag):
                result = subprocess.run(
                    [sys.executable, '-c', probe],
                    cwd=BACKEND,
                    capture_output=True,
                    text=True,
                    env={
                        **os.environ,
                        'ALLOWED_HOSTS': 'api.example.com',
                        'ZENTINELLE_ALLOW_CLUSTER_INTERNAL_HOSTS': flag,
                    },
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip().splitlines()[-1], expected, result.stderr)
