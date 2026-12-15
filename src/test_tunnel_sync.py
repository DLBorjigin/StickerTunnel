from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch,Mock
from itertools import permutations
from PIL import Image
from tunnel_core import (Engine, StopSync, Paused, Missing, delta, md5, sha, load,
                         corrected_order, arrange)
from tunnel_services import QQ, WeChat, validate_move, shrink_animation
from bridge import inspect_image


class Fake:
    name="模拟"
    def __init__(self,items,convert=False):
        self.items={md5(k):k for k in items}
        self.order=list(self.items)
        self.convert=convert
        self.sent=[]
        self.lost=False
        self.unavailable=set()
        self.append=False

    def read(self,key):
        if key in self.unavailable:raise Missing("未缓存")
        return self.items[key]

    def list(self,force=False):return self.order[:]

    def prepare(self,raw):
        data=raw+b"-converted" if self.convert else raw
        return md5(data),data

    def put(self,data,key):
        self.sent.append(data)
        k=md5(data)
        self.items[k]=data
        self.order.insert(len(self.order) if self.append else 0,k)
        if self.lost:raise StopSync("lost")

    def move(self,key,index,expected):
        assert self.order==expected
        self.order.remove(key)
        self.order.insert(index,key)
        return validate_move(expected,self.list(),key,index)


class Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.q=Fake([b'q-new',b'same',b'q-mid',b'q-old'])
        self.w=Fake([b'w-new',b'same',b'w-old'],True)

    def engine(self,stopped=lambda:False,history=None):
        return Engine(self.q,self.w,self.root,lambda *args:None,stopped,history)

    def test_snapshot_order_and_no_return(self):
        result=self.engine().run('both')
        self.assertEqual((result['qq'],result['wx']),(2,3))
        self.assertEqual(self.q.sent,[b'w-old',b'w-new'])
        self.assertEqual(self.w.sent,[b'q-old-converted',b'q-mid-converted',b'q-new-converted'])
        self.assertEqual(self.w.order[:3],list(map(md5,self.w.sent[::-1])))
        again=self.engine().run("both")
        self.assertEqual((again['qq'],again['wx']),(0,0))
        self.assertEqual(len(self.q.sent),2)

    def test_single_modes(self):
        result=self.engine().run('preview-qq')
        self.assertEqual((result['preview'],result['qq'],result['wx']),(True,2,0))
        self.assertFalse(self.q.sent or self.w.sent)
        self.engine().run('wx')
        self.assertFalse(self.q.sent)
        self.assertEqual(len(self.w.sent),3)

    def test_resume_after_lost_response(self):
        self.q.lost=True
        with self.assertRaises(StopSync):self.engine().run("both")
        self.q.lost=False
        self.engine().run("both")
        self.assertEqual(self.q.sent,[b'w-old',b'w-new'])

    def test_unconfirmed_stops(self):
        put=self.w.put
        self.w.put=Mock()
        with self.assertRaises(StopSync):self.engine().run("wx")
        self.assertEqual(self.w.put.call_count,1)
        self.w.put=put
        report=self.engine().run("wx")
        self.assertEqual(len(report["skips"]),1)
        self.assertNotIn(b'q-old-converted',self.w.sent)
        self.assertEqual(len(self.w.sent),2)

    def test_pause_resume_and_put_order(self):
        with self.assertRaises(Paused):
            self.engine(lambda:len(self.w.sent)>0).run("wx")
        self.engine().run('wx')
        self.assertEqual(len(self.w.sent),3)
        self.assertEqual(self.w.order[:3],list(map(md5,self.w.sent[::-1])))

    def test_converted_duplicate(self):
        self.w=Fake([b'q-old-converted',b'same'],True)
        self.engine().run('wx')
        self.assertNotIn(b'q-old-converted',self.w.sent)
        self.assertEqual(len(self.w.sent),2)

    def test_conversion_before_opposite_direction(self):
        self.w=Fake([b'q-old-converted',b'w-only'],True)
        self.engine().run('both')
        self.assertEqual(self.q.sent,[b'w-only'])
        self.assertNotIn(b'q-old-converted',self.w.sent)
        self.assertEqual(self.engine().run("preview")["qq"],0)
        self.assertEqual(self.engine().run("preview")["wx"],0)

    def test_bad_checksum_stops(self):
        self.q.read=lambda k:b'wrong'
        with self.assertRaises(StopSync):self.engine().run("wx")
        self.assertFalse(self.w.sent)

    def test_skipped(self):
        self.q.unavailable={md5(b'q-new')}
        self.assertEqual(len(self.engine().run('wx')['skips']),1)
        self.assertEqual(len(self.w.sent),2)

    def test_append_behavior(self):
        self.q.append=True
        self.engine().run("qq")
        self.assertEqual(self.q.order[-2:],list(map(md5,[b'w-new',b'w-old'])))

    def test_history(self):
        q=self.q.order; w=self.w.order
        h=dict(qq=q[::-1],wx=w[::-1],pair=self.root.name,pairs=[])
        self.engine(history=h).run("repair")
        self.assertEqual(self.q.order,h['qq'])
        self.assertEqual(self.w.order,h['wx'])
        self.assertFalse(self.q.sent or self.w.sent)

    def test_disjoint_order(self):
        for p in permutations(range(5)):
            self.q.order=list(p)
            ids=[3,1,0]
            wanted=corrected_order(self.q.order,ids,ids)
            arrange(self.q,self.q.list(),wanted,set(ids),lambda:None)
            self.assertEqual(self.q.order,wanted)
            self.assertEqual([i for i in self.q.order if i in ids],ids)
            for n in (2,4):self.assertEqual(self.q.order.index(n),p.index(n))

    def test_agency_digest(self):
        raw=b"wxgf-alternative"
        user='fake'
        with patch('tunnel_services.call') as call:
            call.side_effect=[dict(ownUsername=user,id='account',authenticated=True,connection='online')]*2+[
                dict(id="aa",original=dict(state="available",id="asset",sha256=sha(raw),contentType='image/x-wxgf'))]
            wx=WeChat(user,self.root)
            wx.http=lambda *a:raw
            self.assertTrue(wx.verified('aa',wx.read('aa')))
            self.assertFalse(wx.verified('other',raw))

    def test_qq_read(self):
        qq=QQ('123456','7690','test',self.root,None)
        qq.api=Mock()
        qq.api.endpoint="http://127.0.0.1:7690"
        qq.api.account_route="/_weq/account/a/b"
        key=md5(b'abc')
        qq.api.rpc.return_value=[dict(emojiId='a_b_c_d_'+key,local=dict(scope='s',bucket='b',oriFile='image.gif'))]
        from contextlib import nullcontext
        qq.api.opener.open.return_value=nullcontext(BytesIO(b'abc'))
        self.assertEqual(qq.read(key),b'abc')
        self.assertIn('/_media/cemoji?',qq.api.opener.open.call_args.args[0])

    def test_duration_policy(self):
        f=self.root/'long.gif'
        imgs=[Image.new('RGB',(40,40),(0,k*20,120)) for k in range(11)]
        imgs[0].save(f,save_all=True,append_images=imgs[1:],duration=1000,loop=0)
        info=inspect_image(f)
        with self.assertRaises(Missing):shrink_animation(f,info,False)
        result=inspect_image(shrink_animation(f,info,True))
        self.assertEqual(result['frames'],11)
        self.assertEqual(result['duration_ms'],10000)
        self.assertEqual(inspect_image(f)['duration_ms'],11000)


if __name__=='__main__':unittest.main()

