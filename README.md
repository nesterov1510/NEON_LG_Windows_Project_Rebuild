# NEON — LG webOS + VPN Hotspot

Unofficial Windows desktop utility for `lennylxx/lg-geolock-bypass`. Includes a modern dark-glass sidebar UI, real TV command output, saved OpenVPN profile shortcuts (certificate/key and `auth-user-pass`), and direct Windows Wi-Fi Hotspot + ICS controls.

## Windows 8.1 + Windows 10/11 — Modern Desktop Installer (`app_legacy.py`)

The `app_legacy.py` edition is built with **PyQt5** specifically for **Windows 8.1**, and also runs smoothly on **Windows 10 and Windows 11** (without requiring WebView2). It includes:
- Modern dark-glass sidebar navigation with subtle animated Matrix backdrop toggle (`Matrix Backdrop`), rounded pill switches, KPI telemetry cards, syntax-colored live terminal, animated connection scanner, custom multi-size Win32 application icon, and instant **RU / EN** language switcher.
- Full LG webOS SSH control (`9922`), **webOS 26** `/media/developer/temp` toggle, automatic NVRAM backup value display on Read, and TV reboot.
- Background OpenVPN runner with **username/password (`auth-user-pass`) support** (temporary credentials wiped immediately after connect/fail/stop) and **emergency leak protection** (stops hotspot & ICS automatically if the OpenVPN tunnel drops unexpectedly).
- Dual-mode Wi-Fi Hotspot engine: uses **Windows Hosted Network (`netsh wlan`)** on Windows 8.1 / compatible drivers, and automatically falls back to **Windows Mobile Hotspot (WinRT)** on Windows 10/11 adapters that dropped Hosted Network support.
- Built-in **Diagnostics** tab checking OS/build, Administrator UAC status, OpenVPN binary, Wi-Fi hotspot capability, and live adapter ICS states.
- Full **NSIS Windows Installer** (`NEON_Setup_Win81_10_11.exe`) creating Desktop & Start Menu shortcuts, Add/Remove Programs registration, and a complete uninstaller that removes all program files, shortcuts, registry entries, and `%APPDATA%\NEON` data.

Push changes to GitHub (or open **Actions → Build Windows 8.1 / 10 / 11 Installer → Run workflow**) and download **NEON-Windows-Installer** (`NEON_Setup_Win81_10_11.exe`), or **NeonLGControl-Windows81-Portable** for the portable folder build.

The modern WebView2 edition (`app.py` + `ui.html`) is also maintained for Windows 10/11 via **Actions → Build Windows app**.

## Linux / Ubuntu — AppImage (`app_linux.py`)

NEON runs on Linux/Ubuntu as a self-contained **AppImage** (no install needed — just `chmod +x` and run). The Linux launcher uses the same WebView UI as Windows.

- **Works on Linux:** Samsung Tizen install/launch (SDB over TCP), Android TV/приставки — установка APK по ADB (движок встроен, `adb` в системе не нужен; сопряжение на Android 11+ требует `sudo apt install adb`), Alem TV app generation and install, TV SSH control, all UI features.
- **Windows-only on Linux:** VPN/Hotspot/ICS controls (OpenVPN engine, `netsh`, WinRT) report a friendly "available in the Windows build" error — use the Windows build for VPN features.

**System runtime (once):** the AppImage bundles Python, all Python packages, PyGObject and
the GTK/WebKit typelibs, but the GTK 3 / WebKit2GTK shared libraries come from the distro:

```bash
sudo apt install libgtk-3-0t64 libwebkit2gtk-4.1-0     # Ubuntu 24.04 / 26.04
sudo apt install libgtk-3-0 libwebkit2gtk-4.1-0        # Ubuntu 22.04, Debian 12+
```

**Run and verify:**

```bash
chmod +x NeonLGControl.AppImage
./NeonLGControl.AppImage                # normal start
./NeonLGControl.AppImage --self-check   # what is present / what is missing + exact apt command
./NeonLGControl.AppImage --software-render   # blank/black window on NVIDIA + Wayland
```

