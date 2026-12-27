"""Bounded, exact local task referents. No file contents or screen/audio data.

Records are accepted only from callers that already verified tool results.
This store preserves provenance (read/created; requested vs actual launch),
not permissions. Resolved tasks must use the normal router and guards.
"""
from contextlib import contextmanager
from pathlib import Path
import file_permissions as permissions
import json
import math
import os
import re
import stat
import tempfile
import threading
import time
import office_local as office

ROOT=permissions.state_root()
DEFAULT_FILE=ROOT/"task_context.json"
SCHEMA=1
MAX_FILES=24
MAX_DIRECTORIES=12
MAX_APPS=12
MAX_BYTES=96*1024
RECENT_SECONDS=4*60*60
LAST_SECONDS=30*24*60*60

class ContextError(RuntimeError):
    """The requested antecedent cannot be resolved reliably."""

_DOCUMENT={".docx",".txt",".md"}
_TABLE={".xlsx",".csv"}
_SENSITIVE=re.compile(r"密码|口令|验证码|密钥|身份证|银行卡|password|passwd|credentials|api[_ -]?key|access[_ -]?token|secret",re.I)
# A stored pathname may include command separators, but cannot be automatically
# expanded into task text in that case.
_UNSAFE_INSERT=re.compile(r'[\x00-\x1f“”‘’"\'「」『』，,；;<>|。！!?？]|然后|接着|之后|并输入|并打开|并执行|再打开')
NEGATED=re.compile(r"不要|请勿|别(?:再|去|打开|操作|删除|改|把|用|读|看|生成|处理|转换|列出|查看|读取|编辑|发送|上传|关闭|访问)|不许|禁止|不得|不用|无需|无须|不必|不可以|不想|不需要|不打算|不希望|不准备|不允许|不能|不可|没有要|未要求|莫要|不(?:打开|读取|查看|操作|使用|执行|生成|转换)|(?:^|请|[，。；;\s])别")
EXTERNAL=re.compile(r"百度|必应|谷歌|\bbing\b|\bgoogle\b|搜索|搜一下|搜一搜|搜|上传|发送|分享|发布|提交|转发|发给|发到|联网|在线|粘贴|输入",re.I)
METALANGUAGE=re.compile(r"这(?:几|四|三|五|六)个(?:字|词)|这句话|这个短语|这一短语|这个词语")
REF=re.compile(
    r"(?P<when>上一次|上次|刚刚|刚才|方才)"
    r"(?:(?P<how>请求打开|尝试打开|生成|创建|新建|读取|打开|查看|访问|保存)的(?:那(?:个|份|张)|这(?:个|份|张))?"
    r"|(?:的)?(?:那(?:个|份|张)|这(?:个|份|张))|的)"
    r"(?P<noun>Excel表格|Word文档|应用程序|文件夹|目录|表格|文档|文件|应用|软件|程序)",re.I)
AMBIGUOUS=re.compile(
    r"(?:上一次|上次|刚刚|刚才|方才).{0,12}?(?:那些|这些|所有|多个|两(?:个|份|张)|"
    r"三(?:个|份|张)|几个|第[一二三四五六七八九十\d]+(?:个|份|张)|另一(?:个|份|张)|其中一(?:个|份|张)|某(?:个|份|张))"
    r".{0,8}?(?:文件夹|目录|文件|文档|表格|应用|程序|软件)",re.I)
IMPLICIT_OTHER=re.compile(r"\s*(?:和|与|及|以及|、|或|或者)\s*(?:另(?:一)?(?:个|份|张)|其他|文件夹|目录|表格|文档|文件|软件|程序|应用)")
QUOTES={"“":"”","‘":"’","「":"」","『":"』","\"":"\"","'":"'",chr(96):chr(96)}

_LOCK_REGISTRY={}
_LOCK_REGISTRY_GUARD=threading.Lock()

