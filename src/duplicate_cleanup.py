"""Only remove a reviewed import when an independently identified earlier favorite remains."""
from dataclasses import dataclass
from collections import Counter
import time
import uuid

from tunnel_core import Missing, ROOT, catalog, require, load, save, sha, md5
from sync_filter import VisualFilter, known_pictures
from visual_match import same_picture, fingerprint

LABELS={"wx":"微信","qq":"QQ"}


@dataclass(frozen=True)
class Choice:
    side: str
    copy: str
    keep: str
    source: str
    proof: str
    origin: str
    copy_id: str=""
    keep_id: str=""


def remember_import(book,side,source,dest,prior,identifier=""):
    """Call only after a confirmed new add, never for an existing image."""
    records=book.setdefault("imports",{})
    group=records.setdefault(side,{"originals":[],"imports":{}})
    # Record the original membership before this import, not the later panel order.
    group["originals"]=sorted(set(group["originals"])|set(prior))
    group["imports"][dest]=dict(source=source,origin="同步新增记录",qqid=identifier,
                                baseline=sorted(prior))


def evidence(engine, side, archives):
    older=archives.get(side,{})
    newer=engine.book.get("imports",{}).get(side,{})
    imports={**older.get("imports",{}),**newer.get("imports",{})}
    # Exclude even ambiguous earlier imports from the pool of original keepers.
    blocked=set(imports)|set(engine.history.get(side,[]))
    blocked.update(p["dest"] for p in engine.book.get("pending",{}).values() if p["target"]==side)
    return imports,blocked


def candidates(engine,side,values,archive,visual,counts):
    service=engine.q if side=="qq" else engine.w
    imports,blocked=evidence(engine,side,archive)
    old=archive.get(side,{})
    old_ids=old.get("original_ids",{})
    active=set(values)
    if not imports or not active.intersection(imports):
        return []
    if service.ambiguous:
        counts["ambiguous"]+=1
        return []
    result=[]
    originals={}
    for key in values:
        if key in blocked:continue
        sig=visual.get(key)
        if sig:originals[key]=sig
    for key in values:
        engine.tick()
        row=imports.get(key)
        if not row:continue
        if key in engine.book.get("cleaned",{}).get(side,{}):continue
        if any(p["target"]==side and p["dest"]==key for p in engine.book.get("pending",{}).values()):
            continue
        allowed=set(row.get("baseline",old.get("originals",[])))
        if key in allowed or not allowed:continue
        if side=="qq" and (not row.get("qqid") or service.ids.get(key)!=row["qqid"]):continue
        sig=visual.get(key)
        if not sig:continue
        hits=[k for k,other in originals.items() if k in allowed and same_picture(sig,other)]
        if len(hits)!=1:
            if hits:counts["multiple"]+=1
            continue
        keep=hits[0]
        kid=""
        if side=="qq":
            kid=service.ids[keep]
            if keep in old_ids and old_ids[keep]!=kid:continue
        result.append(Choice(side,key,keep,row["source"],row.get("sha",""),
                             row["origin"],row.get("qqid",""),kid))
    return result


def read_picture(engine,side,key,local):
    service=engine.w if side=="wx" else engine.q
    # WeQ may not have cached a migrated QQ original. A verified local file
    # is sufficient only when its exact MD5 is also in the live catalog.
    if side=="qq" and key in local:
        path,expected=local[key]
        if path.is_file() and not path.is_symlink() and path.stat().st_size<=20*1024*1024:
            data=path.read_bytes()
            if sha(data)==expected and md5(data)==key:
                return data,fingerprint(data)
    raw=service.read(key)
    require(md5(raw)==key or (side=="wx" and service.verified(key,raw)),
            "收藏的原图校验失败，已停止清理。")
    if raw.startswith(b"wxgf"):
        _,picture=engine.q.prepare(raw)
        sig=fingerprint(picture.data)
    else:sig=fingerprint(raw)
    return raw,sig


def unchanged(service,expected,pair):
    actual=catalog(service.list(True))
    require(not service.ambiguous and set(actual)==expected and pair.keep in expected
            and pair.copy in expected and pair.keep!=pair.copy,
            "收藏已发生变化，已停止。请重新扫描并确认。")
    if pair.side=="qq":
        require(service.ids.get(pair.copy)==pair.copy_id and service.ids.get(pair.keep)==pair.keep_id,
                "QQ 收藏条目标识发生变化，请重新扫描。")


