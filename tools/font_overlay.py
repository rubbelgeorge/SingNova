"""Render SingStar's bitmap fonts at twice their resolution from the Graphik outlines.

The game's text renderer computes texture coordinates as x / scaleW and y / scaleH with the
values from the .fnt file, and places glyph quads from the .fnt metrics alone. An atlas with
twice the width and height, holding every glyph at twice its position and size, therefore
keeps the layout exactly as before while the 4K render target samples full-resolution glyphs.
The .fnt files stay unchanged. Glyphs the outline fonts lack are scaled up from the original.
"""

import math
from pathlib import Path
import re
import struct
import zlib

import numpy as np


SCALE = 2
FONT_FILES = {
    ("Graphik Light", False): "Graphik-Light.ttf",
    ("Graphik Regular", False): "Graphik-Regular.ttf",
    ("Graphik Medium", False): "Graphik-Medium.ttf",
    ("Graphik Bold", False): "Graphik-Bold.ttf",  # SingStar Celebration
    ("Graphik Extralight", False): "Graphik Extralight.otf",  # SingStar Celebration
    ("Graphik Regular", True): "Graphik Regular Italic.otf",
}
TOLERANCE = 0.05  # maximum curve flattening error in pixels


# ---------------------------------------------------------------------------- outline fonts

