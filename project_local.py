"""New bounded local projects with trusted manifests and explicit file grants.

The local model supplies source content, not paths, scripts or build commands.
Fixed templates provide entry points, Qt wrappers and CMake files.
All source is generated and validated in memory before any output is created.
"""
from dataclasses import dataclass
from pathlib import Path
import ast,json,re,time,uuid,os,stat
import file_permissions as permissions
import task_local as tasks

LANGUAGE_NAMES={"python":"Python","c":"C","cpp":"C++","qt_cpp":"Qt/C++"}
MANIFEST={
    ("python","legacy"):("main.py","README.md"),
    ("python","modular"):("main.py","app.py","test_app.py","README.md"),
    ("c","modular"):("main.c","app.c","app.h","CMakeLists.txt","README.md"),
    ("cpp","modular"):("main.cpp","app.cpp","app.h","CMakeLists.txt","README.md"),
    ("qt_cpp","modular"):("main.cpp","mainwindow.cpp","mainwindow.h","CMakeLists.txt","README.md"),
}
BATCHES={
    ("python","legacy"):(("main.py","README.md"),),
    ("python","modular"):(("app.py",),("test_app.py",)),
    ("c","modular"):(("app.c",),),
    ("cpp","modular"):(("app.cpp",),),
    ("qt_cpp","modular"):(("constructor_body",),),
}
PY=re.compile(r"(?<![A-Za-z0-9])Python(?:\s*3(?:\.\d+)?)?(?![A-Za-z0-9])",re.I)
QT=re.compile(r"(?<![A-Za-z0-9])Qt(?:\s*[56](?:\.\d+)*)?(?![A-Za-z0-9])",re.I)
CPP=re.compile(r"(?<![A-Za-z0-9])(?:C\+\+|CPP)(?![A-Za-z0-9+#])",re.I)
C=re.compile(r"(?<![A-Za-z0-9])C(?:语言)?(?![A-Za-z0-9+#])",re.I)
UNSUPPORTED=re.compile(r"STM32|ESP32|ESP8266|Arduino|MCU|Keil|CubeMX|PyQt|PySide|C#|JavaScript|TypeScript|Java(?!Script)|Rust|Go语言",re.I)
MODULAR=re.compile(r"多文件|模块化|分文件|分模块|单元测试|带测试|包含测试|测试文件")
SINGLE=re.compile(r"单文件|只要一个代码文件|仅单文件")
EDITOR_START=re.compile(r"^(?:打开|启动)\s*(?:VS\s*Code|Visual\s*Studio\s*Code)\s*(?:，|,|然后|接着|并)\s*|^(?:在|用)\s*(?:VS\s*Code|Visual\s*Studio\s*Code)\s*(?:中|里|内)?\s*",re.I)
EDITOR_END=re.compile(r"(?:，|,|；|;)?\s*(?:然后|接着|最后|并|再)\s*(?:在|用)?\s*(?:VS\s*Code|Visual\s*Studio\s*Code)\s*(?:中|里)?\s*打开(?:该|此|生成的|新建的)?(?:工程|项目|目录|文件夹)?\s*$",re.I)
EDITOR_END2=re.compile(r"(?:，|,|；|;)?\s*(?:然后|接着|最后|并|再)\s*打开\s*(?:VS\s*Code|Visual\s*Studio\s*Code)(?:\s*(?:查看|打开)(?:该|此)?(?:工程|项目))?\s*$",re.I)
PATH_SUFFIX=re.compile(r'(?:保存到|存到|放到|生成到|创建到|目录为|路径为)\s*(?:[“"]([^”"]+)[”"]|([A-Za-z]:[\\/][^<>|*?\r\n，,。；;]+))\s*$',re.I)
PATH_HINT=re.compile(r"保存到|存到|放到|生成到|创建到|目录为|路径为")
BUILD_SUFFIX=re.compile(r"(?:[，,；;]\s*)?(?:并且|并|然后|接着|再)?\s*(?:完整(?:构建|编译)(?:检查|校验|验证)?|构建(?:检查|校验|验证)|编译(?:并)?链接(?:检查|校验|验证)?)\s*$")
VERIFY_SUFFIX=re.compile(r"(?:[，,；;]\s*)?(?:并且|并|然后|接着|再)?\s*(?:仅?静态编译(?:检查|校验|验证)|编译(?:检查|校验|验证)|语法(?:检查|校验))\s*$")
EXEC_TAIL=re.compile(r"(?:[，,；;]\s*|然后|接着|最后|并且|并|再)\s*(?:自动(?:运行|编译|安装)|运行|执行|编译|构建|下载安装|安装|下载|联网|发送|上传|提交|发布|删除|覆盖|修改|改写|启动代码|运行测试|执行测试)",re.I)
RESERVED=re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)",re.I)
FILE_SUFFIX={".py",".txt",".md",".c",".cpp",".cc",".cxx",".h",".hpp",".pro",".cmake",".exe",".bat",".cmd",".ps1",".zip"}
MAX_GENERATED=8000

@dataclass(frozen=True)
class ProjectPlan:
    goal:str
    topic:str
    root:str
    files:tuple
    open_editor:bool=False
    language:str="python"
    variant:str="legacy"
    directories:tuple=()
    base_dir:str|None=None
    verify_compiler:bool=False
    build_compiler:bool=False

