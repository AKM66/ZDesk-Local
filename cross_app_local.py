"""Bounded cross-application workflow over explicit public/local evidence.

The model may only synthesize text. A separately injected Windows display
adapter performs and verifies actual application windows. No account browsing
or remote AI, arbitrary commands, guessed paths, or blind write retries.
"""
from dataclasses import dataclass
from pathlib import Path
import re,json,os,stat,time,hashlib,hmac,secrets,threading
import compose_local
import compound_local as compound
import task_local as tasks
import file_permissions as permissions
import office_local as office
import public_web

MAX_STEPS=10
APP=r"(?:WPS(?:文字|办公)?|Microsoft\s*Word|Word|VS\s*Code|Visual\s*Studio\s*Code|(?:文件)?资源管理器|文件管理器|Explorer)"
BROWSER=r"(?:默认)?浏览器"
QUOTE=r'“[^”]*”|「[^」]*」|‘[^’]*’|"[^"]*"'
_NEXT=r"(?:打开|启动|用|在|读取|查看|联网|网上|搜索|查找|查询|总结|概括|汇总|对比|比较|整理|提炼|分析|撰写|写|生成|保存|输出|定位|显示|切换)"
_SEP=re.compile(QUOTE+r"|(?:[，,]\s*)?(?:然后再|然后|接着|随后|之后|最后|接下来|并且|再(?="+_NEXT+r")|并(?="+_NEXT+r"))\s*|[；;]|[，,]\s*(?="+_NEXT+r")")
# Treat actual quotation/path data separately from commands. Never infer hidden
# instructions embedded in a supposed plan or search query.
_BAD=re.compile(r"删除|清空|覆盖|上传|发送|提交|转账|付款|购买|支付|下载|安装|卸载|登录|验证码|密码|执行命令|运行脚本|执行代码|运行程序|调用.{0,20}(?:AI|模型)|第三方AI|发给|发到|发布|共享|修改|重启|关机|deepseek|chatgpt|claude|gemini|豆包|账号|账户|私人|聊天记录|历史记录|(?<![A-Za-z])(?:API[_ -]?KEY|access[_ -]?token|password|secret)(?![A-Za-z])",re.I)
_READ_URL=re.compile(r"^(?:(?P<browser>(?:打开|启动|用|使用|在)\s*"+BROWSER+r")(?:中|里)?\s*)?(?:阅读|读取|查看|打开|访问)\s*(?:公开)?(?:网页|网址|链接|页面)?\s*(?P<url>https?://.+)$",re.I)
_SEARCH=re.compile(r"^(?:(?P<browser>(?:打开|启动|用|使用|在)\s*"+BROWSER+r")(?:中|里)?\s*)?(?:联网|在网上|网上|公开)?\s*(?:搜索|查找|检索|查询|搜一下)\s*(?P<query>.{2,180})$",re.I)
_EDITOR_PREFIX=re.compile(r"^(?:在|用|使用)\s*(?P<app>"+APP+r")\s*(?:中|里|内)?\s*(?P<rest>.+)$",re.I)
_DISPLAY=re.compile(r"^(?:在|用|使用|切换到)?\s*(?P<app>"+APP+r")\s*(?:中|里|内)?\s*(?:打开|查看|定位(?:到)?|显示)\s*(?P<target>.*)$",re.I)
_DISPLAY_SUFFIX=re.compile(r"^(?:打开|切换到)\s*(?P<app>"+APP+r")(?:\s*(?:中|里|内)?\s*(?P<target>.*))?$",re.I)
_FOLDER_REF=re.compile(r"^(?:打开|查看|定位(?:到)?|显示)(?:刚才|刚|已|新|生成的|保存的|新建的|该|这个|上述|输出的|生成|保存|新建)*(?:文档|报告|文件|结果|输出)(?:的)?(?:所在(?:目录|文件夹)|所在位置)$")
_ARTIFACT_REF=re.compile(r"^(?:(?:刚才|刚|已|新|生成的|保存的|新建的|该|这个|上述|输出的|生成|保存)){0,4}(?:文档|文件|报告|结果|输出|摘要|文件夹|所在目录|所在文件夹|文件所在目录|文件所在文件夹)(?:中|的位置|所在位置|所在目录|所在文件夹)?$")
_SYNTH=re.compile(r"^(?:(?:根据|结合|参考|基于)(?:上述|以上|刚才|已读取的|已搜索的|搜索到的|读取到的|这些)?(?:资料|内容|信息|证据|来源|文件|网页)\s*)?(?:(?:写|撰写|制作|生成)(?:一篇|一份|一个)?\s*.{0,120}?(?:报告|文档|摘要|总结|文章|说明)|(?:整理|汇总|总结|提炼|分析|对比|比较)(?:一下|这些|以上|上述|两份|全部|刚读到的|已读取的|搜索到的|找到的|网页|公开|资料|内容|信息|数据|来源|文件|重点|要点|结论|异同|区别|成|为|一份|一个|报告|文档|摘要|总结|文章|说明|的|和|与|及|分条|简明|简洁|\\s){1,35})$".replace("\\s",r"\s"))
_SAVE=re.compile(r"^(?:(?:把|将)(?:结果|摘要|总结|汇总|报告|内容|文档))?\s*(?:保存(?:到|至|为)?|输出(?:到|至|为)?|另存为|写入)\s*(.+)$")
_UNSUPPORTED_INLINE=re.compile(r"再(?:打开|切换|删除|执行)|并(?:打开|切换|发送|上传|删除)|然后|接着|最后|同时|账号|用户",re.I)

