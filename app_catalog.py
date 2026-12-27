"""Resolve explicitly requested installed applications from trusted local inventory.
No model-supplied executables, code, command arguments, network or recursive search.
"""
import os, re, subprocess, winreg
from pathlib import Path
import task_local as tasks

STAR_NAMES={"崩铁","崩坏：星穹铁道","崩坏:星穹铁道","崩坏星穹铁道","honkaistarrail","starrail"}
LAUNCHERS={"米哈游启动器","mihoyolauncher","hoyoplay"}
CATALOG=(("崩坏：星穹铁道",STAR_NAMES,LAUNCHERS,("games","Star Rail Game","StarRail.exe"),"miHoYo"),)

def validate_signed(path,publisher):
    env=dict(os.environ,ZDESK_SIGNED_APP=str(path))
    env["PSModulePath"]=str(Path(os.environ["SystemRoot"])/"System32"/"WindowsPowerShell"/"v1.0"/"Modules")
    command="[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); Import-Module Microsoft.PowerShell.Security -ErrorAction Stop; $s=Get-AuthenticodeSignature -LiteralPath $env:ZDESK_SIGNED_APP; if ($s.Status -eq 'Valid' -and $s.SignerCertificate) { $s.SignerCertificate.Subject }"
    try:
        r=subprocess.run(["powershell.exe","-NoLogo","-NoProfile","-NonInteractive","-Command",command],env=env,capture_output=True,encoding="utf-8",errors="replace",timeout=10,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        return r.returncode==0 and bool(re.search(r'(?:CN|O)="?'+re.escape(publisher)+r'\b',r.stdout,re.I))
    except (OSError,subprocess.TimeoutExpired):return False

def resolve(name,apps,signature=validate_signed):
    found=tasks.choose_installed(name,apps)
    if found:return found
    norm=tasks.normalize_app(name)
    for title,aliases,launchers,relative,publisher in CATALOG:
        if norm not in aliases:continue
        paths={}
        for app in apps:
            if tasks.normalize_app(str(app.get("Name",""))) not in launchers:continue
            try:
                base=Path(str(app["AppID"]))
                if not base.is_absolute() or base.name.casefold()!="launcher.exe" or not base.is_file():continue
                root=base.parent.resolve(strict=True)
                exe=root.joinpath(*relative).resolve(strict=True)
                # Reject reparse redirects escaping the known launcher directory.
                if not exe.is_relative_to(root) or exe.name.casefold()!=relative[-1].casefold() or not exe.is_file():continue
                if signature(exe,publisher):paths[str(exe).casefold()]=exe
            except (OSError,KeyError,ValueError):continue
        if len(paths)==1:
            return {"Name":title,"AppID":str(next(iter(paths.values()))),"catalog":True}
    return None

def window_matches(name,title,exe):
    key=tasks.normalize_app(name)
    for _,aliases,_,relative,_ in CATALOG:
        if key in aliases:return Path(exe).name.casefold()==relative[-1].casefold()
    aliases=tasks.APP_ALIASES.get(key,(key,))
    return any(len(x)>=2 and (x in tasks.normalize_app(title) or x==tasks.normalize_app(Path(exe).stem)) for x in aliases)


DOCUMENT_APPS={"wps":("wps.exe","Zhuhai Kingsoft Office Software"),"word":("WINWORD.EXE","Microsoft Corporation")}

def document_app(name,signature=validate_signed):
    norm=tasks.normalize_app(name)
    norm={"wpsoffice":"wps","wps文字":"wps","microsoftword":"word"}.get(norm,norm)
    if norm not in DOCUMENT_APPS:return None
    exe,publisher=DOCUMENT_APPS[norm];paths={}
    for hive in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
        for view in (0,winreg.KEY_WOW64_32KEY,winreg.KEY_WOW64_64KEY):
            try:
                with winreg.OpenKey(hive,"Software\\Microsoft\\Windows\\CurrentVersion\\App Paths\\"+exe,0,winreg.KEY_READ|view) as key:
                    raw,kind=winreg.QueryValueEx(key,None)
                if kind not in (winreg.REG_SZ,winreg.REG_EXPAND_SZ):continue
                path=Path(os.path.expandvars(raw.strip().strip('"'))).resolve(strict=True)
                if path.name.casefold()!=exe.casefold() or not path.is_absolute() or not path.is_file():continue
                paths[str(path).casefold()]=path
            except (OSError,ValueError,AttributeError):continue
    if len(paths)!=1:return None
    path=next(iter(paths.values()))
    return path if signature(path,publisher) else None

def open_document_in(name,path,cancelled=lambda:False):
    """Only launch a freshly verified regular document through a signed known editor."""
    p=Path(path)
    if not p.is_absolute() or not p.is_file() or p.suffix.casefold() not in (".docx",".txt",".md",".xlsx",".csv"):
        raise ValueError("仅支持本次已回读验证的本地文档")
    exe=document_app(name)
    if not exe:raise RuntimeError("无法唯一验证所需编辑器的安装路径")
    if cancelled():return ""
    subprocess.Popen([str(exe),str(p)],shell=False,cwd=str(exe.parent))
    return "已真实发出 "+name+" 打开文档的请求；窗口显示仍需核对。"