def _details(goal):
    if not isinstance(goal,str) or len(goal)>1000:raise ValueError("工程任务内容无效或过长。")
    s=tasks.command_text(goal)
    if tasks.read_only_question(s) or not s:raise ValueError("需要明确的新建工程指令。")
    start=EDITOR_START.match(s);open_editor=bool(start)
    if start:s=s[start.end():]
    end=EDITOR_END.search(s) or EDITOR_END2.search(s)
    if end:open_editor=True;s=s[:end.start()].strip(" ，,；;")
    # Separate the user-approved output scope from model content.
    path_match=PATH_SUFFIX.search(s)
    raw=(path_match[1] or path_match[2]).strip() if path_match else None
    body=s[:path_match.start()].strip("，,；; ") if path_match else s
    if not raw and PATH_HINT.search(body):raise ValueError("请给出明确、全新的本机绝对工程目录。")
    build=BUILD_SUFFIX.search(body)
    compiler=VERIFY_SUFFIX.search(body) if not build else None
    build_compiler=bool(build)
    verify_compiler=bool(build or compiler)
    if build or compiler:body=body[:(build or compiler).start()].strip(" ，,；;")
    if EXEC_TAIL.search(body):raise ValueError("本任务只新建并静态检查源码，不自动编译、运行、安装、发布或修改已有文件；请单独确认其它任务。")
    if UNSUPPORTED.search(body):raise ValueError("当前为 Python/C/C++/Qt Widgets 新工程模板；指定芯片、SDK 或其它工具链时，需提供相应模板后再生成。")
    tokens={name for name,pattern in (("python",PY),("qt_cpp",QT),("cpp",CPP),("c",C)) if pattern.search(body)}
    if "qt_cpp" in tokens and tokens-{"qt_cpp","cpp"}:raise ValueError("Qt/C++ 模板不能混用另一种语言，请明确一个工程类型。")
    if tokens=={"qt_cpp","cpp"}:tokens={"qt_cpp"}
    if len(tokens)!=1:raise ValueError("请明确一种工程语言：Python、C、C++、Qt/C++。")
    language=next(iter(tokens))
    if language!="python" and SINGLE.search(body):raise ValueError("C/C++ 与 Qt/C++ 使用固定模块化清单；若只需单个源文件，请明确为源码任务。")
    if MODULAR.search(body) and SINGLE.search(body):raise ValueError("单文件与模块化要求冲突。")
    variant="modular" if language!="python" or MODULAR.search(body) else "legacy"
    if language=="qt_cpp" and re.search(r"QML|Qt\s*Quick|Qt\s*WebEngine|Qt\s*SerialPort",body,re.I):
        raise ValueError("当前 Qt/C++ 模板为 Qt5/Qt6 Widgets；无法自动添加其它 Qt 模块或工具链。")
    topic=re.sub(r"^(?:创建|新建|生成|编写|制作|写)(?:一个|一份)?\s*","",body)
    for pat in (CPP,QT,PY,C,MODULAR,SINGLE):topic=pat.sub("",topic)
    topic=re.sub(r"简单的?|小型的?|标准库|项目|工程|脚手架|一个|一份|基于|使用|(?:的)?示例","",topic).strip(" ：:，,的、/\\-+")
    if len(topic)<2:raise ValueError("请说明项目要实现什么功能，例如“生成一个 C++ 学生信息管理项目”。")
    if len(topic)>180 or any(ord(ch)<32 for ch in topic):raise ValueError("请将项目核心功能限制在 180 字以内。")
    # Remaining paths in topic would be unseen scope; do not pass to model.
    if re.search(r"[A-Za-z]:[\\/]|https?://|\\\\",topic):raise ValueError("请把保存目录单独写在“保存到”后；不要在工程功能中嵌入本机路径或网址。")
    return language,variant,topic,raw,open_editor,verify_compiler,build_compiler

def _valid_directory(raw):
    p=Path(raw)
    if not p.is_absolute() or any(x in ("..",".") for x in p.parts) or p.suffix.casefold() in FILE_SUFFIX:
        raise ValueError("请指定全新工程目录的本机绝对路径，而不是文件。")
    if len(str(p))>220:raise ValueError("工程目录路径过长。")
    if p.drive.startswith(("\\","//")):raise ValueError("不支持网络目录或设备路径。")
    for part in p.parts[1:]:
        if part!=part.rstrip(" .") or RESERVED.search(part) or re.search(r'[<>|*?:"\x00-\x1f]',part):
            raise ValueError("目录名含有 Windows 不安全字符或保留名。")
    canonical=permissions.intent(p).resolved
    if Path(canonical)!=p:raise ValueError("工程目录包含链接或重定向，请指定普通目录。")
    return p

def _missing_directories(root):
    if root.exists() or root.is_symlink():raise FileExistsError("项目目录已存在，拒绝覆盖。")
    missing=[];p=root
    while not p.exists():
        if p.is_symlink() or p==p.parent:raise ValueError("无法核验目标目录上级位置。")
        missing.append(p);p=p.parent
        if len(missing)>6:raise ValueError("新建目录超过六级，请先准备上级目录。")
    if not p.is_dir() or p.is_symlink():raise ValueError("项目上级位置不是普通目录。")
    return tuple(str(x) for x in reversed(missing))

def compile_project(goal,default_root=None):
    language,variant,topic,raw,open_editor,verify_compiler,build_compiler=_details(goal)
    base=None
    if raw:root=_valid_directory(raw)
    else:
        base=_valid_directory(default_root or permissions.default_output_root())
        prefix={"python":"Python","c":"C","cpp":"Cpp","qt_cpp":"QtCpp"}[language]
        root=_valid_directory(base/(prefix+"-project-"+time.strftime("%Y%m%d-%H%M%S")+"-"+uuid.uuid4().hex[:6]))
    files=tuple(str(root/name) for name in MANIFEST[(language,variant)])
    return ProjectPlan(goal,topic,str(root),files,open_editor,language,variant,_missing_directories(root),str(base) if base else None,verify_compiler,build_compiler)

def _preflight(plan):
    if not isinstance(plan,ProjectPlan):raise ValueError("无效工程计划")
    language,variant,topic,raw,open_editor,verify_compiler,build_compiler=_details(plan.goal)
    if (language,variant,topic,open_editor,verify_compiler,build_compiler)!=(plan.language,plan.variant,plan.topic,plan.open_editor,plan.verify_compiler,plan.build_compiler):
        raise ValueError("工程计划与原始指令不一致。")
    root=_valid_directory(plan.root)
    if raw:
        if root!=_valid_directory(raw) or plan.base_dir is not None:raise ValueError("工程目录与原始指令不一致。")
    else:
        if not plan.base_dir or root.parent!=_valid_directory(plan.base_dir):
            raise ValueError("默认输出目录与原计划不一致。")
        prefix={"python":"Python","c":"C","cpp":"Cpp","qt_cpp":"QtCpp"}[language]
        if not re.fullmatch(re.escape(prefix)+r"-project-\d{8}-\d{6}-[a-f0-9]{6}",root.name):
            raise ValueError("默认新工程目录不符合固定命名规则。")
    if tuple(Path(x) for x in plan.files)!=tuple(root/name for name in MANIFEST[(language,variant)]):
        raise ValueError("项目文件清单不匹配。")
    if _missing_directories(root)!=plan.directories:raise ValueError("计划新建的目录状态发生变化，请重新生成并确认清单。")
    for directory in plan.directories:
        if Path(permissions.intent(directory,"create").resolved)!=Path(directory):
            raise ValueError("目录真实位置不匹配。")
    for filename in plan.files:
        if Path(permissions.intent(filename,"create").resolved)!=Path(filename):
            raise ValueError("目标文件真实位置不匹配。")

