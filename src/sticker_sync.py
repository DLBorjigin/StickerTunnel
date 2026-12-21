"""StickerTunnel desktop. All client I/O stays on the worker thread."""
import ctypes
from sticker_version import VERSION
import os
from pathlib import Path
import queue
import re
import threading
import tkinter as tk
from tkinter import ttk
from tunnel_glass import (install,px,glow,icon,surface,margins,Progress,BG,WHITE,INK,TEAL,BLUE,RED,AMBER,MUTE,LIGHT,
                          label,font,button,messagebox,simpledialog)
import sync_profiles as profiles
from weq_guide import guide, HINT
from qq_recovery import resolve,NeedsReview,qq_items,thumbnail,issue_guidance
from PIL import Image, ImageTk
import io
from tunnel_core import Engine, HOME, DATA, StopSync, Paused, load, save, sha, require
from tunnel_services import QQ, WeChat, call, connect, online, LoginError
from weq import WeQError
from sticker_capacity import limits,manage_collection,LABEL


def protect(data, opening=False):
    """Windows DPAPI, current Windows user only. Never write a plaintext token."""
    from ctypes import wintypes as w
    class Blob(ctypes.Structure):
        _fields_=[("size",w.DWORD),("ptr",ctypes.c_void_p)]
    buf=ctypes.create_string_buffer(data)
    source=Blob(len(data),ctypes.cast(buf,ctypes.c_void_p))
    out=Blob()
    api=ctypes.windll.crypt32
    fn=api.CryptUnprotectData if opening else api.CryptProtectData
    if not fn(ctypes.byref(source),None,None,None,None,1,ctypes.byref(out)):
        raise StopSync("Windows 无法保存或打开本机令牌，请重新填写。")
    try:return ctypes.string_at(out.ptr,out.size)
    finally:ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(out.ptr))


def validate_settings(account,port,token,*,need_token,profile=profiles.MAIN):
    require(re.fullmatch(r"[1-9][0-9]{4,11}",account),"请填写正确的 QQ 号。")
    require(port.isdecimal() and len(port)<=5 and 1<=int(port)<=65535,"请检查 WeQ 端口。")
    require(not need_token or token,"请填写本机 WeQ 令牌。")
    require(all(33<=ord(c)<=126 for c in token),"请检查 WeQ 令牌是否含有空格或无效字符。")
    local=load(profiles.directory(HOME,profile)/"local.json",{})
    require(not local.get("qq") or local["qq"]==account,"QQ 与当前账号组合不符，请在顶部切换组合。")
    return local


def release_login(identity,profile=profiles.MAIN):
    """Leave pre-existing connections and other active tasks alone."""
    import msvcrt
    from tunnel_services import AGENT,AGENT_SHA
    try:
        with profiles.scope(profile),(HOME/"busy.lock").open("a+b") as lock:
            msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            if sha(AGENT.read_bytes())!=AGENT_SHA:return
            state=call("auth","status",timeout=6)
            if online(state) and sha((state.get("ownUsername") or "").encode())==identity:
                call("auth","disconnect",timeout=8)
    except (StopSync,OSError):
        pass


