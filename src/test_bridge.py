import json
from pathlib import Path
import tempfile
import unittest
from PIL import Image
from bridge import scan, prepare, inspect_image

class BridgeTests(unittest.TestCase):
    def test_animation_copy_dedup_and_source_change(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d); src=base/'source'; src.mkdir()
            frames=[Image.new('RGBA',(20,20),c) for c in ('red','blue')]
            frames[0].save(src/'wrong.jpg',format='GIF',save_all=True,append_images=frames[1:],duration=[100,200],loop=0)
            (src/'copy.dat').write_bytes((src/'wrong.jpg').read_bytes())
            (src/'encrypted').write_bytes(b'not an image')
            m=scan(src,base/'report','qq')
            ready=next(r for r in m['items'] if r['status']=='ready')
            self.assertEqual(ready['format'],'GIF'); self.assertEqual(ready['frames'],2)
            self.assertEqual(ready['duration_ms'],300)
            self.assertEqual(sum(r['status']=='duplicate_bytes' for r in m['items']),1)
            ident=ready['id']; inv=base/'report/inventory.json'
            with self.assertRaises(ValueError): prepare(inv,[ident],'wechat',base/'reject',[])
            prepare(inv,[ident],'wechat',base/'batch',[ident])
            self.assertEqual(inspect_image(base/'batch'/f'{ident}.gif')['frames'],2)
            self.assertEqual(json.loads((base/'batch/transfer.json').read_text())['items'][0]['import_status'],'not_attempted')
            (src/ready['source_relative']).write_bytes(b'changed')
            with self.assertRaises(ValueError): prepare(inv,[ident],'wechat',base/'reject2',[ident])

    def test_no_output_inside_source_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); source=root/'source'; source.mkdir()
            with self.assertRaises(ValueError): scan(source,source/'out','qq')
            out=root/'out'; out.mkdir()
            with self.assertRaises(ValueError): scan(source,out,'qq')

    def test_traversal_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); source=root/'source'; source.mkdir()
            Image.new('RGB',(4,4),'red').save(source/'a.png')
            m=scan(source,root/'report','qq'); m['items'][0]['source_relative']='../elsewhere.png'
            inv=root/'report/inventory.json'; inv.write_text(json.dumps(m))
            with self.assertRaises(ValueError): prepare(inv,['e00001'],'wechat',root/'out',['e00001'])

if __name__=='__main__': unittest.main()
