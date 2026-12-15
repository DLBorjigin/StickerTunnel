"""End-to-end checks with synthetic sticker files and no client connections."""
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw, PngImagePlugin

from test_tunnel_sync import Fake
from tunnel_core import Engine, StopSync, delta, md5
from visual_match import Signature, fingerprint, same_picture


def pattern():
    picture = Image.new("RGB",(300,240),"white")
    draw = ImageDraw.Draw(picture)
    draw.rectangle((40,35,215,162),fill="#f7cd38")
    draw.ellipse((60,38,160,155),fill="#4479d1")
    draw.line([(50,165),(120,80),(155,118),(217,64)],fill="#193366",width=6)
    return picture


def encoded(im,fmt="PNG",**opts):
    buf=BytesIO()
    im.save(buf,format=fmt,**opts)
    return buf.getvalue()


def animated(pics,ms=100):
    return encoded(pics[0],"GIF",save_all=True,append_images=pics[1:],duration=ms,loop=0)


class Pictures(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.pic=pattern()
        self.png=encoded(self.pic)
        self.jpeg=encoded(self.pic.resize((180,144)),"JPEG",quality=78)
        self.gif=encoded(self.pic,"GIF")
        self.q=Fake([self.jpeg])
        self.w=Fake([self.gif])
        self.q.folder=self.root/"data"

    def run_action(self,mode):
        return Engine(self.q,self.w,self.root,lambda *args:None,lambda:False).run(mode)

    def test_preview_and_sync_agree(self):
        for mode in ("both","qq","wx"):
            with self.subTest(mode=mode):
                p=self.run_action("preview-"+mode)
                self.assertEqual((p["qq"],p["wx"]),(0,0))
                self.assertEqual(p["visual"],2 if mode=="both" else 1)
                self.assertEqual(self.run_action(mode)["visual"],p["visual"])
        self.assertFalse(self.q.sent or self.w.sent)

    def test_metadata_and_palette(self):
        info=PngImagePlugin.PngInfo()
        info.add_text("comment","Metadata changed")
        extra=encoded(self.pic,pnginfo=info)
        self.assertNotEqual(extra,self.png)
        self.assertTrue(same_picture(fingerprint(self.png),fingerprint(extra)))
        self.assertTrue(same_picture(fingerprint(self.png),fingerprint(self.gif)))

    def test_different_caption_does_not_match(self):
        first=self.pic.copy()
        second=self.pic.copy()
        ImageDraw.Draw(first).text((130,198),"YES",fill="black",font_size=23)
        ImageDraw.Draw(second).text((130,198),"NO!",fill="black",font_size=23)
        self.assertFalse(same_picture(fingerprint(encoded(first)),fingerprint(encoded(second))))

    def test_same_first_and_last_frames_not_enough(self):
        red=Image.new("RGB",self.pic.size,"red")
        blue=Image.new("RGB",self.pic.size,"blue")
        a=animated([self.pic,red,self.pic])
        b=animated([self.pic,blue,self.pic])
        c=animated([self.pic,red,self.pic],130)
        self.assertFalse(same_picture(fingerprint(a),fingerprint(b)))
        self.assertFalse(same_picture(fingerprint(a),fingerprint(self.gif)))
        self.assertTrue(same_picture(fingerprint(a),fingerprint(c)))

    def test_alpha_and_white_matte(self):
        p=self.pic.convert("RGBA")
        ImageDraw.Draw(p).rectangle((0,0,299,27), fill=(255,0,0,0))
        self.assertTrue(same_picture(fingerprint(encoded(p)),fingerprint(self.png)))

    def test_within_batch_keeps_newest(self):
        other=encoded(Image.new("RGB",self.pic.size,"purple"))
        self.q=Fake([self.jpeg,other,self.png,self.gif])
        self.w=Fake([])
        preview=self.run_action("preview-both")
        self.assertEqual((preview["wx"],preview["visual"]),(2,2))
        result=self.run_action("both")
        self.assertEqual(result["wx"],2)
        self.assertEqual(self.w.order,[md5(self.jpeg),md5(other)])
        self.assertEqual(self.run_action("both")["wx"],0)
        self.assertEqual(len(self.w.sent),2)

    def test_visual_match_not_reintroduced_when_both_sides_have_new_files(self):
        x=encoded(Image.new("RGB",(160,180),"orange"))
        y=encoded(Image.new("RGB",(210,165),"pink"))
        self.q=Fake([self.jpeg,x])
        self.w=Fake([self.gif,y])
        self.run_action("both")
        self.assertEqual(self.w.sent,[x])
        self.assertEqual(self.q.sent,[y])

    def test_stale_cache_does_not_override_membership(self):
        self.run_action("preview-wx")
        self.w=Fake([])
        self.assertEqual(self.run_action("wx")["wx"],1)
        self.assertEqual(self.w.sent,[self.jpeg])

    def test_historical_alias_chain(self):
        self.assertEqual(delta(["original"],["third"],[("original","intermediate"),
                                                        ("third","intermediate")]),([],[]))

    def test_cache_roundtrip_corruption_and_cold_restart(self):
        self.run_action("preview-wx")
        with patch.object(self.q,"read",side_effect=AssertionError("cache miss")):
            self.assertEqual(self.run_action("preview-wx")["visual"],1)
        next(self.q.folder.rglob("*.sig")).write_bytes(b"damaged cache")
        self.assertEqual(self.run_action("preview-wx")["visual"],1)
        a=fingerprint(self.jpeg)
        self.assertTrue(same_picture(a,Signature.unpack(a.pack())))

    def test_concurrent_target_change_stops_before_add(self):
        self.w=Fake([])
        with patch.object(self.w,"list",side_effect=[[],[md5(self.gif)]]):
            with self.assertRaises(StopSync):
                self.run_action("wx")
        self.assertFalse(self.w.sent)

    def test_same_hash_multiple_qq_ids(self):
        from tunnel_services import QQ
        from unittest.mock import Mock
        q=QQ("123456","7690","sample",self.root,None)
        q.api=Mock()
        q.api.catalog.return_value={md5(self.png):{"a","b"}}
        self.assertEqual(q.list(),[md5(self.png)])
        with self.assertRaises(StopSync):q.move(md5(self.png),0,q.list())
        q.api.rpc.assert_not_called()

    def test_repeated_wechat_identifier(self):
        from tunnel_services import WeChat
        with patch("tunnel_services.call") as api:
            status=dict(authenticated=True,ownUsername="sample",connection="online",id="test")
            api.side_effect=[status,status,{"items":[{"id":md5(self.png)}]*2}]
            wx=WeChat("sample",self.root)
            self.assertEqual(wx.list(),[md5(self.png)])
            self.assertTrue(wx.ambiguous)

    def test_unreadable_picture_is_disclosed(self):
        self.q.unavailable=set(self.q.order)
        self.assertEqual(self.run_action("preview-wx")["unavailable"],1)


if __name__=="__main__":
    unittest.main()

