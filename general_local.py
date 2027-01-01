"""Conservative general task front door.

Specialized workflows remain the first choice. A novel imperative is never
silently answered as ordinary chat: normalize a known safe goal or ask for the
missing scope. No model creates an executable, path, or permission here.
"""
from dataclasses import dataclass
import ast
import operator
import re
import task_local as tasks

@dataclass(frozen=True)
class Goal:
    kind: str
    text: str
    app: str = ""
    subject: str = ""
    path: str = ""
    detail: str = ""

READ = re.compile(r"^(?:看(?:看|一下|下)?|查看|检查|读(?:取|一下)?|总结|概括|分析|提炼|识别|告诉我|找出|查询|统计)")
CURRENT = r"(?:当前|现在|这[个一]|此)(?:的)?(?:网页|页面|屏幕|窗口|界面|软件|浏览器|应用)"
READ_AFTER_APP = re.compile(r"^(?:看(?:看|下|一下)?|查看|检查|读(?:一下|取)?|告诉我|总结|概括|分析|查询|找出).{1,160}$")
WRITE_OR_EXTERNAL = re.compile(r"删除|清空|覆盖|改写|修改|移动|保存|创建|新建|生成|制作|编写|写入|下载|上传|安装|卸载|发送|提交|支付|购买|付款|转账|发布|重启|关机|执行命令|执行脚本|运行脚本|登录|验证码|密码")
QUESTION = re.compile(r"^(?:怎么|怎样|如何|为什么|什么|是否|解释|介绍|请问|你知道|你能告诉我|只回答|仅回答|不要|别|不许|禁止)")
META = re.compile(r"^(?:记住|我喜欢|我希望|我觉得|我认为|我想知道|告诉我关于)")
LEADING = re.compile(r"^(?:把|将)?(?:帮我)?(?:整理|分类|归类|统计|创建|生成|编写|制作|新建|写|修复|修好|完成|处理|调整|设置|控制|操作|打开|访问|启动|进入|运行|切换|点击|输入|移动|删除|安装|下载|保存|执行|检查|查找)")
ACTION_AFTER = re.compile(r"(?:并|然后|接着|再|，|,)(?:\s*)(?:帮我)?(?:打开|点击|输入|切换|修复|修好|调整|设置|执行|完成|查找|找到|选择|滚动|查看)")
APP_SPLIT = re.compile(r"^(?:打开|启动)\s*(.{1,80}?)(?:[，,]\s*(?:然后|接着|再)?|然后|接着|并且|并(?=看|查看|检查|输入|点击|完成|找|切换|设置|创建|生成|搜索|算)|再(?=看|查看|检查|输入|点击|完成|找|切换|设置|创建|生成|搜索|算))\s*(.+)$", re.S)
# With no separator, only split a known exact app alias, never a model's guessed app name.
ALIASES=sorted(set(tasks.APPS)|set(tasks.APP_ALIASES)|{"浏览器","默认浏览器","设置","WPS"},key=len,reverse=True)
PUBLIC_SEARCH=re.compile(r"^(?:(?:打开|启动)\s*(?:默认)?浏览器\s*(?:[，,]|然后|接着)\s*)?(?:联网|网上|在网上)?\s*(?:搜索|查找|查询|检索|搜一下)\s*(.{2,160}?)(?:[，,；;]\s*(?:然后|接着|再)?|然后|接着|并且|并|再)\s*(?:帮我)?(?:总结|整理|汇总|分析|列出|提炼)(?:一下|重点|要点|结果|资料|信息|内容|成报告|并汇报|给我汇报)*$",re.I)
FOLDER=re.compile(r"^(?:把|将)?\s*(?:我(?:的)?)?\s*(?:桌面|下载文件夹|下载目录|文档文件夹|文档目录|(?:[A-Za-z]:[\\/][^<>|*?\r\n，,。；;“”\"]{1,220}))")
SORT=re.compile(r"(?:按(?:照)?(?:文件)?(?:类型|后缀|格式)(?:整理|分类|归类)|(?:整理|分类|归类).{0,12}(?:按(?:照)?(?:文件)?(?:类型|后缀|格式))|(?:分类|归类)(?:一下)?$)")
PROJECT=re.compile(r"(?:创建|新建|生成|编写|制作|写(?:一个|一份))\s*(?:一个|一份|简单的?|小型的?)?\s*(?:[A-Za-z+#.0-9]+\s*)?.{0,90}?(?:项目|工程|脚手架)")
ARITH=re.compile(r"^(?:算(?:一下|一算)?|计算(?:一下)?)\s*([0-9\s.+\-*/()%×÷乘除加减]{1,100})\s*(?:等于多少|是多少|的结果|结果)?$")
FOLDER_NAMES={"桌面":"Desktop","下载文件夹":"Downloads","下载目录":"Downloads","文档文件夹":"Documents","文档目录":"Documents"}

