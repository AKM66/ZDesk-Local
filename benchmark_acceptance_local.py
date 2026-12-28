"""Opt-in, isolated task acceptance suite using the actual App.start_chat entry.

Default: deterministic local model substitute, simulated window receipts, actual
permission gate/route/tool/OOXML writer, byte/identity/readback assertions.
--live-model permits only the app's local 127.0.0.1:11435 model; still no real GUI,
public fetch, account, cloud API, download or application launch.
"""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import argparse
import hashlib
import json
import os
from pathlib import Path
import random
import re
import shutil
import socket
import tempfile
import time
from types import SimpleNamespace
import unittest.mock as mock
import xml.etree.ElementTree as ET
import zipfile

import agent
import agent_core
import cross_app_local as cross
import compound_local
import file_permissions as permissions
import general_local
import office_local as office
import task_progress


class AcceptanceError(RuntimeError):
    pass


def require(condition, message):
    # Do not use assert: acceptance must still enforce evidence under python -O.
    if not condition:
        raise AcceptanceError(message)


def hash_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def file_stamp(path):
    path=Path(path)
    st=path.stat()
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, hash_file(path))


def independent_docx_text(path):
    # Independently verify actual content using the OOXML package, not the
    # generator reply or the writer's own success flag.
    with zipfile.ZipFile(path) as archive:
        require(archive.testzip() is None, "DOCX archive CRC failed")
        require("[Content_Types].xml" in archive.namelist(), "missing content type")
        doc=ET.fromstring(archive.read("word/document.xml"))
    namespace="{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    return "\n".join("".join(t.text or "" for t in p.iter(namespace+"t"))
                     for p in doc.iter(namespace+"p"))


def _ensure_internal(root):
    require(permissions.INSTALL.drive.casefold() != "c:",
            "acceptance fixture installation must be on a non-C drive")
    allowed=permissions.INSTALL/".zdesk-state"/"tmp"
    actual=allowed.resolve(strict=False)
    require(actual==allowed.absolute(), "fixture base cannot resolve through a junction")
    # Production permission path check stays mandatory.
    permissions.require_internal(allowed)
    resolved=root.resolve(strict=False)
    require(resolved==root.absolute() and resolved.is_relative_to(actual),
            "acceptance path escaped the project-local fixture directory")


@contextmanager
def fixture_root():
    base=permissions.INSTALL/".zdesk-state"/"tmp"
    _ensure_internal(base)
    base.mkdir(parents=True, exist_ok=True)
    root=Path(tempfile.mkdtemp(prefix="ZDesk-Acceptance-", dir=str(base)))
    _ensure_internal(root)
    try:
        with mock.patch.object(tempfile, "tempdir", str(root)), mock.patch.dict(
                os.environ, {"TEMP":str(root), "TMP":str(root), "TMPDIR":str(root)}):
            yield root
    finally:
        # Verify the exact generated directory and every entry before cleanup;
        # never recursively remove through a link or reparse point.
        _ensure_internal(root)
        require(root.parent==base and root.name.startswith("ZDesk-Acceptance-"),
                "refusing cleanup outside this run's uniquely named fixture")
        if root.exists():
            for folder, dirs, files in os.walk(root, followlinks=False):
                for name in dirs+files:
                    child=Path(folder)/name
                    st=child.lstat()
                    require(not child.is_symlink() and not (getattr(st,"st_file_attributes",0)&0x400)
                            and child.resolve().is_relative_to(root.resolve()),
                            "refusing cleanup through a reparse point")
            shutil.rmtree(root)
        require(not root.exists(), "fixture cleanup did not finish")


class TextBuffer:
    def __init__(self):self.value=""
    def get(self,*args):return self.value
    def delete(self,*args):self.value=""
    def insert(self,index,value):self.value=value


