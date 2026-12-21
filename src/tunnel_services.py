"""Local WeQ browser service and Agent WeChat adapters. No client UI access."""
from pathlib import Path
import errno
import io
import socket
import stat
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
import uuid
import zipfile
from urllib.parse import urlencode

from PIL import Image, ImageSequence
from bridge import inspect_image, linked
from qq_import import Original, ImportErrorDetail
from qq_originals import QQOriginals
from sync_profiles import slot
from weq import FAVORITES, WeQFavorites, WeQError, PreviewRejected, parse_favorite_id
from tunnel_core import (ROOT, HOME, DATA, StopSync, Missing, load, require, sha, md5)

LIMIT=20*1024*1024
CREATE=getattr(subprocess,"CREATE_NO_WINDOW",0)
USER=ROOT/"work"/"agent-wechat-sticker-pilot"/"profile-store"
AGENT=ROOT/"runtime"/"agent-wechat"/"wx.exe"
AGENT_SHA="133d35a7955595ec3a7e17260eac7232cbdc77c1efdea0b0dbe8f62a35de244a"
AGENT_ADDRESS=("127.0.0.1",6179)
ENDPOINT="http://%s:%s"%AGENT_ADDRESS
TOKEN=USER/"api-token"
OPTS=["--server",ENDPOINT,"--token-file",str(TOKEN),"--json"]
ALIAS="sticker-pilot"


def valid_image(raw,folder):
    if not 0<len(raw)<=LIMIT:raise Missing("文件超过大小限制")
    path=folder/"check"
    path.write_bytes(raw)
    info=inspect_image(path)
    if info["status"]!="ready":raise Missing("无法识别原图或帧数超出处理范围")
    return info


def validate_move(before,after,key,index):
    expected=list(before)
    expected.remove(key)
    expected.insert(index,key)
    require(after==expected, "读回的顺序有变，已暂停整理。")
    return after


def transcode_wxgf(raw,folder):
    exe=ROOT/"runtime"/"ffmpeg"/"ffmpeg.exe"
    if not exe.exists():
        exe=Path(load(HOME/"local.json",{}).get("ffmpeg") or shutil.which("ffmpeg") or "")
    if not exe.is_file():raise Missing("WXGF 动图需要本机 FFmpeg")
    out=folder/"converted.gif"
    starts=[raw.find(bytes.fromhex(x)) for x in ("000000014001","000000014201")]
    for pos in dict.fromkeys((0,min((x for x in starts if x>0),default=0))):
        opts=[str(exe),"-hide_banner","-nostdin","-loglevel","error","-threads","1",
              "-f","hevc","-i","pipe:0","-filter_complex_threads","1","-filter_complex",
              "split[a][b];[a]palettegen[p];[b][p]paletteuse","-frames:v","1501","-loop","0","-y",str(out)]
        try:
            r=subprocess.run(opts,input=raw[pos:],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                             creationflags=CREATE,timeout=35)
            if not r.returncode and out.exists() and out.stat().st_size<=LIMIT:
                return out.read_bytes()
        except subprocess.TimeoutExpired:
            break
    raise Missing("无法转换此 WXGF 原图")


class QQConverter:
    def prepare(self,raw):
        with tempfile.TemporaryDirectory(dir=self.folder) as work:
            folder=Path(work)
            if raw.startswith(b"wxgf"):
                name=self.history.get("converted",{}).get(sha(raw))
                if name and re.fullmatch(r'w\d+\.gif',name):
                    path=ROOT/"data/exports/微信收藏-全量-可导入"/name
                    data=path.read_bytes() if path.is_file() else b""
                    known=any(row[1]==name and sha(data)==row[2] for row in self.history["files"].values())
                    raw=data if known else transcode_wxgf(raw,folder)
                else:raw=transcode_wxgf(raw,folder)
            info=valid_image(raw,folder)
            return md5(raw),Original("w00001",info["extension"],sha(raw),md5(raw),raw)


