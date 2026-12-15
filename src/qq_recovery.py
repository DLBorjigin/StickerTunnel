"""Read-after-write and explicit recovery of one QQ favorite. Never replay a batch."""
from enum import Enum
from pathlib import Path
import re
import time

from qq_import import ImportErrorDetail
from tunnel_core import Missing, Paused, StopSync, require, md5, catalog


class Receipt(Enum):
    ADDED="added"
    PRESENT="present"
    FAILED="failed"
    TOO_LARGE="size"
    UNKNOWN="unknown"


class NeedsReview(StopSync):
    def __init__(self,operation):
        self.operation=operation
        super().__init__("请核对这张 QQ 表情。")


def qq_items(book):
    return {k:v for k,v in book.get("pending",{}).items() if v.get("target")=="qq"}


def readback(engine,dest,prior,*,single=False):
    """Require the expected digest in the same account, with no missing prior rows."""
    last=None
    for delay in (0,.55,1.4):
        engine.tick()
        if delay:
            engine.report("正在重新读取 QQ 收藏核对这张表情，未重复提交")
            time.sleep(delay)
            engine.tick()
        try:
            actual=catalog(engine.q.list(True))
        except Paused:
            raise
        except (ImportErrorDetail,StopSync,OSError):
            last=None
            continue
        if not prior.issubset(actual):
            last=None
            continue
        if dest in actual:
            return actual
        last=actual
        if single:break
    return last


def put_and_verify(engine,artifact,op,prior,*,retry=False):
    """A single submission. Missing receipts only trigger reads."""
    entry=engine.book["pending"][op]
    dest=entry["dest"]
    entry["state"]="unknown"
    entry.pop("read_count",None)
    entry["before_count"]=len(prior)
    if retry:entry["retry_count"]=entry.get("retry_count",0)+1
    entry.setdefault("completed",engine.added["qq"])
    engine.checkpoint()
    try:
        outcome=engine.q.put(artifact,op)
    except (ImportErrorDetail,OSError):
        outcome=Receipt.UNKNOWN
    failed=outcome in (Receipt.FAILED,Receipt.TOO_LARGE)
    if failed:
        entry["state"]=outcome.value
        engine.checkpoint()
    after=readback(engine,dest,prior,single=failed)
    if after is not None and dest in after:
        # Only a direct receipt may establish provenance for a future deletion.
        return after,outcome is Receipt.ADDED or outcome is True,outcome is Receipt.PRESENT
    entry["state"]=outcome.value if failed else "unknown"
    if after is not None:entry["read_count"]=len(after)
    order=engine.book["order"].get("qq",[])
    if dest in order:order.remove(dest)
    engine.checkpoint()
    raise NeedsReview(op)


def _finish(engine,op,*,manual=False):
    entry=engine.book["pending"].pop(op)
    if manual:
        engine.book.setdefault("manual_holds",{})[entry["w"]]=entry["q"]
    else:
        engine.bind(entry["q"],entry["w"])
    order=engine.book["order"].get("qq",[])
    if entry["dest"] in order:order.remove(entry["dest"])
    if any(entry.get("remaining",{}).values()):
        engine.book.setdefault("resumable",{})[op]=entry["remaining"]
    engine.checkpoint()