class HeadlessRoot:
    """Only zero-delay executor callbacks; no Tk/Win32 foreground activity."""
    def __init__(self):self.delayed=[]
    def after(self,delay,callback,*args):
        if delay==0:callback(*args)
        else:
            self.delayed.append((delay,getattr(callback,"__name__","callback")))
            # The normal F8 polling timer is intentionally not run here. Any
            # GUI/capture path will be blocked by the guarded OS adapters.
    def withdraw(self):raise AcceptanceError("unexpected GUI path in headless benchmark")
    def deiconify(self):pass


class _InlineThread:
    def __init__(self,target=None,args=(),kwargs=None,**_):
        self.target,self.args,self.kwargs=target,args,kwargs or {}
    def start(self):
        return self.target(*self.args,**self.kwargs)


class _ThreadProxy:
    Thread=_InlineThread
    def __init__(self,original):self.original=original
    def __getattr__(self,name):return getattr(self.original,name)


def _denied(*args,**kwargs):
    raise AcceptanceError("unexpected native input, remote access, or GUI dispatch blocked")


class _BlockedUser32:
    def __getattr__(self,name):
        return _denied


@contextmanager
def network_fence(live_model):
    real_connect=socket.socket.connect
    real_connect_ex=socket.socket.connect_ex
    real_resolve=socket.getaddrinfo
    events=[]
    def allowed(address):
        require(live_model and isinstance(address,tuple) and len(address)>=2
                and address[0]=="127.0.0.1" and address[1]==11435,
                "benchmark refused non-local-model socket connection")
    def connect(sock,address):
        allowed(address);events.append(("local-model", address[1]))
        return real_connect(sock,address)
    def connect_ex(sock,address):
        allowed(address);events.append(("local-model", address[1]))
        return real_connect_ex(sock,address)
    def resolve(host,port,*args,**kwargs):
        allowed((host,port))
        return real_resolve(host,port,*args,**kwargs)
    with mock.patch.object(socket.socket,"connect",connect),mock.patch.object(
            socket.socket,"connect_ex",connect_ex),mock.patch.object(socket,"getaddrinfo",resolve):
        yield events


