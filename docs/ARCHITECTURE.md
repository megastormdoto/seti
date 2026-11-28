# Архитектура системы

## Общая структура
Проект разделён на логические подсистемы в соответствии с требованиями к курсовой работе.

## Подсистемы
1. **Transport (`src/transport/`)**
   - `frame.py`: Реализует кадрирование TCP-потока. Содержит 24-байтовый заголовок, типы сообщений и логику чтения/записи кадров. Проверяет `MAX_FRAME_PAYLOAD` до выделения памяти.
2. **Identity (`src/identity/`)**
   - `keys.py`: Генерация и загрузка ключей Ed25519. Вычисление `NodeID = SHA-256(canonical_encode(public_key))`. Каноническая сериализация публичного ключа для подписей.
3. **DHT and Discovery (`src/dht/`)**
   - `xor.py`: XOR-метрика и вычисление индекса bucket'а.
   - `kbucket.py`: Структура k-bucket с LRU-подобным порядком контактов.
   - `routing.py`: Таблица маршрутизации (256 bucket'ов).
   - `lookup.py`: Итеративный поиск узлов (α=3).
   - `rpc.py`: Сетевой менеджер RPC (корреляция `request_id`, отправка `FIND_NODE`).
4. **Node (`src/main.py`)**
   - Точка входа. Управляет TCP-сервером, обрабатывает входящие кадры (`PING`, `FIND_NODE`), выполняет bootstrap и self-lookup. Содержит CLI для диагностики.
5. **Tests (`tests/`)**
   - `test_frame.py`: Тесты кадрирования (частичные чтения, oversize, 100 кадров).
   - `test_identity.py`: Тесты детерминированности NodeID.
   - `test_dht_core.py`: Тесты XOR, k-bucket и итеративного поиска.

## Взаимодействие подсистем
1. `main.py` инициализирует `Node`: загружает ключи (Identity), создаёт `RoutingTable` и `RpcManager`.
2. `RpcManager` использует `Transport` для отправки `FIND_NODE_REQUEST` другим узлам.
3. При получении кадра `main.py` валидирует его через `Transport` и передаёт данные в `RoutingTable` или `RpcManager`.
4. `lookup.py` использует `RpcManager` для итеративного опроса узлов из `RoutingTable`.