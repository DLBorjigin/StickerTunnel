"""Offline profile isolation and opt-in transfer tests."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import Mock,patch
from PIL import Image

import sticker_sync as ui
import sync_profiles as profiles
import tunnel_services as svc
from sync_picker import StickerPicker
from test_tunnel_sync import Fake
from test_visual_match import encoded,animated,pattern
from tunnel_core import Engine,StopSync,save,load,sha,md5
from visual_match import fingerprint


def picture(color):
    return encoded(Image.new("RGB",(80,65),color))


class Profiles(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.key=profiles.create(self.root,"小号")
        self.dir=profiles.directory(self.root,self.key)
        self.enterContext(patch.object(ui,"HOME",self.root))
        self.enterContext(patch.object(ui,"DATA",self.root/"data"))
        self.first=profiles.bind(self.root,"main",{},"111111","first")
        self.initial=(self.root/"local.json").read_bytes()

    def test_names_and_paths(self):
        self.assertEqual(profiles.choices(self.root),{"main":"主账号",self.key:"小号"})
        for name in ("主账号"," 小号 ","  ",profiles.ADD,"aa\nb"):
            with self.assertRaises(StopSync):profiles.create(self.root,name)
        with self.assertRaises(StopSync):profiles.directory(self.root,"../x")
        self.assertEqual(profiles.directory(self.root,"main"),self.root)

    def test_reuse_rejected_and_first_preserved(self):
        with self.assertRaises(StopSync):profiles.bind(self.root,self.key,{},"111111","first")
        second=profiles.bind(self.root,self.key,{},"222222","second")
        self.assertNotEqual(self.first,second)
        local=load(self.dir/"local.json")
        for user,qq in (("first","222222"),("second","111111")):
            with self.assertRaises(StopSync):profiles.bind(self.root,self.key,local,qq,user)
        self.assertEqual((self.root/"local.json").read_bytes(),self.initial)

    def test_scope_restored_and_cli_addresses_only_selected_id(self):
        slot="st-"+self.key
        with patch.object(svc.subprocess,"run") as run:
            run.return_value=SimpleNamespace(returncode=0,stdout=json.dumps({"id":slot}))
            with profiles.scope(self.key):
                svc.call("auth","status")
                self.assertIn(slot,run.call_args.args[0])
                with profiles.scope("main"):
                    svc.call("auth","status")
                    self.assertIn(svc.ALIAS,run.call_args.args[0])
                run.return_value.stdout='{"id":"wrong"}'
                with self.assertRaises(StopSync):svc.call("auth","status")
                with self.assertRaises(StopSync):svc._login_request("wrong","auth/login")
            self.assertIsNone(profiles.slot())

    def test_new_slot_with_existing_service(self):
        agent=Mock()
        agent.read_bytes.return_value=b"fake"
        store=self.root/"work"/"agent"/"profile-store"
        store.mkdir(parents=True)
        token=store/"api-token"
        token.write_bytes(b"placeholder")
        self.enterContext(patch.multiple(svc,USER=store,TOKEN=token))
        with profiles.scope(self.key),patch.object(svc,"AGENT",agent),patch.object(svc,"AGENT_SHA",sha(b"fake")),patch.object(svc,"call") as call,patch.object(svc.subprocess,"Popen") as popen:
            slot=profiles.slot()
            call.side_effect=[StopSync("missing"),{"items":[{"id":"main"}]},{},{"id":slot}]
            self.assertEqual(svc.ensure_agent()["id"],slot)
            call.assert_any_call("accounts","create",slot,select=False,timeout=15)
            popen.assert_not_called()

    def test_standalone_and_run_verified_pair(self):
        events=[]
        values=("222222","7690","test",False)
        with patch.object(ui,"connect",return_value="second") as connect,patch.object(ui,"call",return_value={}),patch.object(ui,"QQ") as qq,patch.object(ui,"WeChat") as wx,patch.object(ui,"Engine") as engine:
            ui.run_sync("login",values,events.append,threading.Event(),self.key)
            self.assertEqual(load(self.dir/"local.json")["wx_identity"],sha(b"second"))
            self.assertNotIn("pair",load(self.dir/"local.json"))
            qq.assert_not_called()
            ui.run_sync("preview-both",values,events.append,threading.Event(),self.key)
            pair=sha(b"222222|second")
            self.assertEqual(engine.call_args.args[2],self.dir/pair)
            self.assertEqual(wx.call_args.args[1],self.root/"data"/"profiles"/self.key/pair)
            self.assertIsNone(engine.call_args.args[-1])
            connect.return_value="first"
            with self.assertRaises(StopSync):ui.run_sync("both",values,events.append,threading.Event(),self.key)
            with self.assertRaises(StopSync):ui.run_sync("both",("111111",*values[1:]),events.append,threading.Event(),self.key)
            self.assertEqual(engine.call_count,1)
            self.assertEqual((self.root/"local.json").read_bytes(),self.initial)
            self.assertIsNone(profiles.slot())


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.qq=Fake([picture("red"),picture("green"),picture("blue")])
        self.wx=Fake([picture("yellow"),picture("purple"),picture("black")])

    def engine(self):
        return Engine(self.qq,self.wx,self.root,lambda *a:None,lambda:False)

    def test_picks_only_and_preserves_order(self):
        result=self.engine().run("select-both",lambda rows,hidden:(5,0,3))
        self.assertEqual(result["chosen"],3)
        self.assertEqual(self.qq.sent,[picture("yellow")])
        self.assertEqual(self.wx.sent,[picture("blue"),picture("red")])
        self.assertEqual(self.wx.order[:2],list(map(md5,[picture("red"),picture("blue")])))
        next_run=self.engine().run("preview-both")
        self.assertEqual((next_run["qq"],next_run["wx"]),(2,1))

    def test_cancel_preview_and_invalid_choices(self):
        for response in (None,()):
            self.assertTrue(self.engine().run("select-both",lambda *a:response)["cancelled"])
        for response in ((0,0),(True,),(-1,),[1],(6,)):
            with self.assertRaises(StopSync):self.engine().run("select-both",lambda *a:response)
        with self.assertRaises(StopSync):self.engine().run("select-qq")
        self.assertFalse(self.qq.sent or self.wx.sent)
        self.assertFalse((self.root/"sync.json").exists())

    def test_stale_order_or_membership(self):
        def choose(*args):
            self.wx.order.reverse()
            return (0,)
        with self.assertRaisesRegex(StopSync,"选择期间"):self.engine().run("select-both",choose)
        self.assertFalse(self.qq.sent or self.wx.sent)

    def test_unavailable_not_offered(self):
        self.qq.unavailable.update(self.qq.order)
        result=self.engine().run("select-wx",lambda *args:self.fail())
        self.assertEqual(result["hidden"],3)
        self.assertTrue(result["preview"])
        self.assertFalse(self.qq.sent or self.wx.sent)

    def test_one_way_dedupe_and_no_reordering_previous_batch(self):
        self.wx=Fake([picture("blue"),picture("purple"),encoded(pattern()),encoded(pattern(),"JPEG",quality=87)])
        engine=self.engine()
        engine.book["order"]["wx"]=self.wx.order[::-1]
        original=self.wx.order[:]
        def choose(rows,hidden):
            self.assertEqual(len(rows),2)
            self.assertTrue(all(row[0]=="qq" for row in rows))
            return (0,)
        engine.run("select-qq",choose)
        self.assertEqual(self.qq.sent,[picture("purple")])
        self.assertEqual(original,self.wx.order)
        self.assertEqual(self.engine().book["order"]["wx"],original[::-1])


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(ui,"HOME",self.home))
        self.root=tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.addCleanup(self.root.update_idletasks)
        self.app=ui.App(self.root)
        self.app.account.set("111111")
        self.app.token.set("first-secret")
        self.app.remember.set(True)
        self.app.save_settings()

    def test_add_switch_restart_and_no_secret_crossover(self):
        app=self.app
        app.profile_name.set(profiles.ADD)
        with patch.object(ui.simpledialog,"askstring",return_value="另一个账号"):app.switch_profile()
        self.assertEqual(app.token.get(),"")
        self.assertEqual(app.account.get(),"")
        self.assertTrue(app.settings.winfo_manager())
        self.assertEqual(str(app.repair_button["state"]),"disabled")
        other=app.profile
        app.account.set("222222")
        app.token.set("second-secret")
        app.save_settings()
        self.assertNotIn("protected",load(app.folder/"preferences.json"))
        app.profile_name.set("主账号")
        app.switch_profile()
        self.assertEqual(app.token.get(),"first-secret")
        self.assertEqual(app.account.get(),"111111")
        self.assertEqual(str(app.repair_button["state"]),"normal")
        app.profile_name.set("另一个账号")
        app.switch_profile()
        self.assertEqual(app.token.get(),"")
        self.assertEqual(app.profile,other)
        root=tk.Toplevel(self.root)
        root.withdraw()
        other_app=ui.App(root)
        self.assertEqual(other_app.profile,other)
        self.assertEqual(other_app.account.get(),"222222")
        self.assertFalse(any(b"secret" in p.read_bytes() for p in self.home.rglob("*.json")))

    def test_all_requires_explicit_acceptance(self):
        with patch.object(ui.messagebox,"askyesno",return_value=False) as dialog,patch.object(self.app,"start") as start:
            self.app.sync_all()
            start.assert_not_called()
            self.assertEqual(dialog.call_args.kwargs["default"],"no")

    def test_picker_cross_page_and_filters(self):
        sig=fingerprint(animated([pattern(),Image.new("RGB",(300,240),"red")]))
        rows=tuple(("qq" if i<14 else "wx",str(i),sig) for i in range(26))
        reply=Mock()
        view=StickerPicker(self.app,rows,1,reply)
        self.app.review=view
        self.root.update_idletasks()
        self.assertLessEqual(view.panel.winfo_reqwidth(),740)
        self.assertLessEqual(view.panel.winfo_reqheight()+self.app.login.master.winfo_reqheight(),606)
        self.assertFalse(view.selected)
        self.assertEqual(str(view.submit["state"]),"disabled")
        view.cells[0].invoke()
        view.next.invoke()
        view.cells[1].invoke()
        view.filter("wx")
        view.toggle_page()
        self.assertEqual(len(view.selected),14)
        view.toggle_page()
        view.cells[3].invoke()
        self.assertEqual(view.selected,{0,13,17})
        with patch.object(ui.messagebox,"askyesno",return_value=False):view.confirm()
        reply.put_nowait.assert_not_called()
        with patch.object(ui.messagebox,"askyesno",return_value=True):view.confirm()
        reply.put_nowait.assert_called_once_with((0,13,17))
        self.assertIsNone(self.app.review)
        self.assertTrue(self.app.main.winfo_manager())

    def test_real_worker_and_hidden_window_only_send_one_mock_picture(self):
        app=self.app
        with patch.object(ui.simpledialog,"askstring",return_value="测试"):
            app.profile_name.set(profiles.ADD)
            app.switch_profile()
        app.account.set("222222")
        app.token.set("demo")
        app.save_settings()
        q=Fake([picture("red"),picture("green")])
        w=Fake([picture("blue")])
        q.api=Mock()
        q.close=Mock()
        def until(fn):
            deadline=time.monotonic()+5
            while time.monotonic()<deadline:
                self.root.update()
                if fn():return
                time.sleep(.015)
            self.fail(app.detail["text"])
        def login(*args,**kwargs):
            self.assertEqual(profiles.slot(),"st-"+app.profile)
            return "test-user"
        with patch.object(ui,"DATA",self.home/"data"),patch.object(ui,"connect",side_effect=login),patch.object(ui,"call",return_value={}),patch.object(ui,"QQ",return_value=q),patch.object(ui,"WeChat",return_value=w):
            app.start("select-both")
            until(lambda:app.review is not None or not app.busy)
            self.assertIsNotNone(app.review,app.detail["text"])
            self.assertEqual(str(app.picker["state"]),"disabled")
            self.assertFalse(q.sent or w.sent)
            app.review.filter("wx")
            app.review.cells[1].invoke()
            with patch.object(ui.messagebox,"askyesno",return_value=True):
                app.review.submit.invoke()
            until(lambda:not app.busy)
            self.assertEqual(w.sent,[picture("green")])
            self.assertFalse(q.sent)
            self.assertEqual(str(app.picker["state"]),"readonly")
            self.assertIn("实际添加 1 张",app.title["text"])
            self.assertTrue((app.folder/sha(b"222222|test-user")/"sync.json").is_file())
            self.assertFalse((self.home/"local.json").exists())

    def test_short_page_and_cancel_close(self):
        sig=fingerprint(picture("red"))
        reply=Mock()
        self.app.review=StickerPicker(self.app,(("qq","1",sig),),0,reply)
        self.app.review.toggle_page()
        self.app.close()
        reply.put_nowait.assert_called_once_with(())
