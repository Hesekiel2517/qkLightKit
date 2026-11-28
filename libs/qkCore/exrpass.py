# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Leonard Billeke -- qkLight Kit
"""Read Octane EXR with info passes (0.36) -- pure numpy + zlib, no lx.

With ``octane.save`` Octane writes the current viewport state as EXR
(LIVE 2026-10-29). With the info passes Position and Normal (shading) this
gives world position and smoothed normal per pixel -- fast even for
large CAD models that the kit cannot read itself.

Values:
  * from the running viewport (``isLinear`` true): raw -- position in
    world coordinates, normals as unit vectors, background 0.
  * from ``octane.renderAndSave`` (``isLinear`` false): normalized to 0..1 --
    P = bbox.origin + value * bbox.size, n = 2 * value - 1, background 0.5.
Row 0 = top, column 0 = left.
"""

import json
import struct
import zlib

import numpy as np

MAGIC = b"\x76\x2f\x31\x01"
_PIXEL_TYPES = {0: ("<u4", 4), 1: ("<f2", 2), 2: ("<f4", 4)}
_LINES_PER_BLOCK = {0: 1, 1: 1, 2: 1, 3: 16}      # NO, RLE(not supported), ZIPS, ZIP

POSITION = "Position"
NORMAL_SHADING = "Normal (shading)"
NORMAL_GEOMETRIC = "Normal (geometric)"


class ExrError(Exception):
    pass


def _cstr(buf, p):
    e = buf.index(b"\0", p)
    return buf[p:e].decode("latin1"), e + 1


def read_header(data):
    """Header of a single-part EXR (bytes). Returns a dict with channels
    [(name, pixel_type)], data_window, compression, octane (dict|None),
    offsets_at (position of the line offset table)."""
    if data[:4] != MAGIC:
        raise ExrError("not an EXR file")
    ver = struct.unpack("<I", data[4:8])[0]
    if ver & 0x1000:
        raise ExrError("multi-part EXR not supported")
    if ver & 0x200:
        raise ExrError("tiled EXR not supported")
    p = 8
    attrs = {}
    while data[p] != 0:
        name, p = _cstr(data, p)
        typ, p = _cstr(data, p)
        size = struct.unpack("<i", data[p:p + 4])[0]
        p += 4
        attrs[name] = (typ, data[p:p + size])
        p += size
    p += 1
    if "channels" not in attrs or "dataWindow" not in attrs:
        raise ExrError("incomplete header")
    v = attrs["channels"][1]
    q, chans = 0, []
    while v[q] != 0:
        n, q = _cstr(v, q)
        pt = struct.unpack("<i", v[q:q + 4])[0]
        q += 16
        chans.append((n, pt))
    x0, y0, x1, y1 = struct.unpack("<4i", attrs["dataWindow"][1])
    comp = attrs["compression"][1][0] if "compression" in attrs else 0
    octa = None
    if "octane" in attrs:
        try:
            octa = json.loads(attrs["octane"][1].decode("utf-8"))
        except Exception:
            octa = None
    return {"channels": chans, "data_window": (x0, y0, x1, y1), "compression": comp,
            "octane": octa, "offsets_at": p}


def read_header_file(path, limit=4 << 20):
    with open(path, "rb") as f:
        head = f.read(limit)
    return read_header(head)


def _unzip(raw):
    d = np.frombuffer(zlib.decompress(raw), dtype=np.uint8).astype(np.int64)
    if not len(d):
        return b""
    # undo the predictor: t[0] = d[0], t[i] = t[i-1] + d[i] - 128 (mod 256)
    d[1:] -= 128
    d = np.mod(np.cumsum(d), 256).astype(np.uint8)
    # then interleave the two halves
    h = (len(d) + 1) // 2
    out = np.empty_like(d)
    out[0::2] = d[:h]
    out[1::2] = d[h:]
    return out.tobytes()


def read_exr(data, want=None):
    """Channels of an EXR (bytes) as float32 arrays (H, W).
    want: set of channel names (None = all). Returns (channels, header)."""
    hdr = read_header(data)
    chans = hdr["channels"]
    comp = hdr["compression"]
    if comp not in _LINES_PER_BLOCK or comp == 1:
        raise ExrError("compression %d not supported (ZIP, ZIPS or none)" % comp)
    x0, y0, x1, y1 = hdr["data_window"]
    W, H = x1 - x0 + 1, y1 - y0 + 1
    lpb = _LINES_PER_BLOCK[comp]
    nblk = (H + lpb - 1) // lpb
    p = hdr["offsets_at"]
    offs = struct.unpack("<%dQ" % nblk, data[p:p + 8 * nblk])
    sizes = [_PIXEL_TYPES[t][1] for _n, t in chans]
    line_bytes = W * sum(sizes)
    keep = [want is None or n in want for n, _t in chans]
    out = {n: np.zeros((H, W), dtype=np.float32) for (n, _t), k in zip(chans, keep) if k}
    # column position of each channel within a line
    starts, s = [], 0
    for b in sizes:
        starts.append(s)
        s += W * b
    for o in offs:
        y, sz = struct.unpack("<ii", data[o:o + 8])
        raw = data[o + 8:o + 8 + sz]
        nl = min(lpb, y1 - y + 1)
        if sz < nl * line_bytes:
            raw = _unzip(raw)
        if len(raw) < nl * line_bytes:
            raise ExrError("block at line %d too short" % y)
        blk = np.frombuffer(raw, dtype=np.uint8, count=nl * line_bytes).reshape(nl, line_bytes)
        r0 = y - y0
        for (n, t), st, b, k in zip(chans, starts, sizes, keep):
            if not k:
                continue
            seg = np.ascontiguousarray(blk[:, st:st + W * b])
            out[n][r0:r0 + nl] = seg.view(_PIXEL_TYPES[t][0]).reshape(nl, W).astype(np.float32)
    return out, hdr


