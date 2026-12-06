
# Архитектура системы

## Общая структура

Проект разделён на логически изолированные подсистемы в соответствии с требованиями ТЗ. Каждая подсистема имеет свой каталог и взаимодействует с другими через чёткие интерфейсы.

## Подсистемы

### 1. Transport (`src/transport/`)
- `frame.py` — кадрирование TCP-потока. 24-байтовый заголовок, типы сообщений, чтение/запись кадров. `MAX_FRAME_PAYLOAD` проверяется до выделения буфера под payload.
- `replay.py` — `ReplayWindow`: защита от повторной обработки кадров в рамках одной сессии (`request_id` → set, TTL 300 с).

### 2. Identity (`src/identity/`)
- `keys.py` — генерация и загрузка Ed25519-ключей. `NodeID = SHA-256(canonical_encode(public_key))`, где `canonical_encode` — CBOR с `canonical=True` и фиксированным набором полей `{"pk": ..., "alg": "Ed25519"}`. Ключ хранится в `state*/node_key.ed25519`, в образ контейнера не попадает.

### 3. DHT and Discovery (`src/dht/`)
- `xor.py` — XOR-метрика (`distance_int`), общий префикс (`common_prefix_len`), индекс bucket'а.
- `kbucket.py` — `KBucket`: контакты от LRU (index 0) к MRU (index -1), проверка least-recently-seen перед вытеснением.
- `routing.py` — `RoutingTable`: 256 bucket'ов (для 32-байтного NodeID), `closest`, `total_contacts`.
- `lookup.py` — `iterative_find_node` с α=3: shortlist, параллельные RPC, `LookupStats` (iterations, rpc_count, timeouts, trace).
- `rpc.py` — `RpcManager`: корреляция `request_id`, TLS-контекст, проверка `NodeID` по CN сертификата, методы `ping`, `find_node`, `store`, `find_value`, `tunnel_build`, `tunnel_data`, `app_message`.
- `record.py` — `NodeRecord`: подписанная Ed25519 адресная запись с `encryption_public_key` (X25519), `record_key() = SHA-256("node:" || NodeID)`.
- `storage.py` — `RecordStorage`: TTL, `sequence_number`, отклонение отката и невалидных записей.

### 4. Security (`src/security/`)
- `certs.py` — генерация самоподписанных X.509 сертификатов из Ed25519-ключей. `CN` = `NodeID` в hex.
- `tls.py` — `SSLContext` для TLS 1.3 mTLS, отключение TLS ≤1.2 и 0-RTT (`OP_NO_TICKET`).
- `e2e.py` — end-to-end шифрование: X25519 ECDH → HKDF-SHA-256 → AES-256-GCM.

### 5. Tunnel (`src/tunnel/`)
- `manager.py` — `TunnelState` (BUILDING/ACTIVE/DEGRADED/CLOSING/DEAD), `Tunnel`, `select_relays` (без повторов и петель), `build_path` (сортировка по XOR-удалённости от получателя), `new_tunnel`.

### 6. Node (`src/main.py`)
- Точка входа. `Node` создаёт `RoutingTable`, `RpcManager`, `RecordStorage`, генерирует X.509, управляет TCP-сервером, обрабатывает входящие кадры (`PING`, `FIND_NODE`, `STORE`, `FIND_VALUE`, `TUNNEL_*`, `APP_MESSAGE`), выполняет bootstrap и self-lookup, содержит CLI.

### 7. Metrics and Experimentation (`src/metrics/`, `scripts/`, `results/`)
- `scripts/run_network.ps1` — запуск N узлов.
- `scripts/run_lookups.ps1` — 30 валидных lookup с CSV.
- `scripts/run_failures.ps1` — инъекции отказов (реплика, ретранслятор, bootstrap).
- `scripts/analyze.py` — статистика и графики.
- `results/` — сырые CSV и PNG.

## Четыре графа

- **Underlay** — фактическая IP-достижимость процессов (127.0.0.1:7001–7013).
- **Bootstrap-граф** — начальные контакты (`star`: все к node 1; `ring`: каждый к предыдущему).
- **DHT-overlay** — контакты в k-bucket после discovery и refresh (ограничен k=3 на bucket).
- **Туннельный маршрут** — последовательность ретрансляторов в `Tunnel.path` (≥2 для упрощённого уровня).

Путь DHT-поиска (`FIND_NODE`) не считается туннелем. Туннель — это зафиксированная цепочка из `TUNNEL_BUILD`, по которой идут `TUNNEL_DATA`.

## Взаимодействие подсистем

1. `main.Node` инициализирует `RoutingTable`, `RpcManager` (с `SSLContext`), `RecordStorage`, генерирует X.509 из Ed25519.
2. `RpcManager` устанавливает TLS 1.3 соединения и проверяет `NodeID` по CN сертификата пира.
3. При получении `FIND_NODE_REQUEST` узел добавляет `sender` в routing table и возвращает k ближайших.
4. `iterative_find_node` использует `rpc.find_node` для итеративного поиска.
5. `RecordStorage.put` проверяет подпись, `NodeID`, TTL, откат `sequence_number`.
6. `build_tunnel` строит путь через `new_tunnel` и шлёт `TUNNEL_BUILD` первому ретранслятору.
7. `send_with_recovery` при отказе переводит туннель в `DEGRADED` и строит новый.
8. `APP_MESSAGE` шифруется X25519 + AES-GCM, ретрансляторы видят только `tunnel_id` и `ciphertext`.

## Ограничения модели

Не покрыто: анонимность перед глобальным наблюдателем, устойчивость к неограниченной Sybil-атаке, сокрытие размеров и таймингов пакетов.
```