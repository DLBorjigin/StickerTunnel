"""StickerTunnel's shared Tk palette, glass surfaces, controls and modal dialogs."""
import ctypes
from functools import lru_cache
from sticker_art import distorted_face, penguin
import tkinter as tk
from tkinter import ttk, font as tkfont
from PIL import Image, ImageDraw, ImageTk, ImageColor

BG="#090f17"
WHITE="#131e2b"
INK="#f2f7ff"
MUTE="#b2c3d5"
TEAL="#77ead7"
BLUE="#8ecaff"
LIGHT="#243446"
RED="#ff998c"
AMBER="#ffcf85"
scale=1.0
family="Microsoft YaHei UI"


def px(n):
    return round(n*scale)


def font(size=14,bold=False):
    # Shared role sizes for body, section heading, page heading and figures.
    role=15 if size<=16 else 19 if size<=20 else 23 if size<=26 else 36
    return (family,-px(role),"bold" if role>15 or (bold and size>=15) else "normal")


def dark_bar(root):
    try:
        hwnd=ctypes.windll.user32.GetParent(root.winfo_id())
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd,20,ctypes.byref(ctypes.c_int(1)),4)
    except (AttributeError,OSError):pass


def install(root,override=None):
    global scale,family
    dpi=float(root.tk.call("tk","scaling"))*.75
    scale=override or max(1,min(round(dpi*4)/4,(root.winfo_screenheight()-90)/650,(root.winfo_screenwidth()-36)/875))
    family=next((n for n in ("Microsoft YaHei UI","微软雅黑","Noto Sans SC","Segoe UI") if n in tkfont.families(root)),"TkDefaultFont")
    root.brand_icons=[ImageTk.PhotoImage(distorted_face(n),master=root) for n in (64,48,32,24,20,16,128,256)]
    root.iconphoto(True,*root.brand_icons)
    dark_bar(root)
    style=ttk.Style(root)
    if style.theme_use()!="clam":style.theme_use("clam")
    style.configure("TCombobox",font=font(),padding=px(6),arrowsize=px(14),
                    arrowcolor=INK,fieldbackground=WHITE,background=WHITE,
                    bordercolor="#364959",lightcolor=WHITE,darkcolor=WHITE)
    style.map("TCombobox",fieldbackground=[("readonly",WHITE)],selectbackground=[("readonly",WHITE)],
              foreground=[("disabled","#8697ac"),("readonly",INK)],selectforeground=[("readonly",INK)],
              arrowcolor=[("readonly",MUTE)],background=[("readonly",WHITE)])
    style.configure("Vertical.TScrollbar",background=LIGHT,troughcolor=BG,arrowcolor=MUTE,
                    bordercolor=WHITE,darkcolor=LIGHT,lightcolor=LIGHT)
    for key,value in dict(background=WHITE,foreground=INK,selectBackground="#24546b",
                          selectForeground=INK,font=font()).items():
        root.option_add("*TCombobox*Listbox."+key,value)
    root.option_add("*Checkbutton.selectColor","#23536b")
    root.option_add("*Checkbutton.activeForeground",INK)
    root.option_add("*Entry.insertBackground",INK)
    root.option_add("*Entry.selectBackground","#22546c")
    root.update_idletasks()


def label(parent,text="",size=14,color=INK,bold=False,**kw):
    if "wraplength" in kw:kw["wraplength"]=px(kw["wraplength"])
    return tk.Label(parent,text=text,font=font(size,bold),fg=color,bg=parent["bg"],anchor="w",
                    justify="left",borderwidth=0,padx=0,pady=0,**kw)


def rgb(color):
    return ImageColor.getrgb(color)


def blend(a,b,t):
    return tuple(round(x*(1-t)+y*t) for x,y in zip(rgb(a),rgb(b)))


