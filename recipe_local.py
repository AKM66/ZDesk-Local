"""Verified recipe cache: only offsets in the *current* user request, not text.

No automation can run from this cache alone. A current explicit request must
match its digest and pass the current compound compiler and normal permissions.
Results, source data, paths, screenshots, credentials and grants are not stored.
"""
import ast
import hashlib
import hmac
import json
import math
import os
from pathlib import Path
import re
import secrets
import tempfile
import threading
import time

import compound_local as compound
import file_permissions as permissions
import memory_local
import general_local as general

FILE=permissions.state_root()/"verified_recipes.json"
SCHEMA=2
CONTRACT="compound-semantic-v1"
LIMIT=48
MAX_BYTES=32768
LIFETIME=30*86400
_LOCK=threading.RLock()


def _offsets(goal,clauses):
    if not isinstance(goal,str) or not 1<=len(goal)<=2000 or not 2<=len(clauses)<=8:return None
    pos=0;spans=[]
    for part in clauses:
        if not isinstance(part,str) or not part:return None
        start=goal.find(part,pos)
        if start<0:return None
        pos=start+len(part);spans.append([start,pos])
    return spans


def _valid_spans(spans):
    if not isinstance(spans,list) or not 2<=len(spans)<=8:return False
    pos=0
    for span in spans:
        if not isinstance(span,list) or len(span)!=2 or any(type(v) is not int for v in span):return False
        a,b=span
        if not pos<=a<b<=2000 or b-a>500:return False
        pos=b
    return True


# Only today's exact clause validator is trusted. This splitter may decline
# ambiguous requests; it cannot create or normalize operands before validation.
# The quote alternatives win, so connectors inside quoted filenames stay literal.
_BOUNDARY=re.compile(r'“[^”]*”|「[^」]*」|‘[^’]*’|"[^"]*"|(?:首先|先|然后|接着|随后|之后|最后|接下来|再来|再|并且|并|同时|以及|另外|帮我|请你|请|[，,；;。\s])+(?=读取|查看|读一下|列出|计算|算一下|算一算|统计|数一数|本地总结|总结|概括|汇总|对比|比较|整理|提炼|分析|提取|保存|输出|写入|另存为|把|将)')

def _current_equivalent_plan(goal):
    # Do not relax the existing model_candidate or full original-text proof.
    if not compound.model_candidate(goal):return None
    source=compound._PREFIX.sub("",compound.tasks.command_text(goal))
    start=0;clauses=[]
    for m in _BOUNDARY.finditer(source):
        if m.group()[0] in '“「‘"':continue
        part=source[start:m.start()].strip(" ，,；;。")
        if part:clauses.append(part)
        start=m.end()
        if len(clauses)>=compound.MAX_STEPS:return None
    tail=source[start:].strip(" ，,；;。")
    if tail:clauses.append(tail)
    return compound.validate_model_plan(goal,clauses) if len(clauses)>=2 else None

def _semantics(plan):
    """Canonical allowed action/dependency operands only, never persisted raw."""
    if not isinstance(plan,compound.Plan):return None
    values=[]
    for step in plan.steps:
        value=step.arg
        if step.kind=="calculate":
            # Equivalent math notation/spacing, not equivalence of numeric result.
            # e.g. 25乘36 and 25*36 match; 24*37 does not, even if same result.
            expr,_=general.calculate(value)
            value=ast.dump(ast.parse(expr,mode="eval"),include_attributes=False)
        elif step.kind=="count" and value=="文件夹":
            value="目录"
        elif step.kind not in ("read","directory","count","summarize","save"):
            return None
        values.append((step.id,step.kind,value,step.after))
    return json.dumps(values,ensure_ascii=False,separators=(",",":"))