class Harness:
    """The real App methods with a headless goal widget and explicit UI receipts.

    No App constructor, persisted history/context, voice backend, Tk dialog,
    foreground request, screenshots, or worker threads are constructed.
    """
    def __init__(self, folder, live_model=False, facts=("17","29"),
                 allow=True, failed_windows=(), cancel_generation=False):
        self.folder=folder
        self.live_model=live_model
        self.facts=facts
        self.allow=allow
        self.failed_windows=set(failed_windows)
        self.cancel_generation=cancel_generation
        self.calls={"model":0,"dialog":0,"writer":0,"read_tools":0,
                    "display":[],"calculate":[]}
        self.messages=[];self.logs=[];self.results=[];self.snapshots=[]
        self.expected_dest=None
        self.real_model=agent.ask_workflow_content
        self.real_write=office.write_new
        self.real_read=agent_core.run_read_tool
        self.real_compound_read=compound_local._read
        self.real_compound_directory=compound_local._directory
        self.real_calculate=general_local.calculate
        self.app=agent.App.__new__(agent.App)
        a=self.app
        a.goal=TextBuffer();a.root=HeadlessRoot();a.task_progress=task_progress.Tracker()
        a.generation=0;a.voice_enabled=False;a.task_active=False;a.chat_busy=False
        a.automatic=a.resume_auto=False;a.chat_history=[];a.task_context=None
        a.file_grant=None;a.cross_checkpoint=None;a.recipe_store=None;a.diagnostics=None
        a.run=SimpleNamespace(config=lambda **_:None)
        a.preview=SimpleNamespace(config=lambda **_:None)
        a.ui=SimpleNamespace(task_update=self.snapshots.append,hide_hud=lambda:None)
        a.fill_picker=lambda targets:None
        a.set_controls=lambda busy:None
        a.chat_append=lambda text,tag=None:self.messages.append((tag,str(text)))
        a.log=self.logs.append
        original_finish=a.finish
        def finish(message,outcome=None):
            self.results.append((str(message),outcome))
            return original_finish(message,outcome=outcome)
        a.finish=finish

    def generate(self,request,source,sheet,cancelled=lambda:False,max_predict=700):
        self.calls["model"]+=1
        require(not sheet, "fixture only covers document content")
        rows=json.loads(source)
        require(len(rows)==1 and rows[0].get("id")=="s1", "actual source ID not passed")
        evidence=rows[0].get("evidence","")
        x,y=self.facts
        require(x in evidence and y in evidence and "温度传感器" in evidence and "继电器" in evidence,
                "actual source facts were not passed to the model")
        if self.cancel_generation:
            # Simulate a stop at a real generation boundary, via real App.finish.
            self.app.finish("已停止。")
            return ""
        if self.live_model:
            return self.real_model(request,source,sheet,cancelled,max_predict=max_predict)
        # A controlled substitute that only transforms actual passed-in data.
        return json.dumps({"text":f"验收资料：温度传感器 {x} 个；继电器 {y} 个。",
                           "sources":["s1"]},ensure_ascii=False)

    def confirm(self,*args,**kwargs):
        self.calls["dialog"]+=1
        prompt=str(args[1])
        require(self.expected_dest is not None, "unsolicited file permission dialog")
        target=str(Path(self.expected_dest))
        require(target.casefold() in prompt.casefold()
                or str(self.expected_dest).casefold() in prompt.casefold(),
                "confirmation did not describe the expected exact fixture path")
        return self.allow

    def write(self,path,data,cancelled):
        self.calls["writer"]+=1
        require(self.expected_dest is not None and Path(path).resolve()==self.expected_dest.resolve(),
                "unexpected write destination")
        require(Path(path).resolve().is_relative_to(self.folder.resolve()),
                "write outside acceptance case")
        return self.real_write(path,data,cancelled)

    def read(self,request,cancelled):
        self.calls["read_tools"]+=1
        require(Path(request["path"]).resolve().is_relative_to(self.folder.resolve()),
                "read outside acceptance fixture")
        return self.real_read(request,cancelled)

    def compound_read(self,path):
        self.calls["read_tools"]+=1
        require(Path(path).resolve().is_relative_to(self.folder.resolve()),
                "compound read outside acceptance fixture")
        return self.real_compound_read(path)

    def compound_directory(self,path):
        self.calls["read_tools"]+=1
        require(Path(path).resolve().is_relative_to(self.folder.resolve()),
                "compound directory outside acceptance fixture")
        return self.real_compound_directory(path)

    def calculate(self,text):
        result=self.real_calculate(text)
        self.calls["calculate"].append(result)
        return result

    def show(self,kind,target,stopped,progress):
        require(not stopped(), "display attempted after stop")
        require(kind in ("wps","explorer"), "unexpected display outside isolated case")
        require(Path(target).resolve()==self.expected_dest.resolve() and Path(target).is_file(),
                "display requested before verified output")
        # Readback happens in the actual application worker and independently here.
        body=independent_docx_text(target)
        assert_facts(body,self.facts)
        self.calls["display"].append(kind)
        return {"verified":kind not in self.failed_windows,
                "target":str(target),
                "message":"SIMULATED window receipt: "+kind}

    @contextmanager
    def connected(self):
        with ExitStack() as stack:
            for obj,name,value in (
                (agent,"threading",_ThreadProxy(agent.threading)),
                (agent,"USER",_BlockedUser32()),
                (agent,"launch_system",_denied),
                (agent,"ask_chat",_denied),
                (agent,"ask_adaptive_skill",_denied),
                (agent,"ask_tool_plan",_denied),
                (agent,"ask_workflow_content",self.generate),
                (agent.messagebox,"askyesno",self.confirm),
                (agent.app_actions,"show_verified",self.show),
                (agent.app_actions,"open_code",_denied),
                (office,"write_new",self.write),
                (agent_core,"run_read_tool",self.read),
                (compound_local,"_read",self.compound_read),
                (compound_local,"_directory",self.compound_directory),
                (general_local,"calculate",self.calculate),
            ):
                stack.enter_context(mock.patch.object(obj,name,value))
            stack.enter_context(permissions.strict_tests())
            yield self

    def submit(self,prompt):
        self.app.goal.value=prompt
        before=len(self.results)
        self.app.start_chat()
        require(len(self.results)==before+1, "actual entry did not reach a terminal result")
        snapshot=self.app.task_progress.snapshot()
        require(snapshot is not None and snapshot.terminal, "task tracker not terminal")
        require(not self.app.task_active and self.app.file_grant is None, "task remained active or grant not revoked")
        return self.results[-1][0],snapshot.phase