class OutlineFont:
    """Glyph outlines and advance widths of a TrueType or CFF-flavored OpenType font."""

    def __init__(self, path):
        self.data = Path(path).read_bytes()
        count = struct.unpack_from(">H", self.data, 4)[0]
        self.tables = {}
        for i in range(count):
            tag, _, offset, length = struct.unpack_from(">4sIII", self.data, 12 + 16 * i)
            self.tables[tag.decode("latin-1")] = (offset, length)
        self.units_per_em = struct.unpack_from(">H", self.data, self.tables["head"][0] + 18)[0]
        self.cmap = self._read_cmap()
        self._read_metrics()
        if "glyf" in self.tables:
            self.loca_long = struct.unpack_from(">h", self.data, self.tables["head"][0] + 50)[0] == 1
            self.outline = self._glyf_outline
        else:
            self.cff = CompactFont(self.data, self.tables["CFF "][0])
            self.outline = self.cff.outline

    def _read_cmap(self):
        base = self.tables["cmap"][0]
        count = struct.unpack_from(">H", self.data, base + 2)[0]
        subtables = {}
        for i in range(count):
            platform, encoding, offset = struct.unpack_from(">HHI", self.data, base + 4 + 8 * i)
            subtables[(platform, encoding)] = base + offset
        for key in ((3, 10), (0, 4), (3, 1), (0, 3)):
            if key not in subtables:
                continue
            offset = subtables[key]
            form = struct.unpack_from(">H", self.data, offset)[0]
            if form == 12:
                groups = struct.unpack_from(">I", self.data, offset + 12)[0]
                mapping = {}
                for g in range(groups):
                    start, end, glyph = struct.unpack_from(">III", self.data, offset + 16 + 12 * g)
                    for code in range(start, end + 1):
                        mapping[code] = glyph + code - start
                return mapping
            if form == 4:
                segments = struct.unpack_from(">H", self.data, offset + 6)[0] // 2
                ends = struct.unpack_from(f">{segments}H", self.data, offset + 14)
                starts = struct.unpack_from(f">{segments}H", self.data, offset + 16 + 2 * segments)
                deltas = struct.unpack_from(f">{segments}h", self.data, offset + 16 + 4 * segments)
                range_base = offset + 16 + 6 * segments
                ranges = struct.unpack_from(f">{segments}H", self.data, range_base)
                mapping = {}
                for s in range(segments):
                    for code in range(starts[s], ends[s] + 1):
                        if code == 0xFFFF:
                            continue
                        if ranges[s] == 0:
                            glyph = (code + deltas[s]) & 0xFFFF
                        else:
                            at = range_base + 2 * s + ranges[s] + 2 * (code - starts[s])
                            glyph = struct.unpack_from(">H", self.data, at)[0]
                            if glyph:
                                glyph = (glyph + deltas[s]) & 0xFFFF
                        if glyph:
                            mapping[code] = glyph
                return mapping
        raise ValueError("No Unicode cmap")

    def _read_metrics(self):
        metrics = struct.unpack_from(">H", self.data, self.tables["hhea"][0] + 34)[0]
        glyphs = struct.unpack_from(">H", self.data, self.tables["maxp"][0] + 4)[0]
        base = self.tables["hmtx"][0]
        advances = [struct.unpack_from(">H", self.data, base + 4 * i)[0] for i in range(metrics)]
        self.advances = advances + [advances[-1]] * (glyphs - metrics)

    def _glyf_outline(self, glyph):
        loca = self.tables["loca"][0]
        if self.loca_long:
            start, end = struct.unpack_from(">II", self.data, loca + 4 * glyph)
        else:
            start, end = (2 * v for v in struct.unpack_from(">HH", self.data, loca + 2 * glyph))
        if start == end:
            return []
        offset = self.tables["glyf"][0] + start
        contours = struct.unpack_from(">h", self.data, offset)[0]
        if contours < 0:
            return self._composite_outline(offset + 10)
        ends = struct.unpack_from(f">{contours}H", self.data, offset + 10)
        points = ends[-1] + 1 if contours else 0
        at = offset + 10 + 2 * contours
        at += 2 + struct.unpack_from(">H", self.data, at)[0]
        flags = []
        while len(flags) < points:
            flag = self.data[at]
            at += 1
            repeat = 1
            if flag & 8:
                repeat += self.data[at]
                at += 1
            flags.extend([flag] * repeat)
        coordinates = []
        for short, same in ((2, 16), (4, 32)):
            value, values = 0, []
            for flag in flags:
                if flag & short:
                    delta = self.data[at]
                    at += 1
                    value += delta if flag & same else -delta
                elif not flag & same:
                    value += struct.unpack_from(">h", self.data, at)[0]
                    at += 2
                values.append(value)
            coordinates.append(values)
        result, first = [], 0
        for end in ends:
            contour = [(coordinates[0][i], coordinates[1][i], bool(flags[i] & 1)) for i in range(first, end + 1)]
            first = end + 1
            result.append(quadratic_contour(contour))
        return result

    def _composite_outline(self, at):
        result = []
        while True:
            flags, glyph = struct.unpack_from(">HH", self.data, at)
            at += 4
            if flags & 1:
                dx, dy = struct.unpack_from(">hh", self.data, at)
                at += 4
            else:
                dx, dy = struct.unpack_from(">bb", self.data, at)
                at += 2
            a, b, c, d = 1.0, 0.0, 0.0, 1.0
            if flags & 8:
                a = d = struct.unpack_from(">h", self.data, at)[0] / 16384
                at += 2
            elif flags & 0x40:
                a, d = (v / 16384 for v in struct.unpack_from(">hh", self.data, at))
                at += 4
            elif flags & 0x80:
                a, b, c, d = (v / 16384 for v in struct.unpack_from(">hhhh", self.data, at))
                at += 8
            if not flags & 2:
                raise ValueError("Composite glyphs with point matching are not supported")
            for contour in self._glyf_outline(glyph):
                result.append([
                    tuple((a * x + c * y + dx, b * x + d * y + dy) for x, y in segment)
                    for segment in contour
                ])
            if not flags & 0x20:
                return result


