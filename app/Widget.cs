// Token Pulse · 本地 Windows 悬浮窗。使用 .NET Framework 4.8 自带的 WPF。
using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Diagnostics;
using System.Globalization;
using System.Reflection;
using System.Windows;
using System.Windows.Input;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Media;
using System.Windows.Markup;
using System.Windows.Threading;
using System.Windows.Interop;
using System.Web.Script.Serialization;
using Forms = System.Windows.Forms;
using Drawing = System.Drawing;
using Path = System.IO.Path;
using ShapePath = System.Windows.Shapes.Path;
using Ellipse = System.Windows.Shapes.Ellipse;
using WinButton = System.Windows.Controls.Button;

[assembly:AssemblyTitle("Token Pulse")]
[assembly:AssemblyProduct("Token Pulse · Codex")]
[assembly:AssemblyDescription("Windows 本机 Codex 额度小窗")]
[assembly:AssemblyVersion("4.1.2.0")]

namespace TokenPulse {
    public sealed class Quota {
        public DailyBudget budget {get;set;}
        public Profile[] profiles {get;set;}
        public Profile[] matched {get;set;}
        public string basis {get;set;}
        public int minutes {get;set;}
        public long at {get;set;}
        public long balanceAt {get;set;}
        public long reset {get;set;}
        public double remaining {get;set;}
        public double? r1 {get;set;}
        public double? r6 {get;set;}
        public double? r0 {get;set;}
        public double? next60 {get;set;}
        public int span1 {get;set;}
        public int span6 {get;set;}
        public int span0 {get;set;}

        public string Name {
            get {
                if(minutes == 10080) return "周额度";
                if(minutes == 1440) return "日额度";
                if(minutes % 1440 == 0) return minutes/1440 + " 天额度";
                return minutes % 60 == 0 ? (minutes/60 + " 小时额度") : (minutes+" 分钟额度");
            }
        }
        public double? Rate(int sample) { return sample==1?r1:sample==0?r0:r6; }
        public int Span(int sample) { return sample==1?span1:sample==0?span0:span6; }
    }
    public sealed class ModelMark {
        public string model {get;set;}
        public string effort {get;set;}
        public long at {get;set;}
        public static string Title(string raw){
            if(String.IsNullOrWhiteSpace(raw))return "模型未知";
            if(!raw.StartsWith("gpt-",StringComparison.OrdinalIgnoreCase))return raw;
            return "GPT-"+CultureInfo.InvariantCulture.TextInfo.ToTitleCase(raw.Substring(4).Replace('-',' '));
        }
        public static string Effort(string value){
            if(String.IsNullOrWhiteSpace(value)||value=="unknown")return "强度未知";
            if(value=="xhigh")return "XHigh";
            return Char.ToUpperInvariant(value[0])+value.Substring(1);
        }
    }
    public sealed class ResetInfo {
        public int? available {get;set;}
        public long? expires {get;set;}
        public long @checked {get;set;}
        public string headline {get;set;}
        public bool valid {get;set;}
        public bool alert {get;set;}
        public string identity {get;set;}

