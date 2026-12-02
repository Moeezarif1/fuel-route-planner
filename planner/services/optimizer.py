"""Where to refuel along a fixed route.

Model: candidate stations sit at known miles along the route, each with a price per gallon. The tank
holds `range_miles / mpg` gallons, any amount can be bought, and the vehicle starts with `start_range`
miles of fuel. Two solvers:

* `plan_cheapest`: the classic greedy rule, which is exactly cost-optimal. At each station, if a
  strictly cheaper station (or the destination) is within range, buy just enough to reach the first
  one; otherwise fill the tank. O(n) after sorting.

* `plan_with_stop_penalty`: the cheapest plan tends to make many small top-ups (17 stops for New York
  to Los Angeles, six of them under 5 gallons). This dynamic program minimises
  `fuel cost + stop_penalty * stops` over states (station, fuel level in whole miles). A running
  minimum makes each station O(range), so a coast-to-coast trip with ~450 candidates takes a few ms.
  The stations it picks are then re-run through the greedy rule to get exact, continuous gallons.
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
    arrival_fuel_gallons: float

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


@dataclass(frozen=True)
class Gap:
    """A stretch longer than the fuel available for it. Indexes are None for the trip's start or end."""

    from_mile: float
    to_mile: float
    from_index: int | None
    to_index: int | None

    @property
    def miles(self) -> float:
        return self.to_mile - self.from_mile


class NoFeasiblePlan(Exception):
    def __init__(self, gap: Gap):
        super().__init__(f"no fuel between mile {gap.from_mile:.0f} and mile {gap.to_mile:.0f}")
        self.gap = gap


def find_gap(miles: np.ndarray, total_miles: float, vehicle: Vehicle, start_range: float) -> Gap | None:
    """The first stretch the vehicle cannot cover even when filling up at every station, if any."""
    order = np.argsort(miles, kind="stable")
    points = np.concatenate(([0.0], np.asarray(miles, dtype=float)[order], [total_miles]))
    legs = np.diff(points)
    allowed = np.full(len(legs), vehicle.range_miles, dtype=float)
    allowed[0] = min(start_range, vehicle.range_miles)
    bad = np.flatnonzero(legs > allowed + _EPS)
    if len(bad) == 0:
        return None
    k = int(bad[0])
    return Gap(
        from_mile=float(points[k]),
        to_mile=float(points[k + 1]),
        from_index=None if k == 0 else int(order[k - 1]),
        to_index=None if k == len(order) else int(order[k]),
    )


def plan_cheapest(miles, prices, total_miles: float, vehicle: Vehicle, start_range: float, subset=None) -> FuelPlan:
    """Exactly cost-optimal plan (greedy). `subset` restricts which stations may be used."""
    miles, prices = np.asarray(miles, dtype=float), np.asarray(prices, dtype=float)
    idx = np.arange(len(miles)) if subset is None else np.asarray(subset, dtype=int)
    start_range = min(start_range, vehicle.range_miles)
    gap = find_gap(miles[idx], total_miles, vehicle, start_range)
    if gap:
        raise NoFeasiblePlan(_remap(gap, idx))

    order = idx[np.lexsort((prices[idx], miles[idx]))]
    m, p = miles[order].tolist(), prices[order].tolist()
    n = len(order)
    # For each station, the nearest strictly cheaper station ahead (n = the destination, "free" fuel).
    next_cheaper, stack = [n] * n, []
    for i in range(n - 1, -1, -1):
        while stack and p[stack[-1]] >= p[i]:
            stack.pop()
        next_cheaper[i] = stack[-1] if stack else n
        stack.append(i)

    fuel, position, purchases = start_range, 0.0, []  # fuel is measured in miles of range
    for i in range(n):
        fuel = max(fuel - (m[i] - position), 0.0)
        position = m[i]
        target_mile = total_miles if next_cheaper[i] == n else m[next_cheaper[i]]
        target = min(target_mile - m[i], vehicle.range_miles)
        if fuel < target - _EPS:
            purchases.append(Purchase(int(order[i]), m[i], p[i], (target - fuel) / vehicle.mpg, fuel / vehicle.mpg))
            fuel = target
    return FuelPlan(purchases)


