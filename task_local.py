"""Conservative deterministic one-sentence task decomposition (no OS calls)."""
import re

APPS = {
    "记事本": ("notepad.exe", ("记事本", "notepad")),
    "notepad": ("notepad.exe", ("记事本", "notepad")),
    "计算器": ("calc.exe", ("计算器", "calculator")),
    "calculator": ("calc.exe", ("计算器", "calculator")),
    "文件资源管理器": ("explorer.exe", ("文件资源管理器", "file explorer", "explorer")),
}
# Split instructions only outside quoted text. Never treat quoted content as an instruction.
_TOKEN = re.compile(r'“[^”]*”|「[^」]*」|‘[^’]*’|"[^"]*"|\'[^\']*\'|(?:然后|接着|之后|并且|并(?=输入|点击|单击|打开)|再(?=输入|点击|单击|打开)|[；;])')
_CLICK = re.compile(r"(?:请\s*)?(?:点击|单击)\s*(?:按钮\s*)?(.+?)(?:\s*按钮)?[。！!]?")
_TYPE = re.compile(r'(?:请\s*)?(?:在当前(?:编辑框|输入框)\s*)?输入\s*(?:“([^”]{1,500})”|「([^」]{1,500})」|‘([^’]{1,500})’|"([^"]{1,500})"|\'([^\']{1,500})\')[。！!]?')
_OPEN = re.compile(r"(?:请\s*)?打开\s*(?:Windows\s*)?(.+?)[。！!]?", re.I)

def parse_steps(goal):
    parts, start = [], 0
    for m in _TOKEN.finditer(goal):
        if m.group()[0] in "“「‘\"'":
            continue
        parts.append(goal[start:m.start()].strip(" ，,。"))
        start = m.end()
    parts.append(goal[start:].strip(" ，,。"))
    if not all(parts) or len(parts) > 12:
        return None
    steps=[]
    for part in parts:
        m=_OPEN.fullmatch(part)
        if m and m.group(1).casefold() in APPS:
            app=m.group(1).casefold()
            steps.append({"kind":"open","app":app,"instruction":part})
            continue
        m=_TYPE.fullmatch(part)
        if m:
            steps.append({"kind":"type","text":next(x for x in m.groups() if x is not None),"instruction":part})
            continue
        m=_CLICK.fullmatch(part)
        if m and len(m.group(1)) <= 45 and not re.search(r"[，,；;]|然后|并且|并运行|并执行|并下载|不要|不许|后|输入|再次|再点",m.group(1)):
            steps.append({"kind":"click","instruction":part})
            continue
        return None
    return steps

def title_matches(app, title):
    return any(keyword in title.casefold() for keyword in APPS[app][1])

# Even a literally requested operation with an irreversible/external effect
# should stop at the confirmation preview rather than silently executing.
def needs_review(label):
    s=re.sub(r"\s+","",label).casefold()
    return any(word in s for word in ("删除","清空","格式化","卸载","发送","提交","支付","购买","付款","发布","转账","重启","关机","覆盖","永久","运行","安装","执行脚本","delete","erase","format","uninstall","send","submit","pay","purchase","publish","transfer","shutdown","restart","overwrite","permanent","run","install"))
