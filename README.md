<p align="center"><img src="src/public/docs/icon.png" width="80" alt="Distorted Face"></p>

若有需要，欢迎随时在这里/通过邮箱DulaanBorjigin@outlook.com/通过小红书NLD721肘我  

# StickerTunnel

在 Windows 上整理微信和 QQ 的收藏表情。可以双向补齐、单向挑选、检查重复，也可以只整理某一边。操作在后台运行。

**首次使用**　请到本仓库的 **Releases** 下载 `StickerTunnel-0.4.0-Windows-x64.zip`。完整解压到个人可写目录，双击 `StickerTunnel.exe`。不需要额外安装 Python。

![StickerTunnel 同步收藏主界面](src/public/docs/main.png)

## 第一次连接

1. 需要Windows x64电脑和本人QQ、微信账号。打开「连接设置 → 初次登录」，如果没有安装过WeQ的话，点击「安装 WeQ 2.8.4」。这会在校验后打开原版安装向导。已安装可跳过。
2. 先登录电脑 QQ。在 WeQ 中打开同一账号，并启用在线模式。进入「设置 → 服务 → 浏览器访问」，开启「允许本机浏览器访问」。没有必要打开远程访问。
3. 复制浏览器访问令牌，填入 StickerTunnel。端口取自WeQ显示的本机地址，例如 `127.0.0.1:7690` 对应 `7690`。填写目标 QQ 号，保存并返回。
4. 保持 QQ 和 WeQ 在线，退出电脑微信。点「预览差异」，在需要时用对应微信扫码确认。确认账号和方向后，再点「选择表情」选择需要传递的表情。

<details><summary>查看连接设置和初次登录引导</summary>

![连接设置](src/public/docs/settings.png)

![初次登录](src/public/docs/guide.png)

</details>

## 操作范围

| 操作 | 会发生什么 |
| --- | --- |
| 预览差异 | 读取两边收藏、缓存原图并比对 |
| 选择表情 | 选择想要同步的表情 |
| 全部同步 | 把所选方向的缺失项全部传递 |
| 清理重复 | 移除重复的表情 |
| 批量删除 | 较早收藏排在前面，显示还需删除的数量，删除前再次确认并备份 |

QQ 上限默认500张，勾选SVIP后1000张。实际限制由平台决定。容量不足时可以排除待导入项、选择删除已有收藏或退出。为防止误删，原图无法核实的收藏不可勾选删除，可点「隐藏无图」。写入结果待核对时，请先按界面提示核对目标收藏，避免反复提交。

## 常见问题

- **WeQ 提示离线或令牌错误**　确认同一 QQ 已在本机和 WeQ 在线，端口取自「浏览器访问」，使用该页的访问令牌。令牌更新后应重新填入。
- **微信扫码过期**　退出电脑微信后点「重新登录微信」。切换账号时请创建新的账号组合。
- **部分动图无法转换**　可按需提供 FFmpeg，放在 `runtime/ffmpeg/ffmpeg.exe` 或加入 PATH。超长动图可选择生成加速副本。特殊编码和超限文件仍可能跳过。
- **迁移或升级**　先退出程序，备份个人的 `work` 和 `data`。不要将使用过的程序目录上传到仓库。Windows 加密保存的令牌换电脑后需重新填写。

本项目是独立第三方工具，操作可能影响真实账号和其他设备。请先备份，遵守平台规则，仅用于本人有权管理的收藏。随包 WeQ 限非商业使用。参阅 [隐私说明](PRIVACY.md) 和 [第三方许可](THIRD_PARTY_NOTICES.md)。

## 从源码运行和构建

在 Windows x64 上使用带 Tcl/Tk 的 Python 3.12。在仓库根目录执行下列命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s src
.\.venv\Scripts\python.exe src\publish.py --fetch
```

构建命令会按需从上游 GitHub 下载校验值固定的两个组件，使用本机 Python 生成独立的 Windows 包。若无法联网，可将原版 [WeQ 安装包](https://github.com/DevvveQ/WeQ/releases/tag/v2.8.4) 放入 `work/publish-040/weQ-2.8.4-setup.exe`，把 [Agent WeChat 的 wx-v4.6.2-win32-x64.exe](https://github.com/thisnick/agent-wechat/releases/tag/v4.6.2) 放到 `runtime/agent-wechat/wx.exe`。命令不带 `--fetch` 时只用本地依赖。

调试 GUI 可运行 `.venv\Scripts\python.exe src\sticker_sync.py`。产物在 `releases/StickerTunnel-0.4.0-GitHub` 下。重新构建前请将旧产物另存。
