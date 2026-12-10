from http.client import HTTPConnection
import json
from threading import Thread
import unittest
from unittest.mock import Mock

from serverless.cloud_benchmark.review_gallery import GalleryServer
from tests.offline_network import gallery_fixture


class PacketGalleryHTTPTests(unittest.TestCase):
    def setUp(self):
        self.data = Mock()
        self.data.pairs = [{'id': 'set-a:example', 'baseline': 'layoutgpt', 'roomType': 'bedroom'}]
        self.server = GalleryServer(self.data)
        self.enterContext(gallery_fixture(self.server))
        self.thread = Thread(target=self.server.serve_forever, kwargs={'poll_interval': .02}, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.shutdown)

    def request(self, path, method='GET', headers=None):
        connection = HTTPConnection('127.0.0.1', self.server.server_port, timeout=3)
        try:
            connection.request(method, path, headers=headers or {})
            response = connection.getresponse()
            return response.status, response.headers, response.read()
        finally:
            connection.close()

    def test_index_png_and_message(self):
        self.data.image.return_value = b'original PNG bytes'
        self.data.message.return_value = 'Exact\nreview text'
        prefix = self.server.base
        status, _, body = self.request(prefix + 'api/pairs')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['pairs'], self.data.pairs)
        self.assertEqual(len(json.loads(body)['profiles']), 5)
        status, headers, body = self.request(prefix + 'api/image/set-a%3Aexample/1')
        self.assertEqual((status, body), (200, self.data.image.return_value))
        self.assertEqual(headers['Content-Type'], 'image/png')
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.data.image.assert_called_once_with('set-a:example', 1)
        status, _, body = self.request(prefix + 'api/message/set-a%3Aexample/0/access')
        self.assertEqual((status, body), (200, b'Exact\nreview text'))
        self.data.message.assert_called_once_with('set-a:example', 0, 'access')

    def test_close_is_local_to_the_open_session(self):
        self.assertEqual(self.request('/api/pairs')[0], 404)
        self.assertEqual(self.request(self.server.base + 'api/close', 'POST')[0], 404)
        self.assertTrue(self.thread.is_alive())
        status, _, _ = self.request(self.server.base + 'api/close', 'POST',
                                    {'Origin': 'http://' + self.server.authority})
        self.assertEqual(status, 200)
        self.thread.join(2)
        self.assertFalse(self.thread.is_alive())

    def test_operator_reviewer_prompts_and_exact_message_are_private_read_only_routes(self):
        self.data.reviewer_prompts.return_value = {'reviewers': [{'reviewerId': 'r1', 'reviewPrompt': 'Frozen\ntext'}]}
        self.data.reviewer_message.return_value = 'Exact\nassembled message'
        prefix = self.server.base
        status, headers, body = self.request(prefix + 'api/reviewer-prompts')
        self.assertEqual((status, json.loads(body)), (200, self.data.reviewer_prompts.return_value))
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertEqual(headers['Content-Type'], 'application/json; charset=utf-8')
        status, _, body = self.request(prefix + 'api/reviewer-message/reviewer-01/set-a%3Aexample')
        self.assertEqual((status, body), (200, b'Exact\nassembled message'))
        self.data.reviewer_message.assert_called_once_with('reviewer-01', 'set-a:example')
        self.data.reviewer_reference.return_value = {'order': 1, 'evidence': None}
        status, headers, body = self.request(prefix + 'api/reviewer-reference/reviewer-01/set-a%3Aexample')
        self.assertEqual((status, json.loads(body)), (200, self.data.reviewer_reference.return_value))
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.data.reviewer_reference.assert_called_once_with('reviewer-01', 'set-a:example')
        self.assertEqual(self.request('/api/reviewer-reference/reviewer-01/pair')[0], 404)
        self.assertEqual(self.request(prefix + 'api/reviewer-reference/reviewer-01/pair',
                                      headers={'Host': 'external.invalid'})[0], 404)
        self.data.reviewer_reference.side_effect = ValueError('unverified')
        self.assertEqual(self.request(prefix + 'api/reviewer-reference/reviewer-01/pair')[0], 502)
        self.assertEqual(self.request('/api/reviewer-prompts')[0], 404)
        self.assertEqual(self.request(prefix + 'api/reviewer-prompts', headers={'Host': 'external.invalid'})[0], 404)
        self.data.reviewer_prompts.side_effect = ValueError('unverified')
        self.assertEqual(self.request(prefix + 'api/reviewer-prompts')[0], 502)
        self.data.reviewer_message.side_effect = KeyError('missing')
        self.assertEqual(self.request(prefix + 'api/reviewer-message/unknown/pair')[0], 404)
        self.data.image.assert_not_called()

    def test_operator_labels_and_fronts_are_separate_from_images_and_judge_text(self):
        prefix = self.server.base
        self.data.side_labels.return_value = {'pair': ['layoutgpt', 'soilie']}
        self.data.fronts.return_value = {'left': {'model': 'soilie'}, 'right': {'model': 'layoutgpt'}}
        self.data.asset_preview.return_value = b'preview'
        for path, expected in [('api/sides', self.data.side_labels.return_value),
                               ('api/fronts/pair/1', self.data.fronts.return_value)]:
            status, headers, body = self.request(prefix + path)
            self.assertEqual((status, json.loads(body)), (200, expected))
            self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertEqual(self.request(prefix + 'api/asset/pair/1/left/2')[2], b'preview')
        self.assertEqual(self.request(prefix + 'api/asset/pair/1/left/0')[0], 404)
        self.data.fronts.assert_called_once_with('pair', 1)
        self.data.asset_preview.assert_called_once_with('pair', 1, 'left', '2')
        self.data.image.assert_not_called()
        self.data.message.assert_not_called()
