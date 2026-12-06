import asyncio
import uuid
import cbor2
import ssl
from typing import Dict, List, Optional
from cryptography import x509
from cryptography.x509.oid import NameOID
from src.transport.frame import Frame, read_frame, MsgType, PROTOCOL_VERSION, FLAG_RESPONSE, DEFAULT_TIMEOUT
from src.dht.kbucket import Contact
from src.dht.record import NodeRecord


class RpcManager:
    def __init__(self, local_id: bytes, local_port: int, local_host: str = "127.0.0.1", ssl_context: Optional[ssl.SSLContext] = None):
        self.pending: Dict[bytes, asyncio.Future] = {}
        self.local_id = local_id
        self.local_port = local_port
        self.local_host = local_host
        self.ssl_context = ssl_context

    async def _send_request(self, host: str, port: int, msg_type: int, payload: bytes, expected_peer_id: Optional[bytes] = None) -> Frame:
        rid = uuid.uuid4().bytes
        fut = asyncio.get_running_loop().create_future()
        self.pending[rid] = fut

        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port, ssl=self.ssl_context), timeout=DEFAULT_TIMEOUT
            )

            if self.ssl_context and expected_peer_id:
                ssl_obj = writer.get_extra_info("ssl_object")
                peer_cert_der = ssl_obj.getpeercert(binary_form=True)
                if peer_cert_der:
                    cert = x509.load_der_x509_certificate(peer_cert_der)
                    cn_attrs = cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)
                    if not cn_attrs:
                        raise ValueError("Certificate missing CN")
                    cn = cn_attrs[0].value
                    if bytes.fromhex(cn) != expected_peer_id:
                        raise ValueError(f"TLS Certificate NodeID mismatch! Expected {expected_peer_id.hex()}, got {cn}")

            frame = Frame(PROTOCOL_VERSION, msg_type, 0, rid, payload)
            writer.write(frame.encode())
            await writer.drain()

            resp = await asyncio.wait_for(read_frame(reader), timeout=DEFAULT_TIMEOUT)

            if resp.request_id != rid:
                raise ValueError(f"Request ID mismatch")
            if not (resp.flags & FLAG_RESPONSE):
                raise ValueError("Not a response frame")

            return resp
        finally:
            self.pending.pop(rid, None)
            if 'writer' in locals():
                writer.close()
                await writer.wait_closed()

    async def ping(self, contact: Contact) -> bool:
        try:
            await self._send_request(contact.host, contact.port, MsgType.PING, b"", expected_peer_id=contact.node_id)
            return True
        except Exception:
            return False

    async def find_node(self, contact: Contact, target_id: bytes) -> List[Contact]:
        req_data = {"target": target_id}
        if self.local_id:
            req_data["sender"] = {
                "id": self.local_id.hex(),
                "host": self.local_host,
                "port": self.local_port
            }
        payload = cbor2.dumps(req_data, canonical=True)
        resp = await self._send_request(
            contact.host, contact.port, MsgType.FIND_NODE_REQUEST, payload, expected_peer_id=contact.node_id
        )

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
        try:
            resp = await self._send_request(
                contact.host, contact.port, MsgType.STORE_REQUEST, record_bytes, expected_peer_id=contact.node_id
            )
            if resp.type != MsgType.STORE_RESPONSE:
                return False
            data = cbor2.loads(resp.payload)
            return bool(data.get("ok", False))
        except Exception:
            return False

    async def find_value(self, contact: Contact, key: bytes):
        req = cbor2.dumps({"key": key}, canonical=True)
        resp = await self._send_request(
            contact.host, contact.port, MsgType.FIND_VALUE_REQUEST, req, expected_peer_id=contact.node_id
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

    async def tunnel_build(self, contact: Contact, tunnel_data: dict) -> bool:
        payload = cbor2.dumps(tunnel_data, canonical=True)
        try:
            resp = await self._send_request(
                contact.host, contact.port,
                MsgType.TUNNEL_BUILD, payload,
                expected_peer_id=contact.node_id,
            )
            if resp.type == MsgType.TUNNEL_BUILD_OK:
                return True
            if resp.type == MsgType.TUNNEL_BUILD_FAIL:
                return False
            return False
        except Exception:
            return False

    async def tunnel_data(self, contact: Contact, tunnel_id: bytes, payload: bytes) -> bool:
        req = {"tunnel_id": tunnel_id, "payload": payload}
        try:
            resp = await self._send_request(
                contact.host, contact.port,
                MsgType.TUNNEL_DATA, cbor2.dumps(req, canonical=True),
                expected_peer_id=contact.node_id,
            )
            return resp.type == MsgType.TUNNEL_ACK
        except Exception:
            return False

    async def app_message(self, contact: Contact, payload: bytes) -> bool:
        try:
            resp = await self._send_request(
                contact.host, contact.port,
                MsgType.APP_MESSAGE, payload,
                expected_peer_id=contact.node_id,
            )
            return resp.type == MsgType.APP_ACK
        except Exception:
            return False