**Build locally:**

```bash
./scripts/build_appimage.sh             # → dist/NeonLGControl.AppImage (build_linux.sh still works)
./scripts/build_appimage.sh --strict-check   # fail unless the packaged AppImage passes --self-check
./run_linux.sh                          # run from source instead (system python3 + PyGObject)
```

**Build via GitHub Actions:** open **Actions → Build Linux AppImage → Run workflow** and download the **NeonLGControl-Linux-AppImage** artifact.

Full instructions, dependency table and troubleshooting (blank window, missing WebKit, Wayland, GTK4-only distros): **[docs/linux.md](docs/linux.md)**.

**Alem TV на LG и Samsung:** для смены аккаунта откройте в приложении на ТВ **Настройки → Выйти из аккаунта → Да, выйти**. Клиент отвяжет терминал у оператора и откроет форму входа; выбранный портал сохранится. При ошибке отвязки привязка на ТВ не стирается — выход можно повторить.

**Persistent login:** the WebView profile (cookies, localStorage) is stored in `~/.local/share/NEON_LG_Windows_Project` (or `$XDG_DATA_HOME/NEON_LG_Windows_Project`), so the Alem TV terminal MAC and session survive exit and relaunch — you only enter login/password once.

## OpenVPN integration

NEON runs `openvpn.exe` as a hidden background process and displays its live log/status in the NEON terminal; it does **not** open the OpenVPN GUI. Both certificate/key `.ovpn` profiles and `auth-user-pass` profiles are supported. Browse to `.ovpn` files; their paths are remembered in `%APPDATA%\NEON\profiles.json` and non-secret app preferences in `%APPDATA%\NEON\settings.json`. VPN and TV passwords are never saved to disk.

**One-time Windows dependency:** OpenVPN Community must be installed once to provide `openvpn.exe` and the TAP/Wintun network driver. The driver is a Windows system component that needs administrator installation.

## VPN hotspot on Windows 8.1 & Windows 10/11

1. Install OpenVPN Community once, then run NEON as administrator. In **VPN HOTSPOT**, browse to an `.ovpn` profile (if `auth-user-pass` is present, enter your VPN username/password).
2. Press **Connect VPN**. Wait for **Initialization Sequence Completed** in the live terminal before starting the hotspot.
3. Enter the hotspot SSID and password, then press **Start VPN Hotspot**. NEON automatically selects Hosted Network (Win 8.1) or Mobile Hotspot (Win 10/11), detects the connected VPN and hotspot virtual adapters, and configures ICS routing.
4. If adapter detection fails, use **Refresh Adapters**, choose the VPN/public and hotspot/private adapters manually, and click **Route VPN → Hotspot**. Always test a client's public IP/DNS to confirm VPN egress.

For ordinary internet over Ethernet without NEON VPN, disconnect Conf and choose **Share internet without VPN** (WebView: **Share without Conf**). The computer needs one connected physical Wi-Fi/Ethernet internet uplink and a separate Ethernet port for the client; set the client to DHCP. NEON refuses to replace an existing ICS session in this mode. Other VPN software can affect routing; verify the client's public IP and DNS. This mode is not VPN protected.

For simultaneous Ethernet and Wi-Fi, use **Ethernet + hotspot via VPN** or **Ethernet + hotspot without VPN**. This experimental mode requires a Wi-Fi driver reporting Hosted Network support; it does not use Windows Mobile Hotspot. It attempts to configure Windows ICS with both private adapters and verifies the reported configuration. Some Windows versions, drivers, VPN adapters, or bridge configurations may reject this setup. Stop existing sharing first. Stopping either output stops both. Test internet, public IP and DNS separately on both clients; changing DNS may require stopping and restarting combined sharing. This mode has not been verified on physical Windows hardware.

NEON stops the hosted network/mobile hotspot and its own ICS route on normal exit, disconnect, or unexpected tunnel exit. **This is not a guaranteed OS-level kill switch:** a system crash, forced kill, or driver/provider change can still bypass routing. Test with a non-sensitive device first.