def intents(plan):
    _preflight(plan)
    # Every directory and file gets its own exact intent. No recursive parent
    # grant and no model-derived path can implicitly authorize other entries.
    return tuple(permissions.intent(path,"create") for path in (*plan.directories,*plan.files))

def describe(plan):
    _preflight(plan)
    return (
        "新建 "+LANGUAGE_NAMES[plan.language]+(" 模块化工程" if plan.variant=="modular" else " 工程")+
        "（只创建下列目录/文件，先在内存生成及静态检查，不运行、不下载安装）：\n"
        +"需要新建的完整目录（由上到下）：\n"+"\n".join(plan.directories)
        +"\n\n需要新建的完整文件：\n"+"\n".join(plan.files)
        +"\n\n已有文件与目录不覆盖。"+("\n本次还明确请求静态编译校验：只允许在 ZDesk 自有隔离临时目录中调用已安装的可信编译器进行仅语法检查，不运行构建脚本、不运行程序、不下载安装或联网。" if plan.verify_compiler and not plan.build_compiler else "")
        +("\n本次还明确请求完整构建检查：只在 ZDesk 自有隔离临时目录调用已安装的可信编译器编译、链接固定清单，临时 PE 产物哈希核验后清理；不运行程序、构建脚本，不导出可执行文件、不下载安装或联网。" if plan.build_compiler else "")
    )

def model_files(plan):
    return tuple(name for batch in BATCHES[(plan.language,plan.variant)] for name in batch)

def generation_batches(plan):
    return BATCHES[(plan.language,plan.variant)]

def generation_schema(plan,batch=None):
    keys=tuple(batch) if batch is not None else model_files(plan)
    if keys not in generation_batches(plan) and keys!=model_files(plan):raise ValueError("非固定生成批次")
    return {"type":"object","properties":{key:{"type":"string","minLength":1,"maxLength":3000 if key=="constructor_body" else MAX_GENERATED} for key in keys},"required":list(keys),"additionalProperties":False}

def _batch_content(raw,keys,limit=MAX_GENERATED):
    if not isinstance(raw,str) or len(raw)>33000:raise ValueError("工程模型内容缺失或超出长度限制")
    value=raw.strip()
    fence=chr(96)*3
    if value.startswith(fence):value=re.sub("^"+fence+r"(?:json)?\s*|\s*"+fence+"$","",value,flags=re.I)
    obj=json.loads(value)
    if not isinstance(obj,dict) or set(obj)!=set(keys):raise ValueError("只允许本批固定文件："+", ".join(keys))
    for name,content in obj.items():
        if not isinstance(content,str) or not content.strip() or len(content)>limit or "\x00" in content:
            raise ValueError("项目文件内容无效："+name)
    return obj

def parse_content(raw):
    """Legacy Python two-file parser retained for existing callers/tests."""
    obj=_batch_content(raw,("main.py","README.md"),limit=16000)
    ast.parse(obj["main.py"],filename="main.py")
    return obj

PY_DANGER_IMPORT={"subprocess","socket","urllib","requests","http","ftplib","telnetlib","paramiko","ctypes","winreg","importlib","pip","ensurepip","marshal","pickle"}
PY_DANGER_CALL={"eval","exec","compile","__import__"}
def _python_tree(name,content):
    tree=ast.parse(content,filename=name)
    for node in ast.walk(tree):
        names=[x.name.split(".")[0] for x in node.names] if isinstance(node,ast.Import) else [(node.module or "").split(".")[0]] if isinstance(node,ast.ImportFrom) else []
        if any(x in PY_DANGER_IMPORT for x in names):raise ValueError(name+" 包含不支持的网络/动态执行或系统控制模块")
        if isinstance(node,ast.Constant) and isinstance(node.value,str) and re.search(r"(?:[A-Za-z]:[\\/]|^\\\\)",node.value):
            raise ValueError(name+" 不允许硬编码本机绝对路径")
        if isinstance(node,ast.Call):
            if isinstance(node.func,ast.Name) and node.func.id in PY_DANGER_CALL:raise ValueError(name+" 包含动态代码执行")
            if isinstance(node.func,ast.Attribute) and node.func.attr in ("system","popen","startfile","spawnl","spawnv","execv","execve","execvp","fork","kill","rmdir","unlink","rmtree"):
                raise ValueError(name+" 包含未经授权的系统操作")
    return tree

