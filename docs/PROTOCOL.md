
# Спецификация протокола (v1)

## Транспорт

Базовый транспорт — TCP. Поверх потока байтов используется собственное кадрирование. Многобайтовые поля передаются в сетевом порядке байтов (Big-Endian). Все межузловые соединения защищены TLS 1.3 с взаимной аутентификацией (mTLS).

## Формат кадра

Каждый кадр состоит из фиксированного 24-байтового заголовка и переменного payload.

| Поле | Размер | Тип | Описание |
|---|---|---|---|
| `version` | 1 байт | uint8 | Версия протокола (сейчас 1) |
| `type` | 1 байт | uint8 | Тип сообщения |
| `flags` | 2 байта | uint16 | Флаги (0x01 — ответ, 0x02 — ошибка, 0x04 — фрагментация) |
| `request_id` | 16 байт | bytes | Уникальный ID запроса (UUID) |
| `payload_length` | 4 байта | uint32 | Длина payload (0..`MAX_FRAME_PAYLOAD`) |
| `payload` | N байт | bytes | Сериализованные данные (CBOR, канонический режим) |

`MAX_FRAME_PAYLOAD = 65536` (настраивается через env). Если `payload_length` превышает лимит, кадр отклоняется до выделения буфера памяти.

## Сериализация

Payload — CBOR в каноническом режиме (`canonical=True`). Это обеспечивает детерминированное байтовое представление, необходимое для подписей `NodeRecord`.

## Типы сообщений

| Тип | Код | Назначение |
|---|---|---|
| `PING` | 0x01 | Проверка доступности |
| `PONG` | 0x02 | Ответ на `PING` |
| `FIND_NODE_REQUEST` | 0x10 | Поиск k ближайших к цели |
| `FIND_NODE_RESPONSE` | 0x11 | Список контактов |
| `STORE_REQUEST` | 0x12 | Сохранение `NodeRecord` |
| `STORE_RESPONSE` | 0x13 | Подтверждение сохранения |
| `FIND_VALUE_REQUEST` | 0x14 | Поиск записи по ключу |
| `FIND_VALUE_RESPONSE` | 0x15 | Запись или список контактов |
| `TUNNEL_BUILD` | 0x20 | Построение туннеля (по цепочке) |
| `TUNNEL_BUILD_OK` | 0x21 | Ретранслятор включился |
| `TUNNEL_BUILD_FAIL` | 0x22 | Отказ ретранслятора |
| `TUNNEL_DATA` | 0x23 | Передача данных через туннель |
| `TUNNEL_ACK` | 0x24 | Подтверждение доставки |
| `TUNNEL_CLOSE` | 0x25 | Закрытие туннеля |
| `APP_MESSAGE` | 0x30 | Прикладное сообщение (end-to-end шифрование) |
| `APP_ACK` | 0x31 | Подтверждение приёма |
| `ERROR` | 0xFF | Ошибка |

## Payload-форматы

### `FIND_NODE_REQUEST`
```json
{"target": <bytes 32>, "sender": {"id": <hex>, "host": <str>, "port": <int>}}
```
Ответ `FIND_NODE_RESPONSE`:
```json
{"contacts": [{"id": <hex>, "host": <str>, "port": <int>}, ...]}
```

### `STORE_REQUEST`
Payload — сериализованный `NodeRecord` (CBOR). Ответ `STORE_RESPONSE`:
```json
{"ok": <bool>, "reason": <str>}
```
`reason`: `stored`, `updated`, `duplicate`, `rollback`, `invalid_record`, `ttl_too_long`, `decode_error`.

### `FIND_VALUE_REQUEST`
```json
{"key": <bytes 32>}
```
Ответ `FIND_VALUE_RESPONSE`:
```json
{"found": true, "record": <bytes NodeRecord>}
```
или
```json
{"found": false, "contacts": [{"id": <hex>, "host": <str>, "port": <int>}, ...]}
```

### `TUNNEL_BUILD`
```json
{
  "tunnel_id": <bytes 16>,
  "path": [{"id": <hex>, "host": <str>, "port": <int>}, ...],
  "index": <int>,
  "destination_id": <bytes 32>
}
```
Ответы `TUNNEL_BUILD_OK` / `TUNNEL_BUILD_FAIL`:
```json
{"ok": <bool>, "tunnel_id": <hex>, "reason": <str>}
```

### `TUNNEL_DATA`
```json
{"tunnel_id": <bytes 16>, "payload": <bytes>}
```
Ответ `TUNNEL_ACK`:
```json
{"ok": <bool>, "forwarded": <bool>, "delivered": <bool>, "reason": <str>}
```

### `APP_MESSAGE`
```json
{
  "message_id": <bytes 16>,
  "ephemeral_pub": <bytes 32 X25519>,
  "ciphertext": <bytes: nonce(12) + AES-GCM ciphertext>
}
```
Ответ `APP_ACK`:
```json
{"ok": <bool>, "message_id": <hex>, "reason": <str>}
```

## Защита канала

Все соединения — TLS 1.3 mTLS. Сертификаты самоподписанные X.509, сгенерированные из Ed25519-ключей. `CN` сертификата = `NodeID` в hex.

- `minimum_version = TLSv1_3`, `maximum_version = TLSv1_3`.
- `OP_NO_TICKET` — отключение 0-RTT (защита от replay).
- После хендшейка клиент проверяет: `bytes.fromhex(CN) == expected_peer_id`. При несовпадении соединение отклоняется.
- `ReplayWindow` на серверной стороне: повторный `request_id` в рамках сессии отбрасывается.

## End-to-end шифрование

Прикладное сообщение шифруется между отправителем и получателем, ретрансляторы видят только `tunnel_id` и `ciphertext`.

1. Получатель публикует `encryption_public_key` (X25519) в своей `NodeRecord`.
2. Отправитель генерирует эфемерную X25519-пару, делает ECDH с публичным ключом получателя.
3. `HKDF-SHA-256(salt="p2p-e2e-v1", info="app-message", length=32)` — общий ключ.
4. `AES-256-GCM(nonce=12 байт случайных, plaintext)`.
5. В `APP_MESSAGE` передаются `ephemeral_pub` и `ciphertext` (nonce + ct).
6. Получатель делает ECDH, HKDF, расшифровывает.

## Идентичность

`NodeID = SHA-256(canonical_encode(identity_public_key))`, где `canonical_encode` — CBOR с `canonical=True` от словаря `{"pk": <32 bytes>, "alg": "Ed25519"}`. При получении открытого ключа узел обязан повторно вычислить `NodeID` и сравнить с заявленным.

## Подписанная DHT-запись

`NodeRecord`:
```json
{
  "node_id": <bytes 32>,
  "identity_public_key": <bytes 32>,
  "addresses": [<str>, ...],
  "sequence_number": <int>,
  "issued_at": <float>,
  "expires_at": <float>,
  "encryption_public_key": <bytes 32>,
  "signature": <bytes 64>
}
```
Подпись — Ed25519 над каноническим CBOR `unsigned_dict()` (все поля, кроме `signature`). Ключ записи — `SHA-256("node:" || NodeID)`. `RecordStorage.put` отклоняет невалидную подпись, истёкший TTL, `rollback` (меньший `sequence_number`), `ttl_too_long`.

## Репликация

`put_record` находит R=3 ближайших к ключу узлов, параллельно шлёт `STORE`, успех при ≥2 подтверждениях. `FIND_VALUE` ищет локально, затем по ближайшим; запись кэшируется локально после получения.
```