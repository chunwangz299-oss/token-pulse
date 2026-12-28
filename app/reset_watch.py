"""Keep current-account evidence separate from public announcements. Read only."""
from __future__ import annotations
import time

class Monitor:
    def __init__(self, reader):
        self.reader=reader
        self.last=None
        self.next_check=0
        self.next_conflict=0
        self.previous=None
        self.last_account=None
        self.after_switch=0
        self.notice=None

    @staticmethod
    def _align(local, official, plan):
        return (not plan or plan==local['plan']) and local['minutes']==official['minutes'] and abs(local["reset"]-official["reset"])<=15

    def _poll(self, now):
        try:
            reading=self.reader()
        except Exception:
            reading=None
        self.next_conflict=now+120
        self.next_check=now+300
        if not reading or not reading.get("valid"):
            self.last=None
            self.notice=None
            return
        account=reading.get("account")
        if self.last_account and account and self.last_account!=account:
            self.previous=None
            self.after_switch=now
            self.notice=None
        if account:self.last_account=account
        available=reading.get('available')
        expires=reading.get('expires')
        self.notice=None
        if available is not None:
            if available>0:
                if self.previous is not None and available>self.previous and account:
                    self.notice=("官方账户显示可用重置由 %d 增至 %d 次。"%(self.previous,available),"rise-%d-%d"%(now,available))
                elif expires and 0<expires-now<=48*3600:
                    self.notice=("有重置机会将在 48 小时内到期，请核对账户详情。","expiry-%d"%expires)
                elif self.previous is None:
                    self.notice=("官方账户现有 %d 次可用重置。"%available,"available-%d-%d"%(available,expires or 0))
            self.previous=available
        self.last=reading

    def update(self, data, now=None):
        if now is None:now=int(time.time())
        active=data['windows']
        history=data.get('history',[])
        pool=active+history
        conflict=self.last and any(not any(self._align(w,o,self.last.get("plan")) for w in active)
                                   for o in self.last.get('windows',[]))
        if now>=self.next_check or self.next_check-now>360 or (conflict and now>=self.next_conflict):
            self._poll(now)
        # A later failed check must not resurrect data from a previous sign-in.
        if self.after_switch:
            for name in ("windows","history"):
                filtered=[]
                for w in data.get(name,()):
                    points=[r for r in w['points'] if r[0]>=self.after_switch]
                    if points:filtered.append(dict(w,points=points))
                data[name]=filtered
            pool=data['windows']+data['history']
            rows=[a for a in data.get('activity',[]) if a[0]>=self.after_switch]
            data["activity"]=rows
            if "daily_activity" in data:
                data["daily_activity"]=[a for a in data["daily_activity"] if a[0]>=self.after_switch]
            if (data.get("latest") or {}).get("at",0)<self.after_switch:
                data.update(latest=None,active=0,agents=0)
            elif now-self.after_switch<=120:
                data["active"]=max(1,len({a[3] for a in rows if not a[4] and a[0]>=now-120}))
                data["agents"]=len({a[3] for a in rows if a[4] and a[0]>=now-120})
        if "daily_activity" in data:
            data["daily_history"]=pool
        official=self.last
        if not official:
            return dict(valid=False,checked=0,available=None,expires=None,identity="",alert=False,
                        headline="未取得官方读数。重置时间暂按最近的本机记录显示。")
        checked=official['checked']
        valid=0<=now-checked<=1800 or -30<=now-checked<0
        count=official.get('available')
        expires=official.get('expires')
        if valid and official.get('windows'):
            chosen=[]
            for item in official['windows']:
                if item['reset']<=now:continue
                hits=[w for w in pool if self._align(w,item,official.get("plan"))]
                matches=max(hits,key=lambda w:w['points'][-1][0],default=None)
                points=[r[:] for r in matches['points'] if r[0]>=self.after_switch] if matches else []
                if not points or points[-1][0]<=checked:
                    if not points or item['used']!=points[-1][1]:
                        if points and points[-1][0]==checked:points.pop()
                        points.append([checked,item['used']])
                # A successful check without any usage change must not extend sampling history.
                chosen.append(dict(minutes=item["minutes"],reset=item["reset"],points=points,
                                   plan=official.get("plan") or (matches or {}).get("plan","")))
            if chosen:
                data["windows"]=chosen
                # An early reset may produce delayed replies with the old reset
                # time. Keep only the verified preceding part for calibration.
                prior=[]
                for w in pool:
                    current=next((c for c in chosen if c["plan"]==w["plan"] and
                                  c["minutes"]==w["minutes"]),None)
                    if current is None or w["reset"]>=current["reset"]-15:continue
                    cutoff=current["points"][0][0]
                    points=[p for p in w["points"] if p[0]<cutoff]
                    if points:prior.append(dict(w,points=points))
                data["history"]=prior
        trusted=valid and count is not None and (not expires or expires>now)
        title,identity=self.notice if self.notice and trusted else (
                ("官方账户现有 %d 次可用重置。"%count if count else "官方账户当前没有可用的额外重置。")
                if trusted else "官方尚未提供可核实的额外重置次数。","")
        return dict(checked=checked,available=count if trusted else None,expires=expires if trusted else None,
                    valid=trusted,alert=bool(identity),identity=identity,headline=title)

