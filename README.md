# 🎧 SteelSeries Sonar Lite & Trimmed GG

Три рабочих способа убрать всё лишнее из **SteelSeries GG 126.0.0** и оставить только **Sonar**:

1. **⚡ Lite Go Host + Original UI (`sonar_host.exe` + `trim_gg.py`)** — **рекомендуемый режим**: в фоне работают всего **2 процесса** (`SteelSeriesSonar.exe` + `sonar_host.exe` без `GGEZ`, `GG`, `Engine`, `Prism`, `Moments` и `Electron`), а по требованию открывается **настоящий оригинальный русский интерфейс Sonar** на 100% ширины окна.
2. **✂️ Trimmed Official GG (`trim_gg.py`)** — официальный GG с вырезанными `Engine`, `Prism`, `Moments`, `Aim Tools`, `Performance Coach`, аккаунтом, боковым меню, рекламой, интернетом (Firewall) и автообновлением.
3. **🌐 Standalone Web UI (`sonar_standalone.py`)** — автономный Python-хост со своей лёгкой веб-панелью (`sonar_ui.html`).

---

## Сравнение на SteelSeries GG 126.0.0

| Параметр | Сток GG 126 | ✂️ Trimmed GG (без `Engine`/`Prism`) | ⚡ **Go Host + Original UI** | 🌐 Standalone Web UI |
| :--- | :--- | :--- | :--- | :--- |
| **Процессы в фоне** | 13 | 3 (`Sonar`, `GGEZ`, `GG`) | **2 (`Sonar`, `sonar_host.exe`)** | 2 (`Sonar`, Python-хост) |
| **RAM в фоне (WorkingSet)** | **1,482.5 МБ** | 390 МБ | **~185–214 МБ** (`sonar_host` ~14 МБ) | ~240.7 МБ |
| **RAM в фоне (Private)** | — | **141 МБ** | **~113–140 МБ** | — |
| **Интерфейс** | Полный GG + реклама | Оригинальный Sonar (весь экран) | **Оригинальный Sonar по требованию** | Локальная веб-панель |
| **Боковое меню / Учётная запись / `InAppToast`** | Есть | **Вырезаны** | **Вырезаны** | Нет |
| **Интернет и автообновление** | Активны | **Заблокированы (Firewall + служба)** | **Заблокированы** (заглушки + Firewall) | Заглушены локально |
| **Аккаунт SteelSeries** | Требуется | **Не требуется** | **Не требуется** | **Не требуется** |

---

## ⚡ Режим 1 (рекомендуемый): Lite Go Host + Original UI

Лёгкий нативный хост на Go (`host/main.go`, чистая стандартная библиотека — без Python, `websockets` и `openssl`):

