"""Conservative deterministic one-sentence task decomposition (no OS calls)."""
import re
from urllib.parse import urlsplit, quote_plus

APPS = {
    "记事本": ("notepad.exe", ("记事本", "notepad")),
    "notepad": ("notepad.exe", ("记事本", "notepad")),
    "计算器": ("calc.exe", ("计算器", "calculator")),
    "calculator": ("calc.exe", ("计算器", "calculator")),
    "文件资源管理器": ("explorer.exe", ("文件资源管理器", "file explorer", "explorer")),
}
# Known websites map to their official browser entry; no model guessing URLs.
WEBSITES={
    "deepseek":"https://chat.deepseek.com/",
    "deepseek官方网站":"https://www.deepseek.com/",
    "深度求索":"https://chat.deepseek.com/",
    "chatgpt":"https://chatgpt.com/",
    "github":"https://github.com/",
    "抖音":"https://www.douyin.com/",
    "douyin":"https://www.douyin.com/",
    "b站":"https://www.bilibili.com/",
    "bilibili":"https://www.bilibili.com/",
    "百度":"https://www.baidu.com/",
    "bing":"https://www.bing.com/",
}
APP_ALIASES={
    "酷狗":("酷狗音乐","kugoumusic","kugou","酷狗"),
    "酷狗音乐":("酷狗音乐","kugoumusic","kugou","酷狗"),
    "微信":("微信","wechat","weixin"),
    "vx":("微信","wechat","weixin"),
    "wps":("wps","wpsoffice","wps文字"),
    "word":("word","microsoftword"),
    "qq":("qq","腾讯qq"),
    "vscode":("visualstudiocode","vscode"),
    "visualstudiocode":("visualstudiocode","vscode"),
    "edge":("microsoftedge","edge"),
    "chrome":("googlechrome","chrome"),
    "谷歌浏览器":("googlechrome","chrome"),
    "火狐浏览器":("mozillafirefox","firefox"),
    "文件资源管理器":("文件资源管理器","fileexplorer"),
    "任务管理器":("任务管理器","taskmanager"),
    "画图":("画图","paint","microsoftpaint"),
    "截图工具":("截图工具","snippingtool"),
    "控制面板":("控制面板","controlpanel"),
    "照片":("照片","photos","microsoftphotos"),
    "时钟":("时钟","clock","windowsclock"),
    "资源管理器":("文件资源管理器","fileexplorer"),
    "崩铁":("崩铁","崩坏：星穹铁道","崩坏:星穹铁道","崩坏星穹铁道","honkaistarrail","starrail"),
}
_BLOCK_APP=re.compile(r"^(?:cmd|powershell|pwsh|命令提示符|终端|注册表编辑器|regedit|taskschd|services)(?:\.exe)?$",re.I)

COMPACT_APP_NAMES=sorted(set(APPS)|set(APP_ALIASES)|{names[0] for names in APP_ALIASES.values()}|
                         {"浏览器","默认浏览器","设置"},key=len,reverse=True)

def compact_app_action(target):
    for name in COMPACT_APP_NAMES:
        if not target.casefold().startswith(name.casefold()):continue
        tail=target[len(name):].lstrip()
        if re.match(r"^(?:播放(?!器)|放一下|放一首|搜索|搜一下|查找|切换到|输入|点击|计算)(?=\s*\S)",tail):
            return target[:len(name)],tail
    return None

def normalize_app(value):
    return re.sub(r"[\s_\-]+","",value).casefold()

def command_text(goal):
    value=goal.strip()
    # Common conversational prefixes are not part of the command target.
    for _ in range(2):
        value=re.sub(r"^(?:麻烦你|麻烦|请你|请|你能不能帮我|你可以帮我|你能帮我|你帮我|帮我|给我|我想让你|我想|能不能帮我|能不能|可以帮我|你能不能|你可以|可以|替我|去(?=打开|启动|进入|查看|看下|看看|检查|查询|操作|执行))\s*","",value,count=1)
    value=value.strip(" 。！!？?")
    m=re.fullmatch(r"把(.{1,80}?)打开(?:一下)?(?:吧)?",value)
    if m:value="打开"+m.group(1)
    value=re.sub(r"^(打开|启动|访问|进入|搜索|查看|读取)一下\s*",r"\1",value)
    return value