@dataclass(frozen=True)
class Plan:
    goal:str
    steps:tuple

Step=compound.Step

# A resume receipt never stores document contents, an AI result, a grant,
# credentials, or executable code. It exists only in this running process.
# The HMAC and one-use registry prevent stale/replayed or altered receipts.
_RESUME_KEY=secrets.token_bytes(32)
_RESUME_LOCK=threading.Lock()
_RESUME_LIVE={}
_RESUME_SECONDS=30*60
_MAX_RESUME_ATTEMPTS=3
_MAX_ARTIFACT_BYTES=2*1024*1024

@dataclass(frozen=True)
class ArtifactProof:
    path:str
    dev:int
    ino:int
    size:int
    mtime:int
    ctime:int
    digest:str

@dataclass(frozen=True)
class ResumeToken:
    plan:Plan
    artifact:ArtifactProof
    pending:tuple
    trace:tuple
    shown:tuple
    started:float
    attempts:int
    nonce:str
    signature:str

@dataclass(frozen=True)
class Result(compound.Result):
    checkpoint:ResumeToken|None=None

def is_resume_request(text):
    """Explicit follow-up only; not the generic in-flight visual pause button."""
    if not isinstance(text,str):return False
    value=tasks.command_text(text)
    return bool(re.fullmatch(r"(?:继续|接着完成|恢复|重试)(?:一下)?(?:(?:刚才|上次|上一个|之前)(?:的)?)(?:尚未完成|没完成|未完成|失败|未核验)?(?:的)?(?:跨应用任务|任务|流程|窗口展示|展示|步骤)|(?:继续|重试)(?:未完成|未核验)的(?:窗口展示|展示步骤)",value))

def _normal_path(path):
    return Path(path).absolute()

def _artifact_proof(path):
    p=Path(path)
    if not p.is_absolute() or p.resolve(strict=True)!=p.absolute():raise ValueError("输出文件实际路径改变")
    def stamp(st):
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or getattr(st,"st_file_attributes",0)&0x400:
            raise ValueError("输出文件不是独立的普通文件")
        if not 0<st.st_size<=_MAX_ARTIFACT_BYTES:raise ValueError("输出文件超出续做校验范围")
        return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
    before=stamp(p.stat())
    digest=hashlib.sha256()
    with p.open("rb") as stream:
        opened=stamp(os.fstat(stream.fileno()))
        # Windows path stat and open-handle fstat can expose different
        # creation/change timestamps (observed on actual NTFS files). Compare
        # device, inode, size and mtime across APIs; compare full metadata
        # between reads using the SAME handle, then retain its ctime.
        if opened[:4]!=before[:4]:raise ValueError("输出文件身份已改变")
        total=0
        while chunk:=stream.read(65536):
            total+=len(chunk)
            if total>_MAX_ARTIFACT_BYTES:raise ValueError("输出文件超出续做校验范围")
            digest.update(chunk)
        if total!=opened[2] or stamp(os.fstat(stream.fileno()))!=opened:
            raise ValueError("输出文件在读取期间改变")
    if stamp(p.stat())!=before:raise ValueError("输出文件在读取期间被替换")
    return ArtifactProof(str(p),*opened,digest.hexdigest())

def _payload(token):
    plan=token.plan
    return json.dumps({
        "goal":plan.goal,
        "steps":[(s.id,s.kind,s.arg,s.command,s.after) for s in plan.steps],
        "artifact":token.artifact.__dict__,
        "pending":token.pending,"trace":token.trace,"shown":token.shown,
        "started":token.started,"attempts":token.attempts,"nonce":token.nonce
    },ensure_ascii=False,separators=(",",":"),sort_keys=True).encode("utf-8")

