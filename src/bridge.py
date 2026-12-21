"""Local emoji transfer workbench. Never writes into client data directories."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import warnings
from PIL import Image, UnidentifiedImageError

from sticker_version import VERSION
MAX_BYTES = 30 * 1024 * 1024
MAX_FILES = 10000
EXTENSIONS = {'GIF': '.gif', 'PNG': '.png', 'JPEG': '.jpg', 'WEBP': '.webp'}

def linked(path):
    return path.is_symlink() or bool(getattr(path.stat(follow_symlinks=False), 'st_file_attributes', 0) & 0x400)

def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()

def inspect_image(path):
    size = path.stat().st_size
    if size > MAX_BYTES:
        return {'status': 'too_large', 'bytes': size}
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(path) as im:
                if im.format not in EXTENSIONS:
                    return {'status': 'unsupported_format', 'format': im.format}
                fmt, dims, count = im.format, im.size, getattr(im, 'n_frames', 1)
                if count > 1500 or dims[0] * dims[1] * count > 150_000_000:
                    return {'status': 'decode_budget_exceeded'}
                durations = []
                alpha = False
                for frame in range(count):
                    im.seek(frame)
                    im.load()
                    durations.append(im.info.get('duration', 0))
                    alpha |= 'transparency' in im.info or 'A' in im.getbands()
                return {'status': 'ready', 'format': fmt, 'extension': EXTENSIONS[fmt],
                        'width': dims[0], 'height': dims[1], 'frames': count,
                        'animated': count > 1, 'duration_ms': sum(durations),
                        'frame_durations_ms': durations, 'has_alpha': alpha, 'bytes': size}
    except (OSError, ValueError, EOFError, SyntaxError, UnidentifiedImageError,
            Image.DecompressionBombError, Image.DecompressionBombWarning):
        return {'status': 'unreadable_or_encrypted', 'bytes': size}

def walk_files(root):
    if linked(root):
        raise ValueError('Source root must not be a link or junction')
    count = 0
    def fail(error):
        raise error
    for base, dirs, files in os.walk(root, followlinks=False, onerror=fail):
        dirs[:] = sorted(d for d in dirs if not linked(Path(base) / d))
        for name in sorted(files):
            path = Path(base) / name
            if linked(path):
                continue
            count += 1
            if count > MAX_FILES:
                raise ValueError('File limit reached; inventory is incomplete')
            yield path

def scan(source, out, platform):
    if linked(Path(source)):
        raise ValueError('Source root must not be a link or junction')
    source, out = Path(source).resolve(), Path(out).resolve()
    if not source.is_dir():
        raise ValueError('Source directory does not exist')
    if source == out or source in out.parents or out in source.parents:
        raise ValueError('Output and source directories must be separate')
    if out.exists():
        raise ValueError('Use a new output directory; existing reports are never overwritten')
    rows, seen = [], {}
    for path in walk_files(source):
        before = path.stat()
        data = inspect_image(path)
        row = {'id': f'e{len(rows)+1:05d}', 'source_relative': str(path.relative_to(source)),
               'membership': 'unverified_cache_candidate', **data}
        if data['status'] == 'ready':
            row['sha256'] = digest(path)
            after = path.stat()
            if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                row['status'] = 'source_changed'
            elif row['sha256'] in seen:
                row['status'] = 'duplicate_bytes'
                row['duplicate_of'] = seen[row['sha256']]
            else:
                seen[row['sha256']] = row['id']
        rows.append(row)
    out.mkdir(parents=True)
    (out/'previews').mkdir()
    for row in rows:
        if row['status'] != 'ready':
            continue
        path = source/row['source_relative']
        if digest(path) != row['sha256']:
            row['status'] = 'source_changed'
            continue
        with Image.open(path) as im:
            im.seek(0)
            im.thumbnail((144, 144))
            im.convert('RGBA').save(out/'previews'/f"{row['id']}.png")
    manifest = {'version': VERSION, 'platform': platform, 'source_root': str(source),
                'inventory_complete': True, 'membership_verified': False,
                'notice': 'Cache candidates are not a verified current favorites list. Preview images are not transfer originals.',
                'items': rows}
    (out/'inventory.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    cards = []
    for row in rows:
        if row['status'] != 'ready':
            continue
        ident = row['id']
        cards.append(f'<article><img src="previews/{ident}.png"><b>{ident}</b><p>{row["format"]} · {row["frames"]} 帧 · {row["width"]}×{row["height"]}</p><p>当前收藏归属待核实</p></article>')
    (out/'gallery.html').write_text('<!doctype html><meta charset="utf-8"><title>表情候选预览</title><style>body{font:16px system-ui;background:#f4f6f8;padding:30px}main{display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:12px}article{background:white;padding:16px;border-radius:12px}img{width:144px;height:144px;object-fit:contain;display:block}p{font-size:13px}</style><h1>表情候选预览</h1><p>这是缓存候选，不等于当前收藏。预览仅展示第一帧，迁移时使用校验后的原文件。</p><main>'+''.join(cards)+'</main>', encoding='utf-8')
    return manifest

def load_wechat_hashes(path):
    catalog = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(catalog, dict) or catalog.get('schema') != 'stickertunnel.wechat-favorite-hashes.v1':
        raise ValueError('Expected a WeChat favorites hash catalog')
    hashes = catalog.get('md5')
    total = catalog.get('favorites_count')
    unidentified = catalog.get('unidentified_count')
    if (type(total) is not int or total < 0 or type(unidentified) is not int or unidentified != 0
            or not isinstance(hashes, list) or len(hashes) != total
            or any(not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{32}', value) for value in hashes)):
        raise ValueError('WeChat favorites catalog is incomplete or malformed')
    return set(hashes)


def prepare(inventory, ids, destination, out, confirmed_ids, target_catalog=None):
    manifest = json.loads(Path(inventory).read_text(encoding='utf-8'))
    source = Path(manifest['source_root']).resolve()
    out = Path(out).resolve()
    if source == out or source in out.parents or out in source.parents or out.exists():
        raise ValueError('Use a new output directory outside the source tree')
    if not ids or len(ids) > 10 or len(set(ids)) != len(ids):
        raise ValueError('Prototype batches require 1–10 unique IDs')
    if not set(ids) <= set(confirmed_ids):
        raise ValueError('Confirm each selected item against the source favorites panel first')
    if target_catalog is not None and destination != 'wechat':
        raise ValueError('This catalog is for WeChat destinations')
    target_hashes = load_wechat_hashes(target_catalog) if target_catalog is not None else set()
    indexed = {r['id']:r for r in manifest['items']}
    selected = []
    batch_hashes = set()
    for ident in ids:
        row = indexed[ident]
        if row['status'] != 'ready':
            raise ValueError(f'{ident}: source is not ready')
        original = source/row['source_relative']
        path = original.resolve()
        if source not in path.parents or any(linked(p) for p in [original, *original.parents] if p != source and source in p.parents):
            raise ValueError('Source path escapes root or traverses a link')
        with path.open('rb') as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES or hashlib.sha256(data).hexdigest() != row['sha256']:
            raise ValueError(f'{ident}: source changed or exceeds the size limit')
        content = hashlib.md5(data).hexdigest()
        status = 'not_attempted'
        if content in target_hashes:
            status = 'already_present'
        elif row['sha256'] in batch_hashes:
            status = 'duplicate_in_batch'
        elif row['format'] == 'WEBP' or (row['format'] == 'PNG' and row['animated']):
            raise ValueError(f'{ident}: target acceptance for this format needs separate validation')
        batch_hashes.add(row['sha256'])
        selected.append((row, path, status))
    out.mkdir(parents=True)
    result = []
    for row, path, status in selected:
        name = row['id'] + row['extension']
        if status == 'not_attempted':
            target = out/name
            shutil.copyfile(path, target)
            if digest(target) != row['sha256']:
                raise ValueError('Copy verification failed; batch must not be imported')
        result.append({'id': row['id'], 'file': name if status == 'not_attempted' else None,
                       'sha256': row['sha256'],
                       'frames': row['frames'], 'membership': 'confirmed_in_source_panel',
                       'import_status': status})
    (out/'transfer.json').write_text(json.dumps({'destination': destination, 'target_catalog_checked': target_catalog is not None,
                                                'items': result},ensure_ascii=False,indent=2),encoding='utf-8')
    return result

def main():
    parser=argparse.ArgumentParser(description='Local emoji bridge prototype; no automatic sends or client database writes')
    sub=parser.add_subparsers(dest='command',required=True)
    s=sub.add_parser('scan'); s.add_argument('--source',required=True); s.add_argument('--out',required=True); s.add_argument('--platform',choices=['qq','wechat'],required=True)
    p=sub.add_parser('prepare'); p.add_argument('--inventory',required=True); p.add_argument('--ids',nargs='+',required=True); p.add_argument('--confirmed-ids',nargs='+',required=True); p.add_argument('--destination',choices=['qq','wechat'],required=True); p.add_argument('--out',required=True)
    p.add_argument('--target-catalog', help='WeChat favorites.json from wechat_reader.py --catalog-only')
    args=vars(parser.parse_args()); command=args.pop('command')
    if command=='scan':
        data=scan(**args)
        from collections import Counter
        print(json.dumps(dict(Counter(r['status'] for r in data['items'])),ensure_ascii=False))
    else:
        print(json.dumps(prepare(**args),ensure_ascii=False,indent=2))
if __name__=='__main__':
    main()
