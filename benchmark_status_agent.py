"""Opt-in synthetic status frames using real local Windows OCR (no game launch or inputs)."""
from PIL import Image,ImageDraw,ImageFont
import screen_local as screen,status_agent as status
from time import perf_counter

def fixture(lines):
    im=Image.new("RGB",(1000,520),"#172336")
    d=ImageDraw.Draw(im);font=ImageFont.truetype("C:/Windows/Fonts/msyh.ttc",42)
    for i,(label,value) in enumerate(lines):
        y=70+i*110
        d.rounded_rectangle((50,y-20,950,y+70),radius=10,fill="#324967")
        d.text((80,y),label,font=font,fill="#ffffff")
        if value:d.text((650,y),value,font=font,fill="#ffffff")
    return im

def read(lines):
    im=fixture(lines);started=perf_counter()
    targets,errors,_=screen.inspect_frame(0,im,(0,0,*im.size))
    rows=status.status_rows(targets,"看看今天的日常完成了吗")
    print("OCR",[(t["text"],t["role"]) for t in targets if t["source"]=="ocr" and t["role"]=="line"],"time",round(perf_counter()-started,2),flush=True)
    print(status.report(rows),flush=True)
    return rows

if __name__=="__main__":
    a=read([("每日委托","2/3")])
    b=read([("每日委托","2/3")])
    assert status.same_rows(a,b) and "未完成" in a[0]["status"],(a,b)
    c=read([("每日委托","3/3")])
    assert c and "已完成" in c[0]["status"] and not status.same_rows(a,c),c
    d=read([("普通物品","2/3")])
    assert not d,d
    print("PASS: two consistent reads, real changed progress, unrelated number rejected")