def run_sync(mode,values,send,stop,profile=profiles.MAIN):
    folder=profiles.directory(HOME,profile)
    require(profile==profiles.MAIN or (folder/"profile.json").is_file(),"账号组合不存在，请重新选择。")
    import msvcrt
    account,port,token,speed=values
    def tick():
        if stop.is_set():raise Paused("已暂停。下次同步会先检查已有收藏。")
    def info(text,done=0,total=0,stats=None):
        send(("progress",text,done,total,stats or {}))
    HOME.mkdir(parents=True,exist_ok=True)
    with profiles.scope(profile),(HOME/"busy.lock").open("a+b") as lock:
        try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:raise StopSync("另一个 StickerTunnel 窗口正在同步。") from None
        standalone=mode=="login"
        signed_in=False
        verified_session=False
        def mark_login():
            nonlocal signed_in
            signed_in=True
        local=load(folder/"local.json",{}) if standalone else validate_settings(account,port,token,need_token=mode!="manage-wx",profile=profile)
        def ask(kind,*args):
            replies=queue.Queue(maxsize=1)
            send((kind,*args,replies))
            while True:
                tick()
                try:return replies.get(timeout=.35)
                except queue.Empty:pass

        if mode=="manage-wx":
            require(local.get("pair"),"首次使用请先预览差异，确认账号组合。")

        def configure_engine(engine):
            prefs=load(folder/"preferences.json",{})
            engine.limits=limits(prefs if prefs.get("account")==account else {})
            engine.review_space=lambda plan:ask("space",plan)
        q=None
        user=None
        result=None
        try:
            if not standalone and mode!="manage-wx":
                info("正在核对 QQ 账号和在线能力")
                q=QQ(account,port,token,None,None)
                q.api.check_account(account)
                if mode=="manage-qq" and local.get("pair"):
                    pair=local["pair"]
                    require(local.get("qq")==account and re.fullmatch("[a-f0-9]{64}",pair),"请核对账号组合。")
                    history=load(folder/pair/"legacy.json") if profile==profiles.MAIN else None
                    q.history=history or {}
                    q.folder=profiles.directory(DATA,profile)/pair
                    q.folder.mkdir(parents=True,exist_ok=True)
                    engine=Engine(q,None,folder/pair,info,stop.is_set,history)
                    configure_engine(engine)
                    return manage_collection(engine,"qq")
                if mode.startswith(("resolve:check:", "resolve:hold:", "resolve:retry:")):
                    # Checking QQ never needs a new WeChat connection or source data.
                    _,action,op=mode.split(":",2)
                    pair=local.get("pair","")
                    require(local.get("qq")==account and re.fullmatch("[a-f0-9]{64}",pair),
                            "QQ 与待核对的账号组合不符。")
                    probe=Engine(q,None,folder/pair,info,stop.is_set)
                    if action!="retry":
                        return resolve(probe,op,action)
                    # A delayed positive match needs no WeChat login, even on manual retry.
                    result=resolve(probe,op,"check",single=True)
                    if result["recovery"]=="present":return result
                    result=None
            tick()
            def notice(text):send(("login_status",text))
            notice("正在检查本机微信登录状态…")
            try:
                user=connect(lambda data:send(("qr",data)),tick,manual=standalone,notice=notice,
                             known=bool(local.get("pair") or local.get("wx_identity")),on_login=mark_login)
            except Paused:raise
            except StopSync as exc:raise LoginError(str(exc)) from None
            tick()
            if standalone:
                if local.get("wx_identity"):
                    require(sha(user.encode())==local["wx_identity"],"扫码账号与此前绑定的微信不同，请用原账号重新登录。")
                elif local.get("pair"):
                    bound=local.get("qq") or account
                    require(sha((bound+"|"+user).encode())==local["pair"],"微信与原绑定不一致，请用原账号重新登录。")
                elif profile!=profiles.MAIN:
                    local.update(wx_identity=sha(user.encode()))
                    save(folder/"local.json",local)
                result={"login":True,"owned":sha(user.encode()) if signed_in else None}
                return result
            pair=profiles.bind(HOME,profile,local,account,user)
            verified_session=True
            if signed_in:send(("session",sha(user.encode())))
            history=load(folder/pair/"legacy.json") if profile==profiles.MAIN else None
            media=profiles.directory(DATA,profile)/pair
            if mode=="manage-wx":
                from tunnel_services import QQConverter
                q=QQConverter()
            q.history=history or {}
            media.mkdir(exist_ok=True,parents=True)
            q.folder=media
            wx=WeChat(user,media,speed)
            tick()
            engine=Engine(q,wx,folder/pair,info,stop.is_set,history)
            configure_engine(engine)
            if mode in ("manage-qq","manage-wx"):
                result=manage_collection(engine,mode.split("-")[1])
            elif mode.startswith("resolve:"):
                _,action,op=mode.split(":",2)
                result=resolve(engine,op,action)
            elif mode.startswith("resume:"):
                result=engine.run("both",resume=mode.split(":",1)[1])
            elif mode=="cleanup":
                from duplicate_cleanup import cleanup
                result=cleanup(engine,lambda *args:ask("review",*args))
            elif mode.startswith("select-"):
                result=engine.run(mode,choose=lambda *args:ask("choose",*args))
            else:
                result=engine.run(mode)
        finally:
            try:
                if q is not None and mode!="manage-wx":q.close()
            finally:
                if user and signed_in and not verified_session and not result:
                    try:
                        status=call("auth","status")
                        if status.get("ownUsername")==user and online(status):
                            call("auth","disconnect")
                            send(("disconnected",))
                    except StopSync:
                        send(("note","请检查 Agent WeChat 是否已断开"))
        return result


