"""Bounded local icon-region proposals. Visual geometry only, never semantics.

Candidate rectangles come from actual contrast pixels in the supplied image.
They are not click authorizations, proof of intent, or named controls.
"""
import math
from PIL import Image,ImageChops,ImageFilter

MAX_CANDIDATES=48
MAX_COMPONENTS=1600

def _area(r):return max(0,r[2]-r[0])*max(0,r[3]-r[1])
def _intersection(a,b):
    return max(0,min(a[2],b[2])-max(a[0],b[0]))*max(0,min(a[3],b[3])-max(a[1],b[1]))
def _center(r):return ((r[0]+r[2])/2,(r[1]+r[3])/2)
def _union(a,b):return (min(a[0],b[0]),min(a[1],b[1]),max(a[2],b[2]),max(a[3],b[3]))

def same_region(a,b):
    """Scale-relative agreement, not fixed-distance guessing for adjacent icons."""
    ar,br=_area(a),_area(b)
    if not ar or not br:return False
    overlap=_intersection(a,b)
    if overlap/min(ar,br)<.74 or min(ar,br)/max(ar,br)<.30:return False
    ax,ay=_center(a);bx,by=_center(b)
    wa,ha=a[2]-a[0],a[3]-a[1];wb,hb=b[2]-b[0],b[3]-b[1]
    return abs(ax-bx)<=max(3,.32*min(wa,wb)) and abs(ay-by)<=max(3,.32*min(ha,hb))

def _edge_map(image):
    bands=image.convert("RGB").split()
    maps=[ImageChops.difference(b.filter(ImageFilter.MaxFilter(3)),b.filter(ImageFilter.MinFilter(3))) for b in bands]
    return ImageChops.lighter(ImageChops.lighter(maps[0],maps[1]),maps[2])

def _components(image,size,threshold):
    small=image.copy();small.thumbnail(size,Image.Resampling.LANCZOS)
    w,h=small.size
    if min(w,h)<5:return []
    sx,sy=image.width/w,image.height/h
    edge=_edge_map(small);strength=edge.tobytes()
    # On textured canvases a low cutoff can turn the entire scene into one
    # expensive connected component. Adapt only when edge occupancy is high,
    # retaining strong local contrasts; sparse toolbar thresholds are unchanged.
    hist=edge.histogram();active=sum(hist[threshold:])
    if active>.34*w*h:
        while threshold<240 and active>.24*w*h:
            active-=hist[threshold];threshold+=1
    mask=bytearray(edge.point(lambda p:1 if p>=threshold else 0).tobytes())
    out=[]
    for i in range(w*h):
        if not mask[i]:continue
        mask[i]=0;stack=[i];l=r=i%w;t=b=i//w;n=total=0
        while stack:
            j=stack.pop();x=j%w;y=j//w;n+=1;total+=strength[j]
            l=min(l,x);r=max(r,x);t=min(t,y);b=max(b,y)
            for k in (j-1 if x else -1,j+1 if x<w-1 else -1,j-w if y else -1,j+w if y<h-1 else -1):
                if k>=0 and mask[k]:mask[k]=0;stack.append(k)
        pw=(r-l+1)*sx;ph=(b-t+1)*sy
        if n<4 or pw<3 or ph<2 or pw>min(140,image.width*.5) or ph>min(140,image.height*.5):continue
        density=n/((r-l+1)*(b-t+1));mean=total/n
        if density<.075 or mean<threshold+1:continue
        rect=(round(l*sx),round(t*sy),round((r+1)*sx),round((b+1)*sy))
        out.append(dict(rect=rect,density=density,strength=mean))
    # Avoid pathological noisy textures consuming unbounded pair matching.
    if len(out)>MAX_COMPONENTS:
        out=sorted(out,key=lambda c:(c["strength"]*min(1,c["density"]*2),_area(c["rect"])),reverse=True)[:MAX_COMPONENTS]
    return out

def _shape(rect):
    w,h=rect[2]-rect[0],rect[3]-rect[1]
    if w>=2.15*h:return "horizontal_stroke"
    if h>=2.15*w:return "vertical_stroke"
    if max(w,h)<=15:return "small_component"
    return "compact_component"

