from scripts.benchmark_claims_quality import compare


def _markdown():
    return """# 权利要求书
**1.** 一种方法，包括 S1、S2、S3、S4、S5、S6、S7。
**2.** 根据权利要求1所述的方法。
## 第一方面：方法
## 第二方面：系统
计算机设备 计算机可读存储介质
知识关联图谱 虚拟学习环境 掌握度向量 功效分析 交互反馈 阶段评估记录
## 摘要附图
## 术语表
## 特征来源说明
## 检索核验摘要
## 潜在重复风险
## 兜底假设清单
""" + "补充" * 3000


def _result(seconds, input_tokens, schema_bytes):
    return {
        "passed": True,
        "seconds": seconds,
        "usage": {"input_tokens": input_tokens},
        "tool_schema_bytes": schema_bytes,
        "team_say_preserved": True,
    }


def test_benchmark_requires_quality_and_cost_gates():
    report = compare(
        _result(200, 300_000, 40_000), _markdown(),
        _result(180, 250_000, 20_000), _markdown(),
    )
    assert report["passed"] is True
    assert report["baseline"]["quality"]["score"] == 100
    assert report["current"]["quality"]["score"] == 100


def test_benchmark_rejects_quality_regression():
    report = compare(
        _result(200, 300_000, 40_000), _markdown(),
        _result(180, 250_000, 20_000), _markdown().replace("功效分析", ""),
    )
    assert report["passed"] is False
    assert report["checks"]["quality_not_worse"] is False


def test_benchmark_rejects_slower_or_larger_requests():
    slower = compare(
        _result(200, 300_000, 40_000), _markdown(),
        _result(201, 250_000, 20_000), _markdown(),
    )
    assert slower["checks"]["faster"] is False
    larger = compare(
        _result(200, 300_000, 40_000), _markdown(),
        _result(180, 250_000, 40_001), _markdown(),
    )
    assert larger["checks"]["smaller_tool_schema"] is False
