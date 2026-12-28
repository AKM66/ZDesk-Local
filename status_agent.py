"""Read-only live task-status observations. Never generates progress using a language model."""
import re
import screen_local as screen

TOPIC=re.compile(r"日常|每日|委托|每日实训|每日任务|任务进度|签到|daily|commission|challenge|quest progress|training progress",re.I)
DAILY=re.compile(r"日常|每日|委托|签到|daily|commission",re.I)
CHECK=re.compile(r"查(?:看|询|一下|下)?|看(?:一下|下|看)?|检查|是否|完成[没了吗]|完成了?没有|还有|剩余|进度|状态|check|status|progress|whether",re.I)
STATUS=re.compile(r"未完成|尚未完成|待完成|进行中|已完成|全部完成|完成成功|已领取|未领取|已签到|未签到|incomplete|not completed|completed|in progress|remaining|claimed|unclaimed",re.I)
FRACTION=re.compile(r"(?<![\d/])([0-9]{1,4})\s*[/／]\s*([0-9]{1,4})(?![\d/])")
MUTATE=re.compile(r"领取|领取奖励|确认|提交|开始|挑战|完成|购买|支付|兑换|签到|结算|领取全部|claim|submit|confirm|start|finish|complete|buy|pay|redeem|reward|sign.?in",re.I)
NAV=re.compile(r"^(?:日常|每日|日常任务|每日任务|任务|任务列表|任务日志|任务界面|任务进度|委托|委托列表|每日委托|每日实训|日常实训|实训|指南|指引|活动|活动列表|活动界面|活动记录|查看|详情|进度|记录|返回|主页|菜单|daily|daily task|daily tasks|daily training|training|commissions?|daily commissions?|quest|quests|quest log|task|tasks|task list|progress|journal|menu|home|back|view|details)$",re.I)

def requested(text):
    s=str(text)
    return bool(TOPIC.search(s) and CHECK.search(s)) and not bool(re.search(r"^(?:怎么|如何|为什么|什么|解释|介绍|不要|别|只回答)",s))

def safe_label(text):
    s=str(text).strip()
    return bool(NAV.fullmatch(s) and not MUTATE.search(s))

def _status(text):
    label=str(text)
    # If numerator/denominator can't be interpreted, don't invent a value.
    fractions=[]
    for m in FRACTION.finditer(label):
        current,total=int(m[1]),int(m[2])
        if 0<total and 0<=current<=total:fractions.append((current,total))
    statuses=STATUS.findall(label)
    if len(fractions)==1:
        current,total=fractions[0]
        if statuses and (any(x in label for x in ("未完成","尚未完成","待完成","进行中")) and current==total or any(x in label for x in ("已完成","全部完成")) and current<total):
            return "可见状态冲突，需人工核对"
        return "未完成" if current<total else "已完成（该可见条目）"
    if len(fractions)>1:return "可见多个进度，不能合并判断"
    if statuses:return "画面显示："+statuses[0]
    return None

def _readable(t):
    return screen.trustworthy_observation(t) and (t.get("source")=="ocr" and t.get("role") in {"line","region","phrase"} or t.get("source")=="uia" and t.get("role") not in screen.INTERACTIVE)