class App:
    def __init__(self,root,scale=None):
        self.root=root
        install(root,scale)
        root.title(f"StickerTunnel  ·  表情同步  {VERSION}")
        root.configure(bg=BG)
        root.geometry(f"{px(910)}x{px(680)}")
        root.minsize(px(808),px(635))
        root.protocol("WM_DELETE_WINDOW",self.close)
        self.events=queue.Queue()
        self.stop=threading.Event()
        self.busy=False
        self.cleaning=False
        self.active_mode=None
        self.login_owner=None
        self.releasing=None
        self.approved_cleanup=False
        self.note=""
        self.buttons=[]
        self.stats=[]
        self.qr=None
        self.review=None
        self.mode=tk.StringVar(value="both")
        self.profiles=profiles.choices(HOME)
        last=load(HOME/"selected-profile.json",{}).get("key")
        self.profile=last if last in self.profiles else profiles.MAIN
        self.profile_name=tk.StringVar(value=self.profiles[self.profile])
        self.folder=profiles.directory(HOME,self.profile)
        self.account=tk.StringVar()
        self.port=tk.StringVar()
        self.remember=tk.BooleanVar()
        self.speed=tk.BooleanVar()
        self.svip=tk.BooleanVar()
        self.wx_limit=tk.StringVar()
        self.approved_removal=False
        self.token=tk.StringVar()
        self.restore_settings(load(self.folder/"preferences.json",{}),load(self.folder/"local.json",{}))
        glow(root)
        header=tk.Frame(root,bg=BG,padx=px(28),pady=px(16))
        header.pack(fill="x")
        icon(header,"brand",size=34).pack(side="left",padx=(0,px(10)))
        label(header,"StickerTunnel",21,INK,True).pack(side="left")
        label(header,"账号组合",13,"#bfd3ee").pack(side="left",padx=(18,7))
        self.picker=ttk.Combobox(header,width=16,state="readonly",textvariable=self.profile_name,
                                 values=(*self.profiles.values(),profiles.ADD),font=font(14))
        self.picker.pack(side="left")
        self.picker.bind("<<ComboboxSelected>>",self.switch_profile)
        self.setup=button(header,"连接设置",self.open_settings)
        self.setup.pack(side="right")
        self.buttons.append(self.setup)
        self.login=button(header,"重新登录微信",self.relogin)
        self.login.pack(side="right",padx=8)
        self.buttons.append(self.login)
        tk.Frame(root,bg="#223141",height=1).pack(fill="x")
        self.main=tk.Frame(root,bg=BG,padx=px(28),pady=px(20))
        self.settings=tk.Frame(root,bg=BG,padx=px(28),pady=px(18))
        margins(self.main)
        margins(self.settings)
        self.main.pack(fill="both",expand=True)
        self.build_main()
        self.build_settings()
        self.profile_info()
        if not self.token.get():self.open_settings()
        self.poll_timer=self.root.after(120,self.poll)
        self.root.bind("<Destroy>",self.stop_poll,add="+")

    def stop_poll(self,event=None):
        if event is not None and event.widget is not self.root:return
        if self.poll_timer is not None:
            self.root.after_cancel(self.poll_timer)
            self.poll_timer=None

    def build_main(self):
        head=tk.Frame(self.main,bg=BG)
        head.pack(fill="x")
        label(head,"同步收藏",23,INK,True).pack(side="left")
        manager=button(head,"批量删除",self.open_manage)
        manager.configure(pady=5,padx=13)
        manager.pack(side="right",padx=(px(16),0))
        self.buttons.append(manager)
        self.connection=label(head,"",14,MUTE)
        self.connection.pack(side="right")
        panels=tk.Frame(self.main,bg=BG)
        panels.pack(fill="x",pady=(px(15),px(16)))
        for i,(title,color,caption) in enumerate((("微信 → QQ",BLUE,"添加到 QQ"),("QQ → 微信",TEAL,"添加到微信"))):
            panels.columnconfigure(i,weight=1,uniform="panel")
            panel=surface(panels,row=0,column=i,sticky="nsew",padx=20,pady=14,
                          color="#132131" if not i else "#112529",edge="#344d69" if not i else "#275457")
            panel.master.grid_configure(padx=(0,px(7)) if not i else (px(7),0))
            icon(panel,"qq" if not i else "wx",color,55).pack(side="right",padx=px(6))
            label(panel,title,16,color,True).pack(anchor="w")
            row=tk.Frame(panel,bg=panel["bg"])
            row.pack(fill="x",pady=(px(3),0))
            n=label(row,"—",30,INK,True)
            n.pack(side="left")
            text=label(row,caption,14,MUTE)
            text.pack(side="left",padx=px(10),pady=(px(11),0))
            self.stats.append((n,text))
        directions=tk.Frame(self.main,bg=BG)
        directions.pack(fill="x",pady=(0,px(15)))
        self.tabs={}
        for code,title in (("both","双向同步"),("qq","微信 → QQ"),("wx","QQ → 微信")):
            opt=button(directions,title,lambda value=code:self.mode.set(value))
            opt.configure(pady=7,padx=16)
            opt.pack(side="left",padx=(0,px(6)))
            self.tabs[code]=opt
            self.buttons.append(opt)
        self.mode.trace_add("write",self.tabs_changed)
        self.tabs_changed()
        label(directions,"自动去重   ·   保留来源顺序",14,MUTE).pack(side="right")
        actions=tk.Frame(self.main,bg=BG)
        actions.pack(side="bottom",fill="x",pady=(px(16),0))
        for text,cmd,side,primary in (("修复旧顺序",self.repair,"left",False),
                                   ("清理重复",lambda:self.start("cleanup"),"left",False),
                                   ("选择表情",lambda:self.start("select-"+self.mode.get()),"right",True),
                                   ("全部同步…",self.sync_all,"right",False),
                                   ("预览差异",lambda:self.start("preview-"+self.mode.get()),"right",False)):
            b=button(actions,text,cmd,primary)
            b.configure(padx=18 if primary else 12)
            if cmd==self.repair:self.repair_button=b
            b.pack(side=side,padx=(7,0) if side=="right" else (0,7))
            self.buttons.append(b)
        self.pause=button(actions,"暂停",self.cancel)
        self.pause.pack(side="right",padx=(6,0))
        self.pause.configure(state="disabled")
        area=surface(self.main,padx=21,pady=16,fill="both",expand=True)
        self.status=tk.Frame(area,bg=WHITE)
        self.status.pack(fill="both",expand=True)
        self.issue_panel=tk.Frame(area,bg=WHITE)
        self.issue_key=None
        self.manage_panel=tk.Frame(area,bg=WHITE)
        label(self.manage_panel,"批量删除收藏",19,INK,True).pack(anchor="w")
        label(self.manage_panel,"选择要整理的账号。勾选后还需确认，未勾选的收藏会保留。",14,MUTE).pack(anchor="w",pady=px(10))
        self.manage_hint=label(self.manage_panel,"",15,TEAL)
        self.manage_hint.pack(anchor="w")
        actions=tk.Frame(self.manage_panel,bg=WHITE)
        actions.pack(fill="x",pady=px(16))
        for side in LABEL:
            button(actions,LABEL[side]+"收藏",lambda s=side:self.start("manage-"+s)).pack(side="left",padx=(0,px(10)))
        button(actions,"返回",self.refresh_queue).pack(side="right")
        status_head=tk.Frame(self.status,bg=WHITE)
        status_head.pack(fill="x")
        self.indicator=icon(status_head,"check",TEAL,32)
        self.indicator.pack(side="left",padx=(0,px(10)))
        self.title=label(status_head,"准备就绪",19,INK,True)
        self.title.pack(side="left")
        self.queue_button=button(status_head,"待核对",self.open_issue)
        self.buttons.append(self.queue_button)
        self.detail=label(self.status,"点「选择表情」逐张挑选。只想看数量时，点「预览差异」。",14,MUTE,wraplength=660)
        self.detail.pack(fill="x",pady=(px(14),px(12)))
        self.bar=Progress(self.status)
        self.bar.pack(fill="x",pady=(px(5),px(10)))
        self.count=label(self.status,"等待开始",14,MUTE)
        self.count.pack(fill="x")
        self.log=label(self.status,"",14,MUTE,wraplength=660)
        self.log.pack(fill="x",pady=(px(9),0))
        self.scan=tk.Frame(self.root,bg=BG,padx=px(26),pady=px(16))
        qrbox=surface(self.scan,padx=24,pady=14,fill="both",expand=True)
        self.scan_title=label(qrbox,"",20,INK,True,wraplength=630)
        self.scan_title.pack(pady=6)
        self.image=label(qrbox)
        self.image.pack(expand=True)
        self.scan_hint=label(qrbox,"",14,MUTE,wraplength=655)
        self.scan_hint.pack(pady=7)
        button(qrbox,"取消登录",self.cancel).pack(pady=6)

    def tabs_changed(self,*args):
        for key,b in self.tabs.items():
            b.configure(bg=TEAL if self.mode.get()==key else BG)

    def issues(self):
        local=load(self.folder/"local.json",{})
        pair=local.get("pair","")
        if not re.fullmatch("[a-f0-9]{64}",pair) or local.get("qq")!=self.account.get().strip():
            return {},None
        book=load(self.folder/pair/"sync.json",{})
        entries=qq_items(book)
        # Old records have no count. Use only the last verified import as context.
        imports=book.get("imports",{}).get("qq",{}).get("imports",{})
        if entries and imports:
            baseline=next(reversed(imports.values())).get("baseline")
            if isinstance(baseline,list):
                entries={k:dict(v,last_success=len(baseline)+1) for k,v in entries.items()}
        for op,remaining in book.get("resumable",{}).items():
            entries[op]={"state":"resume","remaining":remaining}
        return entries,profiles.directory(DATA,self.profile)/pair

    def open_manage(self):
        if self.busy:return
        self.issue_panel.pack_forget()
        self.status.pack_forget()
        self.manage_hint.configure(text=f"当前组合「{self.profile_name.get()}」   ·   QQ 尾号 {self.account.get().strip()[-4:]}   ·   QQ 上限 {1000 if self.svip.get() else 500} 张   ·   微信上限 {self.wx_limit.get()} 张")
        self.manage_panel.pack(fill="both",expand=True)

    def refresh_queue(self):
        self.manage_panel.pack_forget()
        self.issue_panel.pack_forget()
        self.status.pack(fill="both",expand=True)
        self.queue_button.pack_forget()
        self.issue_key=None
        entries,_=self.issues()
        if entries:
            self.queue_button.configure(text=f"待核对 / 继续  ·  {len(entries)}",pady=6)
            self.queue_button.pack(side="right")

    def open_issue(self,op=None,notice="",*,observed=None):
        if self.busy:return
        entries,media=self.issues()
        if not entries:
            self.refresh_queue()
            return
        if op not in entries:op=next(iter(entries))
        self.issue_key=op
        row=entries[op]
        remaining=sum(map(len,row.get("remaining",{}).values()))
        self.status.pack_forget()
        area=self.issue_panel
        for child in area.winfo_children():child.destroy()
        area.pack(fill="both",expand=True)
        top=tk.Frame(area,bg=WHITE)
        top.pack(fill="x")
        state=row.get("state","unknown")
        resume=state=="resume"
        color=TEAL if resume else RED if state in ("failed","size") else AMBER
        heading,detail,advice=issue_guidance(row,observed,last_success=row.get("last_success"),
            multiple=sum(e.get("target")=="qq" for e in entries.values())>1)
        if resume:heading="已核对，可以继续"
        if notice:heading="操作未完成"
        icon(top,"check" if resume else "alert",color,30).pack(side="left",padx=(0,px(9)))
        label(top,heading,19,color,True).pack(side="left")
        if len(entries)>1:
            keys=list(entries)
            idx=keys.index(op)
            b=button(top,f"下一项   {idx+1} / {len(keys)}",lambda:self.open_issue(keys[(idx+1)%len(keys)]))
            b.configure(pady=4)
            b.pack(side="right")
        buttons=tk.Frame(area,bg=WHITE)
        buttons.pack(side="bottom",fill="x")
        def action(text,cmd,primary=False):
            b=button(buttons,text,cmd,primary)
            b.configure(pady=7,padx=12)
            b.pack(side="right",padx=(px(7),0))
        def later():
            self.refresh_queue()
            self.status_icon("alert",AMBER)
            self.title.configure(text="进度已保存",fg=AMBER)
            self.detail.configure(text="点右侧「待核对 / 继续」可回到这张表情或继续原批次。")
            self.count.configure(text="已暂停，未自动重试")
            self.log.configure(text="")
        action("稍后处理",later)
        body=tk.Frame(area,bg=WHITE)
        body.pack(fill="both",expand=True,pady=px(8))
        if resume:
            label(body,f"已完成的进度已保存。本批还有 {remaining} 张未处理，将先重新查重。",15,INK).pack(anchor="w",pady=px(9))
            label(body,"只继续原来选择的表情，不会重新提交已经完成的项目。",15,MUTE).pack(anchor="w")
            action(f"继续剩余 {remaining} 张",lambda:self.start("resume:"+op),True)
            return
        self.stats[0][0].configure(text=str(row.get("completed","—")))
        self.stats[0][1].configure(text="本批已添加到 QQ")
        self.stats[1][0].configure(text="—")
        self.stats[1][1].configure(text="本批添加到微信")
        thumb=thumbnail(media,row)
        if thumb:
            preview=label(body)
            preview.image=ImageTk.PhotoImage(thumb.resize(tuple(px(n) for n in thumb.size)),master=preview)
            preview.configure(image=preview.image)
            preview.pack(side="left",anchor="n",padx=(0,px(17)))
        box=tk.Frame(body,bg=WHITE)
        box.pack(side="left",fill="both",expand=True)
        short=row["dest"][:10]
        label(box,f"QQ {self.account.get().strip()}   ›   表情   ›   收藏      图片编号  {short}",15,INK,True).pack(anchor="w")
        progress=f"已保存进度，后续 {remaining} 张尚未提交。" if remaining else "已保留记录。"
        if notice:
            detail,advice=notice,"请先解决以上问题，再点「重新核对」。"
        label(box,detail,15,AMBER if notice or observed is not None or row.get("retry_count") else MUTE,
              wraplength=580).pack(anchor="w",pady=px(3))
        label(box,advice,15,INK,wraplength=580).pack(anchor="w")
        label(box,progress,15,MUTE,wraplength=580).pack(anchor="w",pady=(px(3),0))
        if not thumb:
            action("加载缩略图",lambda:self.start("resolve:picture:"+op))
        action("重新核对",lambda:self.start("resolve:check:"+op),True)
        if state!="size":action("仅重试这张",lambda:self.resolve_one(op,"retry"))
        action("跳过这张",lambda:self.resolve_one(op,"hold"))

    def resolve_one(self,op,action):
        prompt=("仅尝试添加当前这一张。请先确认 QQ 收藏中没有它。继续吗？" if action=="retry"
                else "保留已完成进度，以后也不再自动提交这张图片。不会删除收藏。确认跳过吗？")
        if messagebox.askyesno("确认处理单张表情",prompt,default="no",parent=self.root):
            self.start("resolve:"+action+":"+op)

    def build_settings(self):
        card=surface(self.settings,padx=25,pady=17,fill="both",expand=True)
        box=self.form=tk.Frame(card,bg=WHITE)
        box.pack(fill="both",expand=True)
        self.guide=guide(card,self.back_to_form)
        heading=tk.Frame(box,bg=WHITE)
        heading.pack(fill="x")
        self.first_login=button(heading,"初次登录",self.show_guide)
        self.first_login.pack(side="right")
        self.settings_title=label(heading,"连接设置",22,INK,True)
        self.settings_title.pack(side="left")
        label(box,"先登录电脑 QQ，在 WeQ 中打开同一账号并选择在线模式。",14,MUTE).pack(fill="x",pady=(px(5),px(2)))
        label(box,HINT,14,BLUE,wraplength=688).pack(fill="x",pady=(0,px(6)))
        for title,var in (("QQ 号",self.account),("WeQ 端口",self.port),("WeQ 令牌",self.token)):
            line=tk.Frame(box,bg=WHITE)
            line.pack(fill="x",pady=5)
            label(line,title,width=12).pack(side="left")
            tk.Entry(line,textvariable=var,font=font(16),show="●" if var is self.token else "",
                     bg=BG,fg=INK,relief="flat",highlightbackground="#34485b",highlightcolor=TEAL,highlightthickness=1).pack(side="left",fill="x",expand=True,ipady=6)
        for title,var in (("用 Windows 加密记住本机令牌",self.remember),
                        ("允许另做加速副本（超长动图可能减少帧数，保留原图）",self.speed)):
            tk.Checkbutton(box,text=title,variable=var,font=font(),bg=WHITE,activebackground=WHITE,fg=INK).pack(anchor="w",pady=2)
        quota=tk.Frame(box,bg=WHITE)
        quota.pack(fill="x",pady=(px(6),px(3)))
        tk.Checkbutton(quota,text="QQ 为 SVIP（普通 500 张，SVIP 1000 张）",variable=self.svip,
                       font=font(),bg=WHITE,activebackground=WHITE,fg=INK).pack(side="left")
        label(quota,"微信上限").pack(side="left",padx=(px(14),px(8)))
        tk.Entry(quota,textvariable=self.wx_limit,font=font(),width=6,justify="center",bg=BG,fg=INK,
                 relief="flat",highlightbackground="#34485b",highlightcolor=TEAL,highlightthickness=1).pack(side="left",ipady=px(3))
        label(quota,"张").pack(side="left",padx=px(6))
        label(box,"上限只控制本组合的同步数量，实际容量以各平台为准。",14,MUTE).pack(anchor="w")
        label(box,"微信登录",16,INK,True).pack(fill="x",pady=(10,4))
        label(box,"预览或同步时会自动复用微信登录。请保持电脑微信退出。\n只有连接失效时才需要点「重新登录微信」。",14,MUTE,wraplength=655).pack(fill="x")
        self.save_button=button(box,"保存设置并返回",self.save_settings,True)
        self.save_button.pack(anchor="e",pady=(7,2))

    def show_guide(self):
        self.form.pack_forget()
        self.guide.pack(fill="both",expand=True)

    def back_to_form(self):
        self.guide.pack_forget()
        self.form.pack(fill="both",expand=True)

    def restore_settings(self,prefs,local):
        self.account.set(prefs.get("account",local.get("qq","")))
        self.port.set(prefs.get("port","7690"))
        self.speed.set(prefs.get("speed",False))
        self.svip.set(prefs.get("svip") is True)
        self.wx_limit.set(str(prefs.get("wx_limit",999)))
        self.token.set("")
        self.remember.set(False)
        if prefs.get("protected"):
            try:
                self.token.set(protect(bytes.fromhex(prefs["protected"]),True).decode())
                self.remember.set(True)
            except (StopSync,ValueError):pass

    def profile_info(self):
        if not self.busy:self.refresh_queue()
        name=self.profiles[self.profile]
        self.settings_title.configure(text=f"连接设置  /  {name}")
        qq=self.account.get().strip()
        suffix="   ·   QQ 尾号 "+qq[-4:] if qq else ""
        self.connection.configure(text=name+suffix)
        self.scan_title.configure(text=f"请用「{name}」对应的微信扫码"+suffix)
        if self.profile!=profiles.MAIN:
            self.repair_button.configure(state="disabled")
        elif not self.busy:
            self.repair_button.configure(state="normal")

    def switch_profile(self,event=None):
        name=self.profile_name.get()
        self.profile_name.set(self.profiles[self.profile])
        if self.busy or name==self.profiles[self.profile]:return
        try:
            if name==profiles.ADD:
                name=simpledialog.askstring("添加账号组合","给新的 QQ 和微信组合起个名字，例如「小号」。",parent=self.root)
                if not name:return
                key=profiles.create(HOME,name)
                self.profiles=profiles.choices(HOME)
                self.picker.configure(values=(*self.profiles.values(),profiles.ADD))
            else:
                key=next(k for k,n in self.profiles.items() if n==name)
            folder=profiles.directory(HOME,key)
            prefs=load(folder/"preferences.json",{})
            local=load(folder/"local.json",{})
            save(HOME/"selected-profile.json",{"key":key})
        except (StopSync,ValueError,OSError,StopIteration) as exc:
            messagebox.showerror("无法切换组合",str(exc) if isinstance(exc,StopSync) else "请检查本机账号配置。",parent=self.root)
            return
        if self.login_owner:
            self.releasing=threading.Thread(target=release_login,args=(self.login_owner,self.profile),daemon=False)
            self.releasing.start()
            self.login_owner=None
        self.profile=key
        self.folder=folder
        self.profile_name.set(self.profiles[key])
        self.mode.set("both")
        self.restore_settings(prefs,local)
        self.main.pack_forget()
        self.settings.pack_forget()
        self.setup.pack_forget()
        self.profile_info()
        self.status_icon()
        self.title.configure(text="准备就绪",fg=INK)
        self.detail.configure(text="点「选择表情」逐张挑选。只想看数量时，点「预览差异」。")
        self.count.configure(text="等待开始")
        self.log.configure(text="")
        self.bar["value"]=0
        for (n,t),target in zip(self.stats,("QQ","微信")):
            n.configure(text="—")
            t.configure(text="  添加到"+target)
        if not self.token.get():self.open_settings()
        else:
            self.setup.pack(side="right",before=self.login)
            self.main.pack(fill="both",expand=True)

    def sync_all(self):
        if self.busy:return
        direction={"both":"双向同步","wx":"QQ → 微信","qq":"微信 → QQ"}[self.mode.get()]
        if messagebox.askyesno("全部同步",f"「{self.profiles[self.profile]}」  ·  {direction}\n\n将添加该方向所有缺少的表情。只想同步部分图片，请选「否」后点「选择表情」。\n\n确认全部同步吗？",
                               default="no",parent=self.root):
            self.start(self.mode.get())

    def relogin(self):
        if self.busy:return
        if self.settings.winfo_manager():
            # Keep unsaved edits in memory, without writing the WeQ token.
            self.settings.pack_forget()
            self.setup.pack(side="right",before=self.login)
            self.main.pack(fill="both",expand=True)
        self.start("login")

    def open_settings(self):
        self.back_to_form()
        self.setup.pack_forget()
        self.main.pack_forget()
        self.settings.pack(fill="both",expand=True)

    def values(self):
        return (self.account.get().strip(),self.port.get().strip(),self.token.get().strip(),self.speed.get())

    def save_settings(self):
        account,port,token,speed=self.values()
        remember=self.remember.get()
        try:
            validate_settings(account,port,token,need_token=remember,profile=self.profile)
            prefs=dict(account=account,port=port,speed=speed)
            raw_limit=self.wx_limit.get().strip()
            require(re.fullmatch("[1-9][0-9]{0,3}",raw_limit),"微信上限请填写 1 至 9999 的整数。")
            if self.svip.get():prefs["svip"]=True
            if int(raw_limit)!=999:prefs["wx_limit"]=int(raw_limit)
            if remember:
                prefs["protected"]=protect(token.encode()).hex()
            save(self.folder/"preferences.json",prefs)
            self.profile_info()
        except StopSync as exc:
            messagebox.showerror("请检查连接设置",str(exc),parent=self.root)
            return
        except (OSError,ValueError):
            messagebox.showerror("保存失败","无法保存设置，请检查本机配置文件和目录权限。",parent=self.root)
            return
        self.settings.pack_forget()
        self.setup.pack(side="right",before=self.login)
        self.main.pack(fill="both",expand=True)
        self.log.configure(text=f"设置已保存。QQ 上限 {1000 if self.svip.get() else 500} 张，微信上限 {raw_limit} 张。" if token else "设置已保存。同步前请在连接设置中填写 WeQ 令牌。")

    def repair(self):
        if messagebox.askokcancel("修复旧顺序","将按历史来源顺序整理微信最多 423 张、QQ 最多 187 张。可能需要较长时间。只移动仍在收藏中的旧批次，可中途暂停，其他位置不变。继续吗？",parent=self.root):
            self.start("repair")

    def cancel(self):
        self.stop.set()
        if self.qr is not None:self.show_code(None)
        self.pause.configure(state="disabled")
        self.detail.configure(text="正在等待当前步骤结束，不会继续提交下一张。")
        if self.cleaning:self.title.configure(text="正在停止清理")

    def status_icon(self,kind="check",color=TEAL):
        parent=self.indicator.master
        self.indicator.destroy()
        self.indicator=icon(parent,kind,color,32)
        self.indicator.pack(side="left",before=self.title,padx=(0,px(10)))

    def start(self,mode):
        if self.busy:return
        self.stop.clear()
        self.refresh_queue()
        self.busy=True
        self.note=""
        self.log.configure(text="")
        self.status_icon("busy",BLUE)
        self.title.configure(text="正在连接",fg=INK)
        self.cleaning=mode=="cleanup"
        self.fixing=mode.startswith(("resolve:","resume:"))
        self.active_mode=mode
        self.approved_cleanup=False
        self.approved_removal=False
        self.pause.configure(text="取消登录" if mode=="login" else "暂停")
        self.detail.configure(text="当前任务在后台运行，不必保持窗口在前台。")
        self.bar["value"]=0
        self.count.configure(text="准备中")
        self.pause.configure(state="normal")
        for b in self.buttons:b.configure(state="disabled")
        for (n,t),target in zip(self.stats,("QQ","微信")):
            if mode.startswith("resolve:"):continue
            n.configure(text="—")
            t.configure(text=("  "+target+" 收藏") if mode=="login" else ("  "+target+" 已移除") if self.cleaning or mode.startswith("manage-") else
                        "  "+("待补到 " if mode.startswith(("preview","select-")) else "已添加到 ")+target)
        values=self.values()
        profile=self.profile
        self.picker.configure(state="disabled")
        self.profile_info()
        def worker():
            if self.releasing:self.releasing.join()
            try:self.events.put(("done",run_sync(mode,values,self.events.put,self.stop,profile)))
            except NeedsReview as ex:self.events.put(("unverified",ex.operation))
            except LoginError as ex:self.events.put(("login_error",str(ex)))
            except (StopSync,WeQError) as ex:self.events.put(("paused" if isinstance(ex,Paused) else "error",str(ex)))
            except Exception as ex:self.events.put(("error",f"连接或文件核验失败（{type(ex).__name__}）。请检查两端登录和服务后重试。"))
        threading.Thread(target=worker,daemon=False).start()

    def close(self):
        if self.review is not None:
            self.review.cancel()
            return
        if self.busy:
            self.cancel()
            return
        if self.login_owner:
            threading.Thread(target=release_login,args=(self.login_owner,self.profile),daemon=False).start()
        self.root.destroy()

    def numbers(self,s):
        for (n,t),key in zip(self.stats,("qq","wx")):
            n.configure(text=str(s.get(key,0)))

    def show_code(self,data):
        if data:
            if self.stop.is_set():return
            self.main.pack_forget()
            self.scan_hint.configure(text="仅登录，不会自动同步或清理。二维码过期后会自动刷新。" if self.active_mode=="login"
                                     else "确认后继续当前任务。二维码过期后会自动刷新。")
            self.scan.pack(fill="both",expand=True)
            pic=Image.open(io.BytesIO(data)).convert("RGB")
            if max(pic.size)<=170:
                factor=340//max(pic.size)
                pic=pic.resize((pic.width*factor,pic.height*factor),Image.Resampling.NEAREST)
            pic.thumbnail((px(335),px(335)),Image.Resampling.NEAREST)
            self.qr=ImageTk.PhotoImage(pic)
            self.image.configure(image=self.qr)
        else:
            self.image.configure(image="")
            self.qr=None
            self.scan.pack_forget()
            self.main.pack(fill="both",expand=True)

    def poll(self):
        self.stop_poll()
        while not self.events.empty():
            kind,*v=self.events.get()
            if kind=="qr":self.show_code(v[0])
            elif kind=="session":self.login_owner=v[0]
            elif kind=="disconnected":self.login_owner=None
            elif kind=="login_status":
                self.title.configure(text="微信登录",fg=INK)
                self.detail.configure(text=v[0])
                self.count.configure(text="正在验证连接，收藏未改动")
            elif kind in ("review","choose","space"):
                if kind=="space":from space_review import SpaceReview as Review
                elif kind=="review":from cleanup_review import Review
                else:from sync_picker import StickerPicker as Review
                if self.stop.is_set():v[-1].put_nowait(())
                else:
                    try:self.review=Review(self,*v)
                    except Exception:
                        self.stop.set()
                        self.note="无法显示预览，未提交任何表情。"
                        self.main.pack(fill="both",expand=True)
                        v[-1].put_nowait(())
            elif kind=="note":self.note=v[0]
            elif kind=="progress":
                text,i,n,stats=v
                self.title.configure(text="正在准备选图" if self.active_mode and self.active_mode.startswith("select-") and not n else "后台处理中")
                self.detail.configure(text=text)
                self.bar["value"]=min(100,100*i/max(1,n))
                self.count.configure(text=f"已处理 {i} / {n}" if n else "正在检查收藏")
                if text.startswith("已跳过"):self.log.configure(text=text)
                if not (self.fixing and self.active_mode.startswith("resolve:")):self.numbers(stats)
                if self.cleaning:self.title.configure(text="清理重复表情")
                if "旧批次" in text:self.count.configure(text="正在按来源顺序核对旧批次")
            else:
                self.busy=False
                if self.qr is not None:self.show_code(None)
                self.pause.configure(state="disabled",text="暂停")
                for b in self.buttons:b.configure(state="normal")
                self.picker.configure(state="readonly")
                self.profile_info()
                self.log.configure(text=self.note)
                if kind=="done":self.status_icon()
                else:self.status_icon("alert",AMBER if kind in ("paused","unverified") else RED)
                if kind=="unverified":
                    for (_,caption),target in zip(self.stats,("QQ","微信")):
                        caption.configure(text="已添加到 "+target)
                    self.open_issue(v[0])
                    continue
                if kind!="done":
                    self.title.configure(text="已暂停" if kind=="paused" else "需要检查",fg=RED)
                    self.detail.configure(text=v[0])
                    self.count.configure(text="任务已停止")
                    if kind=="login_error" or self.active_mode=="login":
                        self.title.configure(text="登录已取消" if kind=="paused" else "微信登录未完成",fg=RED)
                        if kind=="paused":self.detail.configure(text="本次登录已取消。")
                        self.count.configure(text="未改动收藏")
                        self.log.configure(text="先重试原操作。仅在登录失效时使用「重新登录微信」。")
                    elif self.approved_removal:
                        self.log.configure(text="已停止。已执行的移除不会撤销，请核对收藏和本地备份。")
                    elif self.active_mode and self.active_mode.startswith("resolve:") and kind!="paused":
                        self.open_issue(self.active_mode.split(":")[-1],v[0])
                    elif self.cleaning:
                        self.log.configure(text="清理已停止。请核对收藏，已移除的副本不会自动恢复。" if self.approved_cleanup
                                           else "尚未确认清理，未移除任何表情。")
                    continue
                r=v[0]
                if r.get("recovery"):
                    action=r["recovery"]
                    if action=="deferred":
                        self.title.configure(text="已排除本次重试",fg=AMBER)
                        self.detail.configure(text=f"这张表情仍保留在待核对列表。已删除 {sum(r['removed'].values())} 张已有收藏。")
                        self.count.configure(text="未重新提交")
                        continue
                    if action in ("absent","picture"):
                        self.open_issue(r["op"],observed=r.get("count"))
                        continue
                    self.title.configure(text={"held":"已跳过这张","present":"已核实 QQ 收藏，无需重传","added":"这一张已添加并核实"}[action],fg=TEAL)
                    self.detail.configure(text="未重新提交其他表情。")
                    if r["op"] in self.issues()[0]:
                        self.open_issue(r["op"])
                        continue
                elif r.get("login"):
                    self.login_owner=r.get("owned") or self.login_owner
                    self.title.configure(text="微信已登录",fg=TEAL)
                    self.detail.configure(text="点击「选择表情」查看去重后的图片，勾选后再确认同步。")
                    self.log.configure(text="尚未同步或清理。请暂时保持电脑微信退出。" + ("同步或清理前，请在连接设置中填写 WeQ 令牌。" if not self.token.get() else ""))
                elif r.get("selection") and (r.get("cancelled") or r.get("preview")):
                    self.numbers(r)
                    self.title.configure(text="已取消选择" if r.get("cancelled") else "没有可选择的新表情",fg=INK)
                    self.detail.configure(text="未改动任何收藏。"+(f"有 {r['hidden']} 张无法预览，已排除。" if r["hidden"] else ""))
                elif r.get("managed"):
                    name=LABEL[r["managed"]]
                    self.numbers(r["removed"])
                    self.title.configure(text=f"{name} 已删除 {r['removed'][r['managed']]} 张，剩余 {r['left']} 张",fg=TEAL)
                    self.detail.configure(text="已读回核实。删除前的原图已保存到本组合的本地备份目录。" if sum(r["removed"].values()) else "当前账号没有可管理的表情。")
                    self.log.configure(text="如另一端仍有这些表情，可用「选择表情」重新勾选。自动同步将跳过已记录的删除项。")
                elif r.get("cleanup"):
                    found=r["found"]
                    if r.get("cancelled"):
                        self.title.configure(text="已取消清理",fg=INK)
                        self.detail.configure(text="没有移除任何表情。")
                    elif not found:
                        self.title.configure(text="没有可安全清理的副本",fg=TEAL)
                        self.detail.configure(text="未找到来源、原收藏和画面都能核实的重复项。")
                    else:
                        self.title.configure(text=f"已移除 {r['removed']} 张导入副本",fg=TEAL)
                        self.detail.configure(text=f"已核对保留的原收藏。复核未通过跳过 {r['skipped']} 张。")
                    if not self.note:
                        blocked=r["counts"]
                        text="只清理已确认的导入副本。"
                        if blocked.get("ambiguous"):
                            text+="有平台存在同标识记录，已跳过该平台。"
                        if blocked.get("multiple"):
                            text+=f"原图不唯一，已跳过 {blocked['multiple']} 组。"
                        if blocked.get("missing"):
                            text+=f"另有 {blocked['missing']} 项画面不可用。"
                        self.log.configure(text=text)
                elif r.get("repair"):
                    self.title.configure(text="顺序已核验",fg=TEAL)
                else:
                    self.numbers(r)
                    if r.get("preview"):
                        self.title.configure(text="预览完成，未修改收藏",fg=TEAL)
                        free=r.get("free",{})
                        hint="   ·   容量不足，导入前将请你选择。" if any(r[k]>free.get(k,9999) for k in LABEL) else ""
                        self.detail.configure(text=f"剩余可用空间   QQ {free.get('qq',0)} 张   ·   微信 {free.get('wx',0)} 张"+hint)
                    else:
                        skips=r["skips"]
                        self.title.configure(text="已完成，有跳过项" if skips else "同步完成",fg=TEAL)
                        self.detail.configure(text=f"已读回 QQ {r['counts'][0]} 张、微信 {r['counts'][1]} 张。"+
                            (f"跳过 {len(skips)} 张。{skips[0]['reason']}" if skips else "未删除已有表情。"))
                if "omitted" in r:
                    self.detail.configure(text=f"已删除 QQ {r['removed']['qq']} 张、微信 {r['removed']['wx']} 张。已排除 {r['omitted']} 张待导入项。跳过 {len(r['skips'])} 张。")
                if r.get("selection") and r.get("chosen"):
                    for (_,caption),target in zip(self.stats,("QQ","微信")):
                        caption.configure(text="  已添加到"+target)
                    self.title.configure(text=f"已选 {r['chosen']} 张，实际添加 {r['qq']+r['wx']} 张",fg=TEAL)
                if "visual" in r:
                    msg=f"画面查重额外排除 {r['visual']} 项"
                    if r.get("selection"):
                        if r["hidden"]:msg+=f"  ·  无法预览，已排除 {r['hidden']} 张"
                    elif r.get("unavailable"):
                        msg+=f"  ·  {r['unavailable']} 项画面不可用，仅按标识核对"
                    self.log.configure(text=msg+("  ·  "+self.note if self.note else ""))
                self.bar["value"]=100
                self.count.configure(text="已结束")
        self.poll_timer=self.root.after(120,self.poll)


if __name__=="__main__":
    try:ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("StickerTunnel.Desktop")
    except (OSError,AttributeError):pass
    try:ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError,OSError):pass
    import sys
    root=tk.Tk()
    if "--check-package" in sys.argv:
        # Offline smoke test on an unpacked distribution. No account access or writes.
        root.withdraw()
        from tunnel_services import AGENT, AGENT_SHA
        from weq_guide import ROOT, SETUP_SHA, SETUP_NAME
        import hashlib
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            HOME=DATA=Path(tmp)
            app=App(root)
            app.show_guide()
            root.update_idletasks()
            app.back_to_form()
            root.update_idletasks()
            if not app.form.winfo_manager() or app.token.get():
                sys.exit(2)
            for path,expected in ((AGENT,AGENT_SHA),(ROOT/"installers"/SETUP_NAME,SETUP_SHA)):
                if not path.is_file():sys.exit(3)
                with path.open("rb") as f:
                    if hashlib.file_digest(f,"sha256").hexdigest()!=expected:sys.exit(4)
            root.destroy()
    else:
        App(root)
        root.mainloop()

