"""Pictures and mesh files of a pre-design without a GPU or a viewer: numpy z-buffer plus Pillow.

The sheet uses third-angle projection (top above front, right beside front) at one common scale, with
the overall size written under each view, so it reads like a first drawing.
"""
from __future__ import annotations

import io
import json
import math
import struct
from pathlib import Path

import numpy as np

# view -> (right on the picture, up on the picture, axis labels); the viewer looks against right x up
_ISO = (np.array([1.0, 1.0, 0.0]) / math.sqrt(2), np.array([-1.0, 1.0, 2.0]) / math.sqrt(6))
VIEWS = {"top": (np.array([1.0, 0, 0]), np.array([0, 1.0, 0]), "X right, Y up"),
         "front": (np.array([1.0, 0, 0]), np.array([0, 0, 1.0]), "X right, Z up"),
         "right": (np.array([0, 1.0, 0]), np.array([0, 0, 1.0]), "Y right, Z up"),
         "iso": (*_ISO, "")}
BODY = np.array([168, 184, 200], float)
INK, SOFT = (38, 48, 60), (110, 120, 132)
FACTOR = 2                                # supersampling


def _project(points, view):
    right, up, _ = VIEWS[view]
    return np.stack([points @ right, points @ up, points @ np.cross(right, up)], axis=1)


def _spread(count):
    """For counts [2, 3]: owners [0, 0, 1, 1, 1] and positions [0, 1, 0, 1, 2]."""
    owner = np.repeat(np.arange(len(count)), count)
    return owner, np.arange(len(owner)) - np.repeat(np.cumsum(count) - count, count)


def _raster(xy, tri, shade, width, height):
    """Depth and shade buffers (nearest surface wins). xy holds pixel x, pixel y (down) and depth.

    Triangles are filled row by row, so the work follows the covered area and not the bounding boxes.
    """
    depth, colour = np.full(width * height, -np.inf), np.zeros(width * height)
    corner = xy[tri]
    ab, ac = corner[:, 1] - corner[:, 0], corner[:, 2] - corner[:, 0]
    area = ab[:, 0] * ac[:, 1] - ab[:, 1] * ac[:, 0]
    keep = area < -1e-9                                        # facing the viewer: y points down on the picture
    corner, ab, ac, area, shade = corner[keep][:, ::-1], ab[keep], ac[keep], area[keep], shade[keep]
    if len(corner):
        # Half planes A x + B y + C >= 0 of the three sides, and the depth plane.
        step = np.roll(corner, -1, axis=1) - corner
        A, B = -step[:, :, 1], step[:, :, 0]
        C = -(A * corner[:, :, 0] + B * corner[:, :, 1])
        dx = (ab[:, 2] * ac[:, 1] - ab[:, 1] * ac[:, 2]) / area
        dy = (ab[:, 0] * ac[:, 2] - ab[:, 2] * ac[:, 0]) / area
        base = corner[:, 0, 2] - dx * corner[:, 0, 0] - dy * corner[:, 0, 1]
        first = np.clip(np.ceil(corner[:, :, 1].min(axis=1) - 0.5), 0, height).astype(int)
        last = np.clip(np.floor(corner[:, :, 1].max(axis=1) - 0.5), -1, height - 1).astype(int)
        t, offset = _spread(np.maximum(last - first + 1, 0))
        row = first[t] + offset
        rest = B[t] * (row[:, None] + 0.5) + C[t]
        with np.errstate(divide="ignore", invalid="ignore"):
            cross = -rest / A[t]
        low = np.where(A[t] > 0, cross, -np.inf).max(axis=1)
        high = np.where(A[t] < 0, cross, np.inf).min(axis=1)
        outside = ((A[t] == 0) & (rest < 0)).any(axis=1)
        x0 = np.clip(np.ceil(np.clip(low, -1, width + 1) - 0.5 - 1e-9), 0, width).astype(int)
        x1 = np.clip(np.floor(np.clip(high, -1, width + 1) - 0.5 + 1e-9), -1, width - 1).astype(int)
        span = np.where(outside, 0, np.maximum(x1 - x0 + 1, 0))
        part = np.cumsum(span) // 2_000_000                    # keeps memory flat for large pictures
        for g in range(int(part[-1]) + 1 if len(part) else 0):
            pick = np.nonzero(part == g)[0]
            s, offset = _spread(span[pick])
            s = pick[s]
            x, k = x0[s] + offset, t[s]
            flat = row[s] * width + x
            d = base[k] + dx[k] * (x + 0.5) + dy[k] * (row[s] + 0.5)
            np.maximum.at(depth, flat, d)
            top = d >= depth[flat] - 1e-9
            colour[flat[top]] = shade[k[top]]
    return depth.reshape(height, width), colour.reshape(height, width)


