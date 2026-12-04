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
    plan_fixed_stops,
    plan_with_stop_penalty,
)

TRUCK = Vehicle(range_miles=500, mpg=10)


def simulate(plan, miles, total, start_range, vehicle=TRUCK, offsets=None):
    """Drive the plan, detours included, and return the fuel (in miles) at the finish. Fails if the tank
    runs dry or overflows."""
    offsets = [0.0] * len(miles) if offsets is None else offsets
    fuel, position = start_range, 0.0
    for purchase in sorted(plan.purchases, key=lambda p: p.mile):
        assert purchase.mile == pytest.approx(miles[purchase.index])
        assert purchase.detour_miles == pytest.approx(2 * offsets[purchase.index])
        fuel -= purchase.mile - position + offsets[purchase.index]
        position = purchase.mile
        assert fuel >= -1e-6, "ran out of fuel before a stop"
        assert purchase.arrival_fuel_gallons == pytest.approx(fuel / vehicle.mpg, abs=1e-6)
        assert purchase.gallons > 0
        fuel += purchase.gallons * vehicle.mpg
        assert fuel <= vehicle.range_miles + 1e-6, "bought more than fits in the tank"
        fuel -= offsets[purchase.index]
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


def test_detour_makes_a_cheaper_off_route_station_worse():
    # Same mile: on the route at $3.10, or 5 miles off it at $3.00. Arriving with 200 miles of fuel and
    # needing 400: 20 gal on the route ($62.00) beats 21 gal off it ($63.00, 10 of those miles are the detour).
    plan = plan_with_stop_penalty([300.0, 300.0], [3.10, 3.00], 700.0, TRUCK, 500.0, 0, offsets=[0.0, 5.0])
    (p,) = plan.purchases
    assert p.index == 0 and plan.cost == pytest.approx(62.0)
    # 1 mile off, the cheaper station wins: 20.2 gal x $3.00 = $60.60.
    plan = plan_with_stop_penalty([300.0, 300.0], [3.10, 3.00], 700.0, TRUCK, 500.0, 0, offsets=[0.0, 1.0])
    (p,) = plan.purchases
    assert p.index == 1 and p.gallons == pytest.approx(20.2) and p.detour_miles == 2.0
    assert p.arrival_fuel_gallons == pytest.approx(19.9)


def test_a_station_off_the_route_can_be_out_of_reach():
    # Mile 498 is reachable along the route, but the station is 3 miles off it: 501 miles of fuel needed.
    gap = find_gap([498.0], 700.0, TRUCK, 500.0, offsets=[3.0])
    assert gap is not None and gap.from_index is None and gap.to_index == 0
    assert find_gap([498.0], 700.0, TRUCK, 500.0, offsets=[2.0]) is None


def test_rounding_shortfalls_do_not_add_up_to_a_gap():
    # Found by Hypothesis: each station needs under a billionth of a mile of fuel, so neither buys any.
    # Dropping both must not leave the trip two billionths of a mile short and "infeasible".
    miles, total = [59.0, 59.000000001], 59.00000000199999
    plan = plan_cheapest(miles, [4.0, 3.0], total, TRUCK, start_range=59.0)
    simulate(plan, miles, total, start_range=59.0)


def test_fixed_stops_drop_stations_that_are_not_needed():
    # Nothing needs buying at the first station (a cheaper one is in range), so its 8-mile detour is dropped.
    plan = plan_fixed_stops([100.0, 300.0], [3.0, 2.9], 700.0, TRUCK, 500.0, stops=[0, 1], offsets=[4.0, 0.0])
    (p,) = plan.purchases
    assert p.index == 1 and p.gallons == pytest.approx(20.0)


# --- Properties on random instances ---