# Code editing scopes are user-authored absolute paths, never model guesses.
_DEV_REQUEST=re.compile(r"^(完整编译并修复|完整构建并修复|编译链接并修复|编译并修复|检查并修复|完整编译|完整构建|编译链接|编译检查|静态检查|语法检查|验证语法|分析|审查|阅读|理解|检查|修改|修复|完善|重构|优化|编译|构建)(?:一下)?\s*(?:现有(?:的)?)?(?:代码项目|源代码|源码|源文件|代码|项目|工程)\s*")
_DEV_VERIFY_WORDS=re.compile(r"编译检查|静态检查|语法检查|验证语法|静态校验|并编译|编译并修复")
_DEV_BUILD_WORDS=re.compile(r"完整编译|完整构建|编译链接|并构建")
def development_request(s):
    prefix=r"^(?:测试函数|测试代码|测试项目)\s*"
    test=re.fullmatch(prefix+r'[“"]([^”"]+)[”"]\s*(?:[，,；;]\s*)?(?:用例[：:]?\s*)?(.+)',s)
    if test:
        raw,case_text=test[1].strip(),test[2].strip()
    else:
        bare=re.fullmatch(prefix+r'([A-Za-z]:[\\/][^<>|*?\r\n，,；;“”"]+)[，,；;]\s*(?:用例[：:]?\s*)?(.+)',s)
        if bare:
            test=bare;raw,case_text=bare[1].strip(),bare[2].strip()
    if test:
        if not re.fullmatch(r"[A-Za-z]:[\\/].{1,260}",raw) or ":" in raw[2:] or any(part in (".","..") for part in re.split(r"[\\/]",raw[2:])):
            return Goal("clarify",s,detail="请明确普通本机 Python 源文件绝对路径及具体用例。")
        # JSON/asssert test data is not scanned for command verbs or executed.
        return Goal("dev_test",s,path=raw,subject=case_text)
    if re.match(r"^(?:测试函数|测试代码|测试项目)",s):
        return Goal("clarify",s,detail='请给出单个 Python 源文件及独立用例，例如：测试函数 "E:/demo/app.py"，用例 [{"function":"add","args":[2,3],"expected":5}]。仅安全纯函数解释测试，不运行任意程序。')
    match=_DEV_REQUEST.match(s)
    if not match:return None
    verb=match[1];tail=s[match.end():].strip()
    quoted=re.match(r'^[“"]([^”"\r\n]+)[”"]\s*(?:[，,；;：:]\s*)?(.*)$',tail)
    if quoted:raw,detail=quoted[1],quoted[2].strip()
    else:
        bare=re.fullmatch(r'([A-Za-z]:[\\/][^<>|*?\r\n，,；;“”"]+?)(?:[，,；;]\s*(.+))?',tail)
        if bare:raw,detail=bare[1].strip(),(bare[2] or "").strip()
        else:
            return Goal("clarify",s,detail="请指定要读取/修改的现有项目或源文件的本机绝对路径。建议用引号包住路径，并用逗号分隔修改要求。")
    if (not re.fullmatch(r"[A-Za-z]:[\\/].{1,260}",raw) or ":" in raw[2:]
            or any(part in ("..",".") for part in re.split(r"[\\/]",raw[2:]))):
        return Goal("clarify",s,detail="请指定普通本机绝对路径，不能包含路径穿越、网络路径或设备路径。")
    if re.search(r"删除|覆盖整个项目|上传|发布|发送|下载|安装|执行命令|运行脚本|启动程序|运行程序|运行代码|部署|提交",detail):
        return Goal("clarify",s,detail="开发模式只读取明确源码、预览具体修改和静态编译检查；不会运行模型生成的程序、脚本或安装/上传文件。")
    if verb in ("完整编译","完整构建","编译链接","构建"):
        return Goal("dev_verify",s,path=raw,subject=detail,detail="build")
    if verb in ("编译检查","静态检查","语法检查","验证语法","编译"):
        return Goal("dev_verify",s,path=raw,subject=detail,detail="build" if verb=="编译" else "")
    if verb in ("分析","审查","阅读","理解","检查"):
        return Goal("dev_analyze",s,path=raw,subject=detail or "分析项目结构、主要功能及可验证的风险或问题")
    builds=bool(_DEV_BUILD_WORDS.search(verb) or _DEV_BUILD_WORDS.search(detail))
    checks=builds or verb in ("编译并修复","检查并修复") or bool(_DEV_VERIFY_WORDS.search(detail))
    if not detail and verb in ("编译并修复","检查并修复","完整编译并修复","完整构建并修复","编译链接并修复"):
        detail="只修复静态语法或编译错误，保持项目已有功能"
    if not detail:
        return Goal("clarify",s,detail="请补充明确的修改目标或可复现的错误；不会在没有范围的情况下重写整个工程。")
    return Goal("dev_edit",s,path=raw,subject=detail,detail="build" if builds else "verify" if checks else "")

