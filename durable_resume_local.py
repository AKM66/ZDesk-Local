"""Single durable artifact-display checkpoint (not a task scheduler or grant).

Only the authenticated in-process cross-app receipt can be exported. A separate
authenticated active marker fences replay of an old payload; consume the marker
before dispatch. The key and marker remain local to this installation. Like any
local state, this is not protection against a malicious same-user process that
can replace ALL state and keys or roll back the entire installation.
"""
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from urllib.parse import urlsplit
import hashlib,hmac,json,os,re,secrets,stat,threading,time
import cross_app_local as cross
import file_permissions as permissions
import public_web

TTL=24*60*60
MAX_ATTEMPTS=3
MAX_BYTES=24*1024
_ALLOWED={"wps":"WPS","word":"Word","vscode":"VS Code","explorer":"资源管理器","browser":"公开网页"}
_LOCK=threading.RLock()
_HEX=re.compile(r"^[0-9a-f]{64}$")
_NONCE=re.compile(r"^[0-9a-f]{32}$")


def _json(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(",",":"),sort_keys=True).encode("utf-8")


def _unique(pairs):
    data={}
    for name,value in pairs:
        if name in data:raise ValueError("重复字段")
        data[name]=value
    return data


def _loads(data):
    return json.loads(data.decode("utf-8"),object_pairs_hook=_unique,parse_constant=lambda _:(_ for _ in ()).throw(ValueError("无效数字")))


def _seal(key,data,domain):
    raw=_json(data)
    return _json({"data":data,"mac":hmac.new(key,domain+raw,hashlib.sha256).hexdigest()})


def _unseal(key,data,domain):
    value=_loads(data)
    if not isinstance(value,dict) or set(value)!={"data","mac"} or not isinstance(value["mac"],str):
        raise ValueError("回执结构无效")
    actual=hmac.new(key,domain+_json(value["data"]),hashlib.sha256).hexdigest()
    if not hmac.compare_digest(actual,value["mac"]):raise ValueError("回执完整性验证失败")
    return value["data"]


def _regular(st):
    return stat.S_ISREG(st.st_mode) and st.st_nlink==1 and not getattr(st,"st_file_attributes",0)&0x400


def _stamp(st):
    return st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns


def _safe_file(path,required=False):
    permissions.require_internal(path)
    try:st=path.lstat()
    except FileNotFoundError:
        if required:raise
        return None
    if not _regular(st) or path.resolve(strict=True)!=path.absolute():
        raise ValueError("续做状态文件不是普通独立本地文件")
    return st


def _read(path,limit=MAX_BYTES):
    before=_safe_file(path,True)
    if not 0<before.st_size<=limit:raise ValueError("续做状态大小无效")
    with path.open("rb") as f:
        opened=os.fstat(f.fileno())
        if not _regular(opened) or _stamp(opened)!=_stamp(before):raise ValueError("续做状态已替换")
        data=f.read(limit+1)
        if len(data)!=before.st_size or _stamp(os.fstat(f.fileno()))!=_stamp(opened):
            raise ValueError("续做状态读取时改变")
    if _stamp(_safe_file(path,True))!=_stamp(before):raise ValueError("续做状态已替换")
    return data


def _unlink(path):
    if _safe_file(path) is not None:path.unlink()


def _atomic(path,data):
    if len(data)>MAX_BYTES:raise ValueError("回执超出存储范围")
    permissions.require_internal(path)
    tmp=path.with_name(path.name+"."+secrets.token_hex(8)+".tmp")
    permissions.require_internal(tmp)
    try:
        with tmp.open("xb") as f:
            f.write(data);f.flush();os.fsync(f.fileno())
        _safe_file(tmp,True)
        _safe_file(path)
        os.replace(tmp,path)
        _safe_file(path,True)
    finally:
        _unlink(tmp)


def _validate_target(kind,target,proof):
    if kind not in _ALLOWED or not isinstance(target,str) or not 0<len(target)<=1200:
        raise ValueError("未知或超范围展示对象")
    if kind=="browser":
        # Be stricter than an immediate anonymous browser display: don't
        # persist queries which could contain an unidentified account token.
        if public_web.clean_url(target)!=target or urlsplit(target).query:
            raise ValueError("含查询参数或非匿名公共网址不能持久化")
    else:
        if Path(target)!=Path(proof.path):raise ValueError("展示目标不等于已核验文件")
        if Path(target).suffix.casefold() not in {".txt",".md",".docx"}:
            raise ValueError("文件类型不适合续做展示")
        if kind=="vscode" and Path(target).suffix.casefold() not in {".txt",".md"}:
            raise ValueError("VS Code 展示对象类型不匹配")


