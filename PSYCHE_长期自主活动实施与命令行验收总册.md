# Psyche 长期自主活动实施与命令行验收总册

版本 AV2-1.0；2026-11-11。此为**待实施和待执行的完整交付规格**，不代表功能已完成或新验收已通过。

请按顺序阅读和交接：

1. [实施手册](docs/autonomy_v2/IMPLEMENTATION.md)：目标、当前模块、10阶段依赖、数据/状态契约、装配与执行算法、迁移/恢复及阶段交付检查单。
2. [验收手册](docs/autonomy_v2/ACCEPTANCE.md)：39个用例的操作和判据、A/B/C/D分层、真实效果核验、命令、退出码、授权、预算、60分钟与8小时试跑。
3. [需求追踪表](docs/autonomy_v2/requirements.json)、[机器可读用例](docs/autonomy_v2/cases.json)、[默认验收配置](docs/autonomy_v2/profile.json)：14项需求，core 62个层级义务，full 63个，全部初始 NOT_RUN。
4. [当前可用的辅助工具](tools/autonomy_acceptance.py)：生成独立随机测试数据、本地网页源、只读基线采集、证据结构/制品哈希检查和汇总。它不会替实施者补出自主能力，也不会把空证据判成成功。
5. [辅助工具自测](tests/test_autonomy_acceptance_bundle.py)：只验证本次文档配套工具，不作为Psyche业务验收。
6. [已生成的测试数据及使用说明](test_data/autonomy_v2/README.md)：含 Unicode CSV、来源/规则案例、非法输入、动态网页和测试者专用 oracle。

实际模型沿用幻灵 DeepSeek 0.35 分组，QQ 使用 SnowLuma；不替换为其他分组或 NapCat。真实外联和空间发布默认关闭，按验收手册另行配置测试授权；本次编写文档不发送消息或发布空间。

实施者按 P00→P09 逐阶段提交，测试者从独立数据根运行。必须区分组件存在、替身测试、入口集成、真实效果和长期通过。未实现接口明确登记 NOT_IMPLEMENTED；无环境/授权为 BLOCKED；保留全部失败和重跑。

当前业务缺口及已做局部修复见 [现场审计](PSYCHE_自主运行现场审计与整改分级_2026-11-11.md)。本总册优先解决“经历→问题→真实实验→结果→经验复用”，不以频繁发固定问候或增加拟人措辞替代。
