
# USERGUIDE — руководство пользователя

## 1. Что это

Учебный прототип децентрализованной оверлейной P2P-сети на основе Kademlia DHT. Узлы находят друг друга без центрального каталога, обмениваются подписанными адресными записями, строят многопереходные туннели и передают прикладные сообщения с end-to-end шифрованием.

## 2. Требования

- Python 3.11+
- Windows / Linux / macOS
- PowerShell (для скриптов на Windows) или bash (для Linux/macOS)

## 3. Установка

```powershell
cd C:\Users\user\PycharmProjects\kursach
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

## 4. Быстрая проверка

```powershell
pytest -q
```

Ожидаемо: `43 passed`.

## 5. Запуск одного узла

```powershell
$env:STATE_DIR="state1"; $env:PORT="7001"; python -m src.main
```

Узел сгенерирует ключи и сертификаты в `state1/`, поднимет TLS 1.3 сервер на порту 7001 и запустит CLI.

## 6. Запуск сети из 3 узлов

Терминал 1 (bootstrap):
```powershell
$env:STATE_DIR="state1"; $env:PORT="7001"; python -m src.main
```

Терминал 2:
```powershell
$env:STATE_DIR="state2"; $env:PORT="7002"; $env:BOOTSTRAP_PEERS="127.0.0.1:7001"; python -m src.main
```

Терминал 3:
```powershell
$env:STATE_DIR="state3"; $env:PORT="7003"; $env:BOOTSTRAP_PEERS="127.0.0.1:7001"; python -m src.main
```

## 7. Запуск сети из 13 узлов (N=13)

Одной командой:
```powershell
.\scripts\run_network.ps1 -N 13 -Scheme star
```

Схема `ring`:
```powershell
.\scripts\run_network.ps1 -N 13 -Scheme ring
```

Скрипт поднимает 13 процессов, ждёт готовности портов 7001–7013, пишет PID-ы в `scripts/network_pids.txt` и держит сеть до нажатия Enter.

Остановка:
```powershell
.\scripts\stop_network.ps1
```

Если что-то зависло:
```powershell
taskkill /F /IM python.exe
```

## 8. Команды CLI

В каждом терминале узла доступны команды:

| Команда | Что делает |
|---|---|
| `help` | Список команд |
| `id` | Полный NodeID узла |
| `table` | Routing table, storage, tunnels |
| `find <prefix>` | Поиск узла по ID или префиксу |
| `tunnel <prefix>` | Построить туннель до узла |
| `msg <prefix> <text>` | Отправить сообщение через туннель |
| `inbox` | Локальная история принятых сообщений |

## 9. Пример: отправить сообщение через туннель

1. Узнай NodeID узла-получателя:
   ```powershell
   # В терминале узла C введи:
   id
   ```
   Скопируй первые 8 символов (префикс).

2. В терминале узла A введи:
   ```powershell
   msg <префикс_C> привет
   ```
   Ожидаемо: `message ... sent: True`.

3. В терминале узла C введи:
   ```powershell
   inbox
   ```
   Ожидаемо: сообщение `привет` в списке.

## 10. Пример: построить туннель без отправки

```powershell
tunnel <префикс_C>
```

Ожидаемо: `built tunnel <id> via ['<relay1>', '<relay2>']`.

## 11. Пример: проверить таблицу маршрутизации

```powershell
table
```

Покажет:
- число контактов в routing table;
- содержимое непустых bucket'ов;
- число записей в DHT-хранилище;
- список активных туннелей.

## 12. Прогон lookup (для проверки DHT)

Сеть должна быть запущена. Во второй вкладке:
```powershell
.\scripts\run_lookups.ps1 -N 13 -Count 60
```

Скрипт сделает до 60 попыток, отберёт только те lookup, где цель отсутствует в таблице инициатора, и остановится, когда наберёт 30 валидных. Результат — `results/lookups.csv`.

## 13. Инъекции отказов

Сеть должна быть запущена. Во второй вкладке:
```powershell
.\scripts\run_failures.ps1 -N 13
```

Проверит:
- 5 остановок хранителя → запись находится;
- 5 остановок ретранслятора → туннель перестраивается;
- отключение bootstrap → lookup продолжает работать.

Результат — `results/failures.csv`.

## 14. Анализ и графики

```powershell
python scripts\analyze.py
```

Печатает статистику и сохраняет графики в `results/plots/`:
- `lookup_duration_hist.png`
- `lookup_iters_hist.png`
- `recovery_times.png`

## 15. Конфигурация

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `STATE_DIR` | `./state` | Каталог для ключей и сертификатов |
| `PORT` | `7000` | TCP-порт узла |
| `BOOTSTRAP_PEERS` | — | `host:port` через запятую |
| `K_BUCKET_SIZE` | `3` | Размер k-bucket |
| `MAX_FRAME_PAYLOAD` | `65536` | Максимальный payload в кадре |
| `NETWORK_TIMEOUT` | `5.0` | Тайм-аут сетевых операций, сек |

## 16. Диагностика проблем

**`ModuleNotFoundError`** — не активирован venv. Выполни `.venv\Scripts\activate`.

**`TLS Certificate NodeID mismatch`** — узел пытается подключиться к другому `NodeID`, чем ожидает. Проверь, что `BOOTSTRAP_PEERS` указывает на живой узел с правильным `NodeID`.

**`REPLAY DETECTED`** — пришёл кадр с уже использованным `request_id`. Это нормально: `ReplayWindow` защищает от повтора. Если сообщение не доставлено, проверь, что отправитель генерирует новый `request_id`.

**`bootstrap failed: 0 bytes`** — узел не может установить TLS-соединение. Проверь, что bootstrap-узел запущен и сертификаты совпадают.

**Порты 70001 вместо 7001** — старая версия `run_network.ps1`. Замени на актуальную.

**Кракозябры в выводе скрипта** — PowerShell 5.1 не читает UTF-8 без BOM. Используй скрипты с английскими сообщениями (актуальные версии).

## 17. Остановка всего

```powershell
.\scripts\stop_network.ps1
```

Если не сработало:
```powershell
taskkill /F /IM python.exe
```

## 18. Где лежат результаты

- `results/lookups_star_N13.csv` — lookup для star-схемы.
- `results/lookups_ring_N13.csv` — lookup для ring-схемы.
- `results/failures_star_N13.csv` — отказы.
- `results/plots/` — графики.
- `scripts/network_pids.txt` — PID-ы запущенных узлов.
```