def _record(value,now):
    keys={"version","created","expires","attempts","nonce","artifact","pending"}
    if not isinstance(value,dict) or set(value)!=keys or type(value["version"]) is not int or value["version"]!=1:
        raise ValueError("续做回执版本或字段无效")
    created,expires,attempts=value["created"],value["expires"],value["attempts"]
    if any(type(x) is not int for x in (created,expires,attempts)):
        raise ValueError("续做回执时间/次数无效")
    if not 0<=created<=now<expires<=created+TTL or not 0<=attempts<MAX_ATTEMPTS:
        raise ValueError("续做回执已过期、时钟异常或达到重试次数")
    if not isinstance(value["nonce"],str) or not _NONCE.fullmatch(value["nonce"]):
        raise ValueError("回执随机标识无效")
    artifact=value["artifact"]
    if not isinstance(artifact,dict) or set(artifact)!={"path","dev","ino","size","mtime","ctime","digest"}:
        raise ValueError("文件指纹字段无效")
    if not isinstance(artifact["path"],str) or not 0<len(artifact["path"])<=1024:
        raise ValueError("文件路径无效")
    path=Path(artifact["path"])
    # Pure canonical local-path audit; neither opens nor grants file writing.
    intent=permissions.intent(path)
    if Path(intent.requested)!=Path(intent.resolved) or path!=Path(intent.requested):
        raise ValueError("文件不是明确的本地独立路径")
    if any(type(artifact[k]) is not int or artifact[k]<0 for k in ("dev","ino","size","mtime","ctime")):
        raise ValueError("文件身份字段无效")
    if not 0<artifact["size"]<=cross._MAX_ARTIFACT_BYTES or not isinstance(artifact["digest"],str) or not _HEX.fullmatch(artifact["digest"]):
        raise ValueError("文件大小或 SHA256 无效")
    proof=cross.ArtifactProof(**artifact)
    pending=value["pending"]
    if not isinstance(pending,list) or not 1<=len(pending)<=5:
        raise ValueError("待展示步骤数量无效")
    kinds=set()
    for entry in pending:
        if not isinstance(entry,list) or len(entry)!=2 or not isinstance(entry[0],str) or entry[0] in kinds:
            raise ValueError("待展示步骤重复或无效")
        _validate_target(*entry,proof)
        kinds.add(entry[0])
    return proof