def _process_lock(path):
    key=os.path.normcase(os.path.abspath(os.fspath(path)))
    with _LOCK_REGISTRY_GUARD:
        return _LOCK_REGISTRY.setdefault(key,threading.RLock())

def _identity(st):
    # Detect a different file placed at the same pathname after recording.
    return [int(st.st_dev),int(st.st_ino)]

def _path_metadata(raw,is_file,kind=None):
    try:
        if not isinstance(raw,(str,os.PathLike)):
            return None
        text=os.fspath(raw)
        if not isinstance(text,str) or not text or len(text)>1200 or _SENSITIVE.search(text):
            return None
        if any(ord(c)<32 for c in text) or any(c in text for c in '<>|*?"'):
            return None
        if os.name=="nt":
            # Deny network UNC/device paths, ADS and dot traversal.
            if not re.fullmatch(r"[A-Za-z]:[\\/].*",text) or ":" in text[2:]:
                return None
            if any(part in (".","..") for part in re.split(r"[\\/]",text[2:])):
                return None
        else:
            if not os.path.isabs(text) or ".." in Path(text).parts:
                return None
        p=Path(text)
        if not p.is_absolute():
            return None
        p=Path(os.path.normpath(str(p)))
        ext=p.suffix.casefold()
        info=p.stat()
        if is_file:
            allowed=office.SUPPORTED_WRITE if kind=="created" else office.SUPPORTED_READ
            if ext not in allowed or not stat.S_ISREG(info.st_mode):
                return None
            category="table" if ext in _TABLE else "document" if ext in _DOCUMENT else "file"
        else:
            if not stat.S_ISDIR(info.st_mode):
                return None
            category="directory"
        return {"path":str(p),"type":category,"identity":_identity(info)}
    except (OSError,ValueError,TypeError,OverflowError):
        return None

def _app_name(name):
    if not isinstance(name,str):
        return None
    text=name.strip()
    if not text or len(text)>100 or _SENSITIVE.search(text):
        return None
    if any(ord(c)<32 for c in text) or re.search(r"[:\\/；;|<>\"“”‘’&^%$=]",text) or _UNSAFE_INSERT.search(text):
        return None
    if re.search(r"\.(?:exe|cmd|bat|ps1|js|vbs|reg|dll|lnk|msc)$",text,re.I):
        return None
    return text

def _visible(text):
    """Mask quoted spans while preserving indices, including unmatched quotes."""
    chars=list(text)
    closer=None
    escaped=False
    for i,ch in enumerate(text):
        if closer is not None:
            chars[i]="\0"
            if closer in ("'",'"',chr(96)):
                if escaped:
                    escaped=False
                    continue
                if ch=="\\":
                    escaped=True
                    continue
            if ch==closer:
                closer=None
            continue
        if ch in QUOTES:
            # A Latin apostrophe within a word is not an opening quote.
            if ch=="'" and 0<i<len(text)-1 and text[i-1].isascii() and text[i+1].isascii() and text[i-1].isalnum() and text[i+1].isalnum():
                continue
            chars[i]="\0"
            closer=QUOTES[ch]
            escaped=False
    return "".join(chars)

def contains_reference(goal):
    """Cheap, no-I/O detection used before voice/typed task routing."""
    if not isinstance(goal,str):
        return False
    visible=_visible(goal)
    return bool(not NEGATED.search(visible) and not METALANGUAGE.search(visible)
                and (REF.search(visible) or AMBIGUOUS.search(visible)))

