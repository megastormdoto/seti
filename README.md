
# Защищённая оверлейная P2P-сеть (Kademlia-lite)

## Статус

Реализованы этапы 1–6 (упрощённый уровень). Этап 7 (файлы, пул туннелей, профили) не требуется для выбранного уровня.

1. Транспорт и кадрирование (TCP, 24-байтный заголовок, `MAX_FRAME_PAYLOAD = 65536`).
2. Идентичность и Kademlia DHT (`NodeID = SHA-256(canonical_encode(pub))`, k-bucket, итеративный `FIND_NODE` с α=3).
3. `STORE`/`FIND_VALUE`, подписанные `NodeRecord` (Ed25519), TTL, репликация R=3, устойчивость к отказу хранителя.
4. Защита канала: TLS 1.3 mTLS, сертификаты X.509 из Ed25519-ключей, проверка `NodeID` по CN, защита от replay.
5. Туннели (≥2 ретранслятора), прикладные сообщения `APP_MESSAGE`/`APP_ACK`, автоматическое восстановление при отказе, end-to-end шифрование (X25519 + HKDF-SHA-256 + AES-256-GCM).
6. Масштабирование до N=13, bootstrap-схемы `star` и `ring`, 30+ валидных lookup, инъекции отказов, сырые CSV и графики.

## Проверка защищённого запуска

Для ручного запуска сначала выпустите сертификаты стенда и соберите общий
PEM-файл доверия: `python -m src.security.provision trusted-peers.pem state1 state2 state3`.
`run_network.ps1` делает это автоматически. При запуске из разных рабочих каталогов
укажите путь к этому файлу в `TLS_TRUST_BUNDLE`. Файл содержит открытые сертификаты
и используется только для аутентификации. Bootstrap и маршрутизация DHT по-прежнему
получают адреса из настроек и RPC.

Новые прогоны:

```powershell
python -m pytest -q
python -m scripts.verify_lookups star results/lookups_star_mtls.csv
python -m scripts.verify_lookups ring results/lookups_ring_mtls.csv
```

Этот сценарий запускает 13 независимых экземпляров узла с отдельными TLS-сокетами
в одном процессе. Он проверяет отсутствие цели в таблице самого инициатора перед
каждым запросом. Файлы `*_N13.csv` и прежние графики относятся к старой методике.
Прежние `run_lookups.ps1` и `run_failures.ps1` не используйте для приёмки обновлённой версии.

Для контрольного захвата запустите запись на loopback-интерфейсе Wireshark и
выполните `python -m pytest -q tests/test_node_acceptance.py -k tunnel_delivery`.
Успешный тест подтверждает получение строки `SETI_PCAP_CONTROL_MESSAGE_962FB732`
через два ретранслятора. В захвате проверьте наличие пакетов TLS и отсутствие
байтов этой строки в TCP-полезной нагрузке. Не подключайте журнал ключей TLS.


### Контрольный захват Wireshark

В [results/tunnel-control.pcap](results/tunnel-control.pcap) — 535 пакетов
loopback-стенда с тестовыми портами 47001–47005. Получатель подтвердил доставку
контрольного сообщения через два ретранслятора.

Фильтры отображения Wireshark:

- `tls.handshake.type == 2 && tls.handshake.extensions.supported_version == 0x0304` — 23 пакета Server Hello с TLS 1.3.
- `frame contains "SETI_PCAP_CONTROL_MESSAGE_962FB732"` — 0 пакетов с контрольной строкой.

Захват подтверждает отсутствие контрольной строки в открытом виде в записанном
трафике. Доставку и поведение туннеля проверяет интеграционный тест.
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


## Демонстрационное окно

После установки зависимостей запустите из корня проекта:

```powershell
python scripts/demo.py
```

- **Живой запуск** — интеграционный тест доставки по туннелю и восстановления после отказа ретранслятора или запуск всех тестов.
- **Код** — фрагменты поиска в DHT, проверки NodeID, построения и восстановления туннеля.
- **Замеры** — результаты сохранённых прогонов `star` и `ring`.

Окно использует Tkinter. Запускайте его в графической среде с тем же Python,
в котором установлены зависимости проекта.
## Запуск тестов

```bash
pytest -q
```

Ожидаемый результат: `49 passed`.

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

## Запуск сети (N=13) через скрипты

Схема `star`:
```powershell
.\scripts\run_network.ps1 -N 13 -Scheme star
```

