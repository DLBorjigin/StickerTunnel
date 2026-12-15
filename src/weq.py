"""Adapter for the authenticated WeQ browser service on this PC."""
from base64 import b64encode
from contextlib import contextmanager, suppress
from html.parser import HTMLParser
from http.client import HTTPException
from http.cookiejar import CookieJar
import io
import json
import re
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlencode
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener
from uuid import UUID
from zipfile import ZipFile

from qq_import import ImportErrorDetail, MAX_RESPONSE, NoRedirect, QQFavorites


CHUNK = 1024 * 1024
MAX_IMAGE_BYTES = 20 * CHUNK
FAVORITES = 'account.qqActions.'
FAVORITE_MD5 = re.compile(r'[0-9a-fA-F]{32}')
ACCOUNT_SELECT = '/_weq/select-account'
ACCOUNT_ROUTE = re.compile(r'/_weq/account/([^/?#\\]+)/([0-9a-fA-F-]{36})/')


class WeQError(ImportErrorDetail):
    """A diagnostic safe to show without including credentials or response bodies."""


class PreviewRejected(ImportErrorDetail):
    """The preview rejected an original before favoriteImportStart."""


class AccountSelectionRequired(WeQError):
    pass


class AccountChoices(HTMLParser):
    """Read account numbers and IDs from WeQ's own account-selection forms."""

    def __init__(self, expected):
        super().__init__()
        self.expected = expected
        self.open_sources = set()
        self.in_form = False
        self.config_id = ''
        self.read_number = False
        self.number = ''
        self.open_in_weq = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form':
            self.in_form = attrs.get('method', '').lower() == 'post' and attrs.get('action') == ACCOUNT_SELECT
        elif self.in_form and tag == 'button' and attrs.get('name') == 'configId':
            self.config_id = attrs.get('value') or ''
            self.number = ''
            self.open_in_weq = False
        elif self.config_id and tag == 'small':
            self.read_number = attrs.get('class') != 'status'
            if not self.read_number:
                self.open_in_weq = 'data-online' in attrs

    def handle_data(self, text):
        if self.read_number:
            self.number += text

    def handle_endtag(self, tag):
        if tag == 'small':
            self.read_number = False
        elif tag == 'button':
            if self.config_id and self.number.strip() == self.expected and self.open_in_weq:
                self.open_sources.add(self.config_id)
            self.config_id = ''
        elif tag == 'form':
            self.in_form = False


def parse_uuid(value):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise ImportErrorDetail('WeQ did not return a valid task or upload ID.') from None


def parse_favorite_id(value):
    """Read the content checksum from the same field as WeQ."""
    identifier = value.strip()
    fields = identifier.split('_', 5)
    if len(fields) < 5 or not FAVORITE_MD5.fullmatch(fields[4]):
        raise ValueError('QQ favorite identifier has no valid content checksum.')
    return identifier, fields[4].lower()


