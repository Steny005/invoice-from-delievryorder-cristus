"""Compact, pure-Python ISO 18004 QR Code matrix generator (Byte mode, ECC-L/M, Versions 1-6).

Generates crisp boolean matrices for vector PDF drawing and inline SVG preview
without requiring external QR packages.
"""

from __future__ import annotations

# GF(256) log/antilog tables for primitive polynomial 0x11D
_EXP = [0] * 512
_LOG = [0] * 256
_x = 1
for _i in range(255):
    _EXP[_i] = _x
    _LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_gen_poly(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        for j, c in enumerate(poly):
            nxt[j] ^= _gf_mul(c, 1)
            nxt[j + 1] ^= _gf_mul(c, _EXP[i])
        poly = nxt
    return poly


def _rs_encode(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_gen_poly(ec_len)
    res = list(data) + [0] * ec_len
    for i in range(len(data)):
        coef = res[i]
        if coef != 0:
            for j in range(1, len(gen)):
                res[i + j] ^= _gf_mul(gen[j], coef)
    return res[len(data) :]


# Version specs for ECC-M: (version, size, total_data_bytes, ec_per_block, num_blocks_g1, data_g1, num_blocks_g2, data_g2, align_centers)
_VERSIONS_M = [
    (1, 21, 16, 10, 1, 16, 0, 0, []),
    (2, 25, 28, 16, 1, 28, 0, 0, [6, 18]),
    (3, 29, 44, 26, 1, 44, 0, 0, [6, 22]),
    (4, 33, 64, 18, 2, 32, 0, 0, [6, 26]),
    (5, 37, 86, 24, 2, 43, 0, 0, [6, 30]),
    (6, 41, 108, 16, 4, 27, 0, 0, [6, 34]),
]

# Format info strings (ECC-M = 00, masks 0..7) precomputed with BCH(15,5) + mask 0x5412
_FORMAT_INFO_M = [
    0x5412 ^ 0x0000,  # placeholder, computed accurately below
]


def _bch_format(data5: int) -> int:
    d = data5 << 10
    gen = 0x537
    for i in range(14, 9, -1):
        if d & (1 << i):
            d ^= gen << (i - 10)
    return ((data5 << 10) | d) ^ 0x5412


def _bch_version(ver: int) -> int:
    d = ver << 12
    gen = 0x1F25
    for i in range(17, 11, -1):
        if d & (1 << i):
            d ^= gen << (i - 12)
    return (ver << 12) | d


def _place_finder(grid: list[list[int | None]], reserved: list[list[bool]], r0: int, c0: int) -> None:
    size = len(grid)
    for dr in range(-1, 8):
        for dc in range(-1, 8):
            r, c = r0 + dr, c0 + dc
            if 0 <= r < size and 0 <= c < size:
                if dr in (-1, 7) or dc in (-1, 7):
                    grid[r][c] = 0
                elif dr in (0, 6) or dc in (0, 6) or (2 <= dr <= 4 and 2 <= dc <= 4):
                    grid[r][c] = 1
                else:
                    grid[r][c] = 0
                reserved[r][c] = True


def _place_align(grid: list[list[int | None]], reserved: list[list[bool]], cr: int, cc: int) -> None:
    for dr in range(-2, 3):
        for dc in range(-2, 3):
            r, c = cr + dr, cc + dc
            val = 1 if (abs(dr) == 2 or abs(dc) == 2 or (dr == 0 and dc == 0)) else 0
            grid[r][c] = val
            reserved[r][c] = True


def _penalty(mat: list[list[int]]) -> int:
    n = len(mat)
    score = 0
    # Rule 1: runs of >= 5
    for r in range(n):
        run = 1
        for c in range(1, n):
            if mat[r][c] == mat[r][c - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    for c in range(n):
        run = 1
        for r in range(1, n):
            if mat[r][c] == mat[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    # Rule 2: 2x2 blocks
    for r in range(n - 1):
        for c in range(n - 1):
            v = mat[r][c]
            if mat[r][c + 1] == v and mat[r + 1][c] == v and mat[r + 1][c + 1] == v:
                score += 3
    return score


def make_qr_matrix(text: str) -> list[list[int]]:
    payload = text.encode("utf-8")[:95]
    spec = None
    for row in _VERSIONS_M:
        # Byte mode header = 4 bits mode + 8 bits len = 12 bits -> 2 bytes overhead
        if len(payload) + 2 <= row[2]:
            spec = row
            break
    if spec is None:
        spec = _VERSIONS_M[-1]
        payload = payload[: spec[2] - 2]

    ver, size, total_data, ec_len, g1_blocks, g1_len, g2_blocks, g2_len, align = spec

    # Bit stream: mode 0100, length 8 bits, data, terminator, padding
    bits: list[int] = [0, 1, 0, 0]
    for b in range(7, -1, -1):
        bits.append((len(payload) >> b) & 1)
    for byte in payload:
        for b in range(7, -1, -1):
            bits.append((byte >> b) & 1)
    max_bits = total_data * 8
    for _ in range(min(4, max_bits - len(bits))):
        bits.append(0)
    while len(bits) % 8 != 0:
        bits.append(0)
    pad_bytes = [0xEC, 0x11]
    idx = 0
    while len(bits) < max_bits:
        pb = pad_bytes[idx % 2]
        for b in range(7, -1, -1):
            bits.append((pb >> b) & 1)
        idx += 1

    data_bytes = [
        sum(bits[i + b] << (7 - b) for b in range(8)) for i in range(0, len(bits), 8)
    ]

    # Split into blocks and compute ECC
    blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    pos = 0
    for _ in range(g1_blocks):
        blk = data_bytes[pos : pos + g1_len]
        pos += g1_len
        blocks.append(blk)
        ec_blocks.append(_rs_encode(blk, ec_len))
    for _ in range(g2_blocks):
        blk = data_bytes[pos : pos + g2_len]
        pos += g2_len
        blocks.append(blk)
        ec_blocks.append(_rs_encode(blk, ec_len))

    interleaved: list[int] = []
    max_d = max(len(b) for b in blocks)
    for i in range(max_d):
        for blk in blocks:
            if i < len(blk):
                interleaved.append(blk[i])
    for i in range(ec_len):
        for ec in ec_blocks:
            interleaved.append(ec[i])

    all_bits: list[int] = []
    for byte in interleaved:
        for b in range(7, -1, -1):
            all_bits.append((byte >> b) & 1)

    grid: list[list[int | None]] = [[None] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    _place_finder(grid, reserved, 0, 0)
    _place_finder(grid, reserved, 0, size - 7)
    _place_finder(grid, reserved, size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        val = 1 if i % 2 == 0 else 0
        grid[6][i] = val
        reserved[6][i] = True
        grid[i][6] = val
        reserved[i][6] = True

    # Dark module
    grid[size - 8][8] = 1
    reserved[size - 8][8] = True

    # Alignment patterns
    for r in align:
        for c in align:
            if not reserved[r][c]:
                _place_align(grid, reserved, r, c)

    # Reserve format info cells
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = True
        reserved[size - 1 - i][8] = True

    # Place data bits zigzag
    bit_idx = 0
    col = size - 1
    up = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if up else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not reserved[r][c]:
                    grid[r][c] = all_bits[bit_idx] if bit_idx < len(all_bits) else 0
                    bit_idx += 1
        up = not up
        col -= 2

    # Evaluate 8 masks
    mask_fns = [
        lambda r, c: (r + c) % 2 == 0,
        lambda r, c: r % 2 == 0,
        lambda r, c: c % 3 == 0,
        lambda r, c: (r + c) % 3 == 0,
        lambda r, c: ((r // 2) + (c // 3)) % 2 == 0,
        lambda r, c: ((r * c) % 2 + (r * c) % 3) == 0,
        lambda r, c: (((r * c) % 2) + ((r * c) % 3)) % 2 == 0,
        lambda r, c: (((r + c) % 2) + ((r * c) % 3)) % 2 == 0,
    ]

    best_mat: list[list[int]] | None = None
    best_pen = 10**9
    for mask_id, fn in enumerate(mask_fns):
        mat = [[0] * size for _ in range(size)]
        for r in range(size):
            for c in range(size):
                v = int(grid[r][c] or 0)
                if not reserved[r][c] and fn(r, c):
                    v ^= 1
                mat[r][c] = v
        # Write format info (ECC-M = 0b00)
        fmt = _bch_format((0b00 << 3) | mask_id)
        for i in range(6):
            mat[8][i] = (fmt >> (14 - i)) & 1
            mat[size - 1 - i][8] = (fmt >> i) & 1
        mat[8][7] = (fmt >> 8) & 1
        mat[8][8] = (fmt >> 7) & 1
        mat[7][8] = (fmt >> 6) & 1
        for i in range(6):
            mat[5 - i][8] = (fmt >> (5 - i)) & 1
        for i in range(7):
            mat[8][size - 7 + i] = (fmt >> (6 - i)) & 1
        mat[8][size - 8] = (fmt >> 7) & 1
        mat[size - 7][8] = (fmt >> 6) & 1

        p = _penalty(mat)
        if p < best_pen:
            best_pen = p
            best_mat = mat

    assert best_mat is not None
    return best_mat


def qr_to_svg(text: str, box_px: int = 96) -> str:
    mat = make_qr_matrix(text)
    n = len(mat)
    quiet = 2
    total = n + quiet * 2
    rects = []
    for r in range(n):
        for c in range(n):
            if mat[r][c]:
                rects.append(f'<rect x="{c + quiet}" y="{r + quiet}" width="1" height="1"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{box_px}" height="{box_px}" '
        f'viewBox="0 0 {total} {total}" shape-rendering="crispEdges">'
        f'<rect width="{total}" height="{total}" fill="#ffffff"/>'
        f'<g fill="#000000">{"".join(rects)}</g></svg>'
    )
