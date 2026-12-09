"""Offline checks for the WhatsApp chat export reader (synthetic text only)."""
import importlib.util
import pathlib
import unittest
from datetime import datetime

SRC = pathlib.Path(__file__).resolve().parents[1] / 'fresko_universe' / 'whatsapp_export.py'
spec = importlib.util.spec_from_file_location('fresko_whatsapp_export_under_test', SRC)
wx = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wx)

IOS = (
    "[14/09/26, 10:22:33 AM] Messages and calls are end-to-end encrypted.\n"
    "[14/09/26, 10:23:01 AM] Agent A: Slip for container X1\n"
    "amount 50000\n"
    "UTR SYN123\n"
    "[14/09/26, 10:23:40 AM] Agent A: \u200e<attached: 00000012-PHOTO-2026-09-14-10-23-40.jpg>\n"
    "[14/09/26, 1:05:00 PM] Fresko: Received, thanks\n"
)
ANDROID = (
    "14/09/2026, 22:05 - Messages and calls are end-to-end encrypted.\n"
    "14/09/2026, 22:06 - Agent A: IMG-20260914-WA0003.jpg (file attached)\n"
    "Rate sheet\n"
    "14/09/2026, 22:07 - Agent A: <Media omitted>\n"
    "15/09/2026, 09:00 - Fresko: ok\n"
)


class WhatsAppExportTest(unittest.TestCase):
    def test_iphone_format_multiline_attachments_and_system_lines(self):
        out = wx.parse_chat(IOS, chat_key='c1')
        msgs = out['messages']
        self.assertEqual(out['date_order'], 'DMY')
        self.assertFalse(out['date_order_ambiguous'])
        self.assertEqual(len(msgs), 4)
        self.assertTrue(msgs[0]['is_system'])
        self.assertEqual(msgs[1]['sender'], 'Agent A')
        self.assertEqual(msgs[1]['text'], 'Slip for container X1\namount 50000\nUTR SYN123')
        self.assertEqual(msgs[1]['sent_at'], datetime(2026, 9, 14, 10, 23, 1))
        self.assertEqual(msgs[2]['attachments'], ['00000012-PHOTO-2026-09-14-10-23-40.jpg'])
        self.assertEqual(msgs[2]['text'], '')
        self.assertEqual(msgs[3]['sent_at'], datetime(2026, 9, 14, 13, 5, 0))

    def test_android_format_attachments_and_omitted_media(self):
        msgs = wx.parse_chat(ANDROID)['messages']
        self.assertEqual(msgs[1]['attachments'], ['IMG-20260914-WA0003.jpg'])
        self.assertIn('Rate sheet', msgs[1]['text'])
        self.assertTrue(msgs[2]['media_omitted'])
        self.assertEqual(msgs[2]['attachments'], [])
        self.assertEqual(msgs[1]['sent_at'], datetime(2026, 9, 14, 22, 6))

    def test_unproven_date_order_stays_unknown_and_keeps_text(self):
        text = "[03/04/26, 10:00:00] A: one\n[05/06/26, 11:00:00] A: two\n"
        out = wx.parse_chat(text)
        self.assertTrue(out['date_order_ambiguous'])
        self.assertIsNone(out['date_order'])
        self.assertIsNone(out['messages'][0]['sent_at'])
        self.assertEqual(out['messages'][0]['timestamp_text'], '03/04/26, 10:00:00')
        confirmed = wx.parse_chat(text, date_order='DMY')
        self.assertFalse(confirmed['date_order_ambiguous'])
        self.assertEqual(confirmed['messages'][0]['sent_at'], datetime(2026, 4, 3, 10, 0))

    def test_month_first_is_detected(self):
        out = wx.parse_chat("12/25/26, 9:15 PM - A: hi\n")
        self.assertEqual(out['date_order'], 'MDY')
        self.assertEqual(out['messages'][0]['sent_at'], datetime(2026, 12, 25, 21, 15))

    def test_contradictory_dates_are_not_guessed(self):
        out = wx.parse_chat("13/01/26, 10:00 - A: x\n01/13/26, 10:00 - A: y\n")
        self.assertIsNone(out['date_order'])
        self.assertTrue(all(m['sent_at'] is None for m in out['messages']))

    def test_keys_are_stable_unique_and_survive_reimport(self):
        first = [m['message_key'] for m in wx.parse_chat(IOS, chat_key='c1')['messages']]
        again = [m['message_key'] for m in wx.parse_chat(IOS, chat_key='c1')['messages']]
        self.assertEqual(first, again)
        self.assertEqual(len(set(first)), len(first))
        other_chat = [m['message_key'] for m in wx.parse_chat(IOS, chat_key='c2')['messages']]
        self.assertFalse(set(first) & set(other_chat))
        dup = "[14/09/26, 10:00:00] A: ok\n[14/09/26, 10:00:00] A: ok\n"
        keys = [m['message_key'] for m in wx.parse_chat(dup)['messages']]
        self.assertEqual(len(set(keys)), 2, "identical repeated messages stay distinct")

    def test_overlapping_later_export_reuses_keys(self):
        later = IOS + "[15/09/26, 9:00:00 AM] Agent A: next day\n"
        old = {m['message_key'] for m in wx.parse_chat(IOS, chat_key='c1')['messages']}
        new = [m['message_key'] for m in wx.parse_chat(later, chat_key='c1')['messages']]
        self.assertTrue(old.issubset(set(new)))
        self.assertEqual(len(set(new) - old), 1)

    def test_bom_crlf_dot_times_and_invalid_dates(self):
        out = wx.parse_chat("\ufeff14.09.26, 10.05 - A: dots\r\n31/02/26, 10:00 - A: bad date\r\n")
        self.assertEqual(out['messages'][0]['sent_at'], datetime(2026, 9, 14, 10, 5))
        self.assertIsNone(out['messages'][1]['sent_at'])
        self.assertEqual(out['messages'][1]['text'], 'bad date')

    def test_preamble_and_empty_text(self):
        self.assertEqual(wx.parse_chat("")['messages'], [])
        self.assertEqual(len(wx.parse_chat("random header\n14/09/26, 10:00 - A: x\n")['messages']), 1)


if __name__ == '__main__':
    unittest.main()
