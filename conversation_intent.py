"""Ground local intent classification in literal arguments from the user's message."""
import re
import task_local as tasks
import general_local


def app_sequence(source):
    """Keep ordered user-authored steps whose normal executors can verify results."""
    if re.search(r"[“”‘’『』「」\"']",source):return ()
    parts=re.split(r"[，,；;]?\s*(?:然后|接着|之后|再)(?=\s*(?:打开|启动))",source)
    if not 2<=len(parts)<=5:return ()
    for part in parts:
        simple=re.fullmatch(r"(?:打开|启动)\s*([\w .-]{1,48})",part.strip())
        if simple and re.search(r"然后|接着|并|发送|删除|覆盖|输入|点击|保存|生成",simple[1]):return ()
        calc=re.fullmatch(r"打开计算器[，,]\s*(?:算一下|计算)\s*[0-9\s.+*/()%×÷乘除加减-]+",part.strip())
        if not calc and not (simple and (tasks.direct_request(part.strip()) or {}).get("kind") in ("open_builtin","open_installed")):return ()
    return tuple(p.strip() for p in parts)

SCHEMA={"type":"object","properties":{"kind":{"type":"string","enum":["chat","clarify","open","locate","calculate","screen","desktop","message"]},
        "app":{"type":"string"},"subject":{"type":"string"},"question":{"type":"string"},"recipient":{"type":"string"},"body":{"type":"string"}},
        "required":["kind","app","subject","question","recipient","body"],"additionalProperties":False}
PROMPT="""理解最后一句话。只有用户现在请你实际操作电脑时才选工具；讨论、假设、教程、问答选 chat。
message 是用户明确要求用微信向指定联系人发消息，recipient 和 body 必须逐字摘自原句，没指定正文就填空。不要把发消息缩成打开软件。open 仅打开一个应用；locate 查找界面控件；calculate 在计算器计算；screen 查看当前屏幕。
明确要求在一款软件或当前窗口执行多步界面任务，选 desktop，app 摘录软件原名，当前窗口用空字符串。
目标或对象缺失才选 clarify，question 写一句具体的澄清问题。
app 和 subject 逐字摘自最后一句。open 只填 app；calculate 的 subject 是完整算式；locate 的 subject 是控件名。
不许把复合任务缩减为打开应用。未用字段填空字符串。
例：“把某某调出来用一下”属于 open；“我想用计算器，替我算一下 27乘以14”属于 calculate，subject 是“27乘以14”。
重要：不要要求微信号、账号或额外信息。联系人昵称就是 recipient，用户实际要说的话就是 body。只要昵称和正文出现在用户原话即可选择 message。如果正文缺失但用户指定联系人，仍选择 message，body 留空，后续由独立权限和草稿确认机制处理。
示例：用户“帮我给小明在微信说晚上好” -> {"kind":"message","app":"","subject":"","question":"","recipient":"小明","body":"晚上好"}
用户“打开微信给李雷发消息” -> {"kind":"message","app":"","subject":"","question":"","recipient":"李雷","body":""}"""

def interpret(source,data):
    if not isinstance(data,dict):return None
    kind=data.get("kind")
    if re.search(r"不要|不用操作|别执行|不想|别打开|仅讨论|只回答|怎么|如何|假如|假设|如果|为什么",source):return None
    launch=re.fullmatch(r"(?:麻烦|请|帮我|请帮我)?(?:把|将)([\w .-]{1,50}?)(?:调出来|拉起来)(?:用一下|一下)?[。！!]?",source.strip())
    if launch:return "action","打开"+launch[1].strip()
    arithmetic=re.fullmatch(r"(?:我想用|请用|用)计算器[，, ]*(?:帮我|替我)?算(?:一下|算)?\s*([0-9\s.+*/()%×÷乘除加减去以-]+)[。！!]?",source.strip())
    if arithmetic:
        return "action","打开计算器，算一下"+arithmetic[1].replace("乘以","乘").replace("除以","除").replace("减去","减")
    if kind=="chat":return None
    if kind=="message":
        recipient=data.get("recipient","");body=data.get("body","")
        if not re.search(r"微信|wechat|weixin",source,re.I) or not re.search(r"发|发送|说|告诉|聊",source):return None
        if not isinstance(recipient,str) or not recipient or recipient not in source or len(recipient)>80 or not isinstance(body,str) or body not in source:return None
        import wechat_message_local as wm
        request="在微信给"+recipient+"发消息"+("："+body if body else "")
        parsed=wm.parse(request)
        return ("action",request) if parsed and not parsed.error else None
    app=data.get("app","");sub=data.get("subject","")
    if not all(isinstance(x,str) and x in source for x in (app,sub)):return None
    if app and not re.fullmatch(r"[\w .-]{1,50}",app):return None
    if kind=="clarify":
        question=data.get("question")
        return ("clarify",question[:160]) if isinstance(question,str) and question else None
    named,tail=general_local.split_app(source)
    if kind=="open" and app and not sub and not tail and not re.search(r"然后|接着|发送|删除|覆盖|保存|生成|并且|再帮",source):return "action","打开"+app
    if kind=="locate" and re.fullmatch(r"[\w .-]{1,60}",sub):
        return "action",("打开"+app+"，" if app else "在当前窗口")+"定位"+sub
    if kind=="calculate" and re.fullmatch(r"[0-9\s.+*/()%×÷乘除加减去以-]{3,100}",sub):
        return "action","打开计算器，算一下"+sub.replace("乘以","乘").replace("除以","除").replace("减去","减")
    if kind=="screen":return "screen",source
    if kind=="desktop" and (app or re.search(r"当前|这个窗口|这页|屏幕上",source)):
        if named and tail:
            if app!=named:return None
            return "action","自主操作：打开"+named+"，"+tail
        return "action","自主操作："+("打开"+app+"，" if app else "")+source
    return None