- Сам генерирует самоподписанный TLS-сертификат с `CN=SteelSeries ApS` (принимается `SteelSeriesGGClient.exe`).
- Своя минимальная реализация WebSocket (RFC 6455) для `/sock` и `/ws`.
- Стримит локализацию (`ru_RU.json`) прямо с диска (`C:\Program Files\SteelSeries\GG\localization\`), не держа её в RAM.
- При закрытии окна полностью выгружает все процессы Electron.

### Быстрый старт
1. **Один раз** примените патчи `app.asar` через **`Apply_Trimmed_GG.bat`** *(UAC)* — это убирает вход, боковое меню, «Учётную запись», «Выход», рекламу, ожидание `Engine`/`Prism`, перезапуск `GGEZ`, интернет и автообновление.
2. Запускайте **`Start_Sonar_Host.bat`**:
   - если хост ещё не запущен — остановит GG и поднимет `sonar_host.exe` + `SteelSeriesSonar.exe` + оригинальный UI;
   - если хост уже работает — мгновенно откроет окно Sonar **без UAC**.
3. Для полной остановки — **`Stop_Sonar_Host.bat`**.

### Сборка из исходников
```powershell
cd host
go build -ldflags "-H windowsgui -s -w" -o ..\sonar_host.exe .
```

### Автозапуск в фоне (без открытия окна)
```powershell
powershell -ExecutionPolicy Bypass -File .\Setup_Host.ps1 enable-autorun
powershell -ExecutionPolicy Bypass -File .\Setup_Host.ps1 status
powershell -ExecutionPolicy Bypass -File .\Setup_Host.ps1 restore-gg-autorun
```
*(Чтобы отключить автозапуск стокового `SteelSeriesGG` в `HKLM\...\StartupApproved\Run`, выполните `enable-autorun` из PowerShell от имени администратора.)*

---

## ✂️ Режим 2: Trimmed Official GG (`trim_gg.py`)

- **`Apply_Trimmed_GG.bat`** *(запрашивает UAC)* — останавливает GG, создаёт заводские бэкапы (`ggez.db.factory.bak`, `app.asar.factory.bak`), применяет оптимизации и запускает чистый полноэкранный Sonar:
  - `ggez.db` *(таблица `sub_apps` в `database.db` не трогается)*: отключает `moments`, `threeDAT`, `performanceCoach` и (с `--disable-engine`) `engine` + `prism`, выключает `enableAutomaticGameScanning`, оставляет `side_nav = [sonar]`.
  - `app.asar` *(точный in-place патч той же длины байт-в-байт, без перепаковки)*:
    - `render/index.js` *(17 правил)*: скрывает лишние пункты и левую панель, перенаправляет `/home`, `news/*`, `giveaways/*`, `*` на `Sonar`, снимает стену входа (`getIsLoggedIn = true`, `getIsLoginSkipped = false`), скрывает «Учётную запись» и «Выход» в настройках, отключает загрузку и показ рекламы `InAppToast`.
    - `render/285.js` *(2 правила)*: дубликат селекторов входа (убирает стартовый редирект на `/login` в режиме `sonar_host.exe`).
    - `render/879.js` *(3 правила)*: убирает ожидания `EngineStarted`, `DeviceScan` и `FETCH_DEVICES` при отключённом `engine`.
    - `main/index.js` *(1 правило)*: отключает проверку `tasklist` для `SteelSeriesEngine.exe`, чтобы клиент не пытался перезапустить `SteelSeriesGGEZ.exe`.
  - **Windows Firewall**:
    - группа `SteelSeries-GG-Offline` — исходящая блокировка для 16 основных/модульных `.exe` (локальный обмен по `127.0.0.1` не затрагивается);
    - группа `SteelSeries-GG-NoUpdates` — блокировка 2 `.exe` из `updateService\` + перевод службы `SteelSeriesGGUpdateServiceProxy` в `Disabled` *(включено по умолчанию, отключается флагом `--keep-updates`)*.
- **`Restore_Stock_GG.bat`** *(запрашивает UAC)* — откатывает `ggez.db`, `database.db` (если есть бэкап), `app.asar`, возвращает службу обновлений в `Manual` и удаляет все правила брандмауэра.
- **CLI:**
  ```powershell
  python trim_gg.py --status
  python trim_gg.py --apply --disable-engine --block-network              # полный минимум + оффлайн + без автообновления
  python trim_gg.py --apply --disable-engine --block-network --keep-updates
  python trim_gg.py --apply --keep-sidebar                               # оставить узкую панель с иконкой настроек
  python trim_gg.py --apply --unlink-account                             # + локальный гость в database.db
  python trim_gg.py --disable-updates / --enable-updates
  python trim_gg.py --block-network / --unblock-network
  python trim_gg.py --restore
  ```

---

## 🌐 Режим 3: Standalone Web UI (`sonar_standalone.py`)

- **`Start_Sonar_Standalone.bat`** — останавливает GG, поднимает локальный Python HTTPS+WSS хост для `SteelSeriesSonar.exe` и открывает веб-панель (`sonar_ui.html`, через Edge `--app` без Electron).
- **`Open_Sonar_UI.bat`** — открывает веб-панель (`http://127.0.0.1:47319`).
- **`Stop_Sonar_Standalone.bat`** — останавливает хост и `SteelSeriesSonar.exe`.
- **Автозапуск:** `powershell -ExecutionPolicy Bypass -File .\Setup_Standalone.ps1 enable-autorun`

---

## 📄 Состав проекта

| Файл | Назначение |
| :--- | :--- |
| `host/main.go`, `host/go.mod` | Исходники лёгкого нативного хоста на Go (`sonar_host.exe`) |
| `Start_Sonar_Host.bat` | Запуск `sonar_host.exe` и оригинального UI Sonar |
| `Stop_Sonar_Host.bat` | Чистая остановка `sonar_host.exe` и `SteelSeriesSonar.exe` |
| `Setup_Host.ps1` | Управление автозапуском `sonar_host.exe -no-ui -kill-gg` |
| `trim_gg.py` | Патчер `ggez.db`, `app.asar`, Firewall и службы автообновлений |
| `Apply_Trimmed_GG.bat` | Применить Trimmed GG и все патчи `app.asar` |
| `Restore_Stock_GG.bat` | Полный откат к заводскому SteelSeries GG |
| `sonar_standalone.py` | Python-хост для `SteelSeriesSonar.exe` и сервер веб-панели |
| `sonar_ui.html` | Лёгкий веб-интерфейс управления Sonar |
| `Start_Sonar_Standalone.bat` / `Open_Sonar_UI.bat` / `Stop_Sonar_Standalone.bat` | Управление Standalone Web UI |
| `Setup_Standalone.ps1` | Управление автозапуском Standalone Web UI |

---

## 📄 License
This project is licensed under the [MIT License](LICENSE).
*Disclaimer: This project is an independent optimization tool and is not affiliated with, endorsed by, or associated with SteelSeries ApS.*