def resolve(engine,op,action,*,single=False):
    require(action in ("check","retry","hold","picture"),"请重新选择核对操作。")
    entry=qq_items(engine.book).get(op)
    require(entry is not None,"这项记录已处理，请刷新状态。")
    dest,source=entry["dest"],entry["w"]
    require(dest==entry["q"] and all(re.fullmatch("[a-f0-9]{32}",v) for v in (dest,source)),
            "待核对的表情标识无效。")
    if action=="picture":
        from visual_match import fingerprint
        try:
            raw=engine.w.read(source)
            require(md5(raw)==source or engine.w.verified(source,raw),"无法核对微信原图。")
            digest,item=engine.q.prepare(raw)
            require(digest==dest,"原图已发生变化。")
            pic=fingerprint(item.data)
            require(pic is not None,"暂时无法生成缩略图。")
            folder=engine.q.folder/"visual-v1"
            folder.mkdir(exist_ok=True)
            (folder/(dest+".sig")).write_bytes(pic.pack())
        except Missing:raise StopSync("暂时读不到原图，请稍后再试。") from None
        return dict(recovery="picture",op=op)
    engine.report("正在读取当前 QQ 的收藏，不会重传其他表情")
    actual=readback(engine,dest,set(),single=single)
    if actual is None:
        raise StopSync("暂时读不到 QQ 收藏，请检查 WeQ 连接后再核对。未重试写入。")
    matched=dest in actual
    if not matched and action=="check":
        return dict(recovery="absent",op=op,count=len(actual))
    if not matched and action=="retry":
        wx=catalog(engine.w.list(True))
        require(source in wx,"原微信表情已不在收藏，未重试。")
        try:
            raw=engine.w.read(source)
            require(md5(raw)==source or (hasattr(engine.w,"verified") and engine.w.verified(source,raw)),
                    "微信原图核验失败，未重试。")
            digest,artifact=engine.q.prepare(raw)
        except Missing:
            raise StopSync("暂时读不到微信原图，未重试。请稍后再试。") from None
        require(digest==dest,"转换后的图片与待核对记录不一致，未重试。")
        engine.tick()
        fresh=set(catalog(engine.q.list(True)))
        matched=dest in fresh
        if not matched:
            require(fresh==set(actual),"准备期间 QQ 收藏发生变化，请重新核对。")
            from sticker_capacity import review,ensure_room
            expected={"qq":list(actual),"wx":wx}
            keep,changes=review(engine,expected,{"qq":[source]})
            if not keep["qq"]:
                return dict(recovery="deferred",op=op,**changes)
            if changes:fresh=set(catalog(engine.q.list(True)))
            if dest in fresh:
                _finish(engine,op)
                return dict(recovery="present",op=op)
            require(fresh==set(expected["qq"]),"重试前 QQ 收藏发生变化，请重新核对。")
            ensure_room(engine,"qq",len(fresh))
            _,direct,matched=put_and_verify(engine,artifact,op,fresh,retry=True)
            if direct:
                from duplicate_cleanup import remember_import
                remember_import(engine.book,"qq",source,dest,fresh,engine.q.ids.get(dest,""))
    manual=not matched and action=="hold"
    _finish(engine,op,manual=manual)
    return dict(recovery="held" if manual else "present" if matched else "added",op=op)


def issue_guidance(entry,observed=None,*,last_success=None,multiple=False):
    """A plateau is a diagnostic hint, never an account limit or a reason to delete."""
    state=entry.get("state")
    retry=bool(entry.get("retry_count"))
    count=observed if observed is not None else entry.get("read_count")
    title="QQ 写入结果待核对"
    if state=="size":
        return "图片超过 QQ 大小限制","超过 20 MB，未上传。","可跳过这张，继续处理剩余项。"
    if state=="failed":title="QQ 写入失败"
    elif observed is not None:title="重新核对后仍未找到这张"
    elif retry:title="单张重试后仍未确认"
    if count is None:
        if "before_count" in entry:
            return title,"未读到可靠的 QQ 收藏清单。","先检查 WeQ 在线状态，再点「重新核对」。请勿连续重试。"
        if multiple and last_success:
            return title,f"上次成功添加后有 {last_success} 张，多张表情待核对。","请先点「重新核对」查看当前收藏数量。"
        return title,"找到了点「重新核对」，没找到可点「仅重试这张」。","重试前会再查一次 QQ 收藏，避免重复添加。"
    before=entry.get("before_count",last_success)
    stalled=count>0 and count==before and (multiple or retry)
    detail=f"读到 QQ 收藏 {count} 张，未找到这张。"
    if stalled:
        return title,detail+"可能已达收藏或读取上限。","先点「稍后处理」核实容量。有空位后再点「仅重试这张」。"
    if observed is not None and before is not None and count<before:
        return title,detail,"数量已减少。确认 QQ 中没有这张后，可点「仅重试这张」。"
    return title,detail,"若已看到这张，请点「跳过这张」。若没有，请核实容量后再单张重试。"


def thumbnail(media,entry):
    """Local preview only. Old logs may have a visual cache without the exported GIF."""
    from visual_match import Signature,on_white,fingerprint
    for key in (entry["w"],entry["q"]):
        if not re.fullmatch("[a-f0-9]{32}",key):continue
        for path in (Path(media)/"visual-v1"/(key+".sig"),Path(media)/(key+".original")):
            try:
                if not path.is_file() or path.stat().st_size>26000000:continue
                raw=path.read_bytes()
                pic=Signature.unpack(raw) if path.suffix==".sig" else fingerprint(raw) if md5(raw)==key else None
                if pic:
                    size=84/max(pic.width,pic.height)
                    return on_white(pic.frames[0]).resize((max(1,round(pic.width*size)),max(1,round(pic.height*size))))
            except Exception:
                continue
    return None
