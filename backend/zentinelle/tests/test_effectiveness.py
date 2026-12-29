"""Unit tests for deterministic Agent Effectiveness & Functional Assertions
and FinOps cache-tier pricing + Bedrock canonicalization."""
from decimal import Decimal

from zentinelle.services.effectiveness import evaluate_contract
from zentinelle.services.usage_ingest import normalize_tokens, server_cost
from zentinelle.services.usage_tracking import canonical_provider


def test_canonical_provider_normalizes_aws_bedrock():
    assert canonical_provider('aws_bedrock') == 'bedrock'
    assert canonical_provider('AWS_BEDROCK') == 'bedrock'
    assert canonical_provider('bedrock') == 'bedrock'
    assert canonical_provider('anthropic') == 'anthropic'


def test_cache_tier_pricing_prevents_overstatement():
    # Amazon Ergo Global: $1.00/M input, $0.03/M cache_read, $1.25/M cache_write, $3.00/M output
    tokens = normalize_tokens({
        'input_tokens': 1_000_000,
        'cache_read_tokens': 1_000_000,
        'cache_write_tokens': 1_000_000,
        'output_tokens': 1_000_000,
    })
    cost = server_cost('global.amazon.ergo-1.0', tokens, provider='bedrock')
    assert cost == Decimal('5.28')  # 1.00 + 0.03 + 1.25 + 3.00 (not 6.00 or 10.00!)


def test_normalize_tokens_handles_inclusive_cache_flag():
    tokens = normalize_tokens({
        'prompt_tokens': 5500,
        'cache_read_input_tokens': 4000,
        'cache_creation_input_tokens': 1000,
        'completion_tokens': 200,
        'prompt_tokens_includes_cache': True,
    })
    assert tokens == {
        'input_tokens': 500,
        'output_tokens': 200,
        'cache_read_tokens': 4000,
        'cache_write_tokens': 1000,
    }


def test_evaluate_contract_all_pass():
    outcome = {
        'status': 'completed',
        'turns': 4,
        'cost_usd': 0.12,
        'tools_called': ['search_docs', 'write_report'],
        'errors': [],
        'artifacts': ['summary.md'],
    }
    contract = {
        'expected_status': 'completed',
        'max_turns': 6,
        'max_cost_usd': 0.50,
        'must_call_tools': ['search_docs', 'write_report'],
        'must_not_error': True,
        'required_artifacts': ['summary.md'],
    }
    res = evaluate_contract(outcome, contract)
    assert res['all_passed'] is True
    assert res['evaluated'] == 6
    assert res['passed'] == 6
    assert res['failed'] == 0


def test_evaluate_contract_catches_failures():
    outcome = {
        'status': 'failed',
        'turns': 12,
        'cost_usd': 1.40,
        'tools_called': ['search_docs'],
        'errors': ['timeout'],
        'artifacts': [],
    }
    contract = {
        'expected_status': 'completed',
        'max_turns': 6,
        'max_cost_usd': 0.50,
        'must_call_tools': ['search_docs', 'write_report'],
        'must_not_error': True,
        'required_artifacts': ['summary.md'],
    }
    res = evaluate_contract(outcome, contract)
    assert res['all_passed'] is False
    assert res['evaluated'] == 6
    assert res['failed'] == 6
