"""Review both destinations before changing either one. No stored deletion approvals."""
from dataclasses import dataclass
import re
import uuid

from duplicate_cleanup import read_picture
from sync_filter import VisualFilter, known_pictures
from tunnel_core import ROOT, Missing, StopSync, Paused, require, catalog, md5, sha, save
from visual_match import fingerprint

LABEL = {"qq":"QQ", "wx":"微信"}
OTHER = {"qq":"wx", "wx":"qq"}


def limits(prefs):
    wx=prefs.get("wx_limit",999)
    require(type(wx) is int and 1<=wx<=9999,"请在连接设置中填写有效的微信上限。")
    return {"qq":1000 if prefs.get("svip") is True else 500,"wx":wx}


def ensure_room(engine,side,count):
    limit=engine.limits[side]
    target=engine.q if side=="qq" else engine.w
    require(not getattr(target,"ambiguous",False),"目标列表存在重复标识，无法核实容量。请刷新后再试。")
    require(count<limit,f"{LABEL[side]} 已有 {count} 张，设置上限 {limit} 张。已停止，请先管理收藏。")


@dataclass(frozen=True)
class Tile:
    side: str
    key: str
    existing: bool
    picture: object

    @property
    def selectable(self):
        return not self.existing or self.picture is not None


@dataclass
class Plan:
    sides: tuple
    tiles: tuple
    counts: dict
    sources: dict
    limits: dict
    manage: bool

    def evaluate(self,indices):
        remove={s:set() for s in LABEL}
        omit={s:set() for s in LABEL}
        for i in indices:
            row=self.tiles[i]
            (remove if row.existing else omit)[row.side].add(row.key)
        keep={}
        need={}
        for side in LABEL:
            keep[side]=[key for key in self.sources[side]
                        if key not in omit[side] and key not in remove[OTHER[side]]]
            total=self.counts[side]-len(remove[side])+len(keep[side])
            # Dropping every incoming item never forces a deletion on an overfull account.
            need[side]=max(0,total-self.limits[side]) if keep[side] else 0
        return remove,keep,need


def service(engine,side):
    return engine.q if side=="qq" else engine.w


def validate(engine,expected,qq_ids):
    for side,keys in expected.items():
        engine.tick()
        api=service(engine,side)
        actual=catalog(api.list(True))
        require(actual==keys and not getattr(api,"ambiguous",False),
                f"{LABEL[side]} 收藏或顺序有变化，已停止。请重新核对。")
        if side=="qq":
            require(all(api.ids.get(k)==qq_ids[k] for k in keys if k in qq_ids),
                    "QQ 收藏条目已变化，请重新核对。")


def backup(engine,selected,batch):
    local=known_pictures(ROOT,engine.history)
    events=[]
    for n,row in enumerate(selected,1):
        engine.tick()
        engine.report(f"正在备份原图  ·  {n} / {len(selected)}，尚未删除")
        api=service(engine,row.side)
        try:
            try:
                raw,pic=read_picture(engine,row.side,row.key,local)
            except Missing:
                # A previously imported QQ original may still be in the pair's media cache.
                cached=api.folder/(row.key+".original")
                if row.side!="qq" or not cached.is_file() or cached.is_symlink() or cached.stat().st_size>20971520:
                    raise
                raw=cached.read_bytes()
                require(md5(raw)==row.key,"备份的图片与收藏不符，未删除。")
                pic=fingerprint(raw)
            require(pic and pic.width==row.picture.width and pic.height==row.picture.height
                    and pic.frames==row.picture.frames,"图片与预览不符，未执行删除。请重新加载。")
            folder=api.folder/"removal-backups"/batch
            folder.mkdir(parents=True,exist_ok=True)
            path=folder/(row.side+"-"+row.key+".original")
            with path.open("xb") as f:f.write(raw)
            require(sha(path.read_bytes())==sha(raw),"备份核验失败，未删除。")
        except (Missing,OSError,ValueError):
            raise StopSync(f"无法备份{LABEL[row.side]}图片 {row.key[:10]}，整批未删除。请检查原图或磁盘空间。") from None
        events.append(dict(side=row.side,key=row.key,sha256=sha(raw),state="prepared"))
    return events


