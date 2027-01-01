"""Exact local Windows primitives. No model-generated command, path or URL."""
import ctypes as c
from ctypes import wintypes as w
import re, shutil, time

# Canonical page, documented Windows Settings URI, independent page evidence.
PAGES={
    "显示":("display",r"显示器分辨率|显示分辨率|夜间模式|缩放"),
    "声音":("sound",r"音量|选择播放声音的位置|输出设备"),
    "蓝牙":("bluetooth",r"添加设备|蓝牙开关"),
    "通知":("notifications",r"请勿打扰|来自应用|通知和操作"),
    "鼠标":("mousetouchpad",r"鼠标指针速度|鼠标主按钮"),
    "键盘":("easeofaccess-keyboard",r"粘滞键|筛选键"),
    "网络":("network-status",r"高级网络设置|网络属性|网络状态"),
    "Wi-Fi":("network-wifi",r"显示可用网络|管理已知网络|Wi-Fi 属性"),
    "以太网":("network-ethernet",r"网络配置文件类型|链接速度|IP 分配"),
    "代理":("network-proxy",r"自动设置代理|手动设置代理"),
    "VPN":("network-vpn",r"添加 VPN|VPN 连接"),
    "电源":("powersleep",r"屏幕和睡眠|电源模式|屏幕、睡眠"),
    "电池":("batterysaver",r"电池使用情况|节电模式|节能模式"),
    "存储":("storagesense",r"存储感知|临时文件|存储管理"),
    "应用":("appsfeatures",r"已安装的应用|应用和功能|应用列表"),
    "默认应用":("defaultapps",r"设置应用程序的默认值|设置链接类型|设置文件类型"),
    "启动应用":("startupapps",r"启动影响|启动时自动运行|高影响|低影响"),
    "日期时间":("dateandtime",r"自动设置时间|设置时区|立即同步"),
    "语言":("regionlanguage",r"Windows 显示语言|首选语言|语言和区域"),
    "个性化":("personalization",r"最近使用的图像|选择要应用的主题|选择背景"),
    "背景":("personalization-background",r"个性化设置背景|选择照片|选择图片"),
    "颜色":("colors",r"选择模式|强调色|透明效果"),
    "任务栏":("taskbar",r"任务栏行为|任务栏项"),
    "锁屏":("lockscreen",r"个性化设置锁屏界面|锁屏界面状态"),
    "打印机":("printers",r"添加设备|打印机属性|让 Windows 管理默认打印机"),
    "触摸板":("devices-touchpad",r"三指手势|触摸板灵敏度|光标速度"),
    "系统信息":("about",r"设备规格|Windows 规格|系统类型"),
    "更新":("windowsupdate",r"检查更新|更新历史记录"),
}
ALIASES={
    "屏幕":"显示","分辨率":"显示","音频":"声音","音量":"声音",
    "网络和internet":"网络","网络和互联网":"网络","无线网络":"Wi-Fi","wifi":"Wi-Fi","wi-fi":"Wi-Fi",
    "网卡":"以太网","电源和睡眠":"电源","电源和电池":"电源","睡眠":"电源","息屏":"电源",
    "磁盘":"存储","硬盘":"存储","应用程序":"应用","已安装的应用":"应用","开机启动":"启动应用",
    "时间":"日期时间","日期和时间":"日期时间","区域和语言":"语言","语言和区域":"语言",
    "壁纸":"背景","桌面背景":"背景","锁屏界面":"锁屏","打印机和扫描仪":"打印机",
    "关于":"系统信息","电脑信息":"系统信息","windows更新":"更新","系统更新":"更新",
}
def key(s):return re.sub(r"\s+","",s).casefold()
def page_name(s):
    return {**{key(k):k for k in PAGES},**{key(k):v for k,v in ALIASES.items()}}.get(key(s))
