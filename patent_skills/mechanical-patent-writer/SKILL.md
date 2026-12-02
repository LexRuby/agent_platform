---
name: mechanical-patent-writer
description: 机械领域专利撰写「已拆解」索引。原整本方法论已拆为可单独调用的能力：patent-mechanical-drafting（机械结构撰写）、patent-triz（TRIZ创新）、patent-pre-assessment（双预评估）、patent-functional-limitation（功能性限定审查）、patent-figure-formula（公式图表含机械附图规范）。全文备份在 SKILL.full.md。
version: "4.1.0"
author: "Patent Agent System"
category: "patent_mechanical"
tags: ["机械专利", "已拆解", "索引"]
---

# 机械领域专利撰写（已拆解为可单独调用的能力）

本技能原为整本机械领域撰写方法论，已按「基础能力 + 领域能力」拆解为多个可单独调用的小技能，避免整篇灌进单个写作小A的上下文。

## 拆解出的能力

| 能力 | 目录 | 类型 |
|------|------|------|
| 机械结构撰写 | `patent-mechanical-drafting` | 领域能力（机械方向条件触发） |
| TRIZ 创新分析 | `patent-triz` | 基础能力 |
| 双预评估体系 | `patent-pre-assessment` | 基础能力 |
| 功能性限定审查 | `patent-functional-limitation` | 基础能力 |
| 公式图表（含机械附图规范） | `patent-figure-formula` | 基础能力 |

这些能力已按流水线环节配置到相应 agent（权利要求/发明内容/具体实施/背景技术/技术方案分析/划界检索/差异化独权骨架/方案融合评估等）；领域能力仅在确认方案属于机械方向时由对应撰写环节条件触发。

## 全文参考

完整方法论（含 §0 法律框架、§3.0T TRIZ 辅助创新、§3.0A 新颖性预评估、§3.0B/§3.0C 创造性预评估、§3.5 附图说明、§3.7 具体实施方式、§3.8 权利要求书等）备份在同目录 `SKILL.full.md`，需要细节时用 Read 工具按需查阅。
