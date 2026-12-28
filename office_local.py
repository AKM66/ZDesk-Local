"""Bounded, dependency-free OOXML/CSV operations. Never run macros or formulas."""
import file_permissions as permissions
import csv,io,json,math,re,zipfile,os,hashlib
from pathlib import Path
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

WORD_NS="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
SHEET_NS="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_NS="http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS="http://schemas.openxmlformats.org/package/2006/content-types"
TEXT_EXT={".txt",".md",".csv",".json",".log",".ini",".yaml",".yml",".py",".c",".h",".cpp",".html",".xml"}
SUPPORTED_READ=TEXT_EXT|{".docx",".xlsx"}
SUPPORTED_WRITE={".txt",".md",".docx",".xlsx",".csv"}
LIMIT=20000
MAX_XML=4*1024*1024

def _xml(z,name):
    info=z.getinfo(name)
    if info.file_size>MAX_XML:raise ValueError("文档 XML 过大，请先缩小范围")
    data=z.read(info)
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():raise ValueError("不允许 DTD 或外部实体")
    return ET.fromstring(data)

def _safe_zip(path):
    z=zipfile.ZipFile(path)
    if len(z.infolist())>500 or any(i.file_size>MAX_XML*4 for i in z.infolist()):
        z.close();raise ValueError("文件体积/复杂度超出读取限制")
    return z

def _limited(text):
    if len(text)>LIMIT:raise ValueError("文件内容超过 20000 字符；请先指定更小的范围")
    return text

def read_data(path):
    """Return actual text or structured rows; do not evaluate Excel formulas."""
    p=Path(path);ext=p.suffix.casefold()
    if not p.is_file() or ext not in SUPPORTED_READ:raise ValueError("不支持或不存在的文件")
    if ext==".docx":
        with _safe_zip(p) as z:
            root=_xml(z,"word/document.xml")
            paras=[]
            for item in root.iter(f"{{{WORD_NS}}}p"):
                parts=[]
                for child in item.iter():
                    if child.tag==f"{{{WORD_NS}}}t":parts.append(child.text or "")
                    elif child.tag==f"{{{WORD_NS}}}tab":parts.append("\t")
                    elif child.tag==f"{{{WORD_NS}}}br":parts.append("\n")
                paras.append("".join(parts))
            return {"text":_limited("\n".join(paras))}
    if ext==".xlsx":
        with _safe_zip(p) as z:
            shared=[]
            if "xl/sharedStrings.xml" in z.namelist():
                root=_xml(z,"xl/sharedStrings.xml")
                shared=["".join(t.text or "" for t in x.iter(f"{{{SHEET_NS}}}t")) for x in root.findall(f"{{{SHEET_NS}}}si")]
            names=sorted(n for n in z.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml",n))
            if not names or len(names)>12:raise ValueError("不支持空工作簿或超过 12 张工作表")
            sheets=[]
            for name in names:
                root=_xml(z,name)
                rows=[]
                for row in root.iter(f"{{{SHEET_NS}}}row"):
                    if len(rows)>=200:raise ValueError("工作表超过 200 行，请先缩小范围")
                    vals=[]
                    for cell in row.findall(f"{{{SHEET_NS}}}c"):
                        ref=cell.get("r",""); col=re.match(r"([A-Z]+)",ref)
                        index=0
                        if col:
                            for ch in col[1]:index=index*26+ord(ch)-64
                            index-=1
                        else:index=len(vals)
                        if not 0<=index<30:raise ValueError("工作表超过 30 列")
                        while len(vals)<=index:vals.append("")
                        v=cell.find(f"{{{SHEET_NS}}}v")
                        val=v.text if v is not None else ""
                        if cell.get("t")=="s":
                            val=shared[int(val)] if val and 0<=int(val)<len(shared) else ""
                        elif cell.get("t")=="inlineStr":
                            val="".join(t.text or "" for t in cell.iter(f"{{{SHEET_NS}}}t"))
                        elif cell.find(f"{{{SHEET_NS}}}f") is not None:
                            val="[公式缓存值] "+str(val or "")
                        vals[index]=val or ""
                    rows.append(vals)
                sheets.append({"sheet":Path(name).stem,"rows":rows})
            flat="\n".join(x["sheet"]+"\n"+"\n".join("\t".join(r) for r in x["rows"]) for x in sheets)
            return {"text":_limited(flat),"sheets":sheets}
    with p.open("rb") as f:data=f.read(80001)
    if len(data)>80000 or b"\0" in data:raise ValueError("文本文件过大或为二进制内容")
    try:text=data.decode("utf-8-sig")
    except UnicodeDecodeError:text=data.decode("gb18030",errors="strict")
    if ext==".csv":
        rows=list(csv.reader(io.StringIO(text)))
        if len(rows)>200 or any(len(row)>30 for row in rows):raise ValueError("CSV 超出 200 行/30 列上限")
        return {"text":_limited(text),"rows":rows}
    return {"text":_limited(text)}

def _clean(value):
    value=str(value)
    if len(value)>6000 or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]",value):raise ValueError("文档内容过长或含无效控制字符")
    return value

def validate_rows(rows):
    if not isinstance(rows,list) or not 1<=len(rows)<=200:raise ValueError("表格必须包含 1–200 行")
    for row in rows:
        if not isinstance(row,list) or not 1<=len(row)<=30:raise ValueError("每行须含 1–30 列")
        for cell in row:
            if not isinstance(cell,(str,int,float,bool)) and cell is not None:raise ValueError("只允许文字、数值与空单元格")
            if isinstance(cell,float) and not math.isfinite(cell):raise ValueError("不支持非有限数值")
            if isinstance(cell,str) and len(_clean(cell))>1000:raise ValueError("单元格过长")
    return rows