def _signature(token):
    return hmac.new(_RESUME_KEY,_payload(token),hashlib.sha256).hexdigest()

def _purge(now):
    for nonce,v in list(_RESUME_LIVE.items()):
        if now-v[1]>_RESUME_SECONDS or now<v[1]:_RESUME_LIVE.pop(nonce,None)
    while len(_RESUME_LIVE)>=8:
        _RESUME_LIVE.pop(next(iter(_RESUME_LIVE)))

def _issue_resume(plan,artifact,pending,trace,shown,started=None,attempts=0):
    now=time.monotonic();started=now if started is None else started
    if not pending or attempts>=_MAX_RESUME_ATTEMPTS or now-started>_RESUME_SECONDS:return None
    nonce=secrets.token_hex(16)
    unsigned=ResumeToken(plan,artifact,tuple(pending),tuple(trace),tuple(shown),started,attempts,nonce,"")
    token=ResumeToken(plan,artifact,tuple(pending),tuple(trace),tuple(shown),started,attempts,nonce,_signature(unsigned))
    with _RESUME_LOCK:
        _purge(now);_RESUME_LIVE[nonce]=(token.signature,started)
    return token

def _consume_resume(token,export=False):
    if not isinstance(token,ResumeToken):raise ValueError("没有可续做的已核验任务回执")
    now=time.monotonic()
    if now<token.started or now-token.started>_RESUME_SECONDS or token.attempts>=_MAX_RESUME_ATTEMPTS:
        raise ValueError("这份未完成任务回执已到期或重试次数已用完")
    # Recompile the exact original goal and authenticate all pending operands.
    paths(token.plan)
    if not hmac.compare_digest(token.signature,_signature(token)):
        raise ValueError("续做回执被改动，不执行")
    with _RESUME_LOCK:
        _purge(now)
        saved=_RESUME_LIVE.get(token.nonce)
        if saved is None or len(saved)!=2 or not hmac.compare_digest(saved[0],token.signature):
            raise ValueError("这份续做回执已经使用、导出中或失效")
        if export:
            _RESUME_LIVE[token.nonce]=saved+("export",)
        else:
            _RESUME_LIVE.pop(token.nonce,None)
    try:
        if _artifact_proof(token.artifact.path)!=token.artifact:
            raise ValueError("已生成文件与上次核验结果不一致，请重新指定任务")
        # Capability check in addition to integrity check: continuation has no
        # file write/read-source/model API and may perform only missing displays.
        plan=token.plan;saved_paths=paths(plan)
        if len(saved_paths)!=1 or Path(saved_paths[0][0])!=Path(token.artifact.path):
            raise ValueError("续做输出范围与原计划不一致")
        completed={x[0] for x in token.trace}
        steps={s.id:s for s in plan.steps}
        pending_ids=set()
        for sid,kind,target in token.pending:
            s=steps.get(sid)
            if sid in completed or sid in pending_ids or not s or s.kind!="show_"+kind:
                raise ValueError("续做步骤范围不合法")
            if kind=="browser":
                if public_web.clean_url(target)!=target:raise ValueError("续做公开网页目标无效")
            elif kind not in ("wps","word","vscode","explorer") or Path(target)!=Path(token.artifact.path):
                raise ValueError("续做展示文件不匹配")
            pending_ids.add(sid)
        if completed|pending_ids!=set(steps) or completed&pending_ids:
            raise ValueError("这份续做没有完整覆盖原任务")
        return token
    except BaseException:
        if export:finish_resume_export(token,False)
        raise

def finish_resume_export(token,committed):
    """A successful durable export transfers, rather than duplicates, authority."""
    if not isinstance(token,ResumeToken):return
    with _RESUME_LOCK:
        saved=_RESUME_LIVE.get(token.nonce)
        if saved is None or len(saved)!=3 or saved[2]!="export" or not hmac.compare_digest(saved[0],token.signature):return
        if committed:_RESUME_LIVE.pop(token.nonce,None)
        else:_RESUME_LIVE[token.nonce]=saved[:2]


def reserve_resume_export(token):
    """Authenticate the live receipt and reserve its single-use authority."""
    return _consume_resume(token,export=True)


def _normalize_app(name):
    norm=tasks.normalize_app(name)
    if norm in ("wps","wps文字","wps办公"):return "wps"
    if norm in ("word","microsoftword"):return "word"
    if norm in ("vscode","visualstudiocode"):return "vscode"
    if norm in ("资源管理器","文件资源管理器","文件管理器","explorer"):return "explorer"
    return None

