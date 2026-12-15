"""No client connections, and no writes outside disposable test folders."""
import queue
import threading
import tkinter as tk
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch, Mock

import sticker_sync as ui
from sticker_capacity import limits, manage_collection, Plan, Tile
from space_review import SpaceReview
from tunnel_core import Engine, StopSync, Paused, md5, sha, save, load
from test_duplicate_cleanup import Service
from test_profiles_selection import picture
from visual_match import fingerprint
from qq_recovery import resolve


class Store(Service):
    def remove_selected(self,key,identifier,op):
        if identifier is not None:assert self.ids[key]==identifier
        self.order.remove(key)
        self.removed.append(key)

    def put(self,raw,op):
        super().put(raw,op)
        self.ids[md5(raw)]="id-"+md5(raw)


class Capacity(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(TemporaryDirectory()))
        self.q=Store([picture("red"),picture("green")],self.home/"media")
        self.w=Store([picture("blue"),picture("yellow")],self.home/"media")
        self.path=self.home/"book"
        self.e=self.engine()
        self.e.limits={"wx":2,"qq":2}

    def engine(self):
        return Engine(self.q,self.w,self.path,lambda *a:None,lambda:False)

    def unchanged(self):
        self.assertFalse(self.q.sent or self.w.sent or self.q.removed or self.w.removed)

    def test_limits_are_local(self):
        self.assertEqual(limits({}),{"qq":500,"wx":999})
        self.assertEqual(limits(dict(svip=True,wx_limit=700)),{"qq":1000,"wx":700})
        self.assertEqual(limits(dict(svip="true"))["qq"],500)
        with self.assertRaises(StopSync):limits(dict(wx_limit=True))

    def test_ordinary_and_svip_accept_the_last_slot_and_stop_at_limit(self):
        from sticker_capacity import ensure_room
        for svip,maximum in ((False,500),(True,1000)):
            self.e.limits=limits({"svip":svip})
            ensure_room(self.e,"qq",maximum-1)
            with self.assertRaises(StopSync):ensure_room(self.e,"qq",maximum)
            with self.assertRaises(StopSync):ensure_room(self.e,"qq",1024)
        self.unchanged()

    def test_user_pause_during_batch_does_not_run_other_deletions(self):
        original=self.q.remove_selected
        cancel=threading.Event()
        self.e.cancelled=cancel.is_set
        def pause(*args):
            original(*args)
            cancel.set()
        self.q.remove_selected=pause
        self.e.review_space=lambda plan:(0,1)
        with self.assertRaises(Paused):manage_collection(self.e,"qq")
        self.assertEqual(len(self.q.removed),1)
        self.assertIn(self.q.removed[0],self.engine().book["discarded"]["qq"])
        self.assertFalse(self.q.sent or self.w.sent)

    def test_manage_bound_wechat_never_contacts_weq(self):
        pair=sha(b"123456|wx")
        save(self.home/"local.json",dict(qq="123456",pair=pair,wx_identity=sha(b"wx")))
        def event(msg):
            if msg[0]=="space":msg[-1].put_nowait((0,))
        with patch.object(ui,"HOME",self.home),patch.object(ui,"DATA",self.home/"media"),patch.object(ui,"QQ") as qq,patch.object(ui,"WeChat",return_value=self.w),patch.object(ui,"connect",return_value="wx"):
            result=ui.run_sync("manage-wx",("123456","7690","",False),event,threading.Event())
            qq.assert_not_called()
        self.assertEqual(result["removed"]["wx"],1)
        self.assertEqual(self.w.removed,[md5(picture("yellow"))])

    def test_standalone_oldest_first_backup_and_suppression(self):
        self.w=Store([picture("green")],self.home/"media")
        expected=self.q.order[::-1]
        def choose(plan):
            self.assertEqual([t.key for t in plan.tiles],expected)
            self.assertTrue(all(t.picture for t in plan.tiles))
            return (0,)
        self.e.review_space=choose
        result=manage_collection(self.e,"qq")
        self.assertEqual(result["left"],1)
        self.assertEqual(self.q.removed,expected[:1])
        self.assertEqual(next((self.home/"media/removal-backups").glob("*/*.original")).read_bytes(),picture("green"))
        self.assertEqual(self.engine().run("preview-qq")["qq"],0)
        self.assertEqual(self.engine().run("select-qq",lambda *a:(0,))["qq"],1)

    def test_backup_every_image_before_first_write(self):
        def choose(plan):
            self.q.unavailable.add(plan.tiles[1].key)
            return (0,1)
        self.e.review_space=choose
        with self.assertRaisesRegex(StopSync,"备份"):manage_collection(self.e,"qq")
        self.unchanged()

    def test_ambiguous_or_changed_identifier(self):
        def choose(plan):
            self.q.ids[self.q.order[-1]]="replacement"
            return (0,)
        self.e.review_space=choose
        with self.assertRaisesRegex(StopSync,"条目"):manage_collection(self.e,"qq")
        self.unchanged()
        self.w.ambiguous=True
        self.e.review_space=lambda plan:(0,)
        with self.assertRaises(StopSync):manage_collection(self.e,"wx")
        self.unchanged()

    def test_combined_capacity_review_excludes_source_and_deletes_only_approved(self):
        old=self.q.order[-1]
        def choose(plan):
            self.unchanged()
            self.assertEqual(plan.sides,("qq","wx"))
            self.assertEqual([t.key for t in plan.tiles[:4]],self.q.order[::-1]+self.w.order[::-1])
            # Both oldest originals are removed. Neither is then copied to the opposite account.
            self.assertEqual(plan.evaluate((0,4))[2],{"wx":0,"qq":0})
            return (0,4)
        self.e.review_space=choose
        result=self.e.run("both")
        self.assertEqual(result["removed"],{"qq":1,"wx":1})
        self.assertEqual(result["omitted"],2)
        self.assertEqual(self.q.removed,[old])
        self.assertEqual(self.q.sent,[picture("blue")])
        self.assertEqual(self.w.sent,[picture("red")])

    def test_exclusion_only_keeps_originals_and_is_not_permanent(self):
        self.e.review_space=lambda plan:(2,3)
        result=self.e.run("qq")
        self.assertEqual(result["omitted"],2)
        self.unchanged()
        self.assertEqual(self.engine().run("preview-qq")["qq"],2)

    def test_no_forced_deletion_when_already_over(self):
        self.e.limits["qq"]=1
        self.e.review_space=lambda plan:(2,3)
        self.e.run("qq")
        self.unchanged()

    def test_cancel_insufficient_selection_and_invalid_input(self):
        for selection in ((),None,(0,),(True,),(0,0),(-1,),(9,),[0,1]):
            self.e.review_space=lambda plan:selection
            with self.assertRaises(StopSync):self.e.run("both")
            self.unchanged()

    def test_wx_overflow_cancellation_precedes_qq_writes(self):
        self.e.limits["qq"]=10
        def cancel(plan):
            self.assertEqual(plan.sides,("wx",))
            return ()
        self.e.review_space=cancel
        with self.assertRaises(Paused):self.e.run("both")
        self.unchanged()

    def test_selection_and_resume_preflight(self):
        self.e.review_space=Mock(return_value=())
        with self.assertRaises(Paused):self.e.run("select-qq",lambda *a:(0,))
        self.assertEqual(len(self.e.review_space.call_args.args[0].sources["qq"]),1)
        self.e.book["resumable"]={"old":{"qq":self.w.order[:1],"wx":[]}}
        with self.assertRaises(Paused):self.e.run("both",resume="old")
        self.assertIn("old",self.e.book["resumable"])
        self.unchanged()

    def test_retry_preflight_preserves_pending_and_remaining(self):
        source=self.w.order[0]
        self.e.book["pending"]["x"]=dict(target="qq",w=source,q=source,dest=source,
                                          remaining={"qq":self.w.order[1:],"wx":[]})
        self.e.review_space=lambda plan:(2,)
        with patch("qq_recovery.time.sleep"):
            result=resolve(self.e,"x","retry")
            self.assertEqual(result["recovery"],"deferred")
            self.assertIn("x",self.e.book["pending"])
            self.unchanged()
            self.e.review_space=lambda plan:(0,)
            self.assertEqual(resolve(self.e,"x","retry")["recovery"],"added")
        self.assertEqual(self.q.sent,[picture("blue")])
        self.assertEqual(self.e.book["resumable"]["x"]["qq"],self.w.order[1:])

    def test_readback_failure_stops_all_remaining_writes(self):
        self.e.review_space=lambda plan:(0,1)
        self.q.remove_selected=Mock()
        with self.assertRaisesRegex(StopSync,"未确认"):self.e.run("qq")
        self.q.remove_selected.assert_called_once()
        self.unchanged()
        journal=load(next((self.path/"removals").glob("*.json")))
        self.assertEqual([i["state"] for i in journal["events"]],["pending","prepared"])

    def test_unavailable_original_and_changed_order_fail_closed(self):
        self.q.unavailable.add(self.q.order[-1])
        self.e.review_space=lambda plan:(0,)
        with self.assertRaises(StopSync):manage_collection(self.e,"qq")
        def choose(plan):
            self.q.order.reverse()
            return (1,)
        self.e.review_space=choose
        with self.assertRaises(StopSync):manage_collection(self.e,"qq")
        self.unchanged()

    def test_preview_never_opens_delete_page_and_reports_free_space(self):
        self.e.review_space=Mock()
        self.assertEqual(self.e.run("preview-both")["free"],{"qq":0,"wx":0})
        self.e.review_space.assert_not_called()
        self.unchanged()

    def test_exact_fit_needs_no_review(self):
        self.e.limits["qq"]=4
        self.e.review_space=Mock()
        self.assertEqual(self.e.run("qq")["qq"],2)
        self.e.review_space.assert_not_called()

    def test_manage_bound_qq_does_not_request_wechat(self):
        pair=sha(b"acct")
        save(self.home/"local.json",dict(qq="123456",pair=pair))
        self.q.api=Mock()
        self.q.close=Mock()
        def event(msg):
            if msg[0]=="space":msg[-1].put_nowait(())
        with patch.object(ui,"HOME",self.home),patch.object(ui,"DATA",self.home/"media"),patch.object(ui,"QQ",return_value=self.q),patch.object(ui,"connect") as login:
            with self.assertRaises(Paused):ui.run_sync("manage-qq",("123456","7690","dummy",False),event,threading.Event())
            login.assert_not_called()
        self.unchanged()


