"""Where to refuel along a fixed route.

Model: each candidate station sits at a mile along the route and `offset` miles off it, so stopping there
costs a round trip of 2 x offset miles (passing it costs nothing). The tank holds `range_miles / mpg`
gallons, any amount can be bought, and the vehicle starts with `start_range` miles of fuel. A plan must
never run dry, including on the way to and from a station.

* `plan_fixed_stops`: the exact cheapest purchases for a given set of stations to visit. Adding each
  visited station's round trip to the distance turns the trip into a straight line, where the classic
  greedy rule is optimal: at each stop, if a strictly cheaper stop (or the destination) is within range,
  buy just enough to reach it; otherwise fill the tank.

* `plan_with_stop_penalty`: chooses which stations to visit by minimising `fuel cost + stop_penalty * stops`,
  detour fuel included. A dynamic program over (station, fuel level in whole miles) does this; a running
  minimum makes each station O(range), so a coast-to-coast trip with ~450 candidates takes a few ms. The
  chosen stations go through `plan_fixed_stops` for exact gallons. With a penalty of 0 it finds the
  cheapest plan, which tends to make many small top-ups (17 stops for New York to Los Angeles).

* `plan_cheapest`: the greedy rule over every station, exactly optimal when stations are on the route.
"""

from dataclasses import dataclass

import numpy as np

_EPS = 1e-9


@dataclass(frozen=True)
class Vehicle:
    range_miles: float = 500.0
    mpg: float = 10.0

    @property
    def tank_gallons(self) -> float:
        return self.range_miles / self.mpg


@dataclass(frozen=True)
class Purchase:
    index: int  # position in the caller's miles/prices arrays
    mile: float
    price: float
    gallons: float
    arrival_fuel_gallons: float  # in the tank on reaching the station, after any detour
    detour_miles: float = 0.0  # round trip from the route to the station and back

    @property
    def cost(self) -> float:
        return self.gallons * self.price


@dataclass(frozen=True)
class FuelPlan:
    purchases: list[Purchase]

    @property
    def gallons(self) -> float:
        return sum(p.gallons for p in self.purchases)

    @property
    def cost(self) -> float:
        return sum(p.cost for p in self.purchases)

    @property
    def detour_miles(self) -> float:
        return sum(p.detour_miles for p in self.purchases)


@dataclass(frozen=True)
class Gap:
    """A stretch the vehicle cannot cover. Indexes are None for the trip's start or end."""

    from_mile: float
    to_mile: float
    from_index: int | None
    to_index: int | None

    @property
    def miles(self) -> float:
        return self.to_mile - self.from_mile


class NoFeasiblePlan(Exception):
    def __init__(self, gap: Gap):
        super().__init__(f"no reachable fuel between mile {gap.from_mile:.0f} and mile {gap.to_mile:.0f}")
        self.gap = gap


def _arrays(miles, prices=None, offsets=None):
    miles = np.asarray(miles, dtype=float)
    prices = None if prices is None else np.asarray(prices, dtype=float)
    offsets = np.zeros(len(miles)) if offsets is None else np.asarray(offsets, dtype=float)
    return miles, prices, offsets


def _reachability(miles, offsets, total_miles, vehicle, start_range) -> tuple[Gap | None, list[int]]:
    """Scan the route filling up wherever possible. Returns the first gap (or None) and, when the trip is
    feasible, one feasible chain of stops (the furthest-reaching station each time)."""
    range_miles = vehicle.range_miles
    order = np.lexsort((offsets, miles))
    frontier, setter = min(start_range, range_miles), None  # furthest route mile reachable, and from where
    previous: dict[int, int | None] = {}
    for i in order.tolist():
        if miles[i] + offsets[i] <= frontier + _EPS:  # can get to the station
            previous[i] = setter
            reach = miles[i] - offsets[i] + range_miles  # fill up, then drive back to the route
            if reach > frontier:
                frontier, setter = reach, i
    if total_miles <= frontier + _EPS:
        chain = _fewest_stops(miles, offsets, total_miles, range_miles, start_range, order)
        if chain is None:  # always feasible: each station is reached from the one before it
            chain = []
            while setter is not None:
                chain.append(setter)
                setter = previous[setter]
            chain.reverse()
        return None, chain
    from_mile = 0.0 if setter is None else float(miles[setter])
    beyond = [i for i in order.tolist() if i not in previous and miles[i] > from_mile]
    to_index = beyond[0] if beyond else None
    to_mile = float(total_miles if to_index is None else miles[to_index])
    return Gap(from_mile, to_mile, setter, to_index), []


