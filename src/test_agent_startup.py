"""Offline checks of first launch, legacy migration and service reuse."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import tunnel_services as svc
from tunnel_core import StopSync, sha


class AgentStartup(TestCase):
    def setUp(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        self.store=root/"work"/"agent-wechat-sticker-pilot"/"profile-store"
        self.token=self.store/"api-token"
        exe=root/"wx.exe"
        exe.write_bytes(b"placeholder")
        self.enterContext(patch.multiple(svc, USER=self.store, TOKEN=self.token,
                                         AGENT=exe, AGENT_SHA=sha(b"placeholder")))
        self.call=self.enterContext(patch.object(svc,"call"))
        self.probe=self.enterContext(patch.object(svc,"_check_port"))
        self.start=self.enterContext(patch.object(svc.subprocess,"Popen"))
        self.enterContext(patch.object(svc.time,"sleep"))
        self.child=Mock()
        self.child.poll.return_value=None
        self.start.return_value=self.child

    def bootstrap(self):
        def launch(argv,**kwargs):
            self.assertTrue(self.store.parent.is_dir())
            self.assertFalse(self.store.exists())
            self.assertEqual(argv[argv.index("--listen")+1],"127.0.0.1:6179")
            self.store.mkdir()
            self.token.write_bytes(b"local")
            return self.child
        self.start.side_effect=launch
        self.call.side_effect=[{"items":[]},{},{"id":"first"}]
        self.assertEqual(svc.ensure_agent()["id"],"first")
        self.start.assert_called_once()
        self.call.assert_any_call("accounts","create","--alias",svc.ALIAS,select=False,timeout=15)

    def test_agent_owns_first_creation(self):
        self.bootstrap()

    def test_empty_040_profile(self):
        self.store.mkdir(parents=True)
        self.bootstrap()

    def test_nonempty_without_token_protected(self):
        self.store.mkdir(parents=True)
        marker=self.store/".existing"
        marker.write_bytes(b"keep")
        self.child.poll.return_value=2
        with self.assertRaisesRegex(StopSync,"启动后退出"):
            svc.ensure_agent()
        self.assertEqual(marker.read_bytes(),b"keep")
        self.call.assert_not_called()

    def test_busy_port_preserves_old_folder(self):
        self.store.mkdir(parents=True)
        self.probe.side_effect=StopSync("6179")
        with self.assertRaisesRegex(StopSync,"6179"):
            svc.ensure_agent()
        self.assertTrue(self.store.exists())
        self.start.assert_not_called()

    def test_reuse_known_service(self):
        self.store.mkdir(parents=True)
        self.token.write_bytes(b"keep")
        self.call.return_value={"id":"original"}
        self.assertEqual(svc.ensure_agent()["id"],"original")
        self.probe.assert_not_called()
        self.start.assert_not_called()
        self.assertEqual(self.token.read_bytes(),b"keep")

    def test_partial_bootstrap(self):
        self.store.mkdir(parents=True)
        self.token.write_bytes(b"keep")
        self.call.side_effect=[StopSync("missing"),{"items":[]},{},{"id":"first"}]
        self.assertEqual(svc.ensure_agent()["id"],"first")
        self.call.assert_any_call("accounts","create","--alias",svc.ALIAS,select=False,timeout=15)
        self.start.assert_not_called()

    def test_restart_with_existing_account(self):
        self.store.mkdir(parents=True)
        self.token.write_bytes(b"keep")
        self.call.side_effect=[StopSync(),StopSync(),{"items":[{"id":"old"}]},{"id":"old"}]
        self.assertEqual(svc.ensure_agent()["id"],"old")
        self.assertFalse(any("create" in c.args for c in self.call.call_args_list))
        self.assertEqual(self.token.read_bytes(),b"keep")

    def test_unexpected_file_not_replaced(self):
        self.store.parent.mkdir(parents=True)
        self.store.write_bytes(b"keep")
        with self.assertRaisesRegex(StopSync,"异常文件"):
            svc.ensure_agent()
        self.assertEqual(self.store.read_bytes(),b"keep")
        self.start.assert_not_called()

    def test_write_denied_and_timeout_are_distinct(self):
        with patch.object(svc,"_prepare_profile",side_effect=PermissionError()):
            with self.assertRaisesRegex(StopSync,"不可写"):
                svc.ensure_agent()
        self.start.assert_not_called()
        with self.assertRaisesRegex(StopSync,"尚未就绪"):
            svc.ensure_agent()
        self.start.assert_called_once()

    def test_no_raw_exception_in_message(self):
        self.start.side_effect=OSError("private detail")
        with self.assertRaisesRegex(StopSync,"无法运行微信组件") as e:
            svc.ensure_agent()
        self.assertNotIn("private detail",str(e.exception))