def _direct_form(goal,match,value,key):
    # Restore the explicit object noun required by the existing direct parser.
    # Normalize only a single exact command, never discard a following action.
    prefix=goal[:match.start()]
    suffix=goal[match.end():].strip(" \t。！!？?")
    m=re.fullmatch(r"\s*(?:(?:请|请帮我|帮我|麻烦你|请你|你能帮我|能不能帮我|给我)\s*)?(读取|查看|显示|列出|打开|访问|进入|启动)(?:一下)?\s*",prefix)
    if not m:
        return None
    verb=m[1]
    if key=="file" and verb in ("读取","查看","显示") and suffix in ("","的内容","里面的内容","中的内容"):
        return "读取文件 "+value
    if key=="directory" and verb in ("列出","查看","显示") and suffix in ("","中的文件","下的文件","的文件","的内容","里的文件","里面的文件"):
        return "列出目录 "+value
    if not suffix and verb in ("打开","访问","进入","启动"):
        return ("打开文件夹 " if key=="directory" else "打开 ")+value
    return None

def _stamp(value):
    if type(value) not in (int,float):
        return None
    try:n=float(value)
    except (OverflowError,ValueError):return None
    if not math.isfinite(n) or n<0:
        return None
    return n

def _empty():
    return {"schema":SCHEMA,"files":[],"directories":[],"apps":[]}