class QQ(QQConverter):
    name="QQ"

    def __init__(self, account, port, token, folder, history):
        self.account=account
        self.api=WeQFavorites(f"http://127.0.0.1:{int(port)}",token)
        self.folder=folder
        self.history=history or {}
        self.originals=QQOriginals()
        self.details=None
        self.cache=None
        self.ids={}

    def list(self,force=False):
        self.api.check_account(self.account)
        entries=self.api.catalog()
        self.ambiguous=any(len(v)>1 for v in entries.values())
        self.ids={k:next(iter(v)) for k,v in entries.items()}
        return list(self.ids)

    def read(self,key):
        if self.folder and key in self.ids and re.fullmatch("[a-f0-9]{32}",key):
            cached=self.folder/(key+".original")
            if cached.is_file() and not cached.is_symlink() and cached.stat().st_size<=LIMIT:
                raw=cached.read_bytes()
                if md5(raw)==key:return raw
        self.api.check_account(self.account)
        if self.details is None:
            entries=self.api.rpc(FAVORITES+"favorites",self.api.binding)
            self.details={parse_favorite_id(v["emojiId"])[1]:v.get("local") or {} for v in entries}
        item=self.details.get(key,{})
        meta=item.get("original") or item
        file=meta.get("file") or meta.get("oriFile")
        if file and meta.get("scope") is not None and meta.get("bucket") is not None:
            query=urlencode(dict(scope=meta["scope"],bucket=meta["bucket"],v="ori",file=file,cid=str(uuid.uuid4())))
            url=self.api.endpoint+self.api.account_route+"/_media/cemoji?"+query
            try:
                with self.api.opener.open(url,timeout=25) as response:raw=response.read(LIMIT+1)
                if len(raw)<=LIMIT and md5(raw)==key:return raw
            except OSError:
                pass
        # Only consume originals whose checksum is present in the live favorite list.
        if self.cache is None:
            self.cache={}
            loc=load(HOME/"local.json",{})
            roots=[Path.home()/"Documents/Tencent Files"]
            if loc.get("qq_root"):roots.insert(0,Path(loc["qq_root"]))
            for root in roots:
                base=root/self.account/"nt_qq/nt_data/Emoji"
                if not base.is_dir() or linked(base):continue
                for f in base.rglob("*"):
                    if not f.is_file() or linked(f):continue
                    match=re.search("[0-9a-fA-F]{32}", f.name)
                    if match and 0<f.stat().st_size<=LIMIT:
                        self.cache.setdefault(match[0].lower(),[]).append(f)
        for f in self.cache.get(key,[]):
            raw=f.read_bytes()
            if md5(raw)==key:return raw
        backup=ROOT/"data/exports/收藏表情.zip"
        if self.history and backup.is_file():
            with zipfile.ZipFile(backup) as z:
                for e in json.loads(z.read("favorite-emoji.json"))["entries"]:
                    a=e.get("image",{})
                    if a.get("md5")==key and z.getinfo(a["file"]).file_size<=LIMIT:
                        raw=z.read(a["file"])
                        if sha(raw)==a["sha256"] and md5(raw)==key:return raw
        if key in self.ids and not self.ambiguous and parse_favorite_id(self.ids[key])[1]==key:
            raw=self.originals.fetch(self.folder,key,LIMIT)
            if raw is not None:return raw
        raise Missing("未取得与 QQ 收藏匹配的原图，已禁止删除")

    def put(self,item,operation):
        from qq_recovery import Receipt
        try:
            rows=self.api.import_batch(self.account,[item])
            if not isinstance(rows,list) or len(rows)!=1 or not isinstance(rows[0],dict):
                return Receipt.UNKNOWN
            outcome=rows[0].get("status")
        except PreviewRejected:
            return Receipt.FAILED
        except (ImportErrorDetail,OSError):
            return Receipt.UNKNOWN
        return {"verified_added":Receipt.ADDED,"already_present":Receipt.PRESENT,
                "not_imported":Receipt.FAILED,"unsupported_size":Receipt.TOO_LARGE}.get(outcome,Receipt.UNKNOWN)

    def remove_confirmed(self,copy,keep,operation):
        require(not self.ambiguous and copy!=keep and copy in self.ids and keep in self.ids,
                "QQ 收藏无法唯一定位，停止移除。")
        self.remove_selected(copy,self.ids[copy],operation)

    def remove_selected(self,key,identifier,operation):
        require(not self.ambiguous and identifier and self.ids.get(key)==identifier,
                "QQ 收藏标识变化，未执行移除。")
        self.api.check_account(self.account)
        self.api.rpc(FAVORITES+"favorite",{**self.api.binding,"action":"delete","emojiId":identifier},write=True)
        time.sleep(.75)

    def move(self,key,index,expected):
        require(self.list()==expected,"QQ 收藏刚有变化，请重新核对。")
        require(not self.ambiguous,"QQ 已有多个同标识表情，无法安全调整位置。")
        self.api.rpc(FAVORITES+"favorite",{**self.api.binding,"action":"move","emojiId":self.ids[key],
                                            "position":index+1},write=True)
        time.sleep(.75)
        return validate_move(expected,self.list(),key,index)

    def close(self):
        self.originals.flush()
        self.api.close()


