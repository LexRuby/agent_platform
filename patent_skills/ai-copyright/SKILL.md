---
name: AI-Copyright-Skill
description: "AI-native IP skill: generate patent applications, software copyright materials, or technical disclosures from AI project code/papers/docs, with direct Word and PPT output. Covers 7 AI domains, 15 claim templates, patentability check, innovation mining, desensitization, prior-art search, and self-check."
version: "3.0.0"
author: jaccen
tags: ["patent", "software-copyright", "ip", "ai", "intellectual-property", "docx", "pptx", "3d-vision", "generative-ai", "embodied-ai", "rag", "ai-watermark", "world-model", "ssm", "video-generation", "agent", "ai4science", "patent-drafting", "oa-response", "prior-art", "cnipa"]
---

# AI知识产权文件生成（核心执行版）

三条路径：**专利**（权利要求书+说明书+摘要，含交底书中间产物）/ **软著**（说明书+源代码文档）/ **交底书**（论文/研究笔记转交底书）。覆盖 **7大AI领域**（感知智能/认知与语言/生成式AI/决策与交互/AI工程化/AI安全与治理/行业应用）与 **15类权利要求模板**。

**触发词**：专利申请/权利要求书/软著/技术交底书/论文转专利/`/ai-copyright`。

**流程**：Phase 0 可专利性预判 → A 需求诊断(路径+领域+风险) → B 项目识别与技术要点 → C 生成(C1专利/C2软著/C3交底书) → D 确认 → E 迭代修正(含OA答复) → F Word(docx-js) / G PPT(PptxGenJS) / H 附图(Mermaid/Graphviz→PNG)。

## 可专利性预判（Phase 0）
三要素：**技术问题**（锚定具体场景）、**技术手段**（步骤与系统架构绑定）、**技术效果**（可量化）。第一层加专利法第五条**伦理审查**；第三层加**模型结构/参数充分公开**。判定：全过+低风险→继续；高风险→继续但强制领域对策；技术手段不过→转交底书；技术效果不过→补定量对比。
**13个高/中风险领域**（需领域对策）：生成式AI、金融风控、AI对齐、具身智能、强化学习、RAG、AIGC水印、世界模型、SSM、大模型推理优化、AI辅助发明、多Agent协作等。

## 项目识别与技术要点（Phase B）
B.1 决策树：`app.py`→AI服务、`train.py`→训练、`inference.py`→推理、`render.py/gaussian.py`→3D视觉、`diffusion.py`→生成式AI、`robot.py/vla.py`→具身智能、`pipeline.py+langchain`→Agent、`pipeline.py+rag`→RAG、`world_model.py`→世界模型、`mamba.py`→SSM、`dit.py`→扩散Transformer、`watermark.py`→AI安全；同步检测9行业特征。
B.2 提取优先级：模型定义→训练/推理→渲染/生成/控制→论文→设计文档→README，产出技术要点清单（创新点/方案骨架/参数/区别/量化效果/领域）。

## 专利路径（Phase C1）
**创新挖掘（五维）**：架构/训练/工程/场景/系统。深度检查表：问题唯一性→方案独特性→效果可量化→可实施性→保护宽度→多维度布局。
**查新**：国知局(`tools/cnipa_search.py`) → Google Patents(`tools/google_patents_search.py`) → arXiv/Semantic Scholar → WebSearch兜底；关键词+CPC，每源2-3轮共5-8轮。输出**特征对比表**（技术问题/技术手段/技术效果 × 本申请vs现有技术1/2 + 区别特征 + 风险：低=完全区分/中=从属权利要求加区分特征/高=改独立权利要求）。
**布局**：单件/分案/3件系列/具身2件/世界模型+仿真2件/Agent+工具链2件。
**交底书八章**：①发明名称(≤25字,禁"新型/改进") ②术语解释(3-5个,`【术语(缩写)】解释`,禁教科书定义) ③技术领域+技术问题(CPC/IPC子类,锚定具体场景) ④技术背景(因果推导,引2-3项现有技术,以"本发明的目的在于..."收尾) ⑤技术方案详细阐述(结合流程图/框图/时序图,每步"做什么/怎么做/为什么",≥1实施例参数用范围) ⑥关键点与欲保护点(核心3-5个,欲保护点对应权利要求编号) ⑦优点推理("相比现有技术,本发明...",闭环"问题X→方案Y→效果Z") ⑧替代方案(1-2个,替代什么/如何替代/预期效果)。
**权利要求**：方法+系统+介质**三件套**，15类模板：2.1模型架构/2.2 3D视觉/2.3训练/2.4多模态/2.5 RAG/2.6扩散模型/2.7 Agent/2.8具身智能/2.9推理优化/2.10数据处理/2.11 AI水印/2.12世界模型/2.13 SSM/2.14视频生成/2.15 AI原生应用。从属：通用5层递进+领域展开。
**领域特殊要求**：3D视觉=四段式+渲染公式；生成式AI=条件注入步骤；具身智能=绑定传感器+执行器；RAG=完整技术链路；AI水印=注入层/位置/编码；世界模型=物理约束+仿真场景；SSM=状态转移矩阵+门控机制与系统组件；视频生成=3D VAE+时空一致性；AI原生应用=行业知识增强+合规机制。
**说明书**：五章(技术领域→背景→发明内容→附图→实施方式)。2026充分公开：模型类公开模块/层级/连接/训练参数；应用类公开模型-场景结合/输入输出关联。术语规范：禁"大约/左右",替换商业术语,实现无关。
**摘要**：≤300字=技术领域+核心方案+技术效果。
**专利自检(100分)**：完整特征15+回引10+三件套10+充分公开15+实施覆盖15+效果量化10+术语解释5+摘要对应5+脱敏10+附图5+替代方案5。≥80交付,60-80修正,<60重写。

