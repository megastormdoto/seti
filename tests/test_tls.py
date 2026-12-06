import asyncio
import ssl
import tempfile
import traceback
from pathlib import Path

import pytest

from src.identity.keys import generate_identity, node_id
from src.security.certs import generate_self_signed_cert
from src.security.tls import create_server_context, create_client_context


@pytest.mark.asyncio
async def test_tls13_mutual_auth():
    with tempfile.TemporaryDirectory() as d:
        dir_path = Path(d)

        srv_key = generate_identity(dir_path / "srv.ed25519")
        cli_key = generate_identity(dir_path / "cli.ed25519")

        srv_id = node_id(srv_key)
        cli_id = node_id(cli_key)

        srv_cert_path = dir_path / "srv.pem"
        srv_key_path = dir_path / "srv_key.pem"
        generate_self_signed_cert(srv_key, srv_id, srv_cert_path, srv_key_path)

        cli_cert_path = dir_path / "cli.pem"
        cli_key_path = dir_path / "cli_key.pem"
        generate_self_signed_cert(cli_key, cli_id, cli_cert_path, cli_key_path)

        srv_ctx = create_server_context(srv_cert_path, srv_key_path, cli_cert_path)
        cli_ctx = create_client_context(cli_cert_path, cli_key_path, srv_cert_path)

        async def handle(reader, writer):
            print("\n[SERVER] handle() вызван")
            try:
                data = await reader.read(100)
                print(f"[SERVER] прочитано {len(data)} байт: {data!r}")
                if not data:
                    print("[SERVER] ПУСТО — соединение закрыто до данных")
                    return
                writer.write(b"ACK:" + data)
                await writer.drain()
                print("[SERVER] ответ отправлен")
            except Exception as e:
                print(f"[SERVER] ОШИБКА: {e!r}")
                traceback.print_exc()
            finally:
                print("[SERVER] закрываем соединение")
                writer.close()
                try:
                    await writer.wait_closed()
                except Exception:
                    pass

        server = await asyncio.start_server(handle, "127.0.0.1", 0, ssl=srv_ctx)
        port = server.sockets[0].getsockname()[1]
        print(f"\n[TEST] сервер на порту {port}")

        reader, writer = await asyncio.open_connection("127.0.0.1", port, ssl=cli_ctx)
        print("[TEST] клиент подключён")

        ssl_obj = writer.get_extra_info("ssl_object")
        print(f"[TEST] TLS версия: {ssl_obj.version()}")

        print("[TEST] отправляем hello")
        writer.write(b"hello")
        await writer.drain()
        print("[TEST] отправлено, ждём 0.5 сек")
        await asyncio.sleep(0.5)

        print("[TEST] читаем ответ")
        resp = await reader.read(100)
        print(f"[TEST] получено: {resp!r}")
        assert resp == b"ACK:hello"

        writer.close()
        await writer.wait_closed()
        server.close()
        await server.wait_closed()