def needs_login(response):
    result=response.get("result")
    return response.get("state")=="needs_login" or (isinstance(result,dict) and result.get("code")=="auth_required")


def call(*args,select=True,timeout=105):
    argv=[str(AGENT),*OPTS,*(["--account",slot() or ALIAS] if select else []),*args]
    try:
        r=subprocess.run(argv,stdin=subprocess.DEVNULL,capture_output=True,timeout=timeout,creationflags=CREATE,
                         env=dict(os.environ,AGENT_WECHAT_NO_PROMPTS="1"))
        body=json.loads(r.stdout or r.stderr)
    except (OSError,ValueError,subprocess.TimeoutExpired):
        raise StopSync("无法读取 Agent WeChat 返回结果，请检查本机服务。") from None
    if args[:2]==("accounts","connect") and isinstance(body,dict) and needs_login(body):
        return body
    if r.returncode and not (isinstance(body,dict) and str(body.get("id","")).startswith("job_")):
        raise StopSync("微信服务未确认操作。请检查登录状态和本机服务。")
    if select and slot() and args==("auth","status"):
        require(body.get("id")==slot(),"微信服务返回了其他账号组合，已停止。")
    return body


def _open_slot(entries):
    # A crash after generating api-token can leave the first account uncreated.
    # Only initialize an explicitly empty account list, never replace a login.
    if entries == []:
        call("accounts","create","--alias",ALIAS,select=False,timeout=15)
    if slot() and not any(row.get("id")==slot() for row in entries):
        call("accounts","create",slot(),select=False,timeout=15)
    return call("auth","status",timeout=8)