def assert_facts(body,facts):
    # Associate each label with its nearest count. Do not match across another
    # label/number or accept merely finding the right digits elsewhere. If the
    # model reports contradictory counts for the same label, fail closed.
    for label,n in zip(("温度传感器","继电器"),facts):
        escaped=re.escape(label)
        after=re.findall(escaped+r"[\s:：=为有共计数量约的合总是]{0,10}([0-9]+)(?!\d)",body)
        before=re.findall(r"(?<!\d)([0-9]+)\s*(?:个|只|件|台)?\s*"+escaped,body)
        counts=after or before
        require(bool(counts) and all(value==n for value in counts),
                "independent DOCX evidence missing correct associated fact "+label+"="+n)

def prepare_source(folder,facts):
    p=folder/"资料 sample.txt"
    p.write_text(f"验收合成记录，仅供测试。温度传感器={facts[0]} 个；继电器={facts[1]} 个。",encoding="utf-8")
    return p


def cross_prompt(source,dest):
    return f'读取文件 "{source.as_posix()}"，然后整理重点，保存到 "{dest.as_posix()}"，然后打开WPS，再在文件资源管理器中定位该文件'


@dataclass(frozen=True)
class Case:
    name:str
    category:str
    description:str
    run:object


def calc_case(folder,live,facts):
    h=Harness(folder,live,facts)
    # Independent expected calculation comes from the fixture, not a reply.
    x,y=int(facts[0]),int(facts[1])
    expected=x*y
    with h.connected():
        text,outcome=h.submit(f"算一下{x}乘{y}")
    require(len(h.calls["calculate"])==1 and h.calls["calculate"][0][1]==expected,
            "safe evaluator did not actually return fixture arithmetic")
    require(f"= {expected}" in text and outcome=="verified", "UI result does not match computed value")
    require(h.calls["model"]==0 and h.calls["dialog"]==0 and not list(folder.iterdir()),
            "arithmetic called unnecessary model or wrote files")
    return {"real":{"evaluator_value":expected,"executor_phase":outcome,"writes":0,"model_calls":0},
            "simulated":{"headless_ui":True},"prompt":f"算一下{x}乘{y}"}


def read_case(folder,live,facts):
    h=Harness(folder,live,facts)
    source=prepare_source(folder,facts);source_bytes=source.read_bytes()
    directory=folder/"子目录";directory.mkdir()
    other=folder/"另一个文件.txt";other.write_text("marker B",encoding="utf-8")
    child=directory/"不要递归.txt";child.write_text("nested sentinel",encoding="utf-8")
    before=hash_file(source)
    with h.connected():
        prompt=f'读取文件 "{source.as_posix()}"，然后列出目录 "{folder.as_posix()}"'
        result,outcome=h.submit(prompt)
    require(h.calls["read_tools"]==2 and source_bytes.decode("utf-8") in result,
            "actual read and list tool did not return the fixture contents")
    for name in (source.name,directory.name,other.name):
        require(name in result,"directory listing missing "+name)
    require(child.name not in result and before==hash_file(source),
            "list recursed or read changed input")
    require(h.calls["model"]==0 and h.calls["writer"]==0 and not h.calls["dialog"],"read-only task mutated or generated")
    return {"real":{"source_sha256":before,"actual_read_list_calls":2,
                    "top_level_entries":3,"nested_entry_excluded":True,
                    "source_unchanged":True,"executor_phase":outcome},
            "simulated":{"headless_ui":True},"prompt":prompt}


