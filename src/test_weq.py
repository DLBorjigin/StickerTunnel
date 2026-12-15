import base64
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
import json
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlsplit
from uuid import uuid4
from zipfile import ZipFile

from qq_import import ImportErrorDetail, Original
from weq import CHUNK, WeQFavorites


def original(number, data):
    return Original(f'w{number:05}', '.gif', hashlib.sha256(data).hexdigest(),
                    hashlib.md5(data).hexdigest(), data)


class LocalWeQ:
    def __init__(self, favorites):
        self.favorites = favorites
        self.favorite_ids = {}
        self.account = '123456'
        self.scope = {'expectedAccountUin': self.account, 'expectedAccountConfigId': 'qq-source'}
        self.upload = bytearray()
        self.upload_id, self.token = str(uuid4()), str(uuid4())
        self.preview = None
        self.order = []
        self.writes = 0
        self.lose_result = False

    def call(self, action, args):
        if action == 'bootstrap.currentAccount':
            return {'uin': self.account}
        if action == 'account.getGroupAlbumAccessState':
            return {'source': self.scope, 'qqOnline': True, 'ssoReady': True}
        assert all(args[key] == value for key, value in self.scope.items())
        name = action.split('.')[-1]
        if name == 'favoriteIds':
            return [self.face(md5) for md5 in self.favorites]
        if name == 'pickedFileStart':
            assert args['name'] == 'stickertunnel.zip'
            self.upload.clear()
            return {'id': self.upload_id}
        if name == 'pickedFileChunk':
            assert args['uploadId'] == self.upload_id and args['offset'] == len(self.upload)
            self.upload.extend(base64.b64decode(args['base64']))
            return {'offset': len(self.upload)}
        if name == 'pickedFileFinish':
            return {'path': 'staged.zip', 'size': len(self.upload)}
        if name == 'pickedFileDiscard':
            self.upload.clear()
            return None
        if name == 'favoriteImportState':
            return self.preview
        if name == 'favoriteImportPreview':
            with ZipFile(BytesIO(self.upload)) as file:
                self.order = [file.read(name) for name in file.namelist()]
            self.preview = {'phase': 'ready', 'token': self.token, 'items': [
                {'key': f'item-{index}', 'position': index, 'disposition': 'ready', 'byteLength': len(data)}
                for index, data in enumerate(self.order, 1)
            ]}
            return self.preview
        if name == 'favoriteImportStart':
            assert args['token'] == self.token and args['keys'] == ['item-1']
            self.writes += 1
            md5 = hashlib.md5(self.order[0]).hexdigest()
            self.favorites.add(md5)
            self.preview.update(phase='finished', result={'items': [
                {'key': 'item-1', 'state': 'confirmed', 'emojiId': self.face(md5)}
            ]})
            if self.lose_result:
                raise ConnectionError('simulated lost response')
            return self.preview
        if name == 'favoriteImportDiscard':
            self.preview = None
            return {'discarded': True}
        raise AssertionError(action)

    def face(self, md5):
        return self.favorite_ids.get(md5, f'{self.account}_0_0_0_{md5.upper()}_0_0')


