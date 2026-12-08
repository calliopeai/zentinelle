"""Unit tests for AWS Bedrock telemetry and inference-profile permissions."""
from datetime import datetime, timezone
import unittest
from unittest.mock import MagicMock, patch

from zentinelle.services.key_management.bedrock_manager import (
    BEDROCK_POLICY,
    BedrockKeyManager,
)


class TestBedrockKeyManagerTelemetry(unittest.TestCase):
    def test_bedrock_policy_allows_inference_profile_discovery(self):
        actions = BEDROCK_POLICY['Statement'][0]['Action']
        self.assertIn('bedrock:ListInferenceProfiles', actions)
        self.assertIn('bedrock:GetInferenceProfile', actions)

    @patch('zentinelle.services.key_management.bedrock_manager.boto3.Session')
    def test_get_key_usage_collects_tokens_cache_latency_and_ergo_cost(self, mock_session_cls):
        cloudwatch = MagicMock()
        metric_responses = {
            'Invocations': {'Datapoints': [{'Sum': 12.0}]},
            'InputTokenCount': {'Datapoints': [{'Sum': 1_000_000.0}]},
            'OutputTokenCount': {'Datapoints': [{'Sum': 500_000.0}]},
            'CacheReadInputTokenCount': {'Datapoints': [{'Sum': 2_000_000.0}]},
            'CacheWriteInputTokenCount': {'Datapoints': [{'Sum': 100_000.0}]},
            'InvocationLatency': {'Datapoints': [{'Average': 850.5}, {'Average': 950.5}]},
        }
        cloudwatch.get_metric_statistics.side_effect = lambda **kw: metric_responses[kw['MetricName']]

        session = MagicMock()
        session.client.side_effect = lambda svc: cloudwatch if svc == 'cloudwatch' else MagicMock()
        mock_session_cls.return_value = session

        manager = BedrockKeyManager(aws_region='us-west-2')
        start = datetime(2026, 12, 7, tzinfo=timezone.utc)
        end = datetime(2026, 12, 8, tzinfo=timezone.utc)
        usage = manager.get_key_usage('AKIAEXAMPLE', start, end, model_id='global.amazon.ergo-1.0')

        self.assertEqual(usage['invocations'], 12)
        self.assertEqual(usage['input_tokens'], 1_000_000)
        self.assertEqual(usage['output_tokens'], 500_000)
        self.assertEqual(usage['cache_read_tokens'], 2_000_000)
        self.assertEqual(usage['cache_write_tokens'], 100_000)
        self.assertEqual(usage['avg_latency_ms'], 900.5)
        self.assertEqual(usage['model_id'], 'global.amazon.ergo-1.0')
        # global.amazon.ergo-1.0: $1/M in + $3/M out => $1.00 + $1.50 = $2.50
        self.assertAlmostEqual(usage['estimated_cost_usd'], 2.5, places=6)
        for call in cloudwatch.get_metric_statistics.call_args_list:
            self.assertEqual(
                call.kwargs['Dimensions'],
                [{'Name': 'ModelId', 'Value': 'global.amazon.ergo-1.0'}],
            )