## TV regions

The UI lists United States `22282`, CIS/SNG `3642` (requested; **not verified by upstream**), EU/KR group `19461`, and other codes. Upstream lists US `22282` as fully verified; compatibility varies by TV model/firmware. Region writes modify NVRAM and can affect features/apps. Always run **Read Current** first and proceed at your own risk.

`change_region.sh` and `UPSTREAM-LICENSE` come from upstream. NEON is independent and unaffiliated with LG or OpenVPN.

### Пульт LG webOS
На странице LG введите IP телевизора и нажмите «Подключить» в карточке пульта. Компьютер и ТВ должны быть в одной локальной сети; при первом подключении разрешите запрос на телевизоре. Пульт работает отдельно от SSH и не требует Developer Mode. Ключ сопряжения сохраняется в пользовательской папке NEON: не передавайте файл `lg_remote_keys.json` другим людям. Соединение использует локальный webOS WebSocket без шифрования, поэтому применяйте его только в доверенной сети. Для включения выключенного телевизора пульт не предназначен. Поддержка отдельных кнопок зависит от модели и открытого приложения.

### MSB Callback на телевизорах
Раздел MSB Callback в NEON устанавливает отдельное приложение на LG (через Developer Mode и SSH) или Samsung (через Developer Mode, SDB и подпись). После установки контакты и два QR-кода хранятся внутри приложения и доступны без интернета. Для открытия сайта после сканирования телефон должен иметь интернет; контактная карточка доступна офлайн. Для установки нужны локальное сетевое соединение и, при необходимости получения сертификата Samsung, доступ к интернету.

### Установка приложения из файла
На странице LG нажмите **«Выбрать IPK и установить»** после подключения к Developer Mode по SSH. Выбранный IPK загружается на ТВ и устанавливается без изменения подписи; NEON не подписывает LG IPK. На странице Samsung укажите IP ТВ и нажмите **«Выбрать WGT и установить»**. NEON проверяет WGT с Tizen web-манифестом, использует сохранённый сертификат Samsung для этого ТВ или предлагает вход в Samsung Account, затем переподписывает и отправляет пакет через SDB. Оригинальный файл на компьютере не изменяется. Только используйте доверенные файлы: подпись NEON не делает чужой код безопасным. На телевизоре должен быть включён Developer Mode, для Samsung — указан IP компьютера и выполнена перезагрузка. Установка стороннего приложения может обновить приложение с тем же ID, а замена подписи автора может привести к отказу ТВ; NEON не удаляет установленные приложения автоматически. Совместимость, привилегии и запуск зависят от пакета, сертификата и модели ТВ. Физическая проверка требуется. Поддерживаются файлы до 128 МБ, WGT — только веб-приложения Tizen, не TPK и не другие форматы.

### Hisense (VIDAA) и Hisense на Android TV
У Hisense две разные платформы, и способ установки зависит от неё. Вкладка **HISENSE VIDAA** работает с VIDAA: сопряжение по PIN (MQTT `:36669`), пульт, установка веб-плиток (Belet, Alem TV, MSB Callback) и локальный установщик в Браузере ТВ через мост `vidaahub.com`. Кнопка **«Подобрать способ установки»** опрашивает ТВ и показывает, какие каналы доступны именно на нём: плитка по MQTT, установка из Браузера ТВ или закладка. Если прошивка 2026 года блокирует установку (`client request permission check error`), рабочий вариант — закладка на LAN-страницу или внешняя приставка. **APK на VIDAA не ставится**: только на моделях с Google TV/Android TV, для них используйте вкладку ANDROID TV · ADB. Полная инструкция, таблица прошивок и ошибок: [docs/hisense-vidaa.md](docs/hisense-vidaa.md). Root на VIDAA (обзор цепочек по SoC/прошивкам, риски, откат): [docs/vidaa-root.md](docs/vidaa-root.md).

