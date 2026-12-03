# Apps2Samsung — полный каталог приложений для Samsung Tizen

Источник: репозиторий [Apps2Samsung/tizen-community-packages](https://github.com/Apps2Samsung/tizen-community-packages),
релиз **Community Packages 965** (`community-965`), манифесты из ветки `main`, снято 2026-12-03.

NEON не хранит этот список у себя: вкладка «Samsung Apps → каталог» тянет `catalog.json` из последнего
релиза этого репозитория (кэш 30 минут), поэтому состав и версии приложений меняются вместе с апстримом.
Устанавливается обычным `sdb`/Tizen-инсталлятором, часть пакетов — в формате `.tpk` (native) или требует
partner-сертификата (NEON умеет подписывать такими сертификатами после PR #11).

**Итого 187 приложений** в 8 категориях (в релизе ~190 файлов: у некоторых приложений несколько вариантов
под разные версии Tizen).

| Категория | Штук |
|---|---|
| 📡 IPTV и Live TV | 29 |
| 🎬 Стриминг | 47 |
| 📼 Медиасерверы и плееры | 41 |
| 🎮 Игры и эмуляторы | 20 |
| 📷 Трансляция и камеры | 10 |
| 🏠 Домашние экраны / ambient | 19 |
| 🛠️ Инструменты и система | 16 |
| 📦 Прочее | 5 |

Обозначения в колонке «Метки»:

- `TPK` — ставится как нативный `.tpk` (иногда несколько сборок под разные Tizen);
- `🔑 cert` — нужен Samsung partner-сертификат (обычная подпись не подойдёт);
- `⚠️ снято` — удалено из каталога (removed), в UI показывается с причиной;
- `⏸ выкл.` — запись отключена (enabled: false), установка не предлагается;
- `🔒` — закрытый исходный код, `♻️` — самообновляется, `18+` — взрослый контент (скрыт по умолчанию).

⚠️ снято: 10 приложений, ⏸ выкл.: 15, 🔑 cert: 9, `TPK`: 13, 18+: 1 (StashZen), 🔒: 9, ♻️: 19.

---

## 📡 IPTV и Live TV (29)

Плееры под свои плейлисты M3U / Xtream Codes / Stalker-порталы. Каналов внутри нет — нужен свой провайдер.

| Приложение | Что это | Метки |
|---|---|---|
| APL TV | IPTV в стиле Apple TV: M3U/Xtream, гид, TMDB-страницы, OpenSubtitles, голосовой поиск | 🔑 cert, ♻️ |
| AquaPlay IPTV | Лёгкий плеер M3U/Xtream с гидом, catch-up и настройкой с телефона | 🔒 ♻️ |
| BackWhenTV | «Кабельное ТВ из 90-х» бесплатно | ⚠️ снято, ⏸ |
| Chouette TV | IPTV для Tizen 2.3+: Xtream/M3U, EPG, профили, продолжение; французский UI | |
| EN TV Player | IPTV с DRM, M3U/M3U8, группы каналов | |
| FLOH IPTV | Быстрый плеер: вводишь M3U-ссылку своего провайдера | 🔒 |
| HackTV | IPTV-клиент для Tizen | |
| IPTV Manager | Менеджер IPTV с Xtream Codes и HLS | |
| Lumio IPTV | IPTV для телевизоров 2016+ (Tizen 2.4+): список/сетка/карточки, гид | 🔒 |
| Lumora | Современный IPTV: Xtream, Stalker, M3U | |
| Mdluex IPTV | IPTV в стиле Netflix под свой Xtream-аккаунт | |
| Nyx | Быстрый IPTV под Xtream/M3U: гид на 8 дней, ~40 000 тайтлов без лагов | ♻️ |
| opencream TV | Спокойный домашний экран со встроенным Xtream IPTV | |
| OpenIPTV | M3U и Xtream, избранное, поиск, «продолжить просмотр» | |
| OTTplay FOSS | Тонкий FOSS-клиент OTT/IPTV | ♻️ |
| React IPTV | IPTV-плеер на React | ⚠️ снято, ⏸ |
| RÚV | Приложения исландского телевидения: Sarpur, детское, подростковое, радио | 🔒 |
| RÚV Live | Прямые каналы RÚV и RÚV 2 с расписанием и rewind | 🔒 |
| Simple TV Player | Минимальный hls.js-плеер списка каналов бразильского автора | ⚠️ снято, ⏸ |
| SKY IPTV | IPTV для Tizen 5.0+: M3U/Xtream, переключение аудио/субтитров | |
| StreamVault | IPTV на React/TypeScript/Zustand | |
| Tizen IPTV Player (mhma26395) | Лёгкий плеер со своими плейлистами | 🔒 |
| TVapp | Проигрывает HLS/m3u8 как каналы | |
| TVapp (Fixed) | TVapp с комьюнити-фиксами: переключение каналов, читаемый OSD | ⏸ |
| VexonTV | Live TV: M3U, Xtream, Stalker, EPG провайдера | |
| VortixTV | Stalker MAC, Xtream, M3U, MPEG-DASH (ClearKey/PlayReady), 2D-гид, catch-up | 🔑 cert |
| WEMIN TV Player | Плеер на основе Saimo TV (MIT), свои M3U/каталоги | 🔒 |
| Xtivio IPTV | Бесплатный плеер M3U/Xtream/Stalker, гид, catch-up, сопряжение с телефоном | |
| Xtream IPTV Player | Xtream API: каналы, фильмы, сериалы | ⏸ |

## 🎬 Стриминг (47)

Клиенты сервисов и сайтов: YouTube, Twitch, Kick, аниме, Stremio/Nuvio, ютуб-обёртки и торрент-стриминг.

| Приложение | Что это | Метки |
|---|---|---|
| 30nama | Неофициальный клиент 30nama.com (иранский видеосервис) | ⚠️ снято, ⏸ |
| AetherFlix | Открытая стриминг-платформа для ТВ на своём бэкенде | ⚠️ снято, ⏸ |
| AIOStreams | Tizen-сборка AIOStreams — «супер-аддон» Stremio для debrid/Usenet | |
| AIOStreams (thomasrtg) | То же, сборка под Tizen 6 | |
| AniLiberty | Неофициальный клиент AniLibria (аниме) | ⚠️ снято, ⏸ |
| AniLiberty TV | AniLibria для Tizen 6+: стриминг, история, избранное, синк аккаунта | ⚠️ снято, ⏸ |
| AniUltimatium | Аниме-стриминг для Tizen | ⚠️ снято, ⏸ |
| AniUltimatium Lite | Плеер своих Stremio-аддонов, debrid-аккаунта, IPTV и прямых потоков | |
| Apex TV | Независимый клиент F1 TV для Tizen 6+, своя подписка | ♻️ |
| Bili TV | Лёгкий клиент bilibili для пульта: рекомендации, поиск, история | |
| bilibili | Клиент bilibili: QR-вход, danmaku, до 1080p H.265 (4K с премиумом) | ♻️ |
| Bisnor | Персидский клиент фильмов/сериалов IranFlix (экспериментальный) | ⚠️ снято, ⏸ |
| Crunchyroll | Неофициальный клиент Crunchyroll (аниме), Tizen 4+ | |
| Douyin (抖音) | Клиент Douyin для Tizen 6+: ленты, QR-вход, комментарии | ♻️ |
| F1 TV | F1 TV: до 4K HDR, все онборд-камеры, мультивью из 4 потоков, тайминг | |
| Film Merkezi | Открытый медиацентр (TR/EN) без встроенных репозиториев, свои аддоны | ♻️ |
| Kick | Клиент Kick в стиле официального ТВ-приложения: стримы, чат, клипы | |
| Kick TV 2.0 | Kick: прямые стримы и публичные архивы | |
| Kick TV TR | Kick с экраном «Following» и турецкой локализацией (форк KickTV) | |
| KickTV | Клиент Kick.com для Tizen | |
| Lampa | Каталог фильмов и сериалов с описаниями, новинками, трейлерами, плагинами | ♻️ |
| Light Kick TV | Лёгкий Kick: стримы, фильтр по языкам, клипы, rewind, 10 языков | |
| Native AIO | Нативный .NET-клиент своего AIOStreams-сервера под пульт | TPK |
| Nuvio | Стриминговый интерфейс «сначала телевизор» для Tizen | |
| Nuvio Native Legacy | Нативный Nuvio на C/SDL2: .tpk под Tizen 4/6/6.5/8 + .wgt (быстро на старых ТВ) | TPK |
| OmegaTube | YouTube без рекламы + SponsorBlock, нативный 4K-плеер (Tizen 6+) | TPK |
| OsmTwich | Twitch-плеер с эмодзи 7TV, BTTV и FFZ | |
| reel | Фильмы и сериалы из торрентов: встроенный движок, источник Torznab, каталог TMDB/AniList | |
| Reelo | Клиент сервиса Reelo: фильмы, семейные профили, синк библиотеки, RU-интерфейс | 🔒 |
| SeanimeTV | Неофициальный клиент Seanime: торрент-стриминг, AVPlay | |
| Spelunkr | Клиент spelunkr.tv: синхронные каналы видео с Internet Archive | |
| Streamix TV | Клиент своего сервера Streamix, «10-foot» интерфейс | |
| Stremio (Tizen 4) | Stremio для телевизоров на Tizen 4.0 | |
| Stremio Origin | Нативное приложение под аддоны Stremio: профили, субтитры, Live TV | TPK |
| StremioK | Клиент на аддонах Stremio + Jellyfin/Emby/Plex, IPTV, USB/сеть, Trakt | |
| Telegram Videos | Видео из Telegram-групп и каналов: QR-вход, несколько аккаунтов, MKV на лету | ♻️ |
| TizenTube | Улучшение сайтов стриминга: без рекламы, SponsorBlock | ⏸ |
| TizenTube 2.4 Native | YouTube + SponsorBlock для Tizen 2.4 с нативным воспроизведением | |
| TizenTube Old Tizen | Автономный YouTube + SponsorBlock для Tizen 2.4/3.0 | |
| TizenXuper TV | Live TV и VOD с аппаратным AVPlay | ⚠️ снято, ⏸ |
| TorrStream | Фильмы через TorrServer (или MonoServer на самом ТВ), каталоги TMDB | ♻️ |
| Twitch | Клиент Twitch для Samsung 2015+ | |
| Twitch Old Tizen | Twitch для Tizen 2.4/3.0: фиксы 720p/1080p, вход по device-code | |
| UltimatiumTube | YouTube без рекламы для Tizen 5.0 и 5.5 | ♻️ |
| YouTube Dummy | Обёртка над youtube.com/tv с userscript TizenTube (без рекламы) | ♻️ |
| YouTube for Tizen | YouTube без рекламы в движке Samsung Cobalt: SponsorBlock, DeArrow | 🔑 cert |
| YouTube for Tizen (Andre Maiqui) | Форк SushyDev с логином, прокси и фиксами стабильности | 🔑 cert |

## 📼 Медиасерверы и плееры (41)

Клиенты Jellyfin/Emby/Plex/Kodi/Immich и своих серверов, плюс плееры USB/SMB/DLNA/WebDAV.

| Приложение | Что это | Метки |
|---|---|---|
| AmorecoFlix | «Netflix» для USB-диска, воткнутого в ТВ: постеры, «продолжить», субтитры | |
| Auger | Клиент своего медиасервера Silo (Tizen 8.0+) | |
| Beam-TV | Плеер USB и DLNA: субтитры, продолжение, локальный компаньон-сервер | |
| Chorus2-Tizen | Веб-интерфейс Kodi Chorus2, портированный на Tizen | |
| Fladder | Jellyfin-клиент на Flutter (нативный .tpk) | TPK |
| Flixor-Tizen | Современный кроссплатформенный клиент Plex, порт на Tizen | |
| FnTV for Tizen | Клиент медиасервера fnOS (Feiniu) + контейнер fntv-proxy; китайский UI | |
| Immich TV | Только чтение: фото и видео из Immich — таймлайн, альбомы, люди, поиск | |
| ImmiTV | Лёгкий клиент Immich для Tizen 4.0 с аппаратным AVPlay | |
| Jellyfin + Bonfire | Официальный Jellyfin-клиент с загрузчиком Bonfire (переключение профилей) | ♻️ |
| JellyLean | Быстрый Jellyfin без jellyfin-web: AVPlay, Quick Connect, SyncPlay, Tizen 3.0+ | |
| Kodi | Неофициальный WebAssembly-порт Kodi (alpha) | |
| Kodi-TeX | Веб-интерфейс Kodi TeX на Tizen | |
| KROMA | Клиент KROMA — self-hosted direct-play сервера для NAS | |
| Lobby | Домашний экран с «продолжить просмотр» из Emby/Jellyfin, Live TV, Seerr | |
| Lumen TV | Приёмник Lumen: Blu-ray, DVD и файлы с компьютера или USB | |
| Megatron | Плеер USB/SMB/WebDAV/DLNA: сортировки, субтитры, фан-арт, темы (форк Tessel) | |
| Moonfin (Lica fork) | Форк Moonfin для Jellyfin/Emby: Emby Connect, читалка EPUB, PIN | |
| Pelagica | Современный клиент Jellyfin для веба, десктопа и ТВ | |
| Phlix | Клиент своего сервера Phlix: HLS, пространственная навигация | |
| PlayerAVPlay | Минимальный плеер на AVPlay | |
| Pley | Клиент сервера Pley: фильмы, сериалы, музыка, Live TV через AVPlay, Tizen 4+ | |
| Pley (native) | Нативная C#/NUI-сборка Pley для Tizen 9 | TPK |
| Prairie | Flutter-клиент сервера Prairie: мультисервер, LAN-дискавери, PIN-профили | TPK |
| Reiverr | Единый интерфейс для Jellyfin, TMDB, Radarr, Sonarr (замена Overseerr) | |
| SamSUCKS | Быстрый Plex-клиент для Tizen 6.5+: AVPlay direct play, мгновенный поиск | |
| Sendspin Cinema | Киношный плеер Sendspin для Music Assistant, Tizen 3.0+ | |
| Shutter | Слайдшоу Synology Photos: все фото, избранное, альбом или Shared Space | |
| Sonance3 | Музыка с Jellyfin, Navidrome или Subsonic-совместимого сервера | |
| StashZen | Клиент Stash для Tizen | 18+ |
| SubTizen | Subsonic-клиент (Navidrome, Airsonic, Gonic) в стиле Apple Music, Tizen 2.4+ | |
| tacplayer | Кастомный Jellyfin-клиент с «киношным» красным UI | |
| Tessel | Плеер SMB/USB/сетевых потоков с субтитрами и опциональным транскодером | |
| Tizen2.4 Media Player | Лёгкий плеер USB для Tizen 2.4: MKV >2 ГБ, быстрое перематывание | |
| TubeArchivist TV | Клиент своего TubeArchivist: сопряжение с телефоном, шлюз и транскодер | |
| TVideoPlayer | HTML5-видеоплеер на video.js | |
| VeloVistrix | Только чтение: PhotoPrism — альбомы, места, метки, календарь, слайдшоу | |
| Velox | Быстрый Plex-клиент: запуск ~1 с, аппаратное воспроизведение (Tizen 6) | |
| Velvet TV | Клиент своего музыкального сервера Velvet | |
| Vemm | Plex-совместимый плеер: AVPlay, Direct Play, транскодинг сервером | |
| Zorofin | Нативный Flutter-клиент Jellyfin для Tizen 6.0+ (нужна переподпись) | 🔒 TPK |

## 🎮 Игры и эмуляторы (20)

| Приложение | Что это | Метки |
|---|---|---|
| Chiaki-Tizen | Открытый PlayStation Remote Play клиент (наследник Chiaki) | |
| Doom | Doom на Chocolate Doom/WebAssembly + Chex Quest, Freedoom, HacX | |
| EDuke32 | Duke Nukem 3D, включая shareware-эпизод | |
| FreeSerf | Открытая реконструкция The Settlers 1 на WebAssembly | |
| GameBoy-Emulator | Эмулятор Game Boy (DMG) | |
| Moonlight | Клиент NVIDIA GameStream / Sunshine | |
| Moonlight (No Gamemode) | То же с отключённым gamemode | |
| Moonlight (ToypoodleGaming) | Форк Moonlight от ToypoodleGaming | |
| Moonlight Enhanced (AC-3) | Moonlight с Dolby Digital / DD+ (стерео и 5.1) на оптике и HDMI | 🔑 cert |
| Moonlight-Tizen | Moonlight для Tizen 5.5+ | |
| Padthru | PC-игры по длинному HDMI: показывает вход ПК и пробрасывает геймпад в ПК по сети | |
| Panorama TV | Арабские субтитры для игр (связка с Panorama Video на iPhone) | |
| RetroArch | RetroArch (libretro WASM) для Tizen 6.5+: ядра скачиваются при старте | ♻️ |
| RetroArch (dust-7) | Порт RetroArch для Tizen 5.5+ | |
| RetroTV | Ретро-консоль для Tizen 5.0+: ядра jsnes/kazuki-4ys, игры по LAN | ♻️ |
| SARD | Арабские субтитры для консольных игр через приложение SARD | |
| Shmup Cup | Залповый скролл-шутер под пульт: 9 зон, 2 корабля, 16 маршрутов, боссы | |
| Snake | «Змейка» под пульт | |
| Tizen Steam Link | Неофициальный Steam Link для Tizen 5.5+: PC/Steam Deck, геймпады, мышь | |
| TransportTycoonDeluxe | OpenTTD (Transport Tycoon Deluxe) | |

## 📷 Трансляция и камеры (10)

| Приложение | Что это | Метки |
|---|---|---|
| AirTizen | AirPlay-приёмник: аудио и видео на старые Samsung TV | |
| Camera PiP | Камеры звонка/подъезда во всплывающем окне по вебхуку (Home Assistant) | |
| DuoBeam | Приёмник DuoBeam: два экрана Android-портативки (AYN Thor) по Wi-Fi | |
| FCast | Открытый протокол беспроводной трансляции аудио/видео | |
| go2rtc | Камеры сервера go2rtc (в т.ч. внутри Frigate): сетка превью и фуллскрин | |
| Reolink Viewer | Камера/NVR Reolink: FLV по LAN или H.265 через RTSP-релей (ТВ 2018+) | |
| Reolink2Samsung | NVR-вьюер на базе Reolink Viewer: тайлы, PTZ-пресеты, патруль | |
| RTSP Camera Viewer | RTSP-камеры: переключение цифрами, сетка 4 камер; нужен rtsp-samsung-tv сервер | |
| RTSP Viewer | RTSP-камеры напрямую, без облака: сетка и фуллскрин, мультикамера | |
| UniFi Cameras | Сетка UniFi Protect или любых RTSP-камер (Tizen 6.0+), нужен рестример | |

## 🏠 Домашние экраны / ambient (19)

Лаунчеры, дашборды, часы, погода, скринсейверы и фоторамки.

| Приложение | Что это | Метки |
|---|---|---|
| /dev/null on TV | Клиент dev-null.sh: коммит-лог друзей в виде git-графа, ambient-режимы | |
| Aerial Screensaver | Скринсейверы Apple TV Aerial: 115 видео HEVC 4K через AVPlay | |
| Ambient TV | Дашборд для Tizen 5.5+: часы, погода, календарь, Google Photos, цитаты | |
| APL Launcher | Домашний экран в стиле Apple TV (Top Shelf, dock, Control Center) | 🔑 cert, ♻️ |
| Arn0 Launcher | Минимальный домашний экран: часы, приложения, консоли, обои | |
| Arn0+ | Форк Arn0: живые обои Immich/Mix, погода, музыка Navidrome | |
| Athan TV | Время намаза с mawaqit.net: азан, икама, Джума, 6 тем, много языков | |
| Copenhagen Weather | Погода Копенгагена: текущая, почасово, 7 дней (Open-Meteo, без ключей) | |
| DirigeraTizen | Дашборд IKEA DIRIGERA (Tizen 5.0+): свет, сцены, часы, датчики | 🔑 cert |
| Fireplace | «Камин» на весь экран | ⏸ |
| Frame Dashboard | Дашборд для The Frame: картина рядом с календарём и задачами | |
| Free My TV | Быстрый домашний экран без рекламы: полка приложений, погода, скринсейвер | |
| Haven | Домашний экран на Home Assistant: датчики, свет, сцены, камеры, Jellyfin | |
| Nhà Mình | Домашний экран в стиле Apple TV: приложения, YouTube, погода, лунный календарь | |
| Salah Launcher | Арабский лаунчер: намаз, радио Коран, офлайн-мусхаф с тафсиром | |
| Settle | Спокойный домашний экран: док, ряды фильмов, Up next из Trakt, поиск | 🔑 cert |
| TV Clock | Часы и скринсейвер для Tizen 6.0+ | |
| TV Dashboard | Тихое «письмо» с погодой и новостями, полка приложений, галерея | |
| Wall | Цифровая фоторамка: скачивает ZIP с картинками и крутит слайдшоу | |

## 🛠️ Инструменты и система (16)

| Приложение | Что это | Метки |
|---|---|---|
| App Manager | Альтернативный лаунчер: сторонние/сайдлоад-приложения сеткой, скрытие из Smart Hub | |
| HyperTizen | Захват картинки для Hyperion/HyperHDR (нативный .tpk, UI через TizenBrew) | TPK |
| inet-speed-old-tizen | Диагностика сети для Tizen 2.4+: задержки сайтов, скорость через CDN Cloudflare/Fastly | |
| iperf3 TV | Замер пропускной способности ТВ до iperf3-сервера (нужен WebSocket-релей) | |
| MonoServer | TorrServer на C# (MonoTorrent) прямо на ТВ, включая Tizen 5.5, API на :8090 | |
| Overscan | Сайдлоад-браузер: desktop UA, JS, курсор с пульта (5 сборок под Tizen 4–9) | TPK, ⏸ |
| Overscan for Hue | Синхронизация Philips Hue с картинкой нативно на ТВ, без синк-бокса | TPK |
| Tailscale | Экспериментальный exit-node Tailscale на ТВ | 🔑 cert, TPK |
| Tizen Debug App | Отладочный набор: состояние системы и приложений на реальном железе | |
| Tizen OS Ambilight | DIY-амбилайт: цвета краёв экрана на ESP32/WLED или HyperHDR | |
| TizenAmbilight | Амбилайт по реальным кадрам (видеоплоскость в памяти) и WLED по UDP | TPK |
| TizenBrew | Платформа модов для сайтов и установки приложений без Tizen Studio | ♻️ |
| TizenUtility | Инфо об устройстве/прошивке/сети и запуск скрытых встроенных приложений | |
| Torr Streaming | TorrServer фоновой службой на ТВ, чтобы веб-приложения стримили торренты | |
| TV-Store | Каталог Apps2Samsung на самом ТВ: установка через dev-подключение телевизора | |
| Vetro | Дашборд управления ТВ с root-интеграцией: инвентарь приложений, диагностика | root, ♻️ |

## 📦 Прочее (5)

| Приложение | Что это | Метки |
|---|---|---|
| Baobab Signage | Плеер открытой цифровой сигнажности Baobab (плейлист с сервера в LAN) | |
| Calm Book | Офлайн «тихая» книжка с картинками для малышей: начитка, вопросы | |
| SO-Regelvideos | Плеер лицензионных видео-правил (нем.) для настольных игр spiele-offensive.de | |
| Sportlink Club Viewer | Табло матчей в реальном времени для спортклубов | |
| TizenTVAudioRecorder | HTML5-аудиорекордер (караоке-приложение) | |

---

## Что важно знать при установке

- **Без своего контента**: почти все IPTV-плееры и клиенты медиасерверов поставляются пустыми —
  нужен свой плейлист/сервер/аккаунт. Исключения помечены в описаниях (RÚV, TVapp и т. п.).
- **Partner-сертификат (🔑)**: 9 приложений (YouTube for Tizen, APL TV, APL Launcher, Settle, VortixTV,
  DirigeraTizen, Tailscale, Moonlight AC-3). NEON умеет подписывать партнёрским сертификатом (PR #11),
  иначе Tizen отвергает установку.
- **Версии Tizen**: где приложение собрано под несколько версий ОС (Nuvio, Overscan, Moonlight,
  YouTube for Tizen, RetroArch и др.), каталог отдаёт отдельные файлы — нужно брать свой под прошивку.
- **`removed` / `enabled: false`**: такие записи каталог показывает с причиной снятия, но установку
  не предлагает; их список меняется от релиза к релизу.
- **Самообновление (♻️)**: приложение само тянет свежую версию с GitHub, поэтому «версия» в каталоге
  может отставать от фактической.