def _parts(goal):
    if not isinstance(goal,str) or not goal or len(goal)>2000:return []
    raw=tasks.command_text(goal)
    if tasks.read_only_question(raw):return []
    raw=compound._PREFIX.sub("",raw)
    raw=re.sub(r"^(?:首先|先)\s*","",raw)
    start=0;result=[]
    for match in _SEP.finditer(raw):
        if match[0][0] in '“「‘"':continue
        part=raw[start:match.start()].strip(" ，,；;。")
        if not part:return []
        result.append(part);start=match.end()
    tail=raw[start:].strip(" ，,；;。")
    if tail:result.append(tail)
    return result if 2<=len(result)<=9 else []

def contains_request(goal):
    """Recognize explicit multi-app output workflows, not unrelated writing tasks."""
    if not isinstance(goal,str) or tasks.read_only_question(tasks.command_text(goal)):return False
    s=tasks.command_text(goal)
    source=re.search(r"(?:浏览器|联网|网上|公开网页|搜索|读取文件|读取文档|读取\s*[“\"「]?[A-Za-z]:[\\/])",s,re.I)
    saved=re.search(r"保存(?:到|至|为)?|输出(?:到|至|为)?|另存为",s)
    apps=list(re.finditer(APP,s,re.I))
    if not source or not saved or not apps:return False
    # Explicit application after output is a cross-app task. Also recognize
    # browser and named editor used before the output, or two editor/view apps.
    return bool(any(x.start()>saved.start() for x in apps) or re.search(BROWSER,s) or len({ _normalize_app(x[0]) for x in apps })>=2)

def _public_url(raw):
    url=raw.strip().strip('“”"「」')
    if not re.match(r"https?://",url,re.I):return None
    try:return public_web.clean_url(url)
    except public_web.WebError:return None

def _safe_query(value):
    query=value.strip().strip('“”"「」')
    if not 2<=len(query)<=180 or _BAD.search(query) or _UNSUPPORTED_INLINE.search(query) or re.search(r"[A-Za-z]:[\\/]|https?://|[<>|]",query):
        return None
    return query

def _target_matches(target,dest,kind):
    text=(target or "").strip()
    if not text:return True
    if _ARTIFACT_REF.fullmatch(text):
        if kind!="explorer" and re.search(r"目录|文件夹|所在位置",text):return False
        return True
    explicit=compound._path(text)
    if not explicit:return False
    if Path(explicit)==Path(dest):return True
    if kind=="explorer" and Path(explicit)==Path(dest).parent:return True
    return False

