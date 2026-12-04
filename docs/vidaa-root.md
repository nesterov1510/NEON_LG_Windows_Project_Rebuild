# Root на VIDAA: что это такое в 2026 году

Дополнение к [hisense-vidaa.md](hisense-vidaa.md). Здесь — про root: зачем он нужен, какие цепочки опубликованы, что работает на каких прошивках и чем это грозит. NEON root не делает и не автоматизирует; это справочный материал по открытым исследованиям проекта [carteakey/alvidaa](https://github.com/carteakey/alvidaa) и более ранней работе [bananamafia/hisensehax](https://bananamafia.dev/post/hisensehax/).

> **Главное:** единого «рецепта root для Hisense» нет. Цепочка привязана к **модели + точной строке прошивки + SoC**. То, что работает на `50A51HUV` (`MTK9602`, `09.01O.P0813`), не делает ничего на `100U7Q` (`MT9655`) или `50A6Q` (`Novatek`). Прежде чем что-то писать на ТВ, нужно снять отпечаток (модель, прошивка, SoC, регион) и найти **свою** строку в матрице.

## 1. Что даёт root и чего не даёт

Даёт:

- постоянную плитку/лончер в системе (а не веб-страницу), в том числе подмену домашнего экрана нативный путём;
- собственные правила iptables: блокировка телеметрии и рекламы на уровне ядра, «заморозка» OTA;
- установку своих бинарников и сервисов, запуск их при каждой загрузке;
- чтение/запись разделов, которые в обычном режиме только для чтения (userdata, `/APPS`, `/var/local`, `/OAD` — последний трогать нельзя).

Не даёт:

- установки APK — VIDAA не Android, и root этого не меняет;
- «прошивки навсегда»: `/system` защищён dm-verity, при загрузке проверяется (verified boot остаётся `green`); root живёт на записываемых разделах;
- гарантии, что OTA-обновление не закроет дырку и не снесёт ваши файлы;
- обратимости «в один клик»: teardown описан, но это ручная процедура.

## 2. Ключевые элементы платформы

| Что | Как устроено |
| --- | --- |
| Браузер ТВ | Chromium 111 «Odin», странице доступны внутренние JS-функции Hisense (`Hisense_*`, `HiUtils_*`, `WebSDK_*`) |
| Локальный мост | `localhost:9009` — служебный HTTP-сервис браузера (phoenix, uid 314), без авторизации и с `Access-Control-Allow-Origin: *`; на части прошивок вызывает `vidaahub.com`-гейт по Origin |
| MQTT | порт 36669, RemoteNow: сертификат клиента из официального APK + динамические учётные данные + PIN-сопряжение |
| Разделы | `/system` — squashfs + dm-verity (read-only, 36 МБ); `/opt`, `/var/local`, `/APPS`, `/OAD` — ext4 rw |
| Boot | `/etc/rc.local` исторически запускает `/var/local/otaTest.sh` **от root**, если файл существует |
| SELinux | на старых сборках permissive (boot-скрипт отключает enforcement), на новых (например `09.60A.Q0707` на MTK9603) — **enforcing** |
| Пакеты | вендорный `opkg` + `superwatch` (root-демон, UDS `/var/run/superwatch_socket`, mode 660, gid 616): команда `82` = установка IPK, `postinst` выполняется от uid 0 |

## 3. Семейства цепочек

### 3.1. Классика: `../` через файловый мост + boot-hook (MTK9602, 09.01 и старше)

Схема (проверено на `50A51HUV`, `43A5FE`, `43A6K`, `32A35HUV`):

```text
MQTT-сопряжение → страница в браузере ТВ → HiUtils_createRequest('fileRead'/'fileWrite')
   → относительный путь ../ выходит из базы /APPS/ → запись /var/local/otaTest.sh
   → полная перезагрузка (вилка!) → rc.local запускает hook от root
   → hook поднимает Dropbear/Node-шелл, открывает порт в iptables
```

Особенности:

- База пути — `/APPS/`; на 09.01 конкатенация без санитизации, поэтому `../` работает. `fileRead` ограничен сильнее, чем `fileWrite`.
- `/var/local` часто `noexec` — тогда hook делается симлинком на `/APPS/boot_hook.sh` (на `65A70LAVT` сработало).
- Стендбай не перезапускает boot-скрипты: нужен холодный старт с выдёргиванием вилки.
- Шелл: busybox без `nc`/`wget`/`telnetd`, зато `/bin/sh` = bash с `/dev/tcp` — этого хватает, чтобы подтянуть статический busybox/dropbear.

### 3.2. Современная: FaaS-фетчер → superwatch → IPK `postinst` (09.09–09.62, MTK9618/9603/9655, Novatek)

Схема (проверено на `100U7Q`, `75UR9S`, `43Q60SEVS`, `55E75LEVS`, `85U75LEVS`, `55U67LEVS`, `65A85QEVS`, `65UR9S`, `55U61KEVS`, `85U7SE`, `50A6Q`):

```text
1. FaaS-фетчер пишет файлы как uid 314:
   vowOS.service.syncExecute("basic/fetcher",
       {api:"fetchFile", args:{url, directory, permission}})   → "download finished"
2. FaaS-exec запускает модуль из jsservice.basic/CHA/functions/fetch/<name>.js (uid 314, gid + 616)
3. Скрипт кладёт installer.ipk и отправляет команду 82 в /var/run/superwatch_socket
   (формат: <session>:82:<session>;<ipkPath>;<package>;<options>)
4. /usr/local/scripts/ipk_install.sh (root) вызывает вендорный opkg → postinst от uid 0
   (CapEff 0000003fffffffff / 000001ffffffffff)
5. postinst ставит Dropbear/Node-шелл, добавляет ACCEPT в FIREWALL_IN_EULAON
```

Важные детали:

- Вендорный `opkg` **патчен**: в control нужны `AppId` и `AppName`, `data.tar.gz` не должен быть пустым, `Architecture` — из `opkg.conf` (`mtk9602`, `mtk9603`, `mtk9618`, `mtk9655`…). Иначе `install_app_configs: Invalid input parameters` или `rc -1`.
- На 09.60+ прямой `fileWrite` (`websdk/Appinfo.json`) отдаёт `503 client request permission check error, please check appconfig` — это **не** блокирует fetcher: у его сервиса пустой список прав.
- `fileRead` может требовать путь массивом: `path: ["../proc/uptime"]` работает там, где `path: "../proc/uptime"` отклоняется (`invalid path`).
- Persistence: сервис `re_sshd` в `tv.vidaa.jsservice.basic/CHA/services` + запись `autoStart` в `serviceList.json` — вендорный менеджер сервисов поднимает его при каждой загрузке (проверено холодными стартами на `55E75LEVS`, `85U75LEVS`, `55U77SL`, `65UR9S`).
- На части сборок шелла-бинарника нет вовсе (нет sshd/dropbear/nc/wget/curl) — тогда root-канал делают на встроенном Node (`phoenix` 20.19.4), TCP-сервер на 8008.

### 3.3. Superwatch: инъекция в restore-команду (65E86GEVS и родственные, MTK9618)

Команда `55` (`RunIpkRestoreCommand`) собирает shell-строку из имени пакета **без кавычек** — `$(...)` исполняется root-шеллом. Это другой подкласс: не `postinst`-политика, а инъекция. Полезно как «доказательство root» без установки пакета; для постоянного доступа всё равно нужен persistence.

### 3.4. Novatek: PFM debug framework (50A6Q, `09.61B.Q0721`)

`DebugPowerup` (gate) → `pfm-manager.sh` исполняет строки `PFMCheck` от root. Плюс фетчер пишет полезную нагрузку, а in-process ISC обходит проверку прав (внутри phoenix `origintype=service` → доступ разрешён). Persistence — self-healing циклы (пересадка payload каждые 10 с, снятие firewall-правил каждые 15 с), key-only Dropbear на 2222.

### 3.5. Экзотика: браузер под root + теневой `.so` (MT5863, `HE40E5600FFWTS`)

Браузер `hisense_browser` работает как uid 0. Дырявый ext4-симлинк (`tvi`) обходит whitelist `IsSubDentry`, теневой `libtvsysinfo.so` с DT_INIT подхватывается при старте браузера и запускает команду от root; persistence — обёртка `HamService`.

## 4. Что НЕ является root

- **Код безопасности → DevTools.** На 09.01 удалось подделать 16-символьный код (`md5(GetDeviceCode)[:6]` + HMAC + «уровень», который выбирает вызывающий), включить `setDebugPort(1)` и `devtoolSwitch=2`. Это даёт отладчик браузера, а не root; на новых прошивках `hiSecurity` закрыт гейтом.
- **CDP на `:9226`.** Принимает соединения без авторизации на части сборок — удобно для отладки страниц; прав не даёт.
- **`debugInstall`.** Пропускает проверку подписи, которую делает `installApp`, — это установка веб-приложения, не доступ к системе.
- **Смена региона / сервисное меню.** NVRAM и настройки, не привилегии.

## 5. Как понять, применима ли цепочка к вашему ТВ

1. Снимите отпечаток. Проект alvidaa даёт read-only страницу `fingerprint-full.html` из папки `launcher/` (раздать `python3 -m http.server 8765` и открыть на ТВ). NEON тоже показывает модель и платформу, а установщик в Браузере ТВ отдаёт на ПК `Hisense_GetModelName()`, версию ПО и SoC.
2. Сверьте **модель + прошивку символ в символ** с [матрицей моделей](https://github.com/carteakey/alvidaa/blob/main/docs/research/TESTED-MODELS.md) и [каталогом методов](https://github.com/carteakey/alvidaa/blob/main/docs/research/EXPLOITS.md).
3. Если вашей строки нет — цепочка **не проверена** на вашем ТВ. Это не значит «невозможно», это значит «неизвестно»; эксперименты — только на своём железе и с планом отката.

Ориентиры по итальянскому рынку (регион `EU_A`, `ITA`):

| Модель | Прошивка | SoC | Что известно |
| --- | --- | --- | --- |
| `43A5LE` (`43A60LEVS_0002`) | `V0000.09.60A.Q0707` | MTK9603 | сопряжение работает (MAC заглавными с двоеточиями), установка `Appinfo.json` закрыта (503), root **не пробовали** |
| `55U67LEVS` (`55U6LE`) | `V0000.09.60A.Q0707` | MTK9603 | та же прошивка: fetcher-запись + array-traversal + `82` → `postinst` **uid 0** подтверждён; persistence и шелл не подтверждены |
| `43A5FE` | `V0010.09.09A.P0930` | MTK9602 | классическая цепочка `../` + `otaTest.sh`, root работает, Node v20 |
| `65A70LAVT` | `V0000.09.60A.Q0707` | MTK9603 (AU) | root + boot-persistent SSH через `noexec`-симлинк; SELinux enforcing |

Вывод для Италии: на `09.60A.Q0707` / MTK9603 установка веб-плитки закрыта, а root-путь существует и описан (fetcher → superwatch `82` → `postinst`), но на конкретной модели должен проверяться отдельно.

## 6. Риски и правила безопасности

- **OTA — главный враг.** Hisense уже ответила на публикацию (`VIDAA-PSIRT-2026-005`): сам root-путь им был известен ранее и «уже исправлен на большинстве устройств», остальные получат исправление по OTA. Обновление может снести и дырку, и ваши файлы. Решение (заморозить OTA) принимайте до начала работ, а не после.
- **Кирпич.** Запись в read-only разделы, `/OAD` (staging обновлений) и эксперименты с загрузчиком — самые частые способы получить нерабочий ТВ без возможности отката.
- **Гарантия и поддержка.** Root виден вендору, сервисное обслуживание может быть отказано.
- **Безопасность.** Мост `localhost:9009` без авторизации — это реальная дыра: любая страница в браузере ТВ потенциально может им воспользоваться. Не открывайте на ТВ произвольные сайты; после установки возвращайте DNS на «Автоматически» и останавливайте мост.
- **Только своё устройство.** Всё описанное — для собственного ТВ в собственной сети.

## 7. Teardown (как откатиться)

Общая схема (детали — в гайде вашей модели):

1. Удалить boot-hook (`/var/local/otaTest.sh` или симлинк на `/APPS/boot_hook.sh`).
2. Удалить `re_sshd`-сервис из `tv.vidaa.jsservice.basic/CHA/services` и запись `autoStart` из `serviceList.json`.
3. Убрать `ACCEPT`-правила из `FIREWALL_IN_EULAON`, остановить Dropbear/Node-сервер.
4. Удалить свои пакеты (`opkg remove`), почистить `/tmp` и свои файлы в `/APPS`.
5. Холодная перезагрузка. Verified boot должен остаться `green`; если вы не писали в read-only разделы — система вернётся к штатному состоянию.

## 8. Что с этим делать в NEON

- NEON **не** рутует ТВ и не выполняет эксплойты: слишком высока цена ошибки и слишком сильно это зависит от точной прошивки.
- NEON умеет то, что нужно до и после: определить платформу и модель, сопрячься по PIN, поставить веб-приложение (плитка/мост/закладка), показать модель и версию ПО с самого ТВ, ходить по SSH на уже рутованном ТВ для обслуживания.
- Если root вам нужен именно для «плитки в меню без ПК» — сначала проверьте бесплатные каналы из [hisense-vidaa.md](hisense-vidaa.md): на части прошивок `serviceList`-персистентность и установка плитки работают и без root.

## Источники

- [carteakey/alvidaa](https://github.com/carteakey/alvidaa) — матрица моделей, каталог методов, гайды по прошивкам, teardown.
- [alvidaa: root access to VIDAA OS](https://carteakey.dev/blog/alvidaa/alvidaa/) — обзорная статья автора.
- [Haxxoring a Hisense Smart TV](https://bananamafia.dev/post/hisensehax/) — ранняя работа по браузерным API (без root).
- [trialuser/vidaa-appstore](https://github.com/trialuser/vidaa-appstore), [weinzii/vidaa-edge](https://github.com/weinzii/vidaa-edge) — установка веб-приложений через мост `vidaahub.com`.
- [Empi9245/Sidee](https://github.com/Empi9245/Sidee) — плитки через MQTT без root.
