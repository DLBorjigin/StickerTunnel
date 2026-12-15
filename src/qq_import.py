"""Import verified WeChat originals through a configured local QQ service."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import ipaddress
import io
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from PIL import Image

from bridge import MAX_BYTES, linked

MAX_BATCH = 10
CATALOG_LIMIT = 1000
MAX_RESPONSE = 8 * 1024 * 1024
FORMATS = {'.png': 'PNG', '.jpg': 'JPEG', '.gif': 'GIF'}


class ImportErrorDetail(ValueError):
    """A diagnostic that can be printed without credentials or raw responses."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class QQFavorites:
    verify_by_content = False

    def __init__(self, endpoint, token):
        url = urlsplit(endpoint)
        try:
            loopback = ipaddress.ip_address(url.hostname or '').is_loopback
            port = url.port
        except ValueError:
            loopback, port = False, None
        if (url.scheme != 'http' or not loopback or not port or url.path not in ('', '/')
                or url.query or url.fragment or url.username is not None or url.password is not None):
            raise ImportErrorDetail('Use an explicit local HTTP address with a port.')
        if not token or any(not 33 <= ord(char) <= 126 for char in token):
            raise ImportErrorDetail('Set the local OneBot token in EMOJI_BRIDGE_QQ_TOKEN.')
        self.endpoint = endpoint.rstrip('/')
        self.token = token
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def call(self, action, params=None):
        request = Request(
            f'{self.endpoint}/{action}', method='POST',
            data=json.dumps(params or {}).encode('utf-8'),
            headers={'Content-Type': 'application/json', 'Authorization': f'Bearer {self.token}'},
        )
        try:
            with self.opener.open(request, timeout=15) as response:
                raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise ImportErrorDetail('The local service response exceeded the size limit.')
            envelope = json.loads(raw)
        except (OSError, URLError, UnicodeError, json.JSONDecodeError):
            raise ImportErrorDetail(f'{action}: local service unavailable or response unreadable.') from None
        if not isinstance(envelope, dict) or envelope.get('status') != 'ok' or envelope.get('retcode') != 0:
            raise ImportErrorDetail(f'{action}: local service did not confirm success.')
        return envelope.get('data')

    def check_account(self, expected):
        profile = self.call('get_login_info')
        if not isinstance(profile, dict) or str(profile.get('user_id')) != expected:
            raise ImportErrorDetail('The local service is logged in to a different or unknown QQ account.')

    def catalog(self):
        data = self.call('fetch_custom_face_detail', {'count': CATALOG_LIMIT})
        if not isinstance(data, list) or len(data) >= CATALOG_LIMIT:
            raise ImportErrorDetail('The local service did not return a favorites list.')
        catalog = {}
        for entry in data:
            if not isinstance(entry, dict):
                raise ImportErrorDetail('Favorites list contains an unknown entry format.')
            content_md5 = entry.get('md5')
            emoji_id = entry.get('emoji_id')
            if (not isinstance(content_md5, str) or not re.fullmatch(r'[0-9a-fA-F]{32}', content_md5)
                    or not isinstance(emoji_id, str) or not emoji_id):
                raise ImportErrorDetail('The local service did not provide verifiable favorite IDs and hashes.')
            catalog.setdefault(content_md5.lower(), set()).add(emoji_id)
        return catalog


