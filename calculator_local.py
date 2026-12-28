"""Exact, bounded Windows Calculator UI task. No model and no file writes."""
from dataclasses import dataclass
from decimal import Decimal,InvalidOperation
import math,re,os,ctypes
from ctypes import wintypes
from pathlib import Path
import app_actions
import general_local
import screen_local as screen

OPS={"+":"plusButton","-":"minusButton","*":"multiplyButton","/":"divideButton"}

@dataclass(frozen=True)
class Plan:
    expression:str
    expected:float|int
    buttons:tuple

def compile_request(subject):
    expr,value=general_local.calculate(subject)
    m=re.fullmatch(r"(\d{1,6})\s*([+\-*/])\s*(\d{1,6})",expr)
    if not m:return None
    ids=tuple("num"+x+"Button" for x in m[1])+(OPS[m[2]],)+tuple("num"+x+"Button" for x in m[3])+("equalButton",)
    return Plan(expr,value,ids)

def target(items,identifier,invoke=False):
    matches=[t for t in items if t.get("source")=="uia" and str(t.get("automation_id","")).casefold()==identifier.casefold()]
    if invoke:matches=[t for t in matches if t.get("invokable") and t.get("runtime_id") and t.get("role")=="Button"]
    return screen.unique_observed_control(matches)

def display(items):
    t=target(items,"CalculatorResults")
    if not t:return None
    raw=str(t.get("text","")).strip()
    # Native CalculatorResults, not arbitrary page numbers or another control.
    m=re.fullmatch(r"(?:Display is\s*|显示为\s*|显示\s*[：:]?\s*)?([−\-+]?\d[\d,]*(?:\.\d+)?(?:[eE][+\-]?\d+)?)",raw,re.I)
    if not m:return None
    try:return Decimal(m[1].replace("−","-").replace(",",""))
    except InvalidOperation:return None

def read_matches(actual,expected):
    if actual is None:return False
    try:return math.isclose(float(actual),float(expected),rel_tol=1e-12,abs_tol=1e-12)
    except (ValueError,OverflowError):return False

def window_matches(hwnd):
    if not hwnd:return False
    exe=app_actions.window_executable_path(hwnd)
    if not exe:return False
    parts=[x.casefold() for x in Path(exe).parts]
    name=Path(exe).name.casefold()
    system=Path(os.environ.get("SystemRoot",r"C:\\Windows"))
    packaged="windowsapps" in parts and any(x.startswith("microsoft.windowscalculator_") for x in parts)
    trusted=(name in {"calc.exe","applicationframehost.exe"} and Path(exe).parent==system/"System32") or name=="calculatorapp.exe" and packaged
    if not trusted:return False
    title=ctypes.create_unicode_buffer(256)
    app_actions.U.GetWindowTextW(hwnd,title,256)
    return title.value.strip().casefold() in {"计算器","calculator"}

def visible_window():
    # Identify exactly one visible trusted Calculator frame; do not select a
    # random window because a launch left the intended app in the background.
    matches=[]
    callback_type=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
    @callback_type
    def collect(hwnd,param):
        if app_actions.U.IsWindowVisible(hwnd):
            title=ctypes.create_unicode_buffer(256);app_actions.U.GetWindowTextW(hwnd,title,256)
            if title.value.strip().casefold() in {"计算器","calculator"} and window_matches(hwnd):matches.append(hwnd)
        return True
    app_actions.U.EnumWindows(collect,0)
    return matches[0] if len(matches)==1 else None

def run(plan,observe,invoke,guard,progress=lambda _:None):
    if not isinstance(plan,Plan):raise ValueError("无有效计算器计划")
    if not guard():raise RuntimeError("计算器前台不匹配，未操作")
    initial=observe()
    if display(initial) is None:raise RuntimeError("未确认实际计算器显示，未操作")
    # Clear only an explicitly identified calculator input-clear control, never
    # history or memory. A new calculation may start from an existing result.
    steps=("clearButton",)+plan.buttons
    for index,identifier in enumerate(steps,1):
        if not guard():raise RuntimeError("计算器前台改变，停止输入")
        items=observe()
        button=target(items,identifier,True)
        if not button:raise RuntimeError("未找到唯一真实计算器按钮 "+identifier+"，未猜测坐标")
        progress("计算器步骤 %d/%d：%s"%(index,len(steps),identifier))
        if not guard():raise RuntimeError("计算器前台改变，未派发按钮")
        invoke(button) # never repeat a potentially dispatched button
        if not guard():raise RuntimeError("按钮派发后计算器前台改变")
    for _ in range(3):
        if not guard():raise RuntimeError("计算器回读前前台改变")
        actual=display(observe())
        if read_matches(actual,plan.expected):return actual
    raise RuntimeError("计算器真实显示未匹配本地独立计算结果；不重复按键")
