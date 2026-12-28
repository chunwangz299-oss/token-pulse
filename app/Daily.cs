using System;
using System.Globalization;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Collections.Generic;
using System.Windows.Shapes;
using Forms=System.Windows.Forms;

namespace TokenPulse {
    public sealed class DayRow {
        public string label {get;set;}
        public double? limit {get;set;}
        public double? spent {get;set;}
        public double? ratio {get;set;}
        public long? tokens {get;set;}
        public long? tokLimit {get;set;}
        public string note {get;set;}
        public string status {get;set;}
    }
    public sealed class DailyBudget {
        public long start {get;set;}
        public long end {get;set;}
        public double limit {get;set;}
        public double spent {get;set;}
        public double left {get;set;}
        public double? ratio {get;set;}
        public long tokens {get;set;}
        public long? tokLimit {get;set;}
        public long? tokLeft {get;set;}
        public double? tokenRate {get;set;}
        public string note {get;set;}
        public string source {get;set;}
        public string status {get;set;}
        public string pace {get;set;}
        public string tip {get;set;}
        public bool valid {get;set;}
        public bool partial {get;set;}
        public DayRow[] days {get;set;}
    }
    internal sealed partial class Widget {
        internal bool history;
        private bool budgetBalloon;
        private readonly HashSet<string> belowBudget=new HashSet<string>();
        static readonly Brush Yellow=BrushOf("#FFE591"),Orange=BrushOf("#FFBF80"),Coral=BrushOf("#FFA99D"),
            Shade=BrushOf("#17FFFFFF"),Rail=BrushOf("#2AFFFFFF");
        static readonly CultureInfo Inv=CultureInfo.InvariantCulture;
        static string Pct(double? val){
            if(!val.HasValue)return "—";
            double n=val.Value;
            if(Math.Abs(n)<.005 && n!=0)return n<0?"−<0.01%":"<0.01%";
            return n.ToString("0.##",Inv)+"%";
        }
        static string Usage(double? val){
            if(!val.HasValue)return "—";
            double n=val.Value;
            if(n>0&&n<.05)return "<0.1%";
            if(n<100&&n>99.95)return "<100%";
            if(n>100&&n<100.05)return ">100%";
            return n.ToString(n>=1000?"0":"0.#",Inv)+"%";
        }
        static string Tokens(long? count,bool estimate){
            if(!count.HasValue)return "—";
            long n=count.Value;
            string x=n>=100000000?(n/1e8).ToString(n>=100000000000?"0":"0.##",Inv)+"亿":
                n>=10000?(n/1e4).ToString(n>=10000000?"0":n>=1000000?"0.#":"0.##",Inv)+"万":n.ToString("N0",Inv);
            return estimate&&n>0?"≈"+x:x;
        }
        static string Exact(long? n){return n.HasValue?n.Value.ToString("N0",Inv):"暂无可靠换算";}
        static string CountDown(long delta){
            if(delta<=0)return "";
            long total=delta/60,d=total/1440,h=total/60%24,m=total%60;
            if(total==0)return "距重置不足 1 分";
            return "距重置 "+(d>0?d+"天":"")+(h>0?h+"时":"")+(m>0?m+"分":"");
        }
        // Forward-looking share of the remaining balance, independent of the
        // local calendar envelope and of the last observed token event.
        internal static double? RollingShare(Quota q,long now){
            if(q==null||q.reset<=now||Double.IsNaN(q.remaining)||Double.IsInfinity(q.remaining))return null;
            long stamp=Math.Max(q.balanceAt,q.at);
            if(stamp<=0||stamp>now+30||now-stamp>1800)return null;
            return Math.Min(100,Math.Max(0,q.remaining))*Math.Min(1.0,86400.0/(q.reset-now));
        }
        private string RenderAverage(Quota q,DailyBudget b,long now,bool fresh){
            double? share=failed||current!=null&&current.errors>0?null:RollingShare(q,now);
            long seconds=q==null?0:q.reset-now;
            bool tail=seconds>0&&seconds<86400;
            string name=tail?"重置前可用":"日均可用";
            string value=share.HasValue&&share.Value>=.005?share.Value.ToString("0.00",Inv)+"%":Pct(share);
            long? tokens=null;
            if(share.HasValue){
                if(share.Value==0)tokens=0;
                else if(b!=null&&b.valid&&b.tokenRate.HasValue&&b.tokenRate>0&&b.tokenRate<1e15)
                    tokens=(long)Math.Round(share.Value*b.tokenRate.Value);
            }
            string cap=Tokens(tokens,true)+" Token";
            Text("AverageHeading").Text=name;
            Text("AveragePct").Text=Pref.units==2?cap:value;
            Text("AveragePct").FontSize=Pref.units==2?19:value.Length>6?22:26;
            Text("AverageTokens").Text=Pref.units==0?cap:"";
            Text("AverageTokens").FontSize=cap.Length>13?12:14;
            string basis=q==null?"等待额度读数":seconds<=0?"等待新周期":!share.HasValue?"等待余额更新":
                (tail?"不足 24 小时":"每 24 小时均分")+" · 剩余 "+Pct(q.remaining);
            // The compact plan compares today's usage to the same benchmark
            // shown beside it. The account balance is already net of usage.
            double? spent=fresh&&b!=null?(double?)Math.Max(0,b.spent):null;
            double? target=tail?share+spent:share;
            double? left=tail?share:share-spent;
            bool over=left.HasValue&&left.Value<-.000001;
            bool rough=spent.HasValue&&b.partial;
            string approx=rough?"≈":"";
            double? percent=target.HasValue&&target.Value>0?100d*spent/target:
                spent.HasValue&&spent.Value>0&&target.HasValue?(double?)101:null;
            var accent=rough?Muted:Tint(percent);
            double? available=left.HasValue?(double?)Math.Max(0,left.Value):null;
            double? rate=b!=null&&b.tokenRate>0&&b.tokenRate<1e15?b.tokenRate:null;
            long? availableTokens=available==0?0L:available.HasValue&&rate.HasValue?
                (long?)Math.Round(available.Value*rate.Value):null;
            long? targetTokens=tail&&spent.HasValue&&availableTokens.HasValue?
                (long?)(b.tokens+availableTokens.Value):tokens;
            string spentText=approx+Pct(spent);
            string leftText=over?"超出 "+approx+Pct(-left):"还可用 "+(tail?"":approx)+Pct(available);
            Text("MiniAverage").Text=(tail?"本段 ":"日均 ")+(Pref.units==2?Tokens(targetTokens,true):tail?approx+Pct(target):value);
            Text("MiniSpent").Text="已用 "+(Pref.units==2&&spent.HasValue?Tokens(b.tokens,false):spentText);
            Text("MiniLeft").Text=Pref.units==2&&!over?"还可用 "+Tokens(availableTokens,true):leftText;
            Text("MiniLeft").Foreground=accent;
            var track=Part<Border>("MiniFill");
            track.Width=242*Portion(percent);
            track.Background=accent;
            string reference=Join(
                tail?"距重置不足 24 小时。本段合计为今天已用量加当前余额。":
                    "以当前日均为今天的参考上限。余额和距重置时间变化时，日均也会变化。",
                spent.HasValue?"今天 "+SpanText(b)+" 已用 "+spentText+"，"+leftText+"。":null,
                over?"按日均还可用 0%，超出部分已标红。":null,
                percent.HasValue&&target>0?"进度条已用 "+approx+Usage(percent)+"。":null,
                rough?"日初记录不完整，已用和余量只能估算。":null,
                availableTokens.HasValue?"按额度粗估还能用 "+Exact(availableTokens)+" Token。":null);
            Text("AverageBasis").Text=share.HasValue&&spent.HasValue&&!tail?
                "已用 "+spentText+" · "+leftText:basis;
            Text("UntilReset").Text=CountDown(seconds);
            string note=basis;
            if(share.HasValue){
                string clock=DateTimeOffset.FromUnixTimeSeconds(q.reset).LocalDateTime.ToString("yyyy/MM/dd HH:mm:ss");
                string asof=DateTimeOffset.FromUnixTimeSeconds(Math.Max(q.balanceAt,q.at)).LocalDateTime.ToString("HH:mm:ss");
                note=Join(q.Name+"剩余 "+Pct(q.remaining)+"，"+clock+" 重置。",
                    tail?"距离重置不足 24 小时，显示本期实际剩余总量。":
                    Pct(q.remaining)+" × 24 小时 ÷ "+(seconds/3600d).ToString("0.000",Inv)+" 小时 = "+value+"。",
                    "按当前余额和距重置的实际秒数计算，余额更新于 "+asof+"。",
                    tokens.HasValue?"按当前工作组合约合 "+Exact(tokens)+" Token，仅供粗估。":"Token 换算样本不足。",
                    "下方进度条单独统计今天这一段，到本地午夜或重置时结算。");
                if(q.balanceAt>q.at){
                    Text("Stamp").Text=asof.Substring(0,5)+" 核验";
                    Text("Stamp").ToolTip="余额由账户接口核验。上次用量采样 "+
                        DateTimeOffset.FromUnixTimeSeconds(q.at).LocalDateTime.ToString("MM/dd HH:mm:ss");
                    Text("RemainingTag").Text="剩余";
                }
            }
            Tip(Part<Grid>("Rolling"),Join(note,share.HasValue?reference:null));
            return Join(name+" "+(Pref.units==2?cap:value)+(Pref.units==0&&tokens.HasValue?" · "+cap:""),
                share.HasValue?reference:basis);
        }
        static string SpanText(DailyBudget b){
            if(b==null)return "";
            var s=DateTimeOffset.FromUnixTimeSeconds(b.start).LocalDateTime;
            var e=DateTimeOffset.FromUnixTimeSeconds(b.end).LocalDateTime;
            return s.ToString("HH:mm",Inv)+"–"+(e.Date>s.Date?"24:00":e.ToString("HH:mm",Inv));
        }
        static Brush Tint(double? pct){
            if(!pct.HasValue)return Muted;
            return pct>100?Coral:pct>=85?Orange:pct>=60?Yellow:Green;
        }
        static double Portion(double? value){return Math.Min(1,Math.Max(0,(value??0)/100));}
        static string Join(params string[] notes){return String.Join("\n",notes.Where(s=>!String.IsNullOrWhiteSpace(s)));}
        static void Tip(FrameworkElement target,string text){
            target.ToolTip=String.IsNullOrWhiteSpace(text)?null:new ToolTip{MaxWidth=410,
                Content=new TextBlock{Text=text,TextWrapping=TextWrapping.Wrap,Foreground=Brushes.Black,MaxWidth=380,
                    FontSize=12,LineHeight=19,FontFamily=new FontFamily("Segoe UI, Microsoft YaHei UI")},Background=Brushes.White};
        }
        internal void SetUnits(int selected){
            if(detail)ToggleDetails();
            if(history)ToggleHistory();
            double x=View.Left+W,y=View.Top+H;
            Pref.units=selected;Pref.small=false;SetMode();
            View.Left=x-W;View.Top=y-H;Fit();Save();Render();
            if(!View.IsVisible)Restore();
        }
        private void ShowHistory(){
            if(detail)ToggleDetails();
            if(!history)ToggleHistory();
        }
        internal void ToggleHistory(){
            double x=View.Left+W, y=View.Top+H;
            if(!history)previousPlace=new Point(View.Left,View.Top);
            bool original=!history||Math.Abs(View.Left-openedPlace.X)+Math.Abs(View.Top-openedPlace.Y)<3;
            history=!history;
            SetMode();
            View.Left=!history&&original?previousPlace.X:x-W;
            View.Top=!history&&original?previousPlace.Y:y-H;
            Fit();
            if(history){openedPlace=new Point(View.Left,View.Top);Render();}
        }
        // Notify only on a verified crossing seen during this session. Starting
        // up after an overrun, stale readings and incomplete days stay silent.
        internal bool Crossing(Quota q,long now){
            DailyBudget b=q==null?null:q.budget;
            if(b==null||!b.valid||b.partial||!b.ratio.HasValue||b.limit<=0||b.start>now||b.end<=now||
               q.at<b.start || q.at>now+30 || now-q.at>1800 || q.reset<=now||failed||current!=null&&current.errors>0)return false;
            string key=DateTimeOffset.FromUnixTimeSeconds(b.start).LocalDateTime.ToString("yyyyMMdd",Inv)
                        +"-"+q.minutes+"-"+q.reset/60;
            if(b.ratio<=100){belowBudget.Add(key);return false;}
            string[] sent=Pref.budgetNotices??new string[0];
            if(!belowBudget.Remove(key)||sent.Contains(key))return false;
            Pref.budgetNotices=(new[]{key}).Concat(sent).Take(32).ToArray();
            return true;
        }
        internal void RenderDaily(Quota q,long now){
            DailyBudget b=q==null?null:q.budget;
            bool expired=q==null||now>=q.reset||b==null||now>=b.end||b.start>now;
            // A fresh official reading can confirm an unchanged balance. The
            // separate rate display still uses the last observed usage sample.
            long sample=current!=null&&current.asof>0?current.asof:q!=null?q.at:0;
            bool fresh=!expired&&b.valid&&!failed&&(current==null||current.errors==0)&&now-sample<=1800;
            if(expired)b=null;
            var pct=b==null?null:b.ratio;
            var accent=fresh?Tint(pct):Muted;
            string daily=RenderAverage(q,b,now,fresh);
            bool restarted=b!=null&&Math.Abs(q.reset-60L*q.minutes-b.start)<=15&&
                DateTimeOffset.FromUnixTimeSeconds(b.start).LocalDateTime.TimeOfDay.TotalSeconds>15;
            Text("TodayHeading").Text=b!=null&&!fresh?"上次进度":restarted?"重置后进度":"今日进度";
            Text("TodayPeriod").Text=SpanText(b);
            Text("TodayPct").Text=(b!=null&&b.partial&&pct.HasValue?"≈":"")+Usage(pct);
            Text("TodayPct").FontSize=Text("TodayPct").Text.Length>=7?15:19;
            Text("TodayPct").Foreground=accent;
            var fill=Part<Border>("TodayFill");
            fill.Width=304*Portion(pct);fill.Background=accent;
            Text("TodayUsed").Text=b==null?"—":Pct(b.spent);
            Text("TodayLimit").Text=b==null?"—":Pct(b.limit);
            Text("TodayLeft").Text=b==null?"—":Pct(b.left);
            Text("TodayLeft").Foreground=Text("TokenLeft").Foreground=accent;
            Text("TokenUsed").Text=b==null?"—":Tokens(b.tokens,false);
            Text("TokenLimit").Text=b==null?"—":Tokens(b.tokLimit,true);
            Text("TokenLeft").Text=b==null?"—":Tokens(b.tokLeft,true);
            string note=b==null?"等待同周期的额度读数。":Join(
                "今天 "+SpanText(b)+" 的预算使用率 = 已用额度 ÷ 本时段固定预算。",
                restarted?"从本次重置开始按剩余时长分配至午夜。全天用量见近 7 日。":null,
                "本期今日已用 "+Pct(b.spent)+"，预算 "+Pct(b.limit)+"，"+(b.left<0?"超出 ":"剩余 ")+Pct(Math.Abs(b.left))+"。",
                b.partial?"日初缺少读数，今日分配和使用率为估计。":null,b.note);
            string conversion=b==null?null:Join("本机已用 "+Exact(b.tokens)+" Token。",
                "预算和剩余 Token 仅供粗估。历史回测偏差较大，超支以额度进度为准。",
                b.tokLimit.HasValue?"预算约 "+Exact(b.tokLimit)+" Token，"+(b.tokLeft.HasValue?"还可用约 "+Exact(b.tokLeft)+" Token。":"剩余待换算。"):"换算样本不足，暂不估计 Token 预算。",
                b.source);
            Tip(Part<Grid>("TodayTrack"),note);Tip(Part<Grid>("QuotaLine"),note);Tip(Text("TodayPct"),note);Tip(Text("TodayPeriod"),note);
            Tip(Part<Grid>("TokenLine"),conversion);
            string status=b==null?(current==null&&!failed?"正在读取":"等待数据"):!fresh?"待更新":b.status;
            string pace=b==null?"等待当前周期记录":!fresh?"仅展示上次读数，节奏预测暂停":b.pace;
            Text("PaceLabel").Text=status;Text("PaceLabel").Foreground=accent;
            Text("PaceTip").Text=pace;Part<Ellipse>("PaceDot").Fill=accent;
            Tip(Part<Grid>("TodayPace"),Join(status+" · "+pace,b==null?null:b.tip));
            if(b==null)Part<Grid>("Mini").ToolTip=Join(daily,Text("Estimate").ToolTip as string);
            if(b!=null){
                Part<Grid>("Mini").ToolTip=Join(daily,"本机已用 "+Exact(b.tokens)+" Token",
                    q.Name+"剩余 "+Pct(q.remaining)+"。双击展开可查看固定预算和预计时长。");
                if(Crossing(q,now)&&!test){
                    budgetBalloon=true;
                    Tray.ShowBalloonTip(6000,"Token Pulse · 今日预算已超出",
                        q.Name+"今日已用 "+Pct(b.spent)+"，预算 "+Pct(b.limit)+"。点击查看近 7 日明细。",Forms.ToolTipIcon.Warning);
                    Pref.Save();
                }
            }
            if(history)RenderHistory(q,b,status,pace,note,conversion);
        }