def _shading(points, tri, view):
    a, b, c = (points[tri[:, i]] for i in range(3))
    normal = np.cross(b - a, c - a)
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-12)
    right, up, _ = VIEWS[view]
    light = 0.35 * right + 0.55 * up + np.cross(right, up)     # over the viewer's right shoulder
    light = np.array([-0.35, 0.55, 1.0]) @ np.stack([right, up, np.cross(right, up)]) if view != "iso" else light
    return 0.52 + 0.5 * np.clip(normal @ (light / np.linalg.norm(light)), 0, 1)


def picture(mesh, view, width, height, scale=None, margin=0.08):
    """RGB array of one view. scale is pixels per mm; None fits the view."""
    points, tri, lines = np.asarray(mesh[0], float), np.asarray(mesh[1], int), mesh[2]
    W, H = width * FACTOR, height * FACTOR
    flat = _project(points, view)
    low, high = flat.min(axis=0), flat.max(axis=0)
    size = np.maximum(high - low, 1e-6)
    k = scale * FACTOR if scale else min(W * (1 - 2 * margin) / size[0], H * (1 - 2 * margin) / size[1])
    middle = (low + high) / 2

    def pixels(p):
        return np.stack([W / 2 + (p[:, 0] - middle[0]) * k, H / 2 - (p[:, 1] - middle[1]) * k, p[:, 2] * k], axis=1)

    depth, shade = _raster(pixels(flat), tri, _shading(points, tri, view), W, H)
    body = np.isfinite(depth)
    image = np.full((H, W, 3), 255.0)
    image[body] = np.clip(BODY * shade[body][:, None], 0, 255)
    filled = np.where(body, depth, -1e9)
    ink = np.zeros((H, W), bool)
    for axis in (0, 1):                                        # outlines: a jump in depth between neighbours
        jump = np.abs(np.diff(filled, axis=axis)) > 8.0
        near = np.zeros((H, W), bool)
        near[tuple(slice(None, -1) if i == axis else slice(None) for i in (0, 1))] |= jump
        near[tuple(slice(1, None) if i == axis else slice(None) for i in (0, 1))] |= jump
        ink |= near & body
    for line in lines:                                         # model edges that nothing hides
        p = pixels(_project(np.asarray(line, float), view))
        seg = np.diff(p, axis=0)
        steps = np.maximum(np.ceil(np.abs(seg[:, :2]).max(axis=1) / 0.7).astype(int), 1)
        t = np.concatenate([np.arange(n) / n for n in steps])
        i = np.repeat(np.arange(len(seg)), steps)
        q = p[i] + seg[i] * t[:, None]
        x, y = np.clip(q[:, 0].astype(int), 0, W - 2), np.clip(q[:, 1].astype(int), 0, H - 2)
        front = np.maximum(np.maximum(filled[y, x], filled[y + 1, x]), np.maximum(filled[y, x + 1], filled[y + 1, x + 1]))
        seen = q[:, 2] + 3.0 >= np.where(front < -1e8, -np.inf, front)
        ink[y[seen], x[seen]] = True
        ink[y[seen] + 1, x[seen]] = True
    image[ink] = INK
    small = image.reshape(height, FACTOR, width, FACTOR, 3).mean(axis=(1, 3))
    return small.astype(np.uint8), size[:2]


