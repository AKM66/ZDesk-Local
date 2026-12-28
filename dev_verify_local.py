"""Fail-closed, local syntax/build validation for approved project manifests.

No generated program execution, build scripts, packages, or model-supplied argv.
Compiler verification supports the installed Qt MinGW layout; unknown
toolchains are deliberately not launched. Only trusted installed standard/Qt
headers and explicitly supplied project headers may be included.
"""
from __future__ import annotations
import ctypes
import hashlib
import struct
from ctypes import wintypes
from dataclasses import dataclass
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import tempfile
import time

import file_permissions as permissions

MANIFESTS={
    "python":(
        frozenset(("main.py","README.md")),
        frozenset(("main.py","app.py","test_app.py","README.md")),
    ),
    "c":(frozenset(("main.c","app.c","app.h","CMakeLists.txt","README.md")),),
    "cpp":(frozenset(("main.cpp","app.cpp","app.h","CMakeLists.txt","README.md")),),
    "qt_cpp":(frozenset(("main.cpp","mainwindow.cpp","mainwindow.h","CMakeLists.txt","README.md")),),
}
MAX_FILE=96*1024
MAX_TOTAL=256*1024
MAX_DIAGNOSTIC=8192
MAX_ARTIFACT=64*1024*1024
MAX_WORKSPACE=96*1024*1024
ARTIFACT_NAME='zdesk-verified-build.exe'
TARGET="x86_64-w64-mingw32"
C_HEADERS=frozenset("""
assert.h ctype.h errno.h float.h inttypes.h iso646.h limits.h locale.h math.h
setjmp.h signal.h stdarg.h stdbool.h stddef.h stdint.h stdio.h stdlib.h string.h
time.h wchar.h wctype.h
""".split())
CPP_HEADERS=C_HEADERS|frozenset("""
algorithm any array atomic bitset cassert cctype cerrno cfloat chrono cinttypes
climits clocale cmath complex csetjmp csignal cstdarg cstddef cstdint cstdio
cstdlib cstring ctime cwchar cwctype deque exception filesystem forward_list
fstream functional future initializer_list iomanip ios iosfwd iostream istream
iterator limits list map memory mutex new numeric optional ostream queue random
ratio regex scoped_allocator set sstream stack stdexcept streambuf string
string_view system_error thread tuple type_traits typeindex typeinfo unordered_map
unordered_set utility valarray variant vector
""".split())
QT_CLASSES={
    "QtCore":frozenset("""
QAbstractItemModel QByteArray QCoreApplication QDate QDateTime QDir QElapsedTimer
QEvent QFile QFileInfo QHash QIODevice QJsonArray QJsonDocument QJsonObject
QJsonValue QList QLocale QMap QMimeData QObject QPoint QPointF QPointer QRect
QRegularExpression QScopedPointer QSettings QSignalBlocker QSize QSizeF QString
QStringList QTextStream QThread QTime QTimer QUrl QVariant QVector QtGlobal Qt
""".split()),
    "QtGui":frozenset("""
QAction QColor QCloseEvent QFont QFontDatabase QFontMetrics QGuiApplication
QIcon QImage QKeyEvent QKeySequence QMouseEvent QPainter QPalette QPen QPixmap
QResizeEvent QScreen QValidator QIntValidator QDoubleValidator QStandardItem
QStandardItemModel
""".split()),
    "QtWidgets":frozenset("""
QApplication QAbstractButton QButtonGroup QCheckBox QComboBox QDialog
QDialogButtonBox QDoubleSpinBox QFileDialog QFormLayout QFrame QGridLayout
QGroupBox QHBoxLayout QLabel QLayout QLineEdit QListWidget QListWidgetItem
QMainWindow QMenu QMenuBar QMessageBox QPlainTextEdit QProgressBar QPushButton
QRadioButton QScrollArea QSizePolicy QSlider QSpacerItem QSpinBox QSplitter
QStackedWidget QStatusBar QTabWidget QTableWidget QTableWidgetItem QTextEdit
QToolBar QToolButton QTreeWidget QTreeWidgetItem QVBoxLayout QWidget
""".split()),
}
QT_HEADERS=frozenset(name for module,names in QT_CLASSES.items() for name in names)|frozenset(
    module+"/"+name for module,names in QT_CLASSES.items() for name in names)

@dataclass(frozen=True)
class Verification:
    status:str
    level:str
    diagnostics:tuple[str,...]=()
    tool:str=""
    artifact_sha256:str=""
    artifact_size:int=0
    @property
    def verified(self):
        if self.status!="verified":return False
        if self.level in ("python_syntax","compiler_syntax"):return True
        return (self.level=="native_build" and self.artifact_size>0
                and re.fullmatch(r"[a-f0-9]{64}",self.artifact_sha256) is not None)

@dataclass(frozen=True)
class Toolchain:
    root:Path
    executable:Path
    includes:tuple[Path,...]
    qt_root:Path|None=None

def _failed(text,level="static_only"):
    return Verification("failed",level,(str(text),))

