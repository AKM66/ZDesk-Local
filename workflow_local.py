"""Typed, bounded local work plans. Model output is content, never executable commands."""
from dataclasses import dataclass
from pathlib import Path
import csv,io,json,re
import office_local as office
import task_local as tasks

PATH_PATTERN=re.compile(r'[A-Za-z]:[\\/][^<>|*?\r\n“”"；，。]+?\.(?:docx|xlsx|txt|md|csv|json|log|ini|yaml|yml|py|c|h|cpp|html|xml)(?=$|[\s"”。，；,;]|(?:的|中|并|然后|总结|转换|转成|整理|到|为))',re.I)
SUMMARY=re.compile(r"总结|概括|分析|提取|整理|生成摘要|写摘要")
OUTPUT=re.compile(r"保存(?:为|到)?|输出(?:为|到)?|写入|生成|制作|创建|新建|整理成|转换为|转成")
FORBIDDEN=re.compile(r"覆盖|删除|发送|提交|上传|发布|支付|下载|运行脚本|执行命令|不要|别执行")
CREATE=re.compile(r"创建|新建|生成|制作|写一份|写一个|编写")
@dataclass(frozen=True)
class WorkPlan:
    mode:str
    source:str|None
    dest:str|None
    goal:str
    literal:str|None=None

def valid_path(raw,allowed):
    raw=raw.strip().strip('“”"')
    if not re.fullmatch(r"[A-Za-z]:[\\/][^<>|*?\r\n]+",raw):return None
    if ":" in raw[2:] or any(x in ("..",".") for x in re.split(r"[\\/]",raw[2:])):return None
    p=Path(raw)
    return str(p) if p.suffix.casefold() in allowed else None

def paths_in(goal):
    return [m[0].strip() for m in PATH_PATTERN.finditer(goal)]

def compile_request(goal):
    text=tasks.command_text(goal)
    if tasks.read_only_question(text) or FORBIDDEN.search(text) or not re.match(r"^(?:总结|概括|分析|提取|整理|生成|制作|创建|新建|写一份|写一个|编写|转换|转成|把|将|在桌面)",text):return None
    paths=paths_in(text)
    if not paths and re.search(r"在桌面|保存到桌面|存到桌面",text) and CREATE.search(text):
        m=re.search(r'(?:文件名(?:为|叫|是)?|名称(?:为|叫|是)?|命名为|名叫)[：:\s]*[“"]([^”"<>|*?\\/]{1,100}\.(?:docx|xlsx|txt|md|csv))[”"]',text,re.I)
        if m:
            candidate=Path.home()/"Desktop"/m[1]
            if candidate.parent.is_dir():paths=[str(candidate)]
    if len(paths)==2 and OUTPUT.search(text) and (SUMMARY.search(text) or re.search(r"转换|转成|转换成|转为",text)):
        src=valid_path(paths[0],office.SUPPORTED_READ);dst=valid_path(paths[1],office.SUPPORTED_WRITE)
        if not src or not dst or Path(src)==Path(dst):return None
        mode="convert" if re.search(r"转换|转成|转为",text) and not SUMMARY.search(text) else "transform"
        return WorkPlan(mode,src,dst,text)
    if len(paths)==1 and SUMMARY.search(text) and not OUTPUT.search(text):
        src=valid_path(paths[0],office.SUPPORTED_READ)
        if src:return WorkPlan("summarize",src,None,text)
    if len(paths)==1 and CREATE.search(text):
        dst=valid_path(paths[0],office.SUPPORTED_WRITE)
        if not dst:return None
        content=re.search(r'(?:内容为|内容是|内容[：:]|写入)\s*[“"](.{1,6000})[”"]$',text,re.S)
        if content:return WorkPlan("literal",None,dst,text,content[1])
        rest=text.replace(paths[0],"").strip("，,；; ")
        if len(rest)>=8:return WorkPlan("generate",None,dst,text)
    return None

def numeric_columns(rows):
    """Use numeric cells only for clear quantity/value columns and lossless lexemes."""
    if not rows:return rows
    heads=[str(x).strip() for x in rows[0]]
    numeric={i for i,h in enumerate(heads) if re.fullmatch(r"(?:数量|金额|价格|单价|总价|总计|合计|温度|湿度|重量|个数|次数|库存|时长)(?:[（(][^）)]{1,12}[）)])?",h)}
    result=[rows[0]]
    for row in rows[1:]:
        out=list(row)
        for i in numeric:
            if i>=len(out):continue
            val=out[i]
            if isinstance(val,str) and re.fullmatch(r"-?(?:0|[1-9]\d*)(?:\.\d+)?",val) and len(val.replace("-","").replace(".",""))<=14:
                parsed=float(val) if "." in val else int(val)
                if str(parsed)==val:out[i]=parsed
        result.append(out)
    return result

