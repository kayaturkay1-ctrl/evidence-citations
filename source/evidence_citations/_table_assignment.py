"""Ordered header assignment with interval costs and conditional optima.

Every header is assigned once and column order is preserved. A target cell is
certified only when its feasible upper cost beats the lower cost of every
competing target column under a fixed structural hypothesis.
"""
from dataclasses import dataclass
from math import inf, isfinite
from statistics import median


@dataclass(frozen=True)
class AssignmentPolicy:
    coordinate_radius_heights: float = 0.08
    minimum_scale_heights: float = 0.20
    maximum_distance_heights: float = 1.50
    comparison_tolerance: float = 1e-9
    maximum_headers: int = 32
    maximum_columns: int = 32


POLICY = AssignmentPolicy()


def huber(residual):
    magnitude = abs(residual)
    return magnitude * magnitude / 2 if magnitude <= 1 else magnitude - 0.5


def horizontal_anchors(box):
    return (box[0], (box[0] + box[2]) / 2, box[2])


def robust_tracks(rows, height):
    """Retain column positions while estimating alignment and dispersion."""
    column_count = len(rows[0])
    tracks = []
    for column in range(column_count):
        samples = [horizontal_anchors(row[column]['box']) for row in rows
                   if len(row) == column_count and row[column]['ids']]
        if not samples:
            samples = [horizontal_anchors(rows[0][column]['box'])]
        centers = tuple(median(sample[axis] for sample in samples) for axis in range(3))
        deviations = tuple(1.4826 * median(abs(sample[axis] - centers[axis]) for sample in samples)
                           for axis in range(3))
        scales = tuple(max(POLICY.minimum_scale_heights * height, value) for value in deviations)
        tracks.append(dict(anchors=centers, scales=scales, observations=len(samples)))
    return tracks


def cost_intervals(headers, tracks, height):
    radius = 2 * POLICY.coordinate_radius_heights * height
    lower, upper = [], []
    for header in headers:
        anchors = horizontal_anchors(header['ink_box'])
        low_row, high_row = [], []
        for track in tracks:
            distances = [abs(a - b) for a, b in zip(anchors, track['anchors'])]
            possible_span = header['box'][0] - radius <= track['anchors'][1] <= header['box'][2] + radius
            certain_span = header['box'][0] + radius <= track['anchors'][1] <= header['box'][2] - radius
            distance_limit = POLICY.maximum_distance_heights * height
            possible_fit = min(distances) - radius <= distance_limit
            certain_fit = min(distances) + radius <= distance_limit
            low_row.append(min(huber(max(0.0, distance - radius) / scale)
                               for distance, scale in zip(distances, track['scales']))
                           if possible_span and possible_fit else inf)
            high_row.append(min(huber((distance + radius) / scale)
                                for distance, scale in zip(distances, track['scales']))
                            if certain_span and certain_fit else inf)
        lower.append(low_row)
        upper.append(high_row)
    return lower, upper


def optimum(costs, target=None):
    """Min-plus dynamic programming for a monotone injective assignment.

    target=(header_index, column_index) forces one edge. Every other heading is
    still included. Unmatched columns are permitted.
    """
    header_count = len(costs)
    column_count = len(costs[0]) if costs else 0
    if (not header_count or header_count > column_count
            or header_count > POLICY.maximum_headers or column_count > POLICY.maximum_columns):
        return inf, ()
    if target and not (0 <= target[0] < header_count and 0 <= target[1] < column_count):
        return inf, ()
    values = [[inf] * (column_count + 1) for _ in range(header_count + 1)]
    parents = {}
    values[0][0] = 0.0
    for column in range(1, column_count + 1):
        values[0][column] = 0.0
    for header in range(1, header_count + 1):
        for column in range(1, column_count + 1):
            skipped = values[header][column - 1]
            forced_here = target is not None and header - 1 == target[0]
            allowed = not forced_here or column - 1 == target[1]
            assigned = values[header - 1][column - 1] + costs[header - 1][column - 1] if allowed else inf
            if assigned <= skipped:
                values[header][column] = assigned
                parents[header, column] = True
            else:
                values[header][column] = skipped
                parents[header, column] = False
    total = values[header_count][column_count]
    if not isfinite(total):
        return inf, ()
    assigned = []
    header, column = header_count, column_count
    while header:
        if parents[header, column]:
            assigned.append(column - 1)
            header -= 1
        column -= 1
    return total, tuple(reversed(assigned))


def possible_columns(lower, upper, target):
    """Include every column that could win within the cost intervals."""
    bounds = []
    for column in range(len(lower[0])):
        lower_cost, _ = optimum(lower, (target, column))
        upper_cost, assignment = optimum(upper, (target, column))
        bounds.append(dict(column=column, lower=lower_cost, upper=upper_cost, assignment=assignment))
    finite = [item for item in bounds if isfinite(item['upper'])]
    if not finite:
        return [], dict(status='infeasible')
    winner = min(finite, key=lambda item: item['upper'])
    alternatives = [item for item in bounds if item['lower'] <= winner['upper'] + POLICY.comparison_tolerance]
    other_lower = min((item['lower'] for item in bounds if item['column'] != winner['column']), default=inf)
    gap = other_lower - winner['upper']
    certificate = dict(
        status='unique' if len(alternatives) == 1 else 'ambiguous',
        selected_column=winner['column'], assignment=list(winner['assignment']),
        feasible_upper_cost=winner['upper'],
        competing_lower_cost=other_lower if isfinite(other_lower) else None,
        robust_gap=gap if isfinite(gap) else None,
        coordinate_radius_heights=POLICY.coordinate_radius_heights,
        maximum_distance_heights=POLICY.maximum_distance_heights,
        costs=[dict(column=item['column'],
                    lower=item['lower'] if isfinite(item['lower']) else None,
                    upper=item['upper'] if isfinite(item['upper']) else None) for item in bounds],
    )
    return [item['column'] for item in alternatives], certificate
