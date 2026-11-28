import asyncio
import uuid
import pytest
import random
from src.transport.frame import (
    Frame, read_frame, FrameError, MsgType,
    PROTOCOL_VERSION, HEADER
)


def make_frame(payload: bytes) -> Frame:
    return Frame(PROTOCOL_VERSION, MsgType.PING, 0, uuid.uuid4().bytes, payload)


@pytest.mark.asyncio
async def test_roundtrip_variable_lengths():
    for n in list(range(0, 50)) + [1000, 40000, 65536]:
        f = make_frame(b"x" * n)
        reader = asyncio.StreamReader()
        reader.feed_data(f.encode());
        reader.feed_eof()
        got = await read_frame(reader)
        assert got.payload == f.payload and got.request_id == f.request_id


@pytest.mark.asyncio
async def test_split_header_and_payload():
    f = make_frame(b"hello world" * 100)
    raw = f.encode()
    reader = asyncio.StreamReader()
    # подаём по 1 байту — имитация частичных чтений
    for b in raw:
        reader.feed_data(bytes([b]))
        await asyncio.sleep(0)
    reader.feed_eof()
    got = await read_frame(reader)
    assert got.payload == f.payload


@pytest.mark.asyncio
async def test_coalesced_frames():
    f1, f2 = make_frame(b"a" * 10), make_frame(b"b" * 20)
    reader = asyncio.StreamReader()
    reader.feed_data(f1.encode() + f2.encode());
    reader.feed_eof()
    assert (await read_frame(reader)).payload == f1.payload
    assert (await read_frame(reader)).payload == f2.payload


@pytest.mark.asyncio
async def test_oversize_rejected_before_buffer():
    # Формируем заголовок с длиной, превышающей MAX_FRAME_PAYLOAD
    raw = HEADER.pack(PROTOCOL_VERSION, MsgType.PING, 0, uuid.uuid4().bytes, 70000)
    reader = asyncio.StreamReader()
    reader.feed_data(raw)
    reader.feed_eof()
    with pytest.raises(FrameError):
        await read_frame(reader)


@pytest.mark.asyncio
async def test_bad_version():
    raw = HEADER.pack(99, MsgType.PING, 0, uuid.uuid4().bytes, 0)
    reader = asyncio.StreamReader()
    reader.feed_data(raw)
    reader.feed_eof()
    with pytest.raises(FrameError):
        await read_frame(reader)


@pytest.mark.asyncio
async def test_stream_of_100_frames_random_chunks():
    """E1-5: Проверка потока из 100 кадров со случайным разбиением."""
    # Генерируем 100 кадров разной длины
    frames = [make_frame(b"x" * random.randint(0, 1000)) for _ in range(100)]
    stream_data = b"".join(f.encode() for f in frames)

    reader = asyncio.StreamReader()

    # Имитация TCP: читаем случайными кусками
    idx = 0
    random.seed(42)  # Фиксируем seed для воспроизводимости
    while idx < len(stream_data):
        chunk_size = random.randint(1, 1500)
        reader.feed_data(stream_data[idx:idx + chunk_size])
        idx += chunk_size
        await asyncio.sleep(0)

    reader.feed_eof()

    # Проверяем, что декодер вытащил все 100 кадров без нарушения границ
    for expected in frames:
        got = await read_frame(reader)
        assert got.request_id == expected.request_id
        assert got.payload == expected.payload