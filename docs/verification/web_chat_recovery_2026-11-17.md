# 私密 Web 聊天接续修复

用户要求持续修复，直到能通过网页与运行中的 Psyche 直接沟通。入口 `https://66.154.125.60/psyche-chat/`；网站与监控运维记录在 `G:\Codex\2026-11-17\psyche-chat\outputs\交付与运维说明.md`。

## 因果修复

1. `production_desire.order_sessions` 与 `local_cognitive_kernel.mark_turn`：持久化语言轮次的跨会话公平顺序。某 QQ 会话的反复表达重试不能无限抢占 Web；语言忙时的纯本地工作不消费该顺序，已返回的工具反馈仍优先处理。测试包含重启延续。
2. `local_symbolization`：当前直接问候可标作 statement，同时形成 self/answer/greeting 需要。引用、假设、achieve 或别人的 greeting 不因此获得许可。原网页“你好”曾因 need_without_request_speech_act 被错误丢弃；按同一 source ID 重新理解，保留历史与审计，不增加来信。
3. `kernel_meaning.frame`：当前正在处理消息、可以文字交流，是 runtime_capability。过去标作 runtime_observation，落入普通 sourced_content，导致真实草稿“现在能继续和你聊”被 self_capability 核对拒绝。修正证据类型，没有放宽核对规则。新测试同时确认该依据不能支持虚构经历或承诺。

维护助手自己的 commissioning 测试产生三个未完成需要，已仅针对这些需要留审计退役，保留原始输入及旧状态。用户的“你好”和“11”没有删除或复制；未插入助手假回复。

## 验证

- 跨会话公平相关 65 项回归通过。
- 问候契约扩展 87 项运行中 86 通过；风格偏好原有 1 项失败，在修改前冻结版本 14eccd7 中同样复现，见任务 outputs/baseline-style-test.txt。
- 最后 runtime_capability 修复相关 63 项回归全部通过，见 greeting-capability-tests.txt。
- 受保护页面/JS/CSS/API 的认证、跨站拒绝、旧入口检查及标准 TLS 验证通过。证书由现有续签流程维护。
- 安全部署暂停认知 worker，待在途调用完成，使用现有部署工具的 SQLite Backup API 与 integrity_check，重载后恢复 worker。最后本任务发布 fingerprint `5a06abd384f7c304fcc703de8ed469d758d8075dd81b23b7ef5529b57824671c`、PID 32628；后续可能有其他生产更新，判断当前状态应看运行服务。

真实回复已验证：2026-11-17 11:36:30 +08:00，原“你好”得到“你好呀，我是 phi。现在能接着和你聊，也想多听听你想说的事。”，消息 `expression_a2a4b5a24b6b8e2c809c4aee`，Web seq 4。本机原始历史和服务器已认证 `/psyche-chat/api/state` 均读回一致内容，见任务 outputs/bidirectional-verification.json。最后本任务部署后约 148 秒发出；原来信已在修复前积压，不能作为正常延迟样本。单次消息成功不证明正常时延或长期稳定性；网页桥接不将内部草稿当成已发送消息。