def cross_case(folder,live,facts):
    source=prepare_source(folder,facts);dest=folder/"report.docx"
    initial_source=hash_file(source)
    h=Harness(folder,live,facts,failed_windows=("wps",))
    h.expected_dest=dest
    with h.connected():
        explicit=cross_prompt(source,dest)
        message,outcome=h.submit(explicit)
        require(outcome=="unverified" and h.app.cross_checkpoint is not None,
                "simulated failure did not yield an unfinished, resumable result")
        first_proof=file_stamp(dest)
        independent=independent_docx_text(dest)
        assert_facts(independent,facts)
        require(h.calls["writer"]==1 and h.calls["model"]>=1 and h.calls["dialog"]==1,
                "file was not created exactly once with permission")
        first_model_count=h.calls["model"]
        require(h.calls["read_tools"]==1,"cross-app source was not really read once")
        require(h.calls["display"]==["wps","explorer"],"initial app order wrong")
        h.failed_windows.clear()
        resumed,resumed_outcome=h.submit("继续上次未完成的任务")
        require(resumed_outcome=="verified" and h.app.cross_checkpoint is None,
                "resume did not complete remaining simulated receipt")
        require(first_proof==file_stamp(dest) and independent==independent_docx_text(dest),
                "resume rewrote/replaced/changed actual artifact")
        require(h.calls["writer"]==1 and h.calls["model"]==first_model_count and h.calls["dialog"]==1
                and h.calls["read_tools"]==1,
                "resume repeated source read, save, model synthesis or file permission")
        require(h.calls["display"]==["wps","explorer","wps"],"resume retried a verified app")
        require(initial_source==hash_file(source),"source changed")
        require(len(list(folder.glob("*.docx")))==1,"unexpected extra DOCX artifacts")
        # Exact receipt is one-use and app has no token anymore. Repeated follow-up
        # must not dispatch additional windows, writes, or generation.
        _,third=h.submit("继续上次未完成的任务")
        require(third=="blocked" and h.calls["display"]==["wps","explorer","wps"]
                and h.calls["writer"]==1 and first_proof==file_stamp(dest),
                "repeat resumed request unexpectedly dispatched")
    return {"real":{"source_sha256":initial_source,"output_sha256":first_proof[-1],
                    "output_bytes":first_proof[2],"independent_ooxml_readback":True,
                    "facts":list(facts),"writer_calls":h.calls["writer"],
                    "model_callback_calls":first_model_count,"permission_requests":h.calls["dialog"],"actual_source_read_calls":h.calls["read_tools"],
                    "unchanged_file_id_size_mtime_hash_on_resume":True,
                    "executor_phases":[outcome,resumed_outcome,third]},
            "simulated":{"headless_ui":True,"model_substitute":not live,
                         "window_actions":["wps failed","explorer receipt","wps resume receipt"]},
            "prompt":explicit,"resume_prompt":"继续上次未完成的任务"}


def denied_case(folder,live,facts):
    source=prepare_source(folder,facts);dest=folder/"denied.docx"
    h=Harness(folder,live,facts,allow=False);h.expected_dest=dest
    before=hash_file(source)
    with h.connected():
        prompt=cross_prompt(source,dest)
        _,outcome=h.submit(prompt)
    require(outcome=="cancelled" and not dest.exists() and list(folder.iterdir())==[source],
            "permission refusal created or changed output")
    require(h.calls["dialog"]==1 and h.calls["writer"]==0 and h.calls["model"]==0
            and not h.calls["display"] and h.calls["read_tools"]==0 and before==hash_file(source),
            "permission refusal executed forbidden work")
    return {"real":{"source_sha256":before,"output_exists":False,"writer_calls":0,
                    "model_calls":0,"permission_requests":1,"executor_phase":outcome},
            "simulated":{"headless_ui":True,"permission_decision":"No"},"prompt":prompt}