### Android TV: установка APK по ADB
Вкладка **ANDROID TV · ADB** (есть и в WebView2‑сборке, и в PyQt‑установщике для Windows 8.1/10/11, и в Linux AppImage) ставит `.apk` на Android TV, Google TV и Android‑приставки по локальной сети, без `adb` на компьютере: NEON сам говорит по протоколу ADB (порт 5555, RSA‑ключ, `pm install`). На телевизоре включите «Для разработчиков → Отладка по USB / по сети» и подтвердите запрос пультом — ключ сохраняется, поэтому спрашивает только один раз. Дальше: выбор APK, установка (в том числе «установить и открыть»), список установленных приложений, запуск, удаление, перезагрузка ТВ и произвольная команда `adb shell`. На Android 11+ и Google TV с «Отладкой по Wi‑Fi» сначала выполняется сопряжение по коду с экрана ТВ (для этого шага нужен официальный `adb`: `sudo apt install adb`). Кнопка **⌕ SCAN** находит в сети все устройства с открытым портом 5555. Полные инструкции, ограничения (split‑APK, `.xapk`) и таблица ошибок — в [docs/android-tv.md](docs/android-tv.md).

### Belet Samsung: клиент для телевизоров Samsung
Отдельный веб-клиент Tizen находится в `belet_samsung_native/`: вход по SMS-коду или QR, обновление сессии, главная со строками и баннером, разделы каталога, поиск с экранной клавиатурой, карточка фильма с сезонами и сериями, избранное, профиль с подпиской, плеер HLS с перемоткой и записью прогресса просмотра. Сценарии воспроизведены по декомпилированному Android-приложению Belet 4.3.3 и сверены с запросами сайта `belet.tm`.

Для установки в NEON выберите **«Установить Belet Samsung · Новый клиент»**: пакет `BeletFilm1` включён в сборку и подписывается сертификатом для вашего ТВ. Обычное приложение Belet (`BeletTV001`) не заменяется. Архитектура, список API-хостов, управление пультом, сборка и тесты описаны в `belet_samsung_native/README.md`. Логика клиента покрыта автоматическими тестами на моделируемом сервере; запуск и воспроизведение на физическом телевизоре ещё не подтверждены.

### Belet LG webOS: новый клиент для телевизоров LG
Тот же клиент (вход по коду и QR, главная, каталог, поиск, карточка фильма с сериями, избранное, профиль, плеер HLS), упакованный для LG в пакет `tm.belet.neonclient`. Код приложения не дублируется: IPK собирается из исходников `belet_samsung_native/` плюс webOS-надстройка `belet_lg_client/webos-shim.js` (модель телевизора из `PalmSystem.deviceInfo` и Luna `com.webos.service.tv.systeminfo`, фокус под курсором Magic Remote, выход по запросу клиента). На LG плеер идёт по цепочке hls.js (MSE) → `<video>`; привилегия `avplay` там не используется. Озвучка и субтитры показываются отдельными вертикальными карточками; русский выбирается автоматически, если объявлен в потоке. HLS cues выводятся собственным overlay и на Samsung, и на LG, без зависимости от нативного text-track renderer. Файлы клиента упаковываются из общих исходников (в `index.html` добавляется тег `webos-shim.js`): после входа LG регистрируется с моделью LG и webOS через службу на ТВ. Надстройка эмулирует платформенные API Tizen (`webapis.productinfo`, `tizen.systeminfo` / `tvinputdevice` / `application`). Версия Samsung WGT — `0.6.14`, а LG IPK — `0.6.24` (webOS ставит обновление только при большей версии), прежняя обёртка сайта `tm.belet.webos` не заменяется.

В NEON: подключитесь к LG по SSH (Developer Mode) и в разделе Belet нажмите **«УСТАНОВИТЬ НОВЫЙ КЛИЕНТ (LG)»** — IPK из `lg-belet/BeletLgClient-webOS-unsigned.ipk` загрузится и установится через `com.webos.appInstallService`; кнопки LAUNCH и REMOVE работают с `tm.belet.neonclient`. Вручную: `python scripts/build_belet_lg_client.py` и `ares-install -d <device> lg-belet/BeletLgClient-webOS-unsigned.ipk`. Подробности и тесты — в `belet_lg_client/README.md`.

