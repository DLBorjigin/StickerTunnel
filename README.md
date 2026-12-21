<div align="center">

<img src="src/public/docs/icon.png" width="78" alt="StickerTunnel 图标">

# StickerTunnel

**让微信和 QQ 用上同一套收藏表情**

选取想要交换的部分表情，或一次补齐两边缺少的表情。同步在后台进行，不会接管鼠标或键盘。

<a href="https://github.com/DLBorjigin/StickerTunnel/releases/download/v0.4.1/StickerTunnel-0.4.1-Windows-x64.zip"><img src="src/public/docs/download.svg" width="262" alt="下载 Windows x64 版 ZIP"></a>

**[下载 Windows 版 v0.4.1](https://github.com/DLBorjigin/StickerTunnel/releases/download/v0.4.1/StickerTunnel-0.4.1-Windows-x64.zip)**　·　[所有版本](https://github.com/DLBorjigin/StickerTunnel/releases)　·　[更新记录](CHANGELOG.md)

[下载解压](#下载解压)　·　[连接 QQ](#连接-qq)　·　[试传一张](#试传一张)　·　[常见问题](#常见问题)　·　[反馈](#反馈)

</div>

> **第一次用？** 请在 Windows 电脑上点上方下载按钮。解压后双击 `StickerTunnel.exe`，先点右上角的 **连接设置**。手机不可以喵，mac不可以喵，需要windows谢谢喵。

<p align="center"><img src="src/public/docs/main.png" width="740" alt="同步收藏主界面。右上角是连接设置，右下角是预览差异和选择表情。"></p>

## 下载解压

1. 下载 **`StickerTunnel-0.4.1-Windows-x64.zip`**。如果打开的是发布页，展开 **Assets（附件）**，选文件名含 `Windows-x64` 的 ZIP。绿色 **Code → Download ZIP** 和 **Source code** 提供的是源码，里面没有可直接运行的程序。
2. 在「下载」文件夹找到这个 ZIP，右键选择 **全部解压缩**，解压到自己喜欢的的位置。
3. 打开解压出来的 **StickerTunnel** 文件夹，双击 **StickerTunnel.exe**。如果看不到扩展名，找类型为「应用程序」的 **StickerTunnel**。请保留旁边的 `_internal`、`runtime` 和 `installers` 文件夹。

StickerTunnel 解压即可使用，无需安装 Python。连接 QQ 用到的 **WeQ** 无需自行下载因为作者已附上，下面将会讲解安装流程。需要准备好电脑 QQ 和可扫码确认的手机微信喵。

## 连接 QQ

**先在电脑上登录 QQ**，再按下面的顺序操作。WeQ 负责让 StickerTunnel 连接这台电脑上的 QQ。

1. **在 StickerTunnel 里**，点右上角 **连接设置 → 初次登录 → 安装 WeQ 2.8.4**。按向导安装并打开 WeQ。已经装好就直接打开。
2. **在 WeQ 里**，选和电脑 QQ 相同的账号，选择 **在线模式**，点 **打开账号**。确认账号在线。
3. 打开 WeQ 的 **设置 → 服务 → 浏览器访问**，开启 **允许本机浏览器访问**。只需本机访问。复制这一页的 **访问令牌**，不是 MCP 令牌哦。
4. **回到 StickerTunnel**，点 **返回设置**。按下表填好三项，点 **保存设置并返回**。

| 填写项 | 在哪里找 | 怎么填 |
| :--- | :--- | :--- |
| QQ 号 | 电脑 QQ 和 WeQ 当前登录的账号 | 填同一个 QQ 号 |
| WeQ 端口 | WeQ「浏览器访问」的本机地址 | 例如地址是 `127.0.0.1:7690`，只填 `7690`。**以你的地址为准** |
| WeQ 令牌 | 同一页「访问令牌」旁的复制按钮 | 直接粘贴。请勿发给他人或截图公开。**也不要让作者看到哦** |

| ① 从右上角进入「初次登录」 | ② 左下角安装 WeQ，右上角返回设置 |
| :---: | :---: |
| [![连接设置，包含 QQ 号、端口和令牌](src/public/docs/settings.png)](src/public/docs/settings.png) | [![初次登录，包含安装 WeQ 入口](src/public/docs/guide.png)](src/public/docs/guide.png) |

## 试传一张防止大量传输失败浪费时间

以把微信里的表情加到 QQ 为例。

1. 保持 **电脑 QQ 和 WeQ 在线**，退出电脑微信，手机微信保持登录。回到 StickerTunnel，选 **微信 → QQ**。
2. 点 **预览差异**。如果出现二维码，用对应的手机微信扫码并确认。预览只比对收藏，不增删表情。
3. 看到待添加数量后，点 **选择表情**，勾选一张，点 **同步所选…**。核对方向和数量再确认。
4. 完成后，打开目标 QQ 的聊天窗口，点 **表情 → 收藏**，看看刚选的那张。若预览显示 0 张，先核对账号和方向，两边可能已经有相同的表情。

> **只想挑几张的话** 继续用「选择表情」。「全部同步…」会补齐所选方向的所有缺失项。同步过程中请保留 QQ 和 WeQ 在线。

## 整理收藏

| 想做什么 | 该点哪里 |
| :--- | :--- |
| 两边互相补齐 | 选「双向同步」，先「预览差异」，确认后点「全部同步…」 |
| 换一对微信和 QQ | 顶部「账号组合 → ＋ 添加账号组合」，为新组合单独配置 |
| 清理重复导入的副本 | 点「清理重复」，核对保留项和移除项后再确认 |
| 收藏快满了 | 点「批量删除」，从较早的收藏开始勾选。也可在同步时排除待导入的图片 |

删除会影响账号里的真实收藏，请先备份。无法核实原图的已有收藏会受到保护。QQ 同步上限默认 500 张，勾选「QQ 为 SVIP」后按 1000 张计算，实际容量由平台决定。

## 常见问题

<details>
<summary><b>下载后只有 src 和一堆代码，找不到程序</b></summary>

这是不小心下载了源码的效果。请到 [发布页](https://github.com/DLBorjigin/StickerTunnel/releases/latest) 的 Assets 区，下载文件名以 `-Windows-x64.zip` 结尾的附件。完整解压，再找 `StickerTunnel.exe`。

</details>

<details>
<summary><b>电脑 QQ 在线，WeQ 却显示离线，或者提示令牌错误</b></summary>

确认两个窗口中是同一个 QQ 号，并在 WeQ 里选择在线模式。回到 WeQ 的「设置 → 服务 → 浏览器访问」，确认本机访问已开启。重新核对地址末尾的端口，复制最新的访问令牌并保存。

</details>

<details>
<summary><b>微信服务未启动，或提示本机 6179 端口正在使用</b></summary>

6179 是微信组件使用的本机端口。请保留 WeQ 页面显示的端口，不要把它改成 6179。

新版会自动重建旧版首次启动留下的空登录目录。保存工作、退出旧版并备份原目录，重启电脑后把新版完整解压到原程序目录，保留 `work` 和 `data`。只打开一份 StickerTunnel，点「重新登录微信」。若仍有问题，请反馈完整报错文字，勿删除登录文件。

</details>

<details>
<summary><b>扫码过期，或电脑微信重新登录后连接断开</b></summary>

退出电脑微信后点右上角「重新登录微信」，用对应的手机微信扫码。网络暂时出错时先重试原操作。

</details>

<details>
<summary><b>QQ 写入结果待核对，或有些表情没有传过去</b></summary>

先看目标 QQ 的「表情 → 收藏」，对照缩略图。找到了就点「重新核对」。没找到时先检查容量，再点「仅重试这张」。请勿重复提交整批。

部分特殊动图需要可选的 FFmpeg，可放在 `runtime/ffmpeg/ffmpeg.exe` 或加入 PATH。超长动图可在设置中允许另做加速副本，原图保留。

</details>

<details>
<summary><b>如何更新，哪些文件要保留？</b></summary>

退出旧版，备份原目录。将新版解压到原来的程序目录，确保新旧 `StickerTunnel.exe` 位置相同。`work` 里有账号配置和同步记录，`data` 里有表情及备份。请保留这两个文件夹，不要公开或转发使用过的程序目录。换电脑后需重新填写本机加密保存的令牌。

</details>

## 反馈

遇到问题可以[提交反馈](https://github.com/DLBorjigin/StickerTunnel/issues)，请写明软件版本、卡在哪一步和报错文字。**截图后请遮挡账号、令牌和二维码。**

若有需要，欢迎随时在这里/通过邮箱DulaanBorjigin@outlook.com/通过小红书NLD721肘我

StickerTunnel 是独立第三方工具，仅用于管理本人有权操作的收藏。随附 WeQ 仅供非商业使用。请阅读 [隐私说明](PRIVACY.md) 和 [第三方许可](THIRD_PARTY_NOTICES.md)。

---

<details>
<summary><b>开发者入口 · 从源码运行和构建</b></summary>

在 Windows x64 上使用带 Tcl/Tk 的 Python 3.12。在仓库根目录执行下列命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s src
.\.venv\Scripts\python.exe src\publish.py --fetch
```

构建命令会按需从上游 GitHub 下载校验值固定的两个组件，使用本机 Python 生成独立的 Windows 包。若无法联网，可将原版 [WeQ 安装包](https://github.com/DevvveQ/WeQ/releases/tag/v2.8.4) 放入 `work/build-0.4.1/weQ-2.8.4-setup.exe`，把 [Agent WeChat 的 wx-v4.6.2-win32-x64.exe](https://github.com/thisnick/agent-wechat/releases/tag/v4.6.2) 放到 `runtime/agent-wechat/wx.exe`。命令不带 `--fetch` 时只用本地依赖。

调试 GUI 可运行 `.venv\Scripts\python.exe src\sticker_sync.py`。产物在 `releases/StickerTunnel-0.4.1-GitHub` 下。重新构建前请将旧产物另存。

</details>