def plan_with_stop_penalty(
    miles,
    prices,
    total_miles: float,
    vehicle: Vehicle,
    start_range: float,
    stop_penalty: float,
    resolution: float = 1.0,
) -> FuelPlan:
    """Minimise fuel cost + `stop_penalty` per stop. A penalty of 0 gives the exactly cheapest plan."""
    miles, prices = np.asarray(miles, dtype=float), np.asarray(prices, dtype=float)
    start_range = min(start_range, vehicle.range_miles)
    if stop_penalty <= 0:
        return plan_cheapest(miles, prices, total_miles, vehicle, start_range)
    gap = find_gap(miles, total_miles, vehicle, start_range)
    if gap:
        raise NoFeasiblePlan(gap)

    # Fuel is discretised to `resolution`-mile units. First try plain rounding, which never rejects a feasible
    # set of stations but may (rarely) accept one whose longest leg is a fraction of a mile too long; if that
    # happens, retry with a unit of capacity held back, and as a last resort use the exact greedy plan.
    for conservative in (False, True):
        chosen = _choose_stops(miles, prices, total_miles, vehicle, start_range, stop_penalty, resolution, conservative)
        if chosen is None:
            continue
        try:
            return plan_cheapest(miles, prices, total_miles, vehicle, start_range, subset=chosen)
        except NoFeasiblePlan:
            continue
    return plan_cheapest(miles, prices, total_miles, vehicle, start_range)


def _choose_stops(miles, prices, total_miles, vehicle, start_range, stop_penalty, resolution, conservative):
    """The DP. Returns the indexes of the stations to stop at, or None if it found no plan.

    Fuel is counted in `resolution`-mile units and positions are rounded to the same grid. In conservative
    mode one unit of tank capacity is held back and the starting fuel is rounded down by half a unit, which
    guarantees the chosen stations are feasible in real (unrounded) miles.
    """
    n = len(miles)
    order = np.lexsort((prices, miles))
    cap = int(vehicle.range_miles / resolution) - (1 if conservative else 0)
    start_units = np.floor(start_range / resolution - 0.5) if conservative else np.rint(start_range / resolution)
    start = max(0, min(cap, int(start_units)))
    pos = np.rint(miles[order] / resolution).astype(np.int64)
    hops = np.diff(pos, prepend=0)
    end_hop = int(np.rint(total_miles / resolution)) - (int(pos[-1]) if n else 0)
    if (n and hops.max() > cap) or end_hop > cap:
        return None
    unit_cost = prices[order] * resolution / vehicle.mpg

    levels = np.arange(cap + 1)
    cost = np.full(cap + 1, np.inf)  # cost[f]: cheapest way to be here with f units of fuel
    cost[start] = 0.0
    came_from = np.empty((n, cap + 1), dtype=np.int32)  # fuel level on arrival if we bought here, else -1
    for k in range(n):
        h = int(hops[k])
        if h:  # drive: every fuel level drops by the distance
            cost[:-h] = cost[h:]
            cost[-h:] = np.inf
        # Stopping to reach level g costs min over f <= g of cost[f] + (g - f) * unit_cost + penalty.
        v = cost - levels * unit_cost[k]
        best = np.minimum.accumulate(v)
        best_from = np.maximum.accumulate(np.where(v <= best, levels, 0))
        stop = best + levels * unit_cost[k] + stop_penalty
        better = stop < cost - _EPS
        came_from[k] = np.where(better, best_from, -1)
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


def _remap(gap: Gap, idx: np.ndarray) -> Gap:
    def original(i):
        return None if i is None else int(idx[i])

    return Gap(gap.from_mile, gap.to_mile, original(gap.from_index), original(gap.to_index))