class LLBotFavorites(QQFavorites):
    """Adapter for the WebQQ plugin's authenticated, local WebUI endpoints."""

    verify_by_content = True

    def __init__(self, endpoint, password):
        if not password:
            raise ImportErrorDetail('Enter the local LuckyLilliaBot WebUI password.')
        super().__init__(endpoint, hashlib.sha256(password.encode('utf-8')).hexdigest())

    def _webqq(self, route, params=None):
        payload = None if params is None else json.dumps(params).encode('utf-8')
        request = Request(f'{self.endpoint}/api/webqq/{route}', data=payload, headers={
            'Content-Type': 'application/json', 'X-Webui-Token': self.token,
        })
        try:
            with self.opener.open(request, timeout=15) as response:
                raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise ImportErrorDetail('The local service response exceeded the size limit.')
            envelope = json.loads(raw)
        except HTTPError as error:
            code = error.code
            error.close()
            if code in (401, 403):
                raise ImportErrorDetail('LuckyLilliaBot rejected the WebUI password.') from None
            if code == 404:
                raise ImportErrorDetail('WebQQ plugin unavailable at the supplied local port.') from None
            raise ImportErrorDetail('LuckyLilliaBot did not complete the request.') from None
        except (OSError, URLError, UnicodeError, json.JSONDecodeError):
            raise ImportErrorDetail('LuckyLilliaBot local WebUI unavailable or response unreadable.') from None
        if not isinstance(envelope, dict) or envelope.get('success') is not True:
            raise ImportErrorDetail('LuckyLilliaBot did not confirm success.')
        result = envelope.get('data')
        if isinstance(result, dict) and result.get('retCode', 0) != 0:
            raise ImportErrorDetail('QQ rejected the WebQQ request.')
        return result

    def call(self, action, params=None):
        if action == 'get_login_info':
            data = self._webqq('self')
            if not isinstance(data, dict) or data.get('online') is not True:
                raise ImportErrorDetail('Target account is not logged in to LuckyLilliaBot.')
            return {'user_id': data.get('uin')}
        if action == 'fetch_custom_face_detail':
            data = self._webqq('fav-emoji')
            entries = data.get('emojiInfoList') if isinstance(data, dict) else None
            if not isinstance(entries, list):
                raise ImportErrorDetail('WebQQ did not return a favorites list.')
            normalized = []
            for entry in entries:
                emoji_id = entry.get('emojiId') if isinstance(entry, dict) else None
                match = re.fullmatch(r'[0-9]+_0_0_0_([0-9a-fA-F]{32})_0_0', emoji_id or '') if isinstance(emoji_id, str) else None
                if not match:
                    raise ImportErrorDetail('WebQQ favorites contain an unrecognized entry ID.')
                normalized.append({'emoji_id': emoji_id, 'md5': match.group(1)})
            return normalized
        if action == 'add_custom_face':
            return self._webqq('fav-emoji/add', {'filePath': params['file']})
        raise ImportErrorDetail('Unsupported WebQQ action.')


@dataclass(frozen=True)
class Original:
    id: str
    suffix: str
    sha256: str
    md5: str
    data: bytes


def load_originals(manifest_path, identifiers, *, allow_extended=False):
    if (not 1 <= len(identifiers) <= MAX_BATCH or len(set(identifiers)) != len(identifiers)
            or any(not re.fullmatch(r'w[0-9]{5}', item) for item in identifiers)):
        raise ImportErrorDetail('Select 1–10 distinct WeChat IDs from the sample manifest.')
    manifest_path = Path(manifest_path).resolve(strict=True)
    with manifest_path.open('rb') as stream:
        raw = stream.read(MAX_RESPONSE + 1)
    if len(raw) > MAX_RESPONSE:
        raise ImportErrorDetail('Manifest is too large.')
    manifest = json.loads(raw)
    if not isinstance(manifest, dict) or not isinstance(manifest.get('items'), list):
        raise ImportErrorDetail('Expected a WeChat sample manifest.')
    indexed = {}
    for row in manifest['items']:
        if isinstance(row, dict) and isinstance(row.get('id'), str) and row['id'] in identifiers:
            if row['id'] in indexed:
                raise ImportErrorDetail('The manifest repeats a selected ID.')
            indexed[row['id']] = row
    formats = {**FORMATS, '.webp': 'WEBP'} if allow_extended else FORMATS
    originals = []
    for item_id in identifiers:
        item = indexed.get(item_id, {})
        extension = item.get('extension')
        source_hash = item.get('source_wxgf_sha256')
        converted = (item.get('origin') == 'wechat_wxgf_cache'
                     and item.get('transformation') == 'wxgf_to_gif'
                     and extension == '.gif'
                     and isinstance(source_hash, str)
                     and re.fullmatch(r'[0-9a-f]{64}', source_hash))
        if (item.get('status') != 'ready' or item.get('membership') != 'database_favorite'
                or (item.get('original_md5_verified') is not True and not converted)):
            raise ImportErrorDetail(f'{item_id}: requires a verified WeChat favorite export.')
        if not isinstance(extension, str) or extension not in formats or item.get('file') != item_id + extension:
            raise ImportErrorDetail(f'{item_id}: expected an original file with a supported extension.')
        source = manifest_path.parent / (item_id + extension)
        if linked(source):
            raise ImportErrorDetail(f'{item_id}: source file is a link.')
        with source.open('rb') as stream:
            contents = stream.read(MAX_BYTES + 1)
        sha256 = hashlib.sha256(contents).hexdigest()
        if len(contents) > MAX_BYTES or sha256 != item.get('sha256'):
            raise ImportErrorDetail(f'{item_id}: source changed or exceeds the size limit.')
        with Image.open(io.BytesIO(contents)) as image:
            if image.format != formats[extension] or (not allow_extended and extension == '.png' and image.is_animated):
                raise ImportErrorDetail(f'{item_id}: file format is not supported by this prototype.')
        originals.append(Original(item_id, extension, sha256, hashlib.md5(contents).hexdigest(), contents))
    return originals