def _unavailable(text,level="static_only"):
    return Verification("unavailable",level,(str(text),))

def _safe_relative(name):
    if not isinstance(name,str) or not name or len(name)>180:
        raise ValueError("无效相对路径")
    normalized=name.replace("\\","/")
    parts=normalized.split("/")
    if len(parts)>6 or any(not part or part in (".","..") for part in parts):
        raise ValueError("拒绝绝对路径或路径穿越")
    for part in parts:
        if len(part)>80 or part.startswith((".", "-", "@"," ")) or part.endswith((" ",".")):
            raise ValueError("拒绝隐藏、选项式或非法 Windows 路径组件")
        if any(ord(c)<32 or c in '<>:"|?*' for c in part):
            raise ValueError("拒绝设备、备用数据流或非法路径组件")
        if re.fullmatch(r"(?:CON|PRN|AUX|NUL|CLOCK\$|COM[0-9¹²³]|LPT[0-9¹²³])",part.split(".",1)[0].rstrip(" "),re.I):
            raise ValueError("拒绝 Windows 保留设备名")
    return normalized

def _check_manifest(language,content,manifest=None):
    if language not in MANIFESTS or not isinstance(content,dict):
        raise ValueError("不支持的开发语言或源文件映射")
    if manifest is None:
        if frozenset(content) not in MANIFESTS[language]:
            raise ValueError("源文件名必须完全匹配固定工程清单")
    else:
        if type(manifest) is not tuple or not 1<=len(manifest)<=24 or not all(isinstance(x,str) for x in manifest):
            raise ValueError("可信验证范围必须为有限相对文件元组")
        if len(set(manifest))!=len(manifest) or set(content)!=set(manifest):
            raise ValueError("源文件映射不匹配已授权验证范围")
    normalized={};used=set();sizes=[]
    suffixes={"python":{".py"},"c":{".c",".h"},"cpp":{".cpp",".cc",".cxx",".h",".hpp",".hh",".hxx"},"qt_cpp":{".cpp",".cc",".cxx",".h",".hpp",".hh",".hxx"}}[language]
    for name,data in content.items():
        name=_safe_relative(name);folded=name.casefold()
        if folded in used or any(folded.startswith(x+"/") or x.startswith(folded+"/") for x in used):
            raise ValueError("拒绝重复、大小写别名或文件目录冲突")
        used.add(folded)
        if manifest is not None and PurePosixPath(name).suffix.lower() not in suffixes:
            raise ValueError("源文件扩展名与指定验证语言不一致")
        if not isinstance(data,str) or "\x00" in data:
            raise ValueError("源文件必须为不含 NUL 的文本")
        size=len(data.encode("utf-8"))
        if size>MAX_FILE:raise ValueError(f"{name} 超过静态验证单文件限制")
        sizes.append(size);normalized[name]=data
    if sum(sizes)>MAX_TOTAL:raise ValueError("工程超过静态验证总大小限制")
    return normalized

def _cpp_views(source):
    """Strip comments and mask quoted literals, retaining columns/newlines.

    Reject raw strings, line splices, trigraphs and directive digraphs rather
    than attempting a second implementation of all C++ lexical transformations.
    """
    source=source.replace("\r\n","\n").replace("\r","\n")
    if any(ord(c)<32 and c not in "\t\n" for c in source) or "\ufeff" in source:
        raise ValueError("拒绝控制字符或 BOM")
    if re.search(r"\\[ \t]*\n|\?\?[=/'()!<>-]|%:",source):
        raise ValueError("拒绝换行拼接、三字符或预处理指令替代符")
    out=[];masked=[];i=0;n=len(source)
    while i<n:
        ch=source[i]
        if source.startswith("//",i):
            j=source.find("\n",i)
            j=n if j<0 else j
            blank=" "*(j-i);out.append(blank);masked.append(blank);i=j;continue
        if source.startswith("/*",i):
            j=source.find("*/",i+2)
            if j<0:raise ValueError("未闭合的块注释")
            j+=2
            blank="".join("\n" if c=="\n" else " " for c in source[i:j])
            out.append(blank);masked.append(blank);i=j;continue
        if source.startswith('R"',i):
            raise ValueError("静态验证不支持 C++ raw string；请使用普通字符串")
        if ch in ('"',"'"):
            quote=ch;j=i+1
            while j<n:
                c=source[j]
                if c=="\n":raise ValueError("引号中存在未转义换行")
                if c=="\\":j+=2;continue
                if c==quote:break
                j+=1
            if j>=n:raise ValueError("未闭合的字符串或字符字面量")
            j+=1;out.append(source[i:j]);masked.append(" "*(j-i));i=j;continue
        out.append(ch);masked.append(ch);i+=1
    return "".join(out),"".join(masked)