def _fewest_stops(miles, offsets, total_miles, range_miles, start_range, order) -> list[int] | None:
    """Fewest-stops chain: from each stop, go on to the reachable station that gets furthest."""
    chain, reach, last_mile = [], min(start_range, range_miles), 0.0
    while total_miles > reach + _EPS:
        best, best_reach = None, reach
        for i in order.tolist():
            if miles[i] >= last_mile and miles[i] + offsets[i] <= reach + _EPS:
                station_reach = miles[i] - offsets[i] + range_miles
                if station_reach > best_reach + _EPS:
                    best, best_reach = i, station_reach
        if best is None:
            return None
        chain.append(best)
        reach, last_mile = best_reach, float(miles[best])
    return chain


def find_gap(miles, total_miles: float, vehicle: Vehicle, start_range: float, offsets=None) -> Gap | None:
    """The first stretch the vehicle cannot cover even when filling up at every station, if any."""
    miles, _, offsets = _arrays(miles, offsets=offsets)
    return _reachability(miles, offsets, total_miles, vehicle, start_range)[0]


def plan_fixed_stops(
    miles, prices, total_miles: float, vehicle: Vehicle, start_range: float, stops, offsets=None
) -> FuelPlan:
    """Cheapest purchases when visiting the given stations. A station where nothing needs to be bought is
    then dropped (saving its detour) and the plan recomputed for the rest."""
    miles, prices, offsets = _arrays(miles, prices, offsets)
    start_range = min(start_range, vehicle.range_miles)
    stops = sorted((int(i) for i in stops), key=lambda i: (miles[i], prices[i]))
    previous = None
    while True:
        try:
            purchases = _greedy_visiting(miles, prices, offsets, stops, total_miles, vehicle, start_range)
        except NoFeasiblePlan:
            if previous is None:
                raise
            # Each dropped stop needed less than _EPS of fuel, but together they can come to just over it.
            # The plan that still visited them was feasible, so keep it.
            return FuelPlan(previous)
        bought = {p.index for p in purchases}
        if len(bought) == len(stops):
            return FuelPlan(purchases)
        previous, stops = purchases, [i for i in stops if i in bought]


def plan_cheapest(miles, prices, total_miles: float, vehicle: Vehicle, start_range: float, subset=None) -> FuelPlan:
    """Exactly cheapest plan when every station is on the route (no detours)."""
    stops = range(len(miles)) if subset is None else subset
    return plan_fixed_stops(miles, prices, total_miles, vehicle, start_range, stops)


def _greedy_visiting(miles, prices, offsets, stops, total_miles, vehicle, start_range) -> list[Purchase]:
    """Greedy over `stops` (sorted), all of which are visited. Detours are folded into "virtual" positions:
    a stop's position is its route mile plus its approach plus every earlier stop's round trip."""
    range_miles = vehicle.range_miles
    n = len(stops)
    position, detour = [], 0.0
    for i in stops:
        position.append(miles[i] + detour + offsets[i])
        detour += 2 * offsets[i]
    end = total_miles + detour

    points = [0.0, *position, end]
    for k in range(n + 1):
        allowed = start_range if k == 0 else range_miles
        if points[k + 1] - points[k] > allowed + _EPS:
            from_index = None if k == 0 else stops[k - 1]
            to_index = None if k == n else stops[k]
            raise NoFeasiblePlan(
                Gap(
                    0.0 if from_index is None else float(miles[from_index]),
                    float(total_miles if to_index is None else miles[to_index]),
                    from_index,
                    to_index,
                )
            )

    price = [float(prices[i]) for i in stops]
    next_cheaper, stack = [n] * n, []  # nearest strictly cheaper stop ahead; n = the destination
    for j in range(n - 1, -1, -1):
        while stack and price[stack[-1]] >= price[j]:
            stack.pop()
        next_cheaper[j] = stack[-1] if stack else n
        stack.append(j)

    fuel, at, purchases = start_range, 0.0, []  # fuel in miles of range
    for j, i in enumerate(stops):
        fuel = max(fuel - (position[j] - at), 0.0)
        at = position[j]
        target_position = end if next_cheaper[j] == n else position[next_cheaper[j]]
        target = min(target_position - position[j], range_miles)
        if fuel < target - _EPS:
            purchases.append(
                Purchase(
                    i,
                    float(miles[i]),
                    price[j],
                    (target - fuel) / vehicle.mpg,
                    fuel / vehicle.mpg,
                    2 * float(offsets[i]),
                )
            )
            fuel = target
    return purchases