@st.composite
def feasible_trips(draw, max_stations=40, detours=False):
    """Random trips that can be completed. Stations are returned in shuffled order to exercise index
    bookkeeping; with `detours`, each is up to 10 miles off the route."""
    n = draw(st.integers(min_value=0, max_value=max_stations))
    limit = 480 if detours else 500
    legs = draw(st.lists(st.floats(0, limit, allow_nan=False), min_size=n + 1, max_size=n + 1))
    assume(sum(legs) > 0)
    miles = np.cumsum(legs)[:-1]
    prices = np.array(draw(st.lists(st.floats(2.5, 4.5, allow_nan=False), min_size=n, max_size=n)))
    offsets = np.array(draw(st.lists(st.sampled_from([0.0, 0.4, 1.5, 3.0, 9.9]), min_size=n, max_size=n)))
    if not detours:
        offsets = np.zeros(n)
    order = np.array(draw(st.permutations(range(n))), dtype=int)
    start_range = draw(st.floats(min(legs[0] + (offsets[0] if n else 0), 500), 500))
    trip = (miles[order].tolist(), prices[order].tolist(), float(np.sum(legs)), start_range, offsets[order].tolist())
    assume(find_gap(trip[0], trip[2], TRUCK, start_range, offsets=trip[4]) is None)
    return trip


@settings(max_examples=300, deadline=None)
@given(feasible_trips())
def test_cheapest_plan_is_feasible_and_buys_exactly_the_shortfall(trip):
    miles, prices, total, start_range, _ = trip
    plan = plan_cheapest(miles, prices, total, TRUCK, start_range)
    left = simulate(plan, miles, total, start_range)
    assert plan.gallons == pytest.approx(max(total - start_range, 0) / TRUCK.mpg, abs=1e-6)
    assert left == pytest.approx(max(start_range - total, 0), abs=1e-6)


@settings(max_examples=200, deadline=None)
@given(feasible_trips(detours=True), st.sampled_from([0.0, 1.0, 10.0, 40.0]))
def test_plans_with_detours_are_feasible_and_buy_exactly_what_they_burn(trip, penalty):
    miles, prices, total, start_range, offsets = trip
    plan = plan_with_stop_penalty(miles, prices, total, TRUCK, start_range, penalty, offsets=offsets)
    left = simulate(plan, miles, total, start_range, offsets=offsets)
    burned = total + plan.detour_miles
    assert plan.gallons == pytest.approx(max(burned - start_range, 0) / TRUCK.mpg, abs=1e-6)
    assert left == pytest.approx(max(start_range - burned, 0), abs=1e-6)


@settings(max_examples=200, deadline=None)
@given(feasible_trips(max_stations=7, detours=True), st.sampled_from([0.0, 1.0, 10.0, 40.0]))
def test_stop_penalty_plan_matches_brute_force(trip, penalty):
    """Against every subset of stations (plan_fixed_stops is exact for a given set), the DP's plan must be
    the best cost + penalty * stops, up to the DP's one-mile rounding of positions and detours."""
    miles, prices, total, start_range, offsets = trip
    plan = plan_with_stop_penalty(miles, prices, total, TRUCK, start_range, penalty, offsets=offsets)
    simulate(plan, miles, total, start_range, offsets=offsets)
    objective = plan.cost + penalty * len(plan.purchases)

    best = np.inf
    for k in range(len(miles) + 1):
        for subset in itertools.combinations(range(len(miles)), k):
            try:
                candidate = plan_fixed_stops(miles, prices, total, TRUCK, start_range, subset, offsets=offsets)
            except NoFeasiblePlan:
                continue
            best = min(best, candidate.cost + penalty * len(candidate.purchases))
    resolution_slack = 3 * max(prices, default=0) / TRUCK.mpg * (len(miles) + 1)  # <= 3 miles of fuel per stop
    assert best - 1e-6 <= objective <= best + resolution_slack


@settings(max_examples=100, deadline=None)
@given(feasible_trips(), st.floats(0.5, 50))
def test_stop_penalty_never_beats_the_cheapest_cost(trip, penalty):
    miles, prices, total, start_range, _ = trip
    cheapest = plan_cheapest(miles, prices, total, TRUCK, start_range)
    practical = plan_with_stop_penalty(miles, prices, total, TRUCK, start_range, penalty)
    simulate(practical, miles, total, start_range)
    assert practical.cost >= cheapest.cost - 1e-6
