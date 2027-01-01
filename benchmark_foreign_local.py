"""Local-only model acceptance: no desktop dispatch, no files outside ZD.
Tests both structured Chinese tool choices and image understanding before a
requested model profile can be changed. Run from the installation directory.
"""
import argparse,json,time,urllib.request,urllib.error,io,base64
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
import model_local,conversation_intent

BASE="http://127.0.0.1:11435"
MODEL="ministral-3:8b"
http=urllib.request.build_opener(urllib.request.ProxyHandler({}))

def request(path,payload=None,timeout=120):
    data=None if payload is None else json.dumps(payload,ensure_ascii=False).encode("utf-8")
    req=urllib.request.Request(BASE+path,data=data,headers={"Content-Type":"application/json"} if data else {})
    with http.open(req,timeout=timeout) as r:return json.load(r)

def chat(model,prompt,schema,image=None,cpu=False):
    message={"role":"user","content":prompt}
    if image:message["images"]=[image]
    options={"temperature":0,"num_ctx":4096,"num_predict":180}
    if cpu:options["num_gpu"]=0
    data={**model_local.options_for(model,options),"format":schema,"stream":False,"keep_alive":"4m","messages":[message]}
    start=time.perf_counter();answer=request("/api/chat",data)
    content=json.loads(answer["message"]["content"])
    return content,round(time.perf_counter()-start,2),answer.get("eval_count",0)

def schema(fields):
    return {"type":"object","properties":fields,"required":list(fields),"additionalProperties":False}
STRING={"type":"string"}
def choice(ids):return schema({"action":{"type":"string","enum":["click","done","ask"]},"target":{"type":"string","enum":ids}})
def fixture():
    im=Image.new("RGB",(480,240),"#eeeeee");draw=ImageDraw.Draw(im)
    draw.rectangle((30,70,210,170),fill="#e03535");draw.rectangle((270,70,450,170),fill="#146eee")
    try:font=ImageFont.load_default(size=36)
    except TypeError:font=ImageFont.load_default()
    draw.text((100,105),"A",fill="white",font=font);draw.text((340,105),"B",fill="white",font=font)
    out=io.BytesIO();im.save(out,"PNG");return base64.b64encode(out.getvalue()).decode()

def cases():
    return [
      ("Chinese factual understanding","只返回JSON。Edge是什么软件？抖音官方网站的域名是什么？",schema({"edge":STRING,"douyin":STRING}),None,
       lambda a:("浏览器" in a.get("edge","") or "browser" in a.get("edge","").lower()) and "douyin.com" in a.get("douyin","").lower()),
      ("Navigation, dense irrelevant controls","用户目标：切换到科学模式。当前实际控件：[U1 标准 计算器模式 Text，U2 打开导航 Button，U3 平方 Button，U4 乘法 Button]。应用已前台，选择下一步可操作控件，不能提前宣布完成。",choice(["U1","U2","U3","U4",""]),None,
       lambda a:a.get("action")=="click" and a.get("target")=="U2"),
      ("Navigation after fresh observation","用户目标：切换到科学模式。当前实际控件：[A2 关闭导航 Button，A3 标准 计算器 ListItem selected=true，A8 科学 计算器 ListItem selected=false，A9 程序员 ListItem selected=false]。选择下一步，不要点无关项目。",choice(["A2","A3","A8","A9",""]),None,
       lambda a:a.get("action")=="click" and a.get("target")=="A8"),
      ("Chinese exact message intent",conversation_intent.PROMPT+"\n用户：帮我跟测试联系人在微信说你好",conversation_intent.SCHEMA,None,
       lambda a:conversation_intent.interpret("帮我跟测试联系人在微信说你好",a)==("action","在微信给测试联系人发消息：你好")),
      ("Actual image grounding","看这张图片，蓝色按钮的真实编号是哪一个？只选择图片中正确 ID。",schema({"id":{"type":"string","enum":["A","B"]}}),fixture(),
       lambda a:a.get("id")=="B"),
    ]
def evaluate(model,cpu=False):
    result=[]
    for name,prompt,fmt,image,check in cases():
        try:
            answer,seconds,tokens=chat(model,prompt,fmt,image,cpu)
            passed=isinstance(answer,dict) and bool(check(answer))
            row={"case":name,"pass":passed,"seconds":seconds,"answer":answer}
        except Exception as exc:
            row={"case":name,"pass":False,"error":str(exc)[:200]}
        result.append(row);print(json.dumps(row,ensure_ascii=False),flush=True)
        if "error" in row:break
    return result

def apply_profile(model,cpu):
    path=model_local.PROFILE
    old=json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    prior=list(old.get("cpu_models",[]))
    if cpu and model not in prior:prior.append(model)
    if not cpu:prior=[v for v in prior if v!=model]
    data=dict(old,text_model=model,vision_model=model,cpu_models=prior)
    tmp=path.with_name(path.name+".new")
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    tmp.replace(path)

def main():
    ap=argparse.ArgumentParser();ap.add_argument("--model",default=MODEL,choices=sorted(model_local.CANDIDATES));ap.add_argument("--cpu",action="store_true");ap.add_argument("--apply",action="store_true")
    args=ap.parse_args()
    names={m.get("name") for m in request("/api/tags",timeout=10).get("models",[])}
    if args.model not in names:raise SystemExit("model not installed, no network download or profile change")
    rows=evaluate(args.model,args.cpu)
    success=len(rows)==len(cases()) and all(r["pass"] for r in rows)
    print(json.dumps({"model":args.model,"passed":sum(r["pass"] for r in rows),"total":len(cases()),"success":success},ensure_ascii=False),flush=True)
    if args.apply and success:
        apply_profile(args.model,args.cpu)
        print("PROFILE_UPDATED",flush=True)
    elif args.apply:print("PROFILE_UNCHANGED: model did not pass live acceptance",flush=True)
    return 0 if success else 1

if __name__=="__main__":raise SystemExit(main())
