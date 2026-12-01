from core.market_crosscheck import amount_consistency


def test_amount_crosscheck_requires_same_scale_and_keeps_missing_explicit():
    result = amount_consistency(
        [{"code":"000001","total_turnover":1_000_000},
         {"code":"000002","total_turnover":980_000},
         {"code":"000003","total_turnover":500_000}],
        {"000001":{"amount":1000},"000002":{"amount":1000}},
    )
    assert result["compared_count"] == 2
    assert result["missing_count"] == 1
    assert result["amount_match_ratio"] == 1.0
    assert result["missing_codes"] == ["000003"]