def _font(size):
    from PIL import ImageFont
    try:
        return ImageFont.load_default(size)
    except TypeError:                                          # Pillow before 10.1 has one size only
        return ImageFont.load_default()


def sheet(mesh, title="", note="", tile=(440, 320)):
    """PNG of the four views: top | iso over front | right, the three flat views at one scale."""
    from PIL import Image, ImageDraw
    points = np.asarray(mesh[0], float)
    size = points.max(axis=0) - points.min(axis=0)
    w, h, bar = tile[0], tile[1], 24
    room = 0.80
    scale = min(w * room / max(size[0], size[1], 1e-6), h * room / max(size[1], size[2], 1e-6))
    out = Image.new("RGB", (2 * w, 2 * h + 2 * bar + 26), "white")
    draw = ImageDraw.Draw(out)
    draw.text((10, 5), title, fill=INK, font=_font(15))
    if note:
        draw.text((2 * w - 10 - draw.textlength(note, font=_font(13)), 7), note, fill=SOFT, font=_font(13))
    for view, (col, row) in {"top": (0, 0), "iso": (1, 0), "front": (0, 1), "right": (1, 1)}.items():
        image, extent = picture(mesh, view, w, h, None if view == "iso" else scale)
        x, y = col * w, 26 + row * (h + bar)
        out.paste(Image.fromarray(image), (x, y))
        text = view.upper() if view == "iso" else f"{view.upper()}   {extent[0]:.5g} x {extent[1]:.5g} mm   ({VIEWS[view][2]})"
        draw.text((x + 10, y + h + 3), text, fill=SOFT, font=_font(13))
    draw.line([(w, 26), (w, 26 + 2 * (h + bar))], fill=(222, 226, 230))
    draw.line([(0, 26 + h + bar), (2 * w, 26 + h + bar)], fill=(222, 226, 230))
    return _png(out)


def _png(image):
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def single(mesh, view, width=960, height=720):
    from PIL import Image
    return _png(Image.fromarray(picture(mesh, view, width, height)[0]))