def read_exr_file(path, want=None):
    with open(path, "rb") as f:
        data = f.read()
    return read_exr(data, want)


def pass_names(hdr):
    """Names of the render passes per Octane metadata ([] if none)."""
    o = hdr.get("octane") or {}
    return [r.get("name") for r in o.get("renderPasses", []) or []]


def info_samples(hdr):
    o = hdr.get("octane") or {}
    try:
        return int((o.get("numSamples") or {}).get("info", 0))
    except Exception:
        return 0


def geo_ready(hdr, need=(POSITION, NORMAL_SHADING)):
    """Does the file already contain the rendered geometry passes?"""
    names = pass_names(hdr)
    return all(n in names for n in need) and info_samples(hdr) >= 1


def want_channels(normal=NORMAL_SHADING):
    return set(["%s.%s" % (POSITION, c) for c in "RGB"] + ["%s.%s" % (normal, c) for c in "RGB"])


def is_normalized(hdr, nrm=None):
    """True if the info passes are normalized to 0..1 (renderAndSave),
    False for raw values (viewport save). Metadata first, then values."""
    o = hdr.get("octane") or {}
    if "isLinear" in o:
        return not bool(o["isLinear"])
    if nrm is not None and np.any(nrm < -1e-3):
        return False
    return True


def geometry(chans, hdr, normal=NORMAL_SHADING):
    """(P, N, ok) from the channels: P/N (H, W, 3) float32 (0.36.1: memory),
    ok (H, W) bool."""
    def stack(base):
        try:
            return np.stack([chans["%s.%s" % (base, c)] for c in "RGB"], axis=-1).astype(np.float32)
        except KeyError:
            return None
    Pe = stack(POSITION)
    Ne = stack(normal)
    if Ne is None and normal != NORMAL_GEOMETRIC:
        Ne = stack(NORMAL_GEOMETRIC)
    if Pe is None or Ne is None:
        raise ExrError("position or normal missing in the EXR")
    if is_normalized(hdr, Ne):
        bb = (hdr.get("octane") or {}).get("boundingBox")
        if not bb:
            raise ExrError("normalized position without bounding box")
        o = np.array([bb["origin"][k] for k in "xyz"], dtype=np.float32)
        s = np.array([bb["size"][k] for k in "xyz"], dtype=np.float32)
        P = o + Pe * s
        N = Ne * 2.0 - 1.0
    else:
        P, N = Pe, Ne
    ln = np.linalg.norm(N, axis=-1)
    ok = ln > 0.5
    N = np.where(ok[..., None], N / np.maximum(ln, 1e-12)[..., None], 0.0).astype(np.float32)
    return P.astype(np.float32), N, ok


def camera(hdr):
    """Camera from the Octane metadata: dict pos, target, up, fov (degrees,
    horizontal), shift (x, y) -- or None."""
    o = hdr.get("octane") or {}
    try:
        c = o["renderTarget"]["camera"]
        v = lambda d: np.array([float(d[k]) for k in "xyz"], dtype=np.float64)
        sh = c.get("lensShift") or {"x": 0.0, "y": 0.0}
        return {"pos": v(c["pos"]), "target": v(c["target"]), "up": v(c["up"]),
                "fov": float(c["fov"]), "shift": (float(sh.get("x", 0.0)), float(sh.get("y", 0.0))),
                "ortho": bool(c.get("orthographic", False))}
    except Exception:
        return None


def project(cam, P, W, H):
    """World points (n, 3) -> pixels (x, y) (n, 2) in the EXR image (pixel center = i + 0.5).
    LIVE checked: error <= 0.0004 px (perspective camera, lens shift)."""
    d = cam["target"] - cam["pos"]
    d = d / np.linalg.norm(d)
    r = np.cross(d, cam["up"])
    r = r / np.linalg.norm(r)
    u = np.cross(r, d)
    rel = np.asarray(P, dtype=np.float64) - cam["pos"]
    z = rel @ d
    f = (W / 2.0) / np.tan(np.radians(cam["fov"]) / 2.0)
    zs = np.where(np.abs(z) < 1e-12, 1e-12, z)
    px = W / 2.0 + f * (rel @ r) / zs + cam["shift"][0] * W
    py = H / 2.0 - f * (rel @ u) / zs + cam["shift"][1] * W
    return np.stack([px, py], axis=-1)


def sample(P, N, ok, kx, ky, kW, kH):
    """Values at kit pixels (kx, ky; kit image kW x kH) from the EXR image
    (same framing, different resolution) -- nearest pixel, no
    averaging (otherwise mixed values at edges). Outside: ok False."""
    He, We = ok.shape
    kx = np.asarray(kx, dtype=np.float64)
    ky = np.asarray(ky, dtype=np.float64)
    ex = np.floor((kx + 0.5) * We / float(kW)).astype(np.int64)
    ey = np.floor((ky + 0.5) * He / float(kH)).astype(np.int64)
    inside = (ex >= 0) & (ex < We) & (ey >= 0) & (ey < He)
    exc, eyc = np.clip(ex, 0, We - 1), np.clip(ey, 0, He - 1)
    o = ok[eyc, exc] & inside
    return P[eyc, exc], N[eyc, exc], o


def same_aspect(kW, kH, We, He, tol=0.01):
    return abs((kW / float(kH)) / (We / float(He)) - 1.0) <= tol
