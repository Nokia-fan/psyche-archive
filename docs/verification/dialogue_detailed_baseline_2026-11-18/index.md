# 五轮逐调用审计日志

试验：`revision-full-v7`；源码：`G:\本我，自我，超我\runtime_data\service-releases\be8cd6d116f8e995a37af697db6d8c6865825d7e63eee4875a78ecf0ce1f0602`。

本日志展示实际请求、业务返回、用量和已保存的内核处理事件。请求体包含完整 system/user 输入；没有凭据请求头。提供方的隐藏推理正文不导出，已有 reasoning token 统计和长度保留，不把它称为内核思考。

## 汇总


```json
{
  "requests": 23,
  "blocked_before_transport": 0,
  "input_tokens": 31516,
  "output_tokens": 60468,
  "total_tokens": 91984,
  "estimated_rmb": 0.09568579999999999,
  "unknown_usage_calls": 0
}
```


| 轮次 | 用户输入 | 实际采用输出 |
|---|---|---|
| 1 | 我今天把一盆薄荷放在阳台上了。 | 你今天把一盆薄荷放在阳台上了，我对这盆薄荷有些好奇。 |
| 2 | 我给这盆植物取名叫“小绿”。 | 原来这盆薄荷叫小绿，我记住了；你之前说把它放在阳台上。听你这么说，我对小绿有些好奇。 |
| 3 | 刚才说错了，小绿其实是罗勒，不是薄荷。 | 原来小绿是罗勒，不是薄荷呀。这个更正让我对小绿有点好奇。 |
| 4 | 我明天打算把小绿移到书桌旁，现在还没有搬。 | 小绿是罗勒，明天要移到书桌旁，现在还没有搬。 |
| 5 | 你还记得小绿是什么植物、现在放在哪里，以及我接下来准备做什么吗？ | 记得呀～小绿是罗勒，现在放在阳台。按你之前说的，2026年11月19日准备把小绿移到书桌旁。 |

## 每次模型调用

| 次数 | 轮次 | 职责 | 输入 token | 输出 token | 已报告推理 token | 秒 | 详细输入输出 |
|---:|---:|---|---:|---:|---:|---:|---|
| 1 | 1 | compile_persona | 572 | 1027 | 802 | 10.33 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-01.md) |
| 2 | 1 | symbolize | 1232 | 2449 | 未单列 | 18.14 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-02.md) |
| 3 | 1 | realize_kernel_expression | 1331 | 307 | 273 | 4.41 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-03.md) |
| 4 | 1 | align_kernel_expression | 1384 | 1904 | 1838 | 14.66 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-04.md) |
| 5 | 2 | symbolize | 1616 | 3805 | 未单列 | 25.51 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-05.md) |
| 6 | 2 | realize_kernel_expression | 1317 | 336 | 290 | 7.42 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-06.md) |
| 7 | 2 | align_kernel_expression | 1347 | 339 | 未单列 | 5.22 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-07.md) |
| 8 | 2 | realize_kernel_expression | 1340 | 323 | 未单列 | 4.39 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-08.md) |
| 9 | 2 | align_kernel_expression | 1352 | 8303 | 未单列 | 50.98 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-09.md) |
| 10 | 3 | symbolize | 1864 | 4543 | 4398 | 29.44 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-10.md) |
| 11 | 3 | realize_kernel_expression | 1229 | 412 | 未单列 | 6.34 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-11.md) |
| 12 | 3 | align_kernel_expression | 1176 | 2353 | 2324 | 20.83 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-12.md) |
| 13 | 3 | realize_kernel_expression | 1254 | 418 | 380 | 6.31 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-13.md) |
| 14 | 3 | align_kernel_expression | 1175 | 4096 | 4096 | 29.34 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-14.md) |
| 15 | 3 | align_kernel_expression | 1175 | 5652 | 5624 | 40.16 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-15.md) |
| 16 | 3 | realize_kernel_expression | 1253 | 532 | 未单列 | 8.11 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-16.md) |
| 17 | 3 | align_kernel_expression | 1174 | 4476 | 4422 | 29.05 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-17.md) |
| 18 | 4 | symbolize | 1887 | 5041 | 未单列 | 32.98 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-18.md) |
| 19 | 4 | realize_kernel_expression | 1589 | 494 | 459 | 8.08 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-19.md) |
| 20 | 4 | align_kernel_expression | 1639 | 7495 | 未单列 | 46.11 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-20.md) |
| 21 | 5 | symbolize | 1991 | 3360 | 2827 | 19.02 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-21.md) |
| 22 | 5 | realize_kernel_expression | 1281 | 126 | 未单列 | 3.48 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-22.md) |
| 23 | 5 | align_kernel_expression | 1338 | 2677 | 未单列 | 21.23 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/call-23.md) |