class TaskContext:
    contains_reference=staticmethod(contains_reference)

    def __init__(self,path=DEFAULT_FILE,clock=time.time):
        self.path=Path(path)
        self._clock=clock
        self._lock=_process_lock(self.path)

    @contextmanager
    def _transaction(self):
        """Serialize threads, instances and processes. The one-byte lock
        remains stable while the JSON file is atomically replaced."""
        with self._lock:
            lockpath=self.path.with_name(self.path.name+".lock")
            try:
                permissions.require_internal(self.path);permissions.require_internal(lockpath)
                self.path.parent.mkdir(parents=True,exist_ok=True)
                f=lockpath.open("a+b")
            except OSError as exc:
                raise ContextError("本地任务上下文暂不可访问，请明确指定对象。") from exc
            locked=False
            try:
                f.seek(0,os.SEEK_END)
                if f.tell()==0:
                    f.write(b"\0");f.flush()
                deadline=time.monotonic()+2
                while not locked:
                    f.seek(0)
                    try:
                        if os.name=="nt":
                            import msvcrt
                            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
                        else:
                            import fcntl
                            fcntl.flock(f.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
                        locked=True
                    except OSError as exc:
                        if time.monotonic()>=deadline:
                            raise ContextError("本地任务上下文正在使用，请稍后重试。") from exc
                        time.sleep(.025)
                yield
            finally:
                if locked:
                    try:
                        f.seek(0)
                        if os.name=="nt":
                            import msvcrt
                            msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
                        else:
                            import fcntl
                            fcntl.flock(f.fileno(),fcntl.LOCK_UN)
                    except OSError:
                        pass
                f.close()

    @staticmethod
    def _clean_records(raw,key,limit):
        """Read only known metadata fields. Never import arbitrary text."""
        if not isinstance(raw,list):
            return []
        out=[]
        for row in raw[-limit:]:
            if not isinstance(row,dict):
                continue
            at=_stamp(row.get("at"))
            if at is None:
                continue
            if key=="apps":
                name=_app_name(row.get("name"))
                if name is None or type(row.get("launched")) is not bool:
                    continue
                out.append({"name":name,"launched":row["launched"],"at":at})
                continue
            path=row.get("path")
            if not isinstance(path,str) or len(path)>1200 or _SENSITIVE.search(path):
                continue
            identity=row.get("identity")
            if not isinstance(identity,list) or len(identity)!=2 or any(type(n) is not int or n<0 for n in identity):
                continue
            if key=="files":
                kind=row.get("kind")
                category=row.get("type")
                if kind not in ("created","read") or category not in ("file","table","document"):
                    continue
                out.append({"path":path,"type":category,"kind":kind,"identity":identity,"at":at})
            else:
                out.append({"path":path,"type":"directory","identity":identity,"at":at})
        return out

    def _load(self):
        try:
            with self.path.open("rb") as f:
                data=f.read(MAX_BYTES+1)
            if len(data)>MAX_BYTES:
                return _empty()
            obj=json.loads(data.decode("utf-8"))
        except (OSError,UnicodeError,ValueError,TypeError,RecursionError):
            return _empty()
        if not isinstance(obj,dict) or obj.get("schema")!=SCHEMA:
            return _empty()
        return {"schema":SCHEMA,
                "files":self._clean_records(obj.get("files"),"files",MAX_FILES),
                "directories":self._clean_records(obj.get("directories"),"directories",MAX_DIRECTORIES),
                "apps":self._clean_records(obj.get("apps"),"apps",MAX_APPS)}

    def _save(self,data):
        temporary=None
        try:
            # Bound the actual encoded size even for unusually long Unicode
            # pathnames. Discard only the oldest record, never a newer one.
            payload=json.dumps(data,ensure_ascii=False,separators=(",",":"))
            while len(payload.encode("utf-8"))>MAX_BYTES:
                keys=[key for key in ("files","directories","apps") if data[key]]
                if not keys:
                    raise ContextError("任务上下文超出存储限制。")
                oldest=min(keys,key=lambda key:data[key][0]["at"])
                data[oldest].pop(0)
                payload=json.dumps(data,ensure_ascii=False,separators=(",",":"))
            # Unique temp file, fsync and same-volume atomic replace.
            permissions.require_internal(self.path)
            with tempfile.NamedTemporaryFile("w",encoding="utf-8",dir=self.path.parent,
                                             prefix=".task_context-",suffix=".tmp",delete=False) as f:
                temporary=Path(f.name)
                f.write(payload)
                f.flush();os.fsync(f.fileno())
            os.replace(temporary,self.path)
        except OSError as exc:
            raise ContextError("无法保存本地任务上下文。") from exc
        finally:
            if temporary is not None:
                try:temporary.unlink(missing_ok=True)
                except OSError:pass

    def _record(self,key,meta,limit):
        try:
            with self._transaction():
                data=self._load()
                at=_stamp(self._clock())
                if at is None:return False
                meta=dict(meta,at=at)
                rows=data[key]
                # Separate read and created provenance for identical paths.
                def same(row):
                    if key=="apps":
                        return row["name"].casefold()==meta["name"].casefold()
                    if os.path.normcase(row["path"])!=os.path.normcase(meta["path"]):
                        return False
                    return key!="files" or row["kind"]==meta["kind"]
                data[key]=([row for row in rows if not same(row)]+[meta])[-limit:]
                self._save(data)
            return True
        except (ContextError,OSError,ValueError,TypeError):
            return False

    def record_file(self,path,kind):
        if kind not in ("created","read"):
            return False
        meta=_path_metadata(path,True,kind)
        if meta is None:
            return False
        return self._record("files",dict(meta,kind=kind),MAX_FILES)

    def record_directory(self,path):
        meta=_path_metadata(path,False)
        if meta is None:
            return False
        return self._record("directories",meta,MAX_DIRECTORIES)

    def record_app(self,name,launched=False):
        name=_app_name(name)
        if name is None or type(launched) is not bool:
            return False
        return self._record("apps",{"name":name,"launched":launched},MAX_APPS)

    @staticmethod
    def _still_valid(row,is_file):
        actual=_path_metadata(row["path"],is_file,row.get("kind"))
        return actual is not None and actual["identity"]==row["identity"] and actual["type"]==row["type"]

    def snapshot(self):
        # Stale records are filtered from visible metadata but retained in
        # storage so resolution cannot silently substitute an older object.
        with self._transaction():
            data=self._load()
        return {
            "files":[{k:v for k,v in row.items() if k!="identity"} for row in data["files"]
                     if self._still_valid(row,True)],
            "directories":[{k:v for k,v in row.items() if k!="identity"} for row in data["directories"]
                           if self._still_valid(row,False)],
            "apps":[dict(row) for row in data["apps"]],
        }

    def clear(self):
        with self._transaction():
            try:permissions.require_internal(self.path);self.path.unlink(missing_ok=True)
            except OSError as exc:raise ContextError("无法清除本地任务上下文。") from exc
        return True

    def _choose(self,match,data):
        when=match.group("when")
        how=match.group("how")
        noun=match.group("noun").casefold()
        if noun in ("应用程序","软件","程序","应用"):
            rows=data["apps"]
            if how not in (None,"请求打开","尝试打开","打开"):
                raise ContextError("这个应用指代不明确，请告诉我应用名称。")
            key="app"
        elif noun in ("文件夹","目录"):
            rows=data["directories"]
            if how not in (None,"打开","查看","访问"):
                raise ContextError("这个文件夹指代不明确，请提供完整路径。")
            key="directory"
        else:
            rows=data["files"]
            key="file"
            if noun=="word文档":
                rows=[row for row in rows if Path(row["path"]).suffix.casefold()==".docx"]
            elif noun=="excel表格":
                rows=[row for row in rows if Path(row["path"]).suffix.casefold()==".xlsx"]
            elif noun in ("文档","表格"):
                category="document" if noun=="文档" else "table"
                rows=[row for row in rows if row["type"]==category]
            if how in ("生成","创建","新建","保存"):
                rows=[row for row in rows if row["kind"]=="created"]
            elif how in ("读取","查看"):
                rows=[row for row in rows if row["kind"]=="read"]
            elif how is not None:
                raise ContextError("未记录已打开文件的确认结果，请提供完整路径。")
        if not rows:
            raise ContextError("没有找到对应的已确认任务记录，请提供完整路径或应用名称。")
        # Latest matching event is authoritative; never select an older object
        # merely because the latest one vanished or its identity changed.
        row=rows[-1]
        last=self._clock()-row["at"]
        limit=LAST_SECONDS if when in ("上次","上一次") else RECENT_SECONDS
        if last>limit or last< -60:
            raise ContextError("对应的任务记录已不够新，请提供当前路径或应用名称。")
        if key=="app":
            if not row["launched"] and how not in ("请求打开","尝试打开"):
                raise ContextError("上次只有应用启动请求，没有确认应用已打开，请告诉我应用名称。")
            return row["name"],key
        if not self._still_valid(row,key=="file"):
            raise ContextError("对应的文件或文件夹已不存在或被替换，请重新指定路径。")
        if _UNSAFE_INSERT.search(row["path"]):
            raise ContextError("该路径含有任务指令分隔符，请明确输入完整路径。")
        return row["path"],key

    def resolve(self,goal):
        """Expand explicit temporal referents only, never infer hidden objects."""
        if not isinstance(goal,str):
            raise TypeError("任务必须是文本")
        visible=_visible(goal)
        # No memory read for ordinary chat, quoted examples or negative tasks.
        if NEGATED.search(visible) or METALANGUAGE.search(visible):
            return goal
        if AMBIGUOUS.search(visible):
            raise ContextError("有多个可能的任务对象，请明确指定文件或应用。")
        refs=list(REF.finditer(visible))
        if not refs:
            return goal
        if any(IMPLICIT_OTHER.match(visible,m.end()) for m in refs):
            raise ContextError("有多个可能的任务对象，请分别指定完整指代或路径。")
        with self._transaction():
            data=self._load()
        resolved=[]
        before=0
        for match in refs:
            value,key=self._choose(match,data)
            # Prevent the web search/form/input router from unintentionally
            # exposing a local path to a remote destination.
            if key in ("file","directory") and EXTERNAL.search(visible):
                raise ContextError("本地文件指代不会自动用于搜索、上传或发送；请先确认完整路径和操作。")
            if len(refs)==1:
                direct=_direct_form(goal,match,value,key)
                if direct is not None:
                    return direct
            resolved.append(goal[before:match.start()])
            resolved.append(" "+value+" ")
            before=match.end()
        resolved.append(goal[before:])
        return "".join(resolved).strip()
