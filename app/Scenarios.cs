using System;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Globalization;
using System.Collections.Generic;

namespace TokenPulse {
    public sealed class Profile {
        public string model {get;set;}
        public string effort {get;set;}
        public string source {get;set;}
        public bool historical {get;set;}
        public bool priorFit {get;set;}
        public int samples {get;set;}
        public int minutes {get;set;}
        public double[] rates {get;set;}
        public int calibration {get;set;}
        public double delta {get;set;}
        public double? check {get;set;}
        public string method {get;set;}
        public int overlap {get;set;}
        public int sessions {get;set;}
        public string support {get;set;}
        public double calls {get;set;}
        public double? per100 {get;set;}
        public bool Sim {get{return !String.IsNullOrEmpty(source)&&model!=source;}}
        public bool Valid {get{return rates!=null&&rates.Length==3&&rates.All(v=>v>0&&v<1000000);}}
        public string Key {get{return model+"/"+effort;}}
    }
    internal sealed partial class Widget {
        internal bool detail;
        internal bool standard=true;
        private Point previousPlace,openedPlace;
        private int column=1;
        private string choice="";
        private int ratioIndex, dailyIndex;
        private readonly double[] ratios={1,1.5,2,0.5,0.75};
        private readonly int[] dailyHours={0,2,4,8};
        private readonly string[] loadNames={"轻度","常规","重度"};
        static readonly Brush White=BrushOf("#F1FCF5"), Green=BrushOf("#A0F8C7"), Muted=BrushOf("#BDD7CE"),
            Selected=BrushOf("#A2F0BF"),Dark=BrushOf("#0D3B2B"), Gold=BrushOf("#FFCA92");
        static Brush BrushOf(string color){
            var b=(SolidColorBrush)new BrushConverter().ConvertFromString(color);b.Freeze();return b;
        }
        internal void ToggleDetails(){
            double x=View.Left+W, y=View.Top+H;
            if(!detail) previousPlace=new Point(View.Left,View.Top);
            bool original=!detail||Math.Abs(View.Left-openedPlace.X)+Math.Abs(View.Top-openedPlace.Y)<3;
            detail=!detail;
            SetMode();
            View.Left=!detail&&original?previousPlace.X:x-W;
            View.Top=!detail&&original?previousPlace.Y:y-H;
            Fit();
            if(detail){
                openedPlace=new Point(View.Left,View.Top);
                choice="";column=1;
                Part<ScrollViewer>("ProfileScroll").ScrollToTop();
                Render();
            }
        }
        private void BindScenarios(){
            Click("Matched",delegate{SetComparison(true);});
            Click("Habit",delegate{SetComparison(false);});
            Click("Ratio",delegate{ratioIndex=(ratioIndex+1)%ratios.Length;FillDetails(Active);});
            for(int i=0;i<dailyHours.Length;i++){
                int index=i;
                Click("Daily"+index,delegate{dailyIndex=index;FillDetails(Active);});
            }
        }
        private void SetComparison(bool matched){
            if(standard==matched)return;
            standard=matched;
            Part<ScrollViewer>("ProfileScroll").ScrollToTop();
            FillDetails(Active);
        }
        private void LabelMode(Quota q,Profile[] rows){
            Part<Button>("Matched").Background=standard?Selected:Brushes.Transparent;
            Text("MatchedText").Foreground=standard?Dark:Muted;
            Part<Button>("Habit").Background=standard?Brushes.Transparent:Selected;
            Text("HabitText").Foreground=standard?Muted:Dark;
            string scope=current==null?"等待本机读数":"近 2 分钟有 "+current.active+" 个主会话、"+current.agents+" 个子任务活动。下表仅估算单个主会话。";
            var refRow=rows==null?null:rows.FirstOrDefault(p=>p.calls>0);
            string basis=q!=null?q.basis:null;
            Text("Per100").Visibility=standard?Visibility.Visible:Visibility.Collapsed;
            Text("Scope").Text=standard?"单会话每条用量按新增 500、缓存 15 万 Token 估算。三列为每小时条数。":scope;
            Text("Scope").ToolTip=standard&&!String.IsNullOrWhiteSpace(basis)?basis:scope;
            var quantiles=new string[]{"第 25 百分位","中位数","第 75 百分位"};
            for(int i=0;i<3;i++){
                var head=Text("Load"+i);
                double calls=refRow!=null?refRow.calls*(i==0?.5:i==1?1:2):0;
                head.Text=loadNames[i]+(standard&&calls>0?" · "+calls.ToString("0.#"):"");
                head.ToolTip=standard?"每小时主会话有效用量记录数。一次用户请求可能产生多条记录。":"本档本机任务量的"+quantiles[i];
            }
            Text("ScenarioFoot").Text=standard?"一次提问可能产生多条用量记录。匹配后仍有任务难度与输出差异。":
                "点击时长试算。每档按自己的历史分布计算，不能直接比较档位成本。";
        }
        private void ShowPlan(Quota q,Profile p){
            bool valid=p!=null&&p.Valid&&q!=null;
            bool history=current!=null&&current.daily.HasValue&&current.daily.Value>0;
            Part<Button>("Ratio").Visibility=!standard&&valid&&p.Sim?Visibility.Visible:Visibility.Collapsed;
            Text("RatioText").Text="假设 "+ratios[ratioIndex].ToString("0.##")+"×  ↻";
            Text("DailyText0").Text=history?"近 7 天 · "+Math.Max(1,Math.Round(current.daily.Value))+" 分":"历史不足";
            int pick=dailyIndex==0&&!history?1:dailyIndex;
            for(int i=0;i<dailyHours.Length;i++){
                var b=Part<Button>("Daily"+i);
                b.IsEnabled=valid&&(i>0||history);
                b.Background=i==pick&&valid?Selected:Brushes.Transparent;
                Text("DailyText"+i).Foreground=i==pick&&valid?Dark:Muted;
            }
            if(!valid){
                Text("DayResult").Text="等待足够样本再估算日均预算。";
                Text("DayBudget").Text="";
                return;
            }
            double hours=pick==0?current.daily.Value/60.0:dailyHours[pick];
            double days=(q.reset-q.at)/86400.0;
            double rate=RateFor(p,column);
            double spent=days*hours*rate;
            double limit=q.remaining/(days*rate);
            double daysLeft=q.remaining/(hours*rate);
            Text("DayResult").Foreground=spent<=q.remaining?Green:Gold;
            string reset=DateTimeOffset.FromUnixTimeSeconds(q.reset).LocalDateTime.ToString("MM/dd HH:mm");
            if(spent<=q.remaining){
                Text("DayResult").Text="可用到 "+reset+" 重置，预计剩余 "+(q.remaining-spent).ToString("0.#")+"%";
            }else{
                string end=DateTimeOffset.FromUnixTimeSeconds(q.at+(long)(daysLeft*86400)).LocalDateTime.ToString("MM/dd HH:mm");
                Text("DayResult").Text="预计 "+end+" 左右用完，提前约 "+(days-daysLeft>=1?
                    (days-daysLeft).ToString("0.#")+" 天":Math.Ceiling(24*(days-daysLeft))+" 小时");
            }
            int minutes=(int)Math.Floor(Math.Min(24,limit)*60);
            string duration=minutes<1?"不到 1 分钟":(minutes>=60?minutes/60+" 小时 ":"")+(minutes%60>0?minutes%60+" 分钟":"");
            Text("DayBudget").Text="按剩余周期均摊，每天最多约 "+duration+"。集中使用可能更早用完。";
        }
        static TextBlock Label(string text,Brush brush,double size,bool strong=false){
            return new TextBlock{Text=text,FontSize=size,Foreground=brush,
                VerticalAlignment=VerticalAlignment.Center,FontWeight=strong?FontWeights.SemiBold:FontWeights.Normal};
        }
        private string ClockText(double elapsed,Quota q){
            if(elapsed*3600>=q.reset-q.at)return "到重置";
            if(elapsed<.1)return "< 6 分";
            if(elapsed<1)return Math.Round(elapsed*60)+" 分";
            return elapsed.ToString("0.0",CultureInfo.InvariantCulture)+" 小时";
        }
        private double RateFor(Profile p,int col){
            return p.rates[col]*(!standard&&p.Sim?ratios[ratioIndex]:1);
        }
        private static string ScopeNote(Profile p){
            return "匹配 "+p.overlap+" / "+p.samples+" 条记录，来自 "+p.sessions+" 个会话"+
                   (String.IsNullOrWhiteSpace(p.support)?"":"  ·  证据"+p.support);
        }
        private static string CostNote(Profile p){
            if(!p.Valid||!p.per100.HasValue)return "可比样本不足，暂不估算每百条消耗。";
            double value=p.per100.Value;
            string amount=value>0&&value<.001?"不到 0.001":value.ToString("0.###",CultureInfo.InvariantCulture);
            return "每 100 条约消耗 "+amount+" 个百分点  ·  "+(p.method??"标准工作量")+
                (p.Sim?"（借用 "+ModelMark.Title(p.source)+"）":"");
        }
        private static string MissingNote(Profile p){
            if(p.method=="未校准")return "本模型暂无独立校准";
            if(p.overlap==0)return "无可比样本";
            return "匹配不足  ·  "+p.overlap+" 条 / "+p.sessions+" 个会话";
        }
        private void FillDetails(Quota q){
            var body=Part<StackPanel>("Profiles");
            body.Children.Clear();
            var groups=q==null?null:standard?q.matched:q.profiles;
            LabelMode(q,groups);
            string blocked=null;
            if(failed || (current!=null && current.errors>0)) blocked="用量读取不完整，已暂停预测";
            else if(q==null||lastDisplay>=q.reset)blocked="等待当前周期额度";
            else if(lastDisplay-q.at>1800)blocked="额度超过 30 分钟未更新";
            else if(q.remaining<=0)blocked="当前周期额度已用完";
            else if(current!=null&&(standard?current.matched_error:current.comparison_error))blocked="模型场景暂不可用，将自动重试";
            else if(groups==null||groups.Length==0)blocked=standard?"等待足够的同等工作量样本":"正在积累模型与推理强度记录";
            Text("CompareQuota").Text=q!=null&&q.reset>lastDisplay?q.Name+"剩余 "+q.remaining.ToString("0.#")+"%":"暂无新额度";
            if(blocked!=null){
                ShowPlan(q,null);
                var status=Label(blocked,Muted,14);status.HorizontalAlignment=HorizontalAlignment.Center;
                status.Margin=new Thickness(0,70,0,0);body.Children.Add(status);
                Text("Selection").Text="预测暂停";Text("Calibration").Text="";
                Text("Selection").Foreground=Muted;
                Text("Exposure").Text="";Text("Calibration").ToolTip=null;
                Text("ScenarioTime").ToolTip=null;Text("Exposure").ToolTip=null;
                Text("ScenarioTime").Text="获得新记录后自动恢复，无需重新启动。";
                return;
            }
            var marked=current==null?null:current.latest;
            string active=marked==null?"":marked.model+"/"+marked.effort;
            var selected=groups.FirstOrDefault(s=>s.Key==choice)??groups.FirstOrDefault(s=>s.Key==active)
                ??groups.FirstOrDefault(s=>s.Valid)??groups[0];
            foreach(var g in groups.GroupBy(p=>p.model)){
                var first=g.First();
                var heading=new Grid {Height=29,Margin=new Thickness(6,0,5,0)};
                heading.ColumnDefinitions.Add(new ColumnDefinition());
                heading.ColumnDefinitions.Add(new ColumnDefinition{Width=GridLength.Auto});
                var title=Label(ModelMark.Title(g.Key),White,13,true);
                heading.Children.Add(title);
                string origin=first.calibration==0?"校准样本不足":first.Sim?"模拟 · 借用 "+ModelMark.Title(first.source)+" 计量":first.priorFit?"历史校准":"本周期校准";
                bool simulated=first.Sim;
                if(standard){
                    var source=g.FirstOrDefault(p=>p.Valid&&p.Sim);
                    simulated=source!=null;
                    origin=simulated?"模拟 · 借用 "+ModelMark.Title(source.source)+" 计量":
                        !g.Any(p=>p.Valid)?"样本不足":String.Join(" / ",g.Where(p=>p.Valid).Select(p=>p.method).Where(x=>!String.IsNullOrWhiteSpace(x)).Distinct());
                }else if(first.Sim&&ratioIndex!=0)origin+=" ×"+ratios[ratioIndex].ToString("0.##");
                var mark=Label(origin,simulated?Gold:Green,11);
                Grid.SetColumn(mark,1);
                mark.MaxWidth=237;
                mark.ToolTip=origin;
                mark.HorizontalAlignment=HorizontalAlignment.Right;
                heading.Children.Add(mark);body.Children.Add(heading);
                foreach(var row in g){
                    var p=row;
                    bool isSelected=p.Key==selected.Key;
                    var grid=new Grid {Height=28};
                    grid.ColumnDefinitions.Add(new ColumnDefinition{Width=new GridLength(102)});
                    if(standard)grid.ColumnDefinitions.Add(new ColumnDefinition{Width=new GridLength(74)});
                    for(int i=0;i<3;i++)grid.ColumnDefinitions.Add(new ColumnDefinition());
                    string effort=ModelMark.Effort(p.effort);
                    var left=Label(effort+(p.Key==active?"  · 最近":p.historical?"  · 历史":""),p.Key==active?Green:Muted,12,p.Key==active);
                    left.Margin=new Thickness(7,0,0,0);
                    left.ToolTip=standard?ScopeNote(p)+"\n"+CostNote(p):
                        p.samples+" 组活动样本，每组 3 个活跃分钟。"+(p.historical?"取最近 31 天的任务量。":"取本周期任务量。");
                    grid.Children.Add(left);
                    int startColumn=standard?2:1;
                    if(standard){
                        string value="—";
                        if(p.Valid&&p.per100.HasValue)
                            value=p.per100.Value>0&&p.per100.Value<.01?"<0.01%":p.per100.Value.ToString("0.##")+"%";
                        var cost=Label(value,p.Sim?Gold:Green,12.5,true);
                        cost.HorizontalAlignment=HorizontalAlignment.Center;
                        cost.ToolTip=left.ToolTip;
                        Grid.SetColumn(cost,1);grid.Children.Add(cost);
                    }
                    if(p.Valid){
                        for(int j=0;j<3;j++){
                            int col=j;
                            double r=RateFor(p,col);
                            var cell=Label(ClockText(q.remaining/r,q),isSelected&&j==column?Dark:White,12.5,j==1);
                            var button=new Button{Content=cell,Width=Double.NaN,Height=26,HorizontalAlignment=HorizontalAlignment.Stretch,
                               Margin=new Thickness(2,0,2,0),Background=isSelected&&j==column?Selected:Brushes.Transparent};
                            button.ToolTip=ModelMark.Title(p.model)+" · "+effort+" · "+loadNames[col]+"\n每小时约消耗 "+r.ToString("0.00")+" 个百分点"+
                               (p.Sim?"\n模拟值，未测得该模型的本周期额度速度。":"")+
                               (standard?"\n"+CostNote(p)+"\n"+ScopeNote(p):"");
                            button.Click+=delegate{choice=p.Key;column=col;FillDetails(Active);};
                            Grid.SetColumn(button,j+startColumn);
                            grid.Children.Add(button);
                        }
                    }else{
                        var missing=Label(standard?MissingNote(p):p.samples<4?"样本不足  ·  "+p.samples+"/4 组":"等待本周期校准",Muted,12);
                        missing.ToolTip=left.ToolTip;
                        missing.HorizontalAlignment=HorizontalAlignment.Center;
                        Grid.SetColumn(missing,startColumn);Grid.SetColumnSpan(missing,3);grid.Children.Add(missing);
                    }
                    body.Children.Add(new Border{CornerRadius=new CornerRadius(8),Child=grid,
                        Background=isSelected?BrushOf("#18FFFFFF"):Brushes.Transparent});
                }
            }
            string desc=ModelMark.Title(selected.model)+" · "+ModelMark.Effort(selected.effort)+" · "+loadNames[column];
            Text("Selection").Text=desc+(selected.Sim?"   模拟":"");
            Text("Selection").Foreground=selected.Sim?Gold:Green;
            string summary;
            if(selected.Valid){
                double r=RateFor(selected,column);
                double hours=q.remaining/r;
                if(hours*3600>=q.reset-q.at){
                    var end=Math.Max(0,q.remaining-r*(q.reset-q.at)/3600);
                    summary="可用到重置，预计还剩 "+end.ToString("0.#")+"%";
                }else{
                    var eta=DateTimeOffset.FromUnixTimeSeconds(q.at+(long)(3600*hours)).LocalDateTime;
                    summary="连续使用约 "+ClockText(hours,q)+"，"+eta.ToString("MM/dd HH:mm")+" 左右用完";
                }
                summary+="  ·  "+r.ToString("0.00")+"% / 小时";
            }else summary="样本不足，不能给出可靠时长。";
            Text("ScenarioTime").Text=summary;
            Text("ScenarioTime").ToolTip=summary;
            Text("Exposure").Text=standard?CostNote(selected):"每组 3 个活跃分钟  ·  该档历史共 "+selected.minutes+" 个活跃分钟";
            Text("Exposure").ToolTip=Text("Exposure").Text;
            Text("Calibration").Text=standard?ScopeNote(selected):(selected.historical?"近 31 天":"本周期")+"共 "+selected.samples+" 组任务量样本  ·  "
                  +(selected.Sim?"假定单位消耗为参考模型的 "+ratios[ratioIndex].ToString("0.##")+" 倍":(selected.priorFit?"历史校准采用 ":"校准采用 ")+selected.calibration+" 段同模型记录");
            ShowPlan(q,selected);
            Text("Calibration").ToolTip=standard?q.basis:selected.check.HasValue?"留出最后四分之一的时间段，逐段平均误差约 "+selected.check.Value.ToString("0.00")+" 个百分点。此数值不代表续航准确度。":"校准样本较少，暂不能评估误差。";
        }
    }
}
