# Token Pulse 4.1.2
**让 Codex 额度看得见，并安排每天还能用多少。**

Windows 本地悬浮窗与实时用量看板。基于本机 Codex 日志及已登录 Codex CLI 的只读账户查询，不增加额度，不是官方工具。无需额外 API Key。

## 4.1.2 相对 2.0 的更新
- 今日用量与实时日均预算：显示日均、已用、还可用，剩余不足 24 小时时显示实际余额；保留当天固定预算与近 7 日历史。
- 额度与 Token 双显示、超支提醒、日均分配试算，跨午夜/重置分段处理；Token 换算是样本估计而非官方固定额度。
- 模型比较增加标准工作量与个人习惯两类，标注匹配样本、历史校准与跨模模拟；条件满足时展示未来一小时预测（不替换主续航）。
- 通过本地 Codex CLI 读取个人重置时间及额外重置可用次数与到期信息；失败显示未核实，不自动领取/消耗。
- 精简窗布局优化、采样跨度提示、过期读数保护，使用近7日历史查看节奏。

## 下载与使用
1. Windows 10/11 x64，.NET Framework 4.8，Python 3.10+ 加入 PATH；建议本机已有登录的 Codex CLI。
2. [Releases](https://github.com/chunwangz299-oss/token-pulse/releases) 下载安装 ZIP，完整解压，保留 app 与 HTML 文件。
3. 双击 `TokenPulse.exe`，首次读取需要时间。双击小窗切换精简和完整视图；点击对比、近7日、每日试算等查看详细信息；右键可切换周期、取样范围或退出。
4. 双击 `启动实时看板.cmd` 打开本机详情；直接打开 `Token.html` 是合成演示。公开版 `Daily.html` 是互动预算试算，`Backtest.html` 和 `Reset.html` 是预测/重置说明；不分发作者私人历史快照或 CSV。

## 演示
![合成额度界面](docs/widget-demo.png)
![模型对比合成示例](docs/compare-demo.png)

## 预测与隐私
基础连续使用估算 = 剩余额度百分点 ÷ 同一周期最近每小时下降百分点，至少3条记录、跨度10分钟、消耗2百分点；数据过期时暂停。实时日均分摊使用余额与距离重置时长；跨设备任务、缓存差异、模型与工作类型会影响估算。Token 包含缓存输入，不等于账户容量。账户查询只读，不自动使用重置。真实本机日志、账户标识摘要、个人用量或 CSV 未随公开版分发；本机网页服务仅监听回环地址。

## 构建与测试
PowerShell：`./app/build.ps1`；`python -B -m unittest discover -s tests -p "test_*.py"`。当前为未签名个人开发版本，不要求关闭系统防护。Windows x64 已构建；所有系统和账户并未逐一验证。没有单独的开源许可证，分发或复用请先向作者确认。

参考：[Codex Usage Counter](https://github.com/remriel/codex-usage-counter)、[Codex Desktop Usage Monitor for Windows](https://github.com/JiaYang-BUAA/Codex-Desktop-Usage-Monitor-Windows)、[ccusage](https://github.com/ccusage/ccusage) 的公开思路，独立实现。本人实际推进项目，AI 辅助编辑及开发。