def compile_request(goal):
    if not contains_request(goal):return None
    clauses=_parts(goal)
    if not clauses:return None
    steps=[];sources=[];produced=[];dest=None;save_id=None;browser_pending="";editor_pending=None;editor_command="";displayed=set()
    def step(kind,arg,command,after=()):
        s=Step("s%d"%(len(steps)+1),kind,arg,command,tuple(after));steps.append(s);return s.id
    def open_artifact(kind,command):
        if not dest or kind in displayed:return False
        if kind=="vscode" and Path(dest).suffix.casefold() not in {".txt",".md"}:return False
        step("show_"+kind,dest,command,(save_id,));displayed.add(kind);return True
    for clause in clauses:
        # After an output, no content changes or further writes are allowed.
        if dest is not None:
            show=_DISPLAY.fullmatch(clause) or _DISPLAY_SUFFIX.fullmatch(clause)
            if show:
                kind=_normalize_app(show["app"])
                if not kind or not _target_matches(show["target"],dest,kind) or not open_artifact(kind,clause):return None
                continue
            if _FOLDER_REF.fullmatch(clause):
                if not open_artifact("explorer",clause):return None
                continue
            return None
        if re.fullmatch(r"(?:打开|启动)\s*"+BROWSER,clause):
            if browser_pending or sources:return None
            browser_pending=clause;continue
        for pattern,kind,name in ((_READ_URL,"public_url","url"),(_SEARCH,"public_search","query")):
            match=pattern.fullmatch(clause)
            if not match:continue
            arg=_public_url(match[name]) if name=="url" else _safe_query(match[name])
            if not arg or len(sources)>=3:return None
            sid=step(kind,arg,clause);sources.append(sid);produced.append(sid)
            if match["browser"] or browser_pending:
                if "browser" in displayed:return None
                # The ordered browser display depends on the actual public
                # source, not a guessed search-result address or account.
                step("show_browser",arg,(browser_pending+"；" if browser_pending else "")+"明确请求浏览器展示实际公开来源",(sid,))
                displayed.add("browser")
            browser_pending=""
            break
        else:
            if browser_pending:return None
            m=compound._READ.fullmatch(clause)
            if m:
                path=compound._path(m[1])
                if not path or Path(path).suffix.casefold() not in office.SUPPORTED_READ or len(sources)>=3:return None
                sid=step("read",path,clause);sources.append(sid);produced.append(sid);continue
            save=_SAVE.fullmatch(clause)
            if save:
                if not sources or not produced:return None
                path=compound._path(save[1])
                if not path or Path(path).suffix.casefold() not in compound.TEXT_OUTPUT:return None
                if any(s.kind=="read" and Path(s.arg)==Path(path) for s in steps):return None
                dest=path
                deps=(produced[-1],) if any(s.id==produced[-1] and s.kind=="summarize" for s in steps) else tuple(produced)
                save_id=step("save",dest,clause,deps)
                if editor_pending and not open_artifact(editor_pending,editor_command):return None
                continue
            app=_EDITOR_PREFIX.fullmatch(clause)
            synth=app["rest"] if app else clause
            if _BAD.search(synth) or _UNSUPPORTED_INLINE.search(synth) or re.search(r"[A-Za-z]:[\\/]|https?://",synth):return None
            lengths=list(compose_local.LENGTH.finditer(synth))
            if len(lengths)>1:return None
            if lengths:
                try:
                    requested=compose_local._chinese_int(lengths[0]["n"])
                    if not 50<=requested<=1000:return None
                except ValueError:return None
            if (compound._SUMMARY.fullmatch(synth) or _SYNTH.fullmatch(synth)) and sources:
                if app:
                    editor=_normalize_app(app["app"])
                    if editor not in ("wps","word","vscode") or editor_pending:return None
                    editor_pending=editor;editor_command=clause+"（先由本地模型整理，再展示经核验的输出文档）"
                if steps and steps[-1].kind=="summarize":
                    previous=steps[-1]
                    steps[-1]=Step(previous.id,"summarize",previous.arg+"；"+synth,previous.command+"；"+clause,previous.after)
                else:
                    sid=step("summarize",synth,clause,tuple(produced));produced.append(sid)
                continue
            return None
        # Public-read branch matched, proceed to next original clause.
        continue
    if browser_pending or not dest or not sources or not displayed or len(steps)>MAX_STEPS:return None
    if not any(s.kind in ("show_wps","show_word","show_vscode","show_explorer") for s in steps):return None
    return Plan(goal,tuple(steps))

def paths(plan):
    if not isinstance(plan,Plan) or compile_request(plan.goal)!=plan:raise ValueError("跨应用计划没有通过完整用户原句核验")
    return [(s.arg,False) for s in plan.steps if s.kind=="save"]

def describe(plan):
    paths(plan)
    return "\n".join("%d. %s"%(i,s.command) for i,s in enumerate(plan.steps,1))

def _documents(step,fetcher,researcher,progress,cancelled):
    docs=[fetcher(step.arg,cancelled)] if step.kind=="public_url" else researcher(step.arg,cancelled,progress)
    if not isinstance(docs,(list,tuple)) or not 1<=len(docs)<=2:raise RuntimeError("没有取得有界公开来源")
    out=[];seen=set()
    for doc in docs:
        if not isinstance(doc,dict) or not isinstance(doc.get("text"),str) or len(doc["text"].strip())<35:
            raise RuntimeError("公开资料未取得真实可读内容")
        url=public_web.clean_url(doc["url"])
        if url in seen:continue
        seen.add(url)
        title=str(doc.get("title") or "")[:150]
        body=doc["text"][:1600]
        note="（仅取返回正文前 1600 字符的摘录）" if len(doc["text"])>1600 else "（返回的匿名公开正文）"
        out.append((url,title,body,note))
    if not out:raise RuntimeError("没有可用于核验的唯一公开资料")
    return {"text":"\n\n".join("来源 "+url+"\n"+title+"\n"+note+"\n"+body for url,title,body,note in out),
            "urls":tuple(x[0] for x in out),"source":tuple((x[0],x[1]) for x in out)}

def _json_text(raw):
    if not isinstance(raw,str):raise ValueError("模型没有返回文字")
    value=raw.strip()
    fence=chr(96)*3
    if value.startswith(fence):value=re.sub("^"+fence+r"(?:json)?\s*|\s*"+fence+"$","",value,flags=re.I)
    obj=json.loads(value)
    if not isinstance(obj,dict) or not isinstance(obj.get("text"),str):raise ValueError("正文结构不合格")
    return obj["text"]

