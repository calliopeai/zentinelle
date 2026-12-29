"""TLS to the Temporal frontend from TEMPORAL_TLS_*.

The web client and the worker both connect through
zentinelle.temporal.client.connect, so these cover both.
"""
import asyncio
import tempfile
from pathlib import Path
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from zentinelle.temporal import client as temporal_client
from zentinelle.temporal.client import connect, tls_config

CA = '-----BEGIN CERTIFICATE-----\nY2E=\n-----END CERTIFICATE-----\n'
CERT = '-----BEGIN CERTIFICATE-----\nY2VydA==\n-----END CERTIFICATE-----\n'
KEY = '-----BEGIN PRIVATE KEY-----\na2V5\n-----END PRIVATE KEY-----\n'

NO_TLS = {
    'TEMPORAL_TLS_CA': '',
    'TEMPORAL_TLS_CERT': '',
    'TEMPORAL_TLS_KEY': '',
    'TEMPORAL_TLS_SERVER_NAME': '',
}


@override_settings(**NO_TLS)
class TlsConfigTests(SimpleTestCase):

    def test_nothing_set_is_plaintext(self):
        self.assertIsNone(tls_config())

    def test_pem_values_become_the_client_identity(self):
        with self.settings(TEMPORAL_TLS_CA=CA, TEMPORAL_TLS_CERT=CERT + '\n', TEMPORAL_TLS_KEY=KEY,
                           TEMPORAL_TLS_SERVER_NAME='temporal.example.internal'):
            tls = tls_config()
        self.assertEqual(tls.server_root_ca_cert, CA.strip().encode())
        self.assertEqual(tls.client_cert, CERT.strip().encode())
        self.assertEqual(tls.client_private_key, KEY.strip().encode())
        self.assertEqual(tls.domain, 'temporal.example.internal')

    def test_values_may_name_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = {}
            for name, pem in (('ca', CA), ('cert', CERT), ('key', KEY)):
                files[name] = Path(tmp) / f'{name}.pem'
                files[name].write_text(pem)
            with self.settings(TEMPORAL_TLS_CA=str(files['ca']), TEMPORAL_TLS_CERT=str(files['cert']),
                               TEMPORAL_TLS_KEY=str(files['key'])):
                tls = tls_config()
        self.assertEqual(tls.server_root_ca_cert, CA.encode())
        self.assertEqual(tls.client_cert, CERT.encode())
        self.assertEqual(tls.client_private_key, KEY.encode())
        self.assertIsNone(tls.domain)

    def test_a_ca_alone_is_server_checked_tls(self):
        with self.settings(TEMPORAL_TLS_CA=CA):
            tls = tls_config()
        self.assertEqual(tls.server_root_ca_cert, CA.strip().encode())
        self.assertIsNone(tls.client_cert)
        self.assertIsNone(tls.client_private_key)

    def test_a_server_name_alone_is_tls(self):
        with self.settings(TEMPORAL_TLS_SERVER_NAME='temporal.example.internal'):
            tls = tls_config()
        self.assertEqual(tls.domain, 'temporal.example.internal')
        self.assertIsNone(tls.server_root_ca_cert)

    def test_half_a_client_identity_is_refused(self):
        for present in ({'TEMPORAL_TLS_CERT': CERT}, {'TEMPORAL_TLS_KEY': KEY}):
            with self.subTest(present=list(present)), self.settings(TEMPORAL_TLS_CA=CA, **present):
                with self.assertRaisesMessage(ImproperlyConfigured, 'are a pair'):
                    tls_config()

    def test_an_unreadable_value_is_refused_without_quoting_it(self):
        secret = 'not-a-pem-and-not-a-file-s3cr3t'
        with self.settings(TEMPORAL_TLS_CERT=CERT, TEMPORAL_TLS_KEY=secret):
            with self.assertRaises(ImproperlyConfigured) as raised:
                tls_config()
        self.assertIn('TEMPORAL_TLS_KEY', str(raised.exception))
        self.assertNotIn(secret, str(raised.exception))
        self.assertIsNone(raised.exception.__cause__)
        self.assertTrue(raised.exception.__suppress_context__)


@override_settings(TEMPORAL_ADDRESS='temporal.invalid:7233', TEMPORAL_NAMESPACE='zentinelle', **NO_TLS)
class ConnectTests(SimpleTestCase):

    def connect_with(self):
        calls = []

        async def fake_connect(address, **kwargs):
            calls.append((address, kwargs))
            return 'client'

        with patch.object(temporal_client.Client, 'connect', fake_connect):
            self.assertEqual(asyncio.run(connect()), 'client')
        self.assertEqual(len(calls), 1)
        return calls[0]

    def test_without_tls_stays_plaintext(self):
        address, kwargs = self.connect_with()
        self.assertEqual(address, 'temporal.invalid:7233')
        self.assertEqual(kwargs, {'namespace': 'zentinelle', 'tls': False})

    def test_passes_the_tls_config(self):
        with self.settings(TEMPORAL_TLS_CA=CA, TEMPORAL_TLS_CERT=CERT, TEMPORAL_TLS_KEY=KEY,
                           TEMPORAL_TLS_SERVER_NAME='temporal.example.internal'):
            _, kwargs = self.connect_with()
        tls = kwargs['tls']
        self.assertEqual(tls.client_cert, CERT.strip().encode())
        self.assertEqual(tls.client_private_key, KEY.strip().encode())
        self.assertEqual(tls.server_root_ca_cert, CA.strip().encode())
        self.assertEqual(tls.domain, 'temporal.example.internal')

    def test_a_misconfiguration_never_dials(self):
        async def fail_connect(*args, **kwargs):
            raise AssertionError('dialed with half a client identity')

        with self.settings(TEMPORAL_TLS_CERT=CERT), \
                patch.object(temporal_client.Client, 'connect', fail_connect):
            with self.assertRaises(ImproperlyConfigured):
                asyncio.run(connect())

    def test_the_worker_connects_through_the_same_helper(self):
        from zentinelle.management.commands import temporal_worker
        self.assertIs(temporal_worker.connect, connect)