        void RenderHistory(Quota q,DailyBudget b,string status,string pace,string note,string conversion){
            Text("HistoryTitle").Text=(q==null?"用量":q.Name)+"  ·  "+(b==null?"当前周期尚无读数":"每日按最后一个时段展示，悬停查看全天用量与预算依据");
            Text("HistoryPace").Text=status+"  ·  "+pace;
            Text("HistoryQuota").Text=b==null?"等待当前周期记录":"今日已用 "+Pct(b.spent)+"，预算 "+Pct(b.limit)+"，"+(b.left<0?"超出 ":"剩余 ")+Pct(Math.Abs(b.left))+"。";
            Text("HistoryTokens").Text=b==null?"":"本机已用 "+Exact(b.tokens)+" Token"+(b.tokLimit.HasValue?"，预算约 "+Exact(b.tokLimit)+"。":"，暂无可靠换算。");
            Text("HistoryHint").Text="Token 换算偏差较大，请按额度进度控制用量。部分记录显示进度上限。";
            Tip(Text("HistoryPace"),b==null?null:b.tip);Tip(Text("HistoryQuota"),note);Tip(Text("HistoryTokens"),conversion);
            var rows=Part<StackPanel>("HistoryRows");rows.Children.Clear();
            if(b==null||b.days==null||!b.days.Any()){
                var loading=Label("正在等待可用的每日记录",Muted,13);
                loading.HorizontalAlignment=HorizontalAlignment.Center;loading.Margin=new Thickness(0,120,0,0);rows.Children.Add(loading);return;
            }
            int index=0;
            foreach(var day in b.days.Where(d=>d!=null).Take(7)){
                var row=new Grid{Height=47,Margin=new Thickness(6,0,6,0)};
                foreach(int width in new[]{50,124,127,103})row.ColumnDefinitions.Add(new ColumnDefinition{Width=new GridLength(width)});
                Brush color=Tint(day.ratio);
                var stamp=Label(day.label,index==0?Green:White,12.5,index==0);row.Children.Add(stamp);
                var bar=new StackPanel{VerticalAlignment=VerticalAlignment.Center};
                var caption=new Grid();
                var used=Label(Usage(day.ratio),color,12.5,true);used.HorizontalAlignment=HorizontalAlignment.Left;caption.Children.Add(used);
                var title=Label(day.status,Muted,10.5);title.HorizontalAlignment=HorizontalAlignment.Right;title.MaxWidth=65;caption.Children.Add(title);
                bar.Children.Add(caption);
                var track=new Grid{Margin=new Thickness(0,4,0,0),Height=5};
                track.Children.Add(new Border{CornerRadius=new CornerRadius(3),Background=Rail});
                track.Children.Add(new Border{CornerRadius=new CornerRadius(3),Background=color,Width=124*Portion(day.ratio),HorizontalAlignment=HorizontalAlignment.Left});
                bar.Children.Add(track);
                Grid.SetColumn(bar,1);row.Children.Add(bar);
                var quota=Label(Pct(day.spent)+" / "+Pct(day.limit),White,12);
                quota.HorizontalAlignment=HorizontalAlignment.Right;Grid.SetColumn(quota,2);row.Children.Add(quota);
                var tokens=Label(Tokens(day.tokens,false),White,12.5);
                tokens.HorizontalAlignment=HorizontalAlignment.Right;Grid.SetColumn(tokens,3);row.Children.Add(tokens);
                Tip(row,Join(day.label+" · "+day.status+"　"+Usage(day.ratio),day.note,
                    "已用额度 "+Pct(day.spent)+"　预算 "+Pct(day.limit),
                    day.tokens.HasValue?"本机记录 "+Exact(day.tokens)+" Token":"本机无完整读数",
                    day.tokLimit.HasValue?"预算约 "+Exact(day.tokLimit)+" Token":null));
                rows.Children.Add(new Border{CornerRadius=new CornerRadius(8),Background=index++==0?Shade:Brushes.Transparent,Child=row});
            }
        }
    }
}
