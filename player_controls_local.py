from collections import deque
import numpy as np

def transport(frame,box):
    """Identify the play triangle or paired pause bars between two skip buttons."""
    left,top,right,bottom=box
    top=bottom-max(55,(bottom-top)//8)
    crop=np.asarray(frame.crop((left,top,right,bottom)).convert("RGB"))
    mask=np.min(crop,axis=2)>222
    height,width=mask.shape
    parts=[]
    for y,x in zip(*np.where(mask)):
        if not mask[y,x]:continue
        q=deque([(x,y)]);mask[y,x]=False;points=[]
        while q:
            cx,cy=q.pop();points.append((cx,cy))
            for dx,dy in ((0,1),(0,-1),(1,0),(-1,0)):
                nx,ny=cx+dx,cy+dy
                if 0<=nx<width and 0<=ny<height and mask[ny,nx]:
                    mask[ny,nx]=False;q.append((nx,ny))
        xs,ys=zip(*points);x0,x1=min(xs),max(xs);y0,y1=min(ys),max(ys)
        w=x1-x0+1;h=y1-y0+1
        if not (8<=h<=height*.8 and 2<=w<=1.8*h):continue
        edges=[sum(v==edge for v in xs)/h for edge in (x0,x1)]
        shape="bar" if w<h*.45 and len(points)>.85*w*h else "right" if edges[0]>.62 and edges[1]<.32 else "left" if edges[1]>.62 and edges[0]<.32 else ""
        if min(edges)>.75 and .65<w/h<1.25:
            quarter=max(2,w//4)
            balance=(xs.count(x0+quarter)-xs.count(x1-quarter))/h
            if abs(balance)>.20:shape="prev" if balance<0 else "next"
        if shape:parts.append((x0,y0,x1+1,y1+1,shape))
    hits=[]
    for a in parts:
        for b in parts:
            if a[4]!="prev" or b[4]!="next" or a[0]>=b[0]:continue
            h=a[3]-a[1];gap=b[0]-a[0]
            if not 4*h<gap<13*h or abs(b[1]-a[1])>h*.2:continue
            center=(a[0]+a[2]+b[0]+b[2])/4
            mid=[p for p in parts if abs((p[0]+p[2])/2-center)<gap*.12 and abs((p[1]+p[3]-a[1]-a[3])/2)<h*.25 and p[3]-p[1]>=h]
            if len(mid)==1 and mid[0][4]=="right":state="paused"
            elif len(mid)==2 and all(p[4]=="bar" for p in mid):state="playing"
            else:continue
            hits.append((state,tuple(map(int,(left+min(p[0] for p in mid),top+min(p[1] for p in mid),left+max(p[2] for p in mid),top+max(p[3] for p in mid))))))
    return hits[0] if len(hits)==1 else None