def import_batch(service, expected_account, originals, stage):
    service.check_account(expected_account)
    catalog = service.catalog()
    for original in originals:
        result = {'id': original.id, 'sha256': original.sha256}
        if original.md5 in catalog:
            yield dict(result, status='already_present')
            continue
        prepared = stage / (original.id + original.suffix)
        prepared.write_bytes(original.data)
        service.check_account(expected_account)
        try:
            data = service.call('add_custom_face', {'file': str(prepared.resolve())})
            emoji_id = data.get('emoji_id') if isinstance(data, dict) else None
            service.check_account(expected_account)
            catalog = service.catalog()
            matches = catalog.get(original.md5, ())
            verified = (isinstance(emoji_id, str) and emoji_id in matches
                        or service.verify_by_content is True and bool(matches))
        except ImportErrorDetail:
            verified = False
        yield dict(result, status='verified_added' if verified else 'write_unverified')
        if not verified:
            # A timed-out write may already have changed the target account.
            break


def ready_ids(manifest_path):
    with Path(manifest_path).open('rb') as stream:
        raw = stream.read(MAX_RESPONSE + 1)
    if len(raw) > MAX_RESPONSE:
        raise ImportErrorDetail('Manifest is too large.')
    manifest = json.loads(raw)
    if not isinstance(manifest, dict) or not isinstance(manifest.get('items'), list):
        raise ImportErrorDetail('Expected a WeChat favorites manifest.')
    ids = [row.get('id') for row in manifest['items'] if isinstance(row, dict)
           and row.get('status') == 'ready']
    if (not ids or any(not isinstance(item, str) or not re.fullmatch(r'w[0-9]{5}', item) for item in ids)
            or len(set(ids)) != len(ids)):
        raise ImportErrorDetail('The manifest has no usable IDs or repeats a ready ID.')
    return ids


def main():
    parser = argparse.ArgumentParser(description='Prepare or import verified WeChat favorites into QQ.')
    parser.add_argument('--manifest', required=True)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument('--ids', nargs='+')
    selection.add_argument('--all-ready', action='store_true', help='Select every ready original in the export.')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--check', action='store_true', help='Only query the configured account and favorites.')
    mode.add_argument('--apply', action='store_true', help='Add the selected originals to the specified account.')
    parser.add_argument('--endpoint', help='Local QQ service address.')
    parser.add_argument('--backend', choices=('onebot', 'weq'), default='onebot')
    parser.add_argument('--account', help='The expected QQ number for --check or --apply.')
    args = parser.parse_args()
    service = None
    try:
        ids = ready_ids(args.manifest) if args.all_ready else args.ids
        if not args.all_ready and len(ids) > MAX_BATCH:
            raise ImportErrorDetail('Select at most 10 IDs, or use --all-ready.')
        if args.check or args.apply:
            if not args.account or not re.fullmatch(r'[0-9]+', args.account):
                raise ImportErrorDetail('Specify the expected QQ number with --account.')
            if args.backend == 'weq':
                from weq import WeQFavorites
                service = WeQFavorites(args.endpoint or 'http://127.0.0.1:7690', os.environ.get('STICKERTUNNEL_WEQ_TOKEN'))
            else:
                service = QQFavorites(args.endpoint or 'http://127.0.0.1:3000', os.environ.get('EMOJI_BRIDGE_QQ_TOKEN'))
        if args.check:
            service.check_account(args.account)
            catalog = service.catalog()
        exit_code = 0
        for start in range(0, len(ids), MAX_BATCH):
            originals = load_originals(args.manifest, ids[start:start + MAX_BATCH], allow_extended=args.backend == 'weq')
            if args.check:
                print(json.dumps({'mode': 'account_check', 'items': [
                    {'id': item.id, 'already_present': item.md5 in catalog} for item in originals
                ]}))
            elif not args.apply:
                print(json.dumps({'mode': 'offline_plan', 'target': 'qq', 'items': [
                    {'id': item.id, 'bytes': len(item.data), 'sha256': item.sha256} for item in originals
                ]}))
            else:
                if args.backend == 'weq':
                    results = service.import_batch(args.account, originals)
                else:
                    with tempfile.TemporaryDirectory(prefix='emoji-qq-') as stage:
                        results = list(import_batch(service, args.account, originals, Path(stage)))
                for result in results:
                    print(json.dumps(result), flush=True)
                if any(row['status'] == 'write_unverified' for row in results):
                    return 2
                if any(row['status'] in {'not_imported', 'unsupported_size'} for row in results):
                    exit_code = 2
        return exit_code
    except ImportErrorDetail as exc:
        parser.exit(1, f'{exc}\n')
    except (OSError, ValueError, SyntaxError):
        parser.exit(1, 'Could not read the local manifest or selected originals.\n')
    finally:
        if args.backend == 'weq' and service is not None:
            service.close()


if __name__ == '__main__':
    raise SystemExit(main())