def quadratic_contour(points):
    """Turn TrueType on/off-curve points into line and quadratic segments."""
    if not points:
        return []
    start = next((i for i, p in enumerate(points) if p[2]), None)
    if start is None:
        a, b = points[0], points[1 % len(points)]
        points = [((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, True)] + points
        start = 0
    points = points[start:] + points[:start]
    segments = []
    current = points[0][:2]
    control = None
    for x, y, on_curve in points[1:] + [points[0]]:
        if on_curve:
            segments.append((current, control, (x, y)) if control else (current, (x, y)))
            current, control = (x, y), None
        elif control:
            middle = ((control[0] + x) / 2, (control[1] + y) / 2)
            segments.append((current, control, middle))
            current, control = middle, (x, y)
        else:
            control = (x, y)
    return segments


class CompactFont:
    """The parts of a CFF table needed to draw glyphs of a name-keyed font."""

    def __init__(self, data, base):
        self.data = data
        self.base = base
        at = base + data[base + 2]
        _, at = self._index(at)  # names
        top_dicts, at = self._index(at)
        _, at = self._index(at)  # strings
        self.global_subrs, at = self._index(at)
        top = self._dict(*top_dicts[0])
        if (12, 30) in top:
            raise ValueError("CID-keyed CFF fonts are not supported")
        self.charstrings, _ = self._index(base + int(top[(17,)][0]))
        size, offset = (int(v) for v in top[(18,)])
        private = self._dict(base + offset, base + offset + size)
        self.local_subrs = []
        if (19,) in private:
            self.local_subrs, _ = self._index(base + offset + int(private[(19,)][0]))

    def _index(self, at):
        count = struct.unpack_from(">H", self.data, at)[0]
        if count == 0:
            return [], at + 2
        size = self.data[at + 2]
        offsets = [int.from_bytes(self.data[at + 3 + i * size:at + 3 + (i + 1) * size], "big")
                   for i in range(count + 1)]
        start = at + 3 + (count + 1) * size - 1
        return [(start + offsets[i], start + offsets[i + 1]) for i in range(count)], start + offsets[-1]

    def _dict(self, at, end):
        result, operands = {}, []
        while at < end:
            b0 = self.data[at]
            if b0 <= 21:
                if b0 == 12:
                    key = (12, self.data[at + 1])
                    at += 2
                else:
                    key = (b0,)
                    at += 1
                result[key] = operands
                operands = []
            elif b0 == 28:
                operands.append(struct.unpack_from(">h", self.data, at + 1)[0])
                at += 3
            elif b0 == 29:
                operands.append(struct.unpack_from(">i", self.data, at + 1)[0])
                at += 5
            elif b0 == 30:
                text, at = "", at + 1
                while True:
                    byte = self.data[at]
                    at += 1
                    nibbles = (byte >> 4, byte & 15)
                    done = False
                    for n in nibbles:
                        if n == 15:
                            done = True
                            break
                        text += "0123456789.EE?-"[n] + ("-" if n == 12 else "")
                    if done:
                        break
                operands.append(float(text.replace("E-", "e-").replace("E", "e")))
            elif 32 <= b0 <= 246:
                operands.append(b0 - 139)
                at += 1
            elif b0 <= 250:
                operands.append((b0 - 247) * 256 + self.data[at + 1] + 108)
                at += 2
            elif b0 <= 254:
                operands.append(-(b0 - 251) * 256 - self.data[at + 1] - 108)
                at += 2
            else:
                raise ValueError("Unexpected CFF DICT byte")
        return result

    @staticmethod
    def _bias(subrs):
        return 107 if len(subrs) < 1240 else 1131 if len(subrs) < 33900 else 32768

    def outline(self, glyph):
        state = {"x": 0.0, "y": 0.0, "stems": 0, "width": False, "contours": [], "open": None}
        self._run(*self.charstrings[glyph], [], state)
        return [c for c in state["contours"] if c]

    def _run(self, at, end, stack, s):
        data = self.data

        def move(dx, dy):
            s["x"] += dx
            s["y"] += dy
            s["open"] = []
            s["contours"].append(s["open"])
            s["start"] = (s["x"], s["y"])

        def line(dx, dy):
            p0 = (s["x"], s["y"])
            s["x"] += dx
            s["y"] += dy
            s["open"].append((p0, (s["x"], s["y"])))

        def curve(dx1, dy1, dx2, dy2, dx3, dy3):
            p0 = (s["x"], s["y"])
            p1 = (p0[0] + dx1, p0[1] + dy1)
            p2 = (p1[0] + dx2, p1[1] + dy2)
            p3 = (p2[0] + dx3, p2[1] + dy3)
            s["x"], s["y"] = p3
            s["open"].append((p0, p1, p2, p3))

        def take_width(expected_even=None, count=None):
            if s["width"]:
                return
            s["width"] = True
            if expected_even is not None and len(stack) % 2:
                del stack[0]
            elif count is not None and len(stack) > count:
                del stack[0]

        while at < end:
            b0 = data[at]
            at += 1
            if b0 >= 32 or b0 == 28:
                if b0 == 28:
                    stack.append(struct.unpack_from(">h", data, at)[0])
                    at += 2
                elif b0 <= 246:
                    stack.append(b0 - 139)
                elif b0 <= 250:
                    stack.append((b0 - 247) * 256 + data[at] + 108)
                    at += 1
                elif b0 <= 254:
                    stack.append(-(b0 - 251) * 256 - data[at] - 108)
                    at += 1
                else:
                    stack.append(struct.unpack_from(">i", data, at)[0] / 65536)
                    at += 4
                continue
            if b0 in (1, 3, 18, 23):  # stem hints
                take_width(expected_even=True)
                s["stems"] += len(stack) // 2
                stack.clear()
            elif b0 in (19, 20):  # hintmask, cntrmask
                take_width(expected_even=True)
                s["stems"] += len(stack) // 2
                stack.clear()
                at += (s["stems"] + 7) // 8
            elif b0 == 21:
                take_width(count=2)
                move(stack[0], stack[1])
                stack.clear()
            elif b0 == 22:
                take_width(count=1)
                move(stack[0], 0)
                stack.clear()
            elif b0 == 4:
                take_width(count=1)
                move(0, stack[0])
                stack.clear()
            elif b0 == 5:
                for i in range(0, len(stack), 2):
                    line(stack[i], stack[i + 1])
                stack.clear()
            elif b0 in (6, 7):
                horizontal = b0 == 6
                for value in stack:
                    line(value, 0) if horizontal else line(0, value)
                    horizontal = not horizontal
                stack.clear()
            elif b0 == 8:
                for i in range(0, len(stack), 6):
                    curve(*stack[i:i + 6])
                stack.clear()
            elif b0 == 24:
                for i in range(0, len(stack) - 2, 6):
                    curve(*stack[i:i + 6])
                line(stack[-2], stack[-1])
                stack.clear()
            elif b0 == 25:
                for i in range(0, len(stack) - 6, 2):
                    line(stack[i], stack[i + 1])
                curve(*stack[-6:])
                stack.clear()
            elif b0 == 26:
                args = stack[:]
                dx1 = args.pop(0) if len(args) % 2 else 0
                for i in range(0, len(args), 4):
                    curve(dx1, args[i], args[i + 1], args[i + 2], 0, args[i + 3])
                    dx1 = 0
                stack.clear()
            elif b0 == 27:
                args = stack[:]
                dy1 = args.pop(0) if len(args) % 2 else 0
                for i in range(0, len(args), 4):
                    curve(args[i], dy1, args[i + 1], args[i + 2], args[i + 3], 0)
                    dy1 = 0
                stack.clear()
            elif b0 in (30, 31):
                horizontal = b0 == 31
                args = stack[:]
                while len(args) >= 4:
                    last = args[4] if len(args) == 5 else 0
                    a, b, c, d = args[:4]
                    args = args[4:] if len(args) != 5 else []
                    if horizontal:
                        curve(a, 0, b, c, last, d)
                    else:
                        curve(0, a, b, c, d, last)
                    horizontal = not horizontal
                stack.clear()
            elif b0 in (10, 29):
                subrs = self.local_subrs if b0 == 10 else self.global_subrs
                index = int(stack.pop()) + self._bias(subrs)
                if self._run(*subrs[index], stack, s):
                    return True
            elif b0 == 11:
                return False
            elif b0 == 14:
                take_width(count=0)
                return True
            elif b0 == 12:
                op = data[at]
                at += 1
                a = stack
                if op == 35:
                    curve(*a[0:6])
                    curve(*a[6:12])
                elif op == 34:
                    curve(a[0], 0, a[1], a[2], a[3], 0)
                    curve(a[4], 0, a[5], -a[2], a[6], 0)
                elif op == 36:
                    curve(a[0], a[1], a[2], a[3], a[4], 0)
                    curve(a[5], 0, a[6], a[7], a[8], -(a[1] + a[3] + a[7]))
                elif op == 37:
                    dx = a[0] + a[2] + a[4] + a[6] + a[8]
                    dy = a[1] + a[3] + a[5] + a[7] + a[9]
                    curve(*a[0:6])
                    if abs(dx) > abs(dy):
                        curve(a[6], a[7], a[8], a[9], a[10], -dy)
                    else:
                        curve(a[6], a[7], a[8], a[9], -dx, a[10])
                else:
                    raise ValueError(f"Unsupported CFF operator 12 {op}")
                stack.clear()
            else:
                raise ValueError(f"Unsupported CFF operator {b0}")
        return False


# ------------------------------------------------------------------------------ rasterizer

def flatten(contours, transform):
    """Return line segments in pixel coordinates for contours of line and curve segments."""
    scale, origin_x, origin_y = transform
    lines = []
    for contour in contours:
        if not contour:
            continue
        if contour[0][0] != contour[-1][-1]:
            contour = contour + [(contour[-1][-1], contour[0][0])]
        for segment in contour:
            points = [(origin_x + x * scale, origin_y - y * scale) for x, y in segment]
            if len(points) == 2:
                lines.append((*points[0], *points[1]))
                continue
            if len(points) == 3:
                (x0, y0), (x1, y1), (x2, y2) = points
                deviation = math.hypot(x0 - 2 * x1 + x2, y0 - 2 * y1 + y2)
                steps = max(1, math.ceil(math.sqrt(deviation / (4 * TOLERANCE))))

                def at(t):
                    u = 1 - t
                    return (u * u * x0 + 2 * u * t * x1 + t * t * x2,
                            u * u * y0 + 2 * u * t * y1 + t * t * y2)
            else:
                (x0, y0), (x1, y1), (x2, y2), (x3, y3) = points
                deviation = max(math.hypot(x0 - 2 * x1 + x2, y0 - 2 * y1 + y2),
                                math.hypot(x1 - 2 * x2 + x3, y1 - 2 * y2 + y3))
                steps = max(1, math.ceil(math.sqrt(3 * deviation / (4 * TOLERANCE))))

                def at(t):
                    u = 1 - t
                    return (u ** 3 * x0 + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t ** 3 * x3,
                            u ** 3 * y0 + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t ** 3 * y3)
            previous = points[0]
            for i in range(1, steps + 1):
                current = at(i / steps)
                lines.append((*previous, *current))
                previous = current
    return lines


def rasterize(lines, width, height):
    """Exact area coverage of the nonzero-filled outline, as float32 rows of 0..1."""
    stride = width + 2
    accumulation = [0.0] * (stride * height + 2)
    for x0, y0, x1, y1 in lines:
        if abs(y0 - y1) < 1e-9:
            continue
        direction = 1.0
        if y0 > y1:
            direction = -1.0
            x0, y0, x1, y1 = x1, y1, x0, y0
        slope = (x1 - x0) / (y1 - y0)
        x = x0
        if y0 < 0:
            x -= y0 * slope
        for row in range(max(0, int(y0)), min(height, math.ceil(y1))):
            dy = min(row + 1.0, y1) - max(float(row), y0)
            next_x = x + slope * dy
            d = dy * direction
            left, right = (x, next_x) if x < next_x else (next_x, x)
            left = min(max(left, 0.0), width - 0.001)
            right = min(max(right, 0.0), width - 0.001)
            left_floor = math.floor(left)
            line_start = row * stride + left_floor
            right_ceil = math.ceil(right)
            if right_ceil <= left_floor + 1:
                middle = 0.5 * (left + right) - left_floor
                accumulation[line_start] += d - d * middle
                accumulation[line_start + 1] += d * middle
            else:
                inverse = 1.0 / (right - left)
                left_fraction = left - left_floor
                a0 = 0.5 * inverse * (1 - left_fraction) ** 2
                right_fraction = right - right_ceil + 1
                am = 0.5 * inverse * right_fraction * right_fraction
                accumulation[line_start] += d * a0
                cells = right_ceil - left_floor
                if cells == 2:
                    accumulation[line_start + 1] += d * (1 - a0 - am)
                else:
                    a1 = inverse * (1.5 - left_fraction)
                    accumulation[line_start + 1] += d * (a1 - a0)
                    for cell in range(2, cells - 1):
                        accumulation[line_start + cell] += d * inverse
                    a2 = a1 + (cells - 3) * inverse
                    accumulation[line_start + cells - 1] += d * (1 - a2 - am)
                accumulation[line_start + cells] += d * am
            x = next_x
    area = np.cumsum(np.array(accumulation[:stride * height], dtype=np.float64).reshape(height, stride), axis=1)
    return np.minimum(np.abs(area[:, :width]), 1.0).astype(np.float32)


# ----------------------------------------------------------------------------- BMFont files

def read_bmfont(path):
    text = Path(path).read_text(encoding="utf-8")

    def attributes(tag):
        return dict(re.findall(r'(\w+)="([^"]*)"', tag))

    info = attributes(re.search(r"<info [^>]*>", text).group(0))
    common = attributes(re.search(r"<common [^>]*>", text).group(0))
    pages = [attributes(t)["file"] for t in re.findall(r"<page [^>]*>", text)]
    chars = [{k: int(v) for k, v in attributes(t).items()} for t in re.findall(r"<char [^>]*>", text)]
    return info, common, pages, chars


def read_png_rgba(path):
    data = Path(path).read_bytes()
    at, chunks, header = 8, [], None
    while at < len(data):
        length, kind = struct.unpack_from(">I4s", data, at)
        body = data[at + 8:at + 8 + length]
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            chunks.append(body)
        at += 12 + length
    width, height, depth, color, _, _, interlace = header
    if depth != 8 or color != 6 or interlace:
        raise ValueError(f"{path}: expected an 8-bit RGBA PNG without interlacing")
    raw = zlib.decompress(b"".join(chunks))
    stride = width * 4
    image = np.zeros((height, stride), dtype=np.uint8)
    previous = np.zeros(stride, dtype=np.int32)
    for y in range(height):
        kind = raw[y * (stride + 1)]
        row = np.frombuffer(raw, dtype=np.uint8, count=stride, offset=y * (stride + 1) + 1).astype(np.int32)
        if kind == 1:
            row = row.reshape(-1, 4).cumsum(axis=0).reshape(-1) & 255
        elif kind == 2:
            row = (row + previous) & 255
        elif kind in (3, 4):
            out = row.copy()
            for x in range(stride):
                left = out[x - 4] if x >= 4 else 0
                up = previous[x]
                if kind == 3:
                    out[x] = (out[x] + (left + up) // 2) & 255
                else:
                    corner = previous[x - 4] if x >= 4 else 0
                    p = left + up - corner
                    pa, pb, pc = abs(p - left), abs(p - up), abs(p - corner)
                    predictor = left if pa <= pb and pa <= pc else up if pb <= pc else corner
                    out[x] = (out[x] + predictor) & 255
            row = out
        image[y] = row
        previous = row
    return image.reshape(height, width, 4)


def write_png_rgba(path, image):
    height, width, _ = image.shape
    rows = b"".join(b"\x00" + image[y].tobytes() for y in range(height))

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    Path(path).write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows, 9))
        + chunk(b"IEND", b"")
    )