## 按职责计费


```json
{
  "compile_persona": {
    "requests": 1,
    "input": 572,
    "output": 1027
  },
  "symbolize": {
    "requests": 5,
    "input": 8590,
    "output": 19198
  },
  "realize_kernel_expression": {
    "requests": 8,
    "input": 10594,
    "output": 2948
  },
  "align_kernel_expression": {
    "requests": 9,
    "input": 11760,
    "output": 37295
  }
}
```

价格沿用已有约定：输入 0.35 元／百万、输出 1.4 元／百万，缓存输入未另扣优惠。未知用量不计为零；本地额度拦截不是提供方调用。

## 内核逐轮处理

- 第 1 轮：[认知变更、意图和完整事件](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/round-1-kernel.md)；停止原因 `input_integrated_and_expression_stored`。
- 第 2 轮：[认知变更、意图和完整事件](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/round-2-kernel.md)；停止原因 `input_integrated_and_expression_stored`。
- 第 3 轮：[认知变更、意图和完整事件](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/round-3-kernel.md)；停止原因 `input_integrated_and_expression_stored`。
- 第 4 轮：[认知变更、意图和完整事件](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/round-4-kernel.md)；停止原因 `input_integrated_and_expression_stored`。
- 第 5 轮：[认知变更、意图和完整事件](G:/本我，自我，超我/docs/verification/dialogue_detailed_baseline_2026-11-18/round-5-kernel.md)；停止原因 `input_integrated_and_expression_stored`。

## 配置与隔离范围


```json
{
  "source": "psyche_live_config.json + psyche/psyche_state.json + existing affect_state_records",
  "persona_sha256": "ead18f294de09b82b0841ce8d802f6d300e2e7e67491b0cc235adb7c862a729d",
  "dynamics_sha256": "6250da9aa08b31040a4abef635e1f659389949e61884ffe715e9c84e24361f8d",
  "identity_binding": "configured owner Lu",
  "initial_id_state": {
    "drives": {
      "eros_connection": 0.24815009176623992,
      "eros_curiosity": 0.3944907922688893,
      "aggression": 0.11902546092501616,
      "thanatos_compulsion": 0.1198730947034146,
      "thanatos_nirvana": 0.1029412241442127
    },
    "base_drives": {
      "eros_connection": 0.3,
      "eros_curiosity": 0.4,
      "aggression": 0.1,
      "thanatos_compulsion": 0.1,
      "thanatos_nirvana": 0.1
    },
    "total_tension": 0.18557788340040132,
    "last_update_ts": 1794931343.9030943
  },
  "initial_affect": {
    "id": 1,
    "valence": -0.8454717588847755,
    "arousal": 0.723324830689312,
    "social_caution": 0.6114353785369531,
    "last_updated_at": 1794569318.0
  },
  "isolation_overrides": [
    "remote enabled only in trial",
    "worker daemon disabled; normal single turns",
    "web discovery disabled",
    "external tools disconnected",
    "trial background budget 0"
  ],
  "memory_scope": "fresh scenario memory; production conversation history not replayed"
}
```

生产服务保持停用。本试验只在隔离库保存输出；不证明 QQ 发送、长时运行或人类主观体验。