_IDENTIFIER=r"[A-Za-z_][A-Za-z0-9_]*"
_LITERAL=r'(?:[+-]?(?:0[xX][0-9a-fA-F]+|[0-9]+(?:\.[0-9]+)?)(?:[uUlLfF]{0,3})|true|false|"(?:[^"\\\n]|\\.){0,120}"|\'(?:[^\'\\\n]|\\.)\')'
_BANNED_CODE=re.compile(r"\b(?:__has_include(?:_next)?|__has_embed|__has_feature|__has_extension|_Pragma|__pragma|asm|__asm|__asm__)\b|##|\\")
_INCLUDE_RE=re.compile(r'^\s*#\s*include\s*(?:<([A-Za-z0-9_./]+)>|"([^"\r\n]+)")\s*$')
def _preprocessor(source,known_headers,allowed_headers,source_name=None,quote_dirs=(),*,build=False):
    clean,masked=_cpp_views(source)
    if _BANNED_CODE.search(masked):
        raise ValueError("拒绝 include 探测、内联汇编、动态 pragma、标记拼接或转义标识符")
    # Native code generation introduces the assembler/linker, so reject
    # source-level compiler/section/symbol extensions and custom attributes.
    # Trusted installed standard/Qt header contents are not model input.
    if build and re.search(r"\b(?:__attribute(?:__)?|__declspec(?:__)?|__extension__|__builtin_[A-Za-z0-9_]+)\b|\[\s*\[",masked):
        raise ValueError("完整编译拒绝源代码自定义编译器属性、节/符号扩展及内部 builtin")
    used=[]
    for line,mask in zip(clean.split("\n"),masked.split("\n")):
        if "#" not in mask:continue
        if not mask.lstrip().startswith("#"):raise ValueError("不支持代码中的预处理标记")
        m=_INCLUDE_RE.fullmatch(line)
        if m:
            external,local=m.groups()
            if local:
                if "\\" in local:raise ValueError("项目头文件必须使用明确的相对 POSIX 路径")
                normalized=_safe_relative(local)
                basedirs=(PurePosixPath(source_name).parent,) if source_name else ()
                candidates={str(PurePosixPath(base)/normalized).casefold() for base in (*basedirs,*quote_dirs)}
                if len(candidates&{x.casefold() for x in known_headers})!=1:
                    raise ValueError(f"未授权、未提供或歧义的项目头文件：{local[:100]}")
            else:
                if external not in allowed_headers:raise ValueError(f"未授权或不支持的系统头文件：{external[:100]}")
                used.append(external)
            continue
        # Ordinary fixed guards, #pragma once, literal-only defines and
        # bounded conditional expressions. No computed include, #embed,
        # #include_next, #line, arbitrary pragma or function-like macros.
        if re.fullmatch(r"\s*#\s*pragma\s+once\s*",line):continue
        conditional=re.fullmatch(r"\s*#\s*(ifdef|ifndef|undef)\s+("+_IDENTIFIER+r")\s*",line)
        if conditional:
            if build and conditional.group(1)=="undef":raise ValueError("完整编译不允许取消已安装头文件或工具链宏")
            continue
        if re.fullmatch(r"\s*#\s*(?:else|endif)\s*",line):continue
        macro=re.fullmatch(r"\s*#\s*define\s+("+_IDENTIFIER+r")(?:\s+("+_LITERAL+r"))?\s*",line)
        if macro:
            name,value=macro.groups()
            if build and (name.upper().startswith(("_","QT","Q_","WIN32","WIN64","MINGW","GCC","STD"))
                          or (value and value.startswith(('"',"'")))):
                raise ValueError("完整编译仅允许普通本地数字/布尔宏及头文件保护宏；拒绝字符串与保留编译器/SDK宏")
            continue
        if re.fullmatch(r"\s*#\s*(?:if|elif)\s+[A-Za-z0-9_ \t()!<>=&|+\-*/%]{1,160}\s*",line):
            continue
        raise ValueError("预处理指令超出安全白名单： "+line.strip()[:100])
    return used

def _ordinary(path:Path,*,directory=False):
    """Require no redirections along known local paths, regular single-link file."""
    path=Path(path)
    try:
        if not path.is_absolute() or path.drive.startswith(("\\\\","//")) or path.resolve(strict=True)!=path:
            return False
        for part in (path,*path.parents):
            st=part.lstat()
            if part.is_symlink() or getattr(st,"st_file_attributes",0)&0x400:return False
        st=path.stat()
        if directory:return stat.S_ISDIR(st.st_mode)
        return stat.S_ISREG(st.st_mode) and st.st_nlink==1
    except (OSError,ValueError,RuntimeError):return False

def _qt_tool_bin(path:Path):
    # Fixed known vendor layout, not arbitrary executable from current
    # directory, a model response, source file, or user-writable project.
    return bool(re.fullmatch(r"[A-Za-z]:[\\/]Qt[\\/]Tools[\\/]mingw[0-9]+_64[\\/]bin",str(path),re.I))

def _trusted_dirs(dirs):
    return all(_ordinary(p,directory=True) for p in dirs)

