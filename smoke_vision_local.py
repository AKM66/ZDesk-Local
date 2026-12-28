"""Opt-in real Windows WinRT OCR on an in-memory generated image; no GUI input."""
import time
from PIL import Image,ImageDraw,ImageFont
import screen_local as s,visual_agent as v

def main():
    im=Image.new("RGB",(900,680),"#17253d");d=ImageDraw.Draw(im)
    font=ImageFont.truetype("C:/Windows/Fonts/msyh.ttc",34)
    d.rounded_rectangle((60,130,385,205),12,fill="#315d91",outline="#abc9ff",width=3)
    d.text((95,145),"下一步",font=font,fill="white")
    d.rounded_rectangle((530,130,840,205),12,fill="#315d91",outline="#abc9ff",width=3)
    d.text((565,145),"Daily tasks",font=font,fill="white")
    d.rounded_rectangle((95,350,153,408),6,fill="#34506d")
    d.rectangle((111,376,137,382),fill="white");d.rectangle((121,366,127,392),fill="white")
    d.rounded_rectangle((690,350,748,408),6,fill="#34506d")
    d.ellipse((706,366,732,392),outline="white",width=5)
    start=time.perf_counter();box=(0,0,*im.size)
    targets,errors,seconds=s.inspect_frame(0,im,box)
    assert not errors,errors
    print("Full OCR",round(seconds,2),"seconds",len(targets),"observations")
    if not any(s.canonical(x["text"])=="下一步" for x in targets):
        targets,errors,seconds=s.augment_regions(im,box,targets)
        print("Localized OCR",round(seconds,2),"seconds",len(targets),"observations")
        assert not errors,errors
    plan=s.exact_click("点击下一步",targets);assert plan,targets
    action=s.resolve_action(plan,targets,box)
    assert 60<action["x"]<385 and 130<action["y"]<205,action
    _,regions=v.mark_regions(im,box,targets)
    assert all(any(r["rect"][0]<=x<=r["rect"][2] and r["rect"][1]<=379<=r["rect"][3] for r in regions) for x in (124,719)),regions
    for region in regions:
        assert v.action_policy({"action":"click","target":region["id"],"reason":"icon"},regions,box,"click plus",True)["manual_only"]
    print("PASS",round(time.perf_counter()-start,2),"seconds; explicit Chinese target grounded; icons preview-only",len(regions))
def dense_borderless():
    """Real WinRT on four borderless labels, each in a different 1920x1080 tile."""
    im=Image.new("RGB",(1920,1080),"#242936");d=ImageDraw.Draw(im)
    font=ImageFont.truetype("C:/Windows/Fonts/msyh.ttc",16)
    labels=[((160,100),"Export results"),((1430,160),"下一步"),((140,860),"Local tools"),((1470,850),"模型设置")]
    for pos,label in labels:d.text(pos,label,font=font,fill="#f8f8f8")
    box=(0,0,*im.size)
    start=time.perf_counter()
    rows,errors,seconds=s.inspect_frame(0,im,box)
    assert not errors,errors
    merged,errors,seconds=s.augment_regions(im,box,rows)
    assert not errors,errors
    for (x,y),label in labels:
        matches=[r for r in merged if s.canonical(r["text"])==s.canonical(label) and abs(r["rect"][0]-x)<25 and abs(r["rect"][1]-y)<25]
        assert matches,label
    print("PASS dense borderless mixed labels",round(time.perf_counter()-start,2),"seconds; all four labels located")

if __name__=="__main__":main();dense_borderless()