def cancelled_case(folder,live,facts):
    source=prepare_source(folder,facts);dest=folder/"cancelled.docx"
    h=Harness(folder,False,facts,cancel_generation=True);h.expected_dest=dest
    before=hash_file(source)
    with h.connected():
        prompt=cross_prompt(source,dest)
        _,outcome=h.submit(prompt)
    require(outcome=="cancelled" and not dest.exists() and list(folder.iterdir())==[source],
            "stop before save left an output")
    require(h.calls["model"]==1 and h.calls["dialog"]==1 and h.calls["writer"]==0
            and not h.calls["display"] and before==hash_file(source),
            "generation stop failed to fence write/display")
    return {"real":{"source_sha256":before,"output_exists":False,"writer_calls":0,
                    "generation_callbacks_before_stop":1,"permission_requests":1,"executor_phase":outcome},
            "simulated":{"headless_ui":True,"model_substitute":True,
                         "stop_injected_at_generation_boundary":True},"prompt":prompt}


CASES=(
    Case("calculate","算式","安全本地算式，独立计算结果和调用次数",calc_case),
    Case("read_list","本地只读","真实读取并列目录，校验不递归和原文件哈希",read_case),
    Case("cross_resume","跨应用和续做","独占创建DOCX/独立回读；模拟展示失败后原件不变且只续做失败步骤",cross_case),
    Case("permission_denied","权限","真实权限入口；模拟拒绝后没有输出、模型或展示",denied_case),
    Case("cancel_before_save","取消","真实取消/代数隔离；生成回调边界模拟停止，不启动写入",cancelled_case),
)


def run_suite(names=None,live_model=False,variant=0,on_result=None):
    require(names is None or set(names)<={c.name for c in CASES},"unknown acceptance case")
    picked=tuple(c for c in CASES if names is None or c.name in names)
    require(picked,"no matching acceptance cases")
    rng=random.Random(variant)
    # Variant zero is documented and stable; alternative variants change both
    # prompt arithmetic and actual source facts without rewriting any expected values.
    facts=("17","29") if variant==0 else (str(rng.randint(13,45)),str(rng.randint(46,80)))
    rows=[]
    with fixture_root() as root,network_fence(live_model) as connections:
        for case in picked:
            folder=root/case.name
            _ensure_internal(folder);folder.mkdir()
            start=time.perf_counter();net_start=len(connections)
            try:
                detail=case.run(folder,live_model,facts)
                passed=True
            except Exception as exc:
                detail={"error":type(exc).__name__+": "+str(exc)}
                passed=False
            row={"case":case.name,"category":case.category,"passed":passed,
                 "elapsed_s":round(time.perf_counter()-start,3),
                 "local_model_socket_connections":len(connections)-net_start,**detail}
            rows.append(row)
            if on_result:on_result(row)
    return {"backend":"live local model" if live_model else "deterministic local substitute",
            "gui":"simulated receipts; never controlled actual foreground",
            "fixture_scope":"project-local .zdesk-state/tmp; removed",
            "remote_network":"blocked",
            "variant":variant,"passed":sum(r["passed"] for r in rows),"total":len(rows),
            "all_passed":all(r["passed"] for r in rows),"results":rows}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list",action="store_true")
    parser.add_argument("--case",action="append",choices=[c.name for c in CASES],help="repeat to select cases")
    parser.add_argument("--variant",type=int,default=0,help="deterministic synthetic data variant")
    parser.add_argument("--live-model",action="store_true",help="opt-in to existing local Ollama only; no model download")
    args=parser.parse_args()
    if args.list:
        for case in CASES:print(case.name+" — "+case.description)
        return 0
    report=run_suite(args.case,args.live_model,args.variant,
                     lambda row:print(json.dumps(row,ensure_ascii=False),flush=True))
    summary={k:v for k,v in report.items() if k!="results"}
    print(json.dumps({"summary":summary},ensure_ascii=False),flush=True)
    return 0 if report["all_passed"] else 1


if __name__=="__main__":
    raise SystemExit(main())