## 脱敏（务必执行）
专利/交底书：6类通用+14行业+4项3D专项(`ai-patent-special.md`§5)。软著源码：删 API Key/绝对路径/内网/邮箱/硬件型号/云服务URL。输出禁用：skill名/仓库路径/自检清单/虚构专利号/"大约""左右"/商业术语。

## 软著路径（Phase C2）
**说明书**：10-15页,截图≥6张,5套模板(通用/3D视觉/生成式AI/具身智能/世界模型仿真),避免行话,需人机交互描述;涉个人数据加隐私合规声明。
**源代码文档**：前30+后30页,每页≥50行,16级优先级;必选:3D视觉→`render.py`、生成式AI→`generate.py`、具身→`control.py`、RAG→`retriever.py`、世界模型→`world_model.py`、Agent→`agent.py`、AI安全→`watermark.py`、AI4Science→`molecular.py`。
**软著自检**：页数15+截图10+功能覆盖15+非技术描述10+GPU信息10+代码页数15+每页行数10+一致性5+无泄露10。

## 交底书路径（Phase C3）
映射：通用6类(Problem→技术问题/Contribution→技术方案/Modules→实施单元/Flow→实施流程/Outcome→预期效果/Ablation→备选方案)+7领域专用(3D渲染公式/生成式采样调度/具身Sim2Real/RL奖励函数/RAG检索策略/AI水印鲁棒性/AI4Sci物理约束)。撰写按八章结构,无需基本信息表。
**交底书自检**：场景锚定15+可实施20+量化对比15+区别清晰15+附图15+可理解10+完整10。

## 迭代与OA答复（Phase E）
迭代：识别→定位→定向修正→差异标注(`<!-- 修订 -->`)→另存v{N}→重跑自检(禁重跑完整流水线),修订逐条追加`outputs/{案件标识}/{案件名}_修订记录.md`。
**OA工作流**：①解析审查意见(§10十大驳回模式+对比文件) ②对比文件分析(复用对比表) ③改策略(合并从属/删限/缩限/新增从属/重写前序,或仅陈述) ④A33合规(修改须有原文依据,超范围撤回换策略) ⑤意见陈述书(论证创造性/新颖性/非显而易见) ⑥替换页。产出`{案件名}_OA答复_{通知书编号}.docx`。

## 输出（Phase F/G/H）
Word：docx-js,模板优先(`template/*.docx`)不改格式,附图嵌入正文引用位置。PPT：PptxGenJS(禁python-pptx/html2pptx),科技蓝7页+附图全图页。附图：Mermaid/Graphviz→PNG(200-300DPI,白底),每图带图号图题,`.mmd`同存。
目录：`outputs/{案件标识}/patent/`(`{案件名}_{时间戳}_disclosure.docx`+`{案件名}_{时间戳}.docx`+`_简介.pptx`+`_修订记录.md`+`_prior_art_comparison.md`+figures/)、`software-copyright/`(manual+source_code)、`disclosure/`。时间戳`YYYYMMDDHHmmss`。

## 知识索引（按需读 references/）
`ai-patent-special.md`(§1可专利性+13风险 §2布局 §3映射 §4附图 §5脱敏 §6 CPC §8 2026审查指南AI专项 §9创新挖掘 §10驳回+OA §12术语 §13 PCT §14 EPO/USPTO)、`ai-patent-claims-guide.md`(§2 15类模板 §3从属)、`ai-software-copyright-guide.md`(§2优先级+脱敏 §3 5套模板 §4避坑)、`ai-prior-art-search.md`(多源查新+对比表)、`tools/cnipa_search.py`、`tools/google_patents_search.py`。

完整方法论见 SKILL.full.md，需查阅细节时用 Read 工具按需读取对应章节。
