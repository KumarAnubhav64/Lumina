import pytest

from logic.attendance import (
    DEFAULT_TARGET_PERCENTAGE,
    RiskTier,
    attendance_percentage,
    attendance_snapshot,
    bunk_allowance,
    must_attend_recovery,
    recovery_if_skip_next,
    risk_tier,
)


class TestAttendancePercentage:
    def test_half(self):
        assert attendance_percentage(20, 40) == 50.0

    def test_three_quarters(self):
        assert attendance_percentage(30, 40) == 75.0

    def test_full(self):
        assert attendance_percentage(40, 40) == 100.0

    def test_zero_present(self):
        assert attendance_percentage(0, 40) == 0.0

    def test_fraction(self):
        assert attendance_percentage(1, 3) == pytest.approx(33.3333333333)

    def test_rejects_negative_present(self):
        with pytest.raises(ValueError):
            attendance_percentage(-1, 40)

    def test_rejects_zero_total(self):
        with pytest.raises(ValueError):
            attendance_percentage(0, 0)

    def test_rejects_present_over_total(self):
        with pytest.raises(ValueError):
            attendance_percentage(41, 40)


class TestBunkAllowance:
    def test_at_target_cannot_skip(self):
        assert bunk_allowance(30, 40) == 0

    def test_above_target_can_skip(self):
        assert bunk_allowance(30, 35) == 5

    def test_full_attendance(self):
        # floor(40 / 0.75 - 40) = floor(13.33) = 13
        assert bunk_allowance(40, 40) == 13

    def test_below_target_none(self):
        assert bunk_allowance(10, 20) == 0

    def test_zero_present(self):
        assert bunk_allowance(0, 40) == 0

    def test_custom_target(self):
        # floor(35 / 0.8 - 40) = floor(3.75) = 3
        assert bunk_allowance(35, 40, target=80.0) == 3

    def test_rejects_invalid_target(self):
        with pytest.raises(ValueError):
            bunk_allowance(30, 40, target=100.0)
        with pytest.raises(ValueError):
            bunk_allowance(30, 40, target=0.0)


class TestMustAttendRecovery:
    def test_below_target_needs_20(self):
        assert must_attend_recovery(10, 20) == 20

    def test_below_target_needs_40(self):
        assert must_attend_recovery(20, 40) == 40

    def test_at_target_zero(self):
        assert must_attend_recovery(30, 40) == 0

    def test_above_target_zero(self):
        assert must_attend_recovery(36, 40) == 0

    def test_one_short(self):
        # 29/40 = 72.5%; ceil((30 - 29) / 0.25) = 4
        assert must_attend_recovery(29, 40) == 4

    def test_custom_target(self):
        # 30/40 = 75%; target 80 -> ceil((32 - 30) / 0.2) = 10
        assert must_attend_recovery(30, 40, target=80.0) == 10

    def test_rejects_target_of_100(self):
        with pytest.raises(ValueError):
            must_attend_recovery(30, 40, target=100.0)

    def test_recovery_if_skip_next(self):
        # 20/40 with one more skip -> 20/41; ceil((30.75 - 20) / 0.25) = 43
        assert recovery_if_skip_next(20, 40) == 43

    def test_recovery_if_skip_next_at_target(self):
        # 30/40 -> skipping next makes 30/41 = 73.17%; ceil((30.75 - 30) / 0.25) = 3
        assert recovery_if_skip_next(30, 40) == 3

    def test_recovery_if_skip_next_full_attendance(self):
        assert recovery_if_skip_next(40, 40) == 0

    def test_zero_present(self):
        # 0/10 at 75% target: need 30 straight classes -> 30/40 = 75%
        assert must_attend_recovery(0, 10) == 30


class TestRiskTier:
    def test_safe(self):
        assert risk_tier(36, 40) is RiskTier.SAFE

    def test_safe_boundary(self):
        # exactly target + margin = 80.0
        assert risk_tier(32, 40, margin=5.0) is RiskTier.SAFE

    def test_warning(self):
        assert risk_tier(30, 40) is RiskTier.WARNING

    def test_warning_custom_margin(self):
        assert risk_tier(30, 40, margin=1.0) is RiskTier.WARNING

    def test_critical(self):
        assert risk_tier(20, 40) is RiskTier.CRITICAL

    def test_critical_custom_margin(self):
        assert risk_tier(28, 40, margin=1.0) is RiskTier.CRITICAL

    def test_rejects_invalid_target(self):
        with pytest.raises(ValueError):
            risk_tier(30, 40, target=0.0)
        with pytest.raises(ValueError):
            risk_tier(30, 40, target=100.0)

    def test_rejects_negative_margin(self):
        with pytest.raises(ValueError):
            risk_tier(30, 40, margin=-1.0)


class TestAttendanceSnapshot:
    def test_warning_snapshot(self):
        snap = attendance_snapshot(30, 40)
        assert snap.present == 30
        assert snap.total == 40
        assert snap.target == DEFAULT_TARGET_PERCENTAGE
        assert snap.percentage == 75.0
        assert snap.tier is RiskTier.WARNING
        assert snap.bunk_allowance == 0
        assert snap.recovery_classes == 0
        assert snap.recovery_if_skip_next == 3

    def test_critical_snapshot(self):
        snap = attendance_snapshot(10, 20)
        assert snap.tier is RiskTier.CRITICAL
        assert snap.recovery_classes == 20
        assert snap.bunk_allowance == 0

    def test_rounding(self):
        assert attendance_snapshot(1, 3).percentage == pytest.approx(33.33)

    def test_rejects_invalid_target(self):
        with pytest.raises(ValueError):
            attendance_snapshot(30, 40, target=0.0)
        with pytest.raises(ValueError):
            attendance_snapshot(30, 40, target=100.0)

    def test_rejects_invalid_counts(self):
        with pytest.raises(ValueError):
            attendance_snapshot(-1, 40)

    def test_frozen(self):
        snap = attendance_snapshot(30, 40)
        with pytest.raises(AttributeError):
            snap.present = 99
