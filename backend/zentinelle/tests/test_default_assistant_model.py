"""The assistant's default model is the newest Sonnet from the live list."""
from unittest import mock

from django.test import SimpleTestCase

from zentinelle.services import llm_model_discovery as discovery

LIVE = [  # newest first, as fetch_live_models returns them
    {'value': 'claude-haiku-5-5'},
    {'value': 'claude-sonnet-5-5'},
    {'value': 'claude-opus-5-5'},
    {'value': 'claude-sonnet-5'},
]


class NewestAnthropicModelTests(SimpleTestCase):
    def test_picks_newest_model_in_tier(self):
        with mock.patch.object(discovery, 'fetch_live_models', return_value=LIVE):
            self.assertEqual(discovery.newest_anthropic_model('t'), 'claude-sonnet-5-5')
            self.assertEqual(discovery.newest_anthropic_model('t', 'haiku'), 'claude-haiku-5-5')
            self.assertEqual(discovery.newest_anthropic_model('t', 'opus'), 'claude-opus-5-5')

    def test_none_when_list_unavailable(self):
        with mock.patch.object(discovery, 'fetch_live_models', return_value=None):
            self.assertIsNone(discovery.newest_anthropic_model('t'))