def settings_request(s):
    m=re.fullmatch(r"(?:打开|进入|查看)(?:电脑|系统|Windows)?(?:的)?(.{1,30}?)(?:设置)(?:页面)?",s,re.I)
    if m:
        name=page_name(m[1])
        if name:return name
    m=re.fullmatch(r"(?:打开|进入|查看)(.{1,30}?)设置(?:页面)?",s,re.I)
    if m and page_name(m[1]):return page_name(m[1])
    m=re.fullmatch(r"(?:打开|进入)(?:Windows\s*)?设置[，,]\s*(?:进入|打开)(.{1,30})页面",s,re.I)
    if m:return page_name(m[1])
    return None

def status_request(s):
    if re.search(r"^(?:怎么|如何|为什么|不要|别|只回答|解释|什么)|设置|删除|清理|修改|打开|安装|关闭|重启",s,re.I):return None
    s=re.sub(r"^(?:查看|查询|检查|显示|告诉我|看看|看一下|看下)\s*","",s)
    s=re.sub(r"^(?:我的|当前|本机|电脑|系统)(?:的)?\s*","",s)
    m=re.fullmatch(r"([A-Za-z])\s*盘(?:的)?(?:剩余|可用|还有|容量|使用|占用|空间|还剩|空闲|已用|总容量|储存|存储)+(?:多少)?(?:空间|容量|情况|多少|状态)?",s,re.I)
    if m:return ("disk",m[1].upper())
    if re.fullmatch(r"(?:内存|RAM)(?:的)?(?:占用|使用率|使用情况|剩余|可用|总量|大小|状态|还有多少|剩余多少|容量|信息)?",s,re.I):return ("memory","")
    if re.fullmatch(r"(?:CPU|处理器)(?:的)?(?:使用率|占用率|占用|使用|使用情况|负载|状态|利用率)",s,re.I):return ("cpu","")
    if re.fullmatch(r"(?:电池|电量)(?:的)?(?:状态|剩余|多少|还有多少|剩余多少|电量|信息)?",s):return ("battery","")
    if re.fullmatch(r"(?:配置|硬件配置|系统信息|电脑配置|设备信息|硬件信息)",s):return ("summary","")
    return None

class Memory(c.Structure):
    _fields_=[("length",w.DWORD),("load",w.DWORD)]+[(k,c.c_ulonglong) for k in
      ("total","available","total_page","available_page","total_virtual","available_virtual","extended")]
class Battery(c.Structure):
    _fields_=[("ac",c.c_ubyte),("flags",c.c_ubyte),("percent",c.c_ubyte),
      ("saving",c.c_ubyte),("life",w.DWORD),("full",w.DWORD)]
def gib(n):return f"{n/1024**3:.2f} GiB"
def memory():
    data=Memory();data.length=c.sizeof(data)
    if not c.windll.kernel32.GlobalMemoryStatusEx(c.byref(data)):raise OSError("无法读取内存")
    return f"内存：已使用 {gib(data.total-data.available)} / {gib(data.total)}，可用 {gib(data.available)}，占用 {data.load}%"
def cpu(cancelled):
    def sample():
        times=[w.FILETIME() for _ in range(3)]
        if not c.windll.kernel32.GetSystemTimes(*(c.byref(x) for x in times)):raise OSError("无法读取 CPU")
        return [(x.dwHighDateTime<<32)|x.dwLowDateTime for x in times]
    a=sample()
    for _ in range(5):
        if cancelled():return ""
        time.sleep(.1)
    b=sample()
    idle,kernel,user=(y-x for x,y in zip(a,b));total=kernel+user
    if total<=0 or not 0<=idle<=total:raise RuntimeError("CPU 计数无有效变化")
    return f"CPU：当前约 {(total-idle)*100/total:.1f}%（0.5 秒采样）"
def battery():
    data=Battery()
    if not c.windll.kernel32.GetSystemPowerStatus(c.byref(data)):raise OSError("无法读取电池")
    if data.flags!=255 and data.flags&128:return "此设备没有系统可识别的电池。"
    if data.percent>100:return "Windows 未返回可用电池电量。"
    return f"电池：{data.percent}%，"+{0:"使用电池",1:"接通电源"}.get(data.ac,"电源状态未知")
