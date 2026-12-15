import io
import unittest
import urllib.error
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from PIL import Image

from qq_originals import QQOriginals, RETRY_AFTER
from tunnel_core import Engine, Missing, Paused, md5
from tunnel_services import QQ, LIMIT
from sticker_capacity import manage_collection
from weq import WeQError


def response(raw):
    def open_url(url, timeout):
        r = io.BytesIO(raw)
        r.status = 200
        r.geturl = lambda: url
        return r
    return open_url


class OriginalTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.qq = QQ("123456", 7690, "local-only", self.folder, None)
        buf = io.BytesIO()
        Image.new("RGB", (32, 16), "green").save(buf, "PNG")
        self.data = buf.getvalue()
        self.key = md5(self.data)
        self.qq.api = Mock()
        self.qq.api.catalog.return_value = {self.key: {"a_b_c_d_" + self.key}}
        self.qq.api.rpc.return_value = [{"emojiId": "a_b_c_d_" + self.key, "local": None}]
        self.qq.list()
        self.qq.cache = {}
        self.network = self.qq.originals.opener = Mock()
        self.network.open.side_effect = response(self.data)
        self.path = self.folder / (self.key + ".original")

    def test_missing_local_verified_and_account_cached(self):
        self.assertEqual(self.qq.read(self.key), self.data)
        self.assertEqual(self.path.read_bytes(), self.data)
        self.assertEqual(self.qq.read(self.key), self.data)
        self.network.open.assert_called_once_with(
            f"https://gchat.qpic.cn/gchatpic_new/0/0-0-{self.key.upper()}/0", timeout=5)
        self.qq.api.opener.open.assert_not_called()
        self.assertFalse(list(self.folder.glob("*.tmp")))

    def test_mismatch_html_truncated_or_too_large_not_cached(self):
        for data, key, limit in [(self.data, "a"*32, LIMIT), (b"error", md5(b"error"), LIMIT),
                                 (self.data[:25], md5(self.data[:25]), LIMIT),
                                 (self.data, self.key, len(self.data)-1)]:
            self.network.open.side_effect = response(data)
            self.assertIsNone(self.qq.originals.fetch(self.folder, key, limit))
        self.assertFalse(list(self.folder.iterdir()))

    def test_does_not_replace_existing_file(self):
        self.path.write_bytes(b"existing")
        self.assertEqual(self.qq.read(self.key), self.data)
        self.assertEqual(self.path.read_bytes(), b"existing")

    def test_no_unlisted_ambiguous_or_wrong_account_fetch(self):
        with self.assertRaises(Missing):
            self.qq.read("b"*32)
        self.qq.ambiguous = True
        with self.assertRaises(Missing):
            self.qq.read(self.key)
        self.qq.ambiguous = False
        self.qq.api.check_account.side_effect = WeQError("account changed")
        with self.assertRaises(WeQError):
            self.qq.read(self.key)
        self.network.open.assert_not_called()

    def test_404_cooldown_is_scoped_and_local_still_wins(self):
        self.network.open.side_effect = urllib.error.HTTPError("https://example.invalid", 404, "", {}, None)
        with patch("qq_originals.time.time", return_value=1000):
            with self.assertRaises(Missing):
                self.qq.read(self.key)
            self.qq.close()
            newer = QQOriginals()
            newer.opener = Mock()
            newer.opener.open.side_effect = response(self.data)
            self.assertIsNone(newer.fetch(self.folder, self.key, LIMIT))
            newer.opener.open.assert_not_called()
            other = self.folder / "other"
            other.mkdir()
            self.assertEqual(newer.fetch(other, self.key, LIMIT), self.data)
            self.path.write_bytes(self.data)
            self.assertEqual(self.qq.read(self.key), self.data)
        with patch("qq_originals.time.time", return_value=1001+RETRY_AFTER):
            self.assertEqual(newer.fetch(self.folder, self.key, LIMIT), self.data)

    def test_redirect_and_network_errors_do_not_trigger_unbounded_attempts(self):
        self.network.open.side_effect = [urllib.error.HTTPError("https://example.invalid", 302, "",
                                         {"Location":"http://127.0.0.1/"}, None), TimeoutError(), OSError()]
        for _ in range(5):
            with self.assertRaises(Missing):
                self.qq.read(self.key)
        self.assertEqual(self.network.open.call_count, 3)
        self.assertFalse(self.qq.originals.retry_at)
        self.assertFalse(self.path.exists())

    def test_batch_review_does_not_unlock_bad_download_or_delete_on_exit(self):
        other = "b"*32
        self.qq.api.catalog.return_value[other] = {"a_b_c_d_" + other}
        engine = Engine(self.qq, None, self.folder, lambda *a: None, lambda: False)
        engine.review_space = Mock(return_value=())
        self.qq.remove_selected = Mock()
        with self.assertRaises(Paused):
            manage_collection(engine, "qq")
        tiles = engine.review_space.call_args.args[0].tiles
        self.assertEqual([(t.key,t.selectable) for t in tiles], [(other, False), (self.key, True)])
        self.qq.remove_selected.assert_not_called()
        self.assertTrue((self.folder/"visual-v1"/(self.key+".sig")).is_file())
        self.assertFalse((self.folder/"visual-v1"/(other+".sig")).exists())
