"""Validated local tools. Text from observations can never grant execution permission."""
import file_permissions as permissions
import re
from pathlib import Path
import task_local as tasks
import office_local
from PIL import ImageChops, ImageStat

SEPARATORS=re.compile(r'“[^”]*”|「[^」]*」|‘[^’]*’|"[^"]*"|(?:然后|接着|之后|同时(?=打开|搜索|查看|读取)|另外(?=打开|搜索|查看|读取)|并且|并(?=打开|搜索|查看|读取)|再(?=打开|搜索|查看|读取)|[；;])')
READ_SUFFIX=office_local.SUPPORTED_READ

def local_path(value):
    raw=value.strip().strip('“”"')
    if not re.fullmatch(r"[A-Za-z]:[\\/][^<>|*?\r\n]+",raw):return None
    # Exact local drive paths only; no URL, UNC, ADS, executable or guessed paths.
    if ":" in raw[2:] or any(x in ("..",".") for x in re.split(r"[\\/]",raw[2:])):return None
    return raw

def file_request(goal):
    value=tasks.command_text(goal)
    if tasks.read_only_question(value):return None
    m=re.fullmatch(r'(?:创建|新建)(?:文本)?文件\s*(.+?)\s*[，,；;]\s*(?:内容为|内容是|写入|内容[：:])\s*[“"](.{1,2000})[”"]',value,re.S)
    if m:
        path=local_path(m[1])
        if path and Path(path).suffix.casefold() in {".txt",".md"}:
            return {"kind":"create_text","path":path,"text":m[2],"label":"新建文本 "+path}
    m=re.fullmatch(r"(?:列出|查看|显示)(?:文件夹|目录)\s*(.+?)(?:中的文件|下的文件|的文件|的内容)?",value)
    if m:
        path=local_path(m[1])
        if path:return {"kind":"list_dir","path":path,"label":"列出目录 "+path}
    m=re.fullmatch(r"(?:读取|查看|显示)(?:文本)?文件\s*(.+)",value)
    if m:
        path=local_path(m[1])
        if path and Path(path).suffix.casefold() in READ_SUFFIX:
            return {"kind":"read_text","path":path,"label":"读取文件 "+path}
    return None

def split_chain(goal):
    value=tasks.command_text(goal)
    parts=[];start=0
    for m in SEPARATORS.finditer(value):
        if m[0][0] in '“「‘"':continue
        parts.append(value[start:m.start()].strip("，, "));start=m.end()
    parts.append(value[start:].strip("，, "))
    return parts if 1<=len(parts)<=8 and all(parts) else []

def tool_request(goal):
    return file_request(goal) or tasks.direct_request(goal)

def tool_chain(goal):
    if tasks.read_only_question(tasks.command_text(goal)):return None
    segments=split_chain(goal)
    if not segments:return None
    # Grouped, named built-ins and known websites can be opened independently.
    value=tasks.command_text(goal)
    group=re.fullmatch(r"(?:打开|启动)\s*(.+)",value)
    if group and len(segments)==1:
        names=[x.strip() for x in re.split(r"和|以及|、",group[1])]
        known=lambda x:x.casefold() in tasks.APPS or re.sub(r"(?:网页版|网站|官网|网页)$","",x.casefold()) in tasks.WEBSITES or tasks.normalize_app(x) in tasks.APP_ALIASES
        if 2<=len(names)<=8 and all(known(x) for x in names):
            segments=["打开"+x for x in names]
    out=[]
    for segment in segments:
        request=tool_request(segment)
        if request is None or request["kind"]=="unknown_web":return None
        out.append(request)
    return out