def split_app(s):
    s=tasks.command_text(s)
    scoped=re.fullmatch(r"在[“\"]?([^，,。；;“”\"<>|]{1,50}?)[”\"]?(?:里面|中|里)\s*(?:帮我)?(.+)",s)
    if scoped and not re.fullmatch(CURRENT,scoped[1]):
        req=tasks.direct_request("打开"+scoped[1])
        if req and req["kind"] in ("open_builtin","open_installed") and not WRITE_OR_EXTERNAL.search(scoped[1]):
            return scoped[1],scoped[2]
    match=APP_SPLIT.fullmatch(s)
    if match:
        app=match[1].strip().removeprefix("我的").strip()
        tail=match[2].strip()
        req=tasks.direct_request("打开"+app)
        if req and req["kind"] in {"open_builtin","open_installed","open_browser"} and not WRITE_OR_EXTERNAL.search(app):
            return app,tail
    m=re.match(r"^(?:打开|启动)\s*(?:我的)?\s*",s)
    if m:
        raw=s[m.end():]
        compact=tasks.compact_app_action(raw)
        if compact:return compact
        for alias in ALIASES:
            if raw.casefold().startswith(alias.casefold()):
                remainder=raw[len(alias):].strip()
                if READ_AFTER_APP.fullmatch(remainder) or re.match(r"^(?:然后|接着|再)?(?:完成|点击|输入|查找|找到|切换|算一下|计算)",remainder):
                    return raw[:len(alias)],remainder
    return "",""

def current_read(s):
    if WRITE_OR_EXTERNAL.search(s):return False
    return bool(re.search(CURRENT,s) and READ.search(s) or re.match(r"^(?:把|将)"+CURRENT+r"(?:的)?(?:内容|文字|信息)?(?:总结|概括|分析|提炼|读一下)",s))

def is_ordinary(s):
    return not s or bool(QUESTION.search(s) or META.search(s)) or bool(re.search(r"(?:怎么操作|怎么打开|是什么意思|有什么作用|是什么原理)$",s))

