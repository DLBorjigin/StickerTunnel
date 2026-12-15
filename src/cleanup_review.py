"""In-window, opt-in review of a single live scan."""
import tkinter as tk
from tkinter import ttk
from tunnel_glass import messagebox, font, px, BG, INK, TEAL, RED, MUTE, WHITE, button, label
from PIL import ImageTk
from visual_match import on_white
from duplicate_cleanup import LABELS


class Review:
    def __init__(self,app,choices,pictures,counts,answer):
        self.app=app
        self.choices=choices
        self.pictures=pictures
        self.answer=answer
        self.account=getattr(app,"account",None)
        self.selected=set()
        self.finished=False
        self.timer=None
        self.current=None
        self.panel=tk.Frame(app.root,bg=BG,padx=19,pady=14)
        app.main.pack_forget()
        self.panel.pack(fill="both",expand=True)
        label(self.panel,"清理重复表情",21,INK,True).pack(anchor="w")
        label(self.panel,"先选组查看对照，再勾选要移除的副本。预览取自本地记录，执行前会再次核对原图。",13,MUTE).pack(anchor="w",pady=(3,9))
        center=tk.Frame(self.panel,bg=BG)
        center.pack(fill="both",expand=True)
        left=tk.Frame(center,bg=WHITE,padx=9,pady=9)
        left.pack(side="left",fill="y",padx=(0,10))
        label(left,"候选列表",14,INK,True).pack(anchor="w")
        items=tk.Frame(left,bg=WHITE)
        items.pack(fill="both",expand=True,pady=5)
        self.list=tk.Listbox(items,width=19,height=6,selectmode="browse",exportselection=False,
                             highlightthickness=0,bd=0,activestyle="none",font=font(),
                             bg=WHITE,selectbackground="#184755",selectforeground=INK,fg=INK)
        scroll=ttk.Scrollbar(items,command=self.list.yview)
        scroll.pack(side="right",fill="y")
        self.list.configure(yscrollcommand=scroll.set)
        self.list.pack(side="left",fill="both",expand=True)
        for i in range(len(choices)):self.list.insert("end",self.line(i))
        self.list.bind("<<ListboxSelect>>",self.show)
        self.list.bind("<space>",self.space)
        self.list.bind("<Double-Button-1>",self.space)
        button(left,"清空勾选",lambda:self.batch(None)).pack(fill="x")
        right=tk.Frame(center,bg=WHITE,padx=14,pady=9)
        right.pack(side="left",fill="both",expand=True)
        self.description=label(right,"",14,INK,True)
        self.description.pack(anchor="w")
        cols=tk.Frame(right,bg=WHITE)
        cols.pack(fill="both",expand=True,pady=(8,5))
        self.previews=[]
        self.ids=[]
        for i,(text,color) in enumerate((("保留 · 原收藏",TEAL),("移除 · 导入副本",RED))):
            cols.columnconfigure(i,weight=1,uniform="pic")
            frame=tk.Frame(cols,bg=BG,padx=6,pady=7)
            frame.grid(row=0,column=i,sticky="nsew",padx=4)
            cols.rowconfigure(0,weight=1)
            label(frame,text,14,color,True).pack()
            pic=label(frame)
            pic.pack(expand=True)
            self.previews.append(pic)
            desc=label(frame,"",12,MUTE)
            desc.pack()
            self.ids.append(desc)
        self.checked=tk.BooleanVar(master=app.root)
        tk.Checkbutton(right,text="移除这一组右侧的导入副本",variable=self.checked,command=self.mark,
                       fg=INK,bg=WHITE,activebackground=WHITE,font=font()).pack(anchor="w")
        tools=tk.Frame(right,bg=WHITE)
        tools.pack(fill="x",pady=(4,0))
        for side in ("wx","qq"):
            if any(c.side==side for c in choices):
                button(tools,"勾选全部"+LABELS[side]+"副本",lambda side=side:self.batch(side)).pack(side="left",padx=3)
        self.hint=label(self.panel,"",13,MUTE)
        self.hint.pack(anchor="w",pady=(6,4))
        bottom=tk.Frame(self.panel,bg=BG)
        bottom.pack(fill="x")
        self.submit=button(bottom,"确认移除…",self.confirm,True)
        self.submit.configure(bg=RED,activebackground="#8b291d")
        self.submit.pack(side="right",padx=(8,0))
        button(bottom,"取消",self.cancel).pack(side="right")
        self.counter=label(bottom,"",14,INK,True)
        self.counter.pack(side="left")
        self.list.selection_set(0)
        self.show()
        self.refresh()

    def line(self,i):
        mark="☑" if i in self.selected else "☐"
        return f"{mark}   {LABELS[self.choices[i].side]}    第 {i+1} 组"

    def show(self,*_):
        chosen=self.list.curselection()
        if not chosen or self.finished:return
        self.current=chosen[0]
        c=self.choices[self.current]
        self.checked.set(self.current in self.selected)
        self.description.configure(text=f"{LABELS[c.side]}  ·  第 {self.current+1} 组  ·  {c.origin}")
        sigs=[self.pictures.get(c.keep),self.pictures.get(c.copy)]
        for lbl,key,s in zip(self.ids,(c.keep,c.copy),sigs):
            lbl.configure(text=f"{key[:8]}  ·  "+("动图" if len(s.frames)>1 else "静态"))
        if self.timer:self.panel.after_cancel(self.timer)
        frames=max(len(s.frames) for s in sigs)
        def draw(i):
            if self.finished:return
            for lbl,s in zip(self.previews,sigs):
                frame=s.frames[i*len(s.frames)//frames]
                pic=on_white(frame)
                pic=pic.resize((max(1,round(px(142)*s.width/max(s.width,s.height))),
                                max(1,round(px(142)*s.height/max(s.width,s.height)))))
                lbl.image=ImageTk.PhotoImage(pic,master=lbl)
                lbl.configure(image=lbl.image)
            if frames>1:self.timer=self.panel.after(100,draw,(i+1)%frames)
        draw(0)

    def space(self,*_):
        self.checked.set(not self.checked.get())
        self.mark()
        return "break"

    def mark(self):
        if self.checked.get():self.selected.add(self.current)
        else:self.selected.discard(self.current)
        self.refresh()

    def batch(self,side):
        if side is None:self.selected.clear()
        else:self.selected.update(i for i,c in enumerate(self.choices) if c.side==side)
        self.refresh()

    def summary(self):
        wx=sum(self.choices[i].side=="wx" for i in self.selected)
        return f"微信 {wx} 张，QQ {len(self.selected)-wx} 张"

    def refresh(self):
        position=self.list.yview()[0]
        self.list.delete(0,"end")
        for i in range(len(self.choices)):self.list.insert("end",self.line(i))
        self.list.selection_set(self.current)
        self.list.activate(self.current)
        self.list.yview_moveto(position)
        self.checked.set(self.current in self.selected)
        self.counter.configure(text=f"已选 {len(self.selected)} / {len(self.choices)}  ·  {self.summary()}")
        self.submit.configure(state="normal" if self.selected else "disabled")
        self.hint.configure(text="左右为画面缩略图，播放速度仅供对比。无法确认来源或原图的项目会跳过。")

    def confirm(self):
        if self.finished or not self.selected:return
        indices=tuple(sorted(self.selected))
        warning="QQ 旧批次依据历史转换记录识别，请核对保留方向。\n" if any(self.choices[i].origin=="旧批次转换记录" for i in indices) else ""
        if self.account and any(self.choices[i].side=="qq" for i in indices):
            warning=f"QQ 账号尾号 {self.account.get().strip()[-4:]}。\n"+warning
        answer=messagebox.askyesno("最后确认",f"从收藏中移除 {len(indices)} 张已勾选的导入副本？\n\n"
                    f"{self.summary()}。只移除右侧副本，保留左侧原收藏。\n{warning}"
                    "移除会同步到相应账号的其他设备，备份不能自动恢复收藏位置。\n\n确定继续吗？",
                    parent=self.app.root,icon="warning",default="no")
        if answer:self.finish(indices)

    def cancel(self):
        self.finish(())

    def finish(self,indices):
        if self.finished:return
        self.finished=True
        self.app.approved_cleanup=bool(indices)
        if self.timer:self.panel.after_cancel(self.timer)
        self.panel.destroy()
        self.app.main.pack(fill="both",expand=True)
        self.app.review=None
        self.answer.put_nowait(indices)