def report(request,cancelled=lambda:False):
    if cancelled():return ""
    kind,detail=request
    if kind=="disk":
        if not re.fullmatch(r"[A-Z]",detail):raise ValueError("需要明确盘符")
        root=detail+":/"
        if c.windll.kernel32.GetDriveTypeW(root) not in (2,3):raise RuntimeError("未找到本机固定或可移动磁盘")
        d=shutil.disk_usage(root)
        return f"{detail}盘：已使用 {gib(d.used)}，可用 {gib(d.free)}，总容量 {gib(d.total)}"
    if kind=="memory":return memory()
    if kind=="cpu":return cpu(cancelled)
    if kind=="battery":return battery()
    if kind=="summary":
        import platform
        return "\n".join([f"Windows {platform.release()}，{platform.machine()}，逻辑处理器 {__import__('os').cpu_count()} 个",memory(),battery()])
    raise ValueError("未知只读查询")

def change_window(action,hwnd,valid,guard,*,user32=None,wait=time.sleep):
    """Only mutate the already bound window, once, after human-idle guard."""
    if action not in ("minimize","maximize","restore"):raise ValueError("未知窗口操作")
    u=user32 or c.windll.user32
    def state():
        return bool(u.IsIconic(hwnd)) if action=="minimize" else bool(u.IsZoomed(hwnd)) if action=="maximize" else not (u.IsIconic(hwnd) or u.IsZoomed(hwnd))
    if not valid() or not guard():raise RuntimeError("目标窗口或真人输入状态已变化")
    if not state():
        if not u.ShowWindowAsync(hwnd,{"minimize":6,"maximize":3,"restore":9}[action]):raise RuntimeError("窗口未接受操作")
    streak=0
    for _ in range(20):
        if not valid() or not guard():raise RuntimeError("操作中断，未核验结果")
        streak=streak+1 if state() else 0
        if streak>=2:return True
        wait(.1)
    return False


# Strict, whole-utterance grammar accepts both verb-first and object-first
# instructions. Share it between typed and voice routes. Never interpret
# a question, negation, quoted instruction or compound request as a write.
SYS=r"(?:我的|这台|本机的)?(?:(?:Windows\s*)?(?:电脑|计算机|系统|本机)|Windows)(?:的)?"
NUM=r"(?:100|[1-9]?\d|[零〇一二两三四五六七八九十百]{1,4})"
PERCENT=r"(?:百分之)?("+NUM+r")[%％]?"
SETVERB=r"(?:设置|设定|设|调整|调节|调|改|修改)"
SETLINK=r"(?:为|成|到|至)"
DIRECTION=r"(调高|提高|增大|加大|增高|增加|调大|调低|降低|减小|减少|调小|大|高|小|低)"
DELTA_SUFFIX=r"(?:一点|点|一些|一下)?"
def number(value):
    if value.isdecimal():return int(value)
    digits=dict(zip("零一二三四五六七八九",range(10)));digits.update({"〇":0,"两":2})
    if value in ("一百","百"):return 100
    if value in digits:return digits[value]
    if value.count("十")==1:
        left,right=value.split("十")
        if (not left or left in digits) and (not right or right in digits):
            return (digits[left] if left else 1)*10+(digits[right] if right else 0)
    return None
def percent_request(s,target):
    # target incorporates only the supported setting noun and qualifiers.
    if re.fullmatch(r"(?:查看|查询|检查|告诉我|看看|看一下)?"+target+r"(?:状态|是多少|多少|是多大)?",s,re.I):
        return ("read",None)
    for form in (r"(?:把|将)?"+target+SETVERB+SETLINK+PERCENT,SETVERB+target+SETLINK+PERCENT):
        m=re.fullmatch(form,s,re.I)
        if m:
            value=number(m[1])
            return ("set",value) if value is not None and 0<=value<=100 else None
    for form in (r"(?:把|将)?"+target+DIRECTION+PERCENT,DIRECTION+target+PERCENT):
        m=re.fullmatch(form,s,re.I)
        if m:
            amount=number(m[2])
            if amount is None or not 1<=amount<=100:return None
            return ("delta",amount if m[1] in ("调高","提高","增大","加大","增高","增加","调大","大","高") else -amount)
    for form in (r"(?:把|将)?"+target+DIRECTION+DELTA_SUFFIX,DIRECTION+target+DELTA_SUFFIX):
        m=re.fullmatch(form,s,re.I)
        if m:return ("delta",10 if m[1] in ("调高","提高","增大","加大","增高","增加","调大","大","高") else -10)
    return None