@lru_cache(maxsize=48)
def sheet(width,height,bg,color,end,edge,radius):
    r=min(radius,height//2,width//2)
    mask=Image.new("L",(width*3,height*3))
    draw=ImageDraw.Draw(mask)
    draw.rounded_rectangle((0,0,width*3-1,height*3-1),r*3,fill=255)
    border=mask.resize((width,height),Image.Resampling.LANCZOS)
    im=Image.new("RGB",(width,height),bg)
    rim=Image.new("RGB",(1,height))
    rim.putdata([blend(edge,color,min(0.7,i/height)) for i in range(height)])
    im.paste(rim.resize(im.size),mask=border)
    mask=Image.new("L",mask.size)
    ImageDraw.Draw(mask).rounded_rectangle((3,3,width*3-4,height*3-4),max(0,r*3-3),fill=255)
    face=Image.new("RGB",(width,1))
    face.putdata([blend(color,end,i/width) for i in range(width)])
    im.paste(face.resize(im.size),mask=mask.resize(im.size,Image.Resampling.LANCZOS))
    return im


def glow(root):
    # Restricted to the outer edge, away from labels.
    im=Image.new("RGB",(90,4))
    for i in range(90):
        for j in range(4):
            strength=max(0,1-abs(i-23)/23,1-abs(i-64)/25)
            im.putpixel((i,j),blend(BG,"#398ec9" if i<45 else "#38aaa5",strength*(1-j/4)*.85))
    strip=tk.Label(root,bg=BG,bd=0)
    strip.pack(fill="x")
    strip.picture=ImageTk.PhotoImage(im.resize((px(2000),px(4))),master=root)
    strip.configure(image=strip.picture,width=1,height=px(4))


def margins(frame):
    # Narrow edge glows fade fully into the solid reading surface.
    for right,color in ((False,"#205393"),(True,"#166660")):
        im=Image.new("RGB",(30,110))
        for x in range(im.width):
            for y in range(im.height):
                dist=(y-(32 if not right else 77))/36
                im.putpixel((x,y),blend(BG,color,.34*(1-x/29)**2*max(0,1-dist*dist)**2))
        if right:im=im.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        strip=tk.Label(frame,bg=BG,bd=0,padx=0,pady=0)
        strip.place(bordermode="ignore",relx=int(right),anchor="ne" if right else "nw",width=px(28),relheight=1)
        def paint(e,strip=strip,im=im):
            strip.picture=ImageTk.PhotoImage(im.resize((e.width,e.height)),master=strip)
            strip.configure(image=strip.picture)
        strip.bind("<Configure>",paint)


class Progress(tk.Canvas):
    def __init__(self,parent):
        super().__init__(parent,bg=parent["bg"],height=px(7),width=1,bd=0,highlightthickness=0)
        self.percent=0
        self.bind("<Configure>",self.paint)

    def __setitem__(self,key,value):
        if key!="value":return super().__setitem__(key,value)
        self.percent=min(100,max(0,value))
        self.paint()

    def __getitem__(self,key):
        return self.percent if key=="value" else super().__getitem__(key)

    def paint(self,event=None):
        w=self.winfo_width()
        h=self.winfo_height()
        self.delete("all")
        if w<=h:return
        for fraction,color in ((1,"#293c50"),(self.percent/100,TEAL)):
            if fraction:
                self.create_line(h/2,h/2,h/2+max(1,(w-h)*fraction),h/2,
                                 capstyle="round",width=h,fill=color)


def surface(parent,padx=16,pady=12,color=WHITE,edge="#34485c",radius=18,**layout):
    outer=tk.Frame(parent,bg=parent["bg"],bd=0)
    if "column" in layout:outer.grid(**layout)
    else:outer.pack(**layout)
    skin=tk.Label(outer,bd=0,bg=outer["bg"])
    skin.place(x=0,y=0,relwidth=1,relheight=1)
    inner=tk.Frame(outer,bg=color,bd=0)
    inner.pack(expand=True,fill="both",padx=px(padx),pady=px(pady))
    def paint(event):
        if min(event.width,event.height)<8:return
        image=sheet(event.width,event.height,outer["bg"],color,color,edge,px(radius))
        skin.image=ImageTk.PhotoImage(image,master=skin)
        skin.configure(image=skin.image)
    outer.bind("<Configure>",paint)
    return inner


def icon(parent,kind,color=TEAL,size=38):
    n=px(size)
    im=Image.new("RGB",(160,160),parent["bg"])
    d=ImageDraw.Draw(im)
    if kind=="brand":
        im=distorted_face(n)
    else:
        fill=blend(parent["bg"],color,.105)
        d.ellipse((3,3,156,156),fill=fill,outline=blend(parent["bg"],color,.24),width=3)
        if kind=="qq":
            penguin(d,color)
        elif kind=="wx":
            # Two stacked, offset chat balloons.
            for x,y,col in ((39,43,blend(parent["bg"],color,.65)),(79,82,color)):
                d.rounded_rectangle((x-10,y-9,x+48,y+34),radius=17,outline=col,width=6)
                d.polygon([(x+2,y+28),(x+2,y+44),(x+17,y+32)],fill=col)
            for x in (88,107):d.ellipse((x,91,x+6,97),fill=color)
        if kind=="check":d.line([(39,80),(68,108),(122,51)],fill=color,width=12,joint="curve")
        if kind=="busy":
            d.arc((36,36,124,124),-75,202,fill=color,width=11)
            d.ellipse((71,71,89,89),fill=color)
        if kind=="alert":
            d.rounded_rectangle((74,35,86,91),6,fill=color)
            d.ellipse((72,108,88,124),fill=color)
    out=label(parent)
    out.image=ImageTk.PhotoImage(im.resize((n,n),Image.Resampling.LANCZOS),master=out)
    out.configure(image=out.image)
    return out


class Button(tk.Label):
    def __init__(self, parent, title, cmd, primary=False):
        self.enabled=True
        self.cmd=cmd
        self.primary=primary
        self.tone=None
        self.hover=False
        self.focused=False
        self.pad=15
        self.height_px=42
        super().__init__(parent,bg=parent["bg"],bd=0,highlightthickness=0,cursor="hand2",
                         text=title,takefocus=1,font=font(),compound="center",padx=0,pady=0)
        self.bind("<ButtonRelease-1>",self.click)
        self.bind("<Return>",lambda e:self.invoke())
        self.bind("<space>",lambda e:self.invoke())
        for event,prop,on in (("<Enter>","hover",True),("<Leave>","hover",False),
                              ("<FocusIn>","focused",True),("<FocusOut>","focused",False)):
            self.bind(event,lambda e,p=prop,v=on:self.flag(p,v))
        self.paint()

    def flag(self,key,value):
        setattr(self,key,value)
        self.paint()

    def click(self,e):
        if 0<=e.x<self.winfo_width() and 0<=e.y<self.winfo_height():self.invoke()

    def invoke(self):
        if str(self["state"])!="disabled":return self.cmd()

    def cget(self,key):
        if key=="state":return "normal" if self.enabled else "disabled"
        return super().cget(key)

    __getitem__=cget

    def configure(self,cnf=None,**kw):
        if cnf is not None or not kw:return super().configure(cnf,**kw)
        if "state" in kw:
            self.enabled=kw.pop("state")!="disabled"
            kw["takefocus"]=int(self.enabled)
        self.pad=kw.pop("padx",self.pad)
        self.height_px=2*kw.pop("pady",0)+24 if "pady" in kw else self.height_px
        if "bg" in kw:self.tone=kw.pop("bg")
        for k in ("activebackground","fg","activeforeground"):kw.pop(k,None)
        if kw:super().configure(**kw)
        self.paint()
    config=configure

    def paint(self):
        active=self.hover or self.focused
        disabled=self["state"]=="disabled"
        if disabled:
            start,end,rim,text="#141d28","#141d28","#273647","#8093a7"
        elif self.tone==RED:
            start,end,rim,text="#622d36","#47212c","#bc6268","#ffdfdb"
        elif self.tone==TEAL:
            start,end,rim,text="#1c405c","#154544","#458995","#aaf5ed"
        elif self.primary:
            start,end,rim,text="#78bcff","#6ae2d3","#befbff","#071e2b"
        else:
            start,end,rim,text="#1b2939","#1b2939","#3c5067",INK
        if active and not disabled:
            rim="#86e3f2"
            start,end=("#92dbff","#89f9df") if self.primary and self.tone!=RED else ("#25506a","#214557")
        w=tkfont.Font(root=self.master,font=self["font"]).measure(self["text"])+px(self.pad*2)
        h=px(self.height_px)
        self.skin=ImageTk.PhotoImage(sheet(max(w,20),h,self.master["bg"],start,end,rim,px(12)),master=self)
        super().configure(image=self.skin,fg=text,disabledforeground=text,
                          cursor="arrow" if disabled else "hand2")


button=Button


class Dialogs:
    def _ask(self,title,text,parent,*,error=False,entry=False,**kw):
        dlg=tk.Toplevel(parent,bg=BG)
        dlg.withdraw()
        dlg.title(title)
        dlg.transient(parent)
        dark_bar(dlg)
        box=tk.Frame(dlg,bg=BG,padx=px(24),pady=px(23))
        box.pack(fill="both",expand=True)
        label(box,title,19,RED if error else INK,True).pack(anchor="w")
        label(box,text,15,MUTE,wraplength=445).pack(anchor="w",pady=px(16))
        result=[]
        if entry:
            field=tk.Entry(box,bg=WHITE,fg=INK,font=font(),width=34,relief="flat",insertbackground=TEAL)
            field.pack(fill="x",ipady=px(7),pady=(0,px(15)))
        def done(ok=False):
            result.append((field.get() if ok else None) if entry else ok)
            dlg.destroy()
        row=tk.Frame(box,bg=BG)
        row.pack(fill="x")
        accept=button(row,"确定" if error or entry else "是，继续",lambda:done(True),True)
        accept.pack(side="right")
        focus=accept
        if not error:
            focus=button(row,"取消" if entry else "否，返回",done)
            focus.pack(side="right",padx=px(8))
        dlg.protocol("WM_DELETE_WINDOW",done)
        dlg.bind("<Escape>",lambda e:done())
        dlg.update_idletasks()
        x=parent.winfo_rootx()+(parent.winfo_width()-dlg.winfo_reqwidth())//2
        y=parent.winfo_rooty()+(parent.winfo_height()-dlg.winfo_reqheight())//2
        dlg.geometry(f"+{max(0,x)}+{max(0,y)}")
        dlg.deiconify()
        dlg.grab_set()
        (field if entry else focus).focus_set()
        dlg.wait_window()
        return result[0] if result else None

    askyesno=_ask
    askokcancel=_ask
    def showerror(self,*args,**kw):return self._ask(*args,error=True,**kw)
    def askstring(self,*args,**kw):return self._ask(*args,entry=True,**kw)


messagebox=simpledialog=Dialogs()