def _parse_rows(text):
    value=text.strip()
    fence=chr(96)*3
    if value.startswith(fence):
        value=re.sub("^"+fence+r"(?:json)?\s*|\s*"+fence+"$","",value,flags=re.I)
    obj=json.loads(value)
    if not isinstance(obj,dict) or set(obj)!={"rows"}:raise ValueError("表格结果必须为 rows JSON")
    return numeric_columns(office.validate_rows(obj["rows"]))

def _literal(plan):
    if Path(plan.dest).suffix.casefold() in {".xlsx",".csv"}:
        return {"rows":office.validate_rows(list(csv.reader(io.StringIO(plan.literal))))}
    return {"text":plan.literal}

def _convert(data,dest):
    is_sheet=Path(dest).suffix.casefold() in {".xlsx",".csv"}
    if is_sheet:
        if "rows" in data:return {"rows":numeric_columns(data["rows"])}
        if "sheets" in data:
            if len(data["sheets"])!=1:raise ValueError("多工作表无法无损转换成单表；请先指定一张工作表")
            return {"rows":data["sheets"][0]["rows"]}
        raise ValueError("源内容不是结构化表格；请使用“整理成”请求模型提取")
    return {"text":data["text"]}

def run(plan,generate,progress=lambda _:None,cancelled=lambda:False):
    if not isinstance(plan,WorkPlan):raise ValueError("计划无效")
    if cancelled():return ""
    if plan.dest:
        if not valid_path(plan.dest,office.SUPPORTED_WRITE):raise ValueError("目标路径不合法")
        if Path(plan.dest).exists():raise FileExistsError("目标文件已存在，未覆盖")
    source=None
    if plan.source:
        progress("1/3 正在读取明确指定的源文件")
        source=office.read_data(plan.source)
        if cancelled():return ""
    if plan.mode=="literal":data=_literal(plan)
    elif plan.mode=="convert":data=_convert(source,plan.dest)
    else:
        progress("2/3 本地模型正在整理内容")
        source_text=source["text"] if source else ""
        if len(source_text)>2800:
            chunks=[source_text[i:i+2400] for i in range(0,len(source_text),2400)]
            summaries=[]
            for i,chunk in enumerate(chunks,1):
                if cancelled():return ""
                progress("本地整理第 %d/%d 段"%(i,len(chunks)))
                summaries.append(generate("依据本段资料，保留要点、数字和限定条件。只输出简洁摘要。",chunk,False)[:650])
            source_text="\n".join(summaries)[:5000]
        sheet=bool(plan.dest and Path(plan.dest).suffix.casefold() in {".xlsx",".csv"})
        for attempt in range(2):
            if cancelled():return ""
            request=plan.goal
            for path in paths_in(request):
                request=request.replace(path,"【资料】" if plan.source and Path(path)==Path(plan.source) else "【目标文档】",1)
            request+="\n只产生所需正文或表格内容，不复述文件路径，不宣称已保存文件。"
            if attempt:request+="\n上次结果格式不合格，请只返回所需内容。"

            value=generate(request,source_text,sheet)
            if cancelled():return ""
            try:
                if not isinstance(value,str) or not value.strip():raise ValueError("模型未输出有效内容")
                if not sheet and plan.mode in {"transform","summarize"} and re.search(r"已(?:将.{0,50})?(?:保存|写入|创建|生成)(?:至|到|了|文件|文档)",value):
                    raise ValueError("输出包含不应出现在正文的执行状态说明")
                data={"rows":_parse_rows(value)} if sheet else {"text":value.strip()}
                break
            except (ValueError,TypeError):
                if attempt:raise ValueError("模型两次返回无效内容，未创建文件")
                progress("格式校验失败，正在修正一次（还没有写文件）")
    if cancelled():return ""
    if not plan.dest:return "本地分析完成：\n"+data["text"][:4000]
    progress("3/3 正在新建文件并回读验证")
    result=office.write_new(plan.dest,data,cancelled)
    if not result:return ""
    return "已完成本地工作流，已创建并回读核验：\n"+result["path"]+"\n文件大小：%d 字节；未覆盖原文件。"%result["bytes"]
