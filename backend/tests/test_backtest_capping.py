"""T4 回测成本与权重封顶单测。"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.fast

from screener.backtest import capped_equal_weights, weighted_period_return


class TestCappedEqualWeights:
    def test_no_cap_needed(self):
        """20 票 → 权重 5%，无封顶触发，和为 1。"""
        w = capped_equal_weights(20, cap=0.10)
        assert w == pytest.approx([0.05] * 20)
        assert sum(w) == pytest.approx(1.0)

    def test_cap_binds_cash_remains(self):
        """3 票（等权 33% 全超限）→ 每票 10%，剩余 70% 以现金持有（sum < 1）。"""
        w = capped_equal_weights(3, cap=0.10)
        assert w == pytest.approx([0.10] * 3)
        assert sum(w) == pytest.approx(0.30)

    def test_cap_zero_raises(self):
        with pytest.raises(ValueError):
            capped_equal_weights(5, cap=0.0)


class TestWeightedPeriodReturn:
    def test_equal_weights_matches_mean(self):
        rets = [0.10, -0.05, 0.20]
        weights = [1 / 3] * 3
        assert weighted_period_return(rets, weights) == pytest.approx(sum(rets) / 3)

    def test_capped_weights_reduces_volatility(self):
        """3 票封顶 10%（70% 现金）：收益向 0 收缩（现金收益 0）。"""
        rets = [0.50, 0.01, 0.01]
        eq = sum(rets) / 3
        capped = weighted_period_return(rets, capped_equal_weights(3, cap=0.10))
        assert capped < eq
        # 上限：10% 仓位 × 50% + 20% 仓位 × 1% = 7.2%
        assert capped == pytest.approx(0.10 * 0.50 + 0.20 * 0.01)

    def test_length_mismatch_raises(self):
        with pytest.raises(ValueError):
            weighted_period_return([0.1, 0.2], [0.5])
