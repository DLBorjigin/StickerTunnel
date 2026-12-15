import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import tkinter as tk
import os
import sticker_sync as ui


@unittest.skipUnless(os.name=="nt","Windows 桌面测试")
class SettingsTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"preferences.json"
        home=patch.object(ui,"HOME",Path(tmp.name))
        home.start()
        self.addCleanup(home.stop)
        self.root=tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.app=ui.App(self.root)
        self.app.account.set("123456")
        self.app.port.set("7890")
        self.app.speed.set(True)
        self.app.token.set("test-only-token")

    def test_single_button_and_immediate_save(self):
        app=self.app
        self.assertFalse(app.setup.winfo_manager())
        self.assertEqual(app.save_button.cget("text"),"保存设置并返回")
        with patch.object(ui,"run_sync") as sync:
            app.save_button.invoke()
            sync.assert_not_called()
        self.assertEqual(app.setup.cget("text"),"连接设置")
        self.assertEqual(app.main.winfo_manager(),"pack")
        self.assertEqual(app.setup.winfo_manager(),"pack")
        self.assertEqual(ui.load(self.path),dict(account="123456",port="7890",speed=True))
        self.assertEqual(app.token.get(),"test-only-token")
        app.setup.invoke()
        self.assertFalse(app.setup.winfo_manager())
        self.assertEqual(app.settings.winfo_manager(),"pack")

    def test_restart_and_forget(self):
        self.app.remember.set(True)
        self.app.save_button.invoke()
        self.assertNotIn("test-only-token",self.path.read_text())
        second=tk.Toplevel(self.root)
        second.withdraw()
        other=ui.App(second)
        self.assertEqual(other.values(),("123456","7890","test-only-token",True))
        self.assertTrue(other.remember.get())
        other.setup.invoke()
        other.remember.set(False)
        other.save_button.invoke()
        self.assertNotIn("protected",ui.load(self.path))

    def test_failure_stays_in_settings(self):
        with patch.object(ui.messagebox,"showerror") as error:
            self.app.port.set("70000")
            self.app.save_button.invoke()
            error.assert_called_once()
            self.assertFalse(self.path.exists())
            self.app.port.set("7690")
            with patch.object(ui,"save",side_effect=PermissionError):
                self.app.save_button.invoke()
            self.assertEqual(error.call_count,2)
            self.assertEqual(self.app.settings.winfo_manager(),"pack")
            self.assertFalse(self.app.setup.winfo_manager())
