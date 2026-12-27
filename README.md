# Token Pulse 2.0
**让 Codex 额度看得见，并估算还能用多久。**  
A local Windows Codex quota widget + usage-time estimator.

Codex 的剩余百分比很难直接转化成工作时间。Token Pulse 用本机已记录的账户额度下降速度，结合本机任务活动，辅助安排工作。不是官方工具，也不会增加额度。

![桌面小窗（演示数据）](docs/widget-demo.png)
![模型与使用场景对比（演示数据）](docs/compare-demo.png)

## 下载与使用
1. Windows 10/11 x64，.NET Framework 4.8，安装 Python 3.10+（建议加入 PATH）。
2. 从 [Releases](../../releases) 下载 ZIP 并解压到任意目录（整个文件夹一起保留）。
3. 双击 TokenPulse.exe。已有 Codex 本地记录时，每 10 秒刷新。双击窗口可切换精简条；点击「对比」试算不同模型、推理强度和每日计划。
4. 双击「启动实时看板.cmd」打开本机详情页；直接打开 Token.html 是演示数据，不是账户用量。
5. 右键小窗可设置刷新、置顶、退出等。关闭自启动（默认关闭）并退出后，可以直接删除解压目录。设置保存在本机 LocalAppData/TokenPulse。

## 预测方法
- 基础预测 = 剩余额度百分点 ÷ 同周期内近期每小时下降百分点；至少 3 条记录、跨度 10 分钟、已用 2 个百分点。
- 模型对比根据额度变化与新输入、缓存输入、输出量拟合本机校准；轻/常规/重分别描述该档历史任务量的第 25/50/75 百分位，不是固定官方倍率或置信区间。
- 数据不够时不显示估算；跨模型借用校准明确标记为模拟；超过 30 分钟没有新额度读数暂停预测。不伪造重置到账。

## 当前限制 / Roadmap
- 只读本机 Codex 日志，非官方实时 API；其他设备及后台任务可能使归因、预测偏离。日志变化需持续适配。
- 预测是趋势估计，模型档位对比受任务类型与缓存影响，不能当作同等任务成本排名。继续增加真实样本、误差监测、跨设备校准与中英文界面。
- 当前仅 Windows x64，未验证所有 Windows/Python 版本。程序无数字签名，建议审阅源码并自行构建，不要求关闭安全防护。
- 本机处理，不需要 API Key，不上传对话或日志；实时看板绑定 127.0.0.1。保存导出的真实快照前注意隐私（公开示例均为合成数据）。

## 源码、构建、核验
PowerShell 中执行： 
~~~powershell
.\app\build.ps1
python -B -m unittest discover -s tests -p "test_*.py"
~~~
UI 使用 WPF、Python 标准库。测试使用虚构日志，不依赖帐号。没有授予单独开源许可证；如需再分发或修改授权，请联系作者。

## 参考 / Acknowledgments
参考这些项目的公开思路，独立实现：
- [Codex Usage Counter](https://github.com/remriel/codex-usage-counter)
- [Codex Desktop Usage Monitor for Windows](https://github.com/JiaYang-BUAA/Codex-Desktop-Usage-Monitor-Windows)
- [ccusage](https://github.com/ccusage/ccusage)
- [OpenAI: Using Codex with your ChatGPT plan](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan)

项目由本人实际推进，AI 协助编辑文本和开发。本文不代表 OpenAI。