def _validate_sources(raw,urls,requested=None,max_chars=None):
    text=_json_text(raw)
    refs={u.rstrip('。；，、！？,.!?;）)]') for u in re.findall(r'https?://[^\s<>"，。！？；]+',text)}
    if not refs<=urls:raise ValueError("正文虚构来源URL")
    if requested is not None and not compose_local._close_enough(compose_local.count_chars(text),requested):
        raise ValueError("正文长度未达到要求")
    if max_chars is not None and len(text)>max_chars:raise ValueError("资料分段摘要超过长度")
    return raw

def _compress_for_summary(step,data,generate,progress,cancelled):
    original=[{"id":dep,"evidence":data[dep]["text"]} for dep in step.after]
    if len(json.dumps(original,ensure_ascii=False,separators=(",",":")))<=compound.MAX_SOURCE:return data
    # Avoid forcing a small local model to see an oversized aggregate or
    # silently omitting sources: extract a bounded summary independently from
    # each actual source, preserve IDs, then synthesize over all extractions.
    compressed={}
    for dep in step.after:
        if cancelled():return None
        progress("资料较长，正在本地逐份提炼 "+dep+"（使用真实读取证据）")
        extract=Step("extract","summarize","为后续综合逐份提炼本资料可支持的事实、数字、限制；正文不超过 900 字符","提炼 "+dep,(dep,))
        allowed=set(data[dep].get("urls",()))
        def checked(request,source,sheet):
            return _validate_sources(generate(request,source,sheet),allowed,max_chars=900)
        result=compound._summary(extract,data,checked,progress,cancelled)
        if result is None:return None
        compressed[dep]={"text":"本地模型对实际读取证据 "+dep+" 的提炼（非原文）：\\n"+result["summary"]}
    return compressed

def _display(kind,target,show,cancelled):
    if cancelled():return False,"已取消，未展示"
    try:
        value=show(kind,target,cancelled)
        if not isinstance(value,dict) or not isinstance(value.get("message"),str) or not value["message"].strip():
            return False,"没有取得窗口核验回执"
        # A successful tool dispatch is not window evidence.
        if value.get("target") is not None:
            actual=value["target"]
            if not isinstance(actual,str):return False,"窗口回执目标无效"
            if (actual!=target if kind=="browser" else Path(actual)!=Path(target)):
                return False,"窗口回执目标与已批准的目标不一致"
        return value.get("verified") is True,value["message"][:600]
    except (RuntimeError,ValueError,OSError,TimeoutError) as exc:
        return False,"未确认实际窗口："+str(exc)[:400]