def _discover(language):
    if os.name!="nt":return None
    candidates=[]
    for item in os.environ.get("PATH","").split(os.pathsep):
        if not item:continue
        p=Path(item.strip().strip('"'))
        if _qt_tool_bin(p) and p not in candidates:candidates.append(p)
    is_cpp=language in ("cpp","qt_cpp")
    for bin_dir in candidates:
        exe=bin_dir/("g++.exe" if is_cpp else "gcc.exe")
        if not _ordinary(exe):continue
        root=bin_dir.parent
        internals=root/"libexec"/"gcc"/TARGET
        if not _ordinary(internals,directory=True):continue
        try:
            versions=sorted((p for p in internals.iterdir() if re.fullmatch(r"\d+\.\d+\.\d+",p.name)),reverse=True)
        except OSError:continue
        if len(versions)!=1:continue  # ambiguous runner layout is not trusted
        version=versions[0]
        if not _ordinary(version/("cc1plus.exe" if is_cpp else "cc1.exe")):continue
        gcclib=root/"lib"/"gcc"/TARGET/version.name
        common=(gcclib/"include",gcclib/"include-fixed",root/TARGET/"include")
        cpproot=gcclib/"include"/"c++"
        cpp=(cpproot,cpproot/TARGET,cpproot/"backward") if is_cpp else ()
        include_dirs=cpp+common
        if not _trusted_dirs(include_dirs):continue
        qt_root=None
        if language=="qt_cpp":
            vendor_root=root.parent.parent
            for item in os.environ.get("PATH","").split(os.pathsep):
                if not item:continue
                sdk_bin=Path(item.strip().strip('"'))
                sdk_root=sdk_bin.parent
                if (sdk_bin.name.lower()!="bin" or sdk_root.name.lower()!="mingw_64"
                    or sdk_root.parent.parent!=vendor_root
                    or not re.fullmatch(r"\d+\.\d+\.\d+",sdk_root.parent.name)
                    or not _ordinary(sdk_bin/"qmake.exe")):continue
                qinc=sdk_root/"include"
                qdirs=(qinc,qinc/"QtCore",qinc/"QtGui",qinc/"QtWidgets",sdk_root/"mkspecs"/"win32-g++")
                if not _trusted_dirs(qdirs):continue
                if not _ordinary(qinc/"QtWidgets"/"QApplication") or not _ordinary(qinc/"QtCore"/"qglobal.h"):continue
                qt_root=sdk_root
                include_dirs=qdirs+include_dirs
                break
            if qt_root is None:continue
        return Toolchain(root,exe,include_dirs,qt_root)
    return None

def _temp_base():
    target=permissions.state_root()/"tmp"
    permissions.require_internal(target)
    # Verify existing ancestors before mkdir, in addition to permissions'
    # canonical installation scope. A redirected tmp directory is refused.
    for part in (target,*target.parents):
        if part.exists() and not _ordinary(part,directory=True):raise ValueError("验证临时路径含重解析点或非普通目录")
    target.mkdir(parents=True,exist_ok=True)
    if not _ordinary(target,directory=True):raise ValueError("验证临时目录身份不可信")
    return target

def _env(work,toolchain):
    system_root=os.environ.get("SystemRoot",r"C:\Windows")
    return {"SystemRoot":system_root,"WINDIR":system_root,
            "PATH":str(toolchain.executable.parent)+os.pathsep+str(Path(system_root)/"System32"),
            "TEMP":str(work),"TMP":str(work),"TMPDIR":str(work),
            "HOME":str(work),"USERPROFILE":str(work),"LOCALAPPDATA":str(work),"APPDATA":str(work),
            "LANG":"C","LC_ALL":"C"}
def _argv(toolchain,language,files,work=None,quote_dirs=()):
    is_cpp=language in ("cpp","qt_cpp")
    argv=[str(toolchain.executable),"-fsyntax-only","-nostdinc","-finput-charset=UTF-8",
          "-fdiagnostics-color=never","-fno-diagnostics-show-caret","-fmax-errors=8","-w",
          "-x","c++" if is_cpp else "c","-std=c++17" if is_cpp else "-std=c11"]
    if is_cpp:
        argv+=["-nostdinc++","-ftemplate-depth=64","-fconstexpr-depth=64","-fconstexpr-ops-limit=100000"]
    if language=="qt_cpp":
        argv+=["-DQT_NO_DEBUG","-DQT_WIDGETS_LIB","-DQT_GUI_LIB","-DQT_CORE_LIB"]
    for inc in toolchain.includes:argv+=["-isystem",str(inc)]
    if work is not None:
        for relative in quote_dirs:
            inc=work.joinpath(*PurePosixPath(relative).parts)
            if not inc.is_relative_to(work) or not _ordinary(inc,directory=True):raise ValueError("项目头文件目录不安全")
            argv+=["-iquote",str(inc)]
    # Filenames have already matched the fixed manifest; no arbitrary command,
    # response file, linker input, model flag, shell, CMake or generator.
    return argv+["./"+name for name in files]


