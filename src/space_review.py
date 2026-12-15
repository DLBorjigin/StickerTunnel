"""Scrollable, virtualized sticker selection with explicit destructive confirmation."""
import tkinter as tk
from tkinter import ttk
from PIL import ImageTk, Image
from sticker_capacity import LABEL, OTHER
from tunnel_glass import Progress, BG, WHITE, INK, TEAL, RED, AMBER, BLUE, MUTE, font, px, label, button, messagebox, sheet
from visual_match import on_white


class SpaceReview:
    def __init__(self,app,plan,answer):
        self.app,self.plan,self.answer=app,plan,answer
        self.selected=set()
        self.side=plan.sides[0]
        self.finished=False
        self.only=False
        self.hide_missing=False
        self.timer=None
        self.images={}
        self.tiles={}
        self.step=px(138)
        self.cols=6
        self.panel=tk.Frame(app.root,bg=BG,padx=px(22),pady=px(12))
        head=tk.Frame(self.panel,bg=BG)
        head.pack(fill="x")
        label(head,"批量删除" if plan.manage else "导入前整理容量",21,INK,True).pack(side="left")
        self.tabs={}
        for s in plan.sides:
            b=button(head,LABEL[s],lambda s=s:self.switch(s))
            b.configure(pady=5,padx=14)
            b.pack(side="left",padx=(px(10),0))
            self.tabs[s]=b
        self.amount=label(head,"",15,TEAL,True)
        self.amount.pack(side="right")
        self.hint=label(self.panel,"",14,MUTE,wraplength=735)
        self.hint.pack(anchor="w",pady=(px(7),px(9)))
        # Keep the active destination's counts outside the scrolling canvas.
        totals=tk.Frame(self.panel,bg=BG)
        totals.pack(fill="x")
        self.required_label=label(totals,"",15,INK,True)
        self.marked_label=label(totals,"",15,TEAL,True)
        self.left_label=label(totals,"",15,AMBER,True)
        self.omit_label=label(totals,"",15,BLUE,True)
        for widget in (self.required_label,self.marked_label,self.left_label,self.omit_label):
            widget.pack(side="left",padx=(0,px(21)))
        self.meter=Progress(self.panel)
        self.meter.pack(fill="x",pady=(px(6),px(8)))
        tools=tk.Frame(self.panel,bg=BG)
        tools.pack(fill="x",pady=(0,px(8)))
        self.summary=label(tools,"",14,INK)
        self.summary.pack(side="left")
        self.show_selected=button(tools,"只看勾选",self.filter)
        self.show_selected.pack(side="right")
        self.show_selected.configure(padx=11,pady=5)
        if plan.manage and any(not t.selectable for t in plan.tiles):
            self.visibility=button(tools,"隐藏无图",self.toggle_missing)
            self.visibility.configure(padx=11,pady=5)
            self.visibility.pack(side="right",padx=px(7))
        if not plan.manage:
            for text,cmd in (("排除此端全部新增",self.omit_all),("待导入 ↓",self.jump),("已有 ↑",self.top)):
                b=button(tools,text,cmd)
                b.configure(padx=10,pady=5)
                b.pack(side="right",padx=(0,px(7)))
        foot=tk.Frame(self.panel,bg=BG)
        foot.pack(side="bottom",fill="x",pady=(px(10),0))
        self.submit=button(foot,"确认删除…" if plan.manage else "确认并继续…",self.confirm,True)
        self.submit.pack(side="right")
        button(foot,"退出" if plan.manage else "退出本次导入",self.cancel).pack(side="right",padx=px(7))
        button(foot,"勾选本屏",self.select_screen).pack(side="left")
        button(foot,"清空勾选",self.clear).pack(side="left",padx=px(7))
        self.counter=label(foot,"",14,INK)
        self.counter.pack(side="left",padx=px(3))
        self.notice=label(self.panel,"",14,MUTE,wraplength=730)
        self.notice.pack(side="bottom",anchor="w",pady=(px(7),0))
        scroll=ttk.Scrollbar(self.panel,command=self.scroll)
        scroll.pack(side="right",fill="y")
        self.canvas=c=tk.Canvas(self.panel,bg=BG,bd=0,highlightthickness=0,takefocus=True,
                                width=1,height=1,yscrollcommand=scroll.set,yscrollincrement=1)
        c.pack(fill="both",expand=True,padx=(0,px(5)))
        c.bind("<Configure>",self.layout)
        c.bind("<MouseWheel>",self.wheel)
        c.bind("<Button-1>",self.click)
        c.bind("<Motion>",self.pointer)
        for key,by in (("Next",1),("Prior",-1)):
            c.bind("<"+key+">",lambda e,n=by:self.scroll("scroll",n,"pages"))
        c.bind("<Home>",lambda e:self.top())
        c.bind("<End>",lambda e:self.scroll("moveto",1))
        app.main.pack_forget()
        self.panel.pack(fill="both",expand=True)
        self.switch(self.side)
        self.animate()

    def switch(self,side):
        self.side=side
        self.only=False
        self.refresh(reset=True)

    def top(self):
        self.only=False
        self.refresh(reset=True)

    def jump(self):
        self.top()
        pos=next((i for i,j in enumerate(self.indices) if not self.plan.tiles[j].existing),None)
        if pos is not None:
            self.scroll("moveto",(pos//self.cols)*self.step/self.extent)

    def omit_all(self):
        # Replacing this side's import with a no-op must not leave any deletion ticked here.
        for i,tile in enumerate(self.plan.tiles):
            if tile.side!=self.side:continue
            if tile.existing:self.selected.discard(i)
            else:self.selected.add(i)
        self.only=False
        self.refresh()

    def filter(self):
        self.only=not self.only
        self.refresh(reset=True)

    def toggle_missing(self):
        self.hide_missing=not self.hide_missing
        self.visibility.configure(text="显示无图" if self.hide_missing else "隐藏无图")
        self.refresh(reset=True)

    def refresh(self,reset=False):
        plan,s=self.plan,self.side
        visible=[i for i,t in enumerate(plan.tiles) if t.side==s and (not self.hide_missing or t.selectable)]
        self.indices=[i for i in visible if i in self.selected] if self.only else visible
        if self.only and not self.indices:
            self.only=False
            self.indices=visible
        self.show_selected.configure(text="查看全部" if self.only else "只看勾选",state="normal" if any(plan.tiles[i].side==s for i in self.selected) else "disabled")
        removed,keep,need=plan.evaluate(self.selected)
        self.removed=removed
        self.need=need
        n=sum(len(v) for v in removed.values())
        excluded=sum(len(plan.sources[v])-len(keep[v]) for v in LABEL)
        for key,b in self.tabs.items():
            b.configure(text=LABEL[key]+(f"  ·  缺 {need[key]}" if need[key] else ""),bg=TEAL if key==s else BG)
        count=plan.counts[s]
        limit=plan.limits[s]
        marked=len(removed[s])
        projected=count-marked+len(keep[s])
        # Excluded incoming stickers (including linked source removals) need no slot.
        required=max(0,count+len(keep[s])-limit) if plan.manage or keep[s] else 0
        left=max(0,required-marked)
        excluded_here=sum(1 for i in self.selected if plan.tiles[i].side==s and not plan.tiles[i].existing)
        self.required_label.configure(text=f"需删除总数  {required} 张")
        self.marked_label.configure(text=f"已勾选删除  {marked} 张")
        self.left_label.configure(text=f"还需删除  {left} 张",fg=AMBER if left else TEAL)
        self.omit_label.configure(text="" if plan.manage else f"已勾选排除  {excluded_here} 张")
        self.meter["value"]=100*marked/required if required else (100 if marked else 0)
        self.amount.configure(text=f"预计 {projected} / {limit} 张",fg=AMBER if projected>limit else TEAL)
        self.hint.configure(text="按收藏列表倒序，较早的在前。勾选后将从当前账号删除，确认前可随时退出。" if plan.manage
                            else "已有收藏排在前面，按列表倒序显示。勾选已有项会删除，勾选待导入项仅跳过本次。")
        self.summary.configure(text=f"已有 {count}  ·  预计空位 {max(0,limit-projected)}"+
                               ("" if plan.manage else f"  ·  导入 {len(keep[s])}"))
        self.counter.configure(text=f"已勾选 {len(self.selected)} 张" if plan.manage else f"共删 {n} 张  ·  排除 {excluded} 张")
        missing=sum(t.side==s and t.existing and not t.selectable for t in plan.tiles)
        status="，".join(f"{LABEL[k]} 还需舍弃 {v} 张" for k,v in need.items() if v)
        if not status:
            status="确认后先备份原图。自动同步会跳过这些已删除的表情。" if plan.manage else "可以继续。被删除的收藏也不会反向导入。"
        elif count>limit and need[s]:
            status=f"已有收藏超出设置 {count-limit} 张。排除待导入项可减少所需删除数，也可以退出。"
        if plan.manage and count>=limit:
            status=f"按设置上限计算。要再添加 1 张，需共删除 {count-limit+1} 张。可分次删除，确认后先备份。"
        if missing:status+=f"   {missing} 张原图未核实，不能删除。"
        self.notice.configure(text=status,fg=AMBER if any(need.values()) else MUTE)
        self.submit.configure(state="normal" if self.selected and not any(need.values()) else "disabled",
                              bg=RED if n else TEAL)
        self.layout()
        if reset:self.scroll("moveto",0)

    def layout(self,event=None):
        self.cols=max(4,min(10,self.canvas.winfo_width()//px(124)))
        self.width=max(1,self.canvas.winfo_width()//self.cols)
        self.extent=max(1,(len(self.indices)+self.cols-1)//self.cols*self.step)
        self.canvas.configure(scrollregion=(0,0,self.width*self.cols,self.extent))
        self.paint()

    def scroll(self,*args):
        self.canvas.yview(*args)
        self.paint()

    def wheel(self,event):
        self.scroll("scroll",-int(event.delta*px(73)/120),"units")
        return "break"

    def hit(self,event):
        y=int(self.canvas.canvasy(event.y))
        col=event.x//self.width
        pos=y//self.step*self.cols+col
        if (0<=pos<len(self.indices) and col<self.cols and
                px(3)<=event.x%self.width<self.width-px(3) and px(3)<=y%self.step<self.step-px(3)):
            return self.indices[pos]

    def pointer(self,event):
        i=self.hit(event)
        self.canvas.configure(cursor="hand2" if i is not None and self.plan.tiles[i].selectable else "arrow")

    def click(self,event):
        self.canvas.focus_set()
        i=self.hit(event)
        if i is not None and self.plan.tiles[i].selectable:
            self.selected.symmetric_difference_update([i])
            self.refresh()

    def select_screen(self):
        y=self.canvas.canvasy(0)
        for pos,i in enumerate(self.indices):
            top=pos//self.cols*self.step
            if y<=top and top+self.step<=y+self.canvas.winfo_height() and self.plan.tiles[i].selectable:
                self.selected.add(i)
        self.refresh()

    def clear(self):
        self.selected.clear()
        self.only=False
        self.refresh()

    def frame(self,i,n):
        sig=self.plan.tiles[i].picture
        size=px(86)/max(sig.width,sig.height)
        im=on_white(sig.frames[n%len(sig.frames)])
        im=im.resize((max(1,round(sig.width*size)),max(1,round(sig.height*size))),Image.Resampling.LANCZOS)
        self.images[i]=ImageTk.PhotoImage(im,master=self.canvas)
        return self.images[i]

    def paint(self):
        c=self.canvas
        c.delete("all")
        self.tiles.clear()
        self.images.clear()
        self.skins={}
        if self.width<px(60):return
        if not self.indices:
            c.create_text(c.winfo_width()//2,px(52),text="暂无可核实的原图，点「显示无图」查看全部" if self.hide_missing else "这里还没有勾选的表情",font=font(),fill=MUTE)
            return
        first=max(0,int(c.canvasy(0)//self.step))
        end=int(c.canvasy(c.winfo_height())//self.step)+1
        for pos in range(first*self.cols,min(len(self.indices),end*self.cols)):
            i=self.indices[pos]
            t=self.plan.tiles[i]
            selected=i in self.selected
            linked=not t.existing and t.key in self.removed[OTHER[t.side]]
            x=pos%self.cols*self.width+self.width//2
            y=pos//self.cols*self.step
            color=RED if t.existing else BLUE
            fill=("#41232e" if t.existing else "#19334d") if selected else WHITE
            if fill not in self.skins:
                skin=sheet(self.width-px(6),self.step-px(6),BG,fill,fill,color if selected else "#31485b",px(13))
                self.skins[fill]=ImageTk.PhotoImage(skin,master=c)
            c.create_image(x,y+self.step//2,image=self.skins[fill])
            if t.picture:
                self.tiles[i]=c.create_image(x,y+px(56),image=self.frame(i,0))
            else:
                c.create_text(x,y+px(54),text="原图未核实" if t.existing else "暂无预览",font=font(),fill=MUTE)
            text=("删除" if t.existing else "排除") if selected else ("已有" if t.existing else "待导入")
            if linked:text="联动排除"
            if not t.selectable:text="不可删除"
            mark="☑ " if selected else "☐ " if t.selectable else ""
            c.create_text(x,y+px(115),text=mark+text,font=font(),
                          fill=color if selected or not t.existing else MUTE)

    def animate(self,n=1):
        if self.finished:return
        for i,obj in self.tiles.items():
            if len(self.plan.tiles[i].picture.frames)>1:
                self.canvas.itemconfigure(obj,image=self.frame(i,n))
        self.timer=self.panel.after(140,self.animate,n+1)

    def confirm(self):
        if self.finished or not self.selected or any(self.need.values()):return
        indices=tuple(sorted(self.selected))
        removed,keep,_=self.plan.evaluate(indices)
        name=self.app.profiles[self.app.profile]
        lines=[f"账号组合「{name}」 · QQ 尾号 {self.app.account.get().strip()[-4:]}"]
        for s in LABEL:
            if s not in self.plan.sides and not self.plan.sources[s]:continue
            lines.append(f"{LABEL[s]}  删除 {len(removed[s])} 张"+("" if self.plan.manage else
                         f"，排除 {len(self.plan.sources[s])-len(keep[s])} 张，导入 {len(keep[s])} 张"))
        deleting=any(removed.values())
        if deleting:
            lines.append("将从对应账号真实删除已有收藏。删除前会在本机备份原图，无法自动撤销。")
        if not self.plan.manage:lines.append("排除的待导入项不会从来源账号删除。")
        lines.append("确认按以上范围执行吗？")
        if messagebox.askyesno("确认删除收藏" if deleting else "确认本次导入","\n\n".join(lines),
                               parent=self.app.root,default="no"):
            self.app.approved_removal=deleting
            self.finish(indices)

    def cancel(self):
        self.finish(())

    def finish(self,indices):
        if self.finished:return
        self.finished=True
        if self.timer:self.panel.after_cancel(self.timer)
        self.panel.destroy()
        self.app.main.pack(fill="both",expand=True)
        self.app.review=None
        self.answer.put_nowait(indices)