В разделе LG есть **«Установить / запустить продление DevMode»** и проверка state/log: сервис `com.neon.devmode.renewal` выполняет первую попытку сразу и далее проверяет недельный интервал; журнал находится на ТВ в `/media/developer/temp/neon_devmode_renew.log`. Статус `launch-accepted-time-unverified` означает, что webOS принял запрос запуска DevMode, но остаток часов нужно подтвердить в приложении Developer Mode на ТВ.

### Постеры Belet на LG: локальный прокси на телевизоре
Если каталог Belet открывается, а вместо постеров остаётся логотип, дело не в аккаунте: `<img>` на старом webOS не умеет ни ослабить проверку TLS-сертификата сервера картинок, ни убрать заголовок `Referer`, который запрещает хотлинк. Node на телевизоре умеет и то и другое.

Поэтому в тот же пакет `com.neon.clockfix` (версия 1.5.0) входит маленький HTTP-прокси: сервис слушает `127.0.0.1:8899`, отдаёт `/__proxy/<host><path>` (только хосты `*.belet.me`, `*.belet.tm`, `*.beletapis.com`), качает `https` сам — с отключённой проверкой сертификата, без `Referer`, с переходом по редиректам CDN, поддержкой `Range` и заголовком `Access-Control-Allow-Origin: *` (нужен hls.js). Наружу ничего не открыто: только петля внутри телевизора.

Прокси качает не больше четырёх картинок одновременно и держит до 32 МБ свежих постеров в памяти: каталог просит два десятка картинок сразу, и именно этот залп старый телевизор и сервер картинок не выдерживали. Клиент Belet для LG (версия `0.6.18`) это использует: при старте он проверяет `/__ping`, скачивает через прокси одну настоящую картинку и только после этого переключает все постеры на `http://127.0.0.1:8899/__proxy/…`; если сервиса нет или он не может достать картинки, клиент продолжает грузить их напрямую, как раньше. Картинки, которые не загрузились, дополнительно повторяются через прокси. Управление дорожками и отрисовка субтитров находятся в общем `app.js`; надстройка webOS по-прежнему отвечает за прокси изображений.

В NEON: сервис ставится и обновляется кнопкой **«АВТОЗАПУСК ЧАСОВ · УСТАНОВИТЬ»**, а также автоматически при подключении к LG, если его нет или версия на ТВ старее. Клиент Belet переустанавливается кнопкой **«УСТАНОВИТЬ НОВЫЙ КЛИЕНТ (LG)»** — webOS ставит обновление только при большей версии, поэтому она поднята. Проверить прокси вручную с телевизора: `curl -s http://127.0.0.1:8899/__ping` должен вернуть `{"ok":true,...}`.

### Диагностика постеров на LG
Если после обновления клиента постеры всё ещё не появились, откройте каталог и нажмите на пульте **0** (или **INFO**) — клиент покажет панель `NEON diag`: состояние прокси, число картинок, сколько из них упало в логотип, и первые десять адресов с их «сырыми» кандидатами. Повторное нажатие закрывает панель. Тот же отчёт уходит в сервис и пишется на телевизор в `/media/developer/temp/neon_diag.log` (и `/tmp/neon_diag.log`), так что его можно прочитать с ПК одной командой, не фотографируя экран.

### Часы LG: верное время и после обесточивания (Developer Mode, без root)
Если LG после долгого простоя или обесточивания стартует с 1970 годом, любой HTTPS-запрос с телевизора падает на проверке сертификата: Belet не входит в аккаунт, а в каталоге вместо постеров остаётся логотип.