QT_HEADER = "#pragma once\n#include <QMainWindow>\nclass MainWindow final : public QMainWindow {\npublic:\n    explicit MainWindow(QWidget *parent = nullptr);\n};\n"
QT_WIDGETS = (
    "QWidget","QVBoxLayout","QHBoxLayout","QGridLayout","QFormLayout",
    "QLabel","QPushButton","QLineEdit","QTextEdit","QPlainTextEdit",
    "QSpinBox","QDoubleSpinBox","QComboBox","QCheckBox","QRadioButton",
    "QSlider","QProgressBar","QListWidget","QTableWidget","QTableWidgetItem",
    "QGroupBox","QTabWidget","QTimer","QTime","QDate","QDateTime",
    "QString","QStringList","QMessageBox","QFont","Qt"
)
QT_STD = ("memory","algorithm","cmath","vector")
QT_PREFIX = '#include "mainwindow.h"\n'+"".join("#include <"+h+">\n" for h in (*QT_WIDGETS,*QT_STD)) + "\nMainWindow::MainWindow(QWidget *parent) : QMainWindow(parent) {\n    auto *central = new QWidget(this);\n    auto *layout = new QGridLayout(central);\n    setCentralWidget(central);\n"
QT_SUFFIX="\n}\n"
QT_FORBIDDEN=re.compile(r"\b(?:main|class|struct|namespace|Q_OBJECT|Q_GADGET|Q_NAMESPACE|Q_PROPERTY|Q_INVOKABLE|Q_CLASSINFO|Q_ENUMS?|Q_FLAGS?|Q_REVISION|Q_INTERFACES|Q_PLUGIN_METADATA|Q_SIGNAL|Q_SLOT|Q_SIGNALS|Q_SLOTS|QMetaObject|QMetaMethod|SIGNAL|SLOT|signals|slots|emit|Q_EMIT|qobject_cast|metaObject|staticMetaObject|tr|QApplication|QCoreApplication|QGuiApplication|QDesktopServices|QProcess|QFile\w*|QDir\w*|QSettings|QNetwork\w*|QSql\w*|QSerial\w*|QWeb\w*|QThread|QEventLoop|system|popen|_popen|WinExec|ShellExecute\w*|CreateProcess\w*|execv\w*|fork|fopen|freopen|ifstream|ofstream|fstream|filesystem|LoadLibrary\w*|GetProcAddress|terminate|exit|abort|asm|__asm__|reinterpret_cast|delete|goto|setCentralWidget)\b")
QT_TOKEN=re.compile(r"""//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'""",re.S)
def _qt_source(body):
    """Model only supplies constructor statements, never a file or wrapper."""
    if not isinstance(body,str) or not body.strip() or len(body)>3000:
        raise ValueError("Qt constructor_body must contain 1-3000 characters of local widget statements")
    if re.search(r'\bR"|\x00|[A-Za-z]:[\\/]|https?://',body,re.I):
        raise ValueError("Qt body cannot use raw strings, local absolute paths or external URLs")
    code=QT_TOKEN.sub(" ",body)
    if re.search(r"""["'\\#]|/\*|\*/|//|\?\?|<%|%>|<:|:>|%:|\b__\w+""",code):
        raise ValueError("Qt body may not contain preprocessing, encoded delimiters or malformed strings")
    illegal=QT_FORBIDDEN.search(code)
    if illegal:raise ValueError("Qt body uses unsupported construct: "+illegal.group())
    stack=[]
    pairs={")":"(","]":"[","}":"{"}
    for ch in code:
        if ch in "([{":stack.append(ch)
        elif ch in ")]}":
            if not stack or stack.pop()!=pairs[ch]:
                raise ValueError("Qt body must stay within its constructor; unbalanced delimiters")
    if stack:raise ValueError("Qt body has unclosed delimiters")
    if re.search(r'\[[^\]\n]*&[^\]\n]*\]\s*(?:\(|\{|mutable)',code):
        raise ValueError("Qt callbacks must capture widgets/state by value, never local references")
    if not re.search(r'\blayout\s*->\s*add(?:Widget|Layout)\s*\(',code):
        raise ValueError("Qt body must add visible widgets or a child layout to provided layout")
    if re.search(r'\b(?:auto|QWidget|QVBoxLayout|QHBoxLayout|QGridLayout|QFormLayout)\s*\*?\s*\b(?:central|layout)\s*[=;(]',code):
        raise ValueError("Qt body must reuse central/layout variables, not redeclare them")
    return QT_PREFIX+body.strip()+QT_SUFFIX

def _qt_body(source):
    return source[len(QT_PREFIX):-len(QT_SUFFIX)] if isinstance(source,str) and source.startswith(QT_PREFIX) and source.endswith(QT_SUFFIX) else ""

def _repair_qt_captures(source,diagnostics):
    """Repair a proven GCC missing by-value capture for a parent-owned widget.

    No arbitrary compiler-error rewriting, reference captures, guessed
    variables or extra source paths. Rebuild is mandatory after correction.
    """
    body=_qt_body(source)
    if not body:return None
    error="\n".join(str(line) for line in diagnostics)
    names=set(re.findall(r"error: ['‘]([A-Za-z_]\w*)['’] is not captured",error))
    if not 1<=len(names)<=4:return None
    masked=QT_TOKEN.sub(lambda m:" "*len(m[0]),body)
    captures={}
    for name in sorted(names):
        word=r"\b"+re.escape(name)+r"\b"
        candidates=[]
        for cap in re.finditer(r"\[([ \t]*(?:(?:this|[A-Za-z_]\w*)[ \t]*(?:,[ \t]*(?:this|[A-Za-z_]\w*)[ \t]*)*)?)\]\s*\([^{};]*\)\s*(?:mutable\s*)?\{",masked):
            existing=[item.strip() for item in cap[1].split(",") if item.strip()]
            if name in existing:continue
            # Find this lambda's actual body within balanced trusted constructor.
            depth=1;pos=cap.end()
            while pos<len(masked) and depth:
                if masked[pos]=="{":depth+=1
                elif masked[pos]=="}":depth-=1
                pos+=1
            if depth or not re.search(word,masked[cap.end():pos-1]):continue
            prefix=masked[:cap.start()]
            ptr=re.compile(r"\b(?:auto|Q[A-Z]\w*)\s*\*\s*"+re.escape(name)+r"\s*=\s*new\s+(Q[A-Z]\w*)\s*\(([^;]{0,320})\)\s*;")
            owned=[m for m in ptr.finditer(prefix) if m[1] in QT_WIDGETS and re.search(r"(?:^|,)\s*(?:central|this)\s*$",m[2])]
            shared=list(re.finditer(r"\bauto\s+"+re.escape(name)+r"\s*=\s*std::make_shared\s*<\s*(?:int|double|bool|long|QString)\s*>\s*\([^;]{0,120}\)\s*;",prefix))
            if len(owned)+len(shared)!=1:continue
            candidates.append(cap)
        if len(candidates)!=1:return None
        cap=candidates[0];span=(cap.start(1),cap.end(1))
        captures.setdefault(span,[]).append(name)
    if not captures:return None
    for (a,b),missing in sorted(captures.items(),reverse=True):
        part=body[a:b].strip()
        body=body[:a]+((part+", ") if part else "")+", ".join(missing)+body[b:]
    try:return _qt_source(body)
    except ValueError:return None


