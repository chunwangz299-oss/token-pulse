using System;
using System.IO;
using System.Reflection;
using System.Windows;
using System.Windows.Input;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;
using System.Threading;
namespace TokenPulse {
 class Checks {
   static void Draw(Widget w,string name){
     w.View.UpdateLayout();
     var visual=(FrameworkElement)w.View.Content;
     var width=(int)Math.Ceiling(w.View.ActualWidth*2);
     var height=(int)Math.Ceiling(w.View.ActualHeight*2);
     var bmp=new RenderTargetBitmap(width,height,192,192,PixelFormats.Pbgra32);
     bmp.Render(visual);
     var enc=new PngBitmapEncoder();enc.Frames.Add(BitmapFrame.Create(bmp));
     using(var ms=new MemoryStream()){
       enc.Save(ms);ms.Position=0;
       using(var img=new System.Drawing.Bitmap(ms))
       using(var outImg=new System.Drawing.Bitmap(img.Width+40,img.Height+100))
       using(var g=System.Drawing.Graphics.FromImage(outImg)){
         g.Clear(System.Drawing.Color.FromArgb(13,30,25));
         using(var font=new System.Drawing.Font("Segoe UI",16,System.Drawing.FontStyle.Bold))
         using(var br=new System.Drawing.SolidBrush(System.Drawing.Color.FromArgb(170,245,204))){
           g.DrawString("TOKEN PULSE 4.1.2  |  DEMO DATA",font,br,18,16);
         }
         g.DrawImageUnscaled(img,20,56);
         using(var font=new System.Drawing.Font("Segoe UI",11))
         using(var br=new System.Drawing.SolidBrush(System.Drawing.Color.LightGray)){
           g.DrawString("Synthetic usage values. No personal account data.",font,br,18,img.Height+70);
         }
         outImg.Save(Path.Combine(Directory.GetCurrentDirectory(),"docs",name+".png"),System.Drawing.Imaging.ImageFormat.Png);
       }
     }
   }
   static Profile P(string m,string e,double a,double b,double c,bool hist=false,string source=null){
      return new Profile{model=m,effort=e,rates=new[]{a,b,c},samples=18,minutes=54,calibration=7,delta=10,check=.4,historical=hist,source=source??m,method="合成示例",support="有限",overlap=12,sessions=3,calls=180,per100=b};
   }
   [STAThread] public static int Main(){
     var app=new Application{ShutdownMode=ShutdownMode.OnExplicitShutdown};
     using(var w=new Widget(true)){
       long now=Projection.Now();
       var q=new Quota{minutes=10080,at=now,remaining=72,r1=5.5,r6=4,span1=3600,span6=21600,reset=now+435600,
           profiles=new[]{P("gpt-6.3-astra","low",1.4,1.8,2.1),P("gpt-6.3-astra","medium",1.7,2.1,2.9),P("gpt-6.3-astra","high",2.2,2.9,3.5),P("gpt-6.3-astra","ultra",2.9,3.7,4.9),P("gpt-6.2-sol","medium",1,1.7,2.7,true,"gpt-6.3-astra")}};
       q.budget=new DailyBudget{start=now-14400,end=now+28800,limit=12,spent=4,left=8,ratio=100.0*4/12,tokens=4000000,tokLimit=12000000,tokLeft=8000000,tokenRate=1000000,valid=true,status="仍有余量",note="合成示例",source="示例",pace="正常",tip="示例"}; q.matched=q.profiles; q.basis="合成样本，仅演示";
       var r=new Reading{asof=now,resetInfo=new ResetInfo{available=0,@checked=now,valid=true},windows=new[]{q},latest=new ModelMark{model="gpt-6.3-astra",effort="high",at=now},active=2,agents=1,daily=155};
       typeof(Widget).GetField("current",BindingFlags.Instance|BindingFlags.NonPublic).SetValue(w,r);
       w.View.Opacity=0;w.View.ShowActivated=false;w.View.Topmost=false;w.View.Show();
       w.Render(); w.View.Dispatcher.Invoke(new Action(delegate{}),DispatcherPriority.ApplicationIdle);
       Draw(w,"widget-demo");
       w.ToggleDetails();
       w.View.Dispatcher.Invoke(new Action(delegate{}),DispatcherPriority.ApplicationIdle);
       if(!w.detail)throw new Exception("No scenario rows");
       Draw(w,"compare-demo");
       w.View.Close();
     }
     app.Shutdown();return 0;
   }
 }
}
