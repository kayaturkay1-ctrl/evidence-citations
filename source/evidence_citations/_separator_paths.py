"""Second-order separator paths and exact min-marginals on a finite DAG.

Only raster-derived costs enter this solver. An envelope contains every grid
node on a path within a fixed energy excess of the optimum; it is not a
posterior probability or a statistical confidence interval.
"""
from math import inf, isfinite


VELOCITIES = (-1, 0, 1)


def path_envelope(costs, cancel, *, slope=0.04, curvature=0.08, excess=0.02):
    """Minimize data, first-difference and second-difference energy exactly.

    The state (x, v) retains the preceding horizontal displacement. Costs are
    nonnegative, with infinity for word-box intersections. The grid is bounded
    by the caller. Forward and backward tables give conditional path minima.
    """
    rows = len(costs)
    columns = len(costs[0]) if costs else 0
    if not 2 <= rows <= 96 or not 3 <= columns <= 41:
        raise ValueError('Separator lattice exceeds the bounded grid contract.')
    if any(len(row) != columns for row in costs):
        raise ValueError('Separator lattice must be rectangular.')
    forward = [[[inf] * 3 for _ in range(columns)] for _ in range(rows)]
    backward = [[[inf] * 3 for _ in range(columns)] for _ in range(rows)]
    for x in range(columns):
        forward[0][x][1] = costs[0][x]
    for y in range(1, rows):
        if y % 8 == 0:
            cancel.check()
        for x in range(columns):
            if not isfinite(costs[y][x]):
                continue
            for state, velocity in enumerate(VELOCITIES):
                previous_x = x - velocity
                if not 0 <= previous_x < columns:
                    continue
                transition = min(
                    forward[y - 1][previous_x][prior]
                    + curvature * abs(velocity - previous_velocity) / 2
                    for prior, previous_velocity in enumerate(VELOCITIES))
                forward[y][x][state] = costs[y][x] + slope * abs(velocity) + transition
    best = min(value for states in forward[-1] for value in states)
    if not isfinite(best):
        return None
    for x in range(columns):
        backward[-1][x] = [0.0] * 3
    for y in range(rows - 2, -1, -1):
        if y % 8 == 0:
            cancel.check()
        for x in range(columns):
            for state, velocity in enumerate(VELOCITIES):
                future = []
                for following, next_velocity in enumerate(VELOCITIES):
                    next_x = x + next_velocity
                    if 0 <= next_x < columns:
                        future.append(costs[y + 1][next_x] + slope * abs(next_velocity)
                                      + curvature * abs(next_velocity - velocity) / 2
                                      + backward[y + 1][next_x][following])
                backward[y][x][state] = min(future, default=inf)
    limit = best + excess * rows + 1e-10
    envelope = []
    for y in range(rows):
        nodes = [x for x in range(columns)
                 if min(forward[y][x][v] + backward[y][x][v] for v in range(3)) <= limit]
        if not nodes:
            return None
        envelope.append((min(nodes), max(nodes)))
    return dict(energy=best / rows, envelope=envelope,
                excess_per_row=excess, slope_weight=slope, curvature_weight=curvature,
                grid=[rows, columns], algorithm='second-order-dag-min-marginals')