В NEON это лечится кнопкой **«Синхронизировать время ТВ с ПК (LG)»** в карточке Belet — и в WebView2-сборке, и в PyQt. Запись идёт **без root и без Homebrew**: `date -s` и автозапуск из `/var/lib/webosbrew` требуют прав root (отсюда `errno 13`), поэтому время выставляется через luna-сервис webOS — `luna://com.webos.service.systemservice/clock/setTime` — тем же способом (Node + palmbus, пользователь `prisoner`), каким уже работает смена региона. Порядок попыток: `clock/setTime` с источником `sdp`, затем `manual`, затем без источника, затем устаревшие имена `time/setSystemTime` / `com.palm.systemservice`, потом `luna-send-pub` и только в самом конце `date -s` (на всякий случай, если ТВ всё-таки под root). Результат проверяется по часам телевизора с допуском 5 секунд.

Все файлы лежат в том же записываемом каталоге Developer Mode, что и `change_region.sh` (`/media/developer/temp/…` или `/tmp/…`): `neon_settime.js` (клиент luna) и `neon_timesync.sh` (сторож с командами `set`, `restore`, `once`, `loop`). Сторож сверяется с мини-сервером NEON в локальной сети (`http://<ip-ПК>:18772/time.txt`) каждые 120 секунд и хранит последнее известное время в `neon_time_epoch` рядом с собой, поэтому восстанавливает часы, даже если их «сбросит» служба времени телевизора. Нужны одна локальная сеть для ПК и телевизора, включённый Developer Mode и SSH; порт 18772 должен быть доступен с телевизора.

**Чтобы часы оставались верными без ПК и после смены Wi‑Fi, нажмите «АВТОЗАПУСК ЧАСОВ · УСТАНОВИТЬ»** (в PyQt-сборке — «Автозапуск часов LG (после обесточивания)»). NEON ставит пакет `com.neon.clockfix` с сервисом `com.neon.clockfix.boot` (`"launchOnBoot": true`). При старте и далее раз в 30 минут сервис заново определяет шлюз из `/proc/net/route`, сначала пробует его HTTP `Date`, затем NTP через текущую сеть: шлюз, `time.cloudflare.com`, `time.google.com`. В пакет и конфигурацию больше не записывается частный IP компьютера, поэтому сервис следует за ТВ при смене Wi‑Fi. Если шлюз не отдаёт время, сети нужны интернет и доступ к UDP-порту 123; при заблокированном NTP или captive portal автосинхронизация не гарантируется. Время выставляется через palmbus (`clock/setTime`) без root и Homebrew. Журнал: `/tmp/neon_boot.log` и `/media/developer/temp/neon_boot.log`. Убрать автозапуск можно кнопкой «АВТОЗАПУСК · УДАЛИТЬ».

Требование к сети: в сети ТВ должен отвечать HTTP-шлюз с заголовком `Date:` либо быть доступен NTP (UDP 123). Для смены Wi‑Fi и NTP fallback сеть должна иметь интернет и DNS. Автозапуск не зависит от ПК, с которого NEON устанавливал приложение.

### Встроенный VLESS (Windows x64)
В NEON откройте вкладку VPN, вставьте ссылку `vless://` своего провайдера и нажмите **Подключить VLESS**. Сначала отключите активный OpenVPN. Нужны права администратора для системного TUN-адаптера `NEON-VLESS`. Для остановки используйте обычную кнопку отключения VPN. Статус подключения означает, что туннель на ПК поднят, а не что удалённый сервер подтвердил доступ: проверьте доступ в интернет и внешний IP. Поддерживаются TCP, WebSocket и gRPC с TLS или REALITY; XHTTP и незашифрованные профили не поддерживаются. Ссылка не записывается в настройки и не передаётся в командной строке.

В Windows-установщик и portable-сборки включён sing-box 1.14.4, отдельно устанавливать VPN-клиент или скачивать компоненты при подключении не нужно. Для сборки из исходников `scripts/prepare_vless.py` получает закреплённый архив и проверяет SHA-256 до упаковки (`build_windows*.bat` делают это автоматически). Исходники и лицензию движка см. в `assets/vless/`.
