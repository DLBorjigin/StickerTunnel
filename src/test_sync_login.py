"""Login regressions. All service calls are mock calls and the Tk root stays hidden."""
import io
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch,Mock
import tkinter as tk
from PIL import Image
from email.message import Message

import sticker_sync as ui
import tunnel_services as svc
from tunnel_core import save,sha,Paused,StopSync


def png(value):
    buffer=io.BytesIO()
    Image.new("L",(128,128),value).save(buffer,"PNG")
    return buffer.getvalue()


def status(state,**result):
    return dict(kind="login",id="attempt-1",accountId="local-1",state=state,result=result)


def waiting(n):
    return status("awaiting_scan",qrAvailable=True,qrGeneration=n)


ONLINE=dict(id="local-1",authenticated=True,connection="online",ownUsername="test-user")
OFFLINE=dict(id="local-1",authenticated=True,connection="offline")


class LoginTests(unittest.TestCase):
    def setUp(self):
        self.frames=[]
        self.notes=[]
        self.api=self.enterContext(patch.object(svc,"_login_request"))
        self.call=self.enterContext(patch.object(svc,"call"))
        self.agent=self.enterContext(patch.object(svc,"ensure_agent",return_value=OFFLINE))
        self.enterContext(patch.object(svc.time,"sleep"))
        self.tick=Mock()

    def connect(self,manual=True):
        return svc.connect(self.frames.append,self.tick,manual=manual,notice=self.notes.append)

    def test_manual_skips_saved_session_refreshes_qr_then_approval(self):
        a,b=png(0),png(255)
        self.api.side_effect=[status("starting"),waiting(1),a,waiting(1),waiting(2),b,
                              status("awaiting_approval"),status("authenticating"),status("succeeded")]
        self.call.return_value=ONLINE
        self.assertEqual(self.connect(),"test-user")
        self.assertEqual([img for img in self.frames if img],[a,b])
        self.assertIsNone(self.frames[-1])
        self.assertTrue(any("手机" in note for note in self.notes))
        self.assertEqual(self.api.call_args_list[0].args[2]["strategy"],"qr")
        self.assertEqual(self.api.call_args_list[0].args[2]["qrRefresh"]["mode"],"auto")
        self.call.assert_called_once_with("auth","status",timeout=10)

    def test_auto_reconnect_without_qr_when_session_valid(self):
        self.call.side_effect=[{},ONLINE]
        self.assertEqual(self.connect(False),"test-user")
        self.api.assert_not_called()

    def test_expired_session_during_cleanup(self):
        self.call.side_effect=[{"state":"needs_login"},OFFLINE,ONLINE]
        self.api.side_effect=[waiting(1),png(1),status("succeeded")]
        self.assertEqual(self.connect(False),"test-user")
        self.assertTrue(self.frames[0])

    def test_approval_without_qr(self):
        self.api.side_effect=[status("awaiting_approval",lanChallenge="waiting_for_phone"),status("succeeded")]
        self.call.return_value=ONLINE
        self.connect()
        self.assertTrue(any("局域网" in note for note in self.notes))
        self.assertFalse(any(self.frames))

    def test_busy_then_scan_reuses_one_request(self):
        self.api.side_effect=[svc.LoginBusy(),waiting(1),png(1),status("succeeded")]
        self.call.side_effect=[OFFLINE,ONLINE]
        self.assertEqual(self.connect(),"test-user")
        posts=[c for c in self.api.call_args_list if c.args[1]=="auth/login"]
        self.assertEqual(len(posts),2)
        self.assertEqual(posts[0].kwargs["request_key"],posts[1].kwargs["request_key"])
        self.assertTrue(any("等待本机服务" in text for text in self.notes))
        self.assertEqual(self.frames[0],png(1))

    def test_busy_cancellable_no_extra_operation(self):
        self.api.side_effect=svc.LoginBusy()
        self.tick.side_effect=[None,None,Paused("stop")]
        with self.assertRaises(Paused):self.connect()
        self.assertEqual(self.api.call_count,1)
        self.call.assert_not_called()

    def test_busy_limit(self):
        self.api.side_effect=svc.LoginBusy()
        self.call.return_value=OFFLINE
        with self.assertRaisesRegex(svc.LoginError,"仍忙"):self.connect()
        self.assertEqual(self.api.call_count,6)
        self.assertTrue(all(c.args==("auth","status") for c in self.call.call_args_list))

    def test_busy_then_online_never_claims_session(self):
        self.api.side_effect=svc.LoginBusy()
        self.call.return_value=ONLINE
        owner=Mock()
        self.assertEqual(svc.connect(self.frames.append,self.tick,manual=True,on_login=owner),"test-user")
        owner.assert_not_called()
        self.assertEqual(self.api.call_count,1)

    def test_busy_account_changed(self):
        self.api.side_effect=svc.LoginBusy()
        self.call.return_value=dict(OFFLINE,id="different")
        with self.assertRaisesRegex(svc.LoginError,"账号发生变化"):self.connect()
        self.assertEqual(self.api.call_count,1)

    def test_unrelated_conflict_does_not_retry(self):
        self.api.side_effect=svc.LoginError("账号冲突")
        with self.assertRaisesRegex(svc.LoginError,"账号冲突"):self.connect()
        self.assertEqual(self.api.call_count,1)
        self.call.assert_not_called()

    def test_already_online_never_requests_new_qr(self):
        self.agent.return_value=ONLINE
        self.assertEqual(self.connect(),"test-user")
        self.api.assert_not_called()
        self.call.assert_not_called()

    def test_distinct_failures(self):
        for result,text in [(status("expired"),"过期"),(status("rejected"),"未同意"),
                            (status("failed",code="login_failed"),"未能生成二维码"),
                            (status("failed",code="login_lan_challenge_failed"),"局域网")]:
            self.api.return_value=result
            with self.assertRaisesRegex(svc.LoginError,text):self.connect()
            self.assertIsNone(self.frames[-1])
        self.call.assert_not_called()

    def test_cancel_own_pending_login_only(self):
        self.tick.side_effect=[None,None,None,Paused("cancel")]
        self.api.return_value=waiting(1)
        with self.assertRaises(Paused):self.connect()
        self.call.assert_called_once_with("auth","cancel","attempt-1",timeout=5)
        self.assertFalse(any(self.frames))

    def test_other_account_rejected_before_qr(self):
        self.api.return_value=dict(waiting(1),accountId="different")
        with self.assertRaises(svc.LoginError):self.connect()
        self.call.assert_not_called()
        self.assertFalse(any(self.frames))

    def test_generation_race(self):
        self.api.side_effect=[waiting(1),None,waiting(2),png(2),status("succeeded")]
        self.call.return_value=ONLINE
        self.connect()
        self.assertEqual([x for x in self.frames if x],[png(2)])


