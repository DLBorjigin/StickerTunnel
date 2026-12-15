import json
import hashlib
import io
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import Mock
from PIL import Image

from qq_import import ImportErrorDetail, LLBotFavorites, Original, QQFavorites, import_batch, load_originals


class QQImportTests(unittest.TestCase):
    def test_accepts_checked_wxgf_conversion_and_rejects_changed_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = root / 'w00001.gif'
            Image.new('RGB', (8, 8), 'red').save(image)
            data = image.read_bytes()
            row = {
                'id': 'w00001', 'file': image.name, 'extension': '.gif',
                'membership': 'database_favorite', 'status': 'ready', 'original_md5_verified': False,
                'origin': 'wechat_wxgf_cache', 'transformation': 'wxgf_to_gif',
                'source_wxgf_sha256': 'b' * 64, 'sha256': hashlib.sha256(data).hexdigest(),
            }
            manifest = root / 'manifest.json'
            manifest.write_text(json.dumps({'items': [row]}), encoding='utf-8')
            self.assertEqual(load_originals(manifest, ['w00001'])[0].data, data)
            image.write_bytes(data + b'changed')
            with self.assertRaisesRegex(ImportErrorDetail, 'source changed'):
                load_originals(manifest, ['w00001'])
            row.pop('source_wxgf_sha256')
            manifest.write_text(json.dumps({'items': [row]}), encoding='utf-8')
            with self.assertRaisesRegex(ImportErrorDetail, 'verified WeChat favorite'):
                load_originals(manifest, ['w00001'])

    def test_webqq_reads_back_original_hash_without_add_response_id(self):
        payload = b'fixture bytes'
        md5 = hashlib.md5(payload).hexdigest()
        original = Original('w00001', '.gif', 'sha256', md5, payload)
        service = LLBotFavorites('http://127.0.0.1:3080', 'local-test-secret')
        service.opener = Mock()
        entries = []
        writes = []

        def respond(request, timeout):
            self.assertEqual(request.get_header('X-webui-token'),
                             hashlib.sha256(b'local-test-secret').hexdigest())
            if request.selector == '/api/webqq/self':
                self.assertEqual(request.get_method(), 'GET')
                result = {'uin': '123456', 'online': True}
            elif request.selector == '/api/webqq/fav-emoji':
                self.assertEqual(request.get_method(), 'GET')
                result = {'retCode': 0, 'emojiInfoList': entries}
            else:
                self.assertEqual(request.selector, '/api/webqq/fav-emoji/add')
                self.assertEqual(request.get_method(), 'POST')
                writes.append(Path(json.loads(request.data)['filePath']).read_bytes())
                entries.append({'emojiId': f'123456_0_0_0_{md5.upper()}_0_0'})
                result = {'retCode': 0}
            return io.BytesIO(json.dumps({'success': True, 'data': result}).encode())

        service.opener.open.side_effect = respond
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(list(import_batch(service, '123456', [original], Path(folder)))[0]['status'],
                             'verified_added')
            self.assertEqual(list(import_batch(service, '123456', [original], Path(folder)))[0]['status'],
                             'already_present')
        self.assertEqual(writes, [payload])

    def test_local_http_add_is_verified_and_rerun_skips_duplicate(self):
        original = Original('w00001', '.gif', 'sha256', 'a' * 32, b'fixture bytes')
        calls = []
        favorites = []
        authorization = []
        staged_data = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                calls.append(self.path)
                authorization.append(self.headers.get('Authorization'))
                if self.path == '/get_login_info':
                    data = {'user_id': 123456}
                elif self.path == '/fetch_custom_face_detail':
                    data = favorites
                elif self.path == '/add_custom_face':
                    staged_data.append(Path(body['file']).read_bytes())
                    favorites.append({'md5': original.md5, 'emoji_id': 'fixture-id'})
                    data = {'emoji_id': 'fixture-id'}
                else:
                    self.send_error(404)
                    return
                response = json.dumps({'status': 'ok', 'retcode': 0, 'data': data}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(response)

        with HTTPServer(('127.0.0.1', 0), Handler) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                service = QQFavorites(f'http://127.0.0.1:{server.server_port}', 'test-token')
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory)
                    first = list(import_batch(service, '123456', [original], path))
                    second = list(import_batch(service, '123456', [original], path))
                    with self.assertRaises(ImportErrorDetail):
                        list(import_batch(service, '654321', [original], path))
            finally:
                server.shutdown()
                worker.join()

        self.assertEqual(first[0]['status'], 'verified_added')
        self.assertEqual(second[0]['status'], 'already_present')
        self.assertEqual(calls.count('/add_custom_face'), 1)
        self.assertEqual(staged_data, [original.data])
        self.assertEqual(set(authorization), {'Bearer test-token'})

    def test_ambiguous_write_stops_batch_without_repeating_add(self):
        service = Mock()
        service.catalog.return_value = {}
        service.call.side_effect = ImportErrorDetail('timeout')
        originals = [Original(f'w{index:05d}', '.gif', 'sha256', str(index)*32, b'fixture')
                     for index in range(1, 3)]
        with tempfile.TemporaryDirectory() as directory:
            results = list(import_batch(service, '123456', originals, Path(directory)))
        self.assertEqual([r['status'] for r in results], ['write_unverified'])
        self.assertEqual(service.call.call_count, 1)


if __name__ == '__main__':
    unittest.main()
