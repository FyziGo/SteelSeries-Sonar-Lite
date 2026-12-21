# 🎧 SteelSeries Sonar Standalone & Trimmed GG

Два рабочих способа убрать всё лишнее из **SteelSeries GG 126.0.0** и оставить только **Sonar**:

1. **✂️ Trimmed Official GG (`trim_gg.py`)** — официальный интерфейс Sonar на 100% ширины окна: без бокового меню, без `Moments`, `Aim Tools`, `Giveaways`, `Новости` и `Performance Coach`. **Аккаунт SteelSeries не требуется**: стена входа снята патчем селекторов в `app.asar` (см. ниже), локальный гость пишется флагом `--unlink-account`.
2. **⭐ Standalone Web UI (`sonar_standalone.py`)** — запуск `SteelSeriesSonar.exe` напрямую без `SteelSeriesGGEZ`, `SteelSeriesGG`, `Engine`, `Prism`, `Moments` и `Electron` (~240 МБ RAM), со своей лёгкой локальной веб-панелью (`sonar_ui.html`).

---

## Сравнение на SteelSeries GG 126.0.0

| Параметр | Сток GG 126 | ✂️ Trimmed GG (`trim_gg.py`) | ⭐ Standalone (`sonar_standalone.py`) |
| :--- | :--- | :--- | :--- |
| **Процессы в фоне** | 13 | 5 (`Sonar`, `GGEZ`, `GG`, `Engine`, `Prism`) | **1 (`SteelSeriesSonar.exe`)** + Python-хост |
| **RAM в фоне** | **1,482.5 МБ** | ~495 МБ (без Electron) | **~240.7 МБ** (`Sonar` ~202 МБ + хост ~39 МБ) |
| **Боковое меню / лишние вкладки** | 6 пунктов + реклама | **Полностью скрыты (чистый Sonar)** | Нет |
| **`Moments` / `3DAT` / `Performance Coach`** | Установлены/активны | **Отключены** | **Не запускаются** |
| **Аккаунт SteelSeries** | Требуется | **Не требуется** (патч селекторов + локальный гость) | Не требуется для локального API Sonar |

---

## ✂️ Режим 1: Trimmed Official GG

- **`Apply_Trimmed_GG.bat`** *(запрашивает UAC)* — останавливает GG, создаёт бэкапы (`ggez.db.factory.bak`, `app.asar.factory.bak`), применяет урезку и запускает чистый полноэкранный Sonar:
  - `ggez.db` *(файл `database.db` и его `sub_apps` не трогаются)*: отключает `moments`, `threeDAT`, `performanceCoach`, выключает `enableAutomaticGameScanning`, оставляет `side_nav = [sonar]`. `engine` остаётся включённым в фоне, потому что в GG 126.0.0 `SteelSeriesGGClient.exe` ждёт его сигнал `READY` на этапе `EngineStarted` (иначе окно висит на вечной загрузке).
  - `app.asar` *(точный in-place патч той же длины байт-в-байт, без перепаковки)*: скрывает `Engine`, `Moments`, `Aim Tools`, `Giveaways`, `Новости`, полностью убирает левую панель и перенаправляет `/home`, `news/*`, `giveaways/*` и `*` сразу на `Sonar`. Плюс снимает стену входа: селектор `getIsLoggedIn` всегда возвращает `true`, а `getIsLoginSkipped` — всегда `false` (иначе Sonar показывает гостевой сплэш вместо микшера).
- **`Restore_Stock_GG.bat`** *(запрашивает UAC)* — полностью откатывает `ggez.db`, `database.db` (если есть бэкап) и `app.asar` к заводскому состоянию.
- **CLI:**
  ```powershell
  python trim_gg.py --status
  python trim_gg.py --apply --keep-sidebar   # оставить узкую панель с иконкой настроек
  python trim_gg.py --apply --unlink-account # + локальный гость вместо аккаунта (нужен админский терминал)
  python trim_gg.py --restore
  ```

---

## ⭐ Режим 2: Standalone Web UI

- **`Start_Sonar_Standalone.bat`** — останавливает GG, поднимает локальный HTTPS+WSS хост для `SteelSeriesSonar.exe` и открывает лёгкую веб-панель управления (`sonar_ui.html`, через Edge `--app` без Electron).
- **`Open_Sonar_UI.bat`** — мгновенно открывает веб-панель (`http://127.0.0.1:47319`).
- **`Stop_Sonar_Standalone.bat`** — чисто останавливает хост и `SteelSeriesSonar.exe`.
- **Возможности веб-панели:**
  - **Микшер**: Master / Game / Chat / Media / Aux / Mic, mute, ChatMix, Classic / Streamer
  - **Микрофон**: ClearCast AI, Noise Reduction, Impact Noise Reduction, Volume Stabilizer, Noise Gate, Auto Noise Gate, Acoustic Echo Canceling, 14 пресетов, 10-полосный EQ, тест записи
  - **Каналы (Game / Chat / Media / Aux)**: поиск по пресетам, 10-полосный EQ с кривой АЧХ, Bass/Treble/Voice Clarity, Smart Volume, Spatial Audio, Reverb
  - **Устройства**: переключение устройств вывода/ввода, Link All, Fallback
- **Автозапуск (по желанию):**
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\Setup_Standalone.ps1 enable-autorun
  powershell -ExecutionPolicy Bypass -File .\Setup_Standalone.ps1 status
  powershell -ExecutionPolicy Bypass -File .\Setup_Standalone.ps1 restore-gg-autorun
  ```

---

## 📄 Состав проекта

| Файл | Назначение |
| :--- | :--- |
| `trim_gg.py` | Безопасный патчер `ggez.db` + `app.asar` для Trimmed Official GG |
| `Apply_Trimmed_GG.bat` | Применить Trimmed GG и запустить чистый Sonar |
| `Restore_Stock_GG.bat` | Полный откат к заводскому SteelSeries GG |
| `sonar_standalone.py` | Автономный хост для `SteelSeriesSonar.exe` и сервер веб-панели |
| `sonar_ui.html` | Лёгкий интерфейс управления Sonar (микшер, микрофон, EQ, устройства) |
| `Start_Sonar_Standalone.bat` | Запуск автономного Sonar с веб-панелью |
| `Open_Sonar_UI.bat` | Открыть веб-панель |
| `Stop_Sonar_Standalone.bat` | Остановить автономный Sonar |
| `Setup_Standalone.ps1` | Управление автозапуском Standalone-режима |

---

## 📄 License
This project is licensed under the [MIT License](LICENSE).
*Disclaimer: This project is an independent optimization tool and is not affiliated with, endorsed by, or associated with SteelSeries ApS.*
