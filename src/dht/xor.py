def xor_distance(a: bytes, b: bytes) -> bytes:
    """XOR двух NodeID одинаковой длины."""
    if len(a) != len(b):
        raise ValueError(f"length mismatch: {len(a)} vs {len(b)}")
    return bytes(x ^ y for x, y in zip(a, b))

def distance_int(a: bytes, b: bytes) -> int:
    """XOR-расстояние как целое (для сортировки)."""
    return int.from_bytes(xor_distance(a, b), "big")

def common_prefix_len(a: bytes, b: bytes) -> int:
    """Длина общего префикса в битах."""
    if len(a) != len(b):
        raise ValueError("length mismatch")
    bits = 0
    for x, y in zip(a, b):
        if x == y:
            bits += 8
            continue
        diff = x ^ y
        for shift in range(7, -1, -1):
            if diff & (1 << shift):
                return bits
            bits += 1
    return bits

def bucket_index(local_id: bytes, other_id: bytes) -> int:
    """Индекс bucket'а для other_id относительно local_id (0..255)."""
    return common_prefix_len(local_id, other_id)