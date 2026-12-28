"""New local Python projects: fixed output manifest, one-task approval, no code execution."""
from dataclasses import dataclass
from pathlib import Path
import ast,json,re,time,uuid
import file_permissions as permissions
import task_local as tasks

@dataclass(frozen=True)
class ProjectPlan:
    goal:str
    topic:str
    root:str
    files:tuple
    open_editor:bool=False

def compile_project(goal,default_root=None):
    s=tasks.command_text(goal)
    if not re.search(r"Python|python",s):raise ValueError("请先指定工程语言与工具链（当前可生成全新的 Python 标准库工程；STM32 工程需要指定芯片、工具链及模板）。")
    # A request for a generic project with no purpose is not enough to generate
    # meaningful source. Require task content from the original instruction.
    path_match=re.search(r'(?:保存到|存到|放到|生成到|创建到|目录为|路径为)\s*(?:[“"]([^”"]+)[”"]|([A-Za-z]:[\\/][^<>|*?\r\n，,。；;]+))\s*$',s,re.I)
    raw=(path_match[1] or path_match[2]).strip() if path_match else None
    body=s[:path_match.start()].strip("，,；; ") if path_match else s
    body=re.sub(r"^(?:打开|启动)\s*(?:VS\s*Code|Visual\s*Studio\s*Code)\s*(?:，|,|然后|接着|并)\s*", "",body,flags=re.I)
    body=re.sub(r"^(?:创建|新建|生成|编写|制作|写)(?:一个|一份)?\s*","",body)
    topic=re.sub(r"(?i)python|简单的?|小型的?|标准库|项目|工程|脚手架|一个|一份","",body).strip(" ：:，,的")
    if len(topic)<2:raise ValueError("请说明这个 Python 项目要实现什么功能，例如“生成一个 Python 记账项目”。")
    if len(topic)>180:raise ValueError("请将项目的核心功能限制在 180 字以内。")
    if raw:
        p=Path(raw)
        if not p.is_absolute() or ".." in p.parts or p.suffix.casefold() in {".py",".txt",".md"}:raise ValueError("请指定全新工程目录的本机绝对路径，而不是单个文件。")
    else:
        p=Path(default_root or permissions.default_output_root())/("Python-project-"+time.strftime("%Y%m%d-%H%M%S")+"-"+uuid.uuid4().hex[:6])
    return ProjectPlan(goal,topic,str(p),tuple(str(p/n) for n in ("main.py","README.md")),bool(re.search(r"^(?:打开|启动)\s*(?:VS\s*Code|Visual\s*Studio\s*Code)",s,re.I)))

def intents(plan):
    _preflight(plan)
    return tuple(permissions.intent(x,"create",create_parent=True) for x in plan.files)

def _preflight(plan):
    if not isinstance(plan,ProjectPlan):raise ValueError("无效工程计划")
    root=Path(plan.root)
    if root.exists() or root.is_symlink():raise FileExistsError("项目目录已存在，拒绝覆盖。")
    if tuple(Path(p) for p in plan.files)!=(root/"main.py",root/"README.md"):raise ValueError("项目文件清单不匹配。")
    root_intent=permissions.intent(root)
    if Path(root_intent.resolved)!=root:raise ValueError("项目目录包含链接或重定向，请指定普通目录。")
    for file in plan.files:
        x=permissions.intent(file,create_parent=True)
        if Path(x.resolved)!=Path(file):raise ValueError("目标文件真实位置不匹配。")

def parse_content(raw):
    if not isinstance(raw,str) or len(raw)>32000:raise ValueError("项目内容缺失或超出长度限制")
    value=raw.strip()
    if value.startswith(chr(96)*3):value=re.sub(r"^"+chr(96)*3+r"(?:json)?\s*|\s*"+chr(96)*3+r"$","",value,flags=re.I)
    obj=json.loads(value)
    if not isinstance(obj,dict) or set(obj)!={"main.py","README.md"}:raise ValueError("只能生成已批准的 main.py 和 README.md")
    for name,content in obj.items():
        if not isinstance(content,str) or not content.strip() or len(content)>16000 or "\x00" in content:raise ValueError("项目文件内容无效："+name)
    ast.parse(obj["main.py"],filename="main.py") # syntax only; never import or run
    return obj

def run(plan,generate,progress=lambda _:None,cancelled=lambda:False):
    _preflight(plan)
    for path in plan.files:permissions.require(path,"create",create_parent=True)
    if cancelled():return {"verified":False,"created":[],"message":"已停止；没有创建项目。"}
    progress("正在本地生成两个已授权的项目文件（不会执行代码）")
    request=("生成一个独立、可读、仅使用 Python 标准库的小项目，目标："+plan.topic+
             "。只输出 JSON 对象，键严格为 main.py 和 README.md，值是对应文件的完整字符串。"
             "main.py 提供明确入口和用户要求的功能；README.md 描述用法及限制，不能声称代码已经运行。"
             "不要安装软件、联网、执行代码、访问真实个人文件或创建其他文件。")
    for attempt in range(2):
        raw=generate(request+("\n上次结果未通过 JSON 或语法校验，请修正格式。" if attempt else ""), "",False)
        if cancelled():return {"verified":False,"created":[],"message":"已停止；没有创建项目。"}
        try:content=parse_content(raw);break
        except (ValueError,TypeError,SyntaxError,KeyError):
            if attempt:raise ValueError("两次生成均未通过 JSON/语法校验，未创建项目。")
    _preflight(plan)
    for path in plan.files:permissions.require(path,"create",create_parent=True)
    if cancelled():return {"verified":False,"created":[],"message":"已停止；没有创建项目。"}
    root=Path(plan.root)
    created=[]
    try:
        # This directory and each file's parents were explicitly disclosed.
        root.mkdir(parents=True,exist_ok=False)
        for filename in plan.files:
            if cancelled():return {"verified":False,"created":created,"message":"已停止；仅保留下列已创建文件："+("\n".join(created) or "无")}
            approved=permissions.require(filename,"create",create_parent=True)
            path=Path(approved.resolved)
            data=content[path.name].encode("utf-8")
            progress("新建并回读 "+path.name)
            with path.open("xb") as handle:handle.write(data)
            created.append(str(path))
            if path.read_bytes()!=data:raise OSError("回读内容不一致："+path.name)
    except (OSError,ValueError,RuntimeError) as exc:
        return {"verified":False,"created":created,"message":"工程未完整创建："+str(exc)+"；已创建文件："+("\n".join(created) or "无")}
    return {"verified":True,"created":created,"message":"已新建并回读验证 Python 工程："+str(root)+"\nmain.py 通过 Python 静态语法校验，未运行代码。"}