def _alignment(a,b):
    """Group only nearby compatible disconnected marks, not unrelated controls."""
    p,q=a["rect"],b["rect"];wa,ha=p[2]-p[0],p[3]-p[1];wb,hb=q[2]-q[0],q[3]-q[1]
    ax,ay=_center(p);bx,by=_center(q)
    sp,sq=_shape(p),_shape(q)
    if sp==sq=="horizontal_stroke":
        gap=max(p[1],q[1])-min(p[3],q[3])
        if .60<=wa/wb<=1.67 and abs(ax-bx)<=max(3,min(wa,wb)*.20) and -2<=gap<=max(5,min(13,min(wa,wb)*.65)):
            return "parallel_horizontal_strokes"
    if sp==sq=="vertical_stroke":
        gap=max(p[0],q[0])-min(p[2],q[2])
        if .60<=ha/hb<=1.67 and abs(ay-by)<=max(3,min(ha,hb)*.20) and -2<=gap<=max(5,min(13,min(ha,hb)*.65)):
            return "parallel_vertical_strokes"
    if sp==sq=="small_component" and min(wa,ha,wb,hb)>=3 and .45<=_area(p)/max(1,_area(q))<=2.2:
        if abs(ay-by)<=max(2,min(ha,hb)*.35) and 1<=abs(ax-bx)<=max(6,min(20,1.8*max(wa,wb))):return "aligned_small_components"
        if abs(ax-bx)<=max(2,min(wa,wb)*.35) and 1<=abs(ay-by)<=max(6,min(20,1.8*max(ha,hb))):return "aligned_small_components"
    return None

def _score(r,strength,density,support=1,compound=False):
    w,h=r[2]-r[0],r[3]-r[1]
    aspect=min(w,h)/max(1,w,h)
    # Real edge density and contrast, with compactness; no semantic confidence.
    compact=min(1,aspect*1.8)
    size=math.sqrt(min(1800,max(1,w*h)))/(1+w*h/1900)
    return size*compact*(.70+min(1,strength/150))*(.8+min(.55,density))*(1.25 if compound else 1)*(1+.18*(support-1))

