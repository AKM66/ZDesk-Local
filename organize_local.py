"""Folder organization with exact preview and permission-scoped same-volume moves.
No recursive traversal, overwrite, guessed destination, or silent mutation."""
from dataclasses import dataclass
from pathlib import Path
import os,stat,itertools
import file_permissions as permissions

GROUPS={
    "文档":{".doc",".docx",".pdf",".txt",".md",".xls",".xlsx",".csv",".ppt",".pptx",".odt",".rtf"},
    "图片":{".png",".jpg",".jpeg",".gif",".bmp",".webp",".svg"},
    "音频":{".mp3",".wav",".m4a",".flac",".ogg"},
    "视频":{".mp4",".mkv",".mov",".avi",".webm"},
    "压缩包":{".zip",".7z",".rar",".tar",".gz"},
    "代码":{".py",".c",".h",".cpp",".hpp",".js",".ts",".html",".css",".json",".xml",".yaml",".yml"},
}
MAX_FILES=8
REPARSE=0x400; HIDDEN=0x2; SYSTEM=0x4

@dataclass(frozen=True)
class Move:
    source:str
    dest:str
    identity:tuple
@dataclass(frozen=True)
class Organization:
    root:str
    moves:tuple
    skipped:int
    counts:tuple

def _regular(p,folder=False):
    st=p.lstat()
    attrs=getattr(st,"st_file_attributes",0)
    if attrs & (REPARSE|HIDDEN|SYSTEM) or p.is_symlink():return None
    if not (stat.S_ISDIR(st.st_mode) if folder else stat.S_ISREG(st.st_mode)):return None
    if not folder and st.st_nlink!=1:return None
    return st

def _id(st):return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns)
def _group(p):return next((group for group,ext in GROUPS.items() if p.suffix.casefold() in ext),None)
def _root(raw):
    p=Path(raw)
    i=permissions.intent(p)
    if Path(i.resolved)!=p or _regular(p,True) is None:raise ValueError("仅支持明确的普通本机目录，不穿越链接或重解析点。")
    return p

def preview(root):
    source=_root(root)
    moves=[]; counts={}; skipped=0
    entries=list(itertools.islice(source.iterdir(),501))
    if len(entries)>500:raise ValueError("目录超过 500 项，请指定更小范围。")
    for entry in sorted(entries,key=lambda x:x.name.casefold()):
        try:st=_regular(entry);group=_group(entry)
        except OSError:skipped+=1;continue
        if not st or not group or entry.name.startswith("."):skipped+=1;continue
        target_dir=source/("ZDesk-"+group)
        dst=target_dir/entry.name
        if target_dir.exists() and _regular(target_dir,True) is None or dst.exists() or dst.is_symlink():
            skipped+=1;continue
        if Path(permissions.intent(dst).resolved)!=dst:skipped+=1;continue
        counts[group]=counts.get(group,0)+1
        moves.append(Move(str(entry),str(dst),_id(st)))
    if len(moves)>MAX_FILES:raise ValueError("本次发现 %d 个可分类文件，超过每次 %d 个的安全确认上限；请先指定较小目录。"%(len(moves),MAX_FILES))
    return Organization(str(source),tuple(moves),skipped,tuple(sorted(counts.items())))

def _validate(plan,m):
    root=_root(plan.root);src=Path(m.source);dst=Path(m.dest)
    group=_group(src)
    if src.parent!=root or not group or dst!=root/("ZDesk-"+group)/src.name:raise ValueError("源或目标超出所确认的整理范围")
    st=_regular(src)
    if st is None or _id(st)!=m.identity:raise RuntimeError("源文件已变更："+src.name)
    if dst.exists() or dst.is_symlink():raise FileExistsError("目标已存在："+str(dst))
    if dst.parent.exists() and _regular(dst.parent,True) is None:raise ValueError("目标目录不是普通目录")
    if Path(permissions.intent(src,"delete").resolved)!=src or Path(permissions.intent(dst,"create",True).resolved)!=dst:raise ValueError("实际路径改变")
    return src,dst

def intents(plan):
    if not isinstance(plan,Organization) or len(plan.moves)>MAX_FILES:raise ValueError("整理计划无效")
    items=[]
    for m in plan.moves:
        src,dst=_validate(plan,m)
        items.extend((permissions.intent(src,"delete"),permissions.intent(dst,"create",create_parent=True)))
    return tuple(items)

def description(plan):
    return "按类型整理预览（只移动，不覆盖，不递归）：\n"+"\n".join(m.source+" → "+m.dest for m in plan.moves)+"\n跳过已有目录、未知类型、链接或冲突："+str(plan.skipped)

def _move_nonreplace(src,dst):
    # Windows os.rename never replaces an existing destination. For the
    # portable unit-test path use an exclusive hard link then unlink.
    if os.name=="nt":os.rename(src,dst)
    else:
        os.link(src,dst,follow_symlinks=False)
        if _id(src.stat())!=_id(dst.stat()):raise RuntimeError("新旧文件身份校验失败")
        src.unlink()

def run(plan,progress=lambda _:None,cancelled=lambda:False):
    # Fail before moving anything if even a later move is no longer authorized.
    checked=intents(plan)
    for i in checked:permissions.require(i.requested,i.operation,i.create_parent)
    done=[]; reason=""
    for index,m in enumerate(plan.moves,1):
        if cancelled():reason="用户停止";break
        try:
            src,dst=_validate(plan,m)
            permissions.require(src,"delete")
            permissions.require(dst,"create",create_parent=True)
            progress("整理 %d/%d：%s"%(index,len(plan.moves),src.name))
            if cancelled():reason="用户停止";break
            dst.parent.mkdir(exist_ok=True)
            # Revalidate known parent immediately before performing the move.
            src,dst=_validate(plan,m)
            permissions.require(src,"delete")
            permissions.require(dst,"create",create_parent=True)
            _move_nonreplace(src,dst)
            st=_regular(dst)
            if src.exists() or st is None or _id(st)!=m.identity:raise RuntimeError("移动后的路径或文件身份未通过核验")
            done.append((str(src),str(dst)))
        except (OSError,ValueError,RuntimeError) as exc:
            reason=str(exc);break
    text=("已通过实际路径和文件身份核验移动 %d/%d 个文件。" %(len(done),len(plan.moves)))+"\n"+"\n".join(a+" → "+b for a,b in done)
    if reason:text+="\n未全部完成："+reason
    return {"verified":len(done)==len(plan.moves) and not reason,"moves":done,"message":text}