def run(plan,generate,show,progress=lambda _:None,cancelled=lambda:False,fetcher=public_web.fetch,researcher=public_web.research):
    trace=[];outputs=[];data={};shown=[];missing=[];written=False
    completed_steps=set()
    display_targets={}
    saved_proof=None
    def checkpoint():
        if saved_proof is None or len(outputs)!=1:return None
        if any(s.kind[:5]!="show_" and s.id not in completed_steps for s in plan.steps):return None
        pending=[]
        for s in plan.steps:
            if not s.kind.startswith("show_") or s.id in completed_steps:continue
            kind=s.kind[5:]
            target=display_targets.get(s.id)
            if target is None and kind!="browser":target=saved_proof.path
            if target is None:return None
            pending.append((s.id,kind,target))
        try:
            if _artifact_proof(saved_proof.path)!=saved_proof:return None
            return _issue_resume(plan,saved_proof,pending,trace,shown)
        except (OSError,ValueError,RuntimeError):return None
    def unfinished(message,outcome):
        suffix="\n已核验步骤："+("\n"+"\n".join(cmd for sid,kind,cmd in trace) if trace else "无")
        if outputs:suffix+="\n已新建并回读核验（保留原结果，不重复写入）：\n"+"\n".join(outputs)
        if written and not outputs:suffix+="\n写入可能已开始但未通过回读，不自动重试、覆盖或删除。"
        if missing:suffix+="\n未确认展示：\n"+"\n".join(missing)
        continuation=checkpoint()
        if continuation is not None:
            suffix+="\n可直接说“继续上次未完成的任务”：只核验/重试缺失窗口展示，不重新搜索、生成或写入文件。"
        return Result(message+suffix,outcome,tuple(trace),tuple(outputs),False,continuation)
    try:
        for path,_ in paths(plan):
            p=Path(path)
            if p.exists() or not p.parent.is_dir():raise FileExistsError("输出文件已存在或目录不明确，未覆盖/创建")
            permissions.require(p,"create")
        for i,s in enumerate(plan.steps,1):
            if cancelled():return unfinished("任务已停止。","cancelled")
            if any(dep not in completed_steps for dep in s.after):raise RuntimeError("缺少已核验的依赖步骤")
            progress("跨应用步骤 %d/%d：%s"%(i,len(plan.steps),s.command))
            if s.kind in ("public_url","public_search"):
                result=_documents(s,fetcher,researcher,progress,cancelled)
            elif s.kind=="read":result=compound._read(s.arg)
            elif s.kind=="summarize":
                lengths=list(compose_local.LENGTH.finditer(s.arg))
                requested=compose_local._chinese_int(lengths[0]["n"]) if lengths else None
                actual_urls={url for item in data.values() for url in item.get("urls",())}
                def checked_generate(request,source,sheet):
                    if requested is not None:request+=" 正文约 %d 字，不包含参考资料附录。"%(requested,)
                    raw=generate(request,source,sheet)
                    return _validate_sources(raw,actual_urls,requested)
                compact_data=_compress_for_summary(s,data,generate,progress,cancelled)
                if compact_data is None:return unfinished("任务已停止，未保存。","cancelled")
                result=compound._summary(s,compact_data,checked_generate,progress,cancelled)
                if result is None:return unfinished("任务已停止，未保存。","cancelled")
            elif s.kind=="save":
                content="\n\n".join(data[d]["text"] for d in s.after)
                real_sources=[]
                for item in data.values():
                    if not item.get("urls"):continue
                    for url,title in item["source"]:
                        if url not in (x[0] for x in real_sources):real_sources.append((url,title))
                if real_sources:
                    content+="\n\n实际匿名读取的公开来源（程序附录）：\n"+"\n".join(url+" — "+title for url,title in real_sources)
                if len(content)>office.LIMIT:raise ValueError("生成文档超出支持长度")
                if cancelled():return unfinished("已停止，未继续保存。","cancelled")
                written=True
                actual=office.write_new(s.arg,{"text":content},cancelled)
                if not actual and cancelled():return unfinished("已停止，未确定文件是否生成。","cancelled")
                if not actual or actual.get("verified") is not True:raise RuntimeError("文件没有通过实际回读核验")
                outputs.append(actual["path"]);result={"text":"已新建并回读："+actual["path"],"path":actual["path"]}
                # A proof is issued at write verification time, not on a
                # later resume request. If it cannot be made, no resume is offered.
                # Reuse the byte/content verification receipt from the exclusive
                # writer instead of parsing the DOCX again. Retry transient
                # Windows stat/read errors, never accept a different fingerprint.
                proof_error=None
                for attempt in range(3):
                    if cancelled():return unfinished("任务已停止；保留已回读文件。","cancelled")
                    try:
                        before=_artifact_proof(actual["path"])
                    except (OSError,ValueError,RuntimeError) as exc:
                        proof_error=exc
                        if attempt<2:time.sleep(.08);continue
                        break
                    if (before.size!=actual["bytes"] or
                        before.digest!=actual.get("sha256") or
                        (before.dev,before.ino)!=actual.get("identity")):
                        proof_error=ValueError("本次创建身份或内容指纹已改变")
                        break
                    saved_proof=before;break
                if saved_proof is None:
                    raise RuntimeError("本次生成文件已回读，但核验展示前指纹失败："+str(proof_error))
            elif s.kind.startswith("show_"):
                kind=s.kind[5:]
                if kind=="browser":
                    target=data[s.after[0]]["urls"][0]
                elif kind in ("wps","word","vscode","explorer"):
                    target=data[s.after[0]]["path"]
                    if Path(target)!=Path(s.arg) or not Path(target).is_file():raise RuntimeError("展示路径与本次已核验输出不一致")
                else:raise RuntimeError("非允许的应用展示操作")
                display_targets[s.id]=target
                if kind!="browser":
                    # The verified output must still exist with exactly its
                    # original bytes and identity before handing it to an app.
                    if saved_proof is None or _artifact_proof(target)!=saved_proof:
                        raise RuntimeError("展示前输出文件无法确认仍为本次已回读内容")
                ok,message=_display(kind,target,show,cancelled)
                if kind!="browser" and _artifact_proof(target)!=saved_proof:
                    raise RuntimeError("展示期间输出文件已改变，停止后续展示")
                result={"text":message}
                if not ok:
                    missing.append(s.command+"："+message)
                    if cancelled():return unfinished("任务已停止。","cancelled")
                    progress("窗口未核验，不重复写入或推断成功；继续独立的已授权步骤")
                    continue
                shown.append(message)
            else:raise RuntimeError("未知跨应用步骤")
            data[s.id]=result;trace.append((s.id,s.kind,s.command));completed_steps.add(s.id)
            if cancelled():return unfinished("任务已停止。","cancelled")
            progress("跨应用步骤已核验："+s.id)
        if missing:return unfinished("文档流程已执行，但未核验全部明确请求的应用展示。","unverified")
        if len(completed_steps)!=len(plan.steps):return unfinished("没有完成所有步骤。","failed")
        final="全部编排步骤已执行并核验。\n已新建并回读："+("\n".join(outputs) or "无")+"\n\n实际展示：\n"+"\n".join(shown)
        final+="\n\n核验步骤：\n"+"\n".join(cmd for _,_,cmd in trace)
        return Result(final,"verified",tuple(trace),tuple(outputs),True)
    except (ValueError,RuntimeError,OSError,TypeError,KeyError,SyntaxError) as exc:
        return unfinished("跨应用任务未完成："+str(exc),"blocked" if not trace or isinstance(exc,permissions.FilePermissionError) else "failed")