def _check_profile_path():
    # Never follow a junction or link when repairing an old empty directory.
    for path in (USER.parent.parent, USER.parent, USER):
        try:
            info=path.lstat()
        except FileNotFoundError:
            return
        if not stat.S_ISDIR(info.st_mode) or getattr(info,"st_file_attributes",0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise StopSync("微信登录目录是链接或异常文件。请完整解压到本机普通文件夹，保留原目录。")


def _prepare_profile():
    # Agent WeChat creates its own private profile-store. Older builds mistakenly
    # created it with inherited permissions. rmdir cannot remove any files,
    # even if another process populated the directory after the check.
    USER.parent.mkdir(parents=True,exist_ok=True)
    _check_profile_path()
    if USER.is_dir() and not any(USER.iterdir()):
        USER.rmdir()


def _check_port():
    # Probe only after attempts to reuse our own service have failed.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(AGENT_ADDRESS)
        except OSError as exc:
            if exc.errno==errno.EADDRINUSE or getattr(exc,"winerror",None)==10048:
                raise StopSync("本机 6179 端口正在使用。请退出其他 StickerTunnel 实例，必要时重启电脑后只打开一份。") from None
            raise StopSync("本机无法使用 6179 端口。请检查系统的本机端口限制，无需开启远程访问。") from None


def ensure_agent():
    try:
        require(AGENT.is_file() and sha(AGENT.read_bytes())==AGENT_SHA,"请检查 runtime 下的 Agent WeChat 4.6.2。")
        _check_profile_path()
    except OSError:
        raise StopSync("无法读取微信组件或登录目录。请检查解压是否完整及本机文件访问权限。") from None
    if TOKEN.is_file():
        try:
            return call("auth","status",timeout=8)
        except StopSync:
            pass
        try:
            entries=call("accounts","list",select=False,timeout=4)["items"]
        except StopSync:
            pass
        else:
            return _open_slot(entries)

    _check_port()
    try:
        _prepare_profile()
    except OSError:
        raise StopSync("微信登录目录不可写。请退出程序，完整解压到个人可写的本机目录，保留原有 work 和 data。") from None
    try:
        proc=subprocess.Popen([str(AGENT),"--data-dir",str(USER),"--listen",ENDPOINT.removeprefix("http://"),"serve"],
                              creationflags=CREATE,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
    except OSError:
        raise StopSync("无法运行微信组件。请检查 runtime 下的 wx.exe 是否完整、是否被系统阻止。") from None
    for _ in range(22):
        time.sleep(.5)
        if proc.poll() is not None:
            _check_port()
            raise StopSync("微信组件启动后退出。请检查登录目录权限，保留原目录并在本机可写的新目录试用完整包。")
        if TOKEN.is_file():
            try:
                entries=call("accounts","list",select=False,timeout=3)["items"]
            except StopSync:
                continue
            return _open_slot(entries)
    raise StopSync("微信服务尚未就绪。请稍等片刻再重试原操作，不要删除登录目录或重复打开程序。")


class LoginError(StopSync):
    """A sign-in failure before any sticker operation."""


class LoginBusy(LoginError):
    """The local agent explicitly declined to start a new login while busy."""


def _login_conflict(exc,route):
    # Only show allowlisted explanations, never the raw response or account details.
    try:
        payload=json.loads(exc.read(8192))
        code=payload["error"]["code"]
        if not isinstance(code,str):code=None
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        code=None
    if route=="auth/login" and code=="operation_in_progress":
        raise LoginBusy("Agent WeChat 暂时忙，登录请求尚未受理。") from None
    if "/qr?" in route and code in ("login_challenge_superseded","login_challenge_unavailable"):
        return None
    reasons={
        "account_identity_mismatch":"Agent WeChat 绑定的账号不匹配，请检查本机账号设置。",
        "account_device_mismatch":"Agent WeChat 的设备记录与账号不匹配，请检查本机配置。",
        "account_profile_mismatch":"Agent WeChat 的账号数据目录与绑定记录不匹配。",
        "account_sign_out_required":"Agent WeChat 要求先退出它当前的登录会话。",
        "official_profile_in_use":"微信数据目录正在被占用，请检查使用该目录的程序。",
        "profile_identity_unavailable":"Agent WeChat 无法读取已绑定的账号信息。",
        "daemon_ownership_mismatch":"Agent WeChat 后台服务与本机配置不一致。",
        "auth_required":"Agent WeChat 的登录凭据已失效。",
        "idempotency_conflict":"本次登录请求与之前的请求不一致，已停止。",
        "idempotency_key_expired":"本次登录请求已过期，请重新登录。",
    }
    raise LoginError(reasons.get(code,"Agent WeChat 返回请求冲突（HTTP 409），未能确定具体原因。")) from None


def _login_request(account,route,body=None,*,request_key=None):
    """Local Agent WeChat only. Never persist or print a QR image or error body."""
    from qq_import import NoRedirect
    from urllib.error import HTTPError
    require(not slot() or account==slot(),"登录请求与所选账号组合不符。")
    try:headers={"Authorization":"Bearer "+TOKEN.read_text().strip()}
    except (OSError,ValueError):
        raise LoginError("本机微信服务配置不可用，请检查 Agent WeChat。") from None
    if body is not None:
        headers.update({"Content-Type":"application/json","Idempotency-Key":request_key or "login-"+uuid.uuid4().hex})
    request=urllib.request.Request(ENDPOINT+"/v1/accounts/"+account+"/"+route,
                                   data=json.dumps(body).encode() if body is not None else None,headers=headers)
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect()).open(request,timeout=10) as fp:
            if "/qr?" in route:
                raw=fp.read(4194305)
                if fp.headers.get_content_type()!="image/png" or len(raw)>4194304:
                    raise LoginError("微信返回的二维码格式异常，请重新登录。")
                try:
                    with Image.open(io.BytesIO(raw),formats=["PNG"]) as im:
                        if not 0<im.width<=1024 or not 0<im.height<=1024:raise ValueError()
                        im.load()
                except (OSError,ValueError,Image.DecompressionBombError):
                    raise LoginError("二维码图片不完整，请重新登录。") from None
                return raw
            return json.loads(fp.read(65536))
    except HTTPError as exc:
        try:
            if exc.code==409:return _login_conflict(exc,route)
            raise LoginError(f"Agent WeChat 未能处理登录请求（HTTP {exc.code}）。") from None
        finally:exc.close()
    except (OSError,ValueError):
        raise LoginError("无法读取本机微信登录状态，请检查 Agent WeChat 后重试。") from None


def sign_in(account,qr,tick,notice):
    # Poll the service operation instead of relying on a child process and a temporary PNG.
    if not isinstance(account,str) or not re.fullmatch(r"[a-zA-Z0-9_-]+",account):
        raise LoginError("本机微信账号标识不可用，请检查 Agent WeChat。")
    notice("正在获取微信登录二维码…")
    # Account maintenance can briefly hold the same lock at daemon startup.
    # Reuse one key and retry only an explicit refusal before an operation exists.
    request_key="login-"+uuid.uuid4().hex
    body=dict(strategy="qr",allowQr=True,timeoutSeconds=240,qrRefresh=dict(mode="auto",maxRefreshes=3))
    deadline=time.monotonic()+15
    for attempt,delay in enumerate((.5,1,2,3,4,0)):
        tick()
        try:
            op=_login_request(account,"auth/login",body,request_key=request_key)
            break
        except LoginBusy:
            if not delay or time.monotonic()+delay>deadline:
                raise LoginError("Agent WeChat 仍忙，已停止等待。请稍后再试，无需启动电脑微信。") from None
            notice(f"Agent WeChat 暂时忙，正在等待本机服务就绪（{attempt+1}/5）。无需重复点击。")
            for _ in range(int(delay*4)):
                time.sleep(.25)
                tick()
            latest=call("auth","status",timeout=4)
            if latest.get("id")!=account:
                raise LoginError("等待时绑定的账号发生变化，登录已停止。")
            if online(latest):return False
            if time.monotonic()>=deadline:
                raise LoginError("等待 Agent WeChat 就绪超时，请稍后再试。")

    current=None
    shown=0
    previous=""
    started=time.monotonic()
    try:
        while True:
            if (not isinstance(op,dict) or op.get("accountId")!=account or op.get("kind")!="login"
                or not re.fullmatch(r"[a-zA-Z0-9_-]+",str(op.get("id","")))
                or not isinstance(op.get("id"),str) or (current and op["id"]!=current)):
                raise LoginError("登录请求与当前微信不匹配，已停止。")
            current=op["id"]
            route="account-operations/"+current
            state=op.get("state")
            result=op.get("result") or {}
            if state=="succeeded":
                current=None
                return True
            if state not in ("queued","running","starting","submitting","resuming","awaiting_scan",
                             "awaiting_approval","authenticating"):
                current=None
                msg={"cancelled":"本次微信登录已取消。","expired":"二维码已过期，请重新登录。",
                     "rejected":"手机端未同意登录。","challenge_required":"请先在手机微信完成安全验证。",
                     "approval_required":"请在手机微信确认登录。"}
                code=result.get("code")
                if code=="login_lan_challenge_failed":
                    raise LoginError("微信局域网验证失败，请将手机和电脑连接到同一网络后重试。")
                if code=="account_identity_mismatch":
                    raise LoginError("扫码微信与绑定账号不同，请用原微信重新登录。")
                reason="微信未能生成二维码。" if not shown else "微信未能完成登录。"
                if isinstance(code,str) and re.fullmatch("[a-z_]{1,48}",code):reason+=f"（{code}）"
                raise LoginError(msg.get(state,reason))
            tick()
            elapsed=time.monotonic()-started
            if elapsed>250 or (not shown and state not in ("awaiting_approval","authenticating") and elapsed>45):
                raise LoginError("等待扫码确认超时，请重新登录。" if shown else "获取微信二维码超时，请重新登录。")
            if state=="awaiting_scan":
                generation=result.get("qrGeneration")
                if result.get("qrAvailable") and type(generation) is int and generation>shown:
                    data=_login_request(account,route+"/qr?generation="+str(generation))
                    if data:
                        tick()
                        qr(data)
                        shown=generation
            elif state in ("awaiting_approval","authenticating") and previous!=state:
                qr(None)
                notice("请在手机微信确认登录。手机和电脑需能通过局域网连接。" if result.get("lanChallenge")=="waiting_for_phone"
                       else "请在手机微信确认登录。" if state=="awaiting_approval" else "正在核实微信登录状态…")
            previous=state
            time.sleep(.55)
            tick()
            op=_login_request(account,route)
    finally:
        qr(None)
        if current:
            # Cancel only the login operation created in this invocation.
            try:call("auth","cancel",current,timeout=5)
            except StopSync:pass


def online(st):
    return bool(st.get("authenticated")) and st.get("connection") in ("online","connected")


def connect(qr,tick,*,manual=False,notice=lambda text:None,on_login=None,known=False):
    state=ensure_agent()
    tick()
    # The agent can have saved device trust even when its lease is not yet validated.
    # A failed transport is never evidence that the user needs a new QR challenge.
    expired=False
    if not manual and not online(state) and (known or state.get("authenticated") or
            state.get("ownUsername") or state.get("connection")=="reconnecting"):
        notice("正在恢复已有的微信连接…")
        old_id=state.get("id")
        try:
            restored=call("accounts","connect","--wait","15",timeout=20)
            tick()
            state=call("auth","status",timeout=10)
        except StopSync as exc:
            from tunnel_core import Paused
            if isinstance(exc,Paused):raise
            raise LoginError("微信连接暂时不可用。请检查网络后重试原操作，无需重新扫码。") from None
        require(state.get("id")==old_id,"微信账号组合已变化，请重新检查。")
        expired=needs_login(restored)
        if not online(state) and not expired:
            raise LoginError("微信连接尚未恢复。请检查网络后重试原操作，未请求重新扫码。")
    if not expired and not manual and not online(state) and state.get("connection") not in ("disconnected",None):
        raise LoginError("微信后台服务正在恢复连接，请稍后重试原操作。")
    if not online(state):
        created=sign_in(state.get("id"),qr,tick,notice)
        if created and on_login:on_login()
        state=call("auth","status",timeout=10)
        if not online(state) and created:
            call("accounts","connect","--wait","20",timeout=25)
            state=call("auth","status",timeout=10)
    if not online(state) or not state.get("ownUsername"):
        raise LoginError("未能确认微信在线，请点「重新登录微信」。")
    return state["ownUsername"]


class WeChat:
    name="微信"

    def __init__(self,user,folder,speed=False):
        self.user=user
        self.slot=slot()
        self.folder=folder
        self.speed=speed
        self.validated={}
        self.account=self.check()

    def check(self):
        require(self.slot==slot(),"账号组合已变化，请重新连接。")
        status=call("auth","status")
        require(online(status) and status.get("ownUsername")==self.user and
                status.get("id")==getattr(self,"account",status.get("id")),
                "微信连接已断开或账号变化，请重新核对。")
        return status["id"]

    def job(self,args,key=None):
        self.check()
        job=call(*args,"--idempotency-key","tunnel-"+(key or uuid.uuid4().hex),"--wait","60")
        for _ in range(125):
            require(job.get("accountId")==self.account,"微信任务的账号不一致。")
            if job["state"]=="available":return job
            require(job["state"] in ("queued","running","retrying","waiting"),
                    "微信任务需要核实。已停止，未自动重试写入。")
            time.sleep(2)
            job=call("media-jobs","get",job["id"])
        raise StopSync("微信仍在处理，请稍后再检查。")

    def list(self,force=False):
        self.check()
        if force:self.job(["stickers","sync","--scope","saved"])
        raw=[i["id"].lower() for i in call("stickers","list")["items"]]
        values=list(dict.fromkeys(raw))
        self.ambiguous=len(values)!=len(raw)
        require(all(re.fullmatch("[0-9a-f]{32}",k) for k in values),"微信返回无法核验的收藏标识。")
        return values

    def read(self,key):
        self.check()
        path=self.folder/(key+".original")
        if path.exists() and path.stat().st_size<=LIMIT:
            raw=path.read_bytes()
            if md5(raw)==key:return raw
        row=call("stickers","show",key)
        require(row.get("id","").lower()==key,"微信返回的表情与所选标识不一致。")
        obj=row.get("original") or {}
        if obj.get("state")!="available":
            pending=json.loads(self.http("sticker-downloads",{"stickerId":key}))
            for _ in range(120):
                require(pending["accountId"]==self.account,"下载账号不匹配。")
                if pending["state"]=="available":break
                if pending["state"] in ("failed","expired","cancelled","needs_review"):
                    raise Missing("微信原图暂时不可用")
                time.sleep(.8)
                pending=call("media-jobs","get",pending["id"])
            if pending["state"]!="available":raise Missing("等待微信原图超时")
            row=call("stickers","show",key)
            require(row.get("id","").lower()==key,"微信下载后返回的收藏标识不一致。")
            obj=row.get("original") or {}
        if not obj.get("id"):raise Missing("微信暂未提供可下载原图")
        data=self.content(obj)
        if md5(data)!=key:
            # WXGF is an alternative representation. Verify the account-scoped
            # sticker's original media ID and SHA-256 instead of a GIF MD5.
            if obj.get("contentType")!="image/x-wxgf" or not data.startswith(b"wxgf"):
                raise Missing("微信原图和收藏标识不一致，未写入")
            self.validated[key]=sha(data)
        path.write_bytes(data)
        return data

    def verified(self,key,data):
        return md5(data)==key or self.validated.get(key)==sha(data)

    def http(self,route,body=None):
        from qq_import import NoRedirect
        self.check()
        require(re.fullmatch(r"[\w-]+",self.account),"微信账号标识无效。")
        url=ENDPOINT+"/v1/accounts/"+self.account+"/"+route
        headers={"Authorization":"Bearer "+TOKEN.read_text().strip()}
        if body:headers.update({"Content-Type":"application/json","Idempotency-Key":"download-"+uuid.uuid4().hex})
        req=urllib.request.Request(url,data=json.dumps(body).encode() if body else None,headers=headers)
        with urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect()).open(req,timeout=45) as fp:
            return fp.read(LIMIT+1)

    def content(self,obj):
        asset=obj.get("id","")
        require(re.fullmatch(r"[\w-]+",asset),"微信媒体标识无效。")
        data=self.http("media/"+asset+"/content")
        require(len(data)<=LIMIT and sha(data)==obj["sha256"],"微信媒体校验失败。")
        return data

    def prepare(self,raw):
        with tempfile.TemporaryDirectory(dir=self.folder) as tmp:
            folder=Path(tmp)
            info=valid_image(raw,folder)
            if info["format"] not in ("JPEG","PNG","GIF"):
                raise Missing("微信暂不支持此图片格式")
            source=folder/("source"+info["extension"])
            source.write_bytes(raw)
            cap=max(info["width"],info["height"])
            if info["animated"] and (len(raw)>1048576 or info["frames"]>200 or info["duration_ms"]>10000 or cap>1024):
                source=shrink_animation(source,info,self.speed)
                raw=source.read_bytes()
                cap=1024
            args=["stickers","prepare",str(source)]
            if cap>1024:args.append("--fit")
            task=self.job(args)
            gif=self.content(task["result"]["original"])
            prepared=valid_image(gif,folder)
            require(prepared["format"]=="GIF" and prepared["animated"]==info["animated"],"表情转换未通过核验。")
            if info["animated"]:require(gif==raw,"微信更改了动图，已暂停。")
            return md5(gif),task["id"]

    def pace(self):
        time.sleep(1)

    def put(self,prepared,operation):
        response=self.job(["stickers","add","--prepared",prepared],operation)
        require(response["result"]["serverAcceptance"]=="accepted","微信尚未确认，已暂停。")
        return True

    def remove_confirmed(self,copy,keep,operation):
        require(not self.ambiguous and copy!=keep and re.fullmatch("[0-9a-f]{32}",copy),
                "微信收藏无法唯一定位，停止移除。")
        self.remove_selected(copy,None,operation)

    def remove_selected(self,key,identifier,operation):
        require(not self.ambiguous and re.fullmatch("[0-9a-f]{32}",key),"微信表情标识异常。")
        self.job(["stickers","remove",key],operation)

    def move(self,key,index,expected):
        require(self.list()==expected,"微信收藏刚有变化，请重新核对。")
        require(not self.ambiguous,"微信已有多个同标识表情，无法安全调整位置。")
        without=[v for v in expected if v!=key]
        args=["--after",without[index-1]] if index else ["--first"]
        self.job(["stickers","move",key,*args])
        self.pace()
        return validate_move(expected,self.list(),key,index)