def audio_request(s):
    """Explicit system/master volume, distinct from unqualified media controls."""
    s=s.strip()
    target=SYS+r"(?:声音|音量)"
    result=percent_request(s,target)
    if result:return result
    if re.fullmatch(r"(?:把|将)?"+SYS+r"静音|静音"+SYS,s,re.I):return ("mute",True)
    if re.fullmatch(r"(?:取消|解除)"+SYS+r"静音|(?:取消|解除)静音"+SYS,s,re.I):return ("mute",False)
    return None

def brightness_request(s):
    return percent_request(s,r"(?:"+SYS+r")?(?:屏幕|显示器)?(?:的)?亮度")

def power_request(s):
    target=r"(?:"+SYS+r")?(息屏|熄屏|关闭屏幕|屏幕关闭|睡眠|待机|待机息屏|息屏和睡眠|息屏和待机)(?:的)?(?:时间|时长|超时)?"
    modes={"息屏":"display","熄屏":"display","关闭屏幕":"display","屏幕关闭":"display","睡眠":"sleep","待机":"sleep",
           "待机息屏":"both","息屏和睡眠":"both","息屏和待机":"both"}
    source=r"(接通电源时|插电时|使用电池时|电池供电时)?"
    def supplies(label):
        return ("ac",) if label in ("接通电源时","插电时") else ("dc",) if label in ("使用电池时","电池供电时") else ("ac","dc")
    m=re.fullmatch(r"(?:查看|查询|检查|告诉我)"+source+target+r"(?:是多少|多少)?",s,re.I)
    if m:return ("read",modes[m[2]],supplies(m[1]),None)
    duration=r"((?:\d{1,4}|[零〇一二两三四五六七八九十百]{1,4})(?:小时|分钟|秒钟|秒)|从不|永不)"
    for pattern in (source+r"(?:把|将)?"+target+SETVERB+SETLINK+duration,
                    source+SETVERB+target+SETLINK+duration):
        m=re.fullmatch(pattern,s,re.I)
        if not m:continue
        raw=m[3]
        if raw in ("从不","永不"):seconds=0
        else:
            t=re.fullmatch(r"(.+?)(小时|分钟|秒钟|秒)",raw)
            value=number(t[1])
            if value is None:return None
            seconds=value*{"小时":3600,"分钟":60,"秒钟":1,"秒":1}[t[2]]
        if 0<=seconds<=86400:return ("set",modes[m[2]],supplies(m[1]),seconds)
    return None

def setting_request(s):
    """All explicitly supported native settings, with typed numeric values."""
    for category,parse in (("audio",audio_request),("brightness",brightness_request),("power",power_request)):
        value=parse(s)
        if value:return (category,*value)
    return None


def audio_transition(request,read,write_volume,write_mute,guard,wait=time.sleep):
    old,muted=read();kind,value=request
    if kind=="read":return old,muted
    if kind not in ("set","delta","mute"):raise ValueError("未知音量操作")
    target=max(0,min(100,value if kind=="set" else old+value)) if kind!="mute" else old
    target_mute=bool(value) if kind=="mute" else muted
    if not guard():raise RuntimeError("真人接管，未改变音量")
    if target!=old:write_volume(target)
    if target_mute!=muted:write_mute(target_mute)
    for _ in range(2):
        if not guard() or read()!=(target,target_mute):raise RuntimeError("实际音量未核验，不重复修改")
        wait(.1)
    return target,target_mute