def status_rows(targets,goal):
    """Literal observable evidence only, same-label rows or unique adjacent values.
    An isolated 2/3, regardless of model belief, proves nothing about a daily task.
    """
    labels=[t for t in targets if _readable(t) and str(t.get("text","")).strip() and len(t.get("rect",()))==4]
    topics=[t for t in labels if TOPIC.search(t["text"])]
    rows=[]
    seen=set()
    for t in topics:
        raw=t["text"].strip()
        if DAILY.search(goal) and not DAILY.search(raw):continue
        # When the user names a specific daily item, don't substitute unrelated ones.
        if "委托" in goal and "委托" not in raw and not re.search("commission",raw,re.I):continue
        if "签到" in goal and "签到" not in raw:continue
        status=_status(raw);evidence=[t]
        if not status:
            r=t["rect"];cy=(r[1]+r[3])/2;height=r[3]-r[1]
            values=[]
            for u in labels:
                if u is t or TOPIC.search(u["text"]):continue
                q=u["rect"];uy=(q[1]+q[3])/2
                if abs(uy-cy)>max(10,height*.55) or q[0]<r[2]-3 or q[0]-r[2]>max(160,height*12):continue
                rawvalue=u["text"].strip()
                # Only a value-shaped label on the same row; not an unrelated sentence.
                if not (FRACTION.fullmatch(rawvalue) or STATUS.fullmatch(rawvalue)):continue
                if _status(rawvalue) and not any(screen.rect_close(q,x["rect"]) for x in values):values.append(u)
            if len(values)!=1:continue
            value=values[0]
            # A neighboring value may belong to a different heading on the same row.
            q=value["rect"]
            if any(other is not t and other["rect"][0]>=r[2]-3 and other["rect"][2]<=q[0]+3 and abs((other["rect"][1]+other["rect"][3])/2-cy)<=max(10,height*.55) for other in topics):continue
            raw=raw+" | "+value["text"].strip();status=_status(raw);evidence.append(value)
        if not status:continue
        code=re.sub(r"\s+","",raw).casefold()
        if code in seen:continue
        seen.add(code);rows.append({"raw":raw,"status":status,"targets":evidence})
    # Conflicting OCR of the same physical row means no reliable assertion.
    result=[]
    for row in rows:
        if any(other is not row and screen.rect_close(row["targets"][0]["rect"],other["targets"][0]["rect"]) and row["status"]!=other["status"] for other in rows):continue
        result.append(row)
    # Region/phrase OCR can return overlapping fragments such as 每日委、
    # 每日委托 and 委托 for one heading. Keep the longest literal observation,
    # never present them as three or four separate tasks.
    dedup=[]
    for row in sorted(result,key=lambda r:len(r["raw"]),reverse=True):
        a=row["targets"][0]["rect"];label=screen.canonical(row["targets"][0]["text"])
        duplicate=False
        for old in dedup:
            b=old["targets"][0]["rect"];other=screen.canonical(old["targets"][0]["text"])
            overlap=max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))
            smallest=min((a[2]-a[0])*(a[3]-a[1]),(b[2]-b[0])*(b[3]-b[1]))
            if smallest and overlap/smallest>=.65 and row["status"]==old["status"] and (label in other or other in label):
                duplicate=True;break
        if not duplicate:dedup.append(row)
    return dedup[:6]

def report(rows):
    if not rows:return "未找到可以核实的日常状态，不能判断完成情况。"
    return "已读取当前画面中的日常状态（仅限可见条目）：\n"+"\n".join("• 画面原文："+r["raw"]+"；"+r["status"] for r in rows)+"\n未显示的任务不推断。"

def same_rows(a,b):
    def key(rows):
        return sorted((re.sub(r"\s+","",r["raw"]).casefold(),r["status"]) for r in rows)
    return bool(a and b and key(a)==key(b))

def navigation_policy(action,targets):
    kind=action.get("action")
    if kind=="click" and safe_label(action.get("evidence",{}).get("text","")) and not action.get("manual_only"):
        hit=action["evidence"];label=screen.canonical(hit["text"])
        # A clipped OCR word inside a larger mutating button is not safe:
        # e.g. 任务 within 完成任务 or 每日 within 每日签到.
        cx=(hit["rect"][0]+hit["rect"][2])/2;cy=(hit["rect"][1]+hit["rect"][3])/2
        for other in targets:
            if other is hit or not MUTATE.search(other.get("text","")):continue
            q=other.get("rect",())
            if len(q)==4 and q[0]<=cx<=q[2] and q[1]<=cy<=q[3]:
                return {"action":"error","reason":"导航标签与会改变任务状态的控件重叠，已停止只读查询。"}
        matches=[t for t in targets if screen.canonical(t.get("text",""))==label and (t["source"]=="ocr" or t["source"]=="uia" and t.get("role") in screen.INTERACTIVE)]
        native=[t for t in matches if t["source"]=="uia"]
        matches=native or matches
        if matches and all(screen.rect_close(t["rect"],hit["rect"]) for t in matches):return action
    if kind=="scroll" and action.get("evidence") and not action.get("manual_only"):return action
    # No unknown icon click, keyboard input or completion/reward button even if
    # model guesses a relevant action. Let the user navigate the ambiguous UI.
    return {"action":"error","reason":"只读查询没有找到安全、明确的查看入口；未操作任务或领取奖励。请打开日常页面后再查询。"}
