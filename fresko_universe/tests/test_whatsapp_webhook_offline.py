"""Offline checks for the WhatsApp webhook security and parsing (no Frappe)."""
import hashlib
import hmac
import importlib.util
import pathlib
import sys
import types
import unittest
from unittest.mock import patch

SRC = pathlib.Path(__file__).resolve().parents[1] / 'fresko_universe' / 'whatsapp_webhook.py'


def _payload(phone_id='PHONE-1', messages=None):
    return {'object': 'whatsapp_business_account', 'entry': [{'changes': [{'value': {
        'metadata': {'phone_number_id': phone_id},
        'contacts': [{'wa_id': '911234567890'}],
        'messages': messages if messages is not None else [
            {'id': 'wamid.A', 'from': '911234567890', 'timestamp': '1765280000', 'type': 'text', 'text': {'body': 'slip 50000'}}]}}]}]}


class WhatsAppWebhookOfflineTest(unittest.TestCase):
    def setUp(self):
        frappe = types.ModuleType('frappe')
        frappe.whitelist = lambda *a, **k: (lambda fn: fn)
        frappe.conf = {}
        utils = types.ModuleType('frappe.utils')
        utils.now_datetime = lambda: None
        werkzeug = types.ModuleType('werkzeug')
        wrappers = types.ModuleType('werkzeug.wrappers')
        wrappers.Response = object
        self.patch = patch.dict(sys.modules, {'frappe': frappe, 'frappe.utils': utils,
                                              'werkzeug': werkzeug, 'werkzeug.wrappers': wrappers})
        self.patch.start()
        self.addCleanup(self.patch.stop)
        spec = importlib.util.spec_from_file_location('fresko_whatsapp_under_test', SRC)
        self.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.m)

    def test_signature_must_match_exact_body_and_secret(self):
        body = b'{"object":"whatsapp_business_account"}'
        good = 'sha256=' + hmac.new(b'app-secret', body, hashlib.sha256).hexdigest()
        self.assertTrue(self.m.valid_signature(body, good, 'app-secret'))
        self.assertFalse(self.m.valid_signature(body + b' ', good, 'app-secret'))
        self.assertFalse(self.m.valid_signature(body, good, 'other-secret'))
        self.assertFalse(self.m.valid_signature(body, good.replace('sha256=', 'sha1='), 'app-secret'))
        self.assertFalse(self.m.valid_signature(body, None, 'app-secret'))
        self.assertFalse(self.m.valid_signature(body, good, None))

    def test_handshake_requires_the_verify_token(self):
        args = {'hub.mode': 'subscribe', 'hub.verify_token': 'tok', 'hub.challenge': '12345'}
        self.assertEqual(self.m.verify_handshake(args, 'tok'), '12345')
        self.assertIsNone(self.m.verify_handshake(dict(args, **{'hub.verify_token': 'bad'}), 'tok'))
        self.assertIsNone(self.m.verify_handshake(args, None))
        self.assertIsNone(self.m.verify_handshake(dict(args, **{'hub.challenge': '<script>'}), 'tok'))
        self.assertIsNone(self.m.verify_handshake(dict(args, **{'hub.mode': 'unsubscribe'}), 'tok'))

    def test_only_fresko_numbers_and_well_formed_messages_are_taken(self):
        self.assertEqual(len(self.m.extract_messages(_payload(), {'PHONE-1'})), 1)
        self.assertEqual(self.m.extract_messages(_payload('OTHER'), {'PHONE-1'}), [])
        self.assertEqual(self.m.extract_messages({'object': 'page'}, {'PHONE-1'}), [])
        self.assertEqual(self.m.extract_messages(None, {'PHONE-1'}), [])
        broken = _payload(messages=[{'id': 'x'}, {'from': '1'}, 'junk'])
        self.assertEqual(self.m.extract_messages(broken, {'PHONE-1'}), [])
        statuses_only = _payload(messages=[])
        self.assertEqual(self.m.extract_messages(statuses_only, {'PHONE-1'}), [])

    def test_message_cap_bounds_work_per_delivery(self):
        many = [{'id': f'wamid.{i}', 'from': '1', 'type': 'text', 'text': {'body': 'x'}} for i in range(self.m.MAX_MESSAGES + 5)]
        self.assertEqual(len(self.m.extract_messages(_payload(messages=many), {'PHONE-1'})), self.m.MAX_MESSAGES)

    def test_notes_keep_text_and_flag_undownloaded_media(self):
        self.assertEqual(self.m._note({'type': 'text', 'text': {'body': 'slip 50000'}}), 'slip 50000')
        note = self.m._note({'type': 'image', 'image': {'id': 'MEDIA-1', 'caption': 'GHK stock'}})
        self.assertIn('image received; file not yet downloaded', note)
        self.assertIn('GHK stock', note)
        self.assertLessEqual(len(self.m._note({'type': 'text', 'text': {'body': 'x' * 5000}})), 2000)

    def test_bad_timestamp_stays_unknown(self):
        self.assertIsNone(self.m._sent_at('not-a-number'))
        self.assertIsNone(self.m._sent_at(None))


if __name__ == '__main__':
    unittest.main()