def audio_report(request,guard):
    """Read or adjust the default device, not the application's private volume."""
    import player_volume_local as av
    from contextlib import ExitStack
    ole=c.OleDLL("ole32")
    with ExitStack() as stack:
        ole.CoInitialize(None)
        stack.callback(ole.CoUninitialize)
        def acquire(fn,*args):
            obj=av.PTR()
            av.checked(fn(*args,c.byref(obj)))
            stack.callback(av.call(obj,2,c.c_ulong),obj)
            return obj
        enum=acquire(ole.CoCreateInstance,av.guid("bcde0395-e52f-467c-8e3d-c4579291692e"),None,1,av.guid("a95664d2-9614-4f35-a746-de8db63617e6"))
        device=acquire(av.call(enum,4,av.HRESULT,c.c_int,c.c_int,c.POINTER(av.PTR)),enum,0,1)
        endpoint=acquire(av.call(device,3,av.HRESULT,av.PTR,c.c_ulong,av.PTR,c.POINTER(av.PTR)),device,av.guid("5cdf2c82-841e-4546-9722-0cf74078229a"),23,None)
        def read():
            scalar=av.FLOAT();mute=w.BOOL()
            av.checked(av.call(endpoint,9,av.HRESULT,c.POINTER(av.FLOAT))(endpoint,c.byref(scalar)))
            av.checked(av.call(endpoint,15,av.HRESULT,c.POINTER(w.BOOL))(endpoint,c.byref(mute)))
            return round(scalar.value*100),bool(mute.value)
        vol,muted=audio_transition(request,read,
            lambda n:av.checked(av.call(endpoint,7,av.HRESULT,av.FLOAT,av.PTR)(endpoint,n/100,None)),
            lambda n:av.checked(av.call(endpoint,14,av.HRESULT,w.BOOL,av.PTR)(endpoint,n,None)),guard)
        return f"Windows 默认输出设备音量：{vol}%（"+("已静音" if muted else "未静音")+"）"