def _link_tools(toolchain,language):
    """Resolve fixed installed toolchain components before any link dispatch."""
    root=toolchain.root
    target_bin=root/TARGET/"bin"
    libexec=root/"libexec"/"gcc"/TARGET
    if not _ordinary(libexec,directory=True) or not _ordinary(target_bin,directory=True):
        raise ValueError("可信 MinGW 链接工具目录缺失")
    versions=[x for x in libexec.iterdir() if re.fullmatch(r"\d+\.\d+\.\d+",x.name)]
    if len(versions)!=1:raise ValueError("MinGW 链接驱动版本不唯一")
    internal=versions[0]
    gcclib=root/"lib"/"gcc"/TARGET/internal.name
    tool_bin=root/"bin"
    for exe in (internal/"collect2.exe",tool_bin/"as.exe",tool_bin/"ld.exe",
                tool_bin/"ld.bfd.exe",target_bin/"as.exe",target_bin/"ld.exe",target_bin/"ld.bfd.exe"):
        if not _ordinary(exe):raise ValueError("可信 MinGW 安装缺少固定汇编/链接组件")
    # Implicit CRT and runtime import libraries are selected by this trusted
    # driver's own specs. Never accept an object/archive or library path from
    # project files or a model response.
    target_lib=root/TARGET/"lib"
    if not _trusted_dirs((gcclib,target_lib)):
        raise ValueError("MinGW 运行时库目录不可信")
    for required in (target_lib/"crt2.o",gcclib/"crtbegin.o",gcclib/"crtend.o",gcclib/"libgcc.a"):
        if not _ordinary(required):raise ValueError("可信 MinGW 安装缺少固定 CRT/runtime")
    if language!="c" and not _ordinary(gcclib/"libstdc++.a"):
        # Qt distributions can place libstdc++ in the target library dir.
        if not _ordinary(target_lib/"libstdc++.a"):raise ValueError("本地 C++ 标准运行库缺失")
    libraries=()
    if language=="qt_cpp":
        sdk=toolchain.qt_root
        if sdk is None:raise ValueError("Qt SDK 未验证，无法链接 Qt Widgets")
        lib=sdk/"lib"
        if not _ordinary(lib,directory=True):raise ValueError("Qt import library 目录不可信")
        libraries=tuple(lib/name for name in ("libQt6Widgets.a","libQt6Gui.a","libQt6Core.a"))
        if not all(_ordinary(x) for x in libraries):raise ValueError("Qt6 Widgets/Gui/Core import libraries 不完整")
    return (internal,target_bin),libraries

def _build_argv(toolchain,language,files,work,quote_dirs=()):
    """Fixed compiler driver + fixed C/C++ files + fixed linker output.

    No CMake/qmake/make/moc/scripts, custom linker flags, linker scripts,
    response files, user-provided objects or library search paths.
    """
    prefixes,libraries=_link_tools(toolchain,language)
    suffixes={".c"} if language=="c" else {".cpp",".cc",".cxx"}
    translation_units=[name for name in files if PurePosixPath(name).suffix.lower() in suffixes]
    if not translation_units:raise ValueError("仅有头文件，不能完整编译链接可执行程序")
    argv=_argv(toolchain,language,translation_units,work,quote_dirs)
    argv.remove("-fsyntax-only")
    # The fixed -x language applies to sources. Reset to none before import
    # libraries so the driver will not interpret an archive as C++ text.
    first_source=len(argv)-len(translation_units)
    opts=["-O0","-g0","-fno-lto","-fuse-ld=bfd","-Wl,--no-insert-timestamp","-o","./"+ARTIFACT_NAME]
    for prefix in prefixes:opts+=["-B",str(prefix)+os.sep]
    argv[first_source:first_source]=opts
    if libraries:argv+=["-x","none",*map(str,libraries)]
    return argv

