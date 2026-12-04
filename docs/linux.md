# NEON на Linux — сборка и запуск (Ubuntu 26.04 / 24.04, Debian 12)

Linux-версия NEON — это тот же WebView-интерфейс, что и на Windows (`ui.html`), но
открывается он через **pywebview → GTK 3 + WebKit2GTK**, а не через WebView2.

Что работает на Linux: все операции с телевизорами (LG webOS SSH/порт 9922, Samsung Tizen
через SDB, Hisense VIDAA), Alem TV, Belet, каталог Apps2Samsung, генерация пакетов.
Виндовые вещи (OpenVPN-движок, `netsh`, Hosted Network/ICS, Happ-TUN) возвращают понятную
ошибку «доступно в Windows-сборке».

## 1. Быстрый старт (готовый AppImage)

```bash
chmod +x NeonLGControl.AppImage
./NeonLGControl.AppImage
```

Проверить окружение и понять, чего не хватает:

```bash
./NeonLGControl.AppImage --self-check
```

Вывод выглядит так (здесь — исправная система Ubuntu):

```
NEON / LG webOS Region Console 2.0 — Linux self-check
  OK    Python               3.12.8 (bundled)
  OK    System               Ubuntu 26.04 LTS / x86_64
  OK    PyGObject (gi)       available
  OK    GTK 3                3.0
  OK    WebKit2              WebKit2 4.1
  OK    typelib Gtk-3.0      /tmp/.mount…/usr/lib/girepository-1.0/Gtk-3.0.typelib
  OK    libgtk-3 runtime     gtk-3
  OK    libwebkit2gtk runtime webkit2gtk-4.1
  OK    pywebview            available
  OK    ui.html              …/_internal/ui.html
  OK    Profile dir          /home/user/.local/share/NEON_LG_Windows_Project
Result: OK — NEON can start the WebView UI
```

## 1a. Требования к процессору (важно для старых ПК)

AppImage собирается на **Ubuntu 24.04** намеренно: там базовая архитектура — обычный
x86-64, поэтому сборка запускается и на Sandy/Ivy Bridge (LGA1155, MSI MS-7758 и подобные),
где нет AVX2/FMA.

Если тот же код собрать на Ubuntu 26.04, toolchain может выдать бинарники с базой
**x86-64-v3 (AVX2)** — на таком ПК AppImage падает *до* первого вывода:

```
Недопустимая инструкция (образ памяти сброшен на диск)
```

В CI это отдельно проверяется: распакованный бандл запускается под
`qemu-x86_64 -cpu IvyBridge --self-check`, и сборка падает, если он там не стартует.
Если всё же нужен обход — есть `NeonLGControl-linux-x86_64.tar.gz` (тот же AppDir без
рантайма AppImage):

```bash
mkdir neon && tar -xzf NeonLGControl-linux-x86_64.tar.gz -C neon
./neon/AppRun --self-check
```

## 2. Системные зависимости

Внутри AppImage уже лежат: Python-интерпретатор, все Python-пакеты (paramiko,
cryptography, pywebostv), **PyGObject (`gi`)**, **typelibs** GTK/WebKit, `ui.html`,
ассеты. Не лежат (и не могут надёжно лежать) сами библиотеки GTK/WebKit — их даёт система.

| Дистрибутив | Команда |
|---|---|
| Ubuntu 26.04 / 24.04 | `sudo apt install libgtk-3-0t64 libwebkit2gtk-4.1-0` |
| Ubuntu 22.04 / 20.04 | `sudo apt install libgtk-3-0 libwebkit2gtk-4.1-0` (на 20.04 — `libwebkit2gtk-4.0-37`) |
| Debian 12 / 13 | `sudo apt install libgtk-3-0 libwebkit2gtk-4.1-0` |
| Fedora | `sudo dnf install gtk3 webkit2gtk4.1` |
| Arch | `sudo pacman -S gtk3 webkit2gtk-4.1` |

На обычной десктопной установке Ubuntu GTK 3 уже стоит; WebKit2GTK может отсутствовать —
это и есть самая частая причина «AppImage запускается и молча закрывается».
`--self-check` покажет строку `FAIL libwebkit2gtk runtime not found`.

## 3. Если окно пустое / чёрное

WebKit на части связок NVIDIA + Wayland рисует пустое окно через DMABUF. Лечится так:

```bash
./NeonLGControl.AppImage --software-render
# или
NEON_SOFTWARE_RENDER=1 ./NeonLGControl.AppImage
```

Дополнительно можно попробовать:

```bash
GDK_BACKEND=x11 ./NeonLGControl.AppImage          # принудительно X11/XWayland
WEBKIT_DISABLE_COMPOSITING_MODE=1 ./NeonLGControl.AppImage
```