def _repair_qt_deduced_shared_pointer(source,diagnostics):
    """Only normalize auto* = std::make_shared when GCC proves that mismatch."""
    body=_qt_body(source)
    error="\n".join(str(line) for line in diagnostics)
    if not body or not re.search(r"unable to deduce ['‘]auto\*['’] from ['‘]std::make_shared<",error):
        return None
    masked=QT_TOKEN.sub(lambda m:" "*len(m[0]),body)
    match=list(re.finditer(r"\bauto\s*(\*)\s*[A-Za-z_]\w*\s*=\s*std::make_shared\s*<\s*(?:int|double|bool|long|QString)\s*>\s*\([^;]{0,120}\)\s*;",masked))
    # Avoid guessing which ambiguous declaration a diagnostic referred to.
    if len(match)!=1:return None
    star=match[0].start(1)
    try:return _qt_source(body[:star]+body[star+1:])
    except ValueError:return None


def _repair_qt_diagnostics(source,diagnostics):
    return _repair_qt_deduced_shared_pointer(source,diagnostics) or _repair_qt_captures(source,diagnostics)


def _c_structure(name,source,language):
    # Static guard, not a sandbox. No generated code is executed.
    if re.search(r"(?:[A-Za-z]:[\\/]|(?:https?://))",source,re.I):
        raise ValueError(name+" 不允许硬编码本机绝对路径或网络地址")
    for m in re.finditer(r'^\s*#\s*include\s*(?:<([^>]+)>|"([^"]+)")',source,re.M):
        standard,local=m.groups()
        if local and local!=("mainwindow.h" if language=="qt_cpp" else "app.h"):
            raise ValueError(name+" 包含未声明的本地头文件")
        if standard and (re.search(r"(?:winsock|socket|curl|QNetwork|QProcess|QSql|QSerialPort|QWebEngine|windows\.h)",standard,re.I) or (re.search(r"[\\/]",standard) and not (language=="qt_cpp" and re.fullmatch(r"Qt(?:Core|Gui|Widgets)/[A-Za-z][A-Za-z0-9_]*",standard)))):
            raise ValueError(name+" 包含未支持的网络/系统/第三方头文件")
    if re.search(r"\b(?:system|popen|_popen|WinExec|ShellExecute(?:A|W)?|CreateProcess(?:A|W)?|execv|fork)\s*\(",source,re.I):
        raise ValueError(name+" 包含外部进程或命令执行")
    if language=="qt_cpp":
        if re.search(r"\b(?:Q_OBJECT|Q_GADGET|Q_NAMESPACE|signals|slots|Q_SIGNALS|Q_SLOTS)\b",source):raise ValueError("Qt source still requires MOC")
        if re.search(r"#\s*include\s*.*\.moc",source):raise ValueError("Qt source must not include MOC files")
        if re.search(r"(?:^|\W)int\s+main\s*\(",source):raise ValueError("Qt source must not define an additional main()")
        if name=="mainwindow.h":
            if not re.search(r'#\s*include\s*[<"](?:QtWidgets/)?QMainWindow[>"]',source):
                raise ValueError("mainwindow.h must include QMainWindow")
            if not re.search(r"\bclass\s+MainWindow(?:\s+final)?\s*:\s*public\s+QMainWindow\s*\{",source):
                raise ValueError("mainwindow.h must declare class MainWindow : public QMainWindow")
            if not re.search(r"\bexplicit\s+MainWindow\s*\(\s*QWidget\s*\*\s*(?:[A-Za-z_]\w*\s*)?=\s*nullptr\s*\)\s*;",source):
                raise ValueError("mainwindow.h must declare explicit MainWindow(QWidget *parent = nullptr);")
            if not re.search(r"^\s*#\s*pragma\s+once\b",source,re.M) and not (re.search(r"^\s*#\s*ifndef\s+([A-Z][A-Z0-9_]*)\s*$",source,re.M) and re.search(r"^\s*#\s*endif\b",source,re.M)):
                raise ValueError("mainwindow.h requires #pragma once or include guard")
        elif not re.search(r'#\s*include\s*"mainwindow\.h"',source) or not re.search(r"MainWindow\s*::\s*MainWindow\s*\(\s*QWidget\s*\*\s*[A-Za-z_]\w*\s*\)",source):
            raise ValueError("mainwindow.cpp must define MainWindow::MainWindow(QWidget *parent)")
    else:
        interface=r"\bint\s+app_run\s*\(\s*void\s*\)\s*\{" if language=="c" else r"\bint\s+app_run\s*\(\s*(?:void)?\s*\)\s*\{"
        if not re.search(r'#\s*include\s*"app\.h"',source) or not re.search(interface,source):
            raise ValueError(name+" 必须包含 app.h 并定义固定 int app_run() 接口")
        if re.search(r"\bint\s+main\s*\(",source):raise ValueError(name+" 不得新增第二个 main()")

