import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import tkinter as tk
from PIL import Image, ImageDraw
import sticker_sync as ui
import weq_guide as guide
from sticker_art import distorted_face,penguin


class GuideTests(unittest.TestCase):
    def setUp(self):
        self.tmp=Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(guide,"ROOT",self.tmp))
        self.enterContext(patch.object(ui,"HOME",self.tmp))
        self.setup=self.tmp/"installers"/guide.SETUP_NAME
        self.setup.parent.mkdir()

    def test_in_place_guide_preserves_fields(self):
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app=ui.App(root)
        app.token.set("dummy")
        with patch.object(guide.webbrowser,"open") as browser, patch.object(guide.subprocess,"Popen") as run:
            app.first_login.invoke()
            self.assertEqual(app.guide.winfo_manager(),"pack")
            app.back_to_form()
            self.assertEqual(app.form.winfo_manager(),"pack")
            self.assertEqual(app.token.get(),"dummy")
            browser.assert_not_called()
            run.assert_not_called()

    def test_missing_cancel_corrupt_and_verified(self):
        with patch.object(guide.webbrowser,"open",return_value=True) as browser, patch.object(guide.subprocess,"Popen") as run, patch.object(guide.messagebox,"askyesno",side_effect=[False,True,True]), patch.object(guide.messagebox,"showerror") as error:
            guide.install_weq(None)
            browser.assert_called_once_with(guide.RELEASE)
            self.setup.write_bytes(b"invalid")
            guide.install_weq(None)
            error.assert_not_called()
            guide.install_weq(None)
            error.assert_called_once()
            run.assert_not_called()
            with patch.object(guide,"SETUP_SHA",guide.hashlib.sha256(b"invalid").hexdigest()):
                guide.install_weq(None)
            run.assert_called_once_with([str(self.setup)],cwd=self.setup.parent)

    def test_art_at_small_sizes(self):
        for n in (16,24,32,48,64,256):
            image=distorted_face(n)
            self.assertEqual(image.size,(n,n))
            self.assertEqual(image.getpixel((0,0))[3],0)
            self.assertEqual(image.getpixel((n//2,n//2))[3],255)
        icon=Image.new("RGB",(160,160))
        penguin(ImageDraw.Draw(icon),"white")
        self.assertIsNotNone(icon.getbbox())