## 4. Сборка AppImage

```bash
# на Ubuntu/Debian-хосте, нужен python3 + pip + git + curl
sudo apt install python3 python3-venv python3-pip \
                 python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 libwebkit2gtk-4.1-0
./scripts/build_appimage.sh            # → dist/NeonLGControl.AppImage
./scripts/build_appimage.sh --strict-check   # упадёт, если self-check внутри AppImage не ОК
```

`build_linux.sh` — тот же скрипт (оставлен для совместимости).

Что делает сборка:

1. `pip install -r requirements.txt pyinstaller`;
2. PyInstaller собирает `dist/NeonLGControl/` (Python + пакеты + `ui.html` + ассеты);
3. в бандл копируется системный пакет `gi` (только если его Python совпадает по ABI
   с тем, которым собирали — иначе честное предупреждение);
4. в `AppDir/usr/lib/girepository-1.0` копируются typelibs: GTK 3, GDK 3, GLib/GObject/Gio,
   Pango, cairo, Atk, Soup 2.4/3.0, WebKit2 4.0/4.1, JavaScriptCore;
5. пишутся `AppRun` (прописывает `GI_TYPELIB_PATH`, `LD_LIBRARY_PATH`) и `.desktop`;
6. appimagetool (maintained, с фолбэком на AppImageKit 13) упаковывает AppImage;
7. готовый AppImage запускается с `--self-check` — в CI это `--strict-check`, то есть
   сборка зелёная только если упакованное приложение действительно может поднять WebKit.

**CI:** Actions → **Build Linux AppImage** → артефакт `NeonLGControl-Linux-AppImage`
(+ `linux-build-logs` при падении). Сборка идёт на `ubuntu-latest` (24.04, glibc 2.39),
поэтому полученный AppImage запускается на 26.04 — glibc там новее.

## 5. Запуск без упаковки (быстрый способ проверки)

```bash
sudo apt install python3 python3-gi gir1.2-gtk-3.0 gir1.2-webkit2-4.1 libwebkit2gtk-4.1-0
./run_linux.sh              # создаст .venv-linux с --system-site-packages и запустит
./run_linux.sh --self-check
```

Этот путь не требует PyInstaller и appimagetool, но требует системный `python3-gi`.

## 6. Диагностика: типовые ошибки

| Симптом | Причина | Решение |
|---|---|---|
| `ModuleNotFoundError: No module named 'gi'` | нет PyGObject для нужного Python | запуск через AppImage (gi внутри) или `sudo apt install python3-gi` |
| `ValueError: Namespace WebKit2 not available` | нет typelib WebKit2 | `sudo apt install gir1.2-webkit2-4.1` |
| `ImportError: libwebkit2gtk-4.1.so.0` | нет самой библиотеки | `sudo apt install libwebkit2gtk-4.1-0` |
| Окно есть, содержимое пустое | DMABUF/композитинг | `--software-render`, `GDK_BACKEND=x11` |
| `Не удалось открыть дисплей` | запуск по SSH без X/Wayland | нужен графический сеанс (`DISPLAY`/`WAYLAND_DISPLAY`) |
| Долгий запуск на Wayland | инициализация WebKit | нормально на первый запуск |
| `Недопустимая инструкция (SIGILL)` сразу, без вывода | бинарники собраны под x86-64-v3 (AVX2), а CPU старее | взять сборку с раннера Ubuntu 24.04 / распаковать `.tar.gz` и запустить `AppRun` |
| Вкладка ANDROID TV: `refused the connection` | на телевизоре выключена отладка ADB или другой порт | включить «Отладка по USB/сети», порт 5555 (см. [android-tv.md](android-tv.md)) |
| `This TV requires ADB pairing` | Android 11+/Google TV с «Отладкой по Wi‑Fi» | сопряжение по коду: `sudo apt install adb`, затем PAIR на вкладке ANDROID TV |

## 7. Ограничения Linux-версии

- VPN/Hotspot/ICS/Happ-TUN — только Windows (нужны `netsh`, OpenVPN-движок, WinRT).
- Установка пакетов на ТВ требует доступа по сети к телевизору (Developer Mode / SDB).
- Android TV / приставки: установка APK по ADB работает без `adb` в системе (протокол
  встроен), но сопряжение с кодом на Android 11+ требует официальный `adb`
  (`sudo apt install adb`). Подробности — [android-tv.md](android-tv.md).
- Профиль WebView (localStorage, куки) хранится в `~/.local/share/NEON_LG_Windows_Project`
  (`$XDG_DATA_HOME/NEON_LG_Windows_Project`), поэтому логин Alem TV переживает перезапуск.