def _proposals(image,scale,components):
    w,h=image.size
    spatial={}
    for i,c in enumerate(components):
        cx,cy=_center(c["rect"]);spatial.setdefault((int(cx//32),int(cy//32)),[]).append(i)
    used=set();groups=[]
    # Parallel strokes and aligned dots get a single rectangle covering all
    # actual parts. Require bounded group diameter and exactly matching family.
    for i,a in enumerate(components):
        if i in used:continue
        cx,cy=_center(a["rect"]);cell=(int(cx//32),int(cy//32))
        near=[]
        for dx in (-1,0,1):
            for dy in (-1,0,1):
                near.extend(spatial.get((cell[0]+dx,cell[1]+dy),()))
        links=[]
        for j in near:
            if j==i or j in used:continue
            family=_alignment(a,components[j])
            if family:links.append((math.dist(_center(a["rect"]),_center(components[j]["rect"])),j,family))
        if not links:continue
        _,j,family=min(links)
        parts=[i,j];bounds=_union(a["rect"],components[j]["rect"])
        # Grow through the actual neighboring strokes, not only the initial
        # anchor (first and third bars may be too far apart, while each is
        # adjacent to the middle bar). Keep the group physically bounded.
        while len(parts)<4:
            extensions=[]
            for part in parts:
                px,py=_center(components[part]["rect"]);pc=(int(px//32),int(py//32))
                for dx in (-1,0,1):
                    for dy in (-1,0,1):
                        for k in spatial.get((pc[0]+dx,pc[1]+dy),()):
                            if k in parts or k in used or _alignment(components[part],components[k])!=family:continue
                            r=_union(bounds,components[k]["rect"]);rw,rh=r[2]-r[0],r[3]-r[1]
                            if max(rw,rh)<=70 and .22<=rw/max(1,rh)<=4.5:
                                extensions.append((math.dist((px,py),_center(components[k]["rect"])),k,r))
            if not extensions:break
            _,k,bounds=min(extensions);parts.append(k)
        rw,rh=bounds[2]-bounds[0],bounds[3]-bounds[1]
        # Two dots are too easily confused with punctuation; three or more
        # aligned small components are a genuine candidate group.
        if family=="aligned_small_components" and len(parts)<3:continue
        if min(rw,rh)<5 or max(rw,rh)>80 or not .25<=rw/rh<=4:continue
        used.update(parts)
        strength=sum(components[k]["strength"] for k in parts)/len(parts)
        density=sum(_area(components[k]["rect"])*components[k]["density"] for k in parts)/max(1,_area(bounds))
        groups.append((bounds,strength,min(1,density),family,"compound_edge",len(parts)))
    for i,c in enumerate(components):
        if i in used:continue
        r=c["rect"];rw,rh=r[2]-r[0],r[3]-r[1]
        if min(rw,rh)<6 or max(rw,rh)>112 or not .30<=rw/rh<=3.2:continue
        shape=_shape(r)
        family="compact_edge_shape" if shape in ("small_component","compact_component") else shape
        groups.append((r,c["strength"],c["density"],family,"multiscale_edge",1))
    candidates=[]
    for r,strength,density,hint,origin,parts in groups:
        rw,rh=r[2]-r[0],r[3]-r[1]
        pad=max(3,min(8,round(min(rw,rh)*.16)))
        bounds=(max(0,r[0]-pad),max(0,r[1]-pad),min(w,r[2]+pad),min(h,r[3]+pad))
        candidates.append(dict(rect=bounds,origin=origin,geometry_hint=hint,parts=parts,
                               score=_score(r,strength,density,compound=origin=="compound_edge"),_scales={scale}))
    return candidates

def _excluded(r,labels):
    # Do not discard an adjacent icon because a broad text line overlaps only
    # a corner. Exclude when the icon's own area is mostly covered by readable text.
    return any(_intersection(r,q)>=.62*_area(r) for q in labels)

def _spatial_budget(proposals,size,limit):
    """Cap expensive cross-scale comparisons without starving distant regions."""
    if len(proposals)<=limit:return proposals
    w,h=size;cells={}
    for p in sorted(proposals,key=lambda t:t["score"],reverse=True):
        x,y=_center(p["rect"]);cell=(min(4,int(5*x/w)),min(3,int(4*y/h)))
        cells.setdefault(cell,[]).append(p)
    out=[]
    for depth in range(max(map(len,cells.values()))):
        for p in sorted((v[depth] for v in cells.values() if depth<len(v)),key=lambda t:t["score"],reverse=True):
            out.append(p)
            if len(out)>=limit:return out
    return out


def candidates(image,limit=24,exclude=()):
    """Multi-scale actual edge groups, bounded, spatially diverse, previews only."""
    limit=max(1,min(MAX_CANDIDATES,int(limit)))
    if min(image.size)<8:return []
    all_candidates=[]
    # Fine-scale low contrast retains tiny glyphs; coarse normal contrast
    # corroborates distinct larger strokes and reduces aliasing artifacts.
    for name,size,threshold in (("fine",(1500,1000),15),("coarse",(850,620),28)):
        proposals=_proposals(image,name,_components(image,size,threshold))
        proposals=[p for p in proposals if not _excluded(p["rect"],exclude)]
        all_candidates.extend(_spatial_budget(proposals,image.size,max(96,limit*8)))
    merged=[]
    for item in sorted(all_candidates,key=lambda p:p["score"],reverse=True):
        matched=next((t for t in merged if same_region(t["rect"],item["rect"])),None)
        if matched:
            # Preserve actual rectangle from best proposal, and record support
            # across scales. Do not union two neighboring lookalike buttons.
            support=matched["_scales"]|item["_scales"]
            if item["origin"]=="compound_edge" and matched["origin"]!="compound_edge":
                # Preserve the *actual group rectangle* with its own hint;
                # never describe multiple strokes while displaying a fragment.
                matched.update(item)
            matched["_scales"]=support
        else:merged.append(dict(item))
    # Suppress smaller nested fragments where a complete observed candidate
    # from an equal/stronger scale already covers the same pixels. This is
    # intentionally containment, not a proximity rule: adjacent toolbar
    # buttons may have almost touching padded rectangles.
    def fragment_of(c,g):
        a,b=_area(c["rect"]),_area(g["rect"])
        return (c is not g and a<.78*b and _intersection(c["rect"],g["rect"])>=.84*a
                and len(g["_scales"])>=len(c["_scales"]) and g["score"]>=c["score"]*.85
                and (g["origin"]=="compound_edge" or len(g["_scales"])>=2 or a<.70*b))
    merged=[c for c in merged if not any(fragment_of(c,g) for g in merged)]
    cells={};w,h=image.size
    for item in merged:
        item["scale_support"]=len(item.pop("_scales"));item["score"]*=1+.24*(item["scale_support"]-1)
        cx,cy=_center(item["rect"]);cell=(min(4,int(5*cx/w)),min(3,int(4*cy/h)))
        cells.setdefault(cell,[]).append(item)
    for group in cells.values():group.sort(key=lambda x:x["score"],reverse=True)
    out=[]
    for depth in range(max((len(group) for group in cells.values()),default=0)):
        layer=sorted((group[depth] for group in cells.values() if depth<len(group)),key=lambda x:x["score"],reverse=True)
        for item in layer:
            # No guessed labels, normalized action coordinates, or auto flags.
            item["score"]=round(item["score"],3);item["preview_only"]=True
            out.append(item)
            if len(out)>=limit:return out
    return out