def _native(command,timeout=12):
    import subprocess
    try:
        result=subprocess.run(command,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            timeout=timeout,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    except subprocess.TimeoutExpired as exc:raise RuntimeError("Windows 设置接口超时，结果未核验") from exc
    if result.returncode:raise RuntimeError("Windows 设置接口返回错误 "+str(result.returncode))
    return result.stdout

def _brightness_call(action="read",identity=None,target=None):
    import json,base64
    # Constant PowerShell code; only bounded typed arguments are serialized.
    script=r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new()
$a=@(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness | Where-Object Active)
if($a.Count -ne 1){throw 'No unique active internal monitor'}
$b=$a[0]
"""
    if action=="write":
        if type(target) is not int or not 0<=target<=100 or not isinstance(identity,str):raise ValueError("Invalid brightness")
        encoded=base64.b64encode(identity.encode("utf-8")).decode("ascii")
        script+=f"""
$expected=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}'))
if($b.InstanceName -cne $expected){{throw 'Monitor changed'}}
$m=@(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | Where-Object {{$_.InstanceName -ceq $expected -and $_.Active}})
if($m.Count -ne 1){{throw 'Brightness control unavailable'}}
$r=Invoke-CimMethod -InputObject $m[0] -MethodName WmiSetBrightness -Arguments @{{Timeout=[uint32]1;Brightness=[byte]{target}}}
if($r.ReturnValue -ne 0){{throw 'Brightness write rejected'}}
"""
    script+="\n@{id=$b.InstanceName;value=[int]$b.CurrentBrightness;levels=@($b.Level | ForEach-Object {[int]$_})} | ConvertTo-Json -Compress"
    import os
    exe=os.path.join(os.environ.get("SystemRoot",r"C:\Windows"),"System32","WindowsPowerShell","v1.0","powershell.exe")
    return json.loads(_native([exe,"-NoLogo","-NoProfile","-NonInteractive","-Command",script]).decode("utf-8-sig"))

def brightness_transition(request,read,write,guard,wait=time.sleep):
    old=read();kind,value=request
    if kind=="read":return old["value"]
    if kind not in ("set","delta"):raise ValueError("Unknown brightness action")
    wanted=max(0,min(100,value if kind=="set" else old["value"]+value))
    levels=old.get("levels",[])
    if not levels or any(type(n) is not int or not 0<=n<=100 for n in levels):raise RuntimeError("亮度档位未确认")
    target=min(levels,key=lambda n:(abs(n-wanted),n))
    if not guard():raise RuntimeError("真人接管，未修改亮度")
    if target!=old["value"]:write(old["id"],target)
    good=0
    for _ in range(5):
        if not guard():raise RuntimeError("操作中断，亮度未核验")
        fresh=read()
        if fresh["id"]!=old["id"]:raise RuntimeError("显示器发生变化，未核验")
        good=good+1 if fresh["value"]==target else 0
        if good>=2:return target
        wait(.2)
    raise RuntimeError("亮度未达到实际核验值，不重复修改")

POWER_FIELDS={"display":("SUB_VIDEO","VIDEOIDLE"),"sleep":("SUB_SLEEP","STANDBYIDLE")}
def _powercfg(*args):
    import os
    exe=os.path.join(os.environ.get("SystemRoot",r"C:\Windows"),"System32","powercfg.exe")
    # Extract only ASCII GUIDs and hexadecimal values, independent of locale.
    return _native([exe,*args]).decode("ascii",errors="ignore")
def _active_scheme():
    found=re.findall(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}",_powercfg("/getactivescheme"))
    if len(found)!=1:raise RuntimeError("未确认当前电源方案")
    return found[0].lower()
def _power_read(scheme,field):
    if field not in POWER_FIELDS:return None
    data=_powercfg("/query",scheme,*POWER_FIELDS[field])
    numbers=re.findall(r"0x([a-fA-F0-9]{8})[ \t]*\r?$",data,re.M)
    if len(numbers)!=5:raise RuntimeError("无法核验电源设置交流/电池索引")
    return {"ac":int(numbers[-2],16),"dc":int(numbers[-1],16)}
def _power_write(scheme,field,supply,seconds):
    if field not in POWER_FIELDS or supply not in ("ac","dc") or type(seconds) is not int or not 0<=seconds<=86400:raise ValueError("Invalid power setting")
    _powercfg("/set"+supply+"valueindex",scheme,*POWER_FIELDS[field],str(seconds))
def power_transition(request,active,read,write,activate,guard,wait=time.sleep):
    kind,which,supplies,seconds=request
    fields=("display","sleep") if which=="both" else (which,)
    if kind not in ("read","set") or any(f not in POWER_FIELDS for f in fields):raise ValueError("Unknown power setting")
    scheme=active()
    def current():
        if active()!=scheme:raise RuntimeError("电源方案已变化，停止修改")
        return {field:read(scheme,field) for field in fields}
    old=current()
    if kind=="read":return old
    changed=False
    for field in fields:
        for supply in supplies:
            if not guard() or active()!=scheme:raise RuntimeError("真人接管或电源方案已变化，停止修改")
            if old[field][supply]!=seconds:
                write(scheme,field,supply,seconds);changed=True
    if changed:
        if not guard() or active()!=scheme:raise RuntimeError("电源设置可能部分应用，未核验")
        activate(scheme)
    for _ in range(2):
        if not guard():raise RuntimeError("电源设置未核验，未重复修改")
        actual=current()
        if any(actual[f][s]!=seconds for f in fields for s in supplies):raise RuntimeError("电源设置实际读回不匹配，不重复修改")
        wait(.1)
    return actual
def setting_report(request,guard):
    category,*args=request
    if category=="audio":return audio_report(tuple(args),guard)
    if category=="brightness":
        value=brightness_transition(tuple(args),lambda:_brightness_call(),lambda ident,n:_brightness_call("write",ident,n),guard)
        return f"Windows 内置屏幕实际亮度：{value}%"
    if category=="power":
        values=power_transition(tuple(args),_active_scheme,_power_read,_power_write,lambda scheme:_powercfg("/setactive",scheme),guard)
        def fmt(n):return "从不" if n==0 else (f"{n//60} 分钟" if n%60==0 else f"{n} 秒")
        return "；".join(("息屏" if f=="display" else "睡眠")+"：插电 "+fmt(v["ac"])+"，电池 "+fmt(v["dc"]) for f,v in values.items())
    raise ValueError("未知系统设置")
