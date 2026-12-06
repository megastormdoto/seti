# Защищённая оверлейная P2P-сеть (Kademlia-lite)

## Статус
Реализованы этапы 1–4:
1. Транспорт и кадрирование (TCP, 24-байтный заголовок, `MAX_FRAME_PAYLOAD = 65536`).
2. Идентичность и Kademlia DHT (`NodeID = SHA-256(canonical_encode(pub))`, k-bucket, итеративный `FIND_NODE` с α=3).
3. `STORE`/`FIND_VALUE`, подписанные `NodeRecord` (Ed25519), TTL, репликация R=3, устойчивость к отказу хранителя.
4. Защита канала: TLS 1.3 mTLS, сертификаты X.509 из Ed25519-ключей, проверка `NodeID` по CN, защита от replay.

Этап 5 (туннели и прикладные сообщения) — в работе.

## Требования
- Python 3.11+
- Windows / Linux / macOS

## Установка
```bash
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # Linux / macOS
pip install -r requirements.txt
```

## Запуск тестов
```bash
pytest -q
```
Ожидаемый результат: `31 passed`.

## Запуск сети (3 узла)

Терминал 1 (Узел A — Bootstrap):
```powershell
$env:STATE_DIR="state1"; $env:PORT="7001"; python -m src.main
```

Терминал 2 (Узел B):
```powershell
$env:STATE_DIR="state2"; $env:PORT="7002"; $env:BOOTSTRAP_PEERS="127.0.0.1:7001"; python -m src.main
```

Терминал 3 (Узел C):
```powershell
$env:STATE_DIR="state3"; $env:PORT="7003"; $env:BOOTSTRAP_PEERS="127.0.0.1:7001"; python -m src.main
```

При старте узел генерирует:
- `node_key.ed25519` — долговременный Ed25519 ключ идентичности;
- `node.pem` / `node_tls_key.pem` — самоподписанный X.509 сертификат и TLS-ключ.

Все межузловые соединения идут по TLS 1.3 (mTLS). При подключении клиент проверяет, что `CN` сертификата пира совпадает с ожидаемым `NodeID`.

## CLI команды
- `help` — список команд
- `id` — полный NodeID узла
- `table` — содержимое таблицы маршрутизации и число записей в DHT-хранилище
- `find <prefix_or_full_id>` — поиск узла по ID или префиксу

## Конфигурация (переменные окружения)
| Переменная | По умолчанию | Назначение |
|---|---|---|
| `STATE_DIR` | `./state` | Каталог для хранения ключей, сертификатов и состояния |
| `PORT` | `7000` | TCP-порт узла |
| `BOOTSTRAP_PEERS` | — | `host:port` через запятую для первичного подключения |
| `K_BUCKET_SIZE` | `3` | Размер k-bucket |
| `MAX_FRAME_PAYLOAD` | `65536` | Максимальный размер payload в кадре |
| `NETWORK_TIMEOUT` | `5.0` | Тайм-аут сетевых операций, сек |

## Архитектура
Подсистемы разделены по каталогам:
- `src/transport/` — кадрирование, защита от replay.
- `src/identity/` — ключи Ed25519, `NodeID`.
- `src/dht/` — k-bucket, routing table, lookup, RPC, `NodeRecord`, хранилище.
- `src/security/` — генерация X.509 сертификатов, `SSLContext` для TLS 1.3.
- `src/tunnel/` — туннели (этап 5, в работе).
- `src/app/` — прикладные сообщения (этап 5, в работе).
- `src/metrics/` — метрики и экспорт (этап 6).

## Протокол
- Формат кадра: `version(1) | type(1) | flags(2) | request_id(16) | payload_length(4) | payload`.
- Многобайтовые поля — Big-Endian.
- Сериализация payload — CBOR (канонический режим, `canonical=True`).
- Типы сообщений: `PING`, `PONG`, `FIND_NODE_REQUEST/RESPONSE`, `STORE_REQUEST/RESPONSE`, `FIND_VALUE_REQUEST/RESPONSE`, `TUNNEL_*`, `APP_*`, `ERROR`.
