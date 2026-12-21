"""Build only from listed files into a fresh directory. Python 3.12 on Windows x64."""
from pathlib import Path
import re
from sticker_version import VERSION
import sys, subprocess, shutil, hashlib, tempfile, zipfile, argparse, importlib.metadata, urllib.request
from sticker_art import distorted_face
from weq_guide import SETUP_SHA, SETUP_NAME
from tunnel_services import AGENT_SHA

SRC=Path(__file__).resolve().parent
BASE=SRC.parent
NAME=f"StickerTunnel-{VERSION}"
WORK=BASE/"work"/f"build-{VERSION}"
OUT=BASE/"releases"/f"{NAME}-GitHub"
WEQ_URL="https://github.com/DevvveQ/WeQ/releases/download/v2.8.4/"+SETUP_NAME
WX_URL="https://github.com/thisnick/agent-wechat/releases/download/v4.6.2/wx-v4.6.2-win32-x64.exe"
MODULES="""bridge cleanup_review duplicate_cleanup qq_import qq_originals qq_recovery space_review
sticker_art sticker_capacity sticker_sync sticker_version sync_filter sync_picker sync_profiles tunnel_core
tunnel_glass tunnel_services visual_match weq weq_guide""".split()
TESTS="""bridge duplicate_cleanup profiles_selection qq_import qq_originals reliability sticker_capacity
agent_startup sync_login sync_settings tunnel_sync visual_match weq weq_guide""".split()


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def version_file(stage):
    numbers=tuple(map(int,VERSION.split(".")))+(0,)
    path=stage/"version.txt"
    path.write_text(f"""VSVersionInfo(
    ffi=FixedFileInfo(filevers={numbers},prodvers={numbers},mask=63,flags=0,OS=0x40004,fileType=1,subtype=0,date=(0,0)),
    kids=[StringFileInfo([StringTable('080404B0',[
        StringStruct('FileDescription','StickerTunnel'),
        StringStruct('ProductName','StickerTunnel'),
        StringStruct('OriginalFilename','StickerTunnel.exe'),
        StringStruct('FileVersion','{VERSION}'),
        StringStruct('ProductVersion','{VERSION}')])]),
        VarFileInfo([VarStruct('Translation',[2052,1200])])])""",encoding="utf8")
    return path


def check_versions():
    readme=(DOCS/"README.md").read_text(encoding="utf8")
    guide=(PUBLIC/"使用说明.txt").read_text(encoding="utf8")
    changelog=(DOCS/"CHANGELOG.md").read_text(encoding="utf8")
    link=f"https://github.com/DLBorjigin/StickerTunnel/releases/download/v{VERSION}/{NAME}-Windows-x64.zip"
    for content in (readme,guide):
        if set(re.findall(r"(?<![\d.])\d+\.\d+\.\d+(?![\d.])",content)) - {VERSION,"2.8.4","4.6.2"}:
            raise ValueError("请核对使用说明、下载地址和组件版本")
    if (link not in readme or not guide.startswith("StickerTunnel "+VERSION+" ")
            or changelog.partition("## ")[2].splitlines()[:1]!=[VERSION]):
        raise ValueError("文档与当前版本不一致，请检查 README、更新记录和使用说明")


def freeze(stage):
    icon=stage/"StickerTunnel.ico"
    sizes=[16,20,24,32,40,48,64,128,256]
    distorted_face(256).save(icon,sizes=[(i,i) for i in sizes],
                             append_images=[distorted_face(i) for i in sizes[:-1]])
    subprocess.run([sys.executable,"-m","PyInstaller","--onedir","--windowed","--noupx",
        "--log-level","WARN","--name","StickerTunnel","--icon",str(icon),"--version-file",str(version_file(stage)),
        "--workpath",str(stage/"build"),"--specpath",str(stage),"--distpath",str(stage/"dist"),
        "--exclude-module","cryptography","--exclude-module","numpy","--exclude-module","pytest",
        str(SRC/"sticker_sync.py")],cwd=stage,check=True)
    return stage/"dist"/"StickerTunnel"


PUBLIC=SRC/"public"
# The development workspace stores templates here. Public checkouts use the
# repository root as the one canonical copy of each user-facing document.
DOCS=PUBLIC if (PUBLIC/"README.md").is_file() else BASE
IGNORE=PUBLIC/"gitignore" if DOCS==PUBLIC else BASE/".gitignore"


def copy(src,dest):
    if src.is_symlink() or not src.is_file():
        raise ValueError("缺少常规文件 "+str(src))
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src,dest)