Схема `ring`:
```powershell
.\scripts\run_network.ps1 -N 13 -Scheme ring
```

Скрипт поднимает 13 процессов с разными `STATE_DIR` и портами 7001–7013, ждёт готовности, пишет PID-ы в `scripts/network_pids.txt` и держит сеть до нажатия Enter.

Остановка:
```powershell
.\scripts\stop_network.ps1
```

## Прогон lookup (для проверки невырожденности DHT)

Сеть должна быть запущена. Во второй вкладке:
```powershell
.\scripts\run_lookups.ps1 -N 13 -Count 60
```

Скрипт делает до 60 попыток, отбирает **только те lookup, где цель отсутствует в таблице инициатора**, и останавливается, когда набрано 30 валидных. Результат — `results/lookups.csv`.

## Инъекции отказов

Сеть должна быть запущена. Во второй вкладке:
```powershell
.\scripts\run_failures.ps1 -N 13
```

Скрипт выполняет:
1. 5 остановок хранителя → проверка `FIND_VALUE`;
2. 5 остановок ретранслятора → проверка перестроения туннеля;
3. отключение bootstrap-узла → проверка, что lookup продолжает работать.

Результат — `results/failures.csv`.

## Анализ и графики

```powershell
python scripts\analyze.py
```

Читает `results/lookups_star_N13.csv`, `results/lookups_ring_N13.csv`, `results/failures_star_N13.csv`, печатает статистику (min, median, mean, max, p95) и сохраняет графики в `results/plots/`:
- `lookup_duration_hist.png`
- `lookup_iters_hist.png`
- `recovery_times.png`

## CLI команды

- `help` — список команд
- `id` — полный NodeID узла
- `table` — содержимое таблицы маршрутизации, число записей в DHT-хранилище, активные туннели
- `find <prefix_or_full_id>` — поиск узла по ID или префиксу
- `tunnel <prefix>` — построить туннель до узла
- `msg <prefix> <text>` — отправить сообщение через туннель (end-to-end шифрование)
- `inbox` — локальная история принятых сообщений

## Конфигурация (переменные окружения)

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `STATE_DIR` | `./state` | Каталог для ключей, сертификатов и состояния |
| `PORT` | `7000` | TCP-порт узла |
| `BOOTSTRAP_PEERS` | — | `host:port` через запятую |
| `K_BUCKET_SIZE` | `3` | Размер k-bucket |
| `MAX_FRAME_PAYLOAD` | `65536` | Максимальный размер payload в кадре |
| `NETWORK_TIMEOUT` | `5.0` | Тайм-аут сетевых операций, сек |

## Архитектура

- `src/transport/` — кадрирование, защита от replay.
- `src/identity/` — ключи Ed25519, `NodeID`.
- `src/dht/` — k-bucket, routing table, lookup, RPC, `NodeRecord`, хранилище.
- `src/security/` — генерация X.509 сертификатов, `SSLContext` для TLS 1.3, E2E (X25519 + AES-GCM).
- `src/tunnel/` — туннели, состояния, выбор ретрансляторов.
- `src/app/` — прикладные сообщения (встроены в `main.py`).
- `src/metrics/` — метрики и экспорт (CSV в `results/`).

## Протокол

- Формат кадра: `version(1) | type(1) | flags(2) | request_id(16) | payload_length(4) | payload`.
- Многобайтовые поля — Big-Endian.
- Сериализация payload — CBOR (канонический режим, `canonical=True`).
- Типы сообщений: `PING`, `PONG`, `FIND_NODE_REQUEST/RESPONSE`, `STORE_REQUEST/RESPONSE`, `FIND_VALUE_REQUEST/RESPONSE`, `TUNNEL_BUILD/BUILD_OK/BUILD_FAIL`, `TUNNEL_DATA/ACK/CLOSE`, `APP_MESSAGE/APP_ACK`, `ERROR`.

## Результаты экспериментов

- `results/lookups_star_N13.csv` — 30 валидных lookup, 100% найдено.
- `results/lookups_ring_N13.csv` — 30 валидных lookup, 90% найдено.
- `results/failures_star_N13.csv` — отказы хранителя (5/5), ретранслятора (5/5), bootstrap (1/1).
- `results/plots/` — графики по этим данным.

## Документация

- `docs/ARCHITECTURE.md` — описание архитектуры.
- `docs/PROTOCOL.md` — спецификация протокола.
- `docs/REPORT.md` — пояснительная записка (в работе).
```