def safe_web_url(value):
    value=value.strip()
    if not value or any(ord(c)<32 or c.isspace() for c in value) or len(value)>1800:return None
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:",value) and not re.match(r"^https?://",value,re.I):
        if not re.match(r"^(?:localhost|[0-9.]+):[0-9]+(?:/|$)",value,re.I):return None
    if not re.match(r"^https?://",value,re.I):
        if not re.match(r"^(?:localhost(?::[0-9]+)?|(?:[A-Za-z0-9-]+\.)+[A-Za-z0-9-]+(?::[0-9]+)?)(?:[/#?]|$)",value,re.I):return None
        if re.search(r"\.(?:exe|msi|bat|cmd|ps1|vbs|js|dll|lnk|reg|scr)$",value,re.I):return None
        value="https://"+value
    if "\\" in value:return None
    try:
        p=urlsplit(value)
        if p.scheme.casefold() not in ("http","https") or not p.hostname or p.username or p.password:return None
        if p.port is not None and not 1<=p.port<=65535:return None
        if not re.fullmatch(r"[A-Za-z0-9.:-]+",p.hostname):return None
    except ValueError:return None
    return value

def read_only_question(value):
    return bool(re.search(r"^(?:不要|别|不许|禁止|只回答|仅回答|请解释|解释|介绍|你知道|你能告诉我|怎样|怎么|如何|为什么|什么|是否)|(?:只回答|不要打开|别打开|不要执行|不要操作|不执行|怎么操作|怎么打开|是什么意思|是什么原理|有什么作用|吗|么)$",value))

def website_url(target):
    key=re.sub(r"\s+","",str(target).casefold())
    base=re.sub(r"(?:网页版|网站|官网|网页)$","",key)
    return WEBSITES.get(key) or WEBSITES.get(base) or safe_web_url(str(target).strip())

def browser_website(goal):
    """Interpret explicit 'use NAME to open WEBSITE' without inventing names."""
    text=command_text(goal)
    m=re.fullmatch(r"(?:用|使用|在)\s*([^，,。；;\\/:<>|]{1,60}?)(?:中|里)?\s*(?:打开|访问|进入)\s*(.{1,1800})",text,re.I)
    if not m:return None
    app=m[1].strip();target=m[2].strip()
    if _BLOCK_APP.fullmatch(app) or re.search(r"然后|接着|并且|发送|删除|覆盖|保存",target):return None
    url=website_url(target)
    if url:return {"kind":"open_url","url":url,"label":target,"browser":app}
    if any(x in target for x in ("网站","网页版","网页","网址","官网")):
        return {"kind":"unknown_web","label":target,"browser":app}
    return None

