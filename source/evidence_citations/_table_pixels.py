"""Measure PDF raster separators and bound header-to-cell barrier crossings.

No OCR or numeric interpretation is performed. Original PDF word identities
remain the evidence. Rendering and measurements are owned by a PDF worker,
under PDF_LOCK; caches live only as long as that worker's current page state.
"""
from dataclasses import asdict, dataclass
from hashlib import sha256
from math import ceil, floor, inf, isfinite

from ._runtime import fitz
from ._separator_paths import path_envelope
from .errors import VerificationCancelled


@dataclass(frozen=True)
class PixelPolicy:
    render_scales: tuple = (2.0, 3.0)
    contrast_levels: tuple = (24.0, 48.0, 72.0)
    maximum_image_pixels: int = 2000000
    maximum_page_pixels: int = 8000000
    maximum_request_pixels: int = 16000000
    maximum_profiles: int = 12
    maximum_boundaries: int = 128
    maximum_request_boundaries: int = 256
    grid_rows: int = 64
    grid_columns: int = 25
    maximum_path_energy: float = 0.20
    path_excess: float = 0.02
    slope_weight: float = 0.04
    curvature_weight: float = 0.08
    pixel_weight_lower: float = 0.5
    pixel_weight_upper: float = 1.5


POLICY = PixelPolicy()


def axis_grid(low, high, count):
    return [low + (high - low) * index / (count - 1) for index in range(count)]


def midpoint(box):
    return ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)


class RasterCrop:
    def __init__(self, page, clip, scale, cancel):
        cancel.check()
        pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip,
                                 colorspace=fitz.csGRAY, alpha=False, annots=False)
        if pixmap.n != 1 or pixmap.width * pixmap.height > POLICY.maximum_image_pixels:
            raise ValueError('Unexpected or oversized grayscale raster.')
        self.samples = bytes(pixmap.samples_mv)
        self.width, self.height = pixmap.width, pixmap.height
        self.stride, self.x, self.y, self.scale = pixmap.stride, pixmap.x, pixmap.y, scale
        self.metadata = dict(scale=scale, dpi=72 * scale, width=self.width, height=self.height,
                             stride=self.stride, origin=[self.x, self.y], clip=list(clip),
                             sha256=sha256(self.samples).hexdigest(), annotations=False)

    def sample(self, x, y):
        # PDF-point to rendered-pixel mapping includes the cropped pixmap origin.
        px, py = floor(x * self.scale - self.x), floor(y * self.scale - self.y)
        if not (1 <= px < self.width - 1 and 1 <= py < self.height - 1):
            return None
        return sum(self.samples[(py + dy) * self.stride + px + dx]
                   for dy in (-1, 0, 1) for dx in (-1, 0, 1)) / 9


def lattice_features(raster, xs, ys, word_boxes, height, cancel):
    """Measure local darkness and reject paths cutting through known words."""
    measurements, protected = [], []
    flank = 0.40 * height
    for y in ys:
        cancel.check()
        crossing = [box for box in word_boxes if box[1] - .05 * height <= y <= box[3] + .05 * height]
        row, mask = [], []
        for x in xs:
            occupied = any(box[0] - .05 * height <= x <= box[2] + .05 * height for box in crossing)
            centre = raster.sample(x, y)
            left, right = raster.sample(x - flank, y), raster.sample(x + flank, y)
            if centre is None or left is None or right is None:
                row.append(None)
                mask.append(True)
            else:
                # Uniform shading cancels in this local contrast. Printed words
                # are independently protected by their original PDF boxes.
                row.append(max(0.0, max(left, right, centre) - centre))
                mask.append(occupied)
        measurements.append(row)
        protected.append(mask)
    return measurements, protected