def _ct(main,mime,other=""):
    return f'<?xml version="1.0" encoding="UTF-8"?><Types xmlns="{CT_NS}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/{main}" ContentType="{mime}"/>{other}</Types>'

def _rels(target):
    return f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{PKG_NS}"><Relationship Id="rId1" Type="{REL_NS}/officeDocument" Target="{target}"/></Relationships>'

def _docx_parts(text):
    lines=text.split("\n")
    paragraphs=[]
    for line in lines:
        ln=escape(_clean(line));paragraphs.append(f'<w:p><w:r><w:t xml:space="preserve">{ln}</w:t></w:r></w:p>')
    document=f'<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="{WORD_NS}"><w:body>{"".join(paragraphs)}<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr></w:body></w:document>'
    return {"[Content_Types].xml":_ct("word/document.xml","application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"),"_rels/.rels":_rels("word/document.xml"),"word/document.xml":document}

def _col(n):
    word=""
    while n:n,r=divmod(n-1,26);word=chr(65+r)+word
    return word

def _xlsx_parts(rows):
    rows=validate_rows(rows)
    xmlrows=[]
    for ri,row in enumerate(rows,1):
        cells=[]
        for ci,value in enumerate(row,1):
            ref=f"{_col(ci)}{ri}"
            if type(value) in (int,float):
                cells.append(f'<c r="{ref}"><v>{value}</v></c>')
            elif type(value)==bool:
                cells.append(f'<c r="{ref}" t="b"><v>{int(value)}</v></c>')
            else:
                # Inline text prevents formula execution even for =, +, -, @ prefixes.
                txt=escape(_clean("" if value is None else value))
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{txt}</t></is></c>')
        xmlrows.append(f'<row r="{ri}">{"".join(cells)}</row>')
    workbook=f'<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="{SHEET_NS}" xmlns:r="{REL_NS}"><sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets></workbook>'
    rels=f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{PKG_NS}"><Relationship Id="rId1" Type="{REL_NS}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'
    sheet=f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{SHEET_NS}"><sheetData>{"".join(xmlrows)}</sheetData></worksheet>'
    other='<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
    return {"[Content_Types].xml":_ct("xl/workbook.xml","application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",other),"_rels/.rels":_rels("xl/workbook.xml"),"xl/workbook.xml":workbook,"xl/_rels/workbook.xml.rels":rels,"xl/worksheets/sheet1.xml":sheet}

def write_new(path,data,cancelled=lambda:False):
    """Generate entirely in memory; write once with exclusive creation; verify roundtrip."""
    p=Path(path);ext=p.suffix.casefold()
    if ext not in SUPPORTED_WRITE or not p.parent.is_dir():raise ValueError("只支持在已有目录新建 txt/md/docx/xlsx/csv")
    if p.exists():raise FileExistsError("目标已存在，未覆盖："+str(p))
    if ext in {".docx",".txt",".md"}:
        text=data.get("text")
        if not isinstance(text,str) or not text.strip() or len(text)>LIMIT:raise ValueError("无有效文档内容")
        text=_clean(text) if len(text)<=6000 else "\n".join(_clean(x) for x in text.splitlines())
        if ext==".docx":parts=_docx_parts(text)
        else:payload=text.encode("utf-8")
    else:
        rows=validate_rows(data.get("rows"))
        if ext==".xlsx":parts=_xlsx_parts(rows)
        else:
            # CSV is opened by spreadsheet applications; neutralize formula-like strings.
            buff=io.StringIO(newline="")
            writer=csv.writer(buff)
            for row in rows:writer.writerow([("'"+v if isinstance(v,str) and v.startswith(("=","+","-","@","\t","\r")) else v) for v in row])
            payload=buff.getvalue().encode("utf-8-sig")
    if ext in {".docx",".xlsx"}:
        buff=io.BytesIO()
        with zipfile.ZipFile(buff,"w",zipfile.ZIP_DEFLATED) as z:
            for name,content in parts.items():z.writestr(name,content.encode("utf-8"))
        payload=buff.getvalue()
    if cancelled():return None
    approved=permissions.require(p,"create")
    p=Path(approved.resolved)
    if cancelled():return None
    with p.open("xb") as f:
        f.write(payload);f.flush()
        created=os.fstat(f.fileno())
    if p.read_bytes()!=payload:raise RuntimeError("文件已创建，但字节校验不匹配")
    actual=read_data(p)
    if ext in {".docx",".txt",".md"} and actual["text"]!=text:raise RuntimeError("文档已创建，但内容回读不匹配")
    if ext==".xlsx":
        expected=[["" if x is None else str(int(x)) if type(x)==bool else str(x) for x in row] for row in rows]
        if actual["sheets"][0]["rows"]!=expected:raise RuntimeError("表格已创建，但单元格回读不匹配")
    final=p.stat()
    if (created.st_dev,created.st_ino)!=(final.st_dev,final.st_ino) or final.st_size!=len(payload):
        raise RuntimeError("文件在创建与回读之间被替换，未确认")
    return {"path":str(p),"bytes":len(payload),"verified":True,
            "sha256":hashlib.sha256(payload).hexdigest(),"identity":(int(created.st_dev),int(created.st_ino))}