def _artifact(work,cancelled=lambda:False):
    """Confirm a real x64 Windows executable, not just exit code or a DLL."""
    path=work/ARTIFACT_NAME
    permissions.require_internal(path)
    if not _ordinary(path) or not path.is_relative_to(work):
        raise ValueError("编译器未产生可信的普通 PE 文件")
    identity=path.stat();size=identity.st_size
    def same(st):
        return (stat.S_ISREG(st.st_mode) and st.st_nlink==1
                and (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns)==
                    (identity.st_dev,identity.st_ino,identity.st_size,identity.st_mtime_ns))
    if not 512<=size<=MAX_ARTIFACT:raise ValueError("PE 文件大小超出验证范围")
    sha=hashlib.sha256()
    with path.open("rb") as f:
        if not same(os.fstat(f.fileno())):raise ValueError("PE 文件身份在打开时发生变化")
        dos=f.read(64)
        if len(dos)!=64 or dos[:2]!=b"MZ":raise ValueError("编译结果不是 PE 可执行文件")
        pe_offset=struct.unpack_from("<I",dos,60)[0]
        if pe_offset<64 or pe_offset>size-24:raise ValueError("无效 PE 文件头偏移")
        f.seek(pe_offset)
        coff=f.read(24)
        if len(coff)!=24 or coff[:4]!=b"PE\x00\x00":raise ValueError("无效 PE 签名")
        machine,sections=struct.unpack_from("<HH",coff,4)
        optional_size,characteristics=struct.unpack_from("<HH",coff,20)
        if (machine!=0x8664 or not 1<=sections<=96 or not characteristics&2 or characteristics&0x2000
            or not 112<=optional_size<=4096 or pe_offset+24+optional_size+40*sections>size):
            raise ValueError("编译结果不是有效 x64 PE 可执行映像")
        optional=f.read(optional_size)
        if len(optional)!=optional_size or struct.unpack_from("<H",optional)[0]!=0x20B:
            raise ValueError("编译结果缺少 PE32+ 可选头")
        entry=struct.unpack_from("<I",optional,16)[0]
        if not entry:raise ValueError("PE 可执行映像入口无效")
        valid_entry=False
        for _ in range(sections):
            section=f.read(40)
            if len(section)!=40:raise ValueError("PE 节表不完整")
            virtual_size,rva,raw_size,raw_ptr=struct.unpack_from("<IIII",section,8)
            flags=struct.unpack_from("<I",section,36)[0]
            if raw_size and (raw_ptr==0 or raw_ptr+raw_size>size):raise ValueError("PE 节数据超出文件范围")
            if rva<=entry<rva+max(virtual_size,raw_size) and flags&0x20000000:valid_entry=True
        if not valid_entry:raise ValueError("PE 入口不在可执行节内")
        f.seek(0)
        while True:
            if cancelled():return None
            chunk=f.read(1024*1024)
            if not chunk:break
            sha.update(chunk)
        if not same(os.fstat(f.fileno())):raise ValueError("PE 文件读取期间发生变化")
    if not _ordinary(path) or not same(path.stat()):raise ValueError("PE 文件验证期间发生变化")
    return sha.hexdigest(),size

# Windows Job Object owns only the spawned driver + its compiler children.
# Launch suspended, assign before any source parsing/child creation, then
# resume that process's sole initial thread. Fail closed if containment fails.
class _BasicLimit(ctypes.Structure):
    _fields_=[("PerProcessUserTimeLimit",ctypes.c_int64),("PerJobUserTimeLimit",ctypes.c_int64),
              ("LimitFlags",wintypes.DWORD),("MinimumWorkingSetSize",ctypes.c_size_t),
              ("MaximumWorkingSetSize",ctypes.c_size_t),("ActiveProcessLimit",wintypes.DWORD),
              ("Affinity",ctypes.c_size_t),("PriorityClass",wintypes.DWORD),("SchedulingClass",wintypes.DWORD)]
class _IoCounters(ctypes.Structure):
    _fields_=[(name,ctypes.c_uint64) for name in ("ReadOperationCount","WriteOperationCount","OtherOperationCount","ReadTransferCount","WriteTransferCount","OtherTransferCount")]
class _ExtendedLimit(ctypes.Structure):
    _fields_=[("BasicLimitInformation",_BasicLimit),("IoInfo",_IoCounters),
              ("ProcessMemoryLimit",ctypes.c_size_t),("JobMemoryLimit",ctypes.c_size_t),
              ("PeakProcessMemoryUsed",ctypes.c_size_t),("PeakJobMemoryUsed",ctypes.c_size_t)]
class _ThreadEntry(ctypes.Structure):
    _fields_=[("dwSize",wintypes.DWORD),("cntUsage",wintypes.DWORD),
              ("th32ThreadID",wintypes.DWORD),("th32OwnerProcessID",wintypes.DWORD),
              ("tpBasePri",wintypes.LONG),("tpDeltaPri",wintypes.LONG),("dwFlags",wintypes.DWORD)]
def _kernel():
    k=ctypes.WinDLL("kernel32",use_last_error=True)
    signatures={
        "CreateJobObjectW":([ctypes.c_void_p,wintypes.LPCWSTR],wintypes.HANDLE),
        "SetInformationJobObject":([wintypes.HANDLE,ctypes.c_int,ctypes.c_void_p,wintypes.DWORD],wintypes.BOOL),
        "AssignProcessToJobObject":([wintypes.HANDLE,wintypes.HANDLE],wintypes.BOOL),
        "CloseHandle":([wintypes.HANDLE],wintypes.BOOL),
        "CreateToolhelp32Snapshot":([wintypes.DWORD,wintypes.DWORD],wintypes.HANDLE),
        "Thread32First":([wintypes.HANDLE,ctypes.POINTER(_ThreadEntry)],wintypes.BOOL),
        "Thread32Next":([wintypes.HANDLE,ctypes.POINTER(_ThreadEntry)],wintypes.BOOL),
        "OpenThread":([wintypes.DWORD,wintypes.BOOL,wintypes.DWORD],wintypes.HANDLE),
        "ResumeThread":([wintypes.HANDLE],wintypes.DWORD),
    }
    for name,(args,restype) in signatures.items():
        fn=getattr(k,name);fn.argtypes=args;fn.restype=restype
    return k
