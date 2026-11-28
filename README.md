
# Защищённая оверлейная P2P-сеть (Kademlia-lite)

## Статус
Этапы 1–2: Транспорт и Поиск узлов.

## Требования
- Python 3.11+
- Windows / Linux / macOS

## Установка
```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## Запуск тестов
```bash
pytest -q
```
Ожидаемый результат: `14 passed`.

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

## CLI команды
- `help` — список команд
- `id` — полный NodeID узла
- `table` — содержимое таблицы маршрутизации
- `find <prefix_or_full_id>` — поиск узла по ID или префиксу

## Конфигурация (переменные окружения)
| Переменная | По умолчанию | Назначение |
|---|---|---|
| `STATE_DIR` | `./state` | Каталог для хранения ключей и состояния |
| `PORT` | `7000` | TCP-порт узла |
| `BOOTSTRAP_PEERS` | — | `host:port` через запятую для первичного подключения |
| `K_BUCKET_SIZE` | `3` | Размер k-bucket |
| `MAX_FRAME_PAYLOAD` | `65536` | Максимальный размер payload в кадре |
```