        public bool Recent(long now){
            return @checked>0 && @checked<=now+60 && now-@checked<=1800;
        }
        public bool Confirmed(long now){
            return valid && Recent(now) && available.HasValue && available.Value>=0
                   && (!expires.HasValue || expires.Value>now);
        }
        public string Stamp(long now){
            if(@checked<=0 || @checked>now+60)return "";
            var day=DateTimeOffset.FromUnixTimeSeconds(@checked).LocalDateTime;
            var today=DateTimeOffset.FromUnixTimeSeconds(now).LocalDateTime.Date;
            return day.ToString(day.Date==today?"HH:mm":"MM/dd HH:mm",CultureInfo.InvariantCulture);
        }
    }
    public sealed class Reading {
        public ResetInfo resetInfo {get;set;}
        public bool matched_error {get;set;}
        public double? daily {get;set;}
        public bool comparison_error {get;set;}
        public ModelMark latest {get;set;}
        public int active {get;set;}
        public int agents {get;set;}
        public bool failed {get;set;}
        public long asof {get;set;}
        public int errors {get;set;}
        public Quota[] windows {get;set;}
    }
    public sealed class Preferences {
        public int units {get;set;}
        public string[] budgetNotices {get;set;}
        public string lastNotice {get;set;}
        public bool small {get;set;}
        public bool top {get;set;}
        public int sample {get;set;}
        public int bucket {get;set;}
        public double? right {get;set;}
        public double? bottom {get;set;}
        public Preferences(){top=true;sample=6;bucket=10080;}
        private static readonly string file=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"TokenPulse","window-v1.json");
        public static Preferences Load(){
            try {
                var p=new JavaScriptSerializer().Deserialize<Preferences>(File.ReadAllText(file));
                if(p!=null && (p.sample==0||p.sample==1||p.sample==6))return p;
            }catch{}
            return new Preferences();
        }
        public void Save(){
            try{
                Directory.CreateDirectory(Path.GetDirectoryName(file));
                File.WriteAllText(file,new JavaScriptSerializer().Serialize(this),Encoding.UTF8);
            }catch(IOException){}catch(UnauthorizedAccessException){}
        }
    }

    // 每次只发一个请求。后台进程只接受固定的 refresh/quit 指令，退出时由管道通知。
    internal sealed class Source : IDisposable {
        public static readonly string BaseDir=AppDomain.CurrentDomain.BaseDirectory;
        public static string Python(){
            string root=Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string[] common={@"D:\Python313\python.exe",Path.Combine(root,@"Programs\Python\Python313\python.exe"),
                Path.Combine(root,@"Programs\Python\Python312\python.exe"),Path.Combine(root,@"Programs\Python\Python311\python.exe")};
            foreach(string file in common) if(File.Exists(file)) return file;
            foreach(string path in (Environment.GetEnvironmentVariable("PATH")??"").Split(';')){
                try{
                    string folder=path.Trim().Trim('"');
                    if(!Path.IsPathRooted(folder)||folder.EndsWith("WindowsApps",StringComparison.OrdinalIgnoreCase))continue;
                    string file=Path.Combine(folder,"python.exe");
                    if(File.Exists(file))return file;
                }catch(ArgumentException){}
            }
            throw new FileNotFoundException("Python 3.10+");
        }
        internal static ProcessStartInfo Command(string file,string args){
            string script=Path.Combine(BaseDir,"app",file);
            if(!File.Exists(script))throw new FileNotFoundException(file);
            return new ProcessStartInfo(Python(),"-E -s -S -B \""+script+"\" "+args) {
                WorkingDirectory=BaseDir,UseShellExecute=false,CreateNoWindow=true,WindowStyle=ProcessWindowStyle.Hidden
            };
        }
        private Process worker;
        private volatile bool disposed;
        private readonly object gate=new object();
        private volatile bool busy;
        public bool Busy {get{return busy;}}
        public void Read(Action<Reading> callback){
            if(disposed||busy)return;
            busy=true;
            Task.Run(delegate{
                Reading r=null;
                try{
                    Process p;
                    lock(gate){
                        if(disposed)return;
                        if(worker==null || worker.HasExited){
                            Stop(false);
                            var info=Command("widget_data.py","--watch --account");
                            info.RedirectStandardInput=true;
                            info.RedirectStandardOutput=true;
                            info.RedirectStandardError=true;
                            worker=Process.Start(info);
                            worker.BeginErrorReadLine();
                        }
                        else {
                            worker.StandardInput.WriteLine("refresh");
                            worker.StandardInput.Flush();
                        }
                        p=worker;
                    }
                    var response=p.StandardOutput.ReadLineAsync();
                    if(!response.Wait(25000)||String.IsNullOrWhiteSpace(response.Result))throw new IOException();
                    r=new JavaScriptSerializer().Deserialize<Reading>(response.Result);
                    if(r==null || r.failed || r.windows==null)throw new InvalidDataException();
                }catch{
                    lock(gate)Stop(true);
                    r=new Reading{failed=true};
                }finally{busy=false;}
                if(!disposed) callback(r);
            });
        }
        private void Stop(bool timedOut){
            var p=worker;
            worker=null;
            if(p==null)return;
            try{
                if(!p.HasExited){
                    if(timedOut)p.Kill();
                    else {p.StandardInput.WriteLine("quit");p.StandardInput.Close();}
                }
            }catch{}
            p.Dispose();
        }
        public void Dispose(){
            disposed=true;
            lock(gate)Stop(false);
        }
    }

    internal sealed class Projection {
        public string Primary="正在读取",Compact="正在读取",Hint="正在读取本机用量",Title="预计可连续使用";
        public string Percent="—",Reset="等待重置时间",Stamp="连接中",Caption="剩余",Detail="双击可折叠，右键打开菜单";
        public bool Warn,Quiet;
        public double Fraction;
        public int Minutes=-1;
        public static long Now(){return DateTimeOffset.UtcNow.ToUnixTimeSeconds();}
        private static string Clock(long time,string format){
            return DateTimeOffset.FromUnixTimeSeconds(time).LocalDateTime.ToString(format,CultureInfo.InvariantCulture);
        }
        private void State(string title,string line, bool quiet){
            Primary=Compact=title; Hint=line; Quiet=quiet;Minutes=-1;
        }
        public static Projection Calculate(Quota q, int sample,long now, bool loaded,bool failed,int errors){
            var v=new Projection();
            if(!loaded && !failed)return v;
            if(q==null){
                v.State(failed?"读取失败":"等待记录",failed?"请检查 Python 和 app 文件夹":"使用 Codex 后自动更新",true);
                v.Stamp=failed?"稍后重试":"暂无数据";
                v.Detail=failed?"无法读取本机记录。请保留 app 目录并安装 Python 3.10 或以上版本。":"暂未检测到本机 Codex 额度记录。";
                return v;
            }
            v.Stamp=Clock(q.at,"HH:mm")+" 采样";
            if(now>=q.reset){
                v.State("等待重置","等待新周期的首次记录",true);
                v.Stamp="周期已结束";v.Caption="待更新";v.Reset="上期 "+Clock(q.reset,"MM/dd HH:mm");
                v.Detail="重置时间已到。新的用量记录出现后再显示新周期额度。";
                return v;
            }
            double left=Math.Max(0,Math.Min(100,q.remaining));
            v.Percent=left.ToString("0.#",CultureInfo.InvariantCulture)+"%";
            v.Fraction=left/100.0;
            v.Reset=Clock(q.reset,"MM/dd HH:mm")+" 重置";
            v.Warn=left<=15;
            var speed=q.Rate(sample);
            var stamp=Clock(q.at,"MM/dd HH:mm:ss");
            if(failed || now-q.at>1800 || errors>0){
                v.Caption="上次剩余";
                v.Title="预测已暂停";
                v.State(failed||errors>0?"读取异常":"等待更新",failed||errors>0?"保留上次用量，自动重试":"超过 30 分钟无新记录",true);
                v.Stamp="上次 "+Clock(q.at,"HH:mm");
                v.Detail="最近有效采样："+stamp+"。等待最新额度记录。";
            }else if(left<=0){
                v.State("额度用完","等待下次重置",false);
                v.Detail="已用完该周期额度。"+v.Reset;
            }else if(!speed.HasValue||speed.Value<=0){
                v.State("采样中","用量变化后自动估算",true);
                v.Detail="需要至少 3 个采样点、跨度 10 分钟、消耗 2 个百分点。可在菜单中调整取样范围。";
            }else{
                double rate=speed.Value;
                long finish=q.at+(long)Math.Round(left/rate*3600);
                string basis="按近 "+(q.Span(sample)/3600.0).ToString("0.#",CultureInfo.InvariantCulture)+" 小时均速，每小时消耗 "+rate.ToString("0.##",CultureInfo.InvariantCulture)+" 个百分点。";
                if(finish>=q.reset){
                    double atReset=Math.Max(0,left-rate*(q.reset-q.at)/3600.0);
                    v.State("可用到重置","预计届时剩 "+atReset.ToString("0.#",CultureInfo.InvariantCulture)+"%",false);
                    v.Title="按当前消耗速度";
                }else if(finish<=now){
                    v.State("等待更新","需新的额度读数",true);
                }else{
                    double remain=(finish-now)/60.0;
                    int m=remain<15?(int)Math.Ceiling(remain):Math.Max(5,(int)Math.Round(remain/5,MidpointRounding.AwayFromZero)*5);
                    v.Minutes=m;
                    v.Primary=(m>=60?m/60+" 小时":"")+(m%60!=0?(m>=60?" ":"")+m%60+" 分钟":"");
                    v.Compact="约 "+(m>=60?m/60+(m%60==0?" 小时":"时"):"")+(m%60>0?m%60+(m>=60?"分":" 分钟"):"");
                    var today=Clock(now,"yyyyMMdd")==Clock(finish,"yyyyMMdd");
                    v.Hint=(today?"今天 "+Clock(finish,"HH:mm"):Clock(finish,"MM/dd HH:mm"))+" 左右用完";
                    v.Warn=v.Warn || remain<60;
                }
                v.Detail=basis+"\n"+v.Primary+" · "+v.Hint+"\n最后采样 "+stamp;
            }
            if(!failed&&errors==0&&left>0&&now-q.at<=1800&&q.next60.HasValue&&q.next60.Value>=0&&q.next60.Value<=100){
                v.Detail+="\nV3.3 未来 1 小时预计消耗 "+q.next60.Value.ToString("0.##",CultureInfo.InvariantCulture)+" 个百分点（实验）";
            }
            return v;
        }
    }


    // Only change the current user's login shortcut after an explicit menu selection.
    internal static class LoginShortcut {
        private static string FileName {get{return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Startup),"Token Pulse - Codex.lnk");}}
        private static string Exe {get{return Assembly.GetExecutingAssembly().Location;}}
        public static bool Enabled {get{return File.Exists(FileName);}}
        public static void Toggle(){
            dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
            dynamic link=shell.CreateShortcut(FileName);
            if(Enabled){
                string destination=link.TargetPath;
                if(!String.Equals(destination,Exe,StringComparison.OrdinalIgnoreCase))
                    throw new IOException("同名启动快捷方式已存在，未进行修改。");
                File.Delete(FileName);
            }else{
                link.TargetPath=Exe;link.WorkingDirectory=Source.BaseDir;
                link.Description="Token Pulse · Codex 用量小窗";link.IconLocation=Exe+",0";
                link.Save();
            }
        }
    }

    internal sealed partial class Widget : IDisposable {
        internal readonly Window View;
        internal readonly Preferences Pref;
        internal readonly Source Input=new Source();
        internal readonly Forms.NotifyIcon Tray;
        private readonly DispatcherTimer timer;
        private readonly Drawing.Icon trayIcon;
        private readonly Forms.ContextMenuStrip menu;
        private readonly Drawing.Font menuFont;
        private Reading current;
        private bool failed,disposed;
        private long nextUpdate;
        private long lastDisplay;
        private readonly bool test;
        private Quota Active {
            get {
                if(current==null||current.windows==null)return null;
                return current.windows.FirstOrDefault(q=>q.minutes==Pref.bucket)??current.windows.FirstOrDefault();
            }
        }
        internal T Part<T>(string id) where T:class{return (T)View.FindName(id);}
        private TextBlock Text(string id){return Part<TextBlock>(id);}
        private void Click(string id,Action a){Part<WinButton>(id).Click+=delegate{a();};}
        internal Widget(bool testing){
            test=testing;
            Pref=test?new Preferences():Preferences.Load();
            using(var xaml=Assembly.GetExecutingAssembly().GetManifestResourceStream("Widget.xaml"))
                View=(Window)XamlReader.Load(xaml);
            View.Topmost=Pref.top;
            View.SourceInitialized+=delegate{Place();};
            View.Closed+=delegate{Dispose();};
            View.MouseRightButtonUp+=delegate(object o,MouseButtonEventArgs e){e.Handled=true;ShowMenu();};
            View.MouseLeftButtonDown+=delegate(object o,MouseButtonEventArgs e){
                if(detail&&Part<ScrollViewer>("ProfileScroll").IsMouseOver)return;
                if(e.ClickCount==2){ToggleSize();e.Handled=true;return;}
                if(e.LeftButton==MouseButtonState.Pressed){
                    var p=new Point(View.Left,View.Top);
                    try { View.DragMove(); }catch(InvalidOperationException){}
                    if(Math.Abs(View.Left-p.X)+Math.Abs(View.Top-p.Y)>1){Fit();Save();}
                }
            };
            View.KeyDown+=delegate(object o,KeyEventArgs e){
                if(e.Key==Key.Escape){if(history)ToggleHistory();else if(detail)ToggleDetails();else View.Hide();}
                if(e.Key==Key.F5)Refresh();
                if(e.Key==Key.F10)ShowMenu();
            };
            Click("Refresh",Refresh);Click("Collapse",ToggleSize);Click("Expand",ToggleSize);
            Click("More",ShowMenu);Click("HideToTray",View.Hide);
            Click("Compare",ToggleDetails); Click("Return",ToggleDetails);
            Click("ShowReset",OpenReset);
            Click("ShowReport",OpenDailyReport); Click("DetailReport",OpenReport);
            Click("HistoryReturn",ToggleHistory);Click("HistoryOpen",ToggleHistory);
            Click("HistoryReport",OpenDailyReport);
            if(Pref.units<0||Pref.units>2)Pref.units=0;
            BindScenarios();
            SetMode();
            menuFont=new Drawing.Font("Microsoft YaHei UI",9.5f,Drawing.FontStyle.Regular,Drawing.GraphicsUnit.Point);
            menu=new Forms.ContextMenuStrip{Font=menuFont,ShowImageMargin=false,ShowCheckMargin=true,RenderMode=Forms.ToolStripRenderMode.System};
            trayIcon=Drawing.Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location);
            Tray=new Forms.NotifyIcon{Icon=trayIcon,Text="Token Pulse · Codex",Visible=!test};
            Tray.BalloonTipClicked+=delegate{if(budgetBalloon){Restore();ShowHistory();}else OpenReset();};
            Tray.MouseClick+=delegate(object o,Forms.MouseEventArgs e){
                if(e.Button==Forms.MouseButtons.Right)ShowMenu();
                if(e.Button==Forms.MouseButtons.Left)Restore();
            };
            timer=new DispatcherTimer(DispatcherPriority.Background,View.Dispatcher);
            timer.Interval=TimeSpan.FromSeconds(1);
            timer.Tick+=delegate{
                var now=Projection.Now();
                if(now>=nextUpdate || now<nextUpdate-12)Refresh();
                if(now-lastDisplay>=10 || now<lastDisplay)Render();
            };
            if(!test)Microsoft.Win32.SystemEvents.DisplaySettingsChanged+=OnDisplayChanged;
            Render();
        }
        private void OnDisplayChanged(object o,EventArgs e){
            if(!disposed)View.Dispatcher.BeginInvoke(new Action(Fit));
        }
        internal void Start(){
            View.Show();timer.Start();Refresh();
        }
        internal void Refresh(){
            if(disposed||Input.Busy)return;
            nextUpdate=Projection.Now()+10;
            Part<WinButton>("Refresh").IsEnabled=false;
            Input.Read(delegate(Reading reading){
                if(disposed)return;
                View.Dispatcher.BeginInvoke(new Action(delegate{
                    if(disposed)return;
                    failed=reading==null||reading.failed;
                    if(!failed)current=reading;
                    Part<WinButton>("Refresh").IsEnabled=true;
                    Render();
                }));
            });
        }
        internal void Render(){
            lastDisplay=Projection.Now();
            var q=Active;
            var v=Projection.Calculate(q,Pref.sample,lastDisplay,current!=null,failed,current==null?0:current.errors);
            Paint(q,v);
            UpdateModel(q,v);
            RenderReset(current==null?null:current.resetInfo,lastDisplay);
            RenderDaily(q,lastDisplay);
            if(detail)FillDetails(q);
        }
        private void OpenReset(){OpenDocument("Reset.html");}
        private void OpenDailyReport(){OpenDocument("Daily.html");}
        private void OpenReport(){OpenDocument("Backtest.html");}
        private void OpenDocument(string name){
            string file=Path.Combine(Source.BaseDir,name);
            try{
                if(!File.Exists(file))throw new FileNotFoundException();
                using(var p=Process.Start(new ProcessStartInfo(file){UseShellExecute=true})){}
            }catch{
                MessageBox.Show(View,"无法打开 "+name+"。请确认文件位于程序同一目录，并已安装浏览器。","Token Pulse");
            }
        }
        internal void RenderReset(ResetInfo info,long now){
            bool confirmed=info!=null&&info.Confirmed(now)&&!failed;
            bool notified=info!=null&&info.alert&&info.Recent(now)&&!failed;
            string stamp=info==null?"":info.Stamp(now);
            string headline=info==null?null:info.headline;
            string expiry="";
            if(info!=null&&info.expires.HasValue&&info.expires.Value>0&&info.expires.Value<253402214400L){
                expiry="\n最早到期时间 "+DateTimeOffset.FromUnixTimeSeconds(info.expires.Value).LocalDateTime.ToString("yyyy/MM/dd HH:mm");
                if(info.expires.Value<=now)notified=false;
            }
            string state=confirmed?info.available.Value+" 次":"未核实";
            string infoTime=stamp==""?"":stamp+(confirmed?" 核验":" 核查");
            Text("CreditCount").Text=state;
            Text("CreditCount").Foreground=confirmed&&info.available.Value>0?Green:Muted;
            Text("CreditStamp").Text=notified?"有新通知":infoTime;
            Text("CreditStamp").Foreground=notified?Gold:Muted;
            Part<WinButton>("ShowReset").ToolTip="额外重置机会 "+state+
                (String.IsNullOrWhiteSpace(infoTime)?"":" · "+infoTime)+expiry+
                (String.IsNullOrWhiteSpace(headline)?"":"\n"+headline)+
                "\n点击查看官方通知与适用范围，不会执行重置。";
            if(notified&&!test&&!String.IsNullOrWhiteSpace(info.identity)&&Pref.lastNotice!=info.identity){
                string content=String.IsNullOrWhiteSpace(headline)?"已核实额外重置通知，点击查看详情。":headline;
                budgetBalloon=false;
                Tray.ShowBalloonTip(6000,"Token Pulse · 重置通知",content.Substring(0,Math.Min(150,content.Length)),Forms.ToolTipIcon.Info);
                Pref.lastNotice=info.identity;
                Pref.Save();
            }
        }
        private void UpdateModel(Quota q,Projection v){
            ModelMark m=current==null?null:current.latest;
            bool recent=m!=null&&!failed&&lastDisplay-m.at<=120;
            string title=m==null?(current==null&&!failed?"正在读取模型":"暂无主会话"):ModelMark.Title(m.model);
            string strength=m==null?"":ModelMark.Effort(m.effort);
            string status="";
            if(current!=null){
                if(current.agents>0)status=current.agents+" 子任务";
                else if(current.active>1) status=current.active+" 会话";
                else status=recent?"主会话":m!=null?"上次":"";
            }
            Text("Model").Text=(!recent&&m!=null&&status!="上次"?"上次 ":"")+title;
            Text("Effort").Text=strength;
            Text("Activity").Text=status;
            Text("MiniModel").Text=(m!=null&&!recent?"上次 ":"")+title+(m==null?"":" · "+strength);
            string explanation=m!=null?"最近主会话记录于 "+DateTimeOffset.FromUnixTimeSeconds(m.at).LocalDateTime.ToString("MM/dd HH:mm:ss")+
                "\n"+m.model+" · "+strength+"\n近 2 分钟有 "+current.active+" 个主会话和 "+current.agents+" 个子任务活动。\n实际显示最近发送请求的主会话，未发送的模型选择无法读取。":"等待主会话的模型和推理强度记录";
            Part<Border>("ModelLine").ToolTip=explanation;
            if(v.Minutes>=0)Text("EstimateLabel").Text="按账户均速还可用";
            if(m!=null){
                string tray=title+" · "+strength+"   "+v.Percent+"   "+v.Compact;
                Tray.Text=tray.Substring(0,Math.Min(63,tray.Length));
            }
        }
        private void DisplayDuration(Projection v){
            var t=Text("Estimate");
            t.Inlines.Clear();
            if(v.Minutes<0){
                t.FontSize=v.Primary.Length>5?16:18;
                t.Text=v.Primary;
            }else{
                int m=v.Minutes;
                t.FontSize=m>=6000?17:19;
                if(m>=60){
                    t.Inlines.Add(new Run((m/60).ToString()));
                    t.Inlines.Add(new Run(m%60>0?" 小时 ":" 小时"){FontSize=13,FontWeight=FontWeights.Normal});
                }
                if(m%60>0){
                    t.Inlines.Add(new Run((m%60).ToString()));
                    t.Inlines.Add(new Run(m>=60?" 分":" 分钟"){FontSize=13,FontWeight=FontWeights.Normal});
                }
            }
        }
        internal void Paint(Quota q,Projection v){
            var color=v.Quiet?Color.FromRgb(176,203,193):v.Warn?Color.FromRgb(255,193,126):Color.FromRgb(161,247,200);
            var tint=new SolidColorBrush(color);tint.Freeze();
            Text("Bucket").Text=q==null?"用量":q.Name;
            Text("Percent").Text=Text("MiniPct").Text=v.Percent;
            Text("Percent").FontSize=v.Percent.Length>4?19:v.Percent.Length==4?21:24;
            Text("MiniCycle").Text=q==null?"余额":q.minutes==10080?"周余":q.minutes==1440?"日余":q.Name.Replace("额度","余");
            Text("RemainingTag").Text=v.Caption;
            Text("EstimateLabel").Text=v.Title;
            DisplayDuration(v);
            Text("Finish").Text=v.Hint;
            Text("Reset").Text=v.Reset;
            Text("Stamp").Text=v.Stamp;
            Text("Finish").Foreground=Text("MiniPct").Foreground=tint;
            Part<Ellipse>("StatusDot").Fill=tint;
            var path=Part<ShapePath>("Gauge");
            path.Stroke=tint;
            if(v.Fraction<=0)path.Data=null;
            else if(v.Fraction>=1)path.Data=new EllipseGeometry(new Point(41,41),38,38);
            else {
                double angle=2*Math.PI*v.Fraction;
                var arc=new StreamGeometry();
                using(var g=arc.Open()){
                    g.BeginFigure(new Point(41,3),false,false);
                    g.ArcTo(new Point(41+38*Math.Sin(angle),41-38*Math.Cos(angle)),new Size(38,38),0,
                        v.Fraction>.5,SweepDirection.Clockwise,true,false);
                }
                arc.Freeze();path.Data=arc;
            }
            string hint=Text("Bucket").Text+" · "+v.Caption+" "+v.Percent+"\n"+v.Detail+"\n"+v.Reset+"  |  双击切换大小，右键打开菜单";
            var mini=Part<Grid>("Mini");
            if(!String.Equals((string)mini.ToolTip,hint,StringComparison.Ordinal)){
                mini.ToolTip=hint;Text("Estimate").ToolTip=v.Detail;
                Text("Finish").ToolTip=v.Detail;Text("Stamp").ToolTip="每 10 秒检查一次本机记录。采样时间指最后一次额度记录。";
                Text("Percent").ToolTip=v.Detail;
            }
            Tray.Text="Codex "+Text("Bucket").Text+" "+v.Percent+" · "+v.Compact;
        }
        private void Save(){
            if(test)return;
            Pref.right=View.Left+View.ActualWidth;Pref.bottom=View.Top+View.ActualHeight;
            Pref.Save();
        }
        private void SetMode(){
            Part<Grid>("Normal").Height=NormalHeight;
            Part<Grid>("QuotaLine").Visibility=Pref.units==2?Visibility.Collapsed:Visibility.Visible;
            Part<Grid>("TokenLine").Visibility=Pref.units==1?Visibility.Collapsed:Visibility.Visible;
            Part<Grid>("Normal").Visibility=Pref.small||detail||history?Visibility.Collapsed:Visibility.Visible;
            Part<Grid>("Mini").Visibility=Pref.small&&!detail&&!history?Visibility.Visible:Visibility.Collapsed;
            Part<Grid>("Details").Visibility=detail?Visibility.Visible:Visibility.Collapsed;
            Part<Grid>("History").Visibility=history?Visibility.Visible:Visibility.Collapsed;
            Part<Border>("Frame").LayoutTransform=Zoom<1?new ScaleTransform(Zoom,Zoom):Transform.Identity;
            Part<Border>("Frame").CornerRadius=new CornerRadius(Pref.small&&!detail&&!history?15:19);
            View.UpdateLayout();
        }
        private double NormalHeight {get{return Pref.units==0?425:401;}}
        private double BoxW {get{return history?440:detail?458:Pref.small?266:338;}}
        private double BoxH {get{return history?564:detail?662:Pref.small?59:NormalHeight+2;}}
        private double zoom=1;
        private double Zoom {get{return zoom;}}
        private double W {get{return Math.Ceiling(BoxW*Zoom)+20;}}
        private double H {get{return Math.Ceiling(BoxH*Zoom)+20;}}
        private void Place(){
            var area=SystemParameters.WorkArea;
            View.Left=(Pref.right??(area.Right-10))-W;
            View.Top=(Pref.bottom??(area.Bottom-8))-H;
            Fit();
        }
        internal void Fit(){
            if(disposed)return;
            var ps=PresentationSource.FromVisual(View);
            if(ps==null||ps.CompositionTarget==null)return;
            var scale=ps.CompositionTarget.TransformToDevice;
            var midpoint=new Drawing.Point((int)((View.Left+W/2)*scale.M11),(int)((View.Top+H/2)*scale.M22));
            var area=Forms.Screen.FromPoint(midpoint).WorkingArea;
            double next=Math.Max(.1,Math.Min(1,Math.Min((area.Width/scale.M11-28)/BoxW,(area.Height/scale.M22-28)/BoxH)));
            if(Math.Abs(next-zoom)>.0001){
                double right=View.Left+W,bottom=View.Top+H;
                zoom=next;SetMode();
                View.Left=right-W;View.Top=bottom-H;
            }
            View.Left=Math.Floor(Math.Max(area.Left/scale.M11,Math.Min(View.Left,area.Right/scale.M11-W)));
            View.Top=Math.Floor(Math.Max(area.Top/scale.M22,Math.Min(View.Top,area.Bottom/scale.M22-H)));
        }
        internal void ToggleSize(){
            if(history){ToggleHistory();return;}
            if(detail){ToggleDetails();return;}
            double r=View.Left+W,b=View.Top+H;
            Pref.small=!Pref.small;SetMode();
            View.Left=r-W;View.Top=b-H;Fit();Save();
        }
        private void RightCorner(){
            var area=SystemParameters.WorkArea;
            View.Left=area.Right-W-10;View.Top=area.Bottom-H-8;
            Fit();Save();Restore();
        }
        internal void Restore(){
            if(disposed)return;
            if(!View.IsVisible)View.Show();
            View.WindowState=WindowState.Normal;
            Fit();View.Activate();Refresh();
        }
        private Forms.ToolStripMenuItem Add(Forms.ToolStripItemCollection items,string label,Action action,bool check=false){
            var item=new Forms.ToolStripMenuItem(label){Checked=check,Height=29};
            item.Click+=delegate{action();};items.Add(item);
            return item;
        }
        private void Separate(){menu.Items.Add(new Forms.ToolStripSeparator());}
        internal Forms.ContextMenuStrip PrepareMenu(){
            while(menu.Items.Count>0)menu.Items[0].Dispose();
            var items=menu.Items;
            if(!View.IsVisible) Add(items,"显示悬浮窗",Restore);
            Add(items,"打开实时看板",delegate{
                try{using(var p=Process.Start(Source.Command("dashboard.py",""))){}}
                catch{MessageBox.Show("未能启动看板，请确认 Python 和 app 文件夹可用。","Token Pulse");}
            });
            Add(items,"立即刷新",Refresh);
            Add(items,history?"返回悬浮窗":"近 7 日预算明细",delegate{if(!View.IsVisible)Restore();if(history)ToggleHistory();else ShowHistory();});
            Add(items,detail?"返回悬浮窗":"对比模型与使用强度",delegate{if(!View.IsVisible)Restore();if(history)ToggleHistory();ToggleDetails();});
            Add(items,"每日预算与 Token 回测",OpenDailyReport);
            Add(items,"续航预测回测与误差",OpenReport);
            Add(items,"查看重置机会与官方通知",OpenReset);
            Separate();
            if(current!=null && current.windows.Length>1){
                var b=new Forms.ToolStripMenuItem("额度周期");items.Add(b);
                foreach(var quota in current.windows){
                    Quota selected=quota;
                    Add(b.DropDownItems,quota.Name+"  ·  "+quota.remaining.ToString("0.#")+"%",delegate{
                        Pref.bucket=selected.minutes;Render();Save();
                    },Active.minutes==quota.minutes);
                }
            }
            var speed=new Forms.ToolStripMenuItem("预测取样范围");items.Add(speed);
            foreach(int s in new int[]{1,6,0}){
                int span=s;
                Add(speed.DropDownItems,s==0?"本周期":"最近 "+s+" 小时",delegate{
                    Pref.sample=span;Render();Save();
                },Pref.sample==s);
            }
            var units=new Forms.ToolStripMenuItem("今日预算显示");items.Add(units);
            Add(units.DropDownItems,"额度与 Token",delegate{SetUnits(0);},Pref.units==0);
            Add(units.DropDownItems,"仅额度",delegate{SetUnits(1);},Pref.units==1);
            Add(units.DropDownItems,"仅 Token",delegate{SetUnits(2);},Pref.units==2);
            Add(items,"精简模式",delegate{if(detail)ToggleDetails();if(history)ToggleHistory();ToggleSize();if(!View.IsVisible)Restore();},Pref.small);
            Add(items,"始终置顶",delegate{View.Topmost=Pref.top=!Pref.top;Save();},Pref.top);
            Add(items,"移回右下角",RightCorner);
            Separate();
            Add(items,"登录 Windows 时启动",delegate{
                try{LoginShortcut.Toggle();}
                catch{MessageBox.Show("无法更改登录启动项。请确认启动文件夹可写，且其中没有同名快捷方式。","Token Pulse");}
            },LoginShortcut.Enabled);
            if(View.IsVisible)Add(items,"收至托盘",View.Hide);
            Add(items,"退出 Token Pulse",View.Close);
            return menu;
        }
        private void ShowMenu(){
            if(menu.Visible)return;
            PrepareMenu().Show(Forms.Cursor.Position);
        }
        public void Dispose(){
            if(disposed)return;
            disposed=true;
            if(!test)Microsoft.Win32.SystemEvents.DisplaySettingsChanged-=OnDisplayChanged;
            timer.Stop();
            Tray.Visible=false;Tray.Dispose();trayIcon.Dispose();
            menu.Dispose();menuFont.Dispose();Input.Dispose();
        }
    }

    internal static class Entry {
        [STAThread]
        public static int Main(){
            bool owner;
            using(var instance=new Mutex(true,@"Local\TokenPulse.Widget.99C41EA1",out owner))
            using(var recall=new EventWaitHandle(false,EventResetMode.AutoReset,@"Local\TokenPulse.Widget.Show.99C41EA1")){
                if(!owner){recall.Set();return 0;}
                try{
                    var app=new Application{ShutdownMode=ShutdownMode.OnMainWindowClose};
                    using(var widget=new Widget(false)){
                        app.MainWindow=widget.View;
                        var wait=ThreadPool.RegisterWaitForSingleObject(recall,delegate{
                            if(!app.Dispatcher.HasShutdownStarted)
                                app.Dispatcher.BeginInvoke(new Action(widget.Restore));
                        },null,Timeout.Infinite,false);
                        widget.Start();
                        try{return app.Run();}finally{wait.Unregister(null);}
                    }
                }catch(Exception ex){
                    MessageBox.Show("小窗启动失败。"+Environment.NewLine+ex.GetBaseException().Message,"Token Pulse",MessageBoxButton.OK,MessageBoxImage.Warning);
                    return 1;
                }finally{instance.ReleaseMutex();}
            }
        }
    }
}

