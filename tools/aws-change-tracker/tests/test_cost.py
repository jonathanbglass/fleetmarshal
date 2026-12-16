"""Cost log math from the published xAI rate for grok-4.20-0309-non-reasoning."""

from aws_change_tracker.cost import CostReport, price_tokens


def test_grok_420_price_and_alias():
    assert price_tokens("grok-4.20-0309-non-reasoning", 1_000_000, 0) == 1.25
    assert price_tokens("grok-4.20-0309-non-reasoning", 0, 1_000_000) == 2.50
    assert price_tokens("grok-4.20-non-reasoning", 1_000_000, 1_000_000) == 1.25 + 2.50
    assert price_tokens("custom.model", 10, 10) is None

    report = CostReport("grok-4.20-0309-non-reasoning", "grok-4.20-0309-non-reasoning")
    report.add_pass1(1_000_000, 0)
    report.add_pass2(0, 1_000_000)
    assert report.total_usd == 1.25 + 2.50
    line = report.log_line()
    assert line.startswith("estimated_cost_usd=3.750000")
    assert "pass1_model=grok-4.20-0309-non-reasoning" in line
    assert "pass2_output_tokens=1000000" in line


def test_unknown_model_is_unpriced():
    report = CostReport("custom.model", "grok-4.20-0309-non-reasoning")
    report.add_pass1(10, 10)
    report.add_pass2(10, 10)
    assert report.total_usd is None
    assert "estimated_cost_usd=unpriced" in report.log_line()
    assert "pass1_usd=unpriced" in report.log_line()