def shrink_animation(path,info,speed):
    from PIL import GifImagePlugin
    from bisect import bisect_right
    from itertools import accumulate
    limit=info["frames"]>200 or info["duration_ms"]>10000
    if limit and not speed:raise Missing("超长动图已跳过，可在设置中允许加速副本")
    if info["format"]!="GIF":raise Missing("不支持这种多帧格式")
    with Image.open(path) as im:
        loop=im.info.get("loop")
        frames=[f.convert("RGBA") for f in ImageSequence.Iterator(im)]
    delays=list(info["frame_durations_ms"])
    if limit:
        if len(frames)>200:
            timeline=list(accumulate(delays))
            frames=[frames[min(len(frames)-1,bisect_right(timeline,j*timeline[-1]/200))]
                    for j in range(200)] if timeline[-1] else [frames[j*len(frames)//200] for j in range(200)]
        total=min(1000,max(2*len(frames),round(sum(delays)/10)))
        delays=[10*(round(total*(j+1)/len(frames))-round(total*j/len(frames))) for j in range(len(frames))]
    opaque=all(f.getextrema()[3]==(255,255) for f in frames)
    out=path.with_name("fitted.gif")
    for scale in (1,.88,.78,.68,.58,.48,.38):
        ratio=min(1,1024/max(frames[0].size))*scale
        shape=tuple(max(1,round(x*ratio)) for x in frames[0].size)
        resized=[f.resize(shape,Image.Resampling.LANCZOS) for f in frames]
        opts={} if loop is None else {"loop":loop}
        if opaque:
            with out.open("wb") as fp:
                for j,f in enumerate(resized):
                    pic=f.convert("RGB").quantize(colors=256)
                    if j==0:fp.write(b"".join(GifImagePlugin.getheader(pic,info=opts)[0]))
                    fp.write(b"".join(GifImagePlugin.getdata(pic,include_color_table=j>0,duration=delays[j],disposal=2)))
                fp.write(b";")
        else:
            resized[0].save(out,save_all=True,append_images=resized[1:],duration=delays,disposal=2,**opts)
        if out.stat().st_size<=1048576 and inspect_image(out).get("frame_durations_ms")==delays:return out
    raise Missing("无法在保留帧序的同时压到 1 MB")