class LoginWindowTests(unittest.TestCase):
    def setUp(self):
        tmp=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(ui,"HOME",tmp))
        self.root=tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.app=ui.App(self.root)
        self.enterContext(patch.object(self.root,"after"))
        self.enterContext(patch.object(ui,"call",return_value=ONLINE))
        self.qq=self.enterContext(patch.object(ui,"QQ"))
        self.engine=self.enterContext(patch.object(ui,"Engine"))

    def test_login_without_weq(self):
        with patch.object(ui,"connect",return_value="test-user") as connect:
            result=ui.run_sync("login",("","","",False),lambda v:None,threading.Event())
        self.assertTrue(result["login"])
        self.assertTrue(connect.call_args.kwargs["manual"])
        self.qq.assert_not_called()
        self.engine.assert_not_called()

    def test_only_session_started_here_marked_for_release(self):
        def new_session(*args,**kwargs):
            kwargs["on_login"]()
            return "test-user"
        with patch.object(ui,"connect",side_effect=new_session):
            result=ui.run_sync("login",("","","",False),lambda v:None,threading.Event())
        self.assertEqual(result["owned"],sha(b"test-user"))
        with patch.object(ui,"connect",return_value="test-user"):
            prior=ui.run_sync("login",("","","",False),lambda v:None,threading.Event())
        self.assertIsNone(prior["owned"])
        self.engine.assert_not_called()

    def test_release_only_matching_account(self):
        fake=Mock()
        fake.read_bytes.return_value=b"binary"
        with patch.object(svc,"AGENT",fake),patch.object(svc,"AGENT_SHA",sha(b"binary")),patch.object(ui,"call",return_value=ONLINE) as call:
            ui.release_login(sha(b"different-user"))
            call.assert_called_once_with("auth","status",timeout=6)
            ui.release_login(sha(b"test-user"))
            call.assert_called_with("auth","disconnect",timeout=8)

    def test_bound_identity(self):
        save(ui.HOME/"local.json",dict(wx_identity=sha(b"other")))
        with patch.object(ui,"connect",return_value="test-user"):
            with self.assertRaisesRegex(StopSync,"不同"):
                ui.run_sync("login",("","","",False),lambda v:None,threading.Event())
        self.engine.assert_not_called()

    def test_button_in_settings_then_qr_then_return_to_main(self):
        app=self.app
        self.assertEqual(app.login.winfo_manager(),"pack")
        self.assertTrue(app.settings.winfo_manager())
        app.token.set("unsaved")
        with patch.object(ui.threading,"Thread"):
            app.login.invoke()
        self.assertEqual(app.active_mode,"login")
        self.assertFalse(app.settings.winfo_manager())
        self.assertEqual(app.token.get(),"unsaved")
        self.assertFalse((ui.HOME/"preferences.json").exists())
        app.events.put(("qr",png(3)))
        app.poll()
        self.root.update_idletasks()
        self.assertTrue(app.scan.winfo_manager())
        self.assertIsNotNone(app.qr)
        self.assertFalse(app.main.winfo_manager())
        self.assertLessEqual(app.scan.winfo_reqheight()+app.login.master.winfo_reqheight(),606)
        app.events.put(("qr",None))
        app.events.put(("done",{"login":True}))
        app.poll()
        self.assertEqual(app.title["text"],"微信已登录")
        self.assertTrue(app.main.winfo_manager())
        self.assertIsNone(app.qr)
        self.assertFalse(app.busy)

    def test_cleanup_login_failure_has_retry(self):
        app=self.app
        app.account.set("123456")
        app.save_settings()
        with patch.object(ui.threading,"Thread"):
            app.start("cleanup")
            app.events.put(("login_error","登录未完成"))
            app.poll()
            self.assertIn("重新登录微信",app.log["text"])
            self.assertNotIn("已移除",app.log["text"])
            self.assertEqual(str(app.login["state"]),"normal")
            app.login.invoke()
            self.assertEqual(app.active_mode,"login")
        self.engine.assert_not_called()


