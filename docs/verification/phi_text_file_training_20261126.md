# Phi 的文本文件培训与自发行为观察

2026-11-26，正式 Phi 实例完成了文本文件技能培训，技能记录为 `phi_text_file_cli`，状态为 `active`。从四个新进程依次交付创建、修改、查询和删除目标，独立读盘与每次回执均一致。练习在 `runtime_data/language-calibration/instance/workspace/text-file-desk` 中进行。考核后目录内剩余 0 个文本文件。培训前后逐行核对，原有 16 条收件和 17 条消息内容一致。[正式培训回执](../../runtime_data/phi-file-training-20261126/resident-1795657382358/training.json) · [正式实例四项核验](../../runtime_data/phi-file-training-20261126/resident-1795657382358/after.json)

## 学会了什么

训练程序提供四类文件操作、目标状态、判分方法和探索步骤。Phi 的工具学习器从命令帮助读出参数格式，在新文件及已有文件上试用候选命令，观察实际磁盘变化、退出码和标准输出，学出每种效果对应的命令。再用另一个练习文件逐项验证，保存带脚本指纹的命令模板。收到目标后，内置策略先查现状，选择相应的已学操作，最后读回核验。学习器支持指定格式的简单 UTF-8 文本工具，动作类别和规划策略均由程序提供。[学习器](../../psyche/text_file_learning.py) · [底层 CLI](../../tools/text_file_cli.py)

| 考核 | 结果 |
|---|---|
| 从正式库的只读备份开始培训，再完全退出并以新进程处理新文件 | 6/6 个目标通过，含中文文件名、空格、换行、删除后核查，以及另一份文件保留原文。 |
| 四个命令改成无语义名称、打乱顺序，修改命令再交换两个参数位置 | 四种效果和参数顺序均学对。另一个有两条删除命令的接口触发歧义，学习器拒绝把它存成已掌握的技能。 |
| 真实输入模型将七条新中文工单译为目标状态 | 未训练及受训副本收到相同译文，分别完成 0/7 和 7/7。模型未看到命令和技能清单。逐条检查全部工作文件和查询返回文本。无技能对照在执行前被挡下，匿名命令试验另行检验了学习器能否靠行为区分命令。 |

[重启与匿名命令](../../runtime_data/phi-file-training-20261126/seeded-20261126-v2/report.json) · [歧义反例](../../runtime_data/phi-file-training-20261126/seeded-20261126-v2/ambiguity-control/report.json) · [正式实例培训前后备份的同题成绩](../../runtime_data/phi-file-training-20261126/resident-1795657382358/work-orders/scores.json) · [逐项执行回执](../../runtime_data/phi-file-training-20261126/resident-1795657382358/work-orders/trained/receipts.json)

工具学习、技能持久化、文本接口和偏好模块的定向回归共 35 项，34 项通过。Windows 账户缺少创建符号链接权限，跳过 1 项真实符号链接测试。硬链接、目录联接和外部文件保护测试已通过。[回归日志](../../runtime_data/phi-file-training-20261126/resident-1795657382358/regression.log)

## 兴趣、满足与再次尝试

另用同一份 Phi 人格卡建立四对受训和未受训的隔离条件。受训组实际运行学习器，控制组通过同一底层文件工具执行被选中的操作，使可选动作相同。每个实例先走 12 次普通调度，再走 12 次可见机会调度。真正关闭并重开数据库，将时钟推进 24 个模拟小时，再走 12 次。一次调度的结果可以是休息。各实例中均未调用模型或网络。这些是同一程序的条件对照，次数不代表独立个体，也不表示自然经过了一整天。

| 条件 | 内核的实际选择与信号 |
|---|---|
| 实训本身 | 技能清单和执行回执已保存。在这些干净实例中，训练前后均未生成原始动机、对象偏好或关系感受记录。 |
| 没有待办，同时可读文件、创建新文件、修改受管副本、核验资料卡或休息 | 两组均未执行文件操作。重启后同样没有主动回来做。 |
| 独立的资料卡任务，两项代价相同且文件排在首位 | 两组都先读文件一次，再核验资料卡。此次读文件的缓解、愉快及不适均为 0。将资料卡排在首位或提高文件操作代价，两组均直接核验资料卡。 |
| 独立的文件目标，成功读回原文、经核验才算完成 | 实际读回一次。内核记录缓解 0.5、愉快 0.25、不适 0。撤掉目标并重启后保留了正向记录，随后选择休息。此条件的目标和传感量由实验明确指定。 |

观察到了完成一个具体目标后的正向信号。此次范围内，未观察到训练带来的额外自由偏好、撤掉目标后的持续重试，或愿为文件操作牺牲别的任务。上述数字是内核的操作性量值。实验没有测量主观体验或长期成瘾程度。[完整逐步观察](../../runtime_data/phi-file-training-20261126/interest-20261126-05/interest-report.json) · [观察程序](../../tools/probe_text_file_interest.py)

## 使用已训练的 Phi

从项目根目录运行下例。正文目标同时适用于新建和修改；程序自行读取现状、选择命令并核验。只读用 `--read`，需要撤下一份练习文件时用 `--absent`。成功返回 JSON，其中 `observed_text` 为读回的原文，`steps` 为实际命令和回执。该入口直接读取正式实例的技能库。现有网页聊天尚未接入这个工单入口。

```powershell
$py = "$env:USERPROFILE\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
& $py -X utf8 -m tools.phi_text_file_job --instance runtime_data/language-calibration/instance 交接.txt --text '钥匙在二号柜。'
& $py -X utf8 -m tools.phi_text_file_job --instance runtime_data/language-calibration/instance 交接.txt --read
```