def separator_profile(rasters, corridor, word_boxes, height, cancel):
    x0, y0, x1, y1 = corridor
    xs = axis_grid(x0, x1, POLICY.grid_columns)
    ys = axis_grid(y0, y1, POLICY.grid_rows)
    modes = {'rule': [], 'gutter': []}
    for raster in rasters:
        values, protected = lattice_features(raster, xs, ys, word_boxes, height, cancel)
        for threshold in POLICY.contrast_levels:
            for mode in modes:
                cancel.check()
                costs = []
                for row, mask in zip(values, protected):
                    costs.append([inf if blocked or value is None else
                                  (max(0.0, 1 - value / threshold) if mode == 'rule'
                                   else min(1.0, value / threshold))
                                  for value, blocked in zip(row, mask)])
                result = path_envelope(costs, cancel, slope=POLICY.slope_weight,
                                       curvature=POLICY.curvature_weight, excess=POLICY.path_excess)
                modes[mode].append(dict(scale=raster.scale, threshold=threshold, result=result))
    valid = {mode: variants for mode, variants in modes.items()
             if all(item['result'] is not None and item['result']['energy'] <= POLICY.maximum_path_energy
                    for item in variants)}
    diagnostics = [dict(mode=mode, variants=[dict(scale=item['scale'], threshold=item['threshold'],
                                                energy=item['result']['energy'] if item['result'] else None)
                                            for item in variants]) for mode, variants in modes.items()]
    if not valid:
        return dict(status='uninformative', corridor=list(corridor), modes=diagnostics)
    accepted = [item for variants in valid.values() for item in variants]
    # Union across resolutions, thresholds, line/gutter hypotheses AND all
    # near-optimal paths. Never interpret the count as independent votes.
    envelope = [[y, min(xs[item['result']['envelope'][row][0]] for item in accepted),
                 max(xs[item['result']['envelope'][row][1]] for item in accepted)]
                for row, y in enumerate(ys)]
    return dict(status='measured', corridor=list(corridor), envelope=envelope,
                accepted_modes=list(valid), modes=diagnostics,
                path_excess_per_row=POLICY.path_excess,
                protection='original PDF word boxes', interpretation='finite-family path envelope')


def envelope_at(profile, y, radius):
    points = profile['envelope']
    if y - radius < points[0][0] or y + radius > points[-1][0]:
        return None
    # The hull includes every slab touched by the perturbed y coordinate.
    # It contains linear interpolation of every admitted path in those slabs.
    touched = []
    for left, right in zip(points, points[1:]):
        if left[0] <= y + radius and y - radius <= right[0]:
            touched.extend((left, right))
    return min(point[1] for point in touched), max(point[2] for point in touched)


def side(point, envelope, radius):
    if point + radius < envelope[0]:
        return -1
    if point - radius > envelope[1]:
        return 1
    return 0


def crossing_intervals(headers, tracks, row_y, profiles, radius):
    active = [profile for profile in profiles if profile['status'] == 'measured']
    lower = [[0.0] * len(tracks) for _ in headers]
    upper = [[0.0] * len(tracks) for _ in headers]
    for i, header in enumerate(headers):
        hx, hy = midpoint(header['ink_box'])
        for j, track in enumerate(tracks):
            for profile in active:
                above, below = envelope_at(profile, hy, radius), envelope_at(profile, row_y, radius)
                if above is None or below is None:
                    upper[i][j] += 1
                    continue
                a, b = side(hx, above, radius), side(track['anchors'][1], below, radius)
                if a and b:
                    lower[i][j] += int(a != b)
                    upper[i][j] += int(a != b)
                else:
                    upper[i][j] += 1
    divisor = max(1, len(active))
    return ([[value / divisor for value in row] for row in lower],
            [[value / divisor for value in row] for row in upper])