def _resume(k,pid):
    snap=k.CreateToolhelp32Snapshot(4,0)
    if snap is None or snap==ctypes.c_void_p(-1).value:raise OSError("无法检查隔离编译器线程")
    ids=[]
    try:
        row=_ThreadEntry();row.dwSize=ctypes.sizeof(row)
        ok=k.Thread32First(snap,ctypes.byref(row))
        while ok:
            if row.th32OwnerProcessID==pid:ids.append(row.th32ThreadID)
            row.dwSize=ctypes.sizeof(row);ok=k.Thread32Next(snap,ctypes.byref(row))
    finally:k.CloseHandle(snap)
    if len(ids)!=1:raise OSError("无法确认挂起编译器的唯一初始线程")
    thread=k.OpenThread(2,False,ids[0])
    if not thread:raise OSError("无法恢复隔离编译器")
    try:
        if k.ResumeThread(thread)!=1:raise OSError("编译器线程挂起状态不可信")
    finally:k.CloseHandle(thread)
def _workspace_bounded(work):
    """Poll private build temp usage; refuse links or unexpectedly large output."""
    total=0;count=0
    try:
        for current,dirs,files in os.walk(work,followlinks=False):
            for name in dirs+files:
                count+=1
                if count>128:return False
                try:meta=(Path(current)/name).lstat()
                except FileNotFoundError:continue  # compiler may replace its own temp
                if stat.S_ISLNK(meta.st_mode) or getattr(meta,"st_file_attributes",0)&0x400:return False
                if stat.S_ISREG(meta.st_mode):
                    if meta.st_nlink!=1:return False
                    total+=meta.st_size
                    if total>MAX_WORKSPACE:return False
                elif not stat.S_ISDIR(meta.st_mode):return False
    except OSError:return False
    return True

def _run(argv,work,toolchain,timeout,cancelled):
    """Returns (exit_code, reason). An uncontained process never resumes."""
    if cancelled():return None,"cancelled"
    k=_kernel();job=k.CreateJobObjectW(None,None);proc=None
    if not job:raise OSError("无法创建编译验证隔离 Job")
    log=work/".compiler-diagnostics"
    try:
        limits=_ExtendedLimit()
        limits.BasicLimitInformation.LimitFlags=0x2000|0x200|8
        limits.BasicLimitInformation.ActiveProcessLimit=4
        limits.JobMemoryLimit=1024**3
        if not k.SetInformationJobObject(job,9,ctypes.byref(limits),ctypes.sizeof(limits)):
            raise OSError("无法配置编译验证资源限制")
        with log.open("xb") as stderr:
            proc=subprocess.Popen(argv,cwd=str(work),env=_env(work,toolchain),shell=False,
                                  stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=stderr,
                                  creationflags=0x00000004|0x08000000,close_fds=True)
            if not k.AssignProcessToJobObject(job,int(proc._handle)):
                raise OSError("无法隔离编译器进程；未执行")
            if cancelled():return None,"cancelled"
            started=time.monotonic();_resume(k,proc.pid)
            while True:
                if cancelled():return None,"cancelled"
                if not _workspace_bounded(work):return None,"resource"
                code=proc.poll()
                if code is not None:return code,"exited"
                if time.monotonic()-started>=timeout:return None,"timeout"
                time.sleep(.05)
    finally:
        # Kill-on-close terminates all contained compiler descendants, even if
        # the driver has already exited. If assignment failed, it is suspended.
        k.CloseHandle(job)
        if proc is not None:
            if proc.poll() is None:
                try:proc.terminate()
                except OSError:pass
            try:proc.wait(timeout=3)
            except (OSError,subprocess.TimeoutExpired):pass
def _read_diagnostics(work,toolchain):
    log=work/".compiler-diagnostics"
    try:
        with log.open("rb") as f:raw=f.read(MAX_DIAGNOSTIC)
    except OSError:return ()
    message=raw.decode("utf-8",errors="replace")
    for old,new in ((str(work),"<验证临时目录>"),(str(toolchain.root),"<MinGW>"),
                    (str(toolchain.qt_root) if toolchain.qt_root else "","<Qt SDK>")):
        if old:
            for variant in {old,old.replace("\\","/")}:
                message=re.sub(re.escape(variant),lambda _:new,message,flags=re.I)
    return tuple(line.strip()[:300] for line in message.splitlines() if line.strip())[:12]