def compile_goal(goal):
    """Return a typed fallback for the goal, or None to allow specialized routing.
    No OS calls, safe to run for route previews. Specialize before generic action."""
    s=tasks.command_text(goal)
    if is_ordinary(s):return None
    dev=development_request(s)
    if dev is not None:return dev
    # Quoted user text is not a separate instruction; specialized text workflows
    # own quoted literals and do not pass their content to this fallback.
    if current_read(s):return Goal("screen_read",s)
    match=PUBLIC_SEARCH.fullmatch(s)
    if match and not WRITE_OR_EXTERNAL.search(s):
        topic=match[1].strip(" ，,。")
        if 2<=len(topic)<=160:
            return Goal("research",s,app="浏览器" if s.startswith(("打开","启动")) else "",subject=topic)
    app,tail=split_app(s)
    command=(tail if app else s).strip()
    if command in ("暂停","暂停播放","暂停音乐","上一首","播放上一首","切换到上一首"):
        return Goal("media_control",s,app=app,detail="pause" if "暂停" in command else "previous")
    change=re.fullmatch(r"(?:把)?(?:播放器)?(?:声音|音量)(?:调)?(大|小|高|低)(?:一点|点|一些)?",command)
    percent=re.fullmatch(r"(?:把)?(?:播放器)?(?:声音|音量)(?:设为|设置为|调到|调至)(100|[1-9]?\d)[%％]?",command)
    if change or percent:
        detail=("delta:"+("10" if change[1] in ("大","高") else "-10")) if change else "volume:"+percent[1]
        return Goal("media_control",s,app=app,detail=detail)
    nav=re.fullmatch(r"(?:点击)?(?:播放|切换到|切换)?\s*(?:第([一二三四五六七八九1-9])(?:首|个)(?:音乐|歌曲|单曲)?|(下一首|下一个)(?:音乐|歌曲|单曲)?)",tail if app else s)
    if nav:
        digit=nav[1]
        ordinal=("一二三四五六七八九".index(digit)+1 if digit in "一二三四五六七八九" else int(digit)) if digit else "next"
        return Goal("catalogue_navigation",s,app=app,detail="catalogue:"+str(ordinal))
    # Keep the search literal separate from the follow-up media action.
    # Generalize by the explicit media noun, not a fixed song or app name;
    # video searches continue through the ordinary computer-use path.
    music_search=re.fullmatch(r"(?:搜索|查找|搜一下|搜)\s*[《“\"]?([^《》“”\"\\/|<>，,；;\r\n]{1,100}?)[》”\"]?\s*[,，]?\s*(?:并且|并|然后|接着|再)?\s*(?:点击)?播放\s*(?:单曲下的|单曲中的)?(?:第([一二三四五六七八九1-9])首(?:音乐|歌曲|单曲)?|第([一二三四五六七八九1-9])个(?:音乐|歌曲|单曲))",tail)
    if app and music_search:
        digit=music_search[2] or music_search[3]
        ordinal="一二三四五六七八九".index(digit)+1 if digit in "一二三四五六七八九" else int(digit)
        return Goal("player_track",s,app=app,subject=music_search[1].strip(),detail="catalogue:"+str(ordinal))
    song_search=re.fullmatch(r"(?:搜索|查找|搜一下|搜)\s*(?:歌曲|单曲|音乐)\s*[《“\"]?([^《》“”\"\\/|<>，,；;\r\n]{1,100}?)[》”\"]?",tail)
    if app and song_search:
        return Goal("catalogue_search",s,app=app,subject=song_search[1].strip(),detail="catalogue:1")
    audio_file=re.fullmatch(r'''播放\s*[“"]?([A-Za-z]:[\\/][^"“”<>|?*\r\n]+\.(?:mp3|flac|wav|m4a|ogg|wma|aac|ape))[”"]?''',tail,re.I)
    if app and audio_file:
        return Goal("local_playback",s,app=app,subject=audio_file[1],path=audio_file[1])
    playback=re.fullmatch(r"(?:播放|放一下|放一首)\s*(?:歌曲\s*)?[《“\"]?([^《》“”\"\\/|<>，；;\r\n]{1,100}?)[》”\"]?",tail)
    if app and playback and not re.search(r"然后|接着|并且|再播放",tail):
        title=playback[1].strip()
        if title.startswith("本地歌曲") and title[4:].strip():
            return Goal("local_playback",s,app=app,subject=title[4:].strip(" 《》"))
        return Goal("player_track",s,app=app,subject=title,detail="catalogue:1")
    if app and tail and not WRITE_OR_EXTERNAL.search(tail):
        if ARITH.fullmatch(tail) and tasks.normalize_app(app) in {"计算器","calculator"}:
            return Goal("calculate",s,app=app,subject=tail)
        if READ_AFTER_APP.fullmatch(tail) and not ACTION_AFTER.search(tail) and not re.search(r"完成.{0,3}(?:日常|任务)|日常.{0,15}完成|点击|输入|滚动|切换",tail):
            return Goal("app_read",s,app=app,subject=tail)
        # Explicitly named window and explicit visual action, not an invented target.
        if re.search(r"^(?:把|将)?(?:帮我)?(?:找到|查找|点击|输入|切换|选择|滚动|进入|打开|完成|调整|设置|修复|修好|操作|执行|勾选|取消勾选|选中|启用|禁用|关闭|展开|折叠|收起)",tail):
            return Goal("app_visual",s,app=app,subject=tail)
    # Report folder organization proposal before touching any user file.
    fm=FOLDER.match(s)
    if fm and SORT.search(s) and not re.search(r"删除|清空|覆盖|上传|发送|共享|执行",s):
        raw=fm[0]
        for name in FOLDER_NAMES:
            if name in raw:return Goal("organize",s,subject=FOLDER_NAMES[name])
        absolute=re.search(r"[A-Za-z]:[\\/].+",raw)
        if absolute:
            # When the path is unquoted, require explicit punctuation before
            # the action so directory names cannot be inferred from verbs.
            raw=absolute[0].strip()
            if re.search(r"按类型|整理|归类|分类",raw.rsplit("\\",1)[-1].rsplit("/",1)[-1]):return Goal("clarify",s,detail="请用引号或逗号明确分隔目录绝对路径和整理要求。")
            return Goal("organize",s,path=raw)
    if PROJECT.search(s) and re.match(r"^(?:打开|启动|创建|新建|生成|编写|制作|写)",s) and not re.search(r"删除|覆盖|安装|执行|运行|上传|发布|发送",s):
        return Goal("project",s,app=app)
    if ARITH.fullmatch(s):return Goal("calculate",s,subject=s)
    # Keep the explicit current-window scope, but give the navigation
    # executor only the literal requested operation (not the scope prefix).
    literal=re.fullmatch(r"在\s*"+CURRENT+r"(?:里面|内部|内|里|中|上)?\s*(?:帮我)?((?:点击|单击|选择|选中|切换到|查找|寻找|找到|定位|取消勾选|勾选|启用|开启|禁用|关闭|展开|折叠|收起).{1,80})",s)
    if literal and not WRITE_OR_EXTERNAL.search(s):
        return Goal("current_visual",s,subject=literal[1])
    if re.search(CURRENT,s) and (ACTION_AFTER.search(s) or re.search(r"^(?:请|帮我)?(?:在|把|将|修复|修好|找到|查找|处理|操作)",s)) and not WRITE_OR_EXTERNAL.search(s):
        return Goal("current_visual",s,subject=s)
    if re.search(r"^(?:看(?:看|一下|下)?|检查).{0,15}(?:屏幕|界面|窗口).{0,35}(?:修好|修复|处理)",s):
        return Goal("screen_diagnose",s,detail="先读取实际错误并说明可行修复；未经确认不修改未知文件或设置。")
    # Action-looking unsupported requests stay action requests. They get a
    # clear, actionable missing-scope response, not an invented success.
    if LEADING.match(s) or re.match(r"^(?:把|将).{1,120}(?:整理|分类|修复|生成|创建|修改|删除|转换|保存|移动|处理)",s):
        return Goal("unhandled",s)
    return None