class LoginTransportTests(unittest.TestCase):
    def test_409_differentiates_busy_qr_change_and_unknown(self):
        from urllib.error import HTTPError
        import json
        token=Mock()
        token.read_text.return_value="fake"
        with patch.object(svc,"TOKEN",token),patch.object(svc.urllib.request,"build_opener") as opener:
            def get(code,route="auth/login"):
                data=json.dumps({"error":{"code":code}}).encode() if code else b"?"
                error=HTTPError("local",409,"conflict",Message(),io.BytesIO(data))
                opener.return_value.open.side_effect=error
                return svc._login_request("local-1",route)
            with self.assertRaises(svc.LoginBusy):get("operation_in_progress")
            with self.assertRaisesRegex(svc.LoginError,"设备记录"):get("account_device_mismatch")
            for value in ["sensitive-unknown",None]:
                with self.assertRaisesRegex(svc.LoginError,"409") as err:get(value)
                self.assertNotIn("sensitive",str(err.exception))
                self.assertNotIsInstance(err.exception,svc.LoginBusy)
            qr="account-operations/attempt-1/qr?generation=1"
            self.assertIsNone(get("login_challenge_superseded",qr))
            with self.assertRaisesRegex(svc.LoginError,"409"):get("operation_in_progress",qr)


    def test_local_only_image_and_invalid_data(self):
        token=Mock()
        token.read_text.return_value="fake"
        headers=Message()
        headers["Content-Type"]="image/png"
        with patch.object(svc,"TOKEN",token),patch.object(svc.urllib.request,"build_opener") as opener:
            fp=opener.return_value.open.return_value.__enter__.return_value
            fp.headers=headers
            fp.read.return_value=png(1)
            path="account-operations/attempt-1/qr?generation=1"
            self.assertEqual(svc._login_request("local-1",path),png(1))
            req=opener.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url,"http://127.0.0.1:6179/v1/accounts/local-1/"+path)
            fp.read.return_value=b"bad png"
            with self.assertRaisesRegex(svc.LoginError,"不完整"):svc._login_request("local-1",path)

