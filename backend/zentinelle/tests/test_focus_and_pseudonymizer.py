"""Tests for FinOps FOCUS 1.1 export, ClickHouse ledger DDL, and Reversible PII Pseudonymizer."""
import csv
import io
import json
import re
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from zentinelle.auth.roles import ROLE_VIEWER, assign_role, ensure_groups_exist
from zentinelle.models import UsageMetric
from zentinelle.services.focus_export import (FOCUS_1_1_COLUMNS,
                                              project_metric_to_focus)
from zentinelle.services.pseudonymizer import pseudonymize, restore
from zentinelle.tests._two_tenants_portal import (TENANT_A, TENANT_B,
                                                  TwoTenantTestCase)

User = get_user_model()


# ---------------------------------------------------------------------------
# ClickHouse DDL checks (#572 / #584)
# ---------------------------------------------------------------------------


def test_clickhouse_schema_contains_ledger_and_otel_spans():
    schema_path = Path(__file__).resolve().parents[1] / 'clickhouse' / 'schema.sql'
    sql = schema_path.read_text(encoding='utf-8')

    assert 'CREATE TABLE IF NOT EXISTS llm_usage_ledger' in sql
    assert 'CREATE TABLE IF NOT EXISTS otel_spans' in sql
    assert sql.count('ENGINE = ReplacingMergeTree()') >= 2

    for col in (
        'tenant_id',
        'request_id',
        'agent_id',
        'provider',
        'model',
        'input_tokens',
        'output_tokens',
        'cache_read_tokens',
        'cache_write_tokens',
        'reasoning_tokens',
        'cost_usd',
        'occurred_at',
    ):
        assert col in sql

    for col in (
        'trace_id',
        'span_id',
        'parent_span_id',
        'session_id',
        'span_name',
        'duration_ms',
        'status',
        'telemetry_attributes',
    ):
        assert col in sql


# ---------------------------------------------------------------------------
# Reversible PII Pseudonymizer unit tests (#582)
# ---------------------------------------------------------------------------


def test_pseudonymize_and_restore_round_trip_all_pii_types():
    original = (
        'Contact alice.smith@example.com or bob+ops@corp.io, '
        'SSN 123-45-6789, phone (415) 555-0199 or 212-555-0142, '
        'card 4111-2222-3333-4444, server 192.168.1.42.'
    )
    redacted, token_map = pseudonymize(original, session_id='sess-1', secret='unit-secret')

    assert 'alice.smith@example.com' not in redacted
    assert 'bob+ops@corp.io' not in redacted
    assert '123-45-6789' not in redacted
    assert '(415) 555-0199' not in redacted
    assert '212-555-0142' not in redacted
    assert '4111-2222-3333-4444' not in redacted
    assert '192.168.1.42' not in redacted

    assert re.search(r'<PII:EMAIL:[0-9a-f]{8}>', redacted)
    assert re.search(r'<PII:SSN:[0-9a-f]{8}>', redacted)
    assert re.search(r'<PII:PHONE:[0-9a-f]{8}>', redacted)
    assert re.search(r'<PII:CARD:[0-9a-f]{8}>', redacted)
    assert re.search(r'<PII:IPV4:[0-9a-f]{8}>', redacted)

    assert len(token_map) == 7
    assert restore(redacted, token_map) == original


def test_pseudonymize_deterministic_within_session_and_isolated_across_sessions():
    text = 'Send to alice@example.com and cc alice@example.com'
    redacted_1a, map_1a = pseudonymize(text, session_id='sess-alpha', secret='s3cr3t')
    redacted_1b, map_1b = pseudonymize(text, session_id='sess-alpha', secret='s3cr3t')
    redacted_2, map_2 = pseudonymize(text, session_id='sess-beta', secret='s3cr3t')

    assert redacted_1a == redacted_1b
    assert map_1a == map_1b
    assert len(map_1a) == 1
    token_alpha = next(iter(map_1a))
    assert redacted_1a.count(token_alpha) == 2

    assert redacted_2 != redacted_1a
    assert map_2 != map_1a