# ---------------------------------------------------------------------------------- overlay

MARGIN = 2  # pixels around each glyph box so the rasterizer never clamps the outline
MAX_ERROR = 0.12  # RMS coverage error at 1x above which the original glyph is kept
# Celebration's GraphikBold28px and GraphikExtraLight66px are grid-fitted by their original renderer:
# same outlines and ink, but heavy stems, accents and hairlines land on other pixels (RMS up to 0.29
# and 0.36, worst for dots, dashes and i stems). Checked glyph by glyph.
MAX_ERROR_BY_FACE = {"Graphik Bold": 0.3, "Graphik Extralight": 0.4}


def upscale(block, factor):
    """Bilinear upscale with pixel centers aligned, for glyphs the outline fonts lack."""
    height, width = block.shape
    ys = np.clip((np.arange(height * factor) + 0.5) / factor - 0.5, 0, height - 1)
    xs = np.clip((np.arange(width * factor) + 0.5) / factor - 0.5, 0, width - 1)
    y0, x0 = np.floor(ys).astype(int), np.floor(xs).astype(int)
    y1, x1 = np.minimum(y0 + 1, height - 1), np.minimum(x0 + 1, width - 1)
    fy, fx = (ys - y0)[:, None], (xs - x0)[None, :]
    top = block[y0][:, x0] * (1 - fx) + block[y0][:, x1] * fx
    bottom = block[y1][:, x0] * (1 - fx) + block[y1][:, x1] * fx
    return top * (1 - fy) + bottom * fy


