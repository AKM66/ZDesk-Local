"""Portable overlay appearance; persisted only in the installation state folder."""
from dataclasses import dataclass,asdict
from pathlib import Path
import json,os,re,stat,uuid
import file_permissions as permissions

DEFAULT_BG="#19222f"
DEFAULT_ACCENT="#8ad5ff"
DEFAULT_OPACITY=96
MIN_OPACITY=20
MAX_OPACITY=100
TRANSPARENT="#010203"

def rgb(value):
    if not isinstance(value,str) or not re.fullmatch(r"#[0-9a-fA-F]{6}",value):
        raise ValueError("颜色必须是 #RRGGBB 格式")
    if value.lower()==TRANSPARENT:raise ValueError("此颜色保留给透明边缘，请另选颜色")
    return tuple(int(value[i:i+2],16) for i in (1,3,5))

def hexcolor(parts):return "#"+"".join(f"{max(0,min(255,round(n))):02x}" for n in parts)
def blend(a,b,t):return hexcolor(tuple(x+(y-x)*t for x,y in zip(rgb(a),rgb(b))))
def luminance(color):
    r,g,b=(v/255 for v in rgb(color))
    def linear(v):return v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4
    return .2126*linear(r)+.7152*linear(g)+.0722*linear(b)
def ink(color):
    return "#101820" if luminance(color)>.179 else "#f6f9ff"
def readable(color,background,ratio=4.5):
    a,b=luminance(color),luminance(background)
    if (max(a,b)+.05)/(min(a,b)+.05)>=ratio:return color
    target=ink(background)
    for step in range(1,21):
        value=blend(color,target,step/20)
        a,b=luminance(value),luminance(background)
        if (max(a,b)+.05)/(min(a,b)+.05)>=ratio:return value
    return target

def clamp_position(x,y,width,height,screen_width,screen_height):
    return (max(0,min(int(x),max(0,int(screen_width)-max(1,int(width))))),
            max(0,min(int(y),max(0,int(screen_height)-max(1,int(height))))))

@dataclass(frozen=True)
class Appearance:
    x:int|None=None
    y:int|None=None
    background:str=DEFAULT_BG
    accent:str=DEFAULT_ACCENT
    opacity:int=DEFAULT_OPACITY
    def checked(self):
        if any(v is not None and (type(v) is not int or abs(v)>10**9) for v in (self.x,self.y)):
            raise ValueError("X、Y 必须为整数坐标")
        rgb(self.background);rgb(self.accent)
        if type(self.opacity) is not int or not MIN_OPACITY<=self.opacity<=MAX_OPACITY:
            raise ValueError("不透明度必须为 20% 至 100% 的整数")
        return Appearance(self.x,self.y,self.background.lower(),self.accent.lower(),self.opacity)

def config_path():return permissions.state_root()/"appearance.json"
def _safe(path):
    path=Path(path)
    if permissions.require_internal(path)!=path or path.is_symlink():
        raise permissions.FilePermissionError("外观设置路径不允许链接或重定向")
    if path.exists():
        st=path.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or getattr(st,"st_file_attributes",0)&0x400:
            raise permissions.FilePermissionError("外观设置不是普通独立文件")
    return path
def load(path=None):
    path=Path(path or config_path())
    try:
        _safe(path)
        if path.stat().st_size>4096:return Appearance()
        data=json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data,dict):return Appearance()
        return Appearance(**{k:data[k] for k in ("x","y","background","accent","opacity") if k in data}).checked()
    except (OSError,ValueError,TypeError):return Appearance()
def save(settings,path=None):
    settings=settings.checked()
    path=_safe(path or config_path())
    permissions.require_internal(path.parent);path.parent.mkdir(parents=True,exist_ok=True)
    temp=_safe(path.with_name(".appearance-"+uuid.uuid4().hex+".tmp"))
    try:
        with temp.open("x",encoding="utf-8") as f:json.dump(asdict(settings),f,ensure_ascii=False,indent=2)
        _safe(path);os.replace(temp,path)
    finally:
        if temp.exists():_safe(temp).unlink()
    return settings

class Palette:
    """Map the original glass palette to user background/accent, preserving contrast."""
    def __init__(self,settings=None):
        self.settings=(settings or Appearance()).checked()
        self.mapping={}
    def color(self,original):
        key=original.lower()
        if key in self.mapping:return self.mapping[key]
        b,a=self.settings.background,self.settings.accent
        if key==TRANSPARENT:return original
        if (b,a)==(DEFAULT_BG,DEFAULT_ACCENT):
            self.mapping[key]=key
            return original
        dark=ink(b)=="#f6f9ff"
        wash="#f6f9ff" if dark else "#101820"
        # Separate surface, text and decorative roles. Semantic warning colors
        # remain recognizable while their contrast follows the chosen surface.
        surfaces={
            "#19222f":b,"#273442":blend(b,wash,.10),"#31475b":blend(b,a,.22),
            "#202c3b":blend(b,wash,.055),"#35495b":blend(b,a,.18),
            "#415a70":blend(b,a,.28),"#263a4d":blend(b,wash,.13),
            "#30516b":blend(b,a,.28),"#283847":blend(b,wash,.09),
            "#425c74":blend(b,a,.28),"#4b6379":blend(b,a,.35),
            "#3b5368":blend(b,a,.24),"#4c718b":blend(b,a,.42),
            "#5b8299":blend(b,a,.52),"#647b90":blend(b,a,.60),
            "#658caf":blend(b,a,.55),"#37617e":blend(b,a,.36),
            "#3b657f":blend(b,a,.39),"#264c68":blend(b,a,.22),
            "#3c6980":blend(b,a,.42),"#285a64":blend(b,a,.30),
            "#395779":blend(b,a,.36)
        }
        accents={"#8ad5ff":readable(a,b),"#9adfff":a,"#82d6ff":a,
                 "#b5e6ff":blend(a,wash,.24),"#92bed1":blend(a,wash,.20),
                 "#c7edff":blend(a,wash,.45),"#72b2e0":blend(a,b,.12),
                 "#d7f6ff":blend(a,wash,.55)}
        texts={"#eff5fc":ink(b),"#e8f8ff":ink(b),"#e0f5ff":ink(blend(b,a,.22)),
               "#d9eaff":ink(b),"#f3f8ff":ink(blend(b,wash,.13)),
               "#ecfbff":ink(blend(b,a,.42)),"#103146":ink(a),"#102536":ink(a),
               "#9caec2":readable(blend(b,wash,.66),b),
               "#8699ad":readable(blend(b,wash,.61),b)}
        semantic={"#9dd6c4","#f5a2a8","#ffb0b5","#ffc881"}
        if key in surfaces:value=surfaces[key]
        elif key in accents:value=accents[key]
        elif key in texts:value=texts[key]
        elif key in semantic:value=readable(original,b)
        else:return original
        if value==TRANSPARENT:value="#020304"
        self.mapping[key]=value
        return value
    def recolor(self,current,previous):
        # Convert existing widget colors through their previous role; exact
        # original semantics are retained on each widget for repeated changes.
        if not isinstance(current,str):return current
        key=current.lower()
        original=next((k for k,v in previous.mapping.items() if v==key),key)
        return self.color(original)
