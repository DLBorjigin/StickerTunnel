"""An in-window, paged review of the current account pair's missing stickers."""
import tkinter as tk
from tunnel_glass import messagebox, font, px, WHITE, TEAL, BG, BLUE, INK, MUTE, button, label

from PIL import ImageTk
from visual_match import on_white


class StickerPicker:
    SIZE = 12
    DIRECTIONS = {"qq": "微信 → QQ", "wx": "QQ → 微信"}

    def __init__(self, app, rows, hidden, answer):
        self.app, self.rows, self.answer = app, rows, answer
        self.finished = False
        self.selected = set()
        self.timer = None
        self.page = 0
        self.indices = list(range(len(rows)))
        self.panel = tk.Frame(app.root, bg=BG, padx=20, pady=12)
        top = tk.Frame(self.panel, bg=BG)
        top.pack(fill="x")
        label(top, "选择要同步的表情", 20, INK, True).pack(side="left")
        self.filters = {}
        for side, title in (("wx","QQ → 微信"), ("qq","微信 → QQ"), (None,"全部")):
            count = sum(side is None or side==row[0] for row in rows)
            if not count:continue
            b = button(top, f"{title}  {count}", lambda s=side:self.filter(s))
            b.configure(padx=9,pady=6)
            b.pack(side="right",padx=2)
            self.filters[side]=b
        note = "点击图片勾选或取消，翻页保留选择。动图速度仅供预览。"
        if hidden:note+=f"已排除 {hidden} 张无法预览的表情。"
        label(self.panel,note,13,MUTE).pack(anchor="w",pady=(5,7))
        bottom=tk.Frame(self.panel,bg=BG)
        bottom.pack(side="bottom",fill="x",pady=(9,1))
        self.submit=button(bottom,"同步所选…",self.confirm,True)
        self.submit.pack(side="right",padx=(6,0))
        button(bottom,"取消",self.cancel).pack(side="right")
        self.summary=label(bottom,"",14,INK,True)
        self.summary.pack(side="left")
        tools=tk.Frame(self.panel,bg=BG)
        tools.pack(side="bottom",fill="x",pady=(8,0))
        self.prev=button(tools,"上一页",lambda:self.turn(-1))
        self.prev.pack(side="left")
        self.page_number=label(tools,"",14,INK,True)
        self.page_number.pack(side="left",padx=12)
        self.next=button(tools,"下一页",lambda:self.turn(1))
        self.next.pack(side="left")
        button(tools,"清空全部勾选",self.clear).pack(side="right")
        self.page_select=button(tools,"勾选本页",self.toggle_page)
        self.page_select.pack(side="right",padx=6)
        self.grid=tk.Frame(self.panel,bg=BG)
        self.grid.pack(fill="both",expand=True)
        for i in range(6):self.grid.columnconfigure(i,weight=1,uniform="col")
        for i in range(2):self.grid.rowconfigure(i,weight=1,uniform="row")
        self.cells=[]
        for i in range(self.SIZE):
            tile=tk.Button(self.grid,command=lambda pos=i:self.toggle(self.visible[pos]),
                           relief="flat",borderwidth=0,highlightthickness=2,highlightbackground=WHITE,
                           compound="top",bg=WHITE,fg=INK,activebackground="#204e61",activeforeground=INK,
                           font=font(),pady=4,padx=0,cursor="hand2")
            tile.grid(row=i//6,column=i%6,padx=3,pady=3,sticky="nsew")
            self.cells.append(tile)
        self.filter(None)
        app.main.pack_forget()
        self.panel.pack(fill="both",expand=True)

    def filter(self,side):
        self.indices=[i for i,row in enumerate(self.rows) if side is None or row[0]==side]
        for key,b in self.filters.items():
            b.configure(bg=TEAL if key==side else BG)
        self.page=0
        self.display()

    def turn(self,delta):
        self.page=max(0,min(self.page+delta,(len(self.indices)-1)//self.SIZE))
        self.display()

    def display(self):
        if self.timer:self.panel.after_cancel(self.timer)
        self.timer=None
        start=self.page*self.SIZE
        self.visible=self.indices[start:start+self.SIZE]
        pages=(len(self.indices)+self.SIZE-1)//self.SIZE
        self.page_number.configure(text=f"{self.page+1} / {pages}")
        self.prev.configure(state="normal" if self.page else "disabled")
        self.next.configure(state="normal" if self.page+1<pages else "disabled")
        for pos,cell in enumerate(self.cells):
            if pos<len(self.visible):cell.grid()
            else:
                cell.grid_remove()
                cell.configure(image="")
                cell.picture=None
        self.refresh()
        self.animate(0)

    def animate(self,frame):
        if self.finished:return
        moving=False
        for pos,i in enumerate(self.visible):
            sig=self.rows[i][2]
            count=len(sig.frames)
            if frame and count==1:continue
            moving |= count>1
            image=on_white(sig.frames[frame%count])
            scale=px(87)/max(sig.width,sig.height)
            image=image.resize((max(1,round(scale*sig.width)),max(1,round(scale*sig.height))))
            cell=self.cells[pos]
            cell.picture=ImageTk.PhotoImage(image,master=cell)
            cell.configure(image=cell.picture)
        if moving:self.timer=self.panel.after(110,self.animate,frame+1)

    def toggle(self,i):
        self.selected.symmetric_difference_update((i,))
        self.refresh()

    def toggle_page(self):
        if self.selected.issuperset(self.visible):self.selected.difference_update(self.visible)
        else:self.selected.update(self.visible)
        self.refresh()

    def clear(self):
        self.selected.clear()
        self.refresh()

    def counts(self):
        qq=sum(self.rows[i][0]=="qq" for i in self.selected)
        return f"微信 → QQ  {qq} 张    QQ → 微信  {len(self.selected)-qq} 张"

    def refresh(self):
        for pos,i in enumerate(self.visible):
            chosen=i in self.selected
            side=self.rows[i][0]
            fill="#194552" if chosen else WHITE
            self.cells[pos].configure(text=("☑ " if chosen else "☐ ")+self.DIRECTIONS[side],
                                     bg=fill,highlightbackground=TEAL if chosen else fill,
                                     fg=TEAL if side=="wx" else BLUE)
        self.page_select.configure(text="取消本页勾选" if self.selected.issuperset(self.visible) else "勾选本页")
        self.summary.configure(text=f"已选 {len(self.selected)} 张    ·    "+self.counts())
        self.submit.configure(state="normal" if self.selected else "disabled")

    def confirm(self):
        if self.finished or not self.selected:return
        indices=tuple(sorted(self.selected))
        name=self.app.profiles[self.app.profile]
        suffix=self.app.account.get().strip()[-4:]
        if messagebox.askyesno("确认同步所选表情",
                f"账号组合「{name}」   QQ 尾号 {suffix}\n\n{self.counts()}\n\n"
                f"仅添加勾选的 {len(indices)} 张表情，包含其他页面勾选的图片。确认继续吗？",
                default="no",parent=self.app.root):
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
