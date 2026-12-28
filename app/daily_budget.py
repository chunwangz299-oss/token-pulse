"""Token Pulse daily envelopes. Wall-clock days use Windows local time, including DST.
Percentage points are authoritative. Local tokens are observed, capacity is estimated.
"""
from datetime import datetime, time, timedelta
from collections import defaultdict
from bisect import bisect_right
import json
import os

def midnight(day):
    return int(datetime.combine(day,time.min).timestamp())

def local_day(ts):
    return datetime.fromtimestamp(ts).date()

def stamp(ts):
    return datetime.fromtimestamp(ts).strftime("%m/%d %H:%M")

def plan_title(w):
    plan=w.get('plan','')
    return {'prolite':'Pro Lite','plus':'Plus','pro':'Pro'}.get(plan,plan or '本机')

def opened(w):
    return w['reset']-w['minutes']*60

def bounds(w,day):
    return max(midnight(day),opened(w)), min(midnight(day+timedelta(days=1)),w['reset'])

def allowance(balance,start,end,reset):
    """A fixed share for [start,end), out of all seconds still available at start."""
    if reset<=start or end<=start:return 0.
    return min(100.,max(0.,balance))*min(end-start,reset-start)/(reset-start)

def token_total(activity,start,end):
    return sum(r[5]+r[6]+r[7] for r in activity if start<=r[0]<end)

def clip_series(windows,now):
    """Separate successive windows. Truncate late replies at an already observed switch.
    No reset from the future is used; only windows visible by now are considered.
    """
    seq=[]
    for w in windows:
        pts=[p for p in w['points'] if opened(w)-15<=p[0]<=now and p[0]<w['reset']]
        if pts:seq.append(dict(w,points=pts))
    seq.sort(key=lambda w:(w['points'][0][0],w['reset']))
    out=[]
    for i,w in enumerate(seq):
        if i+1<len(seq):
            nxt=seq[i+1]
            cutoff=max(w['points'][0][0],min(opened(nxt),nxt['points'][0][0]))
            # When nominal starts overlap earlier observable periods, the first
            # actual sighting is safer than retroactively deleting the other day.
            if opened(nxt)<w['points'][0][0] or nxt['points'][0][0]-opened(nxt)>900:
                cutoff=nxt['points'][0][0]
            w['points']=[p for p in w['points'] if p[0]<cutoff]
        if w['points']:out.append(w)
    return out

def split(window,day,at):
    """Use only values known at the day boundary. If unavailable, flag the uncertainty."""
    start,end=bounds(window,day)
    if start>=end or at<start:return None
    pts=[p for p in window['points'] if p[0]<=at and p[0]<end]
    if not pts:return None
    prev=[p for p in pts if p[0]<=start]
    after=[p for p in pts if p[0]>start]
    reason=''
    uncertain=0.
    if start==opened(window):
        opening=0.
        reason='周期从 '+stamp(start)+' 开始，按到午夜的实际时长分配'
        if end==window['reset']:reason='本段到重置为止，分配全部可用额度'
    elif prev:
        before,opening=prev[-1]
        reason='按 '+stamp(before)+' 的已用额度作为日初基准'
        if before<start and after:
            gap=max(0,after[0][1]-opening)
            if gap:
                uncertain=gap
                reason+='。跨夜缺口最多含 %.2f 个百分点，进度按上限显示'%gap
        elif before<start-900:
            uncertain=-1.
            reason+='。等待今天的首次读数'
    else:
        # No previous snapshot. Do not bill an unknown number of preceding days to today.
        start,opening=pts[0]
        uncertain=-1.
        reason='缺少零点基准，从 '+stamp(start)+' 首次读数起按剩余时长估算'
    amount=allowance(100-opening,start,end,window['reset'])
    used=max(0.,pts[-1][1]-opening)
    if amount<=1e-10:amount=0.
    return dict(start=start,end=end,opening=opening,limit=amount,spent=used,left=amount-used,
                ratio=100*used/amount if amount else None,partial=bool(uncertain),
                uncertainty=uncertain,note=reason)

def _activity_start(w,start):
    # The timestamp of the first zero reading can precede the nominal reset by seconds.
    if start==opened(w) and start-15<=w['points'][0][0]<start:
        return w['points'][0][0]
    return start

def quote(window,history,activity,at,latest=None):
    try:
        import daily_tokens
        fit=daily_tokens.estimate(window,history,activity,at,latest)
        if fit and 0<fit['rate']<1e15:return fit
    except (ImportError,ValueError,IndexError,KeyError,TypeError,ArithmeticError):
        pass
    return None

