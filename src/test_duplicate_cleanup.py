import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch
import tkinter as tk
from types import SimpleNamespace

from tunnel_core import Engine, load, save, md5, sha, StopSync, Paused
from duplicate_cleanup import cleanup,scan,remember_import
from test_visual_match import pattern,encoded
from test_tunnel_sync import Fake
from tunnel_services import QQ,WeChat


class Service(Fake):
    ambiguous=False
    def __init__(self,files,folder):
        super().__init__(files)
        self.folder=folder
        self.ids={k:"id-"+k for k in self.items}
        self.removed=[]

    def remove_confirmed(self,copy,keep,op):
        assert keep!=copy and keep in self.order
        self.removed.append(copy)
        self.order.remove(copy)


class CleanupTests(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        self.original=encoded(pattern())
        self.copy=encoded(pattern(),"JPEG",quality=85)
        self.a=md5(self.original)
        self.b=md5(self.copy)
        self.q=Service([self.copy,self.original],self.root)
        self.w=Service([self.copy,self.original],self.root)
        self.e=Engine(self.q,self.w,self.root,lambda *a:None,lambda:False)
        remember_import(self.e.book,"wx",self.b,self.b,[self.a])
        remember_import(self.e.book,"qq",self.b,self.b,[self.a],self.q.ids[self.b])

    def test_scan_read_only_both_sides(self):
        options,*_=scan(self.e)
        self.assertEqual([c.side for c in options],["wx","qq"])
        for row in options:
            self.assertEqual((row.keep,row.copy),(self.a,self.b))
        self.assertFalse(self.q.removed or self.w.removed)

    def test_decline(self):
        for response in (None,(),False):
            self.assertTrue(cleanup(self.e,lambda *a:response)["cancelled"])
        self.assertFalse(self.q.removed or self.w.removed)

    def test_bad_selection(self):
        for response in ((-1,), (0,0), (2,), (True,), True):
            with self.assertRaises(StopSync):cleanup(self.e,lambda *a:response)
        self.assertFalse(self.q.removed or self.w.removed)

    def test_only_selected_and_no_reimport(self):
        result=cleanup(self.e,lambda *a:(0,))
        self.assertEqual(result["removed"],1)
        self.assertEqual(self.w.removed,[self.b])
        self.assertEqual(self.w.order,[self.a])
        self.assertEqual(self.q.removed,[])
        backup,=(self.root/"cleanup-backups").glob("*/*.original")
        self.assertEqual(backup.read_bytes(),self.copy)
        log,=(self.root/"cleanup").glob("*.json")
        self.assertEqual(load(log)["events"][0]["state"],"verified")
        e=Engine(self.q,self.w,self.root,lambda *a:None,lambda:False)
        self.assertEqual(e.run('preview-wx')["wx"],0)

    def test_original_disappears_while_reviewing(self):
        def answer(*a):
            self.q.order.remove(self.a)
            return (1,)
        with self.assertRaises(StopSync):cleanup(self.e,answer)
        self.assertFalse(self.q.removed or self.w.removed)

    def test_replaced_qq_id_after_review(self):
        def answer(*a):
            self.q.ids[self.b]="replacement"
            return (1,)
        with self.assertRaises(StopSync):cleanup(self.e,answer)
        self.assertFalse(self.q.removed)

    def test_stop_when_qq_keeper_replaced_after_request(self):
        submit=self.q.remove_confirmed
        def replaced(*args):
            submit(*args)
            self.q.ids[self.a]="changed"
        self.q.remove_confirmed=replaced
        with self.assertRaises(StopSync):cleanup(self.e,lambda *a:(1,0))
        self.assertEqual(self.q.removed,[self.b])
        self.assertFalse(self.w.removed)
        self.assertFalse(self.e.book.get("cleaned"))

    def test_both_platforms_success_then_empty_scan(self):
        with patch('duplicate_cleanup.time.sleep'):
            report=cleanup(self.e,lambda *a:(0,1))
        self.assertEqual(report["removed"],2)
        self.assertEqual(self.q.order,[self.a])
        self.assertEqual(self.w.order,[self.a])
        self.assertFalse(scan(self.e)[0])
        self.assertEqual(len(list((self.root/"cleanup-backups").glob("*/*.original"))),2)

    def test_missing_original_file_skips(self):
        def answer(*a):
            self.q.unavailable.add(self.a)
            return (1,)
        report=cleanup(self.e,answer)
        self.assertEqual(report["skipped"],1)
        self.assertFalse(self.q.removed)

    def test_wrong_archive_digest_skips(self):
        self.e.book["imports"]["wx"]["imports"][self.b]["sha"]="wrong"
        report=cleanup(self.e,lambda *a:(0,))
        self.assertEqual(report["skipped"],1)
        self.assertFalse(self.w.removed)

    def test_no_receipts_no_candidates(self):
        self.e.book.pop("imports")
        self.assertEqual(cleanup(self.e,lambda *a:self.fail("No review expected"))["found"],0)
        self.assertFalse(self.q.removed or self.w.removed)

    def test_imported_only_and_multiple_keepers_excluded(self):
        remember_import(self.e.book,"wx",self.a,self.a,[])
        other=encoded(pattern(),"GIF")
        self.q.items[md5(other)]=other
        self.q.order.append(md5(other))
        self.q.ids[md5(other)]="old"
        self.e.book["imports"]["qq"]["imports"][self.b]["baseline"].append(md5(other))
        self.assertFalse(scan(self.e)[0])

    def test_pause_discards_approval(self):
        def answer(*a):
            self.e.cancelled=lambda:True
            return (0,)
        with self.assertRaises(Paused):cleanup(self.e,answer)
        self.assertFalse(self.q.removed or self.w.removed)

    def test_stop_on_lost_confirmation_and_dont_repeat(self):
        self.w.remove_confirmed=Mock()
        with self.assertRaises(StopSync):cleanup(self.e,lambda *a:(0,1))
        self.w.remove_confirmed.assert_called_once()
        self.assertFalse(self.q.removed)
        self.assertTrue(cleanup(self.e,lambda *a:())["cancelled"])
        self.w.remove_confirmed.assert_called_once()

    def test_per_account_guard(self):
        save(self.root/"cleanup-history.json",{"pair":"mismatch"})
        with self.assertRaises(StopSync):scan(self.e)

    def test_mock_service_targets(self):
        q=QQ("123456","7690","test",self.root,None)
        q.api=Mock()
        q.api.binding={}
        q.ambiguous=False
        q.ids=self.q.ids
        with patch('tunnel_services.time.sleep'):
            q.remove_confirmed(self.b,self.a,"op")
        self.assertEqual(q.api.rpc.call_args.args[1],{"action":"delete","emojiId":self.q.ids[self.b]})
        with patch.object(WeChat,"check",return_value="test"):
            w=WeChat("user",self.root)
        w.job=Mock()
        w.ambiguous=False
        w.remove_confirmed(self.b,self.a,"op")
        w.job.assert_called_once_with(["stickers","remove",self.b],"op")
        with self.assertRaises(StopSync):w.remove_confirmed(self.a,self.a,"op")

    def test_hidden_review_requires_both_steps(self):
        from cleanup_review import Review
        root=tk.Tk()
        root.withdraw()
        try:
            main=tk.Frame(root)
            main.pack()
            app=SimpleNamespace(root=root,main=main)
            reply=Mock()
            options,vis,_,counts=scan(self.e)
            view=Review(app,options,vis,counts,reply)
            root.update_idletasks()
            self.assertEqual(str(view.submit["state"]),"disabled")
            self.assertFalse(view.selected)
            view.batch("qq")
            with patch('cleanup_review.messagebox.askyesno',return_value=False) as prompt:
                view.confirm()
                self.assertEqual(prompt.call_args.kwargs["default"],"no")
            reply.put_nowait.assert_not_called()
            with patch('cleanup_review.messagebox.askyesno',return_value=True):
                view.confirm()
                view.confirm()
            reply.put_nowait.assert_called_once_with((1,))
            self.assertFalse(self.q.removed or self.w.removed)
        finally:
            root.destroy()


if __name__=='__main__':unittest.main()