_OPS={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv,ast.Mod:operator.mod}
def calculate(subject):
    match=ARITH.fullmatch(subject)
    if not match:raise ValueError("请输入明确的四则运算，例如：计算 25×36。")
    expr=match[1].translate(str.maketrans({"×":"*","÷":"/","乘":"*","除":"/","加":"+","减":"-"})).strip()
    if len(expr)>100 or "**" in expr or "//" in expr:raise ValueError("只支持有界四则运算，不执行代码。")
    root=ast.parse(expr,mode="eval")
    if sum(1 for _ in ast.walk(root))>40:raise ValueError("算式过长")
    def eval_node(node):
        if isinstance(node,ast.Constant) and type(node.value) in (int,float):
            value=node.value
        elif isinstance(node,ast.UnaryOp) and type(node.op) in (ast.UAdd,ast.USub):
            value=eval_node(node.operand)*(1 if isinstance(node.op,ast.UAdd) else -1)
        elif isinstance(node,ast.BinOp) and type(node.op) in _OPS:
            value=_OPS[type(node.op)](eval_node(node.left),eval_node(node.right))
        else:raise ValueError("不支持该算式")
        if not -1e100<value<1e100:raise ValueError("数值超出安全范围")
        return value
    return expr,eval_node(root.body)

def clarification(plan):
    if plan.kind=="clarify":return plan.detail
    if plan.kind=="project":return "请明确项目用途、语言和保存目录；生成代码前会展示本次新建的完整文件路径。"
    return "已识别为电脑任务，但目前没有能可靠执行完整要求的计划。请说明目标软件或文件的准确位置，以及希望达到的可核验结果；不会把没有执行的任务当作完成。"


def catalogue_followup(source,cursor,last_summary,now):
    """Only interpret an elliptical 'change one' in a recent verified list."""
    if tasks.command_text(source) not in ("换一个","换一首","再换一个","再换一首"):return None
    if not cursor or len(cursor)<5 or not 0<=now-cursor[4]<=300 or "已核验单曲列表" not in str(last_summary):return None
    return "打开"+cursor[0]+"，播放下一首"
