"""Read Android sparse images as if they were raw."""
import hashlib
import struct

MAGIC = 0xED26FF3A
BLOCK = 4 << 20


def header(f):
    data = f.read(28)
    if len(data) == 28 and struct.unpack_from("<I", data)[0] == MAGIC:
        return struct.unpack("<IHHHHIIII", data)
    return None


def raw_size(path):
    with open(path, "rb") as f:
        h = header(f)
    return h[5] * h[6] if h else path.stat().st_size


def raw_chunks(path):
    with open(path, "rb") as f:
        h = header(f)
        if not h:
            f.seek(0)
            while data := f.read(BLOCK):
                yield data
            return
        f.seek(h[3])
        for _ in range(h[7]):
            kind, _, blocks, total = struct.unpack("<HHII", f.read(12))
            f.seek(h[4] - 12, 1)
            size, body = blocks * h[5], total - h[4]
            if kind == 0xCAC1:
                if body != size:
                    raise ValueError(f"{path}: damaged sparse image")
                while size:
                    data = f.read(min(size, BLOCK))
                    if not data:
                        raise ValueError(f"{path}: truncated sparse image")
                    size -= len(data)
                    yield data
            elif kind in (0xCAC2, 0xCAC3):
                pattern = f.read(4) if kind == 0xCAC2 else b"\0" * 4
                while size:
                    part = min(size, BLOCK)
                    yield pattern * (part // 4)
                    size -= part
            elif kind == 0xCAC4:
                f.seek(body, 1)
            else:
                raise ValueError(f"{path}: unknown sparse chunk")


def raw_sha256(path):
    digest = hashlib.sha256()
    for data in raw_chunks(path):
        digest.update(data)
    return digest.digest()