def scan(engine):
    engine.tick()
    engine.report("正在检查收藏和导入来源，尚未删除任何表情")
    qq,wx=catalog(engine.q.list()),catalog(engine.w.list(True))
    pairs=engine.history_pairs(qq,wx)+engine.book["pairs"]
    archive=load(engine.folder/"cleanup-history.json",{})
    require(not archive or archive["pair"]==engine.folder.name,"清理记录与当前账号不匹配。")
    visual=VisualFilter(engine,qq,wx,pairs)
    counts=Counter()
    choices=[]
    for side,values in (("wx",wx),("qq",qq)):
        choices.extend(candidates(engine,side,values,archive,visual,counts))
    counts["missing"]=len(visual.missing)
    return tuple(choices),visual,{"qq":set(qq),"wx":set(wx)},dict(counts)


def cleanup(engine,review):
    choices,visual,expected,counts=scan(engine)
    report=dict(cleanup=True,found=len(choices),removed=0,skipped=0,counts=counts)
    if not choices:return report
    engine.tick()
    engine.report("等待你勾选和确认，尚未删除任何表情")
    # Approval lives only in this call. No file, default selection or resumed job authorizes removal.
    approved=review(choices,visual,counts)
    if not approved:
        return dict(report,cancelled=True)
    require(type(approved) is tuple and len(set(approved))==len(approved)
            and all(type(i) is int and 0<=i<len(choices) for i in approved),
            "确认范围无效，请重新扫描。")
    chosen=[choices[i] for i in approved]
    remove={(p.side,p.copy) for p in chosen}
    require(len(remove)==len(chosen) and not remove.intersection((p.side,p.keep) for p in chosen),
            "清理清单存在冲突，未提交操作。")
    engine.tick()
    engine.total=len(chosen)
    batch=uuid.uuid4().hex
    log=engine.folder/"cleanup"/(batch+".json")
    journal=dict(pair=engine.folder.name,confirmed=[vars(p) for p in chosen],events=[])
    save(log,journal)
    local=known_pictures(ROOT,engine.history)
    for i,pair in enumerate(chosen,1):
        engine.tick()
        side=pair.side
        service=engine.w if side=="wx" else engine.q
        engine.report(f"正在核对{LABELS[side]}第 {i} / {len(chosen)} 组，已移除 {report['removed']} 张")
        event=dict(side=side,copy=pair.copy,keep=pair.keep)
        journal["events"].append(event)
        unchanged(service,expected[side],pair)
        try:
            raw,drop=read_picture(engine,side,pair.copy,local)
            _,keep=read_picture(engine,side,pair.keep,local)
            matches=(md5(raw)==pair.copy and (not pair.proof or sha(raw)==pair.proof)
                     and same_picture(drop,keep) and same_picture(drop,visual.get(pair.copy))
                     and same_picture(keep,visual.get(pair.keep)))
        except Missing:
            matches=False
        if not matches:
            event["state"]="unverified"
            report["skipped"]+=1
            save(log,journal)
            engine.done+=1
            continue
        store=service.folder/"cleanup-backups"/batch
        store.mkdir(parents=True,exist_ok=True)
        backup=store/(side+"-"+pair.copy+".original")
        backup.write_bytes(raw)
        require(sha(backup.read_bytes())==sha(raw),"未能保存副本备份，已停止。")
        engine.tick()
        operation=uuid.uuid4().hex
        event.update(state="pending",operation=operation,sha256=sha(raw))
        save(log,journal)
        # Recheck again immediately before the write, including the IDs of BOTH entries.
        unchanged(service,expected[side],pair)
        engine.tick()
        service.remove_confirmed(pair.copy,pair.keep,operation)
        after=catalog(service.list(True))
        require(not service.ambiguous and set(after)==expected[side]-{pair.copy} and pair.keep in after,
                "本次移除结果未确认，已停止。请重新检查收藏，不会自动重试。")
        if side=="qq":
            require(service.ids.get(pair.keep)==pair.keep_id,
                    "未能核实 QQ 原收藏条目，已停止。请检查收藏，不会自动重试。")
        expected[side]=set(after)
        event["state"]="verified"
        save(log,journal)
        cleaned=engine.book.setdefault("cleaned",{}).setdefault(side,{})
        cleaned[pair.copy]=dict(keep=pair.keep,source=pair.source)
        order=engine.book["order"].get(side,[])
        if pair.copy in order:order.remove(pair.copy)
        engine.checkpoint()
        report["removed"]+=1
        engine.added[side]+=1
        engine.done+=1
        engine.report(f"已核验 {report['removed']} 张副本移除，原收藏仍在")
        if i<len(chosen):time.sleep(.75)
    return report