def test_pseudonymize_preserves_uuids_and_git_shas():
    uuid_val = '550e8400-e29b-41d4-a716-446655440000'
    numeric_uuid = '12345678-1234-5678-1234-567812345678'
    git_sha = '01234567890123456789abcdef0123456789abcd'
    text = (
        f'Trace {uuid_val}, req {numeric_uuid}, commit {git_sha}, '
        'owner dev@example.com'
    )

    redacted, token_map = pseudonymize(text, session_id='sess-tech', secret='k')

    assert uuid_val in redacted
    assert numeric_uuid in redacted
    assert git_sha in redacted
    assert 'dev@example.com' not in redacted
    assert len(token_map) == 1
    assert restore(redacted, token_map) == text


# ---------------------------------------------------------------------------
# FinOps FOCUS 1.1 & Pseudonymize API tests
# ---------------------------------------------------------------------------


@override_settings(AUTH_MODE='local')
class FocusExportAPITests(TwoTenantTestCase):
    def setUp(self):
        super().setUp()
        ensure_groups_exist()
        self.viewer = User.objects.create_user(
            username='viewer-focus',
            email='viewer-focus@example.com',
            password='password123',
        )
        assign_role(self.viewer, ROLE_VIEWER)
        self.viewer.tenant_id = TENANT_A

        self.client_api = APIClient()
        self.client_api.force_authenticate(user=self.viewer)

        now = timezone.now()
        self.metric_a = UsageMetric.objects.create(
            tenant_id=TENANT_A,
            endpoint=self.agent_a,
            category=UsageMetric.Category.API_TOKENS,
            metric_type=UsageMetric.MetricType.AI_INPUT_TOKENS,
            value=Decimal('1500'),
            unit='tokens',
            user_identifier='alice',
            ai_provider='aws_bedrock',
            ai_model='claude-3-7-sonnet',
            ai_request_id='req-a-1',
            metadata={'cost_usd': '0.004500'},
            occurred_at=now - timedelta(days=1),
        )
        self.metric_a_old = UsageMetric.objects.create(
            tenant_id=TENANT_A,
            endpoint=self.agent_a,
            category=UsageMetric.Category.API_TOKENS,
            metric_type=UsageMetric.MetricType.AI_OUTPUT_TOKENS,
            value=Decimal('200'),
            unit='tokens',
            ai_provider='anthropic',
            ai_model='claude-3-7-sonnet',
            ai_request_id='req-a-old',
            metadata={'cost_usd': '0.003000'},
            occurred_at=now - timedelta(days=60),
        )
        self.metric_b = UsageMetric.objects.create(
            tenant_id=TENANT_B,
            endpoint=self.agent_b,
            category=UsageMetric.Category.API_TOKENS,
            metric_type=UsageMetric.MetricType.AI_INPUT_TOKENS,
            value=Decimal('9999'),
            unit='tokens',
            ai_provider='openai',
            ai_model='gpt-4o',
            ai_request_id='req-b-secret',
            metadata={'cost_usd': '0.123456'},
            occurred_at=now - timedelta(hours=2),
        )

    def test_project_metric_to_focus_columns(self):
        row = project_metric_to_focus(self.metric_a)
        assert tuple(row.keys()) == FOCUS_1_1_COLUMNS
        assert row['BillingAccountId'] == TENANT_A
        assert row['ChargeCategory'] == 'Usage'
        assert row['ProviderName'] == 'bedrock'
        assert row['ServiceName'] == 'AI Inference'
        assert row['ResourceId'] == self.agent_a.agent_id
        assert row['SkuId'] == 'claude-3-7-sonnet:ai_input_tokens'
        assert row['ConsumedQuantity'] == 1500.0
        assert row['ConsumedUnit'] == 'tokens'
        assert row['EffectiveCost'] == 0.0045
        assert row['BilledCost'] == 0.0045
        assert row['Tags']['ai_request_id'] == 'req-a-1'

    def test_focus_json_export_viewer_and_tenant_isolation(self):
        url = reverse('zentinelle:finops-focus-export')
        resp = self.client_api.get(url, {'format': 'json', 'window_days': 30})
        assert resp.status_code == 200
        body = resp.json()
        assert body['spec'] == 'FOCUS 1.1'
        assert body['columns'] == list(FOCUS_1_1_COLUMNS)
        assert body['count'] == 1
        assert body['rows'][0]['BillingAccountId'] == TENANT_A
        assert body['rows'][0]['Tags']['ai_request_id'] == 'req-a-1'

    def test_focus_csv_export_header_and_tenant_isolation(self):
        url = reverse('zentinelle:finops-focus-export')
        resp = self.client_api.get(url, {'format': 'csv', 'window_days': 30})
        assert resp.status_code == 200
        assert 'text/csv' in resp['Content-Type']

        reader = csv.DictReader(io.StringIO(resp.content.decode('utf-8')))
        assert tuple(reader.fieldnames) == FOCUS_1_1_COLUMNS
        rows = list(reader)
        assert len(rows) == 1
        assert rows[0]['BillingAccountId'] == TENANT_A
        assert rows[0]['ProviderName'] == 'bedrock'
        tags = json.loads(rows[0]['Tags'])
        assert tags['ai_request_id'] == 'req-a-1'

    def test_focus_export_validates_query_params(self):
        url = reverse('zentinelle:finops-focus-export')
        assert self.client_api.get(url, {'format': 'xml'}).status_code == 400
        assert self.client_api.get(url, {'window_days': 'abc'}).status_code == 400
        assert self.client_api.get(url, {'window_days': 0}).status_code == 400