def prepare(fetch):
    check_versions()
    WORK.mkdir(parents=True,exist_ok=True)
    for path,url,expected in [(WORK/SETUP_NAME,WEQ_URL,SETUP_SHA),
                               (BASE/"runtime/agent-wechat/wx.exe",WX_URL,AGENT_SHA)]:
        if not path.exists() and fetch:
            path.parent.mkdir(parents=True,exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as stream:
                tmp=Path(stream.name)
                with urllib.request.urlopen(url, timeout=180) as response:
                    shutil.copyfileobj(response,stream)
            if digest(tmp)!=expected:
                raise ValueError("依赖校验失败 "+path.name)
            tmp.rename(path)
        if not path.is_file() or path.is_symlink() or digest(path)!=expected:
            raise ValueError("缺少已验证的依赖 "+str(path))


def complete(app):
    prepare(False)
    copy(WORK/SETUP_NAME,app/"installers"/SETUP_NAME)
    copy(BASE/"runtime/agent-wechat/wx.exe",app/"runtime/agent-wechat/wx.exe")
    for name in ("Agent-WeChat","libffi","OpenSSL","Tcl","WeQ"):
        path=PUBLIC/"licenses"/(name+".txt")
        copy(path,app/"licenses"/path.name)
    copy(Path(sys.base_prefix)/"LICENSE.txt",app/"licenses/Python.txt")
    copy(Path(sys.base_prefix)/"tcl/tk8.6/license.terms",app/"licenses/Tk.txt")
    for name,dest in (("pillow","Pillow.txt"),("pyinstaller","PyInstaller.txt")):
        dist=importlib.metadata.distribution(name)
        lic=next(f for f in dist.files if ".dist-info/licenses/" in f.as_posix() and f.name in ("LICENSE","COPYING.txt"))
        copy(Path(dist.locate_file(lic)),app/"licenses"/dest)
    copy(PUBLIC/"使用说明.txt",app/"使用说明.txt")
    for doc in ("THIRD_PARTY_NOTICES.md","PRIVACY.md"):
        copy(DOCS/doc,app/doc)


def archive(folder,zip_path,root):
    with zipfile.ZipFile(zip_path,"x",compression=zipfile.ZIP_DEFLATED,compresslevel=6) as out:
        for path in sorted(folder.rglob("*")):
            rel=path.relative_to(folder)
            if path.is_symlink() or set(rel.parts)&{"work","data","profiles","__pycache__",".git","logs"}:
                raise ValueError("出现非发布内容 "+str(rel))
            if path.is_file():
                if path.name.lower() in ("preferences.json","sync.json","local.json","api-token","selected-profile.json"):
                    raise ValueError("仅允许发布干净的构建")
                out.write(path,root+"/"+rel.as_posix(),compress_type=zipfile.ZIP_STORED if path.name==SETUP_NAME else zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(zip_path) as z:
        if z.testzip():raise ValueError("压缩包校验失败")


def package(app,out):
    repo=out/"repository"
    release=out/"Release"
    release.mkdir(parents=True,exist_ok=False)
    for module in MODULES+["publish"]+["test_"+test for test in TESTS]:
        copy(SRC/(module+".py"),repo/"src"/(module+".py"))
    copy(PUBLIC/"使用说明.txt",repo/"src/public/使用说明.txt")
    for name in ("README.md","PRIVACY.md","THIRD_PARTY_NOTICES.md","CHANGELOG.md","requirements.txt"):
        copy(DOCS/name,repo/name)
    copy(IGNORE,repo/".gitignore")
    for name in ("main","settings","guide","icon"):
        copy(PUBLIC/"docs"/(name+".png"),repo/"src/public/docs"/(name+".png"))
    for name in ("Agent-WeChat","libffi","OpenSSL","Tcl","WeQ"):
        path=PUBLIC/"licenses"/(name+".txt")
        copy(path,repo/"src/public/licenses"/path.name)
    copy(PUBLIC/"docs/download.svg",repo/"src/public/docs/download.svg")
    userzip=release/(NAME+"-Windows-x64.zip")
    sourcezip=out/(NAME+"-source.zip")
    archive(repo,sourcezip,NAME)
    archive(app,userzip,"StickerTunnel")
    (release/"SHA256SUMS.txt").write_text(digest(userzip)+"  "+userzip.name+"\n",encoding="ascii")
    (out/"校验值.txt").write_text(digest(sourcezip)+"  "+sourcezip.name+"\n"+digest(userzip)+"  Release/"+userzip.name+"\n",encoding="utf8")
    print(out)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--fetch",action="store_true",help="download missing pinned releases from GitHub")
    args=parser.parse_args()
    if OUT.exists():raise SystemExit("输出目录已存在，请先另存原构建。")
    prepare(args.fetch)
    stage=Path(tempfile.mkdtemp(prefix="build-",dir=WORK))
    app=freeze(stage)
    complete(app)
    package(app,OUT)