def _describe_quota(w,x,activity,now,fit):
    start=x['start']
    x['tokens']=token_total(activity,_activity_start(w,start),min(x['end'],now+1))
    rate=fit['rate'] if fit else None
    x['tokenRate']=rate
    x['tokLimit']=round(rate*x['limit']) if rate else None
    x['tokLeft']=round(rate*max(0,x['left'])) if rate else None
    x['note']+=('。\n起始剩余 %.2f%%，按本段时长占距重置时间的比例分配。'
                '\n已用和预算都占整期额度，进度条以本段预算为分母。')%(100-x['opening'])
    if rate:
        x['source']=('%s · %d 个片段 · 样本支持%s。\n每 1 个百分点约 %s Token，按当前工作组合动态换算。'
            '\n已用为本机实测，预算和剩余按额度折算，三者可能不相加。')%(
            fit['source'],fit['n'],fit['confidence'],format(round(rate),','),)
    else:
        x['source']='已用为本机实测。同套餐可用的校准样本不足，暂不估算 Token 容量。'
    x['source']+='\n本机总量含缓存输入与输出，推理不重复计数。其他设备的用量可能只反映在账户额度中。'

def _pace(x,activity,now):
    """Learn the distribution of active minutes in this part of a day, not overnight time."""
    def say(state,short,detail=''):
        x.update(status=state,pace=short,tip=detail or short)
    if not x['valid']:return say('等待核验','读数过期或不完整，暂停提醒')
    if x['partial']:return say('部分记录','日初基准不完整，进度仅供参考',x['note'])
    if not x['limit']:return say('暂无预算','请等待下一周期的额度读数')
    if x['left']<-.000001:
        return say('今日超支','超出 %.2f 个百分点，建议放缓'%(-x['left']),
            '下一天将按实际余额重新分配。可以降低推理强度或减少并发。')
    if x['left']<=.000001:return say('预算用完','今天的额度预算已用完')
    tag='接近用完' if x['ratio']>=85 else '注意消耗' if x['ratio']>=60 else '进度正常'
    first=local_day(x['start'])
    start=datetime.fromtimestamp(x['start'])
    end=datetime.fromtimestamp(x['end'])
    a=start.hour*60+start.minute
    b=1440 if end.date()>first else end.hour*60+end.minute
    ref=defaultdict(set)
    for r in activity:
        if r[0]>=x['start'] or r[0]<x['start']-22*86400 or r[4] or not r[1]:continue
        dt=datetime.fromtimestamp(r[0])
        minute=dt.hour*60+dt.minute
        if first-timedelta(days=21)<=dt.date()<first and a<=minute<b:
            ref[dt.date()].add(minute)
    days=[sorted(minutes) for minutes in ref.values() if len(minutes)>=10]
    if len(days)<3 or b-a<60:
        return say(tag,'本段还可用 %.2f 个百分点'%x['left'],'至少需要 3 个相似时段有 10 个活跃分钟的历史日期。')
    def cdf(m):
        share=sum(bisect_right(v,m)/len(v) for v in days)/len(days)
        return .9*share+.1*max(0,min(1,(m-a)/(b-a)))
    nowdt=datetime.fromtimestamp(now)
    minute=nowdt.hour*60+nowdt.minute
    elapsed=cdf(minute)
    fraction=x['ratio']/100
    factor=fraction/max(.001,elapsed)
    desc='过去 21 天中有 %d 天可比较，同一时段的主会话活跃分钟进度约 %.0f%%。\n用量进度 %.1f%%。按历史工作分布估计，临时加班或停工会改变结果。'%(len(days),elapsed*100,x['ratio'])
    if elapsed<.08 or now-x['start']<900 or x['spent']<1:
        return say(tag,'历史工作进度约 %.0f%%'%(100*elapsed),desc)
    if factor>1.15:
        due=next((m for m in range(minute+1,b) if cdf(m)>=1/factor),None)
        hint=('约 %02d:%02d 用完今日预算'%(due//60,due%60)) if due else '建议减少并发或降低强度'
        return say('消耗偏快',hint,desc+'\n相对工作进度约 %.1f 倍。可适当减少并发或降低推理强度。'%factor)
    return say(tag,'历史工作进度 %.0f%% · Token 粗估'%(100*elapsed),desc)


def _seven(w,history,activity,at,x):
    local=local_day(at)
    seq=clip_series([v for v in history if v['minutes']==w['minutes'] and
                     v['reset']<w['reset']-15]+[w],at)
    rows=[]
    for i in range(7):
        day=local-timedelta(days=i)
        a,b=midnight(day),midnight(day+timedelta(days=1))
        end=min(at+1,b)
        whole=token_total(activity,a,end)
        parts=[v for v in seq if any(a<=t<end for t,_ in v['points'])]
        v=parts[-1] if parts else None
        label='今天' if i==0 else day.strftime('%m/%d')
        if i==0:
            stats=x
            v=w
            status='进行中' if x['valid'] else '待核验'
        elif v:
            stats=split(v,day,b-1)
            status='估算' if not stats or stats['partial'] else '末次记录'
        else:
            stats=None
            status='无额度记录'
        if stats is None:
            rows.append(dict(label=label,limit=None,spent=None,ratio=None,tokens=whole or None,tokLimit=None,
                             status=status,note='无有效额度读数。空白不能视为当日没有使用。'))
            continue
        if i==0:
            tok=stats['tokens']
            total=stats['tokLimit']
        else:
            tok=token_total(activity,_activity_start(v,stats['start']),end)
            # History shows the equivalent at the last observed reading, not a forward forecast.
            fit=quote(v,seq,activity,v['points'][-1][0] if v['points'][-1][0]<end else
                      max(p[0] for p in v['points'] if p[0]<end))
            total=round(fit['rate']*stats['limit']) if fit else None
        if stats['partial']:status='部分记录'
        elif stats['left']<-.000001:status='已超支'
        elif i:status='未超支'
        last=max((p[0] for p in v['points'] if p[0]<end),default=stats['start'])
        note=plan_title(v)+' · 截至 '+stamp(last)+'。\n'+stats['note'].split('\n')[0]
        if len(parts)>1 or tok!=whole:
            note+='\n本行只计最后一个预算时段。当天本机合计 '+format(whole,',')+' Token。'
        if i:note+='\n只反映可见读数，夜间缺失与其他设备的使用可能造成偏差。'
        rows.append(dict(label=label,limit=stats['limit'],spent=stats['spent'],ratio=stats['ratio'],
                         tokens=tok,tokLimit=total,status=status,note=note))
    return rows

def build(w,data,book=None,official=None):
    """Contract shared by the desktop and local audit. Day history is display-only."""
    at=data['asof']
    if not w.get('points') or at>=w['reset']:return
    if w['points'][-1][0]>at:
        w=dict(w,points=[p for p in w['points'] if p[0]<=at])
        if not w['points']:return
    activity=data.get('daily_activity',data.get('activity',[]))
    history=data.get('daily_history',data.get('history',[]))
    observed=w
    if book is not None:
        w=book.augment(w,official,at)
    x=split(w,local_day(at),at)
    if x is None:return
    x['valid']=not data.get('errors') and -60<=at-w['points'][-1][0]<=1800
    fit=quote(observed,data.get('history',[]),activity,at,data.get('latest'))
    _describe_quota(w,x,activity,at,fit)
    _pace(x,activity,at)
    x['days']=_seven(w,history,activity,at,x)
    return x

class MidnightBook:
    """Only verified near-midnight snapshots, kept for the last 8 local dates.
    Isolated from model fitting and the old elapsed-time forecast.
    """
    def __init__(self, path=None):
        self.path=path
        self.records={}
        self.owner=None

    def _load(self,owner):
        self.records={}
        self.owner=owner
        if not self.path or not owner:return
        try:
            if self.path.stat().st_size>32768:return
            obj=json.loads(self.path.read_text(encoding='utf-8'))
            if obj['owner']!=owner:return
            for k,r in obj['records'].items():
                if (isinstance(k,str) and len(k)<150 and type(r) is list and len(r)==2 and
                    type(r[0]) is int and 0<r[0]<253402300799 and
                    type(r[1]) in (int,float) and 0<=r[1]<=100):
                    self.records[k]=r
        except (OSError,TypeError,KeyError,ValueError,AttributeError,RecursionError):
            self.records={}

    def _flush(self):
        if not self.path or not self.owner:return
        try:
            self.path.parent.mkdir(exist_ok=True,parents=True)
            tmp=self.path.with_suffix('.tmp')
            tmp.write_text(json.dumps(dict(owner=self.owner,records=self.records)),encoding='utf-8')
            os.replace(tmp,self.path)
        except OSError:
            pass

    def augment(self,w,official,at):
        if official:
            owner=official.get('boundaryKey')
            if self.owner!=owner:self._load(owner)
        if not self.owner:return w
        item=next((i for i in (official or {}).get('windows',[]) if i['minutes']==w['minutes']
                   and abs(i['reset']-w['reset'])<=15),None)
        key='%s/%d/'%(w.get('plan',''),w['minutes'])
        added=[]
        if item:
            t=official['checked']
            if -30<=at-t<=1800:
                pt=[t,item['used']]
                # Same-value polling is valid for budget balance but does not imply activity.
                added.append(pt)
                day=local_day(t)
                if midnight(day+timedelta(days=1))-t<=1800 and t<w['reset']:
                    slug=key+str(w['reset'])+'/'+day.isoformat()
                    if self.records.get(slug)!=pt:
                        self.records={k:r for k,r in self.records.items() if r[0]>=at-8*86400}
                        self.records[slug]=pt
                        self._flush()
        for k,r in self.records.items():
            if k.startswith(key) and at-8*86400<=r[0]<=at:
                reset=k[len(key):].split('/')[0]
                if reset.isdecimal() and abs(int(reset)-w['reset'])<=15:added.append(r)
        # Without a reading from the preceding day, the first reliable
        # snapshot is the fixed fallback even if all later reads are CLI-only.
        today=midnight(local_day(at))
        if (item and opened(w)<today and not any(p[0]<=today for p in w['points']) and
                not any(p[0]<=today for p in added)):
            fallback=min(w['points'],key=lambda p:p[0])
            slug=key+str(w['reset'])+'/first/'+local_day(at).isoformat()
            prior=self.records.get(slug)
            if not prior or fallback[0]<prior[0]:
                self.records={k:r for k,r in self.records.items() if r[0]>=at-8*86400}
                self.records[slug]=list(fallback)
                self._flush()
        if not added:return w
        merge=dict(w['points'])
        merge.update(added)
        return dict(w,points=sorted(merge.items()))

