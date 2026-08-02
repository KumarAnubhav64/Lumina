from datetime import time

import pytest

from logic.gaps import (
    DEFAULT_MIN_GAP_MINUTES,
    Gap,
    TimeSlot,
    current_class,
    current_gap,
    find_gaps,
    next_class,
)


def slot(h1: int, m1: int, h2: int, m2: int) -> TimeSlot:
    return TimeSlot(time(h1, m1), time(h2, m2))


def t(h: int, m: int) -> time:
    return time(h, m)


class TestFindGaps:
    def test_no_slots(self):
        assert find_gaps([]) == []

    def test_single_slot_no_gaps(self):
        assert find_gaps([slot(9, 0, 10, 0)]) == []

    def test_basic_gap(self):
        assert find_gaps([slot(9, 0, 10, 0), slot(11, 0, 12, 0)]) == [
            Gap(time(10, 0), time(11, 0), 60)
        ]

    def test_filters_by_minimum(self):
        # gaps of 15 and 30 minutes; threshold 30 keeps only the 30-min one
        slots = [slot(9, 0, 10, 0), slot(10, 15, 11, 0), slot(11, 30, 12, 0)]
        assert find_gaps(slots) == [Gap(time(11, 0), time(11, 30), 30)]

    def test_minimum_boundary_inclusive(self):
        assert find_gaps([slot(9, 0, 10, 0), slot(10, 30, 11, 0)]) == [
            Gap(time(10, 0), time(10, 30), 30)
        ]

    def test_unsorted_input(self):
        assert find_gaps([slot(11, 0, 12, 0), slot(9, 0, 10, 0)]) == [
            Gap(time(10, 0), time(11, 0), 60)
        ]

    def test_back_to_back_no_gap(self):
        assert find_gaps([slot(9, 0, 10, 0), slot(10, 0, 11, 0)]) == []

    def test_multiple_gaps(self):
        slots = [slot(9, 0, 10, 0), slot(11, 0, 12, 0), slot(13, 0, 14, 0)]
        assert find_gaps(slots, min_gap_minutes=0) == [
            Gap(time(10, 0), time(11, 0), 60),
            Gap(time(12, 0), time(13, 0), 60),
        ]

    def test_default_threshold_constant(self):
        assert DEFAULT_MIN_GAP_MINUTES == 30

    def test_rejects_negative_minimum(self):
        with pytest.raises(ValueError):
            find_gaps([], min_gap_minutes=-1)

    def test_rejects_invalid_slot(self):
        with pytest.raises(ValueError):
            find_gaps([slot(10, 0, 9, 0)])

    def test_rejects_overlapping_slots(self):
        with pytest.raises(ValueError):
            find_gaps([slot(9, 0, 11, 0), slot(10, 0, 12, 0)])

    def test_rejects_duplicate_slots(self):
        with pytest.raises(ValueError):
            find_gaps([slot(9, 0, 10, 0), slot(9, 0, 10, 0)])


class TestCurrentClass:
    SLOTS = [slot(9, 0, 10, 0), slot(11, 0, 12, 0)]

    def test_inside_class(self):
        assert current_class(self.SLOTS, t(9, 30)) == self.SLOTS[0]

    def test_exact_start_is_in_class(self):
        assert current_class(self.SLOTS, t(9, 0)) == self.SLOTS[0]

    def test_exact_end_is_not_in_class(self):
        assert current_class(self.SLOTS, t(10, 0)) is None

    def test_before_first_class(self):
        assert current_class(self.SLOTS, t(8, 59)) is None

    def test_between_classes(self):
        assert current_class(self.SLOTS, t(10, 30)) is None

    def test_inside_later_class(self):
        assert current_class(self.SLOTS, t(11, 30)) == self.SLOTS[1]

    def test_no_slots(self):
        assert current_class([], t(9, 0)) is None

    def test_rejects_overlapping_slots(self):
        with pytest.raises(ValueError):
            current_class([slot(9, 0, 11, 0), slot(10, 0, 12, 0)], t(9, 30))


class TestNextClass:
    SLOTS = [slot(9, 0, 10, 0), slot(11, 0, 12, 0)]

    def test_before_first_class(self):
        assert next_class(self.SLOTS, t(8, 0)) == self.SLOTS[0]

    def test_inside_class_returns_following(self):
        assert next_class(self.SLOTS, t(9, 30)) == self.SLOTS[1]

    def test_exact_start_returns_following(self):
        assert next_class(self.SLOTS, t(9, 0)) == self.SLOTS[1]

    def test_after_all_classes(self):
        assert next_class(self.SLOTS, t(12, 0)) is None

    def test_no_slots(self):
        assert next_class([], t(9, 0)) is None

    def test_rejects_overlapping_slots(self):
        with pytest.raises(ValueError):
            next_class([slot(9, 0, 11, 0), slot(10, 0, 12, 0)], t(8, 0))


class TestCurrentGap:
    SLOTS = [slot(9, 0, 10, 0), slot(11, 0, 12, 0)]

    def test_inside_gap(self):
        assert current_gap(self.SLOTS, t(10, 30)) == Gap(time(10, 0), time(11, 0), 60)

    def test_gap_start_is_free(self):
        assert current_gap(self.SLOTS, t(10, 0)) == Gap(time(10, 0), time(11, 0), 60)

    def test_in_class_is_not_a_gap(self):
        assert current_gap(self.SLOTS, t(9, 30)) is None

    def test_class_start_is_not_a_gap(self):
        assert current_gap(self.SLOTS, t(11, 0)) is None

    def test_before_first_class_is_not_a_gap(self):
        assert current_gap(self.SLOTS, t(8, 0)) is None

    def test_after_last_class_is_not_a_gap(self):
        assert current_gap(self.SLOTS, t(12, 30)) is None

    def test_short_gap_still_reported(self):
        # 10-minute gap is returned raw; thresholding is the caller's job
        slots = [slot(9, 0, 10, 0), slot(10, 10, 11, 0)]
        assert current_gap(slots, t(10, 5)) == Gap(time(10, 0), time(10, 10), 10)

    def test_no_slots(self):
        assert current_gap([], t(9, 0)) is None


class TestSubMinutePrecision:
    def test_gap_duration_floors_seconds(self):
        # 9:00:00-9:00:30 then 9:30:00-10:00: real gap is 29m30s -> 29 min
        slots = [TimeSlot(time(9, 0, 0), time(9, 0, 30)), slot(9, 30, 10, 0)]
        assert find_gaps(slots, min_gap_minutes=0) == [
            Gap(time(9, 0, 30), time(9, 30), 29)
        ]

    def test_seconds_gap_excluded_by_threshold(self):
        slots = [TimeSlot(time(9, 0, 0), time(9, 0, 30)), slot(9, 30, 10, 0)]
        assert find_gaps(slots) == []  # 29 min < default 30 min threshold

    def test_overlap_with_seconds_detected(self):
        # 9:00:00-9:00:30 and 9:00:15-9:30 overlap by 15 seconds
        slots = [TimeSlot(time(9, 0, 0), time(9, 0, 30)), TimeSlot(time(9, 0, 15), time(9, 30, 0))]
        with pytest.raises(ValueError):
            find_gaps(slots)

    def test_current_gap_respects_seconds(self):
        slots = [TimeSlot(time(9, 0, 0), time(9, 0, 30)), slot(9, 30, 10, 0)]
        assert current_gap(slots, time(9, 0, 30)) == Gap(time(9, 0, 30), time(9, 30), 29)
