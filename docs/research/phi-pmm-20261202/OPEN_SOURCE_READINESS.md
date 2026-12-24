# 版本、依赖与公开条件

## 本地参考项目

独立路径 `E:/Phi-research/HuaiAn-Dreamer`。下载为 Git 浅克隆，锁定 main 提交 `8712cc52b7b793fa432da919d7d552334e863d65`。网络中断后分批补取文件，逐个核对 Git blob。186/186 与该树一致，缺失对象为零，工作树干净。内部初始发布清单列出 183 项，其中 37 项的字节哈希和当前提交有差异。应按提交引用。[固定版本](https://github.com/NightLan123/HuaiAn-Dreamer/tree/8712cc52b7b793fa432da919d7d552334e863d65)

原文和检索文本为同目录上一级的 `2611.37352.pdf`、`2611.37352.txt`。PDF 共 37 页，SHA-256 为 `22fe5ae3bbf1e663829d81953ba178c98f56ac35e2661a01bcfc874d3476e7a4`。公式和版面以 PDF 为准。

E 盘文件系统不记录所有权。下列检查仅对这个独立目录指定 Git 信任范围。

```powershell
$ref = 'E:/Phi-research/HuaiAn-Dreamer'
git -c "safe.directory=$ref" -C $ref rev-parse HEAD
git -c "safe.directory=$ref" -C $ref status --short
git -c "safe.directory=$ref" -C $ref rev-list --objects HEAD --missing=print | Select-String '^\?'
```

作者要求 Python 3.10+。公开包缺少私人训练材料与已校准的个体模型，实际路径取决于连接和配置。本轮只做源码审阅、论文核对和两项纯函数的局部计算。完整服务、外部模型、聊天连接、训练和论文实验未运行。作者明确标注当前版本缺少项目级开源许可证。借鉴设计时单独实现，若需移植或再分发源码、插画，先取得相应授权。[作者说明](https://github.com/NightLan123/HuaiAn-Dreamer/blob/8712cc52b7b793fa432da919d7d552334e863d65/README.zh-CN.md)

## Φ 的研究版本

审阅时 Git HEAD 为 `f01cd4a`，报告指定的五个核心文件均显示为未跟踪。单靠提交号不能重建当前研究基线。[局部文件哈希](BASELINE_REPRODUCTION.md)

公开复现前，应冻结实际源码、配置、依赖、合成环境、独立测试与随机种子，验证新目录可重跑。仅发布允许公开的合成轨迹、统计脚本和汇总结果。正式实例、数据库、作品、私人通信和本地路径另行保管。此次查阅与下载仅供本地研究。
