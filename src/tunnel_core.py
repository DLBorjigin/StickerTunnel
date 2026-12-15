"""Two frozen catalogs, add-only transfer, persistent identity crosswalk."""
from pathlib import Path
from collections import Counter
import hashlib
import json
import os
import time
import uuid
from sync_filter import VisualFilter, identities

import sys

ROOT = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
HOME = ROOT / "work" / "sync"
DATA = ROOT / "data" / "sync"


class StopSync(Exception):
    pass


class Missing(Exception):
    """An individual image was unavailable or not supported."""


class Paused(StopSync):
    pass


def require(ok, message):
    if not ok:
        raise StopSync(message)


def md5(data):
    return hashlib.md5(data).hexdigest()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def load(path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8-sig"))


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix("." + uuid.uuid4().hex + ".part")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def catalog(values):
    result = list(values)
    require(len(result) == len(set(result)), "收藏清单里有重复标识，已暂停，未删除任何收藏。")
    return result


def delta(qq, wx, pairs):
    """Input lists are in picker order. Never return a newly written file to its origin."""
    identity=identities(pairs)
    qs,ws={identity(q) for q in qq},{identity(w) for w in wx}
    return [q for q in qq if identity(q) not in ws], [w for w in wx if identity(w) not in qs]


def corrected_order(current, group, wanted):
    """Sort only the specified historical positions. Leave unrelated positions alone."""
    members = set(group).intersection(current)
    new = [k for k in wanted if k in members]
    require(set(new) == members and len(new) == len(members), "历史顺序不完整，暂停整理。")
    it = iter(new)
    return [next(it) if item in members else item for item in current]


def arrange(service, current, wanted, allowed, tick):
    require(set(current)==set(wanted) and len(current)==len(wanted), "收藏变动，请重新检查。")
    if current==wanted:
        return
    # Only move managed IDs. A gap of unrelated items stays in its original order.
    for index, key in enumerate(wanted):
        if current[index] == key:
            continue
        if key not in allowed:
            while current[index] != key:
                other = current[index]
                require(other in allowed, "有其他收藏变化，请重新检查。")
                at = current.index(key)
                tick()
                prior=current.index(key)
                current = service.move(other, at, current)
                require(current.index(key)<prior,"没有读到位置变化，暂停整理。")
            continue
        tick()
        current = service.move(key, index, current)
        require(current[index] == key, "无法核实表情位置，已暂停。")
    require(current==wanted, "顺序未通过核验，请重新检查。")


class Engine:
    def __init__(self, qq, wx, folder, notify, cancelled, history=None):
        self.q, self.w = qq, wx
        self.folder = folder
        self.notify = notify
        self.cancelled = cancelled
        self.path = folder / "sync.json"
        self.book = load(self.path, {"pairs": [], "pending": {}, "order": {}})
        discarded=load(folder/"discarded.json",self.book.get("discarded",{}))
        if discarded:
            self.book["discarded"]=discarded
            for side,keys in discarded.items():
                if side in self.book["order"]:
                    self.book["order"][side]=[k for k in self.book["order"][side] if k not in keys]
        self.history = history or {}
        self.done = 0
        self.total = 0
        self.added = Counter()
        self.skips = []
        self.matches = []
        self.selection_order = None
        self.held = {"qq":set(), "wx":set()}
        from sticker_capacity import limits
        self.limits=limits({})
        self.review_space=None

    def checkpoint(self):
        save(self.path, self.book)

    def tick(self):
        if self.cancelled():
            raise Paused("已暂停。已核验的记录已保留，下次同步会重新查重。")

    def report(self, message):
        self.notify(message, self.done, self.total, dict(self.added))

    def bind(self, q, w):
        if [q,w] not in self.book["pairs"]:
            self.book["pairs"].append([q,w])

    def history_pairs(self, q, w):
        h = self.history
        if not h:
            return []
        # Never apply a previous account's private order to a new pair.
        require(h["pair"] == self.folder.name, "历史记录与当前账号不匹配。")
        return h["pairs"]

    def repair(self, qq, wx):
        require(self.history, "这一对账号没有上次的导入记录。")
        for key, values, service in (("wx",wx,self.w),("qq",qq,self.q)):
            original = self.history[key]
            wanted = corrected_order(values, original, original)
            self.total += sum(a!=b for a,b in zip(values,wanted))
        save(self.folder / ("before-order-"+uuid.uuid4().hex+".json"), {"wx":wx,"qq":qq})
        for key, values, service in (("wx",wx,self.w),("qq",qq,self.q)):
            group = self.history[key]
            desired = corrected_order(values, group, group)
            def step():
                self.tick()
                self.done += 1
                self.report("正在核对并整理"+service.name+"旧批次顺序")
            arrange(service, values, desired, set(group), step)
            require(service.list()==desired,"最终位置与预期不一致，请重新核对。")
        self.report("旧批次顺序已核对，其他表情的位置保持不变。")
        return {"repair":True}

    def recover(self, qq, wx, dry):
        for key, p in list(self.book["pending"].items()):
            target = wx if p["target"]=="wx" else qq
            if p["target"]=="qq":
                self.held["qq"].add(p["w"])
                if not dry:
                    from qq_recovery import _finish
                    if p["dest"] in target:_finish(self,key)
                    elif p["dest"] in self.book["order"].get("qq",[]):
                        self.book["order"]["qq"].remove(p["dest"])
                        self.checkpoint()
                continue
            if p["dest"] in target:
                if not dry:
                    self.bind(p["q"],p["w"])
                    del self.book["pending"][key]
                    self.checkpoint()
            elif not dry:
                which=p["target"]
                source=p["q"] if which=="wx" else p["w"]
                self.held[which].add(source)
                self.skips.append(dict(target=which,source=source,reason="上次未确认，本次不重复提交"))
                self.book["order"][which]=[k for k in self.book["order"].get(which,[]) if k!=p["dest"]]
                self.checkpoint()

    def run(self, mode, choose=None, resume=None):
        self.held["qq"].update(self.book.get("manual_holds",{}))
        selecting=mode.startswith("select-")
        require(mode in ("both","wx","qq","repair","preview","preview-both","preview-qq","preview-wx",
                         "select-both","select-qq","select-wx"),"未知同步操作。")
        require(not selecting or callable(choose),"请先选择要同步的表情。")
        self.report("正在读取两端最新收藏")
        qq, wx = catalog(self.q.list()), catalog(self.w.list(True))
        previous = self.history_pairs(qq, wx)
        dry=mode.startswith("preview")
        self.recover(qq, wx, dry or selecting)
        if mode=="repair":
            return self.repair(qq,wx)
        # Honor a confirmed cleanup only while the chosen original is still there.
        cleaned=self.book.get("cleaned",{})
        for side,target in (("qq",qq),("wx",wx)):
            for removed,entry in cleaned.get(side,{}).items():
                if entry["keep"] in target and removed not in target:
                    self.held[side].add(entry["source"])
        pairs = previous + self.book["pairs"]
        to_w, to_q = delta(qq,wx,pairs)
        # A user deletion must not bounce back in the next automatic sync.
        # An explicit picker selection can intentionally add it back.
        if not selecting:
            root=identities(pairs)
            for side,keys in self.book.get("discarded",{}).items():
                removed={root(k) for k in keys}
                self.held[side].update(k for k in (wx if side=="qq" else qq) if root(k) in removed)
        if mode.endswith("qq"):to_w=[]
        if mode.endswith("wx"):to_q=[]
        to_w=[k for k in to_w if k not in self.held["wx"]]
        to_q=[k for k in to_q if k not in self.held["qq"]]
        if resume is not None:
            saved=self.book.get("resumable",{}).get(resume)
            require(saved and mode=="both","未找到这次待继续的任务。")
            to_w=[v for v in to_w if v in saved["wx"]]
            to_q=[v for v in to_q if v in saved["qq"]]
        raw_count=len(to_w)+len(to_q)
        comparison=VisualFilter(self,qq,wx,pairs)
        to_w=comparison.reduce(to_w,wx,"wx")
        to_q=comparison.reduce(to_q,qq,"qq")
        self.total=len(to_w)+len(to_q)
        audit=dict(before=raw_count,after=self.total,matches=self.matches,unavailable=sorted(comparison.missing))
        save(self.folder/"visual-check.json",audit)
        extra={"visual":len(self.matches),"unavailable":len(comparison.missing)}
        self.report(f"微信待补 {len(to_w)} 张，QQ 待补 {len(to_q)} 张")
        if dry:
            return dict(preview=True,wx=len(to_w),qq=len(to_q),
                        free={"qq":max(0,self.limits["qq"]-len(qq)),"wx":max(0,self.limits["wx"]-len(wx))},**extra)
        if selecting:
            rows=[]
            for target,items in (("qq",to_q),("wx",to_w)):
                for source in items:
                    pic=comparison.get(source)
                    if pic is not None:
                        rows.append((target,source,pic))
            hidden=self.total-len(rows)
            summary=dict(selection=True,hidden=hidden,eligible=len(rows),**extra)
            if not rows:
                return dict(summary,qq=0,wx=0,preview=True)
            self.tick()
            self.report("等待勾选，尚未同步任何表情")
            approved=choose(tuple(rows),hidden)
            if not approved:
                return dict(summary,cancelled=True,qq=0,wx=0)
            require(type(approved) is tuple and all(type(i) is int and 0<=i<len(rows) for i in approved)
                    and len(set(approved))==len(approved),"所选表情无效，已停止。")
            selected={(rows[i][0],rows[i][1]) for i in approved}
            self.tick()
            self.report("正在重新核对两端账号和收藏")
            require(catalog(self.q.list(True))==qq and catalog(self.w.list(True))==wx,
                    "选择期间收藏或顺序已变化，请重新选择。")
            self.tick()
            self.recover(qq,wx,False)
            to_q=[k for k in to_q if ("qq",k) in selected and k not in self.held["qq"]]
            to_w=[k for k in to_w if ("wx",k) in selected and k not in self.held["wx"]]
            self.total=len(to_q)+len(to_w)
            extra.update(selection=True,hidden=hidden,chosen=len(selected))
        self.prepared={}
        if to_w and to_q:
            # A photo can already exist as a single-frame GIF in WeChat. Compare
            # both identities before the other direction can echo that GIF into QQ.
            for i,source in enumerate(to_w,1):
                self.tick()
                self.report(f"检查转换后的重复项  ·  {i} / {len(to_w)}")
                try:
                    data=self.q.read(source)
                    require(md5(data)==source,"QQ 原图校验失败，已暂停。")
                    dest,artifact=self.w.prepare(data)
                    if dest in wx:
                        self.bind(source,dest)
                        self.checkpoint()
                    else:
                        self.prepared[source]=(dest,artifact)
                except Missing:
                    continue
            remaining_w,remaining_q=delta(qq,wx,previous+self.book["pairs"])
            to_w=[k for k in to_w if k in remaining_w]
            to_q=[k for k in to_q if k in remaining_q]
            self.total=len(to_w)+len(to_q)
        from sticker_capacity import review
        batches,adjustments=review(self,{"qq":qq,"wx":wx},{"qq":to_q,"wx":to_w},visual=comparison)
        to_q,to_w=list(batches["qq"]),list(batches["wx"])
        extra.update(adjustments)
        self.total=len(to_q)+len(to_w)
        # In selection mode only order the newly submitted IDs. Leave an earlier
        # interrupted batch and all unselected items alone, including after a pause.
        self.selection_order={"wx":[],"qq":[]} if selecting or resume is not None else None
        self.remaining_wx=to_w
        self.resume_key=resume
        # Keep old-to-new insertion across interruptions, including pending order checks.
        for key, batch, service, original in (("qq",to_q,self.q,qq),("wx",to_w,self.w,wx)):
            self.tick()
            self.order_check(key,service)
            self.transfer(key,batch,service,original,qq,wx,previous)
            self.order_check(key,service)
        self.report("正在核验两端收藏")
        q2,w2=self.q.list(),self.w.list(True)
        require(set(qq)<=set(q2) and set(wx)<=set(w2), "同步期间有收藏被移除，请重新核对。")
        for key, values in (("qq",q2),("wx",w2)):
            ids=self.order_ids(key)
            require([x for x in values if x in set(ids)]==ids, "部分收藏尚未同步或排序，请稍后重试。")
        if self.selection_order is not None:
            for side,ids in self.selection_order.items():
                if ids:
                    self.book["order"][side]=[k for k in self.book["order"][side] if k not in ids]
        else:
            self.book["order"]={}
        if resume is not None:self.book["resumable"].pop(resume,None)
        self.checkpoint()
        result=dict(qq=self.added["qq"],wx=self.added["wx"],skips=self.skips,
                    counts=[len(q2),len(w2)],checked=self.done,**extra)
        save(self.folder/"latest.json",result)
        return result

    def order_ids(self,key):
        if self.selection_order is not None:return self.selection_order[key]
        return self.book["order"].get(key,[])

    def order_check(self,key,service):
        ids=self.order_ids(key)
        if not ids:return
        current=service.list()
        require(set(ids)<=set(current),"上次提交的收藏没有全部读回，请先检查。")
        arrange(service,current,corrected_order(current,ids,ids),set(ids),self.tick)

    def transfer(self,key,batch,service,original,qq,wx,previous):
        current=set(original)
        for index in reversed(range(len(batch))):
            source=batch[index]
            self.tick()
            self.report(f"正在同步到{service.name}  ·  {self.done+1} / {self.total}")
            try:
                left=delta(qq,wx,previous+self.book["pairs"])
                if source not in left[0 if key=="wx" else 1]:
                    continue
                src=self.q if key=="wx" else self.w
                if key=="wx" and source in self.prepared:
                    dest,artifact=self.prepared.pop(source)
                else:
                    raw=src.read(source)
                    require(md5(raw)==source or (key=="qq" and hasattr(src,"verified") and src.verified(source,raw)), "读到的图片与源收藏不一致，已暂停。")
                    dest,artifact=service.prepare(raw)
                q,w=(source,dest) if key=="wx" else (dest,source)
                self.tick()
                actual=service.list()
                require(current==set(actual),"比对后收藏发生变化，请重新同步以避免重复。")
                current=set(actual)
                if dest in current or source in current:
                    if dest in current:self.bind(q,w)
                    self.checkpoint()
                    continue
                if key=="qq" and (dest in self.book.get("manual_holds",{}).values() or
                                  any(p["target"]=="qq" and p["dest"]==dest for p in self.book["pending"].values())):
                    self.skips.append(dict(target=key,source=source,reason="转换后的图片已跳过或待核对"))
                    continue
                from sticker_capacity import ensure_room
                ensure_room(self,key,len(current))
                operation=uuid.uuid4().hex
                self.book["pending"][operation]=dict(target=key,dest=dest,q=q,w=w)
                order=self.book["order"].setdefault(key,[])
                order.insert(0,dest)
                if self.selection_order is not None:self.selection_order[key].insert(0,dest)
                present=False
                if key=="qq":
                    from qq_recovery import put_and_verify,NeedsReview
                    pending=self.book["pending"][operation]
                    pending["remaining"]={"qq":batch[:index],"wx":self.remaining_wx}
                    try:
                        after,confirmed_new,present=put_and_verify(self,artifact,operation,current)
                    except NeedsReview:
                        if self.resume_key is not None:
                            self.book["resumable"].pop(self.resume_key,None)
                            self.checkpoint()
                        raise
                else:
                    self.checkpoint()
                    confirmed_new=service.put(artifact,operation)
                    after=service.list()
                    require(after.count(dest)==1 and current<=set(after),"本次提交结果未确认，已暂停，避免重复。")
                if present:
                    order.remove(dest)
                    if self.selection_order is not None:self.selection_order[key].remove(dest)
                if confirmed_new is True:
                    from duplicate_cleanup import remember_import
                    ident=service.ids.get(dest,"") if key=="qq" else ""
                    remember_import(self.book,key,source,dest,current,ident)
                current=set(after)
                self.bind(q,w)
                if self.book.get("discarded",{}).get(key,{}).pop(dest,None):
                    save(self.folder/"discarded.json",self.book["discarded"])
                del self.book["pending"][operation]
                self.checkpoint()
                if not present:self.added[key]+=1
            except Missing as exc:
                self.skips.append(dict(target=key,source=source,reason=str(exc)))
                self.report("已跳过一项 · "+str(exc))
            finally:
                self.done+=1
                self.report(f"已核对 {self.done} / {self.total} 张")
            if self.done%25==0:self.order_check(key,service)
            if key=="wx" and hasattr(service,"pace"):service.pace()

