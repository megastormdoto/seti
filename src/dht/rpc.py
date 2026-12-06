import asyncio
import uuid
import cbor2
from typing import Dict, List
from src.transport.frame import Frame, read_frame, MsgType, PROTOCOL_VERSION, FLAG_RESPONSE, DEFAULT_TIMEOUT
from src.dht.kbucket import Contact
from src.dht.record import NodeRecord


class RpcManager:
    def __init__(self, local_id: bytes, local_port: int, local_host: str = "127.0.0.1"):
        self.pending: Dict[bytes, asyncio.Future] = {}
        self.local_id = local_id
        self.local_port = local_port
        self.local_host = local_host  # Добавлено для корректной работы в Docker/сети

    async def _send_request(self, host: str, port: int, msg_type: int, payload: bytes) -> Frame:
        rid = uuid.uuid4().bytes
        fut = asyncio.get_running_loop().create_future()
        self.pending[rid] = fut

        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=DEFAULT_TIMEOUT
            )
            frame = Frame(PROTOCOL_VERSION, msg_type, 0, rid, payload)
            writer.write(frame.encode())
            await writer.drain()

            resp = await asyncio.wait_for(read_frame(reader), timeout=DEFAULT_TIMEOUT)

            if resp.request_id != rid:
                raise ValueError(f"Request ID mismatch: expected {rid.hex()}, got {resp.request_id.hex()}")
            if not (resp.flags & FLAG_RESPONSE):
                raise ValueError("Not a response frame")

            return resp
        finally:
            self.pending.pop(rid, None)
            if 'writer' in locals():
                writer.close()
                await writer.wait_closed()

    async def ping(self, contact: Contact) -> bool:
        """PING для проверки жизни контакта."""
        try:
            await self._send_request(contact.host, contact.port, MsgType.PING, b"")
            return True
        except Exception:
            return False

    async def find_node(self, contact: Contact, target_id: bytes) -> List[Contact]:
        """RPC FIND_NODE."""
        req_data = {"target": target_id}
        if self.local_id:
            req_data["sender"] = {
                "id": self.local_id.hex(),
                "host": self.local_host,
                "port": self.local_port
            }

        payload = cbor2.dumps(req_data, canonical=True)
        resp = await self._send_request(contact.host, contact.port, MsgType.FIND_NODE_REQUEST, payload)

        data = cbor2.loads(resp.payload)
        contacts = []
        for c in data.get("contacts", []):
            contacts.append(Contact(
                node_id=bytes.fromhex(c["id"]),
                host=c["host"],
                port=c["port"]
            ))
        return contacts

    async def store(self, contact: Contact, record_bytes: bytes) -> bool:
        """STORE_REQUEST: отправляет сериализованную запись, ждёт STORE_RESPONSE."""
        try:
            resp = await self._send_request(
                contact.host, contact.port,
                MsgType.STORE_REQUEST, record_bytes,
            )
            if resp.type != MsgType.STORE_RESPONSE:
                return False
            data = cbor2.loads(resp.payload)
            return bool(data.get("ok", False))
        except Exception:
            return False

    async def find_value(self, contact: Contact, key: bytes):
        """FIND_VALUE_REQUEST.

        Возвращает ("record", NodeRecord) если запись найдена,
        ("contacts", List[Contact]) если хранитель записи не знает.
        """
        req = cbor2.dumps({"key": key}, canonical=True)
        resp = await self._send_request(
            contact.host, contact.port,
            MsgType.FIND_VALUE_REQUEST, req,
        )
        data = cbor2.loads(resp.payload)
        if data.get("found"):
            rec = NodeRecord.from_bytes(bytes(data["record"]))
            return ("record", rec)
        contacts = [
            Contact(node_id=bytes.fromhex(c["id"]), host=c["host"], port=c["port"])
            for c in data.get("contacts", [])
        ]
        return ("contacts", contacts)