def plan_with_stop_penalty(
    miles,
    prices,
    total_miles: float,
    vehicle: Vehicle,
    start_range: float,
    stop_penalty: float,
    offsets=None,
    resolution: float = 1.0,
) -> FuelPlan:
    """Minimise fuel cost (detours included) + `stop_penalty` per stop."""
    miles, prices, offsets = _arrays(miles, prices, offsets)
    start_range = min(start_range, vehicle.range_miles)
    gap, chain = _reachability(miles, offsets, total_miles, vehicle, start_range)
    if gap:
        raise NoFeasiblePlan(gap)
    if stop_penalty <= 0 and not offsets.any():
        return plan_cheapest(miles, prices, total_miles, vehicle, start_range)

    # Fuel is discretised to `resolution`-mile units (see _choose_stops). The optimistic rounding never rules
    # out a good plan; if the stations it picks turn out to be a fraction of a mile out of reach, it is retried
    # at a finer resolution. Failing that (a leg within a rounding error of the limit), the cheapest of a few
    # exactly-checked fallbacks is used: the conservative rounding's plan, the fewest-stops chain, the
    # optimistic choice plus that chain, and every station (dropping those where nothing is bought).
    def exact(stops) -> FuelPlan | None:
        try:
            return plan_fixed_stops(miles, prices, total_miles, vehicle, start_range, stops, offsets)
        except NoFeasiblePlan:
            return None

    def choose(conservative: bool, step: float) -> list[int] | None:
        return _choose_stops(
            miles, prices, offsets, total_miles, vehicle, start_range, stop_penalty, step, conservative
        )

    optimistic = []
    for step in (resolution, resolution / 4):
        chosen = choose(conservative=False, step=step)
        plan = exact(chosen) if chosen is not None else None
        if plan is not None:
            return plan
        optimistic = chosen or optimistic
    candidates = [
        choose(conservative=True, step=resolution / 4),
        chain,
        sorted({*optimistic, *chain}),
        range(len(miles)),
    ]
    plans = [plan for stops in candidates if stops is not None and (plan := exact(stops)) is not None]
    return min(plans, key=lambda plan: plan.cost + stop_penalty * len(plan.purchases))


def _choose_stops(
    miles, prices, offsets, total_miles, vehicle, start_range, stop_penalty, resolution, conservative
) -> list[int] | None:
    """The DP. Returns the stations to visit, or None if it found no plan at this rounding.

    State: fuel on reaching a station's point on the route, in units of `resolution` miles. Stopping at a
    station `o` units off the route with `f` units turns into leaving with `h` units after buying
    `h - f + 2o` units, provided `f >= o` (enough to get there) and `h + o <= capacity` (it must fit).
    For each `h` the best `f` is a prefix minimum, so a station costs O(capacity).

    Rounding to whole units can flip a borderline leg between feasible and infeasible, so there are two modes
    (positions are rounded half up in both):
    * optimistic: detours rounded down, starting fuel rounded half up, full capacity. Every leg that is
      feasible in real miles stays feasible, so no good plan is ruled out; a chosen set can be a fraction
      of a mile infeasible, which the caller detects.
    * conservative: detours rounded up, starting fuel rounded down by half a unit, one unit of capacity
      held back. Every chosen set is feasible in real miles.
    """
    n = len(miles)
    order = np.lexsort((prices, miles))
    cap = int(vehicle.range_miles / resolution) - (1 if conservative else 0)
    start_units = np.floor(start_range / resolution + (-0.5 if conservative else 0.5))
    start = max(0, min(cap, int(start_units)))
    pos = np.floor(miles[order] / resolution + 0.5).astype(np.int64)
    detour = (np.ceil if conservative else np.floor)(offsets[order] / resolution).astype(np.int64)
    hops = np.diff(pos, prepend=0)
    end_hop = int(np.floor(total_miles / resolution + 0.5)) - (int(pos[-1]) if n else 0)
    if (n and hops.max() > cap) or end_hop > cap:
        return None
    unit_cost = prices[order] * resolution / vehicle.mpg

    levels = np.arange(cap + 1)
    cost = np.full(cap + 1, np.inf)  # cost[f]: cheapest way to be at this point with f units of fuel
    cost[start] = 0.0
    came_from = np.full((n, cap + 1), -1, dtype=np.int32)  # fuel on arrival if we stopped here, else -1
    for k in range(n):
        h = int(hops[k])
        if h:  # drive along the route: every fuel level drops by the distance
            cost[:-h] = cost[h:]
            cost[-h:] = np.inf
        o = int(detour[k])
        if 2 * o > cap:
            continue
        v = cost - (levels - 2 * o) * unit_cost[k]
        v[:o] = np.inf  # can't reach the station
        best = np.minimum.accumulate(v)
        best_from = np.maximum.accumulate(np.where(v <= best, levels, 0))
        upto = np.minimum(levels + 2 * o, cap)  # buying can't be negative: f <= h + 2o
        stop = best[upto] + levels * unit_cost[k] + stop_penalty
        if o:
            stop[cap - o + 1 :] = np.inf  # must fit in the tank at the station
        better = stop < cost - _EPS
        came_from[k] = np.where(better, best_from[upto], -1)
        cost = np.where(better, stop, cost)

    tail = cost[end_hop:]
    if not np.isfinite(tail).any():
        return None
    level = end_hop + int(np.argmin(tail))
    chosen = []
    for k in range(n - 1, -1, -1):
        if came_from[k, level] >= 0:
            chosen.append(int(order[k]))
            level = int(came_from[k, level])
        level += int(hops[k])
    return sorted(chosen)