class Store:
    def __init__(self,root=None,clock=time.time):
        self.root=Path(root if root is not None else permissions.state_root())/"durable-resume"
        self.slot=self.root/"checkpoint.json"
        self.marker=self.root/"active.json"
        self.keyfile=self.root/"key.bin"
        self.lockfile=self.root/"store.lock"
        self.clock=clock

    @contextmanager
    def _locked(self,create=False):
        with _LOCK:
            permissions.require_internal(self.root)
            if self.root.resolve(strict=False)!=self.root.absolute():raise ValueError("续做目录不允许链接")
            if create:self.root.mkdir(parents=True,exist_ok=True)
            if not self.root.is_dir():raise FileNotFoundError("没有续做状态")
            st=self.root.lstat()
            if getattr(st,"st_file_attributes",0)&0x400:raise ValueError("续做目录不允许重解析点")
            before=_safe_file(self.lockfile)
            if before is None and not create:raise FileNotFoundError("没有续做状态")
            flags=os.O_RDWR|getattr(os,"O_BINARY",0)|getattr(os,"O_NOFOLLOW",0)
            if before is None:
                try:fd=os.open(self.lockfile,flags|os.O_CREAT|os.O_EXCL,0o600)
                except FileExistsError:fd=os.open(self.lockfile,flags)
            else:fd=os.open(self.lockfile,flags)
            try:
                opened=os.fstat(fd);listed=_safe_file(self.lockfile,True)
                if not _regular(opened) or _stamp(opened)!=_stamp(listed):raise ValueError("锁文件已替换")
                if opened.st_size==0:
                    if not create:raise ValueError("锁无效")
                    os.write(fd,b"\0")
                elif opened.st_size!=1:raise ValueError("锁无效")
                os.lseek(fd,0,os.SEEK_SET)
                if os.name=="nt":
                    import msvcrt
                    deadline=time.monotonic()+1
                    while True:
                        try:msvcrt.locking(fd,msvcrt.LK_NBLCK,1);break
                        except OSError:
                            if time.monotonic()>=deadline:raise
                            time.sleep(.025)
                    try:yield
                    finally:
                        os.lseek(fd,0,os.SEEK_SET);msvcrt.locking(fd,msvcrt.LK_UNLCK,1)
                else:
                    import fcntl
                    fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    try:yield
                    finally:fcntl.flock(fd,fcntl.LOCK_UN)
            finally:os.close(fd)

    def _key(self,create=False):
        if _safe_file(self.keyfile) is None:
            if not create:raise FileNotFoundError("续做完整性密钥不存在")
            # A fresh key cannot legitimize an old record.
            if _safe_file(self.slot) is not None or _safe_file(self.marker) is not None:
                raise ValueError("缺失旧回执完整性密钥")
            _atomic(self.keyfile,secrets.token_bytes(32))
        key=_read(self.keyfile,32)
        if len(key)!=32:raise ValueError("续做完整性密钥损坏")
        return key

    def _read_marker(self,key):
        marker=_unseal(key,_read(self.marker),b"ZDesk-Durable-Resume-Marker-v1:")
        if not isinstance(marker,dict) or set(marker)!={"state","nonce","digest"} or marker["state"] not in ("available","used"):
            raise ValueError("续做状态标识无效")
        if not isinstance(marker["nonce"],str) or not _NONCE.fullmatch(marker["nonce"]) or not isinstance(marker["digest"],str) or not _HEX.fullmatch(marker["digest"]):
            raise ValueError("续做状态标识损坏")
        return marker

    def _load(self,key):
        marker=self._read_marker(key)
        if marker["state"]!="available":raise ValueError("续做回执已使用")
        raw=_read(self.slot)
        if not hmac.compare_digest(marker["digest"],hashlib.sha256(raw).hexdigest()):
            raise ValueError("续做回执与一次性状态标识不匹配")
        value=_unseal(key,raw,b"ZDesk-Durable-Resume-Record-v1:")
        proof=_record(value,int(self.clock()))
        if value["nonce"]!=marker["nonce"]:raise ValueError("旧回执或重放")
        return value,proof,marker

    def _prepare(self,key,value):
        _record(value,int(self.clock()))
        raw=_seal(key,value,b"ZDesk-Durable-Resume-Record-v1:")
        marker={"state":"available","nonce":value["nonce"],"digest":hashlib.sha256(raw).hexdigest()}
        # Until the second atomic update completes, neither mismatched slot
        # nor old marker can be consumed. A crash fails closed.
        _atomic(self.slot,raw)
        return _seal(key,marker,b"ZDesk-Durable-Resume-Marker-v1:")

    def _write(self,key,value):
        seal=self._prepare(key,value)
        _atomic(self.marker,seal)

    def save(self,token):
        """Transfer the live RAM receipt, only after authentic revalidation."""
        reserved=False;transferred=False;committed=False
        try:
            verified=cross.reserve_resume_export(token);reserved=True
            now=int(self.clock())
            value={"version":1,"created":now,"expires":now+TTL,"attempts":verified.attempts,
                   "nonce":secrets.token_hex(16),"artifact":asdict(verified.artifact),
                   "pending":[[kind,target] for sid,kind,target in verified.pending]}
            proof=_record(value,now)
            with self._locked(create=True):
                if cross._artifact_proof(proof.path)!=proof:raise ValueError("文件身份或内容改变")
                key=self._key(create=True)
                seal=self._prepare(key,value)
                # The slot above is inert: its nonce/digest cannot match the
                # previous marker. Consume RAM authority BEFORE publishing
                # the durable marker, never allow both to be usable.
                cross.finish_resume_export(token,True)
                transferred=True
                try:
                    _atomic(self.marker,seal)
                    committed=True
                except (OSError,ValueError,RuntimeError):
                    # A final write may have succeeded before a late error.
                    # Never revive RAM authority in this ambiguous situation.
                    try:committed=self._load(key)[0]["nonce"]==value["nonce"]
                    except (OSError,ValueError,RuntimeError):committed=False
            return committed
        except (TypeError,AttributeError,OSError,ValueError,RuntimeError):
            return committed
        finally:
            if reserved and not transferred:cross.finish_resume_export(token,False)

    def has_pending(self):
        try:
            with self._locked():
                self._load(self._key())
            return True
        except (OSError,ValueError,RuntimeError,TypeError,AttributeError):return False

    def describe(self):
        """Read-only; no file creation, callback or account/user prompt data."""
        try:
            with self._locked():
                value,proof,_=self._load(self._key())
                if cross._artifact_proof(proof.path)!=proof:raise ValueError("文件身份或内容改变")
                minutes=max(0,(value["expires"]-int(self.clock()))//60)
            return ("已核验文件（仅可继续剩余展示）：\n"+proof.path+
                    "\n未确认展示："+ "、".join(_ALLOWED[kind] for kind,_ in value["pending"])+
                    "\n有效期剩余约 %d 小时 %d 分钟；不会重新生成或写入。" %(minutes//60,minutes%60))
        except (OSError,ValueError,RuntimeError,TypeError,AttributeError):
            return "没有可安全续做的本机检查点，或原文件已改变、回执已失效。"

    def clear(self):
        """Delete only this application's checkpoint data, not its artifact."""
        try:
            with self._locked():
                _unlink(self.marker);_unlink(self.slot)
            return True
        except FileNotFoundError:return True
        except (OSError,ValueError,RuntimeError):return False

    def _take(self):
        with self._locked():
            key=self._key()
            value,proof,marker=self._load(key)
            # The durable authorization ends before any window or display
            # adapter call. Keep a minimal used marker to reject copied slots.
            marker["state"]="used"
            _atomic(self.marker,_seal(key,marker,b"ZDesk-Durable-Resume-Marker-v1:"))
            _unlink(self.slot)
            return value,proof

    def _retry(self,value,remaining):
        if not remaining or value["attempts"]+1>=MAX_ATTEMPTS:return False
        try:
            with self._locked():
                key=self._key()
                marker=self._read_marker(key)
                # A clear() or new task's checkpoint invalidates an old
                # worker's right to install a replacement checkpoint.
                if marker["state"]!="used" or marker["nonce"]!=value["nonce"]:return False
                proof=_record(value,int(self.clock()))
                if cross._artifact_proof(proof.path)!=proof:return False
                updated=dict(value,nonce=secrets.token_hex(16),attempts=value["attempts"]+1,pending=remaining)
                self._write(key,updated)
            return True
        except (OSError,ValueError,RuntimeError,TypeError,AttributeError):return False

    def resume(self,show,progress=lambda _:None,cancelled=lambda:False):
        """Explicit user continuation: only revalidate and display missing views."""
        if cancelled():return cross.Result("已停止；没有执行续做。","cancelled",(),(),False)
        try:value,proof=self._take()
        except (OSError,ValueError,RuntimeError,TypeError,AttributeError):
            return cross.Result("没有可安全续做的检查点，或回执已过期、损坏、使用。","blocked",(),(),False)
        trace=[];shown=[];remaining=[];missing=[]
        def stable():
            try:return cross._artifact_proof(proof.path)==proof
            except (OSError,ValueError,RuntimeError):return False
        def changed():
            return cross.Result("已停止续做：上次核验文件身份或内容已改变，请重新指定文件。","blocked",tuple(trace),(),False)
        for index,(kind,target) in enumerate(value["pending"]):
            if cancelled():
                remaining.extend(value["pending"][index:])
                again=self._retry(value,remaining)
                return cross.Result("续做已停止，原文件保持不变。"+(" 可再次明确续做。" if again else ""),"cancelled",tuple(trace),(proof.path,),False)
            if not stable():return changed()
            if int(self.clock())>=value["expires"]:return cross.Result("续做已过期，未继续展示。","blocked",tuple(trace),(proof.path,),False)
            name=_ALLOWED[kind]
            progress("继续本机未核验展示 %d/%d：%s"%(index+1,len(value["pending"]),name))
            ok,message=cross._display(kind,target,show,cancelled)
            if not stable():return changed()
            if ok:
                trace.append(("resume-"+str(index+1),"show_"+kind,"核验展示 "+name))
                shown.append(message[:300])
            else:
                remaining.append([kind,target]);missing.append(name+"："+message[:300])
        if remaining:
            again=self._retry(value,remaining)
            result="仍有展示未核验；保留已核验原文件，未重新生成/写入：\n"+proof.path+"\n"+"\n".join(missing)
            if again:result+="\n可再次明确续做剩余展示。"
            return cross.Result(result,"cancelled" if cancelled() else "unverified",tuple(trace),(proof.path,),False)
        if cancelled():
            return cross.Result("续做已停止；未宣称所有展示完成。","cancelled",tuple(trace),(proof.path,),False)
        return cross.Result("已续做并核验所有剩余展示；未重新读取资料、生成或写入原文件：\n"+
                            proof.path+"\n"+"\n".join(shown),"verified",tuple(trace),(proof.path,),True)