class PixelEvidence:
    """Lazily render bounded table crops; no rendering occurs at construction."""
    def __init__(self, page, words, cancel, document_digest=None, request_budget=None):
        self.page, self.words, self.cancel = page, words, cancel
        self.document_digest = document_digest
        self.rasters, self.profiles = {}, {}
        self.pixels = self.boundaries = 0
        self.request_budget = request_budget if request_budget is not None else dict(pixels=0, boundaries=0)
        self.last_error = None

    def _render(self, corridor, height):
        # Only corridor samples and their contrast flanks are queried.
        # Keep a word-height margin for flank samples and 3x3 interpolation.
        x0, y0, x1, y1 = corridor
        clip = (fitz.Rect(x0 - height, y0 - height, x1 + height, y1 + height)
                & self.page.rect)
        key = tuple(clip)
        if key in self.rasters:
            return self.rasters[key]
        if self.page.rotation or clip.is_empty or not all(isfinite(value) for value in key):
            raise ValueError('Unsupported raster coordinate system.')
        estimates = [(ceil(clip.width * scale) + 2) * (ceil(clip.height * scale) + 2)
                     for scale in POLICY.render_scales]
        if (max(estimates) > POLICY.maximum_image_pixels
                or self.pixels + sum(estimates) > POLICY.maximum_page_pixels
                or self.request_budget['pixels'] + sum(estimates) > POLICY.maximum_request_pixels):
            raise ValueError('Raster pixel budget exceeded.')
        # Charge before rendering so a partial failure cannot evade the budget.
        self.pixels += sum(estimates)
        self.request_budget['pixels'] += sum(estimates)
        rendered = [RasterCrop(self.page, clip, scale, self.cancel) for scale in POLICY.render_scales]
        self.rasters[key] = rendered
        return rendered

    def measure(self, table, headers, values, tracks, height, radius):
        """Return pixel-cost intervals or an explicit unavailable result."""
        self.cancel.check()
        self.last_error = None
        try:
            return self._measure(table, headers, values, tracks, height, radius)
        except VerificationCancelled:
            raise
        except (ValueError, RuntimeError, TypeError, IndexError) as error:
            self.last_error = dict(status='unavailable', reason=str(error), error=type(error).__name__,
                                   policy=asdict(POLICY))
            return self.last_error

    def _measure(self, table, headers, values, tracks, height, radius):
        centres = [midpoint(cell['box'])[0] for cell in values]
        if any(b <= a for a, b in zip(centres, centres[1:])):
            raise ValueError('Column centres are not strictly ordered.')
        key = (tuple(table['box']), tuple(tuple(header['ids']) for header in headers), tuple(centres))
        if key not in self.profiles:
            if (len(self.profiles) >= POLICY.maximum_profiles
                    or self.boundaries + len(centres) - 1 > POLICY.maximum_boundaries
                    or self.request_budget['boundaries'] + len(centres) - 1 > POLICY.maximum_request_boundaries):
                raise ValueError('Raster separator budget exceeded.')
            self.boundaries += len(centres) - 1
            self.request_budget['boundaries'] += len(centres) - 1
            y0 = min(midpoint(header['ink_box'])[1] for header in headers) - .2 * height
            y1 = max(cell['box'][3] for row in table['rows'] for cell in row) + .2 * height
            if y1 <= y0:
                raise ValueError('Header and data bands have invalid geometry.')
            area = table['box']
            word_boxes = [tuple(word[:4]) for word in self.words
                          if area[0] - height <= midpoint(word)[0] <= area[2] + height
                          and y0 - height <= midpoint(word)[1] <= y1 + height]
            profiles, images = [], []
            for left, right in zip(centres, centres[1:]):
                self.cancel.check()
                mid = (left + right) / 2
                half = min((right - left) * .38, height)
                corridor = (mid - half, y0, mid + half, y1)
                rasters = self._render(corridor, height)
                images.extend(raster.metadata for raster in rasters)
                profiles.append(separator_profile(rasters, corridor, word_boxes, height, self.cancel))
            self.profiles[key] = dict(boundaries=profiles, images=images)
        profile = self.profiles[key]
        row_y = sum(midpoint(cell['box'])[1] for cell in values) / len(values)
        lower, upper = crossing_intervals(headers, tracks, row_y, profile['boundaries'], radius)
        active = sum(item['status'] == 'measured' for item in profile['boundaries'])
        return dict(status='measured' if active else 'uninformative', lower=lower, upper=upper,
                    certificate=dict(method='raster-separator-min-marginals-1',
                                     document_sha256=self.document_digest, page=self.page.number + 1,
                                     active_boundaries=active, policy=asdict(POLICY),
                                     asserted_value_used_for_selection=False, **profile))


def fuse_costs(lower, upper, pixel):
    """Bound geometry + lambda * crossing cost for the full weight interval."""
    return (
        [[cost + POLICY.pixel_weight_lower * pixel['lower'][i][j] for j, cost in enumerate(row)]
         for i, row in enumerate(lower)],
        [[cost + POLICY.pixel_weight_upper * pixel['upper'][i][j] for j, cost in enumerate(row)]
         for i, row in enumerate(upper)],
    )