class Window(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(ui,"HOME",self.home))
        self.root=tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.app=ui.App(self.root)
        self.app.account.set("123456")

    def test_profile_defaults_and_validation(self):
        app=self.app
        self.assertFalse(app.svip.get())
        app.svip.set(True)
        app.wx_limit.set("815")
        app.save_settings()
        prefs=load(self.home/"preferences.json")
        self.assertEqual(limits(prefs),dict(qq=1000,wx=815))
        app.restore_settings({}, {})
        self.assertFalse(app.svip.get())
        self.assertEqual(app.wx_limit.get(),"999")
        app.restore_settings(prefs,{})
        app.wx_limit.set("0")
        with patch.object(ui.messagebox,"showerror") as error:
            app.save_settings()
            error.assert_called_once()
        self.assertEqual(load(self.home/"preferences.json"),prefs)

    def test_explicit_confirmation_only(self):
        pic=fingerprint(picture("red"))
        plan=Plan(("qq",),(Tile("qq","old",True,pic),),{"wx":0,"qq":1},{"wx":(),"qq":()},limits({}),True)
        reply=queue.Queue()
        v=SpaceReview(self.app,plan,reply)
        self.app.review=v
        self.assertFalse(v.selected)
        v.selected={0}
        v.refresh()
        with patch.object(ui.messagebox,"askyesno",side_effect=[False,True]) as dialog:
            v.submit.invoke()
            self.assertTrue(reply.empty())
            self.assertEqual(dialog.call_args.kwargs["default"],"no")
            v.submit.invoke()
            self.assertEqual(reply.get_nowait(),(0,))

    def test_exclude_all_clears_this_platform_deletion_and_keeps_other_side(self):
        sig=fingerprint(picture("red"))
        tiles=tuple(Tile(s,k,existing,sig) for s,k,existing in [
            ("qq","a",True),("qq","b",False),("wx","c",True),("wx","d",False)])
        plan=Plan(("qq","wx"),tiles,dict(qq=1,wx=1),dict(qq=("b",),wx=("d",)),dict(qq=1,wx=1),False)
        reply=queue.Queue()
        v=SpaceReview(self.app,plan,reply)
        self.app.review=v
        v.selected={0,2}
        v.omit_all()
        self.assertEqual(v.selected,{1,2})
        v.switch("wx")
        self.assertEqual(v.selected,{1,2})
        self.assertEqual(v.need,dict(qq=0,wx=0))
        v.cancel()
        self.assertEqual(reply.get_nowait(),())

    def test_sticky_counts_react_to_drops_omissions_filter_and_overselection(self):
        pic=fingerprint(picture("red"))
        rows=tuple(Tile("qq",str(i),i<4,pic) for i in range(6))
        plan=Plan(("qq",),rows,dict(qq=4,wx=0),dict(qq=("4","5"),wx=()),dict(qq=3,wx=999),False)
        v=SpaceReview(self.app,plan,queue.Queue())
        def verify(total,marked,left,exclude):
            self.assertEqual(v.required_label["text"],f"需删除总数  {total} 张")
            self.assertEqual(v.marked_label["text"],f"已勾选删除  {marked} 张")
            self.assertEqual(v.left_label["text"],f"还需删除  {left} 张")
            self.assertEqual(v.omit_label["text"],f"已勾选排除  {exclude} 张")
        verify(3,0,3,0)
        v.selected={0,4}
        v.refresh()
        verify(2,1,1,1)
        self.assertEqual(v.meter["value"],50)
        v.filter()
        verify(2,1,1,1)
        v.selected.update([1,2])
        v.refresh()
        verify(2,3,0,1)
        self.assertEqual(v.meter["value"],100)
        v.clear()
        verify(3,0,3,0)
        v.omit_all()
        verify(0,0,0,2)
        v.cancel()

    def test_hide_protected_keeps_counts_order_and_selection(self):
        pic=fingerprint(picture("red"))
        rows=tuple(Tile("qq",str(i),True,pic if i%2 else None) for i in range(4))
        plan=Plan(("qq",),rows,dict(qq=4,wx=0),dict(qq=(),wx=()),dict(qq=2,wx=999),True)
        v=SpaceReview(self.app,plan,queue.Queue())
        v.selected={3}
        v.toggle_missing()
        self.assertEqual(v.indices,[1,3])
        self.assertEqual(v.left_label["text"],"还需删除  1 张")
        v.filter()
        self.assertEqual(v.indices,[3])
        v.clear()
        self.assertEqual(v.indices,[1,3])
        v.toggle_missing()
        self.assertEqual(v.indices,[0,1,2,3])
        self.assertEqual(v.required_label["text"],"需删除总数  2 张")
        v.cancel()

    def test_standalone_counts_allow_partial_deletion(self):
        rows=tuple(Tile("qq",str(i),True,fingerprint(picture("red"))) for i in range(4))
        plan=Plan(("qq",),rows,dict(qq=4,wx=0),dict(qq=(),wx=()),dict(qq=2,wx=999),True)
        v=SpaceReview(self.app,plan,queue.Queue())
        v.selected={0}
        v.refresh()
        self.assertEqual(v.required_label["text"],"需删除总数  2 张")
        self.assertEqual(v.left_label["text"],"还需删除  1 张")
        self.assertEqual(v.submit["state"],"normal")
        v.cancel()