def _fixed(plan):
    key=(plan.language,plan.variant);lang=plan.language
    if key==("python","legacy"):return {}
    title=LANGUAGE_NAMES[lang]+" "+plan.topic
    files="\n".join("- %s"%name for name in MANIFEST[key])
    readme=("# "+title+"\n\n本工程由本地 ZDesk 生成。本次只创建源码与固定模板；未自动安装、构建或运行代码。"
            "\n\n## 固定文件清单\n"+files+"\n\n## 目标\n"+plan.topic+"\n")
    if lang=="python":
        readme+="\n## 使用方式（需用户自行运行）\n- 使用已安装的 Python 3。\n- python main.py\n- python -m unittest test_app.py（未自动执行）\n"
        return {"main.py":"from app import main\n\nif __name__ == '__main__':\n    main()\n","README.md":readme}
    if lang=="qt_cpp":
        readme+="\n## 使用方式（需已有 Qt SDK 与 CMake/C++ 工具链）\n- 使用 Qt Creator 打开 CMakeLists.txt，选择已有的 Qt5 或 Qt6 Widgets Kit。\n- 或在已有 Qt CMake 环境手动执行 cmake -S . -B build 与 cmake --build build。\n- 只提供工程模板，未验证本机 SDK、构建及运行结果。\n"
        return {
           "mainwindow.h":QT_HEADER,
           "main.cpp":'#include <QApplication>\n#include "mainwindow.h"\n\nint main(int argc, char *argv[]) {\n    QApplication app(argc, argv);\n    MainWindow window;\n    window.show();\n    return app.exec();\n}\n',
           "CMakeLists.txt":'cmake_minimum_required(VERSION 3.16)\nproject(ZDeskQtProject LANGUAGES CXX)\nset(CMAKE_CXX_STANDARD 17)\nset(CMAKE_CXX_STANDARD_REQUIRED ON)\nset(CMAKE_CXX_EXTENSIONS OFF)\nfind_package(QT NAMES Qt6 Qt5 REQUIRED COMPONENTS Widgets)\nfind_package(Qt__QT_MAJOR__ REQUIRED COMPONENTS Widgets)\nadd_executable(zdesk_project main.cpp mainwindow.cpp mainwindow.h)\ntarget_link_libraries(zdesk_project PRIVATE Qt__QT_MAJOR__::Widgets)\n'.replace('__QT_MAJOR__',chr(36)+'{QT_VERSION_MAJOR}'),
           "README.md":readme}
    ext="c" if lang=="c" else "cpp"
    cmake_lang="C" if lang=="c" else "CXX"
    standard="11" if lang=="c" else "17"
    readme+="\n## 使用方式（需已有相应编译器与 CMake）\n- 在已有工具链环境手动执行 cmake -S . -B build 与 cmake --build build。\n- 本项目未自动运行任何程序，也未下载或安装依赖。\n"
    return {
       "main."+ext:'#include "app.h"\n\nint main('+("void" if lang=="c" else "")+') {\n    return app_run();\n}\n',
       "app.h":"#ifndef ZDESK_PROJECT_APP_H\n#define ZDESK_PROJECT_APP_H\n\nint app_run("+("void" if lang=="c" else "")+");\n\n#endif\n",
       "CMakeLists.txt":"cmake_minimum_required(VERSION 3.16)\nproject(ZDeskProject LANGUAGES "+cmake_lang+")\nset(CMAKE_"+cmake_lang+"_STANDARD "+standard+")\nset(CMAKE_"+cmake_lang+"_STANDARD_REQUIRED ON)\nset(CMAKE_"+cmake_lang+"_EXTENSIONS OFF)\nadd_executable(zdesk_project main."+ext+" app."+ext+" app.h)\n",
       "README.md":readme}

def _validate_generated(plan,batch,content):
    if plan.language=="qt_cpp":
        source=_qt_source(content["constructor_body"])
        _c_structure("mainwindow.cpp",source,plan.language)
        content.clear();content["mainwindow.cpp"]=source
        return
    for name in batch:
        if name.endswith(".py"):
            tree=_python_tree(name,content[name])
            if name=="app.py":
                functions=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="main"]
                if len(functions)!=1 or len(functions[0].args.posonlyargs)+len(functions[0].args.args)-len(functions[0].args.defaults)>0 or any(v is None for v in functions[0].args.kw_defaults):
                    raise ValueError("app.py 必须提供可无参数调用的 main()")
            if name=="test_app.py":
                tests=[n for n in ast.walk(tree) if isinstance(n,ast.FunctionDef) and n.name.startswith("test_")]
                imports=any((isinstance(n,ast.Import) and any(x.name=="unittest" for x in n.names)) or (isinstance(n,ast.ImportFrom) and n.module=="unittest") for n in ast.walk(tree))
                if not tests or not imports:raise ValueError("test_app.py 必须包含标准库 unittest 测试")
        elif name.endswith((".c",".cpp",".h")):_c_structure(name,content[name],plan.language)
        elif name=="README.md" and re.search(r"已(?:成功)?(?:通过测试|运行|编译|构建)|测试全部通过|tests passed|tested and working",content[name],re.I):
            raise ValueError("README 不得宣称未执行的测试、构建或运行已经成功")

def _cross_file_structure(content):
    if {"mainwindow.h","mainwindow.cpp"}<=set(content):
        if content["mainwindow.h"]!=QT_HEADER or not _qt_body(content["mainwindow.cpp"]):
            raise ValueError("Qt fixed constructor/header changed")
        code=QT_TOKEN.sub(" ",_qt_body(content["mainwindow.cpp"]))
        for member in set(re.findall(r"\bm_[A-Za-z_]\w*\b",code)):
            if not re.search(r"\b[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*\s*[*&]?\s*"+re.escape(member)+r"\s*(?:[=;{(])",code):
                raise ValueError("Qt body refers to undeclared member "+member+"; declare a local variable instead")
    if not {"app.py","test_app.py"}<=set(content):return
    app=_python_tree("app.py",content["app.py"])
    tests=_python_tree("test_app.py",content["test_app.py"])
    available={n.name for n in app.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))}
    for n in app.body:
        if isinstance(n,ast.Assign):
            available.update(x.id for x in n.targets if isinstance(x,ast.Name))
        elif isinstance(n,ast.AnnAssign) and isinstance(n.target,ast.Name):available.add(n.target.id)
    aliases=set()
    for n in ast.walk(tests):
        if isinstance(n,ast.ImportFrom) and n.module=="app":
            if any(x.name not in available for x in n.names):raise ValueError("test_app.py 导入了 app.py 中不存在的公开接口")
        elif isinstance(n,ast.Import):
            aliases.update(x.asname or x.name for x in n.names if x.name=="app")
    for n in ast.walk(tests):
        if isinstance(n,ast.Attribute) and isinstance(n.value,ast.Name) and n.value.id in aliases and n.attr not in available:
            raise ValueError("test_app.py 使用了 app.py 中不存在的接口："+n.attr)
    if not aliases and not any(isinstance(n,ast.ImportFrom) and n.module=="app" for n in ast.walk(tests)):
        raise ValueError("test_app.py 必须测试实际 app.py 的功能")

