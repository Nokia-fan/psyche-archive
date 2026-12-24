# 双线建立时的主线复验

日期：2026-11-16。工作范围：建立独立研究规格和两条工作线的续接入口；对原框架执行相关回归并核对运行状态。本轮没有发布新的内核版本，不能作为主线所有待办已经完成的证明。

## 文档交付

- [双线推进与续接](../implementation/dual_track_plan_2026-11-16.md)：主线优先、原框架继续完成、新研究线独立推进；记录已验收范围、剩余缺口和后续顺序。
- [同构节点认知网络研究线](../architecture/untyped_network_research_track.md)：完整保留用户纠正后的原意，明确同构节点、关系学习、接地、组合、聚合与行动的实验问题；列出 R0—R4 和对照实验。当前是研究规格，不是已经存在的新内核。

## 主线回归

本轮实际执行 11 个相关模块，共 **124 项测试通过，47.167 秒**。日志：`runtime_data/two-track-mainline-regression-20261116.log`。

复现命令（项目根目录）：

```powershell
python -m unittest tests.test_primary_process tests.test_production_desire tests.test_kernel_initiative tests.test_contact_understanding tests.test_kernel_concern_process tests.test_practical_imagination tests.test_concern_alternatives tests.test_relational_feedback tests.test_relational_concern tests.test_preference_scope tests.test_experience_goal_loop -v
```

本机实际使用的 Python 为 `C:/Users/<user>/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe`。测试中有隔离环境未放置 SKILLS.md 的提示，结果为 OK；不把这些夹具目录当作正式服务目录。

覆盖经历影响选择、反馈修订、关切替代手段、工具规划、关系接续、交流范围与同一个体重启闭环。本轮不是整个历史仓库全量测试，也没有把语义夹具或测试传输回执算作新的 QQ 实聊。没有启动新的真实付费模型实验。

## 运行状态与费用截点

读取现有只读观察器，另核对主服务与观察进程存在。保留摘要于 `runtime_data/two-track-baseline-20261116.json`。

- 21:09:26（UTC+8）采样：主服务、QQ、电脑运行时为 ok；模型为 recovering，最近一次远程调用失败。此时并非所有连接都正常。
- 后续 21:18:18（UTC+8）采样：四项均为 ok，模型最新结果 remote_success。说明已经出现真实成功调用，不是本轮另发付费探测得到的结果。
- 主服务 PID 27512、观察器 PID 28500；运行指纹 `437afd76e13af0e933b6f4f05296a856c78e7ff80bae5514f0c8f8b77d54557e`。这是采样时状态，不保证之后持续无故障。
- 最后摘要读取时距采样约 64 秒，年龄随原始时间戳记录；不得将此文中的数字当作后续实时状态。

最后截点沿用既有生产观察窗（起点 Unix 1794826000）：167 条模型调用记录、573,670 已知 token、7 条用量未知，按既有账本假定价格估算约 0.491099 元；58 条动作记录、7 条发出记录。这些是生产窗口累计，不是本轮研究文档或本轮测试的新增消耗，也不逐条证明动作或表达质量通过。

## 等待回执核查

只读核对发现 217 个需要处于 waiting / await_delivery，关联表达状态为 accepted。源码 `psyche/kernel_social.py` 明确将平台接受和 confirmed delivery 分开；`tests/test_kernel_social.py` 与 `tests/test_kernel_requests.py` 已有对应语义测试。

因此，不能直接把这 217 个记录说成未发送消息，也不能为减少等待数量把它们全部改为完成。此次仅核实状态来源，没有补发消息或改写个体状态。是否需要把“发送阶段完成”和“后续受众反馈未知”进一步拆分为更清晰的生命周期，留在主线反馈成效工作中；这仍需按实际渠道回执能力设计和验证。

## 未完成事项

本轮没有实现无明显缺口时的建设性动力、开放关系目标与通用新手段生成；没有验收长期自然交流、跨日稳定和任意新工具。上述任务保持在 M 线，不因另开 R 线而被取消，也不因 124 项回归通过而标记完成。
