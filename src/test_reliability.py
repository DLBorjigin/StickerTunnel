"""Offline regression scenarios for receipts, account binding, and login reuse."""
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import sticker_sync as ui
import tunnel_services as svc
from qq_recovery import NeedsReview, Receipt, resolve, thumbnail, issue_guidance
from tunnel_core import Engine, StopSync, md5, save, load, sha
from test_tunnel_sync import Fake
from test_visual_match import pattern, encoded
from test_sync_login import ONLINE, OFFLINE
from weq import WeQError


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch("qq_recovery.time.sleep"))
        self.q=Fake([])
        self.q.ids={}
        self.w=Fake([b"new",b"middle",b"old"])

    def engine(self):
        return Engine(self.q,self.w,self.root,lambda *a:None,lambda:False)

    def interrupt(self,receipt=Receipt.UNKNOWN):
        def write(item,op):
            if item==b"middle":return receipt
            return Fake.put(self.q,item,op)
        with patch.object(self.q,"put",side_effect=write) as submit:
            with self.assertRaises(NeedsReview) as ctx:self.engine().run("qq")
            self.assertEqual(submit.call_count,2)
        op=ctx.exception.operation
        record=self.engine().book["pending"][op]
        self.assertEqual(record["completed"],1)
        self.assertEqual(record["remaining"],{"qq":[md5(b"new")],"wx":[]})
        return op

    def test_receipts(self):
        qq=svc.QQ.__new__(svc.QQ)
        qq.account="123456"
        qq.api=Mock()
        for status,wanted in [("verified_added",Receipt.ADDED),("already_present",Receipt.PRESENT),
                              ("not_imported",Receipt.FAILED),("unsupported_size",Receipt.TOO_LARGE),
                              ("write_unverified",Receipt.UNKNOWN),("unexpected",Receipt.UNKNOWN)]:
            qq.api.import_batch.return_value=[dict(status=status)]
            self.assertIs(qq.put(None,"op"),wanted)
        qq.api.import_batch.return_value=[]
        self.assertIs(qq.put(None,"op"),Receipt.UNKNOWN)
        qq.api.import_batch.side_effect=WeQError("failed response")
        self.assertIs(qq.put(None,"op"),Receipt.UNKNOWN)

    def test_late_visibility_after_187_additions_never_replays(self):
        data=[str(n).encode() for n in range(190)]
        self.w=Fake(data)
        pending=[]
        def write(item,op):
            Fake.put(self.q,item,op)
            if len(self.q.sent)==188:
                pending.extend(["timeout","stale"])
                raise TimeoutError()
            return Receipt.UNKNOWN
        def read(force=False):
            if pending:
                self.assertTrue(force)
                if pending.pop(0)=="timeout":raise WeQError("temporarily unavailable")
                return self.q.order[1:]
            return self.q.order[:]
        self.q.put=write
        self.q.list=read
        self.assertEqual(self.engine().run("qq")["qq"],190)
        self.assertEqual(self.engine().run("qq")["qq"],0)
        self.assertEqual(self.q.sent,data[::-1])
        self.assertFalse(self.engine().book["pending"])

    def test_unknown_manual_retry_and_restricted_resume(self):
        op=self.interrupt()
        self.assertEqual(resolve(self.engine(),op,"check")["recovery"],"absent")
        self.assertEqual(self.engine().run("preview-qq")["qq"],1)
        self.assertEqual(self.q.sent,[b"old"])
        self.assertEqual(resolve(self.engine(),op,"retry")["recovery"],"added")
        self.assertEqual(self.q.sent,[b"old",b"middle"])
        self.w=Fake([b"not originally selected",b"new",b"middle",b"old"])
        self.assertEqual(self.engine().run("both",resume=op)["qq"],1)
        self.assertEqual(self.q.sent,[b"old",b"middle",b"new"])
        self.assertNotIn(op,self.engine().book["resumable"])

    def test_delayed_match_suppresses_even_explicit_retry(self):
        op=self.interrupt()
        self.q.order.insert(0,md5(b"middle"))
        self.assertEqual(resolve(self.engine(),op,"retry")["recovery"],"present")
        self.assertEqual(self.q.sent,[b"old"])
        self.assertNotIn(op,self.engine().book["pending"])

    def test_unreadable_catalog_never_retries_blindly(self):
        op=self.interrupt()
        self.q.list=Mock(side_effect=WeQError("read failed"))
        with self.assertRaises(StopSync):resolve(self.engine(),op,"retry")
        self.assertEqual(self.q.sent,[b"old"])
        self.assertIn(op,self.engine().book["pending"])

    def test_failed_retained_and_never_retried_by_sync(self):
        op=self.interrupt(Receipt.FAILED)
        self.assertEqual(self.engine().book["pending"][op]["state"],"failed")
        self.engine().run("qq")
        self.assertEqual(self.q.sent,[b"old",b"new"])
        self.assertEqual(resolve(self.engine(),op,"hold")["recovery"],"held")
        self.assertEqual(self.engine().run("qq")["qq"],0)

    def test_retry_plateau_retains_work_then_recovers_one(self):
        op=self.interrupt()
        # Simulate a provider plateau below the configured limit, so a retry is allowed.
        create=self.engine
        def provider_test():
            e=create()
            e.limits["qq"]=1025
            return e
        self.engine=provider_test
        self.q=Fake([str(i).encode() for i in range(1024)])
        self.q.ids={}
        with patch.object(self.q,"put",return_value=Receipt.UNKNOWN) as submit:
            with self.assertRaises(NeedsReview):resolve(self.engine(),op,"retry")
            submit.assert_called_once()
        row=self.engine().book["pending"][op]
        self.assertEqual((row["retry_count"],row["read_count"],row["before_count"]),(1,1024,1024))
        self.assertEqual(row["completed"],1)
        self.assertEqual(row["remaining"]["qq"],[md5(b"new")])
        head,detail,advice=issue_guidance(row)
        self.assertIn("重试",head)
        self.assertIn("1024",detail)
        self.assertIn("可能",detail)
        self.assertIn("稍后处理",advice)
        self.q.order.pop()
        report=resolve(self.engine(),op,"check")
        self.assertEqual(report["count"],1023)
        self.assertIn("数量已减少",issue_guidance(row,report["count"])[2])
        self.assertFalse(self.q.sent)
        self.assertEqual(resolve(self.engine(),op,"retry")["recovery"],"added")
        self.assertEqual(self.q.sent,[b"middle"])
        self.assertEqual(self.engine().book["resumable"][op]["qq"],[md5(b"new")])

    def test_old_record_plateau_requires_fresh_count(self):
        self.assertIn("上次",issue_guidance({},last_success=1024,multiple=True)[1])
        for count in (1024,1200):
            text=issue_guidance({},count,last_success=count,multiple=True)[1]
            self.assertIn(str(count),text)
            self.assertIn("可能",text)
        self.assertNotIn("上限",issue_guidance({},1025,last_success=1024,multiple=True)[1])
        self.assertNotIn("上限",issue_guidance({"before_count":1024},multiple=True)[1])

    def test_retry_missing_readback_does_not_reuse_prior_count(self):
        op=self.interrupt()
        self.q.put=Mock(return_value=Receipt.UNKNOWN)
        self.q.list=Mock(side_effect=[self.q.order]*4+[WeQError("offline")]*3)
        with self.assertRaises(NeedsReview):resolve(self.engine(),op,"retry")
        row=self.engine().book["pending"][op]
        self.assertNotIn("read_count",row)
        self.assertIn("未读到",issue_guidance(row)[1])
        self.q.put.assert_called_once()

    def test_thumbnail_requires_correct_original(self):
        raw=encoded(pattern())
        key=md5(raw)
        row=dict(w=key,q=key)
        path=self.root/(key+".original")
        path.write_bytes(b"changed")
        self.assertIsNone(thumbnail(self.root,row))
        path.write_bytes(raw)
        self.assertEqual(thumbnail(self.root,row).width,84)


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(ui,"HOME",self.root))
        self.enterContext(patch.object(ui,"DATA",self.root/"data"))
        self.q=Fake([])
        self.q.api=Mock()
        self.q.close=Mock()
        self.w=Fake([encoded(pattern()),encoded(pattern().rotate(180))])
        self.enterContext(patch.object(ui,"QQ",return_value=self.q))
        self.enterContext(patch.object(ui,"WeChat",return_value=self.w))
        self.state=dict(id=ONLINE["id"],connection="disconnected",authenticated=False)
        self.ensure=self.enterContext(patch.object(svc,"ensure_agent",side_effect=lambda:self.state))
        def login(account,qr,tick,notice):
            qr(b"dummy")
            self.state=ONLINE
            return True
        self.sign=self.enterContext(patch.object(svc,"sign_in",side_effect=login))
        self.call=self.enterContext(patch.object(svc,"call",side_effect=lambda *a,**k:self.state))
        self.disconnect=self.enterContext(patch.object(ui,"call"))
        self.frames=[]
        self.values=("123456","7690","private-test-value",False)

    def run_task(self,mode):
        def send(event):
            if event[0]=="choose":event[-1].put_nowait((0,))
            if event[0]=="qr":self.frames.append(event[1])
        return ui.run_sync(mode,self.values,send,threading.Event())

    def test_preview_picker_and_two_batches_one_login(self):
        self.assertEqual(self.run_task("preview-both")["qq"],2)
        self.assertEqual(self.run_task("select-qq")["chosen"],1)
        self.assertEqual(self.run_task("select-qq")["chosen"],1)
        self.assertEqual(self.run_task("both")["qq"],0)
        self.assertEqual(len(self.q.sent),2)
        self.assertEqual(self.frames,[b"dummy"])
        self.sign.assert_called_once()
        self.disconnect.assert_not_called()
        for path in self.root.rglob("*.json"):
            self.assertNotIn(self.values[2],path.read_text(encoding="utf-8"))

    def test_connection_error_never_starts_qr(self):
        self.state=OFFLINE
        self.call.side_effect=StopSync("network")
        with self.assertRaisesRegex(svc.LoginError,"网络"):self.run_task("preview")
        self.sign.assert_not_called()

    def test_bound_disconnected_without_identity_first_restores(self):
        self.run_task("preview")
        self.state=dict(id=ONLINE["id"],connection="disconnected",authenticated=False)
        self.call.side_effect=[{},ONLINE]
        self.run_task("preview")
        self.assertEqual(self.frames,[b"dummy"])

    def test_old_pending_record_can_be_checked_without_wechat(self):
        pair=sha(b"synthetic")
        dest=md5(b"ok")
        save(self.root/"local.json",dict(qq=self.values[0],pair=pair))
        save(self.root/pair/"sync.json",dict(order={},pairs=[],pending={
            "old":dict(target="qq",q=dest,w=dest,dest=dest)}))
        self.q.order.append(dest)
        self.assertEqual(self.run_task("resolve:check:old")["recovery"],"present")
        self.ensure.assert_not_called()
        self.assertFalse(self.q.sent)
        self.assertFalse(load(self.root/pair/"sync.json")["pending"])

    def test_late_match_on_retry_avoids_qr_and_write(self):
        pair=sha(b"synthetic")
        dest=md5(b"ok")
        save(self.root/"local.json",dict(qq=self.values[0],pair=pair))
        save(self.root/pair/"sync.json",dict(order={},pairs=[],pending={
            "op":dict(target="qq",q=dest,w=dest,dest=dest)}))
        self.q.order.append(dest)
        self.assertEqual(self.run_task("resolve:retry:op")["recovery"],"present")
        self.ensure.assert_not_called()
        self.assertFalse(self.q.sent)

    def test_saved_progress_and_retry_confirmation_on_reopen(self):
        import tkinter as tk
        pair=sha(b"synthetic")
        data=encoded(pattern())
        dest=md5(data)
        save(self.root/"local.json",dict(qq=self.values[0],pair=pair))
        save(self.root/pair/"sync.json",dict(order={},pairs=[],pending={
            "op":dict(target="qq",q=dest,w=dest,dest=dest,completed=187)}))
        media=ui.DATA/pair
        media.mkdir(parents=True)
        (media/(dest+".original")).write_bytes(data)
        root=tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app=ui.App(root)
        app.token.set("test")
        app.save_settings()
        app.queue_button.invoke()
        self.assertEqual(app.stats[0][0]["text"],"187")
        def labels(widget):
            for child in widget.winfo_children():
                if isinstance(child,tk.Label):yield child
                yield from labels(child)
        controls={b["text"]:b for b in labels(app.issue_panel)}
        self.assertTrue(any("123456" in t and "收藏" in t for t in controls))
        self.assertIn("重新核对",controls)
        self.assertNotIn("加载缩略图",controls)
        with patch.object(app,"start") as start,patch.object(ui.messagebox,"askyesno",side_effect=[False,True]):
            controls["仅重试这张"].invoke()
            start.assert_not_called()
            controls["仅重试这张"].invoke()
            start.assert_called_once_with("resolve:retry:op")


class WeQOutcomeTests(unittest.TestCase):
    def test_failed_job_remains_failed_despite_catalog_timeout(self):
        from contextlib import nullcontext
        from test_weq import original
        from weq import WeQFavorites
        item=original(1,b"demo")
        api=Mock()
        api.stage_archive.return_value=nullcontext("demo.zip")
        api.rpc.side_effect=[None,dict(phase="ready",token="a"*8+"-aaaa-4aaa-aaaa-"+"a"*12,
            items=[dict(key="item-1",position=1,disposition="ready",byteLength=4)]),{},{}]
        api.binding={}
        api.wait_for_import.return_value=dict(result=dict(items=[dict(key="item-1",state="failed")]))
        api.catalog.side_effect=WeQError("timeout")
        result={}
        WeQFavorites.submit(api,[item],result,1)
        self.assertEqual(result[item.id],"not_imported")