def _request(plan,batch,known,error=""):
    names="、".join(batch);lang=LANGUAGE_NAMES[plan.language]
    prompt=("目标功能："+plan.topic+"。生成 "+lang+" 工程中固定的 "+names+"，仅输出一个 JSON 对象：键严格为 "+names+"，每个值为对应完整源码/文件字符串。"
            "不执行代码，不联网、下载安装、访问真实个人目录、调用系统命令，不硬编码本机绝对路径；只实现用户目标。每个文件控制在 8000 字符以内，保持简洁、完整。")
    if plan.language=="python":
        prompt+="仅使用 Python 标准库。"
        if batch==("main.py","README.md"):prompt+="main.py 提供明确入口，README.md 描述用法和限制，不宣称已运行或测试。"
        elif batch==("app.py",):prompt+="app.py 必须定义无参数 main()，其余业务逻辑写成可测试函数；固定 main.py 会调用 app.main()。"
        else:prompt+="test_app.py 需使用 unittest，导入真实 app.py 中已有的业务函数，可在标准库环境测试；不要访问真实用户文件或执行 CLI 入口。"
    elif plan.language=="c":prompt+='使用 C11 标准库，#include "app.h"，只定义 int app_run(void) 以及所需业务函数；固定 main.c 会调用 app_run。'
    elif plan.language=="cpp":prompt+='使用 C++17 标准库，#include "app.h"，只定义 int app_run() 及业务函数；固定 main.cpp 会调用 app_run。'
    else:
        prompt=("任务功能："+plan.topic+"。仅输出 JSON 对象，唯一键 constructor_body，值为现有构造函数内部 C++ 语句，不是完整文件。"
                "现有 QWidget* central 和 QGridLayout* layout 已创建；直接使用，不重声明。使用 layout->addWidget(widget,row,col) 或 layout->addWidget(widget)，子布局用 layout->addLayout(child,row,col)。不要对这个网格使用 addStretch。"
                "实际完成用户功能，不能只摆空控件；用户指定的初始值应真实显示为该值而不是标题。例：auto *label = new QLabel(QStringLiteral(\"0\"), central); layout->addWidget(label,0,0); "
                "按钮用 connect(button, &QPushButton::clicked, this, [=]() { /* logic */ }); "
                "局部控件指针按值捕获；持久数字状态用 auto state = std::make_shared<int>(0); 然后按值捕获 state 并操作 *state。"
                "不要引用捕获、成员变量、头文件、预处理、main、类或构造函数定义、额外文件、系统/网络/磁盘操作、元对象或字符串信号槽。"
                "Qt5/Qt6 Widgets、C++17。允许组件（已包含头文件）："+", ".join(QT_WIDGETS)+"；标准 memory/algorithm/cmath/vector。"
                "只输出所需 UI+功能代码，尽量1000-2000字符，最多3000。")

    if error:prompt+="\n上一轮校验未通过，请修正下面诊断而不增删文件或接口："+str(error)[:500]
    # Source is fixed public template context and previous generated source,
    # never a user directory or private data. Test batch sees actual app code.
    context={name:value for name,value in known.items() if name in ("app.h","mainwindow.h","app.py") and name not in batch}
    if "app.py" in context and len(context["app.py"])>3400:
        actual=context["app.py"];tree=ast.parse(actual)
        signatures=[]
        for n in tree.body:
            if isinstance(n,ast.FunctionDef):
                signatures.append("def "+n.name+"("+ast.unparse(n.args)+")："+(ast.get_docstring(n) or "")[:200])
            elif isinstance(n,ast.ClassDef):signatures.append("class "+n.name)
        context["app.py"]="仅供生成测试的实际顶层接口摘要（不是可改写代码）：\n"+"\n".join(signatures)[:1900]+"\n实现开头摘录：\n"+actual[:1200]
    if error and plan.language=="qt_cpp":
        body=_qt_body(known.get("mainwindow.cpp"))
        if body:context["previous_constructor_body"]=body
    if error:
        for name in batch:
            if name in known:context[name]=known[name]
    return prompt,json.dumps(context,ensure_ascii=False)

def _verification(plan,content,cancelled,allow_compiler=False):
    try:
        import dev_verify_local
    except ImportError:
        # Legacy Python remains valid even if an older installed ZDesk lacks
        # the optional verifier. Other languages are honestly structure-only.
        return {"status":"verified" if plan.language=="python" else "unavailable",
                "level":"python_syntax" if plan.language=="python" else "static_only",
                "diagnostics":("可选开发验证器未安装，未执行编译检查。",)}
    kwargs={"cancelled":cancelled,"allow_compiler":allow_compiler}
    if allow_compiler and plan.build_compiler:kwargs["build"]=True
    check=dev_verify_local.validate(plan.language,content,**kwargs)
    result={"status":check.status,"level":check.level,"diagnostics":tuple(check.diagnostics)}
    artifact=getattr(check,"artifact_sha256",None)
    if artifact:result["artifact_sha256"]=artifact
    return result

def _dir_stat(path):
    st=Path(path).stat()
    if not stat.S_ISDIR(st.st_mode) or Path(path).is_symlink() or getattr(st,"st_file_attributes",0)&0x400:
        raise ValueError("工程目录身份变化或不是普通目录")
    return st.st_dev,st.st_ino

