"""Minimal QR Code encoder (byte mode, ECC level M, versions 1-6).

Written for this project so the game needs zero external dependencies and
works on a LAN with no internet. A join URL like
``http://192.168.1.42:8000/play`` is ~28 bytes, which fits comfortably in
version 3-M (42 byte capacity); versions up to 6-M (106 bytes) are supported
for longer hostnames.

Implements ISO/IEC 18004 basics: GF(256) Reed-Solomon error correction,
block interleaving, function patterns, data placement, masking, and format
information. Any of the 8 masks yields a valid symbol as long as the format
bits match, so a fixed mask is used instead of penalty-score evaluation.
"""

# version -> (ec_codewords_per_block, num_blocks, total_codewords, remainder_bits)
_ECC_M = {
    1: (10, 1, 26, 0),
    2: (16, 1, 44, 7),
    3: (26, 1, 70, 7),
    4: (18, 2, 100, 7),
    5: (24, 2, 134, 7),
    6: (16, 4, 172, 7),
}
_ALIGNMENT = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34]}
_MASK = 0  # (row + col) % 2 == 0


def _gf_tables():
    exp = [0] * 512
    log = [0] * 256
    x = 1
    for i in range(255):
        exp[i] = x
        log[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        exp[i] = exp[i - 255]
    return exp, log


_EXP, _LOG = _gf_tables()


def _gf_mul(a, b):
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_divisor(degree):
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for j in range(len(result)):
            result[j] = _gf_mul(result[j], root)
            if j + 1 < len(result):
                result[j] ^= result[j + 1]
        root = _gf_mul(root, 0x02)
    return result


def _rs_remainder(data, divisor):
    result = [0] * len(divisor)
    for b in data:
        factor = b ^ result.pop(0)
        result.append(0)
        for (i, coef) in enumerate(divisor):
            result[i] ^= _gf_mul(coef, factor)
    return result


def _data_codewords(payload: bytes, version: int) -> list:
    ec_per_block, num_blocks, total, _ = _ECC_M[version]
    data_capacity = total - ec_per_block * num_blocks  # in codewords
    bits = []

    def append_bits(val, length):
        for i in range(length - 1, -1, -1):
            bits.append((val >> i) & 1)

    append_bits(0b0100, 4)          # byte mode
    append_bits(len(payload), 8)    # length (versions 1-9 use 8 bits)
    for b in payload:
        append_bits(b, 8)
    capacity_bits = data_capacity * 8
    if len(bits) > capacity_bits:
        raise ValueError("payload too long for QR version %d-M" % version)
    append_bits(0, min(4, capacity_bits - len(bits)))  # terminator
    append_bits(0, (-len(bits)) % 8)                   # pad to byte
    pad = 0xEC
    while len(bits) < capacity_bits:
        append_bits(pad, 8)
        pad ^= 0xEC ^ 0x11
    out = []
    for i in range(0, len(bits), 8):
        byte = 0
        for bit in bits[i:i + 8]:
            byte = (byte << 1) | bit
        out.append(byte)
    return out


def _interleave(data: list, version: int) -> list:
    ec_per_block, num_blocks, total, _ = _ECC_M[version]
    # Short blocks come first; for versions 1-6 at ECC M all blocks are equal
    # length except none, but handle the general split anyway.
    short_len = total // num_blocks
    long_blocks = total % num_blocks
    blocks = []
    k = 0
    divisor = _rs_divisor(ec_per_block)
    for i in range(num_blocks):
        dat_len = short_len - ec_per_block + (1 if i >= num_blocks - long_blocks else 0)
        block = data[k:k + dat_len]
        k += dat_len
        blocks.append(block + _rs_remainder(block, divisor))
    result = []
    for i in range(max(len(b) for b in blocks)):
        for block in blocks:
            if i < len(block):
                result.append(block[i])
    return result


class QrMatrix:
    def __init__(self, version):
        self.version = version
        self.size = version * 4 + 17
        self.modules = [[False] * self.size for _ in range(self.size)]
        self.function = [[False] * self.size for _ in range(self.size)]

    def set_function(self, x, y, dark):
        if 0 <= x < self.size and 0 <= y < self.size:
            self.modules[y][x] = dark
            self.function[y][x] = True

    def draw_function_patterns(self):
        size = self.size
        for i in range(size):  # timing
            self.set_function(6, i, i % 2 == 0)
            self.set_function(i, 6, i % 2 == 0)
        for dx, dy in ((0, 0), (size - 7, 0), (0, size - 7)):  # finders
            for dy2 in range(-1, 8):
                for dx2 in range(-1, 8):
                    x, y = dx + dx2, dy + dy2
                    dark = (0 <= dx2 <= 6 and dy2 in (0, 6)) or \
                           (0 <= dy2 <= 6 and dx2 in (0, 6)) or \
                           (2 <= dx2 <= 4 and 2 <= dy2 <= 4)
                    self.set_function(x, y, dark)
        centers = _ALIGNMENT[self.version]
        for cy in centers:
            for cx in centers:
                if self.function[cy][cx]:
                    continue  # overlaps a finder pattern
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.set_function(cx + dx, cy + dy,
                                          max(abs(dx), abs(dy)) != 1)
        self._draw_format_bits(0)  # reserve format areas

    def _draw_format_bits(self, mask):
        # ECC level M indicator bits are 00.
        data = (0b00 << 3) | mask
        rem = data
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        bits = ((data << 10) | rem) ^ 0x5412
        size = self.size
        for i in range(6):
            self.set_function(8, i, _bit(bits, i))
        self.set_function(8, 7, _bit(bits, 6))
        self.set_function(8, 8, _bit(bits, 7))
        self.set_function(7, 8, _bit(bits, 8))
        for i in range(9, 15):
            self.set_function(14 - i, 8, _bit(bits, i))
        for i in range(8):
            self.set_function(size - 1 - i, 8, _bit(bits, i))
        for i in range(8, 15):
            self.set_function(8, size - 15 + i, _bit(bits, i))
        self.set_function(8, size - 8, True)  # dark module

    def draw_codewords(self, data):
        size = self.size
        i = 0  # bit index
        total_bits = len(data) * 8
        right = size - 1
        while right >= 1:
            if right == 6:
                right = 5
            for vert in range(size):
                for j in range(2):
                    x = right - j
                    upward = ((right + 1) & 2) == 0
                    y = size - 1 - vert if upward else vert
                    if not self.function[y][x]:
                        bit = False
                        if i < total_bits:
                            bit = _bit(data[i >> 3], 7 - (i & 7))
                            i += 1
                        if (x + y) % 2 == 0:  # mask 0
                            bit = not bit
                        self.modules[y][x] = bit
            right -= 2


def _bit(val, i):
    return ((val >> i) & 1) != 0


def encode(text: str) -> QrMatrix:
    """Encode text as a QR matrix (list of rows of booleans via .modules)."""
    payload = text.encode("utf-8")
    for version in range(1, 7):
        ec_per_block, num_blocks, total, _ = _ECC_M[version]
        data_capacity_bytes = total - ec_per_block * num_blocks - 2
        if len(payload) <= data_capacity_bytes:
            break
    else:
        raise ValueError("text too long for supported QR versions (max 106 bytes)")
    data = _data_codewords(payload, version)
    codewords = _interleave(data, version)
    qr = QrMatrix(version)
    qr.draw_function_patterns()
    qr.draw_codewords(codewords)
    qr._draw_format_bits(_MASK)
    return qr


def to_svg(text: str, border: int = 2) -> str:
    qr = encode(text)
    size = qr.size + border * 2
    parts = []
    for y, row in enumerate(qr.modules):
        for x, dark in enumerate(row):
            if dark:
                parts.append("M%d,%dh1v1h-1z" % (x + border, y + border))
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" '
            'shape-rendering="crispEdges"><rect width="%d" height="%d" '
            'fill="#ffffff"/><path d="%s" fill="#000000"/></svg>'
            % (size, size, size, size, "".join(parts)))