class RecipeStore:
    def __init__(self,path=FILE,clock=time.time):
        self.path=Path(path);self.clock=clock

    def _check_path(self):
        actual=permissions.require_internal(self.path)
        base=permissions.state_root().resolve()
        if self.path.is_symlink() or not actual.is_relative_to(base):raise ValueError("经验缓存必须在本地状态目录")

    def _empty(self):
        return {"schema":SCHEMA,"contract":CONTRACT,"salt":secrets.token_hex(16),"records":[],"equivalent":[]}

    def _load(self):
        try:
            self._check_path()
            with self.path.open("rb") as f:raw=f.read(MAX_BYTES+1)
            if len(raw)>MAX_BYTES:return self._empty()
            obj=json.loads(raw)
            if not isinstance(obj,dict) or obj.get("schema")!=SCHEMA or obj.get("contract")!=CONTRACT or not isinstance(obj.get("salt"),str) or not re.fullmatch("[0-9a-f]{32}",obj["salt"]):
                return self._empty()
            records=[];now=self.clock()
            rows=obj.get("records",[])
            if not isinstance(rows,list):return self._empty()
            for row in rows[-LIMIT:]:
                if not isinstance(row,dict) or set(row)!={"key","spans","at"}:continue
                if not isinstance(row["key"],str) or not re.fullmatch("[0-9a-f]{64}",row["key"]) or not _valid_spans(row["spans"]):continue
                at=row["at"]
                if type(at) not in (float,int) or not math.isfinite(at) or not -60<=now-at<=LIFETIME:continue
                records.append(row)
            equivalent=[]
            rows=obj.get("equivalent",[])
            if not isinstance(rows,list):return self._empty()
            for row in rows[-LIMIT:]:
                if not isinstance(row,dict) or set(row)!={"key","at"}:continue
                if not isinstance(row["key"],str) or not re.fullmatch("[0-9a-f]{64}",row["key"]):continue
                at=row["at"]
                if type(at) not in (float,int) or not math.isfinite(at) or not -60<=now-at<=LIFETIME:continue
                equivalent.append(row)
            return {"schema":SCHEMA,"contract":CONTRACT,"salt":obj["salt"],"records":records,"equivalent":equivalent}
        except (OSError,ValueError,TypeError,RuntimeError,OverflowError):return self._empty()

    def _key(self,goal,salt):
        return hmac.new(bytes.fromhex(salt),goal.encode("utf-8"),hashlib.sha256).hexdigest()

    def _save(self,obj):
        self._check_path()
        self.path.parent.mkdir(parents=True,exist_ok=True)
        payload=json.dumps(obj,separators=(",",":")).encode()
        if len(payload)>MAX_BYTES:raise ValueError("经验缓存超限")
        temp=None
        try:
            with tempfile.NamedTemporaryFile("wb",dir=self.path.parent,prefix=".recipe-",suffix=".tmp",delete=False) as f:
                temp=Path(f.name);permissions.require_internal(temp)
                f.write(payload);f.flush();os.fsync(f.fileno())
            os.replace(temp,self.path)
        finally:
            if temp is not None:
                try:temp.unlink(missing_ok=True)
                except OSError:pass

    def recall(self,goal):
        if not isinstance(goal,str) or not 1<=len(goal)<=2000 or memory_local.SENSITIVE.search(goal):return None
        with _LOCK:
            obj=self._load();key=self._key(goal,obj["salt"])
            for row in reversed(obj["records"]):
                if not hmac.compare_digest(key,row["key"]):continue
                if any(b>len(goal) for a,b in row["spans"]):return None
                # Re-run today's lossless original-string verification;
                # a changed parser or tampered cache cannot authorize steps.
                return compound.validate_model_plan(goal,[goal[a:b] for a,b in row["spans"]])
            if not obj["equivalent"]:return None
            plan=_current_equivalent_plan(goal)
            if plan is None:return None
            signature=_semantics(plan)
            if signature is None:return None
            key=self._key("semantic:"+signature,obj["salt"])
            if any(hmac.compare_digest(key,row["key"]) for row in obj["equivalent"]):
                return plan
        return None

    def remember(self,plan,result,cancelled=lambda:False):
        if cancelled() or not isinstance(plan,compound.Plan) or not plan.clauses:return False
        if memory_local.SENSITIVE.search(plan.goal):return False
        if not isinstance(result,compound.Result) or not result.completed or result.outcome!="verified":return False
        if result.trace!=tuple((s.id,s.kind,s.command) for s in plan.steps):return False
        if tuple(Path(p) for p in result.outputs)!=tuple(Path(s.arg) for s in plan.steps if s.kind=="save"):return False
        if compound.validate_model_plan(plan.goal,plan.clauses)!=plan:return False
        spans=_offsets(plan.goal,plan.clauses)
        if spans is None or not _valid_spans(spans):return False
        try:
            with _LOCK:
                if cancelled():return False
                obj=self._load();key=self._key(plan.goal,obj["salt"])
                rows=[row for row in obj["records"] if row["key"]!=key]
                rows.append({"key":key,"spans":spans,"at":self.clock()})
                obj["records"]=rows[-LIMIT:]
                signature=_semantics(plan)
                if signature is not None:
                    semantic_key=self._key("semantic:"+signature,obj["salt"])
                    equivalents=[row for row in obj["equivalent"] if row["key"]!=semantic_key]
                    equivalents.append({"key":semantic_key,"at":self.clock()})
                    obj["equivalent"]=equivalents[-LIMIT:]
                if cancelled():return False
                self._save(obj)
                return True
        except (OSError,ValueError,RuntimeError,TypeError):return False

    def count(self):
        with _LOCK:return len(self._load()["records"])

    def clear(self):
        with _LOCK:
            self._check_path();self.path.unlink(missing_ok=True)