def run(plan,generate,progress=lambda _:None,cancelled=lambda:False,*,generate_json=None,allow_compiler=False):
    _preflight(plan)
    if allow_compiler and not plan.verify_compiler:raise ValueError("没有明确请求静态编译校验，未执行编译器。")
    for path in (*plan.directories,*plan.files):permissions.require(path,"create")
    if cancelled():return {"verified":False,"created":[],"created_directories":[],"message":"已停止；没有创建项目。"}
    fixed=_fixed(plan);content=dict(fixed)
    progress("正在内存中生成并静态检查 "+LANGUAGE_NAMES[plan.language]+" 固定工程清单（不会执行代码）")
    batches=generation_batches(plan)

    def cancelled_result():
        return {"verified":False,"created":[],"created_directories":[],"message":"已停止；没有创建项目。"}

    def generate_batch(batch):
        reason=""
        for attempt in range(2):
            if cancelled():return None
            request,source=_request(plan,batch,content,reason)
            raw=(generate_json(request,source,generation_schema(plan,batch)) if generate_json else generate(request,source,False))
            if cancelled():return None
            try:
                obj=_batch_content(raw,batch,limit=16000 if plan.variant=="legacy" else MAX_GENERATED)
                _validate_generated(plan,batch,obj)
                return obj
            except (ValueError,TypeError,SyntaxError,KeyError) as exc:
                reason=str(exc)
                if attempt:raise ValueError("两次生成未通过固定清单/静态校验，未创建项目："+reason)
                progress("本地校验未通过，修复本批内容一次")

    for batch in batches:
        progress("生成 Qt 窗口交互逻辑" if plan.language=="qt_cpp" else "生成固定文件内容："+", ".join(batch))
        obj=generate_batch(batch)
        if obj is None:return cancelled_result()
        content.update(obj)
    if set(content)!=set(MANIFEST[(plan.language,plan.variant)]):raise ValueError("完整源码清单核验失败")
    # Check fixed templates cannot be altered by a generated batch.
    if any(content[name]!=value for name,value in fixed.items()):raise ValueError("固定模板内容被改变")
    try:
        _cross_file_structure(content)
        verification=_verification(plan,content,cancelled,allow_compiler=allow_compiler)
    except ValueError as exc:
        verification={"status":"failed","level":"static_only","diagnostics":(str(exc),)}
    if cancelled() or verification["status"]=="cancelled":return cancelled_result()
    repair_budget=3
    def fix_known_diagnostics(v):
        nonlocal repair_budget
        while v["status"]=="failed" and plan.language=="qt_cpp" and allow_compiler and repair_budget>0 and not cancelled():
            repaired=_repair_qt_diagnostics(content.get("mainwindow.cpp",""),v["diagnostics"])
            if repaired is None or repaired==content["mainwindow.cpp"]:break
            repair_budget-=1
            progress("按真实编译诊断修复已确认的 Qt 局部类型或值捕获问题；重新编译核验")
            _c_structure("mainwindow.cpp",repaired,plan.language)
            content["mainwindow.cpp"]=repaired
            v=_verification(plan,content,cancelled,allow_compiler=allow_compiler)
        return v
    verification=fix_known_diagnostics(verification)
    if cancelled() or verification["status"]=="cancelled":return cancelled_result()
    if verification["status"]=="failed":
        progress("工程跨文件静态检查未通过，按校验回执修正生成文件一次")
        # Repair all model-owned batches once; trusted templates remain fixed.
        diagnostics=" / ".join(verification["diagnostics"])[:650]
        for batch in batches:
            if cancelled():return cancelled_result()
            request,source=_request(plan,batch,content,diagnostics)
            raw=(generate_json(request,source,generation_schema(plan,batch)) if generate_json else generate(request,source,False))
            if cancelled():return cancelled_result()
            obj=_batch_content(raw,batch,limit=16000 if plan.variant=="legacy" else MAX_GENERATED)
            _validate_generated(plan,batch,obj);content.update(obj)
        _cross_file_structure(content)
        verification=_verification(plan,content,cancelled,allow_compiler=allow_compiler)
        verification=fix_known_diagnostics(verification)
        if cancelled() or verification["status"]=="cancelled":return cancelled_result()
        if verification["status"]=="failed":raise ValueError("工程"+("完整编译链接" if plan.build_compiler else "静态检查")+"修复后仍失败，未创建任何目录或文件："+("；".join(verification["diagnostics"])[:450]))
    _preflight(plan)
    for path in (*plan.directories,*plan.files):permissions.require(path,"create")
    if cancelled():return cancelled_result()
    created=[];dirs=[]
    def partial(message):
        return {"verified":False,"created":created,"created_directories":dirs,
                "verification":verification,"message":message+"\n已创建目录："+("\n"+"\n".join(dirs) if dirs else "无")+
                "\n已创建文件："+("\n"+"\n".join(created) if created else "无")}
    try:
        root=Path(plan.root)
        for directory in plan.directories:
            if cancelled():return partial("已停止；没有继续写入。")
            approved=permissions.require(directory,"create")
            path=Path(approved.resolved)
            if path!=Path(directory):raise ValueError("目录位置已改变")
            path.mkdir(exist_ok=False);dirs.append(str(path));_dir_stat(path)
        root_id=_dir_stat(root)
        for filename in plan.files:
            if cancelled():return partial("已停止；没有继续写入。")
            if _dir_stat(root)!=root_id:raise ValueError("工程目录身份已改变")
            approved=permissions.require(filename,"create")
            path=Path(approved.resolved)
            if path!=Path(filename) or path.parent!=root:raise ValueError("文件位置或目录已改变")
            data=content[path.name].encode("utf-8")
            progress("新建并回读 "+path.name)
            if cancelled():return partial("已停止；没有继续写入。")
            with path.open("xb") as handle:
                # Record immediately after exclusive creation so a partial
                # disk-write failure cannot omit the newly created file.
                created.append(str(path))
                handle.write(data)
            if path.read_bytes()!=data or _dir_stat(root)!=root_id:raise OSError("回读内容或目录不一致："+path.name)
    except (OSError,ValueError,RuntimeError) as exc:
        return partial("工程未完整创建："+str(exc)+"；不自动覆盖或删除已经创建的内容。")
    if verification["status"]=="verified" and verification["level"]=="native_build":
        check_info="源码通过已授权的本地完整编译、链接检查；隔离产物已核验及清理，未运行程序。"
    elif verification["level"]=="python_syntax" and verification["status"]=="verified":
        check_info="Python 源码通过静态语法校验，未运行代码或测试。"
    elif verification["status"]=="verified" and verification["level"]=="compiler_syntax":
        check_info="源码通过已授权的编译器仅语法检查；未进行链接、完整构建或运行。"
    else:
        check_info="固定工程清单、结构及写入回读已核验；未进行 C/C++/Qt 实际编译或运行检查。"
        if plan.verify_compiler:
            check_info+=" 明确请求的编译/构建检查未能完成："+(" / ".join(verification["diagnostics"])[:600] or "未授权或没有可信工具链。")
    if plan.build_compiler and verification["level"]!="native_build":
        check_info+=" 完整构建未获验证。"
    return {"verified":True,"created":created,"created_directories":dirs,"verification":verification,
            "message":"已新建并回读验证 "+LANGUAGE_NAMES[plan.language]+" 工程："+str(root)+"\n"+check_info+
                      "\n已创建文件 "+str(len(created))+" 个，未运行代码。"}