def resume(token,show,progress=lambda _:None,cancelled=lambda:False):
    """Retry only missing display steps. Requires an explicit user resume.

    No source read, public search, model call, file creation, write grant or
    overwrite can occur here. An expired/changed/replayed receipt fails closed.
    """
    if cancelled():return Result("已停止；没有执行续做。","cancelled",(),(),False)
    try:receipt=_consume_resume(token)
    except (TypeError,AttributeError,OSError,ValueError,RuntimeError) as exc:
        return Result("不能安全续做："+str(exc),"blocked",(),(),False)
    trace=list(receipt.trace);shown=list(receipt.shown)
    steps={s.id:s for s in receipt.plan.steps}
    pending=list(receipt.pending);remaining=[];missing=[]
    output=receipt.artifact.path
    def issue_still_valid():
        try:
            if _artifact_proof(output)==receipt.artifact:
                return _issue_resume(receipt.plan,receipt.artifact,remaining,trace,shown,receipt.started,receipt.attempts+1)
        except (OSError,ValueError,RuntimeError):pass
        return None
    for i,(sid,kind,target) in enumerate(pending):
        if cancelled():
            remaining.extend(pending[i:])
            again=issue_still_valid()
            return Result("续做已停止，原文档保留，不重复创建。","cancelled",tuple(trace),(output,),False,again)
        try:
            if _artifact_proof(output)!=receipt.artifact:raise ValueError("文件在续做期间改变")
        except (OSError,ValueError,RuntimeError) as exc:
            return Result("已停止续做："+str(exc)+"；请重新指定文件。","blocked",tuple(trace),(),False)
        progress("续做未核验窗口 %d/%d：%s"%(i+1,len(pending),steps[sid].command))
        ok,message=_display(kind,target,show,cancelled)
        # Never carry a proof forward if the document changed during a UI
        # operation (including an editor's accidental autosave).
        try:
            stable=_artifact_proof(output)==receipt.artifact
        except (OSError,ValueError,RuntimeError):stable=False
        if not stable:
            return Result("已停止续做：展现窗口时文档身份或内容改变，请重新指定文件。","blocked",tuple(trace),(),False)
        if ok:
            trace.append((sid,steps[sid].kind,steps[sid].command));shown.append(message)
            progress("续做窗口已核验："+sid)
        else:
            remaining.append((sid,kind,target));missing.append(steps[sid].command+"："+message)
    if cancelled():
        again=issue_still_valid()
        return Result("续做已停止，原文档保留；没有重复创建。","cancelled",tuple(trace),(output,),False,again)
    if remaining:
        again=issue_still_valid()
        message="仍有窗口展示未核验；原文档保持上次回读结果，未重复生成或写入：\n"+output+"\n\n未核验："+ "\n".join(missing)
        if again is not None:message+="\n可以再次明确续做未完成的窗口展示。"
        else:message+="\n安全续做次数已用完或回执已失效，请手动打开或重新指定文件。"
        return Result(message,"unverified",tuple(trace),(output,),False,again)
    if len({x[0] for x in trace})!=len(receipt.plan.steps):
        return Result("续做后仍缺少已核验步骤；未宣称全部完成。","failed",tuple(trace),(output,),False)
    return Result("已成功续做并核验全部剩余展示；没有重新读取、生成或写入原文档：\n"+output+"\n\n实际展示回执：\n"+"\n".join(shown),"verified",tuple(trace),(output,),True)
