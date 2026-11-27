"""Long originals must not inherit the short metadata-operation deadline."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from unity_gallery.client import Client


class ImmediateClient(Client):
    def __init__(self):
        self.states = 0
        self.cancellations = 0

    def background(self, work, callback):
        try:
            result = work()
        except Exception as error:
            callback(None, str(error))
        else:
            callback(result, None)

    def call(self, path, interface, method, signature=None, args=()):
        if method == 'Execute':
            return '/org/unityconnect/operations/o_' + 'a' * 32
        if method == 'Cancel':
            self.cancellations += 1
        if method == 'GetState':
            self.states += 1
            return json.dumps({'status':'running' if self.states == 1 else 'completed',
                               'result':{'temporary':True}})


class TransferDeadlineTest(unittest.TestCase):
    def test_originals_continue_beyond_the_old_total_deadline(self):
        for action in ('open', 'get', 'copy'):
            with self.subTest(action=action):
                client = ImmediateClient()
                outcomes = []
                with patch('unity_gallery.client.time.monotonic', side_effect=[0, 999]):
                    client.request('/phone', action, {'id':'b'*32}, lambda result, error: outcomes.append((result,error)))
                self.assertEqual(outcomes, [({'temporary':True}, None)])
                self.assertEqual(client.states, 2)
                self.assertEqual(client.cancellations, 0)

    def test_metadata_still_has_a_response_deadline(self):
        client = ImmediateClient()
        outcomes = []
        with patch('unity_gallery.client.time.monotonic', side_effect=[0, 999]):
            client.request('/phone', 'metadata', {'id':'b'*32}, lambda result, error: outcomes.append((result,error)))
        self.assertIn('timed out', outcomes[0][1])
        self.assertEqual(client.cancellations, 1)


if __name__ == '__main__':
    unittest.main()
