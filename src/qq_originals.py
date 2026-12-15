"""Read missing QQ originals by verified favorite checksum, without WeQ cookies."""
import http.client
import os
import re
import tempfile
import time
import urllib.error
import urllib.request

from PIL import Image
from bridge import linked
from qq_import import NoRedirect
from tunnel_core import md5, load, save
from visual_match import fingerprint

# The local original and WeQ are always checked before this negative cache.
RETRY_AFTER = 6 * 3600


class QQOriginals:
    def __init__(self):
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        self.failures = 0
        self.path = None
        self.retry_at = {}
        self.dirty = False

    def use_folder(self, folder):
        path = folder / "qq-preview-retry.json"
        if self.path == path:
            return
        self.flush()
        self.path, self.dirty, self.retry_at = path, False, {}
        try:
            if path.is_file() and not linked(path) and path.stat().st_size < 512 * 1024:
                data = load(path)
                now = time.time()
                if isinstance(data, dict):
                    self.retry_at = {k: t for k, t in data.items()
                                     if re.fullmatch("[0-9a-f]{32}", k) and
                                     type(t) in (float, int) and now < t <= now + RETRY_AFTER}
        except (OSError, ValueError, RecursionError):
            pass

    def flush(self):
        if self.dirty:
            try:
                if not linked(self.path.parent) and not self.path.is_symlink():
                    save(self.path, self.retry_at)
                    self.dirty = False
            except OSError:
                pass

    def fetch(self, folder, key, limit):
        if not folder or not re.fullmatch("[0-9a-f]{32}", key) or self.failures >= 3:
            return None
        self.use_folder(folder)
        if self.retry_at.get(key, 0) > time.time():
            return None
        url = f"https://gchat.qpic.cn/gchatpic_new/0/0-0-{key.upper()}/0"
        try:
            with self.opener.open(url, timeout=5) as response:
                if response.status != 200 or response.geturl() != url:
                    return None
                raw = response.read(limit + 1)
            self.failures = 0
        except urllib.error.HTTPError as exc:
            exc.close()
            if exc.code in (404, 410):
                self.failures = 0
                self.retry_at[key] = time.time() + RETRY_AFTER
                self.dirty = True
            else:
                self.failures += 1
            return None
        except (OSError, http.client.HTTPException, ValueError):
            self.failures += 1
            return None
        if not 0 < len(raw) <= limit or md5(raw) != key:
            return None
        try:
            if not fingerprint(raw):
                return None
        except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError):
            return None
        self.cache(folder, key, raw)
        return raw

    @staticmethod
    def cache(folder, key, raw):
        # Share the pair's verified originals. Never overwrite an existing
        # alternative WeChat representation, even if another reader wins a race.
        tmp = None
        try:
            if linked(folder):
                return
            with tempfile.NamedTemporaryFile(dir=folder, suffix=".tmp", delete=False) as f:
                tmp = f.name
                f.write(raw)
            target = folder / (key + ".original")
            if os.name == "nt":
                os.rename(tmp, target)  # Windows refuses to replace an existing file.
                tmp = None
            else:
                os.link(tmp, target)
        except OSError:
            pass  # Read-only cache: still usable after in-memory verification.
        finally:
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
