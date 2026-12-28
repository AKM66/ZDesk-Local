"""Synthetic local geometry benchmark; no real user desktop, model or input."""
import sys,time,unittest
from PIL import Image,ImageDraw
import icon_local as icon
import screen_local as screen

def draw_symbol(d,x,y,kind,color,sz=16,width=2):
    r=sz//2
    if kind=="plus":
        d.line((x-r,y,x+r,y),fill=color,width=width);d.line((x,y-r,x,y+r),fill=color,width=width)
    elif kind=="x":
        d.line((x-r,y-r,x+r,y+r),fill=color,width=width);d.line((x-r,y+r,x+r,y-r),fill=color,width=width)
    elif kind=="menu":
        for q in (-r//2,0,r//2):d.line((x-r,y+q,x+r,y+q),fill=color,width=width)
    elif kind=="circle":d.ellipse((x-r,y-r,x+r,y+r),outline=color,width=width)
    elif kind=="magnify":
        d.ellipse((x-r,y-r,x+r//2,y+r//2),outline=color,width=width);d.line((x+r//3,y+r//3,x+r,y+r),fill=color,width=width)
    elif kind=="dots":
        for q in (-r,0,r):d.ellipse((x+q-1,y-1,x+q+1,y+1),fill=color)
    elif kind=="box":d.rectangle((x-r,y-r,x+r,y+r),outline=color,width=width)
    elif kind=="pause":
        for q in (-r//3,r//3):d.line((x+q,y-r,x+q,y+r),fill=color,width=width+1)
    return x-r-2,y-r-2,x+r+3,y+r+3

def fixture(size,items,bg):
    im=Image.new("RGB",size,bg);d=ImageDraw.Draw(im)
    return im,[draw_symbol(d,*p) for p in items]

def fixtures():
    return [
     fixture((2560,1440),[(100,40,"magnify","#cfdae6",16,2),(250,40,"menu","#576270",20,2),(600,45,"plus","#9daabb",14,1),(950,48,"dots","#d2d9e2",16,2),(1300,42,"box","#536070",18,2),(2200,38,"x","#607080",20,2)],"#303943"),
     fixture((1920,1080),[(80,200,"pause","#94aac1",24,2),(1800,200,"plus","#58636d",15,1),(80,900,"menu","#c0d0e0",16,1),(1800,900,"circle","#85949e",14,1),(1000,520,"x","#a5babf",18,2),(1400,760,"magnify","#717f8b",16,1)],"#343c45"),
     fixture((800,600),[(100,50,"plus","#a3a9b2",12,1),(121,50,"x","#a3a9b2",12,1),(143,50,"circle","#a3a9b2",12,1),(165,50,"menu","#a3a9b2",12,1),(187,50,"pause","#a3a9b2",12,1),(209,50,"magnify","#a3a9b2",12,1)],"#393f46")]

def matches(r,g):
    # A candidate must contain the marked target center, overlap at least
    # 40% of its expected physical bounding box, and not be a whole panel.
    x,y=(g[0]+g[2])/2,(g[1]+g[3])/2
    return r[0]<=x<=r[2] and r[1]<=y<=r[3] and icon._intersection(r,g)>=.4*icon._area(g) and icon._area(r)<=8*icon._area(g)

def score(rects,truth):
    # One-to-one matching, so duplicate fragments count against precision.
    used=set()
    for r in rects:
        options=[j for j,g in enumerate(truth) if j not in used and matches(r,g)]
        if options:used.add(max(options,key=lambda j:icon._intersection(r,truth[j])))
    return len(used),len(truth),len(rects)

class IconLocal(unittest.TestCase):
    def test_multiscale_recall_on_three_unlabeled_layouts(self):
        old=new=0
        for im,truth in fixtures():
            legacy=screen.glyph_regions(im,limit=24)
            proposed=icon.candidates(im,limit=24)
            a,_,_=score(legacy,truth);b,_,_=score([p["rect"] for p in proposed],truth)
            old+=a;new+=b
            self.assertEqual(b,len(truth),im.size)
            self.assertGreaterEqual(b,a)
            self.assertLessEqual(len(proposed),len(truth)+2)
        self.assertGreater(new,old)
    def test_actual_rect_and_preview_metadata(self):
        im,truth=fixtures()[1]
        proposed=icon.candidates(im)
        allowed={"compact_edge_shape","parallel_horizontal_strokes","parallel_vertical_strokes","aligned_small_components","horizontal_stroke","vertical_stroke"}
        for p in proposed:
            x,y,r,b=p["rect"]
            self.assertTrue(0<=x<r<=im.width and 0<=y<b<=im.height)
            self.assertTrue(p["preview_only"])
            self.assertIn(p["geometry_hint"],allowed)
            self.assertIn(p["scale_support"],(1,2))
            self.assertNotIn("label",p);self.assertNotIn("x",p);self.assertNotIn("y",p)
            self.assertTrue(any(lo<hi for lo,hi in im.crop(p["rect"]).getextrema()))
        self.assertTrue(any(p["origin"]=="compound_edge" and p["parts"]>=2 for p in proposed))
    def test_adjacent_nearby_icons_not_same_region(self):
        self.assertTrue(icon.same_region((10,10,28,28),(9,9,29,29)))
        self.assertFalse(icon.same_region((10,10,28,28),(22,10,40,28)))
        self.assertFalse(icon.same_region((10,10,28,28),(29,10,47,28)))
        im,truth=fixtures()[2]
        rects=[p["rect"] for p in icon.candidates(im)]
        self.assertEqual(score(rects,truth)[0],6)
    def test_exclude_readable_label_not_adjacent_icon(self):
        im=Image.new("RGB",(400,250),"#26303a");d=ImageDraw.Draw(im)
        d.text((100,100),"TEXT",fill="#ffffff")
        truth=draw_symbol(d,170,109,"plus","#ffffff",18,2)
        proposed=icon.candidates(im,exclude=[(92,92,153,132)])
        self.assertTrue(any(matches(p["rect"],truth) for p in proposed))
        self.assertTrue(all(icon._intersection(p["rect"],(92,92,153,132))<.62*icon._area(p["rect"]) for p in proposed))
    def test_flat_texture_bounded_and_empty(self):
        im=Image.new("RGB",(1920,1080),"#303030")
        self.assertEqual(icon.candidates(im),[])
        textured=Image.effect_noise((800,600),28).convert("RGB")
        self.assertLessEqual(len(icon.candidates(textured,limit=5)),5)
    def test_same_group_rect_matches_its_geometry(self):
        im=Image.new("RGB",(600,400),"#222831");d=ImageDraw.Draw(im)
        for yy in (152,164,176):d.line((280,yy,310,yy),fill="#c2d3e2",width=2)
        proposed=icon.candidates(im)
        groups=[p for p in proposed if p["geometry_hint"]=="parallel_horizontal_strokes"]
        self.assertTrue(groups)
        self.assertTrue(any(p["rect"][0]<=280 and p["rect"][2]>=310 and p["rect"][1]<=152 and p["rect"][3]>=176 and p["parts"]>=3 for p in groups))

def benchmark():
    totals=[0,0,0,0,0]
    for im,truth in fixtures():
        t=time.perf_counter();old=screen.glyph_regions(im,limit=24);old_t=time.perf_counter()-t
        t=time.perf_counter();new=icon.candidates(im,limit=24);new_t=time.perf_counter()-t
        a,n,p=score(old,truth);b,_,q=score([x["rect"] for x in new],truth)
        totals=[x+y for x,y in zip(totals,[a,b,n,p,q])]
        print(im.size,"legacy",a,n,p,round(old_t,3),"new",b,n,q,round(new_t,3))
    print("TOTAL old/new found, expected, old/new proposals:",totals)

if __name__=="__main__":
    if "--benchmark" in sys.argv:benchmark()
    else:unittest.main()
