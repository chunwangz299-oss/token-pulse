"""Causal, per-plan quota forecasts. Only prior, fully observed targets train a model."""
import math
from bisect import bisect_right, bisect_left
from collections import defaultdict
from statistics import fmean, median
from datetime import datetime

HORIZONS = (15,30,60,180)
VERSIONS = ("V2.0","V3.1","V3.2","V3.3")
def clamp(x,lo,hi):
    return min(hi,max(lo,x))

def origin(pts, rows, at):
    """Reference implementation of the desktop six-hour rule plus past-only features."""
    window=[(t,v) for t,v in pts if at-21600<=t<=at]
    if len(window)<3:return
    start,initial=window[0]
    finish,used=window[-1]
    span=at-start
    if finish!=at or span<600 or used-initial<2 or used>=100:return
    base=(used-initial)*3600/span
    recent=max(start, at-1800)
    events=[e for e in rows if start<e[0]<=at]
    new=[e for e in events if e[0]>recent]
    # Standard input unit. Use relative demand, never a dollar price. Winsorize atypical lengths.
    def units(es):
        return sum(clamp(.5*r[5]/500+.5*r[6]/150000,.25,4) for r in es)
    billed,load=units(events),units(new)
    factor=(load/(at-recent))/(billed/span) if billed and new else 1.0
    # Shrink unstable 30-minute ratios towards one.
    gamma=len(new)/(len(new)+20)
    v1=base*(1+gamma*(clamp(factor,.25,3)-1))
    sub=sum(r[4] for r in new)/max(1,len(new))
    sessions=len(set(z[3] for z in new))
    density=len(set(z[0]//60 for z in new))/max(1,(at-recent)/60)
    outs=sum(z[7] for z in new)
    cache=sum(z[6] for z in new)
    uncached=sum(z[5] for z in new)
    high=sum(z[2] in ("ultra","xhigh","max") for z in new)/max(1,len(new))
    astra=sum("astra" in z[1] for z in new)/max(1,len(new))
    p=[v for v in window if v[0]>=recent]
    short=base if len(p)<3 or at-p[0][0]<600 else max(0,used-p[0][1])*3600/(at-p[0][0])
    feature=[1,math.log1p(base)/3,clamp(factor-1,-1,2),min(sessions,6)/3,
             sub,high,astra,min(1,density),math.log1p(outs/max(1,len(new)))/6,
             cache/max(1,uncached+cache),math.log1p(len(new))/5,clamp(short/base-1,-1,2)]
    return dict(base=base,v1=v1,short=short,used=used,feature=feature,at=at)

def ridge(rows,x):
    """L2-regularized correction to V3.1 in log space. Returns zero at cold start."""
    if not rows:return 0.0
    p=len(x)
    a=[[0.0]*(p+1) for _ in range(p)]
    for i in range(p):a[i][i]=5.0
    for row in rows:
        v=row["feature"]
        y=clamp(math.log((row['y']+.5)/(row['pred'][1]+.5)),-2.0,2.0)
        for i,vi in enumerate(v):
            a[i][p]+=vi*y
            for j in range(p):a[i][j]+=vi*v[j]
    for i in range(p):
        z=a[i][i]
        for j in range(i,p+1):a[i][j]/=z
        for k in range(p):
            if i==k:continue
            z=a[k][i]
            for j in range(i,p+1):a[k][j]-=z*a[i][j]
    return clamp(sum(a[i][-1]*x[i] for i in range(p)),-1.15,1.15)

def predict(f,minutes,prior):
    """A forecast can only see residuals of earlier origins whose final readings have arrived."""
    # Wait for the *whole* endpoint matching interval. A later reading within
    # that tolerance must not be allowed to change a training label retrospectively.
    valid=[r for r in prior if r['end']<=f['at'] and r['at']+60*minutes+180<=f['at'] and r['h']==minutes]
    valid=valid[-80:]
    remain=100-f['used']
    hrs=minutes/60
    cap=lambda x:clamp(x,0,remain)
    v0=cap(f['base']*hrs)
    v1=cap(f['v1']*hrs)
    v2=cap((v1+.5)*math.exp(ridge(valid,f["feature"]))-.5)
    moving=cap((.65*f['short']+.35*f['base'])*hrs)
    candidates=[v0,v1,v2,moving]
    # Per-horizon causal ensemble. Exponential forgetting in time, with a 2-day half-life.
    active=valid[-36:]
    factors=[2**(-(f['at']-r['end'])/(2*86400)) for r in active]
    prior_scale=max(1,v0)
    weights=[]
    for i in range(4):
        loss=sum(w*abs(r['expert'][i]-r['y']) for w,r in zip(factors,active))
        weights.append((1+loss+prior_scale*2)**-2)
    mixed=sum(w*v for w,v in zip(weights,candidates))/sum(weights)
    bias=sum(w*clamp(r["y"]-r['pred'][2],-prior_scale,prior_scale) for w,r in zip(factors,active))
    v3=cap(mixed+.5*bias/(4+sum(factors)))
    return [v0,v1,v2,v3],candidates,len(valid)

def roll(series, activity, step=900):
    by=defaultdict(list)
    for w in series:
        by[(w['plan'],w['minutes'])].append(w)
    samples=[]; exhausted=[]
    timeline=[r[0] for r in activity]
    for (plan,mins), windows in by.items():
        history=[]
        for wi,w in enumerate(sorted(windows,key=lambda w:w['points'][0][0])):
            pts=w['points']
            times=[p[0] for p in pts]
            lower=bisect_left(timeline,times[0])
            last=0
            for i,(at,used) in enumerate(pts):
                if at-last<step:continue
                f=origin(pts[:i+1],activity[lower:bisect_right(timeline,at)],at)
                if not f:continue
                last=at
                for h in HORIZONS:
                    target=at+h*60
                    if target>w["reset"]:continue
                    # Predict with no access to the future. Later observations only supply the label.
                    pred,expert,n=predict(f,h,history)
                    j=bisect_left(times,target)
                    k=min([k for k in (j-1,j) if i<k<len(times)],key=lambda k:abs(times[k]-target),default=None)
                    if k is None or abs(times[k]-target)>180:continue
                    if min(v for t,v in pts[i+1:k+1])<used-1.01:continue
                    end,value=pts[k]
                    if value<used:continue
                    row=dict(at=at,h=h,used=used,end=end,plan=plan,minutes=mins,period=wi,reset=w['reset'],
                             feature=f['feature'],pred=pred,expert=expert,y=value-used,n=n)
                    samples.append(row)
                    history.append(row)
            # Timing is identifiable only if an actual 100% sample exists. Recreate
            # the prediction at the first eligible origin, without an endpoint-based filter.
            runout=next((t for t,v in pts if v>=100),None)
            if runout is not None:
                for i,(at,v) in enumerate(pts):
                    if at>=runout:break
                    f=origin(pts[:i+1],activity[lower:bisect_right(timeline,at)],at)
                    if not f:continue
                    # Use uncapped hourly rates for ETA when a capped one-hour forecast
                    # would otherwise erase all differences below one hour.
                    raw=dict(f,used=0)
                    rates,_,_=predict(raw,60,history)
                    rates[0],rates[1]=f['base'],f['v1']
                    times_pred=[min((w['reset']-at)/60,60*(100-v)/max(.001,x)) for x in rates]
                    exhausted.append(dict(plan=plan,minutes=mins,at=at,actual=(runout-at)/60,
                                          forecast=times_pred,errors=[abs(p-(runout-at)/60) for p in times_pred]))
                    break
    return samples,exhausted

def live(window,activity,history):
    pts=window["points"]
    at=pts[-1][0]
    f=origin(pts,activity,at)
    if not f or window["reset"]<at+3600:return None
    earlier=[w for w in history if w['plan']==window['plan'] and w['minutes']==window['minutes']
             and w['points'][-1][0]<pts[0][0]]
    samples,_=roll(earlier+[window],activity)
    pred,_,n=predict(f,60,samples)
    return round(pred[-1],2) if n>=3 else None

def metrics(rows):
    if not rows:return None
    total=sum(r["y"] for r in rows)
    errors=[sum(abs(r["pred"][i]-r["y"]) for r in rows) for i in range(4)]
    return dict(n=len(rows),actual=total,mae=[v/len(rows) for v in errors],
                wape=[100*v/total if total else None for v in errors],
                gain=[100*(1-v/errors[0]) if errors[0] else None for v in errors],
                periods=len(set((r['plan'],r['minutes'],r['period']) for r in rows)),
                trained=sum(r['n']>0 for r in rows))