def validate(language,content,*,manifest=None,cancelled=lambda:False,timeout=20.0,allow_compiler=False,build=False):
    """Validate in memory or an isolated installation-owned temp directory.

    Compiler calls require an affirmative verification-stage decision from the
    caller. Syntax verification and native compile/link verification are
    different levels; neither executes generated code or validates behavior.
    A native artifact is hashed in the isolated directory and then cleaned.
    """
    if cancelled():return Verification("cancelled","static_only",("验证已取消",))
    try:content=_check_manifest(language,content,manifest)
    except (ValueError,TypeError,UnicodeError) as exc:return _failed(str(exc))
    if language=="python":
        for name,source in content.items():
            if PurePosixPath(name).suffix.lower()!=".py":continue
            if cancelled():return Verification("cancelled","python_syntax",("验证已取消",))
            try:compile(source,name,"exec",dont_inherit=True,optimize=0)
            except (SyntaxError,ValueError,MemoryError,RecursionError) as exc:return _failed(f"{name}: {str(exc)[:300]}","python_syntax")
        if cancelled():return Verification("cancelled","python_syntax",("验证已取消",))
        if build:
            return Verification("unavailable","python_syntax",("Python 语法已通过；未发现已验证的独立运行隔离环境，不运行生成程序或测试",),"Python compile")
        return Verification("verified","python_syntax",("全部 Python 文件通过语法编译；未执行代码、导入模块或运行测试",),"Python compile")
    headers={name for name in content if PurePosixPath(name).suffix.lower() in (".h",".hpp",".hh",".hxx")}
    files=sorted(name for name in content if PurePosixPath(name).suffix.lower() in (".c",".cpp",".cc",".cxx",".h",".hpp",".hh",".hxx"))
    quote_dirs=tuple(sorted({"."}|{str(PurePosixPath(name).parent) for name in headers}))
    allowed=C_HEADERS if language=="c" else CPP_HEADERS|(QT_HEADERS if language=="qt_cpp" else frozenset())
    used=[]
    for name in files:
        if cancelled():return Verification("cancelled","static_only",("验证已取消",))
        try:used.extend(_preprocessor(content[name],headers,allowed,name,quote_dirs,build=build))
        except ValueError as exc:return _failed(f"{name}: {exc}")
    level="native_build" if build else "compiler_syntax"
    action="完整编译链接" if build else "语法验证"
    if not allow_compiler:
        return _unavailable("安全预处理检查完成；尚未授权启动本地编译器，未完成实际"+action)
    try:
        timeout=float(timeout)
        if not 0<timeout<=45:raise ValueError("编译验证超时必须在 0–45 秒范围内")
        chain=_discover(language)
        if not chain:return _unavailable("未找到受信任的本地 Qt MinGW 编译器/匹配 Qt SDK；不尝试未知工具链、不下载，未实际编译验证")
        for header in set(used):
            if not any(_ordinary(inc/header) for inc in chain.includes):
                return _unavailable("本地可信工具链缺少已允许的头文件："+header)
        if cancelled():return Verification("cancelled","static_only",("验证已取消",))
        base=_temp_base()
        with tempfile.TemporaryDirectory(prefix="dev-verify-",dir=base) as folder:
            work=Path(folder)
            permissions.require_internal(work)
            if not _ordinary(work,directory=True):raise ValueError("隔离临时目录不可信")
            for name in files:
                if cancelled():return Verification("cancelled","static_only",("验证已取消",))
                dest=work.joinpath(*PurePosixPath(name).parts);permissions.require_internal(dest)
                if not dest.is_relative_to(work):raise ValueError("源码路径超出验证临时目录")
                dest.parent.mkdir(parents=True,exist_ok=True)
                if not _ordinary(dest.parent,directory=True):raise ValueError("源码父目录不可信")
                with dest.open("xb") as f:f.write(content[name].encode("utf-8"))
            argv=_build_argv(chain,language,files,work,quote_dirs) if build else _argv(chain,language,files,work,quote_dirs)
            code,reason=_run(argv,work,chain,timeout,cancelled)
            if reason=="cancelled":return Verification("cancelled",level,("已取消并终止本次隔离编译器",))
            if reason=="timeout":return _unavailable(action+"超时，已终止隔离编译器；未判定通过",level)
            if reason=="resource":return _unavailable(action+"临时输出超出资源或路径限制，已终止隔离编译器；未判定通过",level)
            diagnostics=_read_diagnostics(work,chain)
            tool="Qt MinGW "+("GCC" if language=="c" else "G++")+(" compile/link" if build else " -fsyntax-only")
            if code==0:
                if not build:return Verification("verified","compiler_syntax",("全部源文件和头文件通过语法检查；未链接、未运行代码，未执行 CMake/qmake/moc",),tool)
                identity=_artifact(work,cancelled)
                if identity is None:return Verification("cancelled",level,("编译链接已结束，但产物核验已取消",),tool)
                digest,size=identity
                result=Verification("verified",level,("指定 C/C++ 翻译单元完成实际编译链接，并校验 x64 PE 可执行文件及 SHA256；临时产物仅用于验证，不执行、不保留，未运行 CMake/qmake/moc 或测试",),tool,digest,size)
            elif diagnostics and any("error:" in x.lower() or "undefined reference" in x.lower() for x in diagnostics) and not any("internal compiler error" in x.lower() for x in diagnostics):
                result=Verification("failed",level,diagnostics,tool)
            else:result=Verification("unavailable",level,diagnostics or ("编译器退出异常，未判定通过",),tool)
        # TemporaryDirectory completed cleanup successfully before reporting.
        return result
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:
        return _unavailable("无法安全完成本地编译验证："+str(exc)[:250],level)
