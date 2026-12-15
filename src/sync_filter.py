"""Build an account-scoped visual comparison index for a pair of live catalogs."""
from collections import defaultdict
from pathlib import Path
import os
import re
import struct
import uuid
import zlib

from PIL import Image
from visual_match import Signature, fingerprint, same_picture


def identities(pairs):
    """Transitive closure only for byte identities and recorded conversions, never fuzzy hits."""
    parent = {}
    def find(k):
        while k in parent:
            k = parent[k]
        return k
    for a,b in pairs:
        x,y=find(a),find(b)
        if x!=y:
            parent[y]=x
    return find


def known_pictures(root,history):
    """Use checksum-validated, already exported originals before fetching anything."""
    if not history:
        return {}
    locations={}
    for key, (digest,name,expected) in history.get("files",{}).items():
        if re.fullmatch(r'w\d+\.(?:gif|png|jpg|webp)', name):
            locations[digest]=(root/"data/exports/微信收藏-全量-可导入"/name,expected)
    from tunnel_core import load
    folder=root/"data/exports/QQ表情-微信待添加"
    prior=root/"work/agent-wechat-sticker-pilot/full-qq-to-wechat/plan.json"
    for item in load(prior,[]):
        if re.fullmatch(r'q\d+\.(?:gif|png|jpg|webp)',item["name"]):
            locations[item["md5"]]=(folder/item["name"],item["sha"])
    return locations


class VisualFilter:
    def __init__(self,engine,qq,wx,pairs):
        from tunnel_core import ROOT
        self.engine=engine
        self.root=identities(pairs)
        self.members=defaultdict(list)
        self.cache={}
        self.missing=set()
        self.scanned=0
        for service, ids in ((engine.q,qq),(engine.w,wx)):
            for key in ids:
                self.members[self.root(key)].append((service,key))
        self.local=defaultdict(list)
        for key,(path,digest) in known_pictures(ROOT,engine.history).items():
            self.local[self.root(key)].append((key,path,digest))
        base=getattr(engine.q,"folder",None)
        self.folder=Path(base)/"visual-v1" if base else None
        if self.folder:
            self.folder.mkdir(parents=True,exist_ok=True)

    def get(self,key):
        from tunnel_core import Missing, md5, sha, require
        k=self.root(key)
        if k in self.cache:
            return self.cache[k]
        self.engine.tick()
        self.scanned+=1
        if self.scanned==1 or self.scanned%20==0:
            self.engine.report(f"比对图片和动图  ·  {self.scanned} / {len(self.members)}")
        path=self.folder/(k+".sig") if self.folder and re.fullmatch(r'[a-f0-9]{32}',k) else None
        if path and path.is_file():
            try:
                if path.stat().st_size<=26*1024*1024:
                    self.cache[k]=Signature.unpack(path.read_bytes())
                    return self.cache[k]
            except (OSError,ValueError,zlib.error,struct.error):
                pass
        sig=None
        for digest,f,expected in self.local.get(k,[]):
            if not f.is_file() or f.is_symlink() or f.stat().st_size>20*1024*1024:
                continue
            try:
                data=f.read_bytes()
                if md5(data)==digest and sha(data)==expected:
                    sig=fingerprint(data)
                    if sig:break
            except (OSError,ValueError,Image.DecompressionBombError):
                continue
        if not sig:
            for service,source in self.members[k]:
                try:
                    data=service.read(source)
                    require(md5(data)==source or (service is self.engine.w and
                            hasattr(service,"verified") and service.verified(source,data)),
                            "比对时原图校验失败，未提交表情。")
                    if data.startswith(b"wxgf"):
                        _,picture=self.engine.q.prepare(data)
                        data=picture.data
                    sig=fingerprint(data)
                    if sig:break
                except (Missing,OSError,ValueError,Image.DecompressionBombError):
                    continue
        if not sig:
            self.missing.add(k)
        elif path:
            tmp=path.with_suffix("."+uuid.uuid4().hex+".tmp")
            tmp.write_bytes(sig.pack())
            os.replace(tmp,path)
        self.cache[k]=sig
        return sig

    def reduce(self,batch,target,side):
        """Retain the frontmost representative in source order, before reversing for insertion."""
        if not batch:
            return []
        kept=[]
        destinations={}
        for key in target:
            destinations.setdefault(self.root(key),key)
        existing=[(key,self.get(key)) for key in destinations.values()]
        for source in batch:
            self.engine.tick()
            sig=self.get(source)
            duplicate=None
            for scope,candidates in (("target",existing),("batch",kept)):
                duplicate=next((key for key,other in candidates if
                                self.root(source)==self.root(key) or same_picture(sig,other)),None)
                if duplicate is not None:
                    self.engine.matches.append(dict(target=side,source=source,matched=duplicate,scope=scope))
                    break
            if duplicate is None:
                kept.append((source,sig))
        return [k for k,sig in kept]