def validate_model_chain(goal, commands):
    """Only accept a lossless decomposition into explicit user-authored commands.
    A model cannot manufacture a URL, path, executable, query or extra instruction.
    """
    if not isinstance(commands,list) or not 1<=len(commands)<=8:return None
    source=tasks.command_text(goal)
    if tasks.read_only_question(source) or tasks.needs_review(source):return None
    position=0;out=[]
    for part in commands:
        if not isinstance(part,str) or not part.strip():return None
        part=part.strip()
        i=source.find(part,position)
        if i<0:
            # Some small local models label their proposal with a tool name.
            # Accept only known labels and reconstruct a substring of the original request.
            m=re.fullmatch(r"(open_app|open_url|search|list_dir|read_text)\s*:\s*(.+)",part,re.I)
            if m:
                verb={"open_app":"打开","open_url":"打开","search":"搜索","list_dir":"列出目录","read_text":"读取文件"}[m[1].lower()]
            else:
                m=re.fullmatch(r"(打开|启动|访问|搜索|列出目录|读取文件)\s*(.+)",part)
                if not m:return None
                verb=m[1]
            # Only normalize whitespace between the verb and its argument;
            # preserve the argument exactly (including spaces in file names).
            options=[verb+m[2],verb+" "+m[2]]
            found=[(source.find(v,position),v) for v in options if source.find(v,position)>=0]
            if not found:return None
            i,part=min(found)
        skipped=source[position:i]
        if re.sub(r"(?:然后|接着|之后|并且|并|再|同时|另外|，|,|；|;|\s)+","",skipped):return None
        request=tool_request(part)
        if request is None or request["kind"]=="unknown_web":return None
        position=i+len(part);out.append(request)
    if source[position:].strip(" ，,；;。"):return None
    return out

def run_read_tool(request, cancelled=lambda:False):
    if cancelled():return ""
    raw=local_path(request["path"])
    if not raw:raise ValueError("必须是用户明确指定的本机绝对路径")
    path=Path(raw)
    if request["kind"]=="list_dir":
        if not path.is_dir():raise ValueError("目录不存在")
        entries=[]
        # Never walk recursively or read file contents during listing.
        for i,p in enumerate(path.iterdir()):
            if cancelled():return ""
            if i>=60:
                entries.append("…（仅展示前 60 项）")
                break
            entries.append(("[目录] " if p.is_dir() else "[文件] ")+p.name[:150])
        return "已读取目录："+str(path)+"\n"+"\n".join(entries or ["（空目录）"])
    if request["kind"]=="read_text":
        if not path.is_file() or path.suffix.casefold() not in READ_SUFFIX:raise ValueError("仅允许明确指定的支持文件")
        if path.suffix.casefold() in {".docx",".xlsx"}:
            data=office_local.read_data(path)
            return "已读取文件："+str(path)+"\n"+data["text"][:3000]+("\n…（仅显示前 3000 字符）" if len(data["text"])>3000 else "")
        with path.open("rb") as f:raw=f.read(8193)
        if cancelled():return ""
        if b"\0" in raw:raise ValueError("这是二进制文件，未进行读取")
        try:content=raw[:8192].decode("utf-8-sig")
        except UnicodeDecodeError:content=raw[:8192].decode("gb18030",errors="replace")
        return "已读取文件："+str(path)+"\n"+content[:3000]+("\n…（只展示开头）" if len(raw)>8192 or len(content)>3000 else "")
    if request["kind"]=="create_text":
        if path.suffix.casefold() not in {".txt",".md"} or not path.parent.is_dir():raise ValueError("仅允许在已有目录创建新文本")
        # No overwrite or shell execution. Exclusive creation also prevents a race.
        if cancelled():return ""
        content=request["text"]
        if not isinstance(content,str) or not 1<=len(content)<=2000:raise ValueError("内容无效")
        approved=permissions.require(path,"create")
        path=Path(approved.resolved)
        if cancelled():return ""
        with path.open("x",encoding="utf-8",newline="") as f:f.write(content)
        if path.read_bytes()!=content.encode("utf-8"):
            raise RuntimeError("新文件已创建，但回读校验不匹配")
        return "已创建并回读核验："+str(path)
    raise ValueError("未授权的本地工具")

def observation_delta(previous,current):
    """A visible change is evidence of change, not proof that a task succeeded."""
    if previous.size!=current.size:return "窗口尺寸变化，重新观察"
    a=previous.convert("RGB").resize((96,64))
    b=current.convert("RGB").resize((96,64))
    score=sum(ImageStat.Stat(ImageChops.difference(a,b)).mean)/3
    return "界面有可见变化，继续核对目标" if score>1.3 else "未检测到明显界面变化，勿重复猜测操作"
