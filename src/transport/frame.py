import os
import struct
from dataclasses import dataclass
from enum import IntEnum

# Конфигурация (E1-2: параметры не требуют правки кода)
MAX_FRAME_PAYLOAD = int(os.environ.get("MAX_FRAME_PAYLOAD", "65536"))
DEFAULT_TIMEOUT = float(os.environ.get("NETWORK_TIMEOUT", "5.0"))

HEADER = struct.Struct(">BBH16sI")  # version, type, flags, request_id, payload_length
HEADER_SIZE = HEADER.size  # 24 байта


class MsgType(IntEnum):
    PING = 0x01
    PONG = 0x02
    FIND_NODE_REQUEST = 0x10
    FIND_NODE_RESPONSE = 0x11
    STORE_REQUEST = 0x12
    STORE_RESPONSE = 0x13
    FIND_VALUE_REQUEST = 0x14
    FIND_VALUE_RESPONSE = 0x15
    TUNNEL_BUILD = 0x20
    TUNNEL_BUILD_OK = 0x21
    TUNNEL_BUILD_FAIL = 0x22
    TUNNEL_DATA = 0x23
    TUNNEL_ACK = 0x24
    TUNNEL_CLOSE = 0x25
    APP_MESSAGE = 0x30
    APP_ACK = 0x31
    ERROR = 0xFF


FLAG_RESPONSE = 0x0001
FLAG_ERROR = 0x0002
FLAG_FRAGMENT = 0x0004

PROTOCOL_VERSION = 1


@dataclass
class Frame:
    version: int
    type: int
    flags: int
    request_id: bytes
    payload: bytes

    def encode(self) -> bytes:
        if len(self.request_id) != 16:
            raise ValueError("request_id must be 16 bytes")
        if len(self.payload) > MAX_FRAME_PAYLOAD:
            raise ValueError(f"payload too large (max {MAX_FRAME_PAYLOAD})")
        header = HEADER.pack(self.version, self.type, self.flags,
                             self.request_id, len(self.payload))
        return header + self.payload


class FrameError(Exception):
    pass


async def read_frame(reader) -> Frame:
    """Читает ровно один кадр. Обрабатывает частичные чтения."""
    header_bytes = await reader.readexactly(HEADER_SIZE)
    version, mtype, flags, request_id, length = HEADER.unpack(header_bytes)

    if version != PROTOCOL_VERSION:
        raise FrameError(f"bad version {version}")
    if length > MAX_FRAME_PAYLOAD:
        # Критично: проверка ДО выделения буфера под payload
        raise FrameError(f"payload_length {length} exceeds MAX_FRAME_PAYLOAD ({MAX_FRAME_PAYLOAD})")

    payload = b""
    if length:
        payload = await reader.readexactly(length)
    return Frame(version, mtype, flags, request_id, payload)