class WeQTests(unittest.TestCase):
    def test_reports_distinct_errors_for_missing_service_and_invalid_token(self):
        client = WeQFavorites('http://127.0.0.1:7690', 'example-private-token')
        cases = (
            (URLError(ConnectionRefusedError()), '连接不到 http://127.0.0.1:7690'),
            (HTTPError(client.endpoint, 401, 'Unauthorized', {}, BytesIO(b'private backend detail')), '未通过令牌验证'),
            (HTTPError(client.endpoint, 404, 'Not found', {}, BytesIO()), '没有 WeQ 登录入口'),
        )
        for error, hint in cases:
            with self.subTest(hint=hint), patch.object(client.opener, 'open', side_effect=error):
                with self.assertRaisesRegex(ImportErrorDetail, hint) as outcome:
                    client.check_account('123456')
                self.assertNotIn('private', str(outcome.exception))

    def test_catalog_rejects_missing_checksum_instead_of_ignoring_entry(self):
        client = WeQFavorites('http://127.0.0.1:7690', 'test-token')
        with patch.object(client, 'rpc', return_value=['123456_0_0_0_no-checksum_0_0']):
            with self.assertRaisesRegex(ImportErrorDetail, '有效的图片校验值'):
                client.catalog()

    def test_loopback_import_dedup_retry_and_account_binding(self):
        self.check_loopback_import(scoped=False)

    def test_weq_284_selects_correct_open_source_before_check_or_import(self):
        self.check_loopback_import(scoped=True)

    def check_loopback_import(self, *, scoped):
        existing = original(1, b'already collected')
        added = original(2, b'original bytes' * (CHUNK // 6))
        duplicate = original(3, added.data)
        app = LocalWeQ({existing.md5})
        if scoped:
            app.scope['expectedAccountConfigId'] = 'qq-source+new'
            app.favorite_ids[existing.md5] = f' {app.account}_0_2_0_{existing.md5.upper()}_1_0 '
        config_id = app.scope['expectedAccountConfigId']
        route = f'/_weq/account/{quote(config_id, safe="")}/{uuid4()}'
        selections = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def respond(self):
                url = urlsplit(self.path)
                body = self.rfile.read(int(self.headers.get('Content-Length', 0)))
                if url.path == '/_auth/login':
                    assert json.loads(body) == {'token': 'test-token'}
                    self.send_response(200)
                    self.send_header('Set-Cookie', 'weq_session=local-test; Path=/; HttpOnly')
                    self.end_headers()
                    return
                assert self.headers.get('Cookie') == 'weq_session=local-test'
                if url.path == '/_auth/logout':
                    self.send_response(200)
                    self.end_headers()
                    return
                if scoped:
                    if url.path == '/_weq/accounts':
                        rows = [f'''
                        <form method="post" action="/_weq/select-account">
                        <button type="submit" name="configId" value="{id}">
                        <span class="account-name">QQ name<small>{number}</small></span>
                        <small class="status" {online}>state</small>
                        </button></form>'''
                                for id, number, online in (
                                    (config_id, app.account, 'data-online'),
                                    ('wrong-qq', '7654321', 'data-online'),
                                    ('old-data', app.account, ''),
                                    ('static', f'{app.account} · 静态备份', 'data-online'))]
                        self.send_response(200)
                        self.end_headers()
                        self.wfile.write(''.join(rows).encode())
                        return
                    if url.path == '/_weq/select-account':
                        assert self.headers['Origin'] == f'http://127.0.0.1:{self.server.server_port}'
                        assert self.headers['Content-Type'].startswith('application/x-www-form-urlencoded')
                        selected = parse_qs(body.decode())['configId'][0]
                        assert selected == config_id
                        selections.append(selected)
                        self.send_response(303)
                        self.send_header('Location', route + '/')
                        self.end_headers()
                        return
                    if not url.path.startswith(route + '/'):
                        self.send_response(409)
                        self.end_headers()
                        self.wfile.write('账号已关闭，请重新选择账号。'.encode())
                        return
                    assert selections == [config_id]
                path = url.path.removeprefix(route) if scoped else url.path
                data = json.loads(body) if body else None
                if data is None:
                    raw = parse_qs(url.query).get('input')
                    data = json.loads(raw[0]) if raw else {'json': None}
                try:
                    result = app.call(path.removeprefix('/trpc/'), data['json'])
                except ConnectionError:
                    self.send_error(502)
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({'result': {'data': {'json': result}}}).encode())

            do_GET = respond
            do_POST = respond

        with HTTPServer(('127.0.0.1', 0), Handler) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            client = WeQFavorites(f'http://127.0.0.1:{server.server_port}', 'test-token')
            try:
                with self.assertRaises(ImportErrorDetail):
                    client.import_batch('999999', [existing])
                self.assertEqual(selections, [])
                results = client.import_batch(app.account, [existing, added, duplicate])
                self.assertEqual([row['status'] for row in results],
                                 ['already_present', 'verified_added', 'duplicate_in_batch'])
                self.assertEqual(app.order, [added.data])
                self.assertEqual(client.import_batch(app.account, [added])[0]['status'], 'already_present')
                self.assertEqual(app.writes, 1)

                app.lose_result = True
                uncertain = original(4, b'new item')
                self.assertEqual(client.import_batch(app.account, [uncertain])[0]['status'], 'write_unverified')
                self.assertEqual(client.import_batch(app.account, [uncertain])[0]['status'], 'already_present')
                self.assertEqual(app.writes, 2)
                if scoped:
                    self.assertEqual(selections, [config_id])

                app.scope['expectedAccountConfigId'] = 'different-source'
                with self.assertRaises(ImportErrorDetail):
                    client.import_batch(app.account, [original(5, b'another item')])
                self.assertEqual(app.writes, 2)
            finally:
                client.close()
                server.shutdown()
                thread.join()


if __name__ == '__main__':
    unittest.main()