def render_glyph(font, glyph, em, origin_x, origin_y, width, height):
    canvas = rasterize(
        flatten(font.outline(glyph), (em / font.units_per_em, origin_x + MARGIN, origin_y + MARGIN)),
        width + 2 * MARGIN,
        height + 2 * MARGIN,
    )
    return canvas[MARGIN:MARGIN + height, MARGIN:MARGIN + width]


def build_atlas(fnt, font):
    """Return the RGBA atlas at SCALE times the original size and the glyphs kept from it.

    Glyphs are kept, scaled up, when the outline font lacks them or draws them noticeably
    differently at the original size."""
    info, common, _, chars = read_bmfont(fnt)
    # The game loads <name>.png. The page entry of GraphikMedium22px_SD.fnt names another file.
    original = read_png_rgba(fnt.with_suffix(".png"))
    coverage = original[..., 3].astype(np.float32) / 255
    # Keep the gaps transparent. Upscaling the whole page pulls neighboring glyphs
    # into the gaps, where the game's texture filter can sample them.
    atlas_height, atlas_width = coverage.shape
    result = np.zeros((atlas_height * SCALE, atlas_width * SCALE), dtype=np.float32)
    size, base = int(info["size"]), int(common["base"])
    limit = MAX_ERROR_BY_FACE.get(info["face"], MAX_ERROR)
    missing, differing = [], []
    for char in chars:
        code, x, y = char["id"], char["x"], char["y"]
        width, height = char["width"], char["height"]
        if width <= 0 or height <= 0:
            continue
        reference = coverage[y:y + height, x:x + width]
        rendered = None
        if code > 32 and width > 1 and height > 1:
            glyph = font.cmap.get(code)
            if glyph is None:
                missing.append(code)
            else:
                # BMFont offsets are relative to the top of the line, with the baseline at base.
                origin_x, origin_y = -char["xoffset"], base - char["yoffset"]
                check = render_glyph(font, glyph, size, origin_x, origin_y, width, height)
                if float(np.sqrt(np.mean((check - reference) ** 2))) > limit:
                    differing.append(code)
                else:
                    rendered = render_glyph(
                        font, glyph, size * SCALE, origin_x * SCALE, origin_y * SCALE,
                        width * SCALE, height * SCALE,
                    )
        if rendered is None:
            rendered = upscale(reference, SCALE)
        result[y * SCALE:(y + height) * SCALE, x * SCALE:(x + width) * SCALE] = rendered
    atlas = np.full((*result.shape, 4), 255, dtype=np.uint8)
    atlas[..., 3] = np.round(np.clip(result, 0, 1) * 255).astype(np.uint8)
    return atlas, missing, differing


def build_font_overlay(game_fonts, outline_fonts, overlay_fonts):
    """Write twice-resolution atlases for every game font whose outline font is present."""
    overlay_fonts.mkdir(parents=True, exist_ok=True)
    report = []
    for fnt in sorted(Path(game_fonts).glob("*.fnt")):
        info = read_bmfont(fnt)[0]
        source = Path(outline_fonts) / FONT_FILES.get((info["face"], info["italic"] == "1"), "")
        if not source.is_file():
            report.append(f"{fnt.stem}: {source.name or info['face']} missing, original kept")
            continue
        atlas, missing, differing = build_atlas(fnt, OutlineFont(source))
        write_png_rgba(overlay_fonts / f"{fnt.stem}.png", atlas)
        report.append(
            f"{fnt.stem}: {atlas.shape[1]}x{atlas.shape[0]}, scaled originals for "
            f"{len(missing)} glyphs missing in {source.name} and "
            f"{len(differing)} that differ ({' '.join(f'U+{c:04X}' for c in differing)})"
        )
    return report