def direct_request(goal):
    """Resolve single, explicit system requests without involving the LLM."""
    value=command_text(goal)
    if read_only_question(value):return None
    # Avoid treating explanatory questions as requests to operate.
    if re.match(r"^(?:怎样|怎么|如何|为什么|什么|是否|你知道|你能告诉我)",value) or re.search(r"(?:怎么操作|怎么打开|是什么意思|是什么原理|有什么作用)$",value):return None
    browser_web=browser_website(value)
    if browser_web:return browser_web
    # Search is a user-requested browser visit, not a remote model call.
    m=re.fullmatch(r"(?:(?:用|在|打开)?(百度|bing|必应)\s*)?(?:搜索|搜一下|搜)\s*(.{1,300})",value,re.I)
    if m and not re.search(r"[；;]|然后|接着|并输入",m.group(2)):
        engine=(m.group(1) or "bing").casefold()
        base="https://www.baidu.com/s?wd=" if engine=="百度" else "https://www.bing.com/search?q="
        return {"kind":"open_url","url":base+quote_plus(m.group(2)),"label":"搜索 "+m.group(2)}
    m=re.fullmatch(r"(?:打开|访问|进入|启动|运行)\s*(.{1,1800})",value,re.I)
    if not m:return None
    verb=value[:2]
    target=m.group(1).strip()
    if target.startswith("我的") and 2<len(target)<=82 and not re.search(r"[\\/:]",target):target=target[2:].strip()
    if re.search(r"[；;，,]|然后|接着|之后|并(?:输入|点击|搜索|打开|运行)|再(?:输入|点击|打开)",target):return None
    if verb=="运行":return None
    if re.fullmatch(r"[A-Za-z]:[\\/].*",target):
        return {"kind":"open_path","path":target,"label":target}
    if re.fullmatch(r"[A-Za-z]盘",target,re.I):
        path=target[0].upper()+":/"
        return {"kind":"open_folder","path":path,"label":target}
    if target.startswith(("文件夹","目录")):
        path=re.sub(r"^(?:文件夹|目录)\s*","",target).strip(' "“”')
        if re.fullmatch(r"[A-Za-z]:[\\/].+",path):return {"kind":"open_folder","path":path,"label":path}
        return None
    if compact_app_action(target):return None
    app=target.casefold()
    if app in APPS:return {"kind":"open_builtin","app":app,"label":target}
    folders={"桌面":"Desktop","下载文件夹":"Downloads","下载目录":"Downloads","文档文件夹":"Documents","文档目录":"Documents",
             "图片文件夹":"Pictures","图片目录":"Pictures","音乐文件夹":"Music","音乐目录":"Music","视频文件夹":"Videos","视频目录":"Videos"}
    if app in folders:return {"kind":"open_known_folder","folder":folders[app],"label":target}
    key=re.sub(r"\s+","",app)
    url=website_url(target)
    if url:return {"kind":"open_url","url":url,"label":target}
    if key in ("浏览器","默认浏览器","browser","defaultbrowser"):return {"kind":"open_browser","label":target}
    if _BLOCK_APP.fullmatch(target) or re.search(r"[\\/:<>|&^{}]|\.(?:exe|bat|cmd|ps1|msi|vbs|js|dll|lnk|reg|scr)$",target,re.I):return None
    if any(x in target for x in ("网站","网页版","网页","网址","官网")):
        return {"kind":"unknown_web","label":target}
    if len(target)<=80 and verb in ("打开","启动","进入"):
        return {"kind":"open_installed","name":target,"label":target}
    return None

def safe_window_request(goal):
    value=command_text(goal)
    return {"最小化当前窗口":"minimize","最大化当前窗口":"maximize","还原当前窗口":"restore",
            "把当前窗口最小化":"minimize","把当前窗口最大化":"maximize","恢复当前窗口":"restore",
            "将当前窗口最小化":"minimize","将当前窗口最大化":"maximize","把当前窗口还原":"restore"}.get(value)

def route_intent(goal):
    value=command_text(goal)
    if not value or read_only_question(value):return "chat"
    if safe_window_request(goal):return "action"
    if re.match(r"^(?:怎样|怎么|如何|为什么|什么|是否|你知道|你能告诉我|解释|介绍|请问)",value) or re.search(r"(?:怎么操作|怎么打开|是什么意思|是什么原理|有什么作用)$",value):return "chat"
    if re.search(r"^(?:看(?:看|一下)?|识别|分析|描述|读一下|告诉我).{0,15}(?:屏幕|当前界面|当前窗口|电脑界面)|^(?:当前|现在|这个|电脑)?(?:屏幕|界面|窗口).{0,80}(?:是什么|显示|什么|哪里|多少|状态|错误)",value):return "screen"
    if direct_request(goal) is not None:return "action"
    if re.match(r"^(?:打开|访问|进入|启动|关闭|切换|点击|单击|双击|右键|拖动|拖拽|移动鼠标|模拟|输入|在当前|滚动|按下|按住|保存|复制|粘贴|搜索|移动|最小化|最大化|删除|运行|执行|发送|安装|下载|创建|新建|选择|列出|读取|显示|查看)",value):
        return "action"
    return "chat"

def choose_installed(name, apps):
    wanted=set(APP_ALIASES.get(normalize_app(name),()))
    wanted.add(normalize_app(name))
    wanted={normalize_app(x) for x in wanted}
    matches=[x for x in apps if isinstance(x,dict) and normalize_app(str(x.get("Name",""))) in wanted and x.get("AppID")]
    if not matches and len(normalize_app(name))>=2:
        # Accept common product-name suffixes only on an observed installed
        # entry. The same unique-ID rule below applies to these matches.
        variants={normalize_app(name)+suffix for suffix in ("音乐","浏览器","播放器","客户端","桌面版")}
        matches=[x for x in apps if isinstance(x,dict) and x.get("AppID") and normalize_app(str(x.get("Name",""))) in variants]
    ids={str(x["AppID"]) for x in matches}
    return matches[0] if len(ids)==1 else None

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