@override_settings(AUTH_MODE='local')
class PseudonymizeAPITests(TwoTenantTestCase):
    def setUp(self):
        super().setUp()
        self.api_client = APIClient()

    def test_pseudonymize_and_restore_endpoints_round_trip(self):
        p_url = reverse('zentinelle:pseudonymize')
        r_url = reverse('zentinelle:pseudonymize-restore')

        original = 'Email jane@example.com, IP 10.0.0.5, SSN 123-45-6789'
        resp = self.api_client.post(
            p_url,
            {'text': original, 'session_id': 'sess-api-1'},
            format='json',
            HTTP_X_ZENTINELLE_KEY=self.key_a,
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body['redactions_count'] == 3
        assert len(body['token_map']) == 3
        assert 'jane@example.com' not in body['text']
        assert '10.0.0.5' not in body['text']
        assert '123-45-6789' not in body['text']

        restore_resp = self.api_client.post(
            r_url,
            {'text': body['text'], 'token_map': body['token_map']},
            format='json',
            HTTP_X_ZENTINELLE_KEY=self.key_a,
        )
        assert restore_resp.status_code == 200
        assert restore_resp.json()['text'] == original

    def test_pseudonymize_requires_api_key_and_valid_payload(self):
        p_url = reverse('zentinelle:pseudonymize')
        r_url = reverse('zentinelle:pseudonymize-restore')

        unauth = self.api_client.post(p_url, {'text': 'a@b.com'}, format='json')
        assert unauth.status_code in (401, 403)

        bad_p = self.api_client.post(
            p_url,
            {'text': 123},
            format='json',
            HTTP_X_ZENTINELLE_KEY=self.key_a,
        )
        assert bad_p.status_code == 400

        bad_r = self.api_client.post(
            r_url,
            {'text': 'hi', 'token_map': 'not-a-dict'},
            format='json',
            HTTP_X_ZENTINELLE_KEY=self.key_a,
        )
        assert bad_r.status_code == 400
