"""Ground an in-app lookup in the live control tree, independent of application."""
import re
import screen_local as screen


def query(goal):
    match=re.fullmatch(r"(?:请|帮我)?(?:搜索|搜一下|搜)\s*[“《\"]?([^”》\"，,；;\r\n]{1,80}?)[”》\"]?",goal.strip())
    if match and not re.search(r"然后|接着|并且|再播放|再点击",match[1]):return match[1].strip()


def browser_chrome_field(row):
    identity=" ".join(str(row.get(k,"")) for k in ("class_name","automation_id","native_name"))
    return row.get("editable") and bool(re.search(r"omnibox|urlbar|address bar|地址栏|地址和搜索栏",identity,re.I))

def search_field(target):
    label=" ".join(str(target.get(k,"")) for k in ("text","native_name","automation_id","class_name"))
    return (target.get("source")=="uia" and target.get("role")=="Edit" and target.get("runtime_id")
            and screen.trustworthy_observation(target) and re.search(r"搜索|查找|search|query",label,re.I))


def result_evidence(rows,term):
    # A query echoed in its own editor or by an autocomplete popup is insufficient.
    # A generic result heading can be stale. Require either a query-specific
    # heading or a native search field whose actual value matches the request.
    # Never use the editor itself as completion evidence.
    query=screen.canonical(term)
    current_query=any(search_field(r) and r.get("value_known") and
                      screen.canonical(r.get("value",""))==query for r in rows)
    heading=next((r for r in rows if screen.trustworthy_observation(r) and
                  re.search(r"搜索结果|查询结果|search results",r.get("text",""),re.I) and
                  (current_query or query in screen.canonical(r.get("text","")))),None)

    for row in rows:
        if (heading and row.get("source")=="uia" and row.get("role") in ("ListItem","DataItem","Hyperlink")
                and screen.trustworthy_observation(row) and query in screen.canonical(row.get("text",""))
                and row["id"]!=heading["id"] and not screen.overlapping_rect(row["rect"],heading["rect"])):
            return row
    # Custom-drawn lists may expose no UIA items. Require a separate result
    # below an explicit query-specific heading, not text echoed in the editor.
    headings=[r for r in rows if r.get("source")=="ocr" and screen.trustworthy_observation(r)
              and query in screen.canonical(r.get("text",""))
              and re.search(r"搜索结果|查询结果|searchresults",screen.canonical(r.get("text","")),re.I)]
    for title in headings:
        for row in rows:
            if (row.get("source")=="ocr" and screen.trustworthy_observation(row)
                    and screen.canonical(row.get("text",""))==screen.canonical(term)
                    and row["rect"][1]>=title["rect"][3]):
                return row
    return None


def grounded_next(rows,term,*,web_page=False):
    """Use a native search affordance only when unambiguous and observable.
    The shared controller still validates the action and re-observes before dispatch.
    Other layouts, custom-rendered fields, nonempty unrelated values and ambiguous
    controls fall back to model-driven exploration without destructive clearing."""
    if not term or not isinstance(term,str):return None
    # visual_focus is created ONLY by the guarded runtime after the clicked
    # search control and a blinking caret or exact OCR query are verified.
    # It is never supplied by the model. Do not auto-click a visual pseudo-field.
    fields=[r for r in rows if (search_field(r) or
            (r.get("source")=="visual_focus" and r.get("focused") and
             r.get("role")=="Edit" and screen.trustworthy_observation(r))) and
            r.get("editable") and not browser_chrome_field(r) and not r.get("clipped")]
    field=screen.unique_observed_control(fields)
    if not field:return None
    if web_page and not field.get("focused") and not field.get("value_known"):
        return {"action":"click","target":field["id"],"reason":"聚焦页面内搜索框后读取真实值"}
    if not field.get("value_known"):return None
    value=field.get("value")
    if not isinstance(value,str):return None
    if not value:
        if field.get("focused"):
            return {"action":"type","target":field["id"],"text":term,"reason":"唯一真实搜索编辑框已聚焦且回读为空"}
        return {"action":"click","target":field["id"],"reason":"定位唯一真实搜索编辑框"}
    if field.get("focused") and screen.canonical(value)==screen.canonical(term):
        return {"action":"key","target":field["id"],"key":"enter","reason":"输入框实际回读与用户搜索词一致"}
    return None
