import itertools

import numpy as np
import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from planner.services.optimizer import (
    NoFeasiblePlan,
    Vehicle,
    find_gap,
    plan_cheapest,
    plan_with_stop_penalty,
)

TRUCK = Vehicle(range_miles=500, mpg=10)


def simulate(plan, miles, total, start_range, vehicle=TRUCK):
    """Drive the plan and return the fuel (in miles) on arrival; fail if the tank runs dry or overflows."""
    fuel, position = start_range, 0.0
    for purchase in sorted(plan.purchases, key=lambda p: p.mile):
        assert purchase.mile == pytest.approx(miles[purchase.index])
        fuel -= purchase.mile - position
        position = purchase.mile
        assert fuel >= -1e-6, "ran out of fuel before a stop"
        assert purchase.gallons > 0
        fuel += purchase.gallons * vehicle.mpg
        assert fuel <= vehicle.range_miles + 1e-6, "bought more than fits in the tank"
    fuel -= total - position
    assert fuel >= -1e-6, "ran out of fuel before the finish"
    return fuel


# --- Hand-checked cases ---


def test_short_trip_needs_no_fuel():
    plan = plan_cheapest([100.0], [3.0], 400.0, TRUCK, start_range=500)
    assert plan.purchases == []


def test_trip_of_exactly_full_range():
    assert plan_cheapest([], [], 500.0, TRUCK, start_range=500).purchases == []


def test_buys_only_what_is_needed():
    plan = plan_cheapest([300.0], [3.0], 700.0, TRUCK, start_range=500)
    (p,) = plan.purchases
    assert p.gallons == pytest.approx(20.0)  # arrive with 200 mi of fuel, need 400 more
    assert plan.cost == pytest.approx(60.0)


def test_waits_for_a_cheaper_station_in_range():
    plan = plan_cheapest([100.0, 400.0], [4.0, 3.0], 900.0, TRUCK, start_range=500)
    (p,) = plan.purchases
    assert p.index == 1 and p.gallons == pytest.approx(40.0)
    assert plan.cost == pytest.approx(120.0)


def test_fills_up_when_nothing_cheaper_is_in_range():
    plan = plan_cheapest([50.0, 400.0], [3.0, 5.0], 800.0, TRUCK, start_range=100)
    assert [(p.index, round(p.gallons, 6)) for p in plan.purchases] == [(0, 45.0), (1, 25.0)]
    assert plan.cost == pytest.approx(45 * 3 + 25 * 5)


def test_gap_between_stations():
    with pytest.raises(NoFeasiblePlan) as exc:
        plan_cheapest([100.0, 700.0], [3.0, 3.0], 900.0, TRUCK, start_range=500)
    gap = exc.value.gap
    assert (gap.from_mile, gap.to_mile, gap.from_index, gap.to_index) == (100.0, 700.0, 0, 1)


def test_gap_at_the_start_and_at_the_end():
    gap = find_gap(np.array([150.0]), 300.0, TRUCK, start_range=100)
    assert (gap.from_index, gap.to_index, gap.miles) == (None, 0, 150.0)
    gap = find_gap(np.array([100.0]), 700.0, TRUCK, start_range=500)
    assert (gap.from_index, gap.to_index, gap.miles) == (0, None, 600.0)


def test_unsorted_input_and_index_mapping():
    plan = plan_cheapest([400.0, 100.0], [3.0, 4.0], 900.0, TRUCK, start_range=500)
    (p,) = plan.purchases
    assert p.index == 0 and p.mile == 400.0


def test_stop_penalty_trades_pennies_for_fewer_stops():
    # A station every 50 miles, each a cent cheaper than the last: the cheapest plan stops at almost
    # every one of them for a few gallons.
    miles = np.arange(50.0, 1500.0, 50.0)
    prices = 3.50 - 0.01 * np.arange(len(miles))
    cheapest = plan_with_stop_penalty(miles, prices, 1500.0, TRUCK, 500.0, stop_penalty=0)
    practical = plan_with_stop_penalty(miles, prices, 1500.0, TRUCK, 500.0, stop_penalty=10)
    assert len(cheapest.purchases) > 15
    assert len(practical.purchases) <= 3
    assert practical.cost >= cheapest.cost
    assert practical.cost - cheapest.cost < 10 * (len(cheapest.purchases) - len(practical.purchases))
    simulate(practical, miles, 1500.0, 500.0)


# --- Properties on random instances ---


@st.composite
def feasible_trips(draw, max_stations=40):
    """Random trips that can be completed: no leg between stations exceeds the range. Stations are
    returned in shuffled order to exercise index bookkeeping."""
    n = draw(st.integers(min_value=0, max_value=max_stations))
    legs = draw(st.lists(st.floats(0, 500, allow_nan=False), min_size=n + 1, max_size=n + 1))
    assume(sum(legs) > 0)
    miles = np.cumsum(legs)[:-1]
    prices = np.array(draw(st.lists(st.floats(2.5, 4.5, allow_nan=False), min_size=n, max_size=n)))
    order = np.array(draw(st.permutations(range(n))), dtype=int)
    start_range = draw(st.floats(legs[0], 500))
    return miles[order].tolist(), prices[order].tolist() if n else [], float(np.sum(legs)), start_range


@settings(max_examples=300, deadline=None)
@given(feasible_trips())
def test_cheapest_plan_is_feasible_and_buys_exactly_the_shortfall(trip):
    miles, prices, total, start_range = trip
    plan = plan_cheapest(miles, prices, total, TRUCK, start_range)
    left = simulate(plan, miles, total, start_range)
    assert plan.gallons == pytest.approx(max(total - start_range, 0) / TRUCK.mpg, abs=1e-6)
    assert left == pytest.approx(max(start_range - total, 0), abs=1e-6)


@settings(max_examples=150, deadline=None)
@given(feasible_trips(max_stations=7), st.sampled_from([1.0, 10.0, 40.0]))
def test_stop_penalty_plan_matches_brute_force(trip, penalty):
    """Against every subset of stations (greedy is optimal for a fixed subset), the DP's plan must be
    the best cost + penalty * stops, up to the DP's one-mile fuel resolution."""
    miles, prices, total, start_range = trip
    plan = plan_with_stop_penalty(miles, prices, total, TRUCK, start_range, penalty)
    simulate(plan, miles, total, start_range)
    objective = plan.cost + penalty * len(plan.purchases)

    best = np.inf
    for k in range(len(miles) + 1):
        for subset in itertools.combinations(range(len(miles)), k):
            try:
                candidate = plan_cheapest(miles, prices, total, TRUCK, start_range, subset=subset)
            except NoFeasiblePlan:
                continue
            best = min(best, candidate.cost + penalty * len(candidate.purchases))
    resolution_slack = 2 * max(prices, default=0) / TRUCK.mpg * (len(miles) + 1)  # <= 2 miles of fuel per stop
    assert best - 1e-6 <= objective <= best + resolution_slack


@settings(max_examples=100, deadline=None)
@given(feasible_trips(), st.floats(0.5, 50))
def test_stop_penalty_never_beats_the_cheapest_cost(trip, penalty):
    miles, prices, total, start_range = trip
    cheapest = plan_cheapest(miles, prices, total, TRUCK, start_range)
    practical = plan_with_stop_penalty(miles, prices, total, TRUCK, start_range, penalty)
    simulate(practical, miles, total, start_range)
    assert practical.cost >= cheapest.cost - 1e-6
