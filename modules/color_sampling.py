"""Observed RGB sampling. Pixels describe appearance under the source lighting, not calibrated material albedo."""
from collections import Counter
import random
import math
from bisect import bisect_right
from functools import lru_cache
from pathlib import Path
import hashlib
import json

COLOR_COLUMNS = ('object_name', 'R', 'G', 'B', 'count')
ARCHITECTURE = frozenset(('wall', 'floor', 'ceiling', 'camera'))


def annotated_pixel_histogram(image, regions):
    """Count each unambiguously annotated RGB pixel exactly once.

    regions maps a stable instance ID to (category, list of polygons). Multiple
    polygons for one instance are unioned; overlap between distinct instances
    is ambiguous without a per-pixel occlusion label and is excluded. No
    intensity or frequency cutoff: white, black, rare and shadow pixels are
    still observed appearance. Coordinates are already in image pixel space.
    """
    import numpy as np
    from PIL import Image, ImageDraw
    rgb = np.asarray(image.convert('RGB'), dtype=np.uint8)
    masks = []
    coverage = np.zeros(rgb.shape[:2], dtype=np.uint16)
    for instance, (category, polygons) in sorted(regions.items()):
        mask = Image.new('1', image.size, 0)
        draw = ImageDraw.Draw(mask)
        for polygon in polygons:
            if len(polygon) >= 3:
                draw.polygon(polygon, fill=1)
        keep = np.asarray(mask, dtype=bool)
        coverage += keep
        masks.append((category, keep))
    totals = Counter()
    for category, mask in masks:
        pixels = rgb[mask & (coverage == 1)]
        if pixels.size == 0:
            continue
        values, counts = np.unique(pixels, axis=0, return_counts=True)
        totals.update({(category, *(int(c) for c in value)): int(count)
                       for value, count in zip(values, counts)})
    return [dict(zip(COLOR_COLUMNS, (*pixel, count)))
            for pixel, count in sorted(totals.items())]


def color_pool(table, category):
    """An empirical category distribution, or an explicit non-architectural prior."""
    category = category.lower()
    if category == 'camera':
        return None, 'not-a-rendered-object'
    if not set(COLOR_COLUMNS).issubset(table.columns):
        raise ValueError('Observed RGB table lacks its required columns')
    labels = table['object_name'].astype(str).str.lower()
    rows = table.loc[labels == category]
    if not rows.empty:
        return rows, 'observed-category-pixels'
    # A missing category has no defensible category-specific observation. Do
    # not let the much larger wall/floor masks dominate its fallback. Use the
    # pooled non-architectural observed distribution, disclosed as a prior.
    fallback = table.loc[~labels.isin(ARCHITECTURE)] if category not in ARCHITECTURE else table
    if fallback.empty:
        raise ValueError('No observed pixels for the requested RGB distribution')
    return fallback, ('pooled-nonarchitectural-pixels' if category not in ARCHITECTURE else 'pooled-scene-pixels')


