# 五轮逐调用审计日志

试验：`vocabulary-full`；源码：`G:\本我，自我，超我\runtime_data\service-releases\6323d36373606e4000bd5fc290a7ace3c4d5b3a95ffd0a625e15749c0f9070f0`。

本日志展示实际请求、业务返回、用量和已保存的内核处理事件。请求体包含完整 system/user 输入；没有凭据请求头。提供方的隐藏推理正文不导出，已有 reasoning token 统计和长度保留，不把它称为内核思考。

## 汇总


```json
{
  "requests": 6,
  "blocked_before_transport": 0,
  "input_tokens": 4900,
  "output_tokens": 8837,
  "total_tokens": 13737,
  "estimated_rmb": 0.0140868,
  "unknown_usage_calls": 1
}
```


| 轮次 | 用户输入 | 实际采用输出 |
|---|---|---|
| 1 | 我今天把一盆薄荷放在阳台上了。 | Lu，原来你今天把一盆薄荷放在阳台上了呀。 |

## 每次模型调用

| 次数 | 轮次 | 职责 | 输入 token | 输出 token | 已报告推理 token | 秒 | 详细输入输出 |
|---:|---:|---|---:|---:|---:|---:|---|
| 1 | 1 | compile_persona | 572 | 2048 | 2048 | 14.00 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_vocabulary_2026-11-18/call-01.md) |
| 2 | 1 | symbolize | 1116 | 3949 | 3646 | 26.30 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_vocabulary_2026-11-18/call-02.md) |
| 3 | 1 | compile_persona | 572 | 2076 | 1864 | 14.81 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_vocabulary_2026-11-18/call-03.md) |
| 4 | 1 | realize_kernel_expression | 未知 | 未知 | 未单列 | 5.09 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_vocabulary_2026-11-18/call-04.md) |
| 5 | 1 | realize_kernel_expression | 1444 | 283 | 256 | 5.76 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_vocabulary_2026-11-18/call-05.md) |
| 6 | 1 | align_kernel_expression | 1196 | 481 | 423 | 5.55 | [查看](G:/本我，自我，超我/docs/verification/dialogue_detailed_vocabulary_2026-11-18/call-06.md) |

## 按职责计费


```json
{
  "compile_persona": {
    "requests": 2,
    "input": 1144,
    "output": 4124
  },
  "symbolize": {
    "requests": 1,
    "input": 1116,
    "output": 3949
  },
  "realize_kernel_expression": {
    "requests": 2,
    "input": 1444,
    "output": 283
  },
  "align_kernel_expression": {
    "requests": 1,
    "input": 1196,
    "output": 481
  }
}
```

价格沿用已有约定：输入 0.35 元／百万、输出 1.4 元／百万，缓存输入未另扣优惠。未知用量不计为零；本地额度拦截不是提供方调用。

## 内核逐轮处理

- 第 1 轮：[认知变更、意图和完整事件](G:/本我，自我，超我/docs/verification/dialogue_detailed_vocabulary_2026-11-18/round-1-kernel.md)；停止原因 `input_integrated_and_expression_stored`。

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
    "last_update_ts": 1794934158.880971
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
