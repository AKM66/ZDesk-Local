"""Opt-in local-only synthetic canvas task with real OCR and model; no OS input."""
import argparse, random, tempfile, time
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import agent, screen_local as screen, visual_agent as v

GOAL="Complete the daily practice challenge and stop when it is completed."
PAGES=[
    ("Welcome",["Gallery","Daily tasks","Settings"],"Daily tasks"),
    ("Daily tasks",["Training mode","Gallery","Back"],"Training mode"),
    ("Training mode",["Start practice","Details","Back"],"Start practice"),
    ("Practice",["Finish practice","Details","Back"],"Finish practice"),
    ("Daily practice completed",["Home","Details","Gallery"],None),
]
def build(index,seed):
    title,buttons,wanted=PAGES[index]
    rng=random.Random(seed+index);units=buttons[:];rng.shuffle(units)
    img=Image.new("RGB",(880,560),"#18243e")
    draw=ImageDraw.Draw(img)
    font=ImageFont.truetype("C:/Windows/Fonts/arial.ttf",32)
    draw.text((40,30),title,font=font,fill="white")
    regions={}
    for pos,name in enumerate(units):
        x,y=90,130+pos*115
        draw.rounded_rectangle((x,y,790,y+75),14,fill="#36568c",outline="#94baff",width=2)
        draw.text((x+30,y+16),name,font=font,fill="white")
        regions[name]=(x,y,790,y+75)
    return img,regions,wanted

def run(seed,store):
    s=v.Session(GOAL,"synthetic-canvas.exe",path=store)
    began=time.perf_counter()
    for index in range(len(PAGES)):
        img,regions,wanted=build(index,seed);box=(0,0,*img.size)
        targets,errs,dt=screen.inspect_frame(0,img,box)
        state=s.state(targets,"new actual fixture screen")
        evidence=v.visible(targets,GOAL)
        candidate=v.completion_candidate(GOAL,evidence)
        result=({"action":"done","target":candidate["id"],"reason":"directly named positive terminal observation"} if candidate and s.dispatched else None) or s.cached_choice(state,targets) or agent.ask_visual_choice(GOAL,evidence,s.trace,s.failure_labels())
        if result.get("action") in ("vision","error"):
            targets,_,_=screen.augment_regions(img,box,targets)
            evidence=v.visible(targets,GOAL)
            enc,_=screen.vision_image(img,box,limit=960)
            result=agent.ask_visual_choice(GOAL,evidence,s.trace,[],image=enc)
        print(index,round(dt,2),[x["label"] for x in evidence],{k:x for k,x in result.items() if not k.startswith("_")},flush=True)
        if wanted is None:
            assert result.get("action")=="done",result
            proof=next(x for x in evidence if x["id"]==result["target"])
            assert v.completion_proof(proof),proof
            fresh,_regions,_=build(index,seed)
            fresh_targets,_,_=screen.inspect_frame(0,fresh,box)
            fresh_proof=v.fresh_completion_proof(proof,targets,fresh_targets)
            assert fresh_proof
            verified={"verified":True,"proof":fresh_proof["id"]} if v.strict_terminal_match(GOAL,fresh_proof) else agent.ask_visual_choice(GOAL,v.visible(fresh_targets,GOAL),(),(),proof=fresh_proof["id"])
            print("PROOF",fresh_proof,verified,flush=True)
            assert verified=={"verified":True,"proof":fresh_proof["id"]},verified
            learned=s.done(verified=True)
            print("PASS",round(time.perf_counter()-began,2),"seconds, cached",s.cached,"learned",learned,flush=True)
            return s.cached
        assert result["action"]=="click",result
        action=v.action_policy(result,targets,box,GOAL)
        assert not action.get("manual_only"),action
        x,y=action["x"],action["y"];r=regions[wanted]
        assert r[0]<=x<=r[2] and r[1]<=y<=r[3],(wanted,action)
        s.record(action)
if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("--seed",type=int,default=42);args=parser.parse_args()
    with tempfile.TemporaryDirectory() as d:
        store=Path(d)/"skills.json"
        assert run(args.seed,store)==0
        assert run(args.seed+100,store)==2  # start/finish require fresh planning