class WeQFavorites(QQFavorites):
    def __init__(self, endpoint, token):
        if not token:
            raise ImportErrorDetail('Enter the local WeQ access token.')
        super().__init__(endpoint, token)
        self.cookies = CookieJar()
        self.opener = build_opener(ProxyHandler({}), NoRedirect(), HTTPCookieProcessor(self.cookies))
        self.binding = None
        self.account_route = ''
        self.account_config_id = None

    def request(self, path, payload=None, *, form=False):
        if form:
            data = urlencode(payload).encode('ascii')
            headers = {'Content-Type': 'application/x-www-form-urlencoded', 'Origin': self.endpoint}
        else:
            data = None if payload is None else json.dumps(payload).encode('utf-8')
            headers = {'Content-Type': 'application/json'}
        request = Request(self.endpoint + path, data=data, headers=headers)
        try:
            with self.opener.open(request, timeout=20) as response:
                raw = response.read(MAX_RESPONSE + 1)
        except HTTPError as error:
            with error:
                status = error.code
                if status == 303 and form and path == ACCOUNT_SELECT:
                    return error.headers.get('Location', '')
                if status == 409:
                    if path == '/trpc/bootstrap.currentAccount' and (
                            error.headers.get('X-WeQ-Account-Selection') == 'required'
                            or error.read(256).strip() == '账号已关闭，请重新选择账号。'.encode('utf-8')):
                        raise AccountSelectionRequired('WeQ 要求先为本机连接选择账号。') from None
                    raise WeQError('WeQ 未能打开或继续使用这个账号。请在 WeQ 确认目标账号已打开，再检查。') from None
                if status == 403 and form:
                    raise WeQError('WeQ 拒绝了本机账号选择。请核对 WeQ 地址并重新检查。') from None
            if status in (401, 403):
                raise WeQError('WeQ 未通过令牌验证。请从 WeQ 的「浏览器访问」重新复制当前令牌。') from None
            if status in (404, 405) and path == '/_auth/login':
                raise WeQError(f'{self.endpoint} 没有 WeQ 登录入口。请填写 WeQ「浏览器访问」显示的端口。') from None
            if status in (429, 503):
                raise WeQError('WeQ 服务暂时忙，请稍等后再检查。') from None
            if status == 404:
                raise WeQError('当前 WeQ 版本没有提供此接口。请确认你用的是 StickerTunnel 支持的 WeQ 版本。') from None
            stage = '读取 QQ 收藏' if '/trpc/' + FAVORITES + 'favoriteIds?' in path else '连接或操作'
            raise WeQError(f'WeQ {stage}失败（HTTP {status}）。请在 WeQ 确认当前 QQ 仍在线。') from None
        except OSError as error:
            reason = error.reason if isinstance(error, URLError) else error
            if isinstance(reason, TimeoutError):
                raise WeQError('等待 WeQ 响应超时。请确认 WeQ 仍在运行，再点「检查重复」。') from None
            raise WeQError(f'连接不到 {self.endpoint}。请在 WeQ 开启「浏览器访问」，使用该页显示的端口。') from None
        except HTTPException:
            raise WeQError(f'{self.endpoint} 返回了无法识别的 HTTP 响应。请核对 WeQ 端口。') from None
        if len(raw) > MAX_RESPONSE:
            raise WeQError('WeQ 返回的数据过大，无法完成检查。')
        return raw

    def rpc(self, action, params=None, *, write=False):
        path = self.account_route + '/trpc/' + action
        payload = {'json': params}
        if write:
            raw = self.request(path, payload)
        elif params is None:
            raw = self.request(path)
        else:
            raw = self.request(path + '?' + urlencode({'input': json.dumps(payload)}))
        try:
            return json.loads(raw)['result']['data']['json']
        except (ValueError, KeyError, TypeError):
            raise WeQError('WeQ 返回的结果无法识别。请核对本机端口和 WeQ 版本。') from None

    def select_open_account(self, expected):
        page = self.request('/_weq/accounts')
        choices = AccountChoices(expected)
        choices.feed(page.decode('utf-8', errors='replace'))
        if not choices.open_sources:
            raise WeQError('请在 WeQ 桌面端打开目标 QQ 的本机账号，再点「检查重复」。')
        if len(choices.open_sources) != 1:
            raise WeQError('WeQ 打开了该 QQ 号的多个数据来源。请只保留正在使用的账号窗口，再检查。')
        config_id, = choices.open_sources
        location = self.request(ACCOUNT_SELECT, {'configId': config_id}, form=True)
        match = ACCOUNT_ROUTE.fullmatch(location) if isinstance(location, str) else None
        if not match or unquote(match[1]) != config_id:
            raise WeQError('WeQ 未返回可用的账号连接。请在 WeQ 打开目标账号后再试。')
        parse_uuid(match[2])
        self.account_route = location.rstrip('/')
        self.account_config_id = config_id

    def check_account(self, expected):
        if not any(cookie.name == 'weq_session' for cookie in self.cookies):
            self.request('/_auth/login', {'token': self.token})
            if not any(cookie.name == 'weq_session' for cookie in self.cookies):
                raise WeQError('该端口未建立 WeQ 会话。请核对 WeQ「浏览器访问」实际显示的本机端口。')
        try:
            current = self.rpc('bootstrap.currentAccount')
        except AccountSelectionRequired:
            self.select_open_account(expected)
            current = self.rpc('bootstrap.currentAccount')
        account = current.get('uin') if isinstance(current, dict) else None
        if not account:
            raise WeQError('WeQ 中还没有打开 QQ 账号。请在 WeQ 打开目标账号后再检查。')
        if str(account) != expected:
            raise WeQError('WeQ 当前打开的 QQ 号与 StickerTunnel 里填写的号码不一致。')
        state = self.rpc('account.getGroupAlbumAccessState')
        scope = state.get('source') if isinstance(state, dict) else None
        if not isinstance(scope, dict) or str(scope.get('expectedAccountUin')) != expected:
            raise WeQError('WeQ 暂未返回目标账号的数据来源。请在 WeQ 打开目标 QQ 账号后再检查。')
        config_id = scope.get('expectedAccountConfigId')
        if not isinstance(config_id, str) or not config_id:
            raise WeQError('WeQ 的账号数据来源尚未就绪。请打开目标 QQ 账号后再检查。')
        if self.account_config_id is not None and config_id != self.account_config_id:
            raise WeQError('WeQ 返回的数据来源与选中的账号不一致。请重新检查。')
        if not state.get('qqOnline'):
            raise WeQError('目标 QQ 账号当前离线。请登录电脑版 QQ 后再检查。')
        if not state.get('ssoReady'):
            raise WeQError('WeQ 的 QQ 在线能力尚未就绪。请检查 WeQ「设置 → QQ → 能力档位」并等待连接完成。')
        binding = {'expectedAccountUin': expected, 'expectedAccountConfigId': config_id}
        if self.binding is not None and binding != self.binding:
            raise WeQError('WeQ 的账号数据来源发生了变化。请核对目标 QQ 后重新检查。')
        self.binding = binding

    def close(self):
        if any(cookie.name == 'weq_session' for cookie in self.cookies):
            with suppress(ImportErrorDetail):
                self.request('/_auth/logout', {})
            self.cookies.clear()

    def catalog(self):
        entries = self.rpc(FAVORITES + 'favoriteIds', self.binding)
        if not isinstance(entries, list) or any(not isinstance(item, str) for item in entries):
            raise WeQError('WeQ 没有返回可核对的 QQ 收藏列表。请确认目标账号的收藏能在 WeQ 中打开。')
        catalog = {}
        for value in entries:
            try:
                identifier, checksum = parse_favorite_id(value)
            except ValueError:
                raise WeQError('QQ 收藏列表里有一条表情缺少有效的图片校验值，无法安全检查重复。') from None
            catalog.setdefault(checksum, set()).add(identifier)
        return catalog

    @contextmanager
    def stage_archive(self, archive):
        start = self.rpc('account.pickedFileStart', {**self.binding, 'name': 'stickertunnel.zip',
                          'size': len(archive)}, write=True)
        upload = parse_uuid(start.get('id') if isinstance(start, dict) else None)
        params = {**self.binding, 'uploadId': upload}
        try:
            for offset in range(0, len(archive), CHUNK):
                chunk = archive[offset:offset + CHUNK]
                result = self.rpc('account.pickedFileChunk', {**params, 'offset': offset,
                                  'base64': b64encode(chunk).decode('ascii')}, write=True)
                if not isinstance(result, dict) or result.get('offset') != offset + len(chunk):
                    raise ImportErrorDetail('WeQ did not receive the complete ZIP.')
            result = self.rpc('account.pickedFileFinish', params, write=True)
            path = result.get('path') if isinstance(result, dict) else None
            if not isinstance(path, str) or not path or result.get('size') != len(archive):
                raise ImportErrorDetail('WeQ did not finish staging the ZIP.')
            yield path
        finally:
            with suppress(ImportErrorDetail):
                self.rpc('account.pickedFileDiscard', params, write=True)

    def import_batch(self, expected, originals, *, timeout=240):
        self.check_account(expected)
        catalog = self.catalog()
        known = {}
        results = {}
        pending = []
        for item in originals:
            if item.md5 in known and known[item.md5] != item.sha256:
                raise ImportErrorDetail('Different files share a favorite identifier.')
            if item.md5 in catalog:
                results[item.id] = 'already_present'
            elif item.md5 in known:
                results[item.id] = 'duplicate_in_batch'
            elif len(item.data) > MAX_IMAGE_BYTES:
                results[item.id] = 'unsupported_size'
            else:
                pending.append(item)
            known[item.md5] = item.sha256
        if pending:
            self.submit(pending, results, timeout)
        return [{'id': item.id, 'sha256': item.sha256, 'status': results[item.id]} for item in originals]

    def submit(self, pending, results, timeout):
        state = self.rpc(FAVORITES + 'favoriteImportState', self.binding)
        if state is not None and (not isinstance(state, dict) or state.get('phase') in {'ready', 'running'}):
            raise WeQError('WeQ 正在处理另一批表情或打开了导入预览。请结束该批操作后再试。')
        with io.BytesIO() as data:
            with ZipFile(data, 'w') as archive:
                for item in pending:
                    archive.writestr(item.id + item.suffix, item.data)
            with self.stage_archive(data.getvalue()) as path:
                preview = self.rpc(FAVORITES + 'favoriteImportPreview', {**self.binding, 'path': path}, write=True)
        if not isinstance(preview, dict) or preview.get('phase') != 'ready':
            raise ImportErrorDetail('WeQ did not prepare the import preview.')
        binding = {**self.binding, 'token': parse_uuid(preview.get('token'))}
        selected = {}
        may_be_running = False
        try:
            rows = preview.get('items')
            if not isinstance(rows, list) or len(rows) != len(pending):
                raise ImportErrorDetail('WeQ preview did not match the ZIP entries.')
            for index, item in enumerate(pending, 1):
                row = rows[index - 1]
                key = f'item-{index}'
                if not isinstance(row, dict) or row.get('key') != key or row.get('position') != index:
                    raise ImportErrorDetail('WeQ preview did not match the ZIP order.')
                disposition = row.get('disposition')
                if disposition == 'ready' and row.get('byteLength') == len(item.data):
                    selected[key] = item
                elif disposition == 'exists':
                    results[item.id] = 'already_present'
                else:
                    raise PreviewRejected('WeQ rejected an original during preview.')
            if not selected:
                return
            may_be_running = True
            try:
                self.rpc(FAVORITES + 'favoriteImportStart', {**binding, 'keys': list(selected)}, write=True)
                job = self.wait_for_import(binding['token'], timeout)
                may_be_running = False
            except ImportErrorDetail:
                for item in selected.values():
                    results[item.id] = 'write_unverified'
                return
            try:
                final = self.catalog()
            except (ImportErrorDetail, OSError):
                # A failed read cannot erase an explicit rejection from the job.
                # Acceptance without matching catalog evidence stays unverified.
                final = {}
            receipts = job.get('result')
            rows = receipts.get('items') if isinstance(receipts, dict) else None
            by_key = {row.get('key'): row for row in rows if isinstance(row, dict)
                      and isinstance(row.get('key'), str)} if isinstance(rows, list) else {}
            for key, item in selected.items():
                row = by_key.get(key, {})
                status = 'write_unverified'
                if row.get('state') == 'exists' and item.md5 in final:
                    status = 'already_present'
                elif (row.get('state') in ('confirmed', 'metadata-failed', 'accepted')
                      and row.get('emojiId') in final.get(item.md5, ())):
                    status = 'verified_added'
                elif row.get('state') in ('not-run', 'failed'):
                    status = 'not_imported'
                results[item.id] = status
        finally:
            if not may_be_running:
                with suppress(ImportErrorDetail):
                    self.rpc(FAVORITES + 'favoriteImportDiscard', binding, write=True)

    def wait_for_import(self, token, timeout):
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            state = self.rpc(FAVORITES + 'favoriteImportState', self.binding)
            if not isinstance(state, dict) or state.get('token') != token:
                break
            if state.get('phase') == 'finished':
                return state
            if state.get('phase') != 'running':
                break
            sleep(1)
        raise ImportErrorDetail('WeQ import could not be confirmed. Check favorites before trying again.')
