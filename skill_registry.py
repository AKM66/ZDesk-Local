"""Static extension registry for trusted local skills.

Plugins are registered in source code, never loaded from document or webpage content.
The model may choose only a candidate ID emitted by the scoped agent. It cannot
supply arbitrary arguments or expand the user's authority.
"""
from dataclasses import dataclass
from typing import Callable

@dataclass(frozen=True)
class Skill:
    name:str
    description:str
    effect:str
    argument_names:frozenset
    handler:Callable

@dataclass(frozen=True)
class Candidate:
    id:str
    skill:str
    label:str
    args:dict

class Registry:
    def __init__(self):self._skills={}
    def register(self,name,description,effect,argument_names,handler):
        if name in self._skills:raise ValueError("技能名重复")
        if effect not in ("read","transform","create","report"):raise ValueError("不允许未定义的工具效果")
        self._skills[name]=Skill(name,description,effect,frozenset(argument_names),handler)
    def catalog(self):
        return [{"name":s.name,"description":s.description,"effect":s.effect,"arguments":sorted(s.argument_names)} for s in self._skills.values()]
    def invoke(self,candidate,session):
        # Only a candidate generated for this exact current state is eligible.
        eligible={c.id:c for c in session.candidates()}
        expected=eligible.get(candidate.id)
        if expected is None or expected!=candidate:raise ValueError("该操作不在用户当前授权或执行状态中")
        skill=self._skills.get(candidate.skill)
        if skill is None or set(candidate.args)!=set(skill.argument_names):raise ValueError("未知或错误的技能参数")
        if session.cancelled():raise InterruptedError("任务已停止")
        return skill.handler(session,**candidate.args)
