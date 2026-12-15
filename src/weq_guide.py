"""Local walkthrough. Opening the guide neither reads nor submits credentials."""
import hashlib
import subprocess
import tkinter as tk
import webbrowser

from tunnel_core import ROOT
from tunnel_glass import label, button, messagebox, px, TEAL, BLUE, MUTE, WHITE, INK

RELEASE = "https://github.com/DevvveQ/WeQ/releases/tag/v2.8.4"
SETUP_NAME = "weQ-2.8.4-setup.exe"
SETUP_SHA = "b473bcd8bf6e50162ed66bc9fb3648a5d0bb2f49fbf320efc41c129e99e8c200"
HINT = "在 WeQ「设置 → 服务 → 浏览器访问」开启本机访问，复制访问令牌并粘贴到下方。"
STEPS = (
    ("登录同一个 QQ 号", "先登录电脑 QQ。在 WeQ 中选同一账号，选择「在线模式」并打开账号。"),
    ("开启本机浏览器访问", "进入 WeQ「设置 → 服务 → 浏览器访问」。\n打开「允许本机浏览器访问」，无需开启远程访问。"),
    ("复制端口和令牌", "查看本机地址，若显示 127.0.0.1:7690，端口就填 7690。点访问令牌旁的复制按钮。"),
    ("返回填写并预览", "填入 QQ 号、实际端口和刚复制的令牌，保存并返回。\n保持 WeQ 在线，退出电脑微信，点「预览差异」并按提示扫码。"),
)


def install_weq(parent):
    path = ROOT / "installers" / SETUP_NAME
    if not path.is_file():
        if not webbrowser.open(RELEASE):
            messagebox.showerror("无法打开浏览器", RELEASE, parent=parent)
        return
    if not messagebox.askyesno("启动 WeQ 安装程序",
            "将打开随包提供的 WeQ 2.8.4 安装向导。已安装可直接取消。请按向导确认，安装后返回此页。", parent=parent):
        return
    try:
        with path.open("rb") as f:
            valid = hashlib.file_digest(f, "sha256").hexdigest() == SETUP_SHA
        if not valid or path.is_symlink():
            messagebox.showerror("安装包校验失败", "未启动安装。请从 WeQ 官方发布页重新下载原版文件。", parent=parent)
            return
        subprocess.Popen([str(path)], cwd=path.parent)
    except OSError:
        messagebox.showerror("未能启动安装", "请检查解压目录内的 installers 文件夹，或从 WeQ 官方发布页安装。", parent=parent)


def guide(parent, back):
    page = tk.Frame(parent,bg=WHITE)
    head = tk.Frame(page,bg=WHITE)
    head.pack(fill="x")
    label(head,"初次登录  /  连接 WeQ",22,INK,True).pack(side="left")
    button(head,"返回设置",back,True).pack(side="right")
    label(page,"没有 WeQ？点下方按钮安装。已安装的用户直接从第 1 步开始。",14,MUTE).pack(anchor="w",pady=px(8))
    for i,(title,detail) in enumerate(STEPS,1):
        row=tk.Frame(page,bg=WHITE)
        row.pack(fill="x",pady=px(6))
        label(row,f"0{i}",16,TEAL,True,width=4).pack(side="left",anchor="n")
        label(row,title,16,INK,True).pack(anchor="w")
        label(row,detail,14,MUTE,wraplength=646).pack(anchor="w",pady=(px(3),0))
    label(page,"连接失败时请核对账号和端口。不要使用 MCP 令牌，也不要把访问令牌发给别人。",14,BLUE,wraplength=680).pack(anchor="w",pady=px(8))
    actions=tk.Frame(page,bg=WHITE)
    actions.pack(fill="x")
    bundled=(ROOT/"installers"/SETUP_NAME).is_file()
    button(actions,"安装 WeQ 2.8.4" if bundled else "下载 WeQ 2.8.4",lambda:install_weq(page.winfo_toplevel()),True).pack(side="left")
    if bundled:
        button(actions,"官方发布页",lambda:webbrowser.open(RELEASE)).pack(side="left",padx=px(9))
    label(actions,"安装文件  " + SETUP_NAME,14,MUTE).pack(side="left",padx=px(9))
    return page