class CompactColorPalette:
    """Exact empirical RGB counts in packed, non-pickled NumPy arrays.

    A single integer rank selects one observed pixel (with replacement).
    Category fallback is the concatenated pool of eligible observed counts,
    without requiring repeated DataFrame filters or materialized pixels.
    """
    def __init__(self, categories, offsets, rgb, counts):
        import numpy as np
        self.categories = tuple(str(c) for c in categories)
        self.offsets = np.asarray(offsets, dtype=np.int64)
        self.rgb = np.asarray(rgb)
        counts = np.asarray(counts)
        if (not self.categories or len(set(self.categories)) != len(self.categories)
                or tuple(sorted(self.categories)) != self.categories
                or any(not c or c != c.lower() for c in self.categories)
                or self.offsets.shape != (len(self.categories)+1,)
                or self.offsets[0] != 0 or self.offsets[-1] != len(self.rgb)
                or np.any(np.diff(self.offsets) <= 0)
                or self.rgb.ndim != 1 or counts.shape != self.rgb.shape
                or self.rgb.dtype.kind != 'u' or counts.dtype.kind != 'u'
                or np.any(self.rgb > 0xffffff) or np.any(counts == 0)):
            raise ValueError('Invalid packed empirical palette')
        self.index = {c:i for i,c in enumerate(self.categories)}
        self.cumulative = np.cumsum(counts, dtype=np.uint64)
        if len(self.cumulative) == 0 or np.any(self.cumulative[1:] <= self.cumulative[:-1]):
            raise ValueError('Palette count overflow or empty palette')
        self.starts = [int(self.cumulative[o-1]) if o else 0 for o in self.offsets[:-1]]
        self.totals = [int(self.cumulative[end-1])-start
                       for end,start in zip(self.offsets[1:], self.starts)]
        self.pool = {}
        for include_architecture in (False, True):
            ids = [i for i,c in enumerate(self.categories)
                   if include_architecture or c not in ARCHITECTURE]
            ends = []
            for i in ids:
                ends.append((ends[-1] if ends else 0)+self.totals[i])
            self.pool[include_architecture] = (ids,ends)

    @classmethod
    def read(cls, path):
        import numpy as np
        with np.load(path, allow_pickle=False) as data:
            if set(data.files) != {'categories','offsets','rgb','counts'}:
                raise ValueError('Unknown packed empirical palette schema')
            return cls(data['categories'], data['offsets'], data['rgb'], data['counts'])

    def draw(self, category, rng=random):
        import numpy as np
        category = category.lower()
        if category == 'camera':
            return (255,255,255), 'not-a-rendered-object'
        i = self.index.get(category)
        if i is not None:
            rank = rng.randrange(self.totals[i])
            source = 'observed-category-pixels'
        else:
            include = category in ARCHITECTURE
            ids,ends = self.pool[include]
            if not ends:
                raise ValueError('No observed pixels for requested RGB distribution')
            rank = rng.randrange(ends[-1])
            position = bisect_right(ends, rank)
            i = ids[position]
            rank -= ends[position-1] if position else 0
            source = 'pooled-scene-pixels' if include else 'pooled-nonarchitectural-pixels'
        position = np.searchsorted(self.cumulative, self.starts[i]+rank, side='right')
        packed = int(self.rgb[position])
        return (packed>>16,(packed>>8)&255,packed&255),source


def _file_sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):
            h.update(chunk)
    return h.hexdigest()


@lru_cache(maxsize=1)
def _cached_palette(path, csv, receipt, identity):
    proof = json.loads(Path(receipt).read_text(encoding='utf-8'))
    if _file_sha(path) != proof.get('packedSha256') or _file_sha(csv) != proof.get('sha256'):
        raise ValueError('Packed palette does not match its canonical source CSV receipt')
    return CompactColorPalette.read(path)


def compact_palette_if_present(path):
    p = Path(path).resolve()
    if not p.is_file():
        return None
    csv = p.with_suffix('.csv')
    receipt = p.with_suffix('.receipt.json')
    if not csv.is_file() or not receipt.is_file():
        raise ValueError('Packed palette requires its canonical source and receipt')
    identity = tuple((f.stat().st_size,f.stat().st_mtime_ns) for f in (p,csv,receipt))
    return _cached_palette(str(p),str(csv),str(receipt),identity)


def draw_rgb(table, category, rng=random):
    if isinstance(table, CompactColorPalette):
        return table.draw(category,rng)
    import numpy as np
    rows, source = color_pool(table, category)
    if rows is None:
        return (255, 255, 255), source
    values = rows[['R', 'G', 'B', 'count']].to_numpy(dtype=float)
    if (not np.isfinite(values).all() or (values[:, :3] < 0).any()
            or (values[:, :3] > 255).any() or (values[:, :3] != np.floor(values[:, :3])).any()
            or (values[:, 3] <= 0).any() or (values[:, 3] != np.floor(values[:, 3])).any()):
        raise ValueError('Invalid observed RGB values or pixel counts')
    index = rng.choices(range(len(values)), weights=values[:, 3].tolist(), k=1)[0]
    return tuple(int(c) for c in values[index, :3]), source


def srgb_channel_to_linear(value):
    value = float(value) / 255.0
    if not (0.0 <= value <= 1.0) or not math.isfinite(value):
        raise ValueError('RGB channel outside 0..255')
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def srgb_to_linear(rgb):
    return tuple(srgb_channel_to_linear(value) for value in rgb)
