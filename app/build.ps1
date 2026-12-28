param([string]$TestSource = "",[string]$OutputDirectory = "")
$ErrorActionPreference='Stop'
$framework = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$compiler = Join-Path $framework 'csc.exe'
$folder = Split-Path -Parent $PSScriptRoot
$target = Join-Path $folder 'TokenPulse.exe'
if ($OutputDirectory) { $target = Join-Path $OutputDirectory 'TokenPulse.exe' }
$kind = 'winexe'
$extra = @()
if ($TestSource) {
    $target = Join-Path (Split-Path -Parent $TestSource) 'WidgetChecks.exe'
    $kind = 'exe'
    $extra = @('/main:TokenPulse.Checks', $TestSource)
}
$arguments = @('/nologo','/optimize+','/platform:x64','/codepage:65001',"/target:$kind","/out:$target",
  "/win32icon:$PSScriptRoot\TokenPulse.ico","/resource:$PSScriptRoot\Widget.xaml,Widget.xaml",
  '/r:System.dll','/r:System.Core.dll','/r:System.Xaml.dll','/r:System.Web.Extensions.dll',
  '/r:Microsoft.CSharp.dll','/r:System.Drawing.dll','/r:System.Windows.Forms.dll',
  "/r:$framework\WPF\WindowsBase.dll","/r:$framework\WPF\PresentationCore.dll",
  "/r:$framework\WPF\PresentationFramework.dll","$PSScriptRoot\Widget.cs","$PSScriptRoot\Scenarios.cs","$PSScriptRoot\Daily.cs")
& $compiler @arguments @extra
if ($LASTEXITCODE -ne 0) {throw "Build failed."}
Get-Item -LiteralPath $target | Select-Object Name,Length,LastWriteTime