# ----------------------------------------------------------------------------------------
# mesh measurements and files
# ----------------------------------------------------------------------------------------
def thinnest_wall(mesh, samples=500):
    """(thickness mm, point) of the thinnest wall between two facing parallel surfaces; None if there is none.

    Rays start on the skin and run into the material; only a hit on an opposite surface counts, so sharp
    corners are not reported as thin walls.
    """
    points, tri = np.asarray(mesh[0], float), np.asarray(mesh[1], int)
    a, e1, e2 = points[tri[:, 0]], points[tri[:, 1]] - points[tri[:, 0]], points[tri[:, 2]] - points[tri[:, 0]]
    normal = np.cross(e1, e2)
    area = np.linalg.norm(normal, axis=1) / 2
    good = area > 1e-9
    a, e1, e2, normal, area = a[good], e1[good], e2[good], normal[good] / (2 * area[good][:, None]), area[good]
    order = np.argsort(-area, kind="stable")
    pick = np.unique(np.concatenate([order[:samples // 2], order[:: max(1, len(order) // (samples // 2) or 1)]]))
    origin, inward = a[pick] + (e1[pick] + e2[pick]) / 3, -normal[pick]
    best = (math.inf, None)
    for i in range(0, len(pick), 64):
        o, d = origin[i:i + 64, None, :], inward[i:i + 64, None, :]
        p = np.cross(d, e2[None])
        det = np.einsum("ijk,jk->ij", p, e1)
        with np.errstate(divide="ignore", invalid="ignore"):
            inv = 1.0 / det
            s = o - a[None]
            u = np.einsum("ijk,ijk->ij", s, p) * inv
            q = np.cross(s, e1[None])
            v = np.einsum("ijk,ijk->ij", np.broadcast_to(d, q.shape), q) * inv
            t = np.einsum("ijk,jk->ij", q, e2) * inv
            facing = np.einsum("ijk,jk->ij", d, normal) > 0.95
            hit = (np.abs(det) > 1e-12) & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-6)
        first = np.where(hit, t, np.inf)
        nearest = first.argmin(axis=1)
        rows = np.arange(len(nearest))
        value = np.where(facing[rows, nearest], first[rows, nearest], np.inf)
        j = int(value.argmin())
        if value[j] < best[0]:
            best = (float(value[j]), [round(float(c), 3) for c in origin[i + j]])
    return best if math.isfinite(best[0]) else (None, None)


def write_stl(mesh, path, name="predesign"):
    points, tri = np.asarray(mesh[0], "<f4"), np.asarray(mesh[1], int)
    a, b, c = (points[tri[:, i]] for i in range(3))
    normal = np.cross(b - a, c - a)
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-12)
    record = np.zeros(len(tri), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    record["n"], record["v"] = normal, np.stack([a, b, c], axis=1)
    Path(path).write_bytes(name.encode("ascii", "replace")[:80].ljust(80) + struct.pack("<I", len(tri)) + record.tobytes())


def write_glb(mesh, path, name="predesign"):
    """Binary glTF with the solid and its edges; metres and Y up, as viewers expect."""
    points, tri = np.asarray(mesh[0], "<f4"), np.asarray(mesh[1], "<u4")
    pairs, edge_points = [], []
    for line in mesh[2]:
        base = len(edge_points)
        edge_points += [list(p) for p in line]
        pairs += [i for j in range(len(line) - 1) for i in (base + j, base + j + 1)]
    blobs = [(points, "VEC3", 5126, 34962), (tri.reshape(-1), "SCALAR", 5125, 34963)]
    if pairs:
        blobs += [(np.asarray(edge_points, "<f4"), "VEC3", 5126, 34962), (np.asarray(pairs, "<u4"), "SCALAR", 5125, 34963)]
    data, views, accessors = b"", [], []
    for array, kind, component, target in blobs:
        raw = array.tobytes()
        views.append({"buffer": 0, "byteOffset": len(data), "byteLength": len(raw), "target": target})
        entry = {"bufferView": len(views) - 1, "componentType": component, "count": len(array), "type": kind}
        if kind == "VEC3":
            entry["min"], entry["max"] = [float(v) for v in array.min(axis=0)], [float(v) for v in array.max(axis=0)]
        accessors.append(entry)
        data += raw
    primitives = [{"attributes": {"POSITION": 0}, "indices": 1, "material": 0}]
    if pairs:
        primitives.append({"attributes": {"POSITION": 2}, "indices": 3, "material": 1, "mode": 1})
    material = lambda rgb, rough: {"pbrMetallicRoughness": {"baseColorFactor": [*rgb, 1.0], "metallicFactor": 0.1, "roughnessFactor": rough}}
    head = {"asset": {"version": "2.0", "generator": "solidworks-mcp predesign"}, "scene": 0, "scenes": [{"nodes": [0]}],
            "nodes": [{"mesh": 0, "name": name, "rotation": [-math.sqrt(0.5), 0, 0, math.sqrt(0.5)], "scale": [0.001] * 3}],
            "meshes": [{"name": name, "primitives": primitives}], "buffers": [{"byteLength": len(data)}], "bufferViews": views,
            "accessors": accessors, "materials": [material((0.62, 0.68, 0.74), 0.55), material((0.12, 0.15, 0.19), 1.0)]}
    text = json.dumps(head, ensure_ascii=False).encode("utf-8")
    text += b" " * (-len(text) % 4)
    data += b"\0" * (-len(data) % 4)
    Path(path).write_bytes(struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(data))
                           + struct.pack("<I4s", len(text), b"JSON") + text + struct.pack("<I4s", len(data), b"BIN\0") + data)