def remove_selected(engine,selected,expected,ids):
    if not selected:return
    batch=uuid.uuid4().hex
    path=engine.folder/"removals"/(batch+".json")
    journal=dict(pair=engine.folder.name,events=backup(engine,selected,batch))
    save(path,journal)
    validate(engine,expected,ids)
    for i,event in enumerate(journal["events"],1):
        side,key=event["side"],event["key"]
        api=service(engine,side)
        engine.tick()
        if i>1:validate(engine,{side:expected[side]},ids)
        engine.report(f"正在移除{LABEL[side]}收藏  ·  {i} / {len(selected)}，已核实 {i-1} 张")
        event.update(state="pending",op=uuid.uuid4().hex)
        save(path,journal)
        engine.tick()
        try:
            api.remove_selected(key,ids.get(key) if side=="qq" else None,event["op"])
            after=catalog(api.list(True))
            wanted=[v for v in expected[side] if v!=key]
            require(after==wanted and not api.ambiguous,"移除后收藏与预期不一致。")
            if side=="qq":
                require(all(api.ids.get(k)==ids[k] for k in wanted),"QQ 收藏标识发生变化。")
        except Exception:
            raise StopSync(f"{LABEL[side]}图片 {key[:10]} 移除结果未确认。此前已核实 {i-1} 张，已停止，请检查收藏。不会自动重试。") from None
        expected[side][:]=after
        event["state"]="verified"
        save(path,journal)
        engine.book.setdefault("discarded",{}).setdefault(side,{})[key]=batch
        order=engine.book["order"].get(side,[])
        if key in order:order.remove(key)
        # Keep per-item state small even when the pair's import history is tens of MB.
        save(engine.folder/"discarded.json",engine.book["discarded"])
        engine.report(f"已核实移除 {i} / {len(selected)} 张，备份已保存")


def review(engine,expected,incoming,*,manage=False,visual=None):
    """expected lists are updated only after verified removal. All decisions precede the first write."""
    counts={s:len(expected.get(s,())) for s in LABEL}
    sources={s:tuple(incoming.get(s,())) for s in LABEL}
    sides=tuple(s for s in expected if manage or
                (sources[s] and counts[s]+len(sources[s])>engine.limits[s]))
    if not sides:return sources,{}
    require(engine.review_space is not None,"容量不足，请在图形界面中选择要舍弃的表情。")
    ids=dict(getattr(engine.q,"ids",{})) if "qq" in expected else {}
    if visual is None:
        visual=VisualFilter(engine,expected.get("qq",[]),expected.get("wx",[]),[])
    rows=[]
    for side in sides:
        api=service(engine,side)
        for existing,keys in ((True,expected[side]),(False,sources[side])):
            for ordinal,key in enumerate(reversed(keys),1):
                engine.tick()
                if existing and side=="qq" and (ordinal==1 or ordinal%10==0):
                    engine.report(f"核对 QQ 原图，缺图时尝试从腾讯补齐  ·  {ordinal} / {len(keys)}")
                require(re.fullmatch("[0-9a-f]{32}",key),"图片标识异常，已停止。")
                pic=visual.get(key)
                rows.append(Tile(side,key,existing,pic))
    plan=Plan(sides,tuple(rows),counts,sources,dict(engine.limits),manage)
    engine.report("等待勾选和确认，尚未改动收藏")
    approved=engine.review_space(plan)
    engine.tick()
    if not approved:raise Paused("已退出，未删除或导入表情。")
    require(type(approved) is tuple and all(type(i) is int and 0<=i<len(rows) and rows[i].selectable for i in approved)
            and len(set(approved))==len(approved),"勾选内容无效，未执行。")
    remove,keep,need=plan.evaluate(approved)
    require(not any(need.values()),"仍然超出设置上限，未执行。")
    selected=[rows[i] for i in approved if rows[i].existing]
    if remove["qq"]:
        require(all(ids.get(k) for k in expected["qq"]) and
                len({ids[k] for k in expected["qq"]})==len(expected["qq"]),"无法唯一定位 QQ 收藏，未移除。")
    validate(engine,expected,ids)
    remove_selected(engine,selected,expected,ids)
    if selected:
        engine.checkpoint()
        validate(engine,expected,ids)
    return keep,dict(removed={s:len(remove[s]) for s in LABEL},
                     omitted=sum(len(sources[s])-len(keep[s]) for s in LABEL))


def manage_collection(engine,side):
    require(side in LABEL,"请选择 QQ 或微信。")
    engine.report(f"正在读取{LABEL[side]}收藏")
    current=catalog(service(engine,side).list(True))
    if not current:return dict(managed=side,removed={"qq":0,"wx":0},left=0)
    _,result=review(engine,{side:current},{},manage=True)
    return dict(managed=side,left=len(current),**result)
