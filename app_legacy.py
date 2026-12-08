"""Modern 2026 dark-glass PyQt5 application for Windows 8.1, 10 & 11."""
import ctypes
import os
import platform
import queue
import sys
import threading
import webbrowser

from PyQt5.QtCore import Qt, QTimer, QRectF, QRegExp, QSize, QEvent
from PyQt5.QtGui import QColor, QFont, QIcon, QPixmap, QRegExpValidator
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizeGrip,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QSystemTrayIcon,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from alemtv_app import ALEMTV_PORTALS, ALEMTV_DEFAULT_PORTAL
from core import Api, DNS_PRESETS, resource
from samsung_catalog import build_catalog_groups, validate_user_values
from samsung_time_override import DEFAULT_SOURCE_DOMAINS as SAMSUNG_TIME_DEFAULT_SOURCES, TIME_TARGET_PRESETS
from samsung_tv import SAMSUNG_LOCAL_SETS
from ui_qt import (
    ConfAuthDialog,
    ConfirmDialog,
    KpiCard,
    MatrixRainWidget,
    NeonTerminal,
    REGIONS,
    StatusPill,
    SystemTuneDialog,
    TR,
    ToastBanner,
    ToggleSwitch,
    add_elevation,
    build_neon_qss,
)


def _setup_windows_environment():
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    QApplication.setAttribute(Qt.AA_UseSoftwareOpenGL, True)
    if platform.system() == 'Windows':
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('NEON.LGWebOS.Console.2')
        except Exception:
            pass


class NeonWindow(QMainWindow):
    RESIZE_MARGIN = 7

    def __init__(self, api=None):
        super().__init__()
        self.api = api or Api()
        self.settings = self.api.load_settings()
        self.lang = self.settings.get('language', 'ru')
        if self.lang not in TR:
            self.lang = 'ru'

        self.events = queue.Queue()
        self.tv_connected = False
        self.sam_connected = False
        self.his_connected = False
        self.tv_busy = False
        self.sam_busy = False
        self.sam_apps_busy = False
        self.his_busy = False
        self.net_busy = False
        self.and_busy = False
        self.and_connected = False
        self.vpn_state = 'DISCONNECTED'
        self.adapter_map = {}
        self._sam_found_devices = []
        self._sam_catalog_data = None
        self._sam_catalog_groups = []
        self._sam_installed_pkgs = set()
        self._sam_installed_apps = set()
        self._sam_apps_loaded = False
        self._sam_selected_entry = None
        self._sam_selected_is_removed = False
        self._sam_setting_inputs = {}
        self._his_found_devices = []
        self._his_pairing_id = ''
        self._last_inspected_profile = None
        self._last_happ_crypt_uri = ''
        self._happ_state = {}
        self.current_tab = 0
        self._drag_pos = None
        self._resize_edges = None
        self._resize_origin = None
        self._resize_geom = None
        self._force_exit = False

        self.setWindowTitle('NEON — Smart TV & Conf Console')
        self.setWindowFlags(
            Qt.Window
            | Qt.FramelessWindowHint
            | Qt.WindowMinimizeButtonHint
            | Qt.WindowMaximizeButtonHint
            | Qt.WindowSystemMenuHint
        )
        self.setMinimumSize(940, 580)
        init_w, init_h = 1240, 740
        try:
            scr = QApplication.primaryScreen()
            if scr is not None:
                avail = scr.availableGeometry()
                if avail.width() > 0 and avail.height() > 0:
                    init_w = max(940, min(1240, avail.width() - 36))
                    init_h = max(580, min(748, avail.height() - 28))
        except Exception:
            pass
        self.resize(init_w, init_h)

        self._app_icon = self._load_icon()
        if not self._app_icon.isNull():
            self.setWindowIcon(self._app_icon)
            app = QApplication.instance()
            if app is not None:
                app.setWindowIcon(self._app_icon)

        self.backdrop = MatrixRainWidget(self)
        self.backdrop.setMouseTracking(True)
        self.setCentralWidget(self.backdrop)
        self.setStyleSheet(build_neon_qss(resource('assets/chevron_down.png')))

        # Outer horizontal split: Sidebar | Content Area
        self.outer_layout = QHBoxLayout(self.backdrop)
        self.outer_layout.setContentsMargins(1, 1, 1, 1)
        self.outer_layout.setSpacing(0)

        self._build_sidebar()

        right_shell = QWidget()
        right_shell.setObjectName('ScrollContent')
        self.right_layout = QVBoxLayout(right_shell)
        self.right_layout.setContentsMargins(0, 0, 0, 0)
        self.right_layout.setSpacing(0)

        self._build_header()
        self._build_pages()
        self._build_footer()

        self.outer_layout.addWidget(right_shell, 1)

        self.toast = ToastBanner(self.backdrop)
        self._init_tray()
        self._apply_translations()
        self._restore_saved_inputs()
        self._refresh_env_badge()
        self._apply_win32_icons()

        self.log('NEON CONSOLE v2.0  //  READY')
        self.log('──────────────────────────────────────────────────────────')
        win_info = self.api.windows_info()
        self.log(f'[+] Platform: {win_info["label"]} | Admin UAC: {"YES" if self.api.is_admin() else "NO"}')
        if not self.api.is_admin() and win_info['is_windows']:
            self.log('[!] Run as Administrator for Conf routes, Hosted Network & ICS.')

        self._pump_timer = QTimer(self)
        self._pump_timer.timeout.connect(self._pump)
        self._pump_timer.start(220)

        self._boot_timers = []
        self._schedule_boot_timers(win_info['is_windows'])

    def _schedule_boot_timers(self, is_windows):
        """Queue the deferred startup refreshes as owned single-shot timers.

        They are kept as window children (instead of bare ``QTimer.singleShot``
        calls) so that ``_cancel_boot_timers`` can stop them on shutdown and so
        that tests can opt out of time-dependent startup work.
        """
        jobs = []
        if is_windows:
            jobs.append((150, self.refresh_profiles))
        jobs.append((200, self.happ_refresh_ui))
        jobs.append((250, self.run_diagnostics))
        self._boot_timers = []
        for delay_ms, slot in jobs:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(slot)
            timer.start(delay_ms)
            self._boot_timers.append(timer)

    def _cancel_boot_timers(self):
        for timer in getattr(self, '_boot_timers', None) or []:
            try:
                timer.stop()
            except RuntimeError:
                pass
        self._boot_timers = []

    def _load_icon(self):
        ico = QIcon()
        png_path = resource('assets/neon.png')
        ico_path = resource('assets/neon.ico')
        if os.path.isfile(ico_path):
            ico.addFile(ico_path)
        if os.path.isfile(png_path):
            pix = QPixmap(png_path)
            if not pix.isNull():
                for sz in (16, 24, 32, 48, 64, 128, 256):
                    ico.addPixmap(pix.scaled(sz, sz, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        return ico

    def _apply_win32_icons(self):
        if platform.system() != 'Windows':
            return
        ico_path = resource('assets/neon.ico')
        if not os.path.isfile(ico_path):
            return
        try:
            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            IMAGE_ICON = 1
            LR_LOADFROMFILE = 0x0010
            WM_SETICON = 0x0080
            h_small = user32.LoadImageW(None, ico_path, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
            h_big = user32.LoadImageW(None, ico_path, IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
            if h_small:
                user32.SendMessageW(hwnd, WM_SETICON, 0, h_small)
            if h_big:
                user32.SendMessageW(hwnd, WM_SETICON, 1, h_big)
        except Exception:
            pass

    def t(self, key):
        return TR.get(self.lang, TR['en']).get(key, key)

    # ------------------------------------------------------------------
    # Sidebar, Header & Footer
    # ------------------------------------------------------------------
    def _build_sidebar(self):
        self.sidebar = QFrame()
        self.sidebar.setObjectName('Sidebar')
        self.sidebar.setFixedWidth(232)
        self.sidebar.installEventFilter(self)

        lay = QVBoxLayout(self.sidebar)
        lay.setContentsMargins(13, 12, 13, 11)
        lay.setSpacing(8)

        # Brand Header
        brand_row = QHBoxLayout()
        brand_row.setSpacing(10)
        logo = QLabel()
        logo.setFixedSize(38, 38)
        png_path = resource('assets/neon.png')
        if os.path.isfile(png_path):
            logo.setPixmap(QPixmap(png_path).scaled(38, 38, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            logo.setText('N')
            logo.setAlignment(Qt.AlignCenter)
            logo.setStyleSheet('background:#133124;border:1px solid #2b664b;border-radius:10px;color:#72ffab;font-size:18px;font-weight:bold;')
        brand_row.addWidget(logo)

        bcol = QVBoxLayout()
        bcol.setSpacing(2)
        top_t = QHBoxLayout()
        top_t.setSpacing(6)
        self.brand_name = QLabel('NEON')
        self.brand_name.setObjectName('BrandName')
        self.ver_chip = QLabel('v2.0')
        self.ver_chip.setObjectName('VersionChip')
        top_t.addWidget(self.brand_name)
        top_t.addWidget(self.ver_chip)
        top_t.addStretch(1)
        self.brand_sub = QLabel('')
        self.brand_sub.setObjectName('BrandSub')
        bcol.addLayout(top_t)
        bcol.addWidget(self.brand_sub)
        brand_row.addLayout(bcol)
        lay.addLayout(brand_row)

        # Navigation Buttons (tab_buttons[i] matches stack index i; the display order below
        # places Samsung Apps and Android TV next to their sibling TV sections)
        self.tab_buttons = []
        icons = ['▣', '◈', '◆', '◉', '✦', '☎', '⊞', '▤']
        for idx, glyph in enumerate(icons):
            btn = QPushButton(glyph)
            btn.setObjectName('SideNavBtn')
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _chk=False, i=idx: self.switch_tab(i))
            self.tab_buttons.append(btn)
        for vis_idx in (0, 1, 6, 2, 7, 3, 4, 5):
            lay.addWidget(self.tab_buttons[vis_idx])

        # Live Telemetry Mini Widget inside Sidebar
        tele = QFrame()
        tele.setObjectName('SideWidget')
        tl = QVBoxLayout(tele)
        tl.setContentsMargins(11, 9, 11, 9)
        tl.setSpacing(5)
        self.side_status_cap = QLabel()
        self.side_status_cap.setObjectName('SectionCap')
        tl.addWidget(self.side_status_cap)

        self.side_tv_lbl, self.side_tv_dot = self._make_telemetry_row(tl)
        self.side_sam_lbl, self.side_sam_dot = self._make_telemetry_row(tl)
        self.side_his_lbl, self.side_his_dot = self._make_telemetry_row(tl)
        self.side_vpn_lbl, self.side_vpn_dot = self._make_telemetry_row(tl)
        self.side_hs_lbl, self.side_hs_dot = self._make_telemetry_row(tl)
        self.side_eth_lbl, self.side_eth_dot = self._make_telemetry_row(tl)
        lay.addWidget(tele)

        lay.addStretch(1)

        # FX Toggle Switch
        fx_card = QFrame()
        fx_card.setObjectName('SideWidget')
        fl = QVBoxLayout(fx_card)
        fl.setContentsMargins(11, 8, 11, 8)
        fl.setSpacing(7)
        self.fx_switch = ToggleSwitch('', checked=True, on_change=self._on_fx_toggled)
        fl.addWidget(self.fx_switch)

        lang_row = QHBoxLayout()
        lang_row.setSpacing(8)
        self.lang_btn = QPushButton('RU / EN')
        self.lang_btn.setObjectName('LangBtn')
        self.lang_btn.setCursor(Qt.PointingHandCursor)
        self.lang_btn.clicked.connect(self.toggle_language)
        lang_row.addWidget(self.lang_btn, 1)
        fl.addLayout(lang_row)
        lay.addWidget(fx_card)

        self.env_badge = QLabel('Windows · Checking')
        self.env_badge.setObjectName('EnvBadge')
        self.env_badge.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.env_badge)

        self.outer_layout.addWidget(self.sidebar)

    def _make_telemetry_row(self, parent_lay):
        row = QHBoxLayout()
        row.setSpacing(8)
        dot = QLabel('●')
        dot.setStyleSheet('color:#5a6e7a;font-size:9px;background:transparent;')
        lbl = QLabel('')
        lbl.setStyleSheet('color:#9ab0bd;font-size:12px;')
        row.addWidget(dot)
        row.addWidget(lbl, 1)
        parent_lay.addLayout(row)
        return lbl, dot

    def _build_header(self):
        self.topbar = QFrame()
        self.topbar.setObjectName('TopHeader')
        self.topbar.setFixedHeight(62)
        self.topbar.installEventFilter(self)

        lay = QHBoxLayout(self.topbar)
        lay.setContentsMargins(22, 10, 14, 10)
        lay.setSpacing(12)

        tcol = QVBoxLayout()
        tcol.setSpacing(1)
        self.page_title = QLabel('')
        self.page_title.setObjectName('PageTitle')
        self.page_sub = QLabel('')
        self.page_sub.setObjectName('PageSub')
        tcol.addWidget(self.page_title)
        tcol.addWidget(self.page_sub)
        lay.addLayout(tcol, 1)

        self.status_pill = StatusPill('Disconnected')
        lay.addWidget(self.status_pill)

        lay.addSpacing(4)

        min_btn = QPushButton('—')
        min_btn.setObjectName('WinBtn')
        min_btn.setCursor(Qt.PointingHandCursor)
        min_btn.clicked.connect(self.showMinimized)

        self.max_btn = QPushButton('□')
        self.max_btn.setObjectName('WinBtn')
        self.max_btn.setCursor(Qt.PointingHandCursor)
        self.max_btn.clicked.connect(self._toggle_maximize)

        close_btn = QPushButton('✕')
        close_btn.setObjectName('WinCloseBtn')
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(self.close)

        lay.addWidget(min_btn)
        lay.addWidget(self.max_btn)
        lay.addWidget(close_btn)

        self.right_layout.addWidget(self.topbar)

    def _make_card(self, title_attr, step_num, collapsible=True, collapsed=False):
        card = QFrame()
        card.setObjectName('GlassCard')
        add_elevation(card, blur=22, alpha=80)
        outer = QVBoxLayout(card)
        outer.setContentsMargins(15, 12, 15, 13)
        outer.setSpacing(7)
        head = QHBoxLayout()
        head.setSpacing(9)
        badge = QLabel(str(step_num))
        badge.setObjectName('StepBadge')
        badge.setAlignment(Qt.AlignCenter)
        t_lbl = QLabel('')
        t_lbl.setObjectName('CardTitle')
        t_lbl.setWordWrap(True)
        head.addWidget(badge, 0, Qt.AlignTop)
        head.addWidget(t_lbl, 1)

        body = QWidget()
        body.setObjectName('ScrollContent')
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 2, 0, 0)
        lay.setSpacing(8)

        def set_collapsed(state):
            is_col = bool(state)
            body.setVisible(not is_col)
            if card._collapse_btn is not None:
                card._collapse_btn.setText('▸' if is_col else '▾')
            card._collapsed = is_col

        card._body = body
        card._collapsed = False
        card._collapse_btn = None
        card.set_collapsed = set_collapsed

        if collapsible:
            cbtn = QPushButton('▾')
            cbtn.setObjectName('CardCollapseBtn')
            cbtn.setCursor(Qt.PointingHandCursor)
            cbtn.setToolTip('Свернуть / развернуть блок' if self.lang == 'ru' else 'Collapse / expand section')
            cbtn.clicked.connect(lambda _c=False: set_collapsed(not card._collapsed))
            card._collapse_btn = cbtn
            head.addWidget(cbtn, 0, Qt.AlignTop)

        outer.addLayout(head)
        outer.addWidget(body)
        if collapsed:
            set_collapsed(True)
        setattr(self, title_attr, t_lbl)
        return card, lay

    def _wrap_scroll(self, widget, fixed_width=None):
        widget.setMinimumWidth(0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.viewport().setObjectName('ScrollContent')
        scroll.setWidget(widget)
        if fixed_width:
            scroll.setFixedWidth(fixed_width)
        return scroll

    def _make_split_page(self, left_widget, right_widget, left_init=456):
        splitter = QSplitter(Qt.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(8)
        left_widget.setMinimumWidth(330)
        right_widget.setMinimumWidth(360)
        splitter.addWidget(left_widget)
        splitter.addWidget(right_widget)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([left_init, 680])
        return splitter

    def _make_seg_bar(self, segments, cards_all):
        bar = QFrame()
        bar.setObjectName('SegBar')
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(4)
        grp = QButtonGroup(bar)
        grp.setExclusive(True)

        def apply_mode(mode_key):
            target = next((s for s in segments if s[0] == mode_key), segments[0])
            vis_set = set(target[2])
            expand_set = set(target[3]) if len(target) > 3 else set()
            for card in cards_all:
                show = card in vis_set
                card.setVisible(show)
                if show and card in expand_set and hasattr(card, 'set_collapsed'):
                    card.set_collapsed(False)

        for idx, seg in enumerate(segments):
            key, attr_name = seg[0], seg[1]
            btn = QPushButton()
            btn.setObjectName('SegBtn')
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            if idx == 0:
                btn.setChecked(True)
            btn.clicked.connect(lambda _c=False, k=key: apply_mode(k))
            grp.addButton(btn)
            lay.addWidget(btn, 1)
            setattr(self, attr_name, btn)

        bar._apply_mode = apply_mode
        return bar

    # ------------------------------------------------------------------
    # Pages
    # ------------------------------------------------------------------
    def _build_pages(self):
        self.stack = QStackedWidget()
        self.right_layout.addWidget(self.stack, 1)

        self._build_tv_page()
        self._build_samsung_page()
        self._build_hisense_page()
        self._build_vpn_page()
        self._build_diag_page()
        self._build_callback_page()
        self._build_samsung_apps_page()
        self._build_android_page()

        for cb in self.stack.findChildren(QComboBox):
            cb.setFocusPolicy(Qt.StrongFocus)
            cb.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(6)
            cb.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            cb.setMinimumWidth(0)
            cb.installEventFilter(self)

        for le in self.stack.findChildren(QLineEdit):
            if le.maximumWidth() > 200:
                le.setMinimumWidth(0)

        for scroll in self.stack.findChildren(QScrollArea):
            w = scroll.widget()
            if w is not None:
                for btn in w.findChildren(QPushButton):
                    if btn.maximumWidth() > 200:
                        btn.setMinimumWidth(0)
                for lbl in w.findChildren(QLabel):
                    if lbl.objectName() in ('FieldLabel', 'HintLabel'):
                        lbl.setWordWrap(True)
                        lbl.setMinimumWidth(0)

        self.switch_tab(0)

    def _build_tv_page(self):
        page = QWidget()
        grid = QHBoxLayout(page)
        grid.setContentsMargins(20, 16, 20, 12)
        grid.setSpacing(16)

        left_inner = QWidget()
        left_inner.setObjectName('ScrollContent')
        left = QVBoxLayout(left_inner)
        left.setContentsMargins(0, 0, 6, 0)
        left.setSpacing(12)

        # Card 1: Connection
        conn_card, cl = self._make_card('lbl_card_conn', 1)
        self.lbl_ip = QLabel()
        self.lbl_ip.setObjectName('FieldLabel')
        self.tv_ip = QLineEdit()
        self.tv_ip.setPlaceholderText('192.168.1.42')
        cl.addWidget(self.lbl_ip)
        cl.addWidget(self.tv_ip)

        self.lbl_tv_pass = QLabel()
        self.lbl_tv_pass.setObjectName('FieldLabel')
        cl.addWidget(self.lbl_tv_pass)
        pass_row = QHBoxLayout()
        pass_row.setSpacing(6)
        self.tv_pass = QLineEdit()
        self.tv_pass.setEchoMode(QLineEdit.Password)
        self.tv_pass_eye = QPushButton('SHOW')
        self.tv_pass_eye.setObjectName('EyeBtn')
        self.tv_pass_eye.setCursor(Qt.PointingHandCursor)
        self.tv_pass_eye.clicked.connect(lambda: self._toggle_echo(self.tv_pass, self.tv_pass_eye))
        pass_row.addWidget(self.tv_pass, 1)
        pass_row.addWidget(self.tv_pass_eye)
        cl.addLayout(pass_row)

        self.chk_os26 = ToggleSwitch('')
        cl.addWidget(self.chk_os26)

        self.hint_tv = QLabel()
        self.hint_tv.setObjectName('HintLabel')
        self.hint_tv.setWordWrap(True)
        cl.addWidget(self.hint_tv)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_connect_tv = QPushButton()
        self.btn_connect_tv.setObjectName('PrimaryBtn')
        self.btn_connect_tv.setCursor(Qt.PointingHandCursor)
        self.btn_connect_tv.clicked.connect(self.connect_tv)

        self.btn_disconnect_tv = QPushButton()
        self.btn_disconnect_tv.setObjectName('GhostBtn')
        self.btn_disconnect_tv.setCursor(Qt.PointingHandCursor)
        self.btn_disconnect_tv.setEnabled(False)
        self.btn_disconnect_tv.clicked.connect(self.disconnect_tv)

        btn_row.addWidget(self.btn_connect_tv, 2)
        btn_row.addWidget(self.btn_disconnect_tv, 1)
        cl.addLayout(btn_row)
        left.addWidget(conn_card)

        remote_card, remote_layout = self._make_card('lbl_card_lg_remote', 0)
        self.lbl_card_lg_remote.setText('ПУЛЬТ LG / LG REMOTE')
        remote_note = QLabel('TV и компьютер должны быть в одной сети. При подключении подтвердите запрос на ТВ. Developer Mode не нужен.')
        remote_note.setObjectName('HintLabel')
        remote_note.setWordWrap(True)
        remote_layout.addWidget(remote_note)
        row = QHBoxLayout()
        for title, action in [('Подключить пульт', self._lg_remote_connect), ('Отключить', self._lg_remote_disconnect)]:
            button = QPushButton(title)
            button.setObjectName('PrimaryBtn' if title == 'Подключить пульт' else 'GhostBtn')
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(action)
            row.addWidget(button)
        remote_layout.addLayout(row)
        self.lg_remote_status = QLabel('Пульт: отключён')
        self.lg_remote_status.setObjectName('HintLabel')
        remote_layout.addWidget(self.lg_remote_status)
        buttons = QGridLayout()
        for title, key, r, c in [('', '', 0, 0), ('▲', 'up', 0, 1), ('HOME', 'home', 0, 2), ('◀', 'left', 1, 0), ('OK', 'ok', 1, 1), ('▶', 'right', 1, 2), ('BACK', 'back', 2, 0), ('▼', 'down', 2, 1), ('MENU', 'menu', 2, 2), ('VOL −', 'volume_down', 3, 0), ('MUTE', 'mute', 3, 1), ('VOL +', 'volume_up', 3, 2), ('CH −', 'channel_down', 4, 0), ('▶ / ❚❚', 'play', 4, 1), ('CH +', 'channel_up', 4, 2)]:
            if not key:
                continue
            button = QPushButton(title)
            button.setObjectName('SamKeyPrimary' if key in ('up', 'down', 'left', 'right', 'ok') else 'SamKeyBtn')
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda checked=False, k=key: self._lg_remote_key(k))
            buttons.addWidget(button, r, c)
        remote_layout.addLayout(buttons)
        left.addWidget(remote_card)

        # Card 2: Region Target
        reg_card, rl = self._make_card('lbl_card_reg', 2)
        self.lbl_area = QLabel()
        self.lbl_area.setObjectName('FieldLabel')
        self.region_combo = QComboBox()
        self.region_combo.currentIndexChanged.connect(self._on_region_changed)
        rl.addWidget(self.lbl_area)
        rl.addWidget(self.region_combo)

        self.lbl_area_custom = QLabel()
        self.lbl_area_custom.setObjectName('FieldLabel')
        self.region_code_input = QLineEdit()
        self.region_code_input.setValidator(QRegExpValidator(QRegExp(r'^[0-9]{0,10}$')))
        self.region_code_input.setStyleSheet('font-family:"Consolas","Cascadia Mono",monospace;font-weight:bold;letter-spacing:0.6px;')
        self.region_code_input.textChanged.connect(self._on_region_code_edited)
        rl.addWidget(self.lbl_area_custom)
        rl.addWidget(self.region_code_input)

        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.btn_read = QPushButton()
        self.btn_read.setObjectName('NormalBtn')
        self.btn_read.setCursor(Qt.PointingHandCursor)
        self.btn_read.clicked.connect(lambda: self.tv_action('read'))

        self.btn_verify = QPushButton()
        self.btn_verify.setObjectName('NormalBtn')
        self.btn_verify.setCursor(Qt.PointingHandCursor)
        self.btn_verify.clicked.connect(lambda: self.tv_action('verify'))

        act_row.addWidget(self.btn_read)
        act_row.addWidget(self.btn_verify)
        rl.addLayout(act_row)

        self.btn_write = QPushButton()
        self.btn_write.setObjectName('PrimaryBtn')
        self.btn_write.setCursor(Qt.PointingHandCursor)
        self.btn_write.clicked.connect(self.write_region)
        rl.addWidget(self.btn_write)

        self.warn_nvram = QLabel()
        self.warn_nvram.setObjectName('WarnBox')
        self.warn_nvram.setWordWrap(True)
        rl.addWidget(self.warn_nvram)
        left.addWidget(reg_card)

        # Card 3: Belet TV App (belet.tm)
        belet_card, bl = self._make_card('lbl_belet', 3)
        bh = QHBoxLayout()
        bh.setSpacing(10)
        b_ico = QLabel()
        b_ico.setFixedSize(40, 40)
        belet_px_path = resource('assets/belet_ui.png')
        if os.path.isfile(belet_px_path):
            b_ico.setPixmap(QPixmap(belet_px_path).scaled(40, 40, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.belet_desc = QLabel()
        self.belet_desc.setObjectName('HintLabel')
        self.belet_desc.setWordWrap(True)
        bh.addWidget(b_ico, 0, Qt.AlignTop)
        bh.addWidget(self.belet_desc, 1)
        bl.addLayout(bh)

        self.btn_belet_install = QPushButton()
        self.btn_belet_install.setObjectName('PrimaryBtn')
        self.btn_belet_install.setCursor(Qt.PointingHandCursor)
        self.btn_belet_install.clicked.connect(self.install_belet)
        bl.addWidget(self.btn_belet_install)
        b_row = QHBoxLayout()
        b_row.setSpacing(8)
        self.btn_belet_launch = QPushButton()
        self.btn_belet_launch.setObjectName('NormalBtn')
        self.btn_belet_launch.setCursor(Qt.PointingHandCursor)
        self.btn_belet_launch.clicked.connect(self.launch_belet)
        self.btn_belet_remove = QPushButton()
        self.btn_belet_remove.setObjectName('DangerBtn')
        self.btn_belet_remove.setCursor(Qt.PointingHandCursor)
        self.btn_belet_remove.clicked.connect(self.remove_belet)
        b_row.addWidget(self.btn_belet_launch, 1)
        b_row.addWidget(self.btn_belet_remove, 1)
        bl.addLayout(b_row)

        # New native Belet client (Tizen UI packaged for webOS, tm.belet.neonclient)
        self.belet_lg_hint = QLabel()
        self.belet_lg_hint.setObjectName('HintLabel')
        self.belet_lg_hint.setWordWrap(True)
        bl.addWidget(self.belet_lg_hint)
        self.btn_belet_lg_install = QPushButton()
        self.btn_belet_lg_install.setObjectName('NormalBtn')
        self.btn_belet_lg_install.setCursor(Qt.PointingHandCursor)
        self.btn_belet_lg_install.clicked.connect(self.install_lg_belet_client)
        bl.addWidget(self.btn_belet_lg_install)
        blg_row = QHBoxLayout()
        blg_row.setSpacing(8)
        self.btn_belet_lg_launch = QPushButton()
        self.btn_belet_lg_launch.setObjectName('NormalBtn')
        self.btn_belet_lg_launch.setCursor(Qt.PointingHandCursor)
        self.btn_belet_lg_launch.clicked.connect(self.launch_lg_belet_client)
        self.btn_belet_lg_remove = QPushButton()
        self.btn_belet_lg_remove.setObjectName('DangerBtn')
        self.btn_belet_lg_remove.setCursor(Qt.PointingHandCursor)
        self.btn_belet_lg_remove.clicked.connect(self.remove_lg_belet_client)
        blg_row.addWidget(self.btn_belet_lg_launch, 1)
        blg_row.addWidget(self.btn_belet_lg_remove, 1)
        bl.addLayout(blg_row)
        self.btn_lg_timesync = QPushButton()
        self.btn_lg_timesync.setObjectName('NormalBtn')
        self.btn_lg_timesync.setCursor(Qt.PointingHandCursor)
        self.btn_lg_timesync.clicked.connect(self.sync_lg_time)
        bl.addWidget(self.btn_lg_timesync)
        self.lg_timesync_hint = QLabel()
        self.lg_timesync_hint.setObjectName('HintLabel')
        self.lg_timesync_hint.setWordWrap(True)
        bl.addWidget(self.lg_timesync_hint)
        lg_clock_row = QHBoxLayout()
        lg_clock_row.setSpacing(10)
        self.btn_lg_clock_on = QPushButton()
        self.btn_lg_clock_on.setObjectName('NormalBtn')
        self.btn_lg_clock_on.setCursor(Qt.PointingHandCursor)
        self.btn_lg_clock_on.clicked.connect(self.install_lg_clock_service)
        self.btn_lg_clock_off = QPushButton()
        self.btn_lg_clock_off.setObjectName('DangerBtn')
        self.btn_lg_clock_off.setCursor(Qt.PointingHandCursor)
        self.btn_lg_clock_off.clicked.connect(self.remove_lg_clock_service)
        lg_clock_row.addWidget(self.btn_lg_clock_on, 1)
        lg_clock_row.addWidget(self.btn_lg_clock_off, 1)
        bl.addLayout(lg_clock_row)
        lg_devmode_row = QHBoxLayout()
        lg_devmode_row.setSpacing(8)
        self.btn_lg_devmode_install = QPushButton()
        self.btn_lg_devmode_install.setObjectName('NormalBtn')
        self.btn_lg_devmode_install.setCursor(Qt.PointingHandCursor)
        self.btn_lg_devmode_install.clicked.connect(self.install_lg_devmode_renewal)
        self.btn_lg_devmode_status = QPushButton()
        self.btn_lg_devmode_status.setObjectName('NormalBtn')
        self.btn_lg_devmode_status.setCursor(Qt.PointingHandCursor)
        self.btn_lg_devmode_status.clicked.connect(self.check_lg_devmode_renewal)
        self.btn_lg_devmode_remove = QPushButton()
        self.btn_lg_devmode_remove.setObjectName('DangerBtn')
        self.btn_lg_devmode_remove.setCursor(Qt.PointingHandCursor)
        self.btn_lg_devmode_remove.clicked.connect(self.remove_lg_devmode_renewal)
        lg_devmode_row.addWidget(self.btn_lg_devmode_install, 1)
        lg_devmode_row.addWidget(self.btn_lg_devmode_status, 1)
        lg_devmode_row.addWidget(self.btn_lg_devmode_remove, 1)
        bl.addLayout(lg_devmode_row)
        left.addWidget(belet_card)

        # Card 4: Alem TV App (telecom.alemtv.tm)
        alem_card, al = self._make_card('lbl_alem', 4)
        ah = QHBoxLayout()
        ah.setSpacing(10)
        a_ico = QLabel()
        a_ico.setFixedSize(40, 40)
        alem_px_path = resource('assets/alemtv_ui.png')
        if os.path.isfile(alem_px_path):
            a_ico.setPixmap(QPixmap(alem_px_path).scaled(40, 40, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.alem_desc = QLabel()
        self.alem_desc.setObjectName('HintLabel')
        self.alem_desc.setWordWrap(True)
        ah.addWidget(a_ico, 0, Qt.AlignTop)
        ah.addWidget(self.alem_desc, 1)
        al.addLayout(ah)

        self.lbl_alem_portal = QLabel()
        self.lbl_alem_portal.setObjectName('FieldLabel')
        al.addWidget(self.lbl_alem_portal)

        self.alem_portal_combo = QComboBox()
        for p in ALEMTV_PORTALS:
            self.alem_portal_combo.addItem(p['name'], p['url'])
        self.alem_portal_combo.setCurrentIndex(self.alem_portal_combo.findData(ALEMTV_DEFAULT_PORTAL))
        al.addWidget(self.alem_portal_combo)

        self.btn_alem_install = QPushButton()
        self.btn_alem_install.setObjectName('PrimaryBtn')
        self.btn_alem_install.setCursor(Qt.PointingHandCursor)
        self.btn_alem_install.clicked.connect(self.install_alem)
        al.addWidget(self.btn_alem_install)

        a_row = QHBoxLayout()
        a_row.setSpacing(8)
        self.btn_alem_launch = QPushButton()
        self.btn_alem_launch.setObjectName('NormalBtn')
        self.btn_alem_launch.setCursor(Qt.PointingHandCursor)
        self.btn_alem_launch.clicked.connect(self.launch_alem)
        self.btn_alem_remove = QPushButton()
        self.btn_alem_remove.setObjectName('DangerBtn')
        self.btn_alem_remove.setCursor(Qt.PointingHandCursor)
        self.btn_alem_remove.clicked.connect(self.remove_alem)
        a_row.addWidget(self.btn_alem_launch, 1)
        a_row.addWidget(self.btn_alem_remove, 1)
        al.addLayout(a_row)
        left.addWidget(alem_card)
        local_card, local_layout = self._make_card('lbl_local_lg_app', 5)
        self.lbl_local_lg_app.setText('УСТАНОВКА IPK ИЗ ФАЙЛА')
        note = QLabel('Только проверенные файлы webOS IPK. Требуется подключение к LG по SSH / Developer Mode. IPK устанавливается без переподписания.')
        note.setObjectName('HintLabel')
        note.setWordWrap(True)
        local_layout.addWidget(note)
        btn = QPushButton('ВЫБРАТЬ IPK И УСТАНОВИТЬ')
        btn.setObjectName('NormalBtn')
        btn.setCursor(Qt.PointingHandCursor)
        btn.clicked.connect(self.install_local_lg_ipk)
        local_layout.addWidget(btn)
        left.addWidget(local_card)
        left.addStretch(1)

        right_shell = QWidget()
        right_shell.setObjectName('ScrollContent')
        right = QVBoxLayout(right_shell)
        right.setContentsMargins(6, 0, 0, 0)
        right.setSpacing(12)

        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(12)
        self.kpi_tv = KpiCard('TV CONNECTION', 'Awaiting device', 'SSH 9922')
        self.kpi_area = KpiCard('SELECTED CODE', '22282', 'US · Verified')
        self.kpi_vpn = KpiCard('CONF & HOTSPOT', 'Idle', 'Conf Engine')
        kpi_row.addWidget(self.kpi_tv, 1)
        kpi_row.addWidget(self.kpi_area, 1)
        kpi_row.addWidget(self.kpi_vpn, 1)
        right.addLayout(kpi_row)

        self.tv_term = NeonTerminal(on_save=self._save_log_dialog)
        right.addWidget(self.tv_term, 1)

        bottom_strip = QHBoxLayout()
        bottom_strip.setSpacing(10)
        self.btn_sys_tune = QPushButton()
        self.btn_sys_tune.setObjectName('NormalBtn')
        self.btn_sys_tune.setCursor(Qt.PointingHandCursor)
        self.btn_sys_tune.clicked.connect(self.open_system_tune)
        self.btn_reboot = QPushButton()
        self.btn_reboot.setObjectName('DangerBtn')
        self.btn_reboot.setCursor(Qt.PointingHandCursor)
        self.btn_reboot.clicked.connect(self.reboot_tv)
        self.reboot_hint = QLabel()
        self.reboot_hint.setObjectName('HintLabel')
        self.reboot_hint.setWordWrap(True)
        bottom_strip.addWidget(self.btn_sys_tune)
        bottom_strip.addWidget(self.btn_reboot)
        bottom_strip.addWidget(self.reboot_hint, 1)
        right.addLayout(bottom_strip)

        grid.addWidget(self._make_split_page(self._wrap_scroll(left_inner), right_shell, left_init=410))
        self.stack.addWidget(page)

    def _build_samsung_page(self):
        page = QWidget()
        grid = QHBoxLayout(page)
        grid.setContentsMargins(20, 14, 20, 12)
        grid.setSpacing(0)

        left_inner = QWidget()
        left_inner.setObjectName('ScrollContent')
        left = QVBoxLayout(left_inner)
        left.setContentsMargins(0, 0, 6, 0)
        left.setSpacing(12)

        # Card 1: Samsung LAN Connection
        c_conn, cl = self._make_card('lbl_sam_conn', 1)
        self.sam_lbl_ip = QLabel()
        self.sam_lbl_ip.setObjectName('FieldLabel')
        cl.addWidget(self.sam_lbl_ip)

        ip_row = QHBoxLayout()
        ip_row.setSpacing(8)
        self.sam_ip = QLineEdit()
        self.sam_ip.setPlaceholderText('192.168.1.101')
        self.sam_ip.editingFinished.connect(self._update_sam_host_ip_label)
        self.sam_ip.textChanged.connect(lambda t: self._sync_sam_ip_fields(t, source='tv'))
        self.btn_sam_scan = QPushButton()
        self.btn_sam_scan.setObjectName('NormalBtn')
        self.btn_sam_scan.setCursor(Qt.PointingHandCursor)
        self.btn_sam_scan.clicked.connect(self.discover_samsung)
        ip_row.addWidget(self.sam_ip, 1)
        ip_row.addWidget(self.btn_sam_scan)
        cl.addLayout(ip_row)

        self.sam_found_box = QFrame()
        fl = QVBoxLayout(self.sam_found_box)
        fl.setContentsMargins(0, 2, 0, 0)
        fl.setSpacing(4)
        self.sam_lbl_found = QLabel()
        self.sam_lbl_found.setObjectName('FieldLabel')
        self.sam_found_combo = QComboBox()
        self.sam_found_combo.currentIndexChanged.connect(self._on_sam_found_selected)
        fl.addWidget(self.sam_lbl_found)
        fl.addWidget(self.sam_found_combo)
        self.sam_found_box.setVisible(False)
        cl.addWidget(self.sam_found_box)

        self.sam_lbl_proto = QLabel()
        self.sam_lbl_proto.setObjectName('FieldLabel')
        self.sam_port_combo = QComboBox()
        self.sam_port_combo.addItem('Auto (8002 WSS → 8001 WS → 55000)', 'auto')
        self.sam_port_combo.addItem('Tizen 2018–2026 · WSS (8002)', '8002')
        self.sam_port_combo.addItem('Tizen 2016–2018 · WS (8001)', '8001')
        self.sam_port_combo.addItem('Legacy Orsay <2014 · TCP (55000)', '55000')
        cl.addWidget(self.sam_lbl_proto)
        cl.addWidget(self.sam_port_combo)

        self.sam_hint_pair = QLabel()
        self.sam_hint_pair.setObjectName('HintLabel')
        self.sam_hint_pair.setWordWrap(True)
        cl.addWidget(self.sam_hint_pair)

        sbtn_row = QHBoxLayout()
        sbtn_row.setSpacing(8)
        self.btn_sam_conn = QPushButton()
        self.btn_sam_conn.setObjectName('PrimaryBtn')
        self.btn_sam_conn.setCursor(Qt.PointingHandCursor)
        self.btn_sam_conn.clicked.connect(self.connect_samsung)
        self.btn_sam_disc = QPushButton()
        self.btn_sam_disc.setObjectName('GhostBtn')
        self.btn_sam_disc.setCursor(Qt.PointingHandCursor)
        self.btn_sam_disc.setEnabled(False)
        self.btn_sam_disc.clicked.connect(self.disconnect_samsung)
        sbtn_row.addWidget(self.btn_sam_conn, 2)
        sbtn_row.addWidget(self.btn_sam_disc, 1)
        cl.addLayout(sbtn_row)
        left.addWidget(c_conn)

        # Card 2: Service Menu & MRT Option / Local Set
        c_svc, sl = self._make_card('lbl_sam_svc', 2)
        self.sam_svc_hint = QLabel()
        self.sam_svc_hint.setObjectName('HintLabel')
        self.sam_svc_hint.setWordWrap(True)
        sl.addWidget(self.sam_svc_hint)

        self.btn_sam_sm = QPushButton()
        self.btn_sam_sm.setObjectName('PrimaryBtn')
        self.btn_sam_sm.setCursor(Qt.PointingHandCursor)
        self.btn_sam_sm.clicked.connect(lambda: self.sam_action('service_menu_factory'))
        sl.addWidget(self.btn_sam_sm)

        sm_row1 = QHBoxLayout()
        sm_row1.setSpacing(8)
        self.btn_sam_3spd = QPushButton()
        self.btn_sam_3spd.setObjectName('NormalBtn')
        self.btn_sam_3spd.setCursor(Qt.PointingHandCursor)
        self.btn_sam_3spd.clicked.connect(lambda: self.sam_action('service_menu_3speed'))
        self.btn_sam_adv = QPushButton()
        self.btn_sam_adv.setObjectName('NormalBtn')
        self.btn_sam_adv.setCursor(Qt.PointingHandCursor)
        self.btn_sam_adv.clicked.connect(lambda: self.sam_action('unlock_advanced_tv'))
        sm_row1.addWidget(self.btn_sam_3spd, 1)
        sm_row1.addWidget(self.btn_sam_adv, 1)
        sl.addLayout(sm_row1)

        sm_row2 = QHBoxLayout()
        sm_row2.setSpacing(8)
        self.btn_sam_opt = QPushButton()
        self.btn_sam_opt.setObjectName('NormalBtn')
        self.btn_sam_opt.setCursor(Qt.PointingHandCursor)
        self.btn_sam_opt.clicked.connect(lambda: self.sam_action('open_option'))
        self.btn_sam_exit = QPushButton()
        self.btn_sam_exit.setObjectName('NormalBtn')
        self.btn_sam_exit.setCursor(Qt.PointingHandCursor)
        self.btn_sam_exit.clicked.connect(lambda: self.sam_action('exit_service_menu'))
        sm_row2.addWidget(self.btn_sam_opt, 1)
        sm_row2.addWidget(self.btn_sam_exit, 1)
        sl.addLayout(sm_row2)

        self.sam_lbl_hosp = QLabel()
        self.sam_lbl_hosp.setObjectName('FieldLabel')
        sl.addWidget(self.sam_lbl_hosp)
        hosp_row = QHBoxLayout()
        hosp_row.setSpacing(6)
        b_h1 = QPushButton('Mute+119')
        b_h1.setObjectName('GhostBtn')
        b_h1.setCursor(Qt.PointingHandCursor)
        b_h1.clicked.connect(lambda: self.sam_action('hospitality_step1'))
        b_h2 = QPushButton('1234+Up')
        b_h2.setObjectName('GhostBtn')
        b_h2.setCursor(Qt.PointingHandCursor)
        b_h2.clicked.connect(lambda: self.sam_action('hospitality_step2'))
        b_h3 = QPushButton('Vol+ 5s')
        b_h3.setObjectName('GhostBtn')
        b_h3.setCursor(Qt.PointingHandCursor)
        b_h3.clicked.connect(lambda: self.sam_action('hospitality_step3'))
        for _b in (b_h1, b_h2, b_h3):
            _b.setStyleSheet('padding: 0 6px; font-size: 11px;')
            hosp_row.addWidget(_b, 1)
        sl.addLayout(hosp_row)

        self.sam_lbl_localset = QLabel()
        self.sam_lbl_localset.setObjectName('FieldLabel')
        sl.addWidget(self.sam_lbl_localset)
        self.sam_localset_combo = QComboBox()
        for code, _en, _ru in SAMSUNG_LOCAL_SETS:
            self.sam_localset_combo.addItem(code, code)
        self.sam_localset_combo.currentIndexChanged.connect(self._on_sam_localset_changed)
        sl.addWidget(self.sam_localset_combo)

        self.sam_localset_hint = QLabel()
        self.sam_localset_hint.setObjectName('HintLabel')
        self.sam_localset_hint.setWordWrap(True)
        sl.addWidget(self.sam_localset_hint)
        left.addWidget(c_svc)

        # Card 3: Belet TV App (Tizen SDB 26101)
        c_sam_belet, sbl = self._make_card('lbl_sam_belet', 3)
        sbh = QHBoxLayout()
        sbh.setSpacing(10)
        sb_ico = QLabel()
        sb_ico.setFixedSize(40, 40)
        sam_belet_px = resource('assets/belet_ui.png')
        if os.path.isfile(sam_belet_px):
            sb_ico.setPixmap(QPixmap(sam_belet_px).scaled(40, 40, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.sam_belet_desc = QLabel()
        self.sam_belet_desc.setObjectName('HintLabel')
        self.sam_belet_desc.setWordWrap(True)
        sbh.addWidget(sb_ico, 0, Qt.AlignTop)
        sbh.addWidget(self.sam_belet_desc, 1)
        sbl.addLayout(sbh)

        self.sam_host_ip_lbl = QLabel()
        self.sam_host_ip_lbl.setStyleSheet(
            'background:#0a181e;color:#7de8ff;border:1px solid #1e4252;border-radius:8px;'
            'padding:6px 10px;font-family:"Consolas",monospace;font-size:11px;font-weight:bold;'
        )
        self.sam_host_ip_lbl.setWordWrap(True)
        sbl.addWidget(self.sam_host_ip_lbl)

        sdb_row = QHBoxLayout()
        sdb_row.setSpacing(8)
        self.btn_sam_sdb_check = QPushButton()
        self.btn_sam_sdb_check.setObjectName('NormalBtn')
        self.btn_sam_sdb_check.setCursor(Qt.PointingHandCursor)
        self.btn_sam_sdb_check.clicked.connect(self.check_samsung_sdb)
        self.btn_sam_cert = QPushButton()
        self.btn_sam_cert.setObjectName('GhostBtn')
        self.btn_sam_cert.setCursor(Qt.PointingHandCursor)
        self.btn_sam_cert.clicked.connect(self.auth_samsung_cert)
        sdb_row.addWidget(self.btn_sam_sdb_check, 1)
        sdb_row.addWidget(self.btn_sam_cert, 1)
        sbl.addLayout(sdb_row)

        self.btn_sam_belet_install = QPushButton()
        self.btn_sam_belet_install.setObjectName('PrimaryBtn')
        self.btn_sam_belet_install.setCursor(Qt.PointingHandCursor)
        self.btn_sam_belet_install.setToolTip('Новый клиент Belet (BeletFilm1) со встроенным обходом сброшенных часов 1970 и HTTPS (ClockProxy).')
        self.btn_sam_belet_install.clicked.connect(self.install_samsung_belet_client)
        sbl.addWidget(self.btn_sam_belet_install)
        self.btn_sam_belet_direct = QPushButton()
        self.btn_sam_belet_direct.setObjectName('NormalBtn')
        self.btn_sam_belet_direct.setCursor(Qt.PointingHandCursor)
        self.btn_sam_belet_direct.setToolTip('Новый клиент Belet (BeletFilm1) без обхода: прямой HTTPS без ClockProxy (для ТВ с точным временем).')
        self.btn_sam_belet_direct.clicked.connect(self.install_samsung_belet_direct_client)
        sbl.addWidget(self.btn_sam_belet_direct)
        sbl_row = QHBoxLayout()
        sbl_row.setSpacing(8)
        self.btn_sam_belet_launch = QPushButton()
        self.btn_sam_belet_launch.setObjectName('NormalBtn')
        self.btn_sam_belet_launch.setCursor(Qt.PointingHandCursor)
        self.btn_sam_belet_launch.clicked.connect(self.launch_samsung_belet_client)
        self.btn_sam_belet_remove = QPushButton()
        self.btn_sam_belet_remove.setObjectName('DangerBtn')
        self.btn_sam_belet_remove.setCursor(Qt.PointingHandCursor)
        self.btn_sam_belet_remove.clicked.connect(self.remove_samsung_belet_client)
        sbl_row.addWidget(self.btn_sam_belet_launch, 1)
        sbl_row.addWidget(self.btn_sam_belet_remove, 1)
        sbl.addLayout(sbl_row)
        left.addWidget(c_sam_belet)

        # Card 4: Alem TV App (Tizen)
        c_sam_alem, sal = self._make_card('lbl_sam_alem', 4)
        sah = QHBoxLayout()
        sah.setSpacing(10)
        sa_ico = QLabel()
        sa_ico.setFixedSize(40, 40)
        sam_alem_px = resource('assets/alemtv_ui.png')
        if os.path.isfile(sam_alem_px):
            sa_ico.setPixmap(QPixmap(sam_alem_px).scaled(40, 40, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.sam_alem_desc = QLabel()
        self.sam_alem_desc.setObjectName('HintLabel')
        self.sam_alem_desc.setWordWrap(True)
        sah.addWidget(sa_ico, 0, Qt.AlignTop)
        sah.addWidget(self.sam_alem_desc, 1)
        sal.addLayout(sah)

        self.lbl_sam_alem_portal = QLabel()
        self.lbl_sam_alem_portal.setObjectName('FieldLabel')
        sal.addWidget(self.lbl_sam_alem_portal)

        self.sam_alem_portal_combo = QComboBox()
        for p in ALEMTV_PORTALS:
            self.sam_alem_portal_combo.addItem(p['name'], p['url'])
        self.sam_alem_portal_combo.setCurrentIndex(self.sam_alem_portal_combo.findData(ALEMTV_DEFAULT_PORTAL))
        sal.addWidget(self.sam_alem_portal_combo)

        self.btn_sam_alem_install = QPushButton()
        self.btn_sam_alem_install.setObjectName('PrimaryBtn')
        self.btn_sam_alem_install.setCursor(Qt.PointingHandCursor)
        self.btn_sam_alem_install.clicked.connect(self.install_samsung_alemtv)
        sal.addWidget(self.btn_sam_alem_install)

        sal_row = QHBoxLayout()
        sal_row.setSpacing(8)
        self.btn_sam_alem_launch = QPushButton()
        self.btn_sam_alem_launch.setObjectName('NormalBtn')
        self.btn_sam_alem_launch.setCursor(Qt.PointingHandCursor)
        self.btn_sam_alem_launch.clicked.connect(self.launch_samsung_alemtv)
        self.btn_sam_alem_remove = QPushButton()
        self.btn_sam_alem_remove.setObjectName('DangerBtn')
        self.btn_sam_alem_remove.setCursor(Qt.PointingHandCursor)
        self.btn_sam_alem_remove.clicked.connect(self.remove_samsung_alemtv)
        sal_row.addWidget(self.btn_sam_alem_launch, 1)
        sal_row.addWidget(self.btn_sam_alem_remove, 1)
        sal.addLayout(sal_row)
        left.addWidget(c_sam_alem)
        local_card, local_layout = self._make_card('lbl_local_sam_app', 5)
        self.lbl_local_sam_app.setText('УСТАНОВКА WGT ИЗ ФАЙЛА')
        note = QLabel('Только проверенные Samsung Tizen web WGT. Пакет будет переподписан; текущая подпись автора заменяется.')
        note.setObjectName('HintLabel')
        note.setWordWrap(True)
        local_layout.addWidget(note)
        btn = QPushButton('ВЫБРАТЬ WGT И УСТАНОВИТЬ')
        btn.setObjectName('NormalBtn')
        btn.setCursor(Qt.PointingHandCursor)
        btn.clicked.connect(self.install_local_samsung_wgt)
        local_layout.addWidget(btn)
        left.addWidget(local_card)

        # Card 6: Samsung Time Domain Override (DNS + /openapi/timesync + NTP)
        c_sam_time, stl = self._make_card('lbl_sam_time', 6, collapsed=True)
        self.sam_time_desc = QLabel()
        self.sam_time_desc.setObjectName('HintLabel')
        self.sam_time_desc.setWordWrap(True)
        stl.addWidget(self.sam_time_desc)

        self.sam_time_lbl_mode = QLabel()
        self.sam_time_lbl_mode.setObjectName('FieldLabel')
        stl.addWidget(self.sam_time_lbl_mode)
        self.sam_time_mode_combo = QComboBox()
        self.sam_time_mode_combo.addItem('NEON Time Gateway (DNS :53 + HTTP :80 + NTP :123)', 'gateway')
        self.sam_time_mode_combo.addItem('Direct DNS A-record rewrite (DNS :53 -> Target IP)', 'dns_direct')
        stl.addWidget(self.sam_time_mode_combo)

        self.sam_time_lbl_target = QLabel()
        self.sam_time_lbl_target.setObjectName('FieldLabel')
        stl.addWidget(self.sam_time_lbl_target)
        self.sam_time_preset_combo = QComboBox()
        for p in TIME_TARGET_PRESETS:
            self.sam_time_preset_combo.addItem(p['label_ru'], p['id'])
        self.sam_time_preset_combo.addItem('Свой домен или IPv4...', 'custom')
        self.sam_time_preset_combo.currentIndexChanged.connect(self._on_sam_time_preset_changed)
        stl.addWidget(self.sam_time_preset_combo)

        self.sam_time_target_input = QLineEdit('time.cloudflare.com')
        self.sam_time_target_input.setPlaceholderText('time.cloudflare.com / pool.ntp.org / 192.168.1.50 / local')
        self.sam_time_target_input.textChanged.connect(self._on_sam_time_target_edited)
        stl.addWidget(self.sam_time_target_input)

        self.sam_time_lbl_sources = QLabel()
        self.sam_time_lbl_sources.setObjectName('FieldLabel')
        stl.addWidget(self.sam_time_lbl_sources)
        self.sam_time_sources_input = QLineEdit(', '.join(SAMSUNG_TIME_DEFAULT_SOURCES))
        self.sam_time_sources_input.setPlaceholderText('time.samsungcloudsolution.com, time.samsungcloudsolution.net')
        stl.addWidget(self.sam_time_sources_input)

        self.sam_time_chk_check = ToggleSwitch('', checked=True)
        self.sam_time_chk_check.lbl.setWordWrap(True)
        stl.addWidget(self.sam_time_chk_check)

        self.sam_time_chk_autostop = ToggleSwitch('', checked=False)
        self.sam_time_chk_autostop.lbl.setWordWrap(True)
        stl.addWidget(self.sam_time_chk_autostop)

        self.sam_time_lbl_upstream = QLabel()
        self.sam_time_lbl_upstream.setObjectName('FieldLabel')
        stl.addWidget(self.sam_time_lbl_upstream)
        self.sam_time_upstream_input = QLineEdit()
        self.sam_time_upstream_input.setPlaceholderText('Auto (1.1.1.1, 8.8.8.8 / NEON DNS)')
        stl.addWidget(self.sam_time_upstream_input)

        self.sam_time_dns_hint_lbl = QLabel()
        self.sam_time_dns_hint_lbl.setStyleSheet(
            'background:#0a181e;color:#7de8ff;border:1px solid #1e4252;border-radius:8px;'
            'padding:6px 10px;font-family:"Consolas",monospace;font-size:11px;font-weight:bold;'
        )
        self.sam_time_dns_hint_lbl.setWordWrap(True)
        stl.addWidget(self.sam_time_dns_hint_lbl)

        self.sam_time_status_lbl = QLabel()
        self.sam_time_status_lbl.setObjectName('HintLabel')
        self.sam_time_status_lbl.setWordWrap(True)
        stl.addWidget(self.sam_time_status_lbl)

        st_btn_row = QHBoxLayout()
        st_btn_row.setSpacing(8)
        self.btn_sam_time_start = QPushButton()
        self.btn_sam_time_start.setObjectName('PrimaryBtn')
        self.btn_sam_time_start.setCursor(Qt.PointingHandCursor)
        self.btn_sam_time_start.clicked.connect(self.start_samsung_time_override)
        self.btn_sam_time_stop = QPushButton()
        self.btn_sam_time_stop.setObjectName('DangerBtn')
        self.btn_sam_time_stop.setCursor(Qt.PointingHandCursor)
        self.btn_sam_time_stop.setEnabled(False)
        self.btn_sam_time_stop.clicked.connect(self.stop_samsung_time_override)
        st_btn_row.addWidget(self.btn_sam_time_start, 2)
        st_btn_row.addWidget(self.btn_sam_time_stop, 1)
        stl.addLayout(st_btn_row)

        st_diag_row = QHBoxLayout()
        st_diag_row.setSpacing(8)
        self.btn_sam_time_sync = QPushButton()
        self.btn_sam_time_sync.setObjectName('NormalBtn')
        self.btn_sam_time_sync.setCursor(Qt.PointingHandCursor)
        self.btn_sam_time_sync.clicked.connect(self.sync_samsung_time_now)
        self.btn_sam_time_diag = QPushButton()
        self.btn_sam_time_diag.setObjectName('NormalBtn')
        self.btn_sam_time_diag.setCursor(Qt.PointingHandCursor)
        self.btn_sam_time_diag.clicked.connect(self.diagnose_samsung_time_reachability)
        st_diag_row.addWidget(self.btn_sam_time_sync, 1)
        st_diag_row.addWidget(self.btn_sam_time_diag, 1)
        stl.addLayout(st_diag_row)

        self.sam_time_note_nopc = QLabel()
        self.sam_time_note_nopc.setObjectName('HintLabel')
        self.sam_time_note_nopc.setWordWrap(True)
        stl.addWidget(self.sam_time_note_nopc)

        self.sam_time_remote_title = QLabel()
        self.sam_time_remote_title.setObjectName('FieldLabel')
        stl.addWidget(self.sam_time_remote_title)

        self.sam_time_lbl_remote_host = QLabel()
        self.sam_time_lbl_remote_host.setObjectName('HintLabel')
        stl.addWidget(self.sam_time_lbl_remote_host)
        self.sam_time_remote_host = QLineEdit()
        self.sam_time_remote_host.setPlaceholderText('192.168.1.1 / 192.168.1.50 / VPS IP')
        stl.addWidget(self.sam_time_remote_host)

        self.sam_time_lbl_remote_user = QLabel()
        self.sam_time_lbl_remote_user.setObjectName('HintLabel')
        stl.addWidget(self.sam_time_lbl_remote_user)
        rem_ssh_row = QHBoxLayout()
        rem_ssh_row.setSpacing(6)
        self.sam_time_remote_user = QLineEdit('root')
        self.sam_time_remote_user.setPlaceholderText('root')
        self.sam_time_remote_port = QLineEdit('22')
        self.sam_time_remote_port.setFixedWidth(64)
        self.sam_time_remote_port.setPlaceholderText('22')
        rem_ssh_row.addWidget(self.sam_time_remote_user, 1)
        rem_ssh_row.addWidget(self.sam_time_remote_port)
        stl.addLayout(rem_ssh_row)

        self.sam_time_lbl_remote_pass = QLabel()
        self.sam_time_lbl_remote_pass.setObjectName('HintLabel')
        stl.addWidget(self.sam_time_lbl_remote_pass)
        rem_pw_row = QHBoxLayout()
        rem_pw_row.setSpacing(6)
        self.sam_time_remote_pass = QLineEdit()
        self.sam_time_remote_pass.setEchoMode(QLineEdit.Password)
        self.sam_time_remote_pass.setPlaceholderText('SSH password')
        btn_st_pw = QPushButton('SHOW')
        btn_st_pw.setObjectName('GhostBtn')
        btn_st_pw.setFixedWidth(62)
        btn_st_pw.clicked.connect(lambda _c=False, b=btn_st_pw: self._toggle_echo(self.sam_time_remote_pass, b))
        rem_pw_row.addWidget(self.sam_time_remote_pass, 1)
        rem_pw_row.addWidget(btn_st_pw)
        stl.addLayout(rem_pw_row)

        self.btn_sam_time_deploy = QPushButton()
        self.btn_sam_time_deploy.setObjectName('PrimaryBtn')
        self.btn_sam_time_deploy.setCursor(Qt.PointingHandCursor)
        self.btn_sam_time_deploy.clicked.connect(self.deploy_samsung_time_remote)
        stl.addWidget(self.btn_sam_time_deploy)

        self.btn_sam_time_export = QPushButton()
        self.btn_sam_time_export.setObjectName('NormalBtn')
        self.btn_sam_time_export.setCursor(Qt.PointingHandCursor)
        self.btn_sam_time_export.clicked.connect(self.export_samsung_time_gateway)
        self.btn_sam_time_snippets = QPushButton()
        self.btn_sam_time_snippets.setObjectName('NormalBtn')
        self.btn_sam_time_snippets.setCursor(Qt.PointingHandCursor)
        self.btn_sam_time_snippets.clicked.connect(self.show_samsung_time_snippets)
        stl.addWidget(self.btn_sam_time_export)
        stl.addWidget(self.btn_sam_time_snippets)

        left.addWidget(c_sam_time)

        left.addStretch(1)

        sam_cards_all = [c_conn, c_svc, c_sam_belet, c_sam_alem, local_card, c_sam_time]
        sam_seg = self._make_seg_bar([
            ('all', 'btn_sam_seg_all', sam_cards_all, []),
            ('ctrl', 'btn_sam_seg_ctrl', [c_conn, c_svc], [c_conn, c_svc]),
            ('apps', 'btn_sam_seg_apps', [c_sam_belet, c_sam_alem, local_card], [c_sam_belet, c_sam_alem, local_card]),
            ('time', 'btn_sam_seg_time', [c_sam_time], [c_sam_time]),
        ], sam_cards_all)

        left_shell = QWidget()
        left_shell.setObjectName('ScrollContent')
        ls_lay = QVBoxLayout(left_shell)
        ls_lay.setContentsMargins(0, 0, 6, 0)
        ls_lay.setSpacing(8)
        ls_lay.addWidget(sam_seg)
        ls_lay.addWidget(self._wrap_scroll(left_inner), 1)

        # Right column: KPIs + Virtual Service Remote + Live Console
        right_shell = QWidget()
        right_shell.setObjectName('ScrollContent')
        right = QVBoxLayout(right_shell)
        right.setContentsMargins(6, 0, 0, 0)
        right.setSpacing(12)

        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(12)
        self.kpi_sam = KpiCard('SAMSUNG TV', 'Awaiting TV', 'LAN 8002 / 8001')
        self.kpi_sam_proto = KpiCard('TRANSPORT / TOKEN', 'Not paired', 'Auto detect')
        self.kpi_sam_country = KpiCard('TV COUNTRY / LANG', '—', 'Read via /api/v2/')
        kpi_row.addWidget(self.kpi_sam, 1)
        kpi_row.addWidget(self.kpi_sam_proto, 1)
        kpi_row.addWidget(self.kpi_sam_country, 1)
        right.addLayout(kpi_row)

        # Virtual Service Remote Card
        rem_card = QFrame()
        rem_card.setObjectName('GlassCard')
        add_elevation(rem_card, blur=20, alpha=70)
        rem_lay = QVBoxLayout(rem_card)
        rem_lay.setContentsMargins(14, 10, 14, 12)
        rem_lay.setSpacing(8)

        r_head = QHBoxLayout()
        r_badge = QLabel('◈')
        r_badge.setObjectName('StepBadge')
        r_badge.setAlignment(Qt.AlignCenter)
        self.sam_remote_title = QLabel()
        self.sam_remote_title.setObjectName('CardTitle')
        self.sam_kb_toggle = ToggleSwitch('', checked=False)
        self.sam_kb_toggle.setMinimumWidth(130)
        r_head.addWidget(r_badge)
        r_head.addWidget(self.sam_remote_title)
        r_head.addStretch(1)
        r_head.addWidget(self.sam_kb_toggle)
        rem_lay.addLayout(r_head)

        pad_split = QHBoxLayout()
        pad_split.setSpacing(14)

        dpad = QGridLayout()
        dpad.setSpacing(5)
        dpad_buttons = [
            (0, 0, 'MENU', 'KEY_MENU', 'SamKeyBtn'),
            (0, 1, '▲', 'KEY_UP', 'SamKeyPrimary'),
            (0, 2, 'INFO', 'KEY_INFO', 'SamKeyBtn'),
            (1, 0, '◀', 'KEY_LEFT', 'SamKeyPrimary'),
            (1, 1, 'OK', 'KEY_ENTER', 'SamKeyPrimary'),
            (1, 2, '▶', 'KEY_RIGHT', 'SamKeyPrimary'),
            (2, 0, 'RETURN', 'KEY_RETURN', 'SamKeyBtn'),
            (2, 1, '▼', 'KEY_DOWN', 'SamKeyPrimary'),
            (2, 2, 'EXIT', 'KEY_EXIT', 'SamKeyBtn'),
        ]
        for r, c, lbl, kcode, obj in dpad_buttons:
            b = QPushButton(lbl)
            b.setObjectName(obj)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, k=kcode: self.sam_key(k))
            dpad.addWidget(b, r, c)

        svc_pad = QGridLayout()
        svc_pad.setSpacing(5)
        svc_buttons = [
            (0, 0, 'FACTORY', lambda: self.sam_key('KEY_FACTORY'), 'SamKeyPrimary'),
            (0, 1, '3SPEED', lambda: self.sam_key('KEY_3SPEED'), 'SamKeyBtn'),
            (0, 2, 'MUTE', lambda: self.sam_key('KEY_MUTE'), 'SamKeyBtn'),
            (1, 0, 'VOL +', lambda: self.sam_key('KEY_VOLUP'), 'SamKeyBtn'),
            (1, 1, 'VOL -', lambda: self.sam_key('KEY_VOLDOWN'), 'SamKeyBtn'),
            (1, 2, 'CH +', lambda: self.sam_key('KEY_CHUP'), 'SamKeyBtn'),
            (2, 0, '0098', lambda: self.sam_action('unlock_advanced_tv'), 'SamKeyBtn'),
            (2, 1, '0038', lambda: self.sam_action('unlock_advanced_mon'), 'SamKeyBtn'),
            (2, 2, 'HOME', lambda: self.sam_key('KEY_HOME'), 'SamKeyBtn'),
            (3, 0, '0', lambda: self.sam_key('KEY_0'), 'SamKeyBtn'),
            (3, 1, '1', lambda: self.sam_key('KEY_1'), 'SamKeyBtn'),
            (3, 2, 'POWER', lambda: self.sam_key('KEY_POWER'), 'SamKeyWarn'),
        ]
        for r, c, lbl, fn, obj in svc_buttons:
            b = QPushButton(lbl)
            b.setObjectName(obj)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(fn)
            svc_pad.addWidget(b, r, c)

        pad_split.addLayout(dpad, 1)
        pad_split.addLayout(svc_pad, 1)
        rem_lay.addLayout(pad_split)

        txt_row = QHBoxLayout()
        txt_row.setSpacing(6)
        self.sam_text_input = QLineEdit()
        self.sam_text_input.setPlaceholderText('1.1.1.1')
        self.sam_text_input.returnPressed.connect(self.sam_send_text)
        self.btn_sam_send_text = QPushButton()
        self.btn_sam_send_text.setObjectName('NormalBtn')
        self.btn_sam_send_text.setCursor(Qt.PointingHandCursor)
        self.btn_sam_send_text.clicked.connect(self.sam_send_text)
        self.btn_sam_hotel = QPushButton()
        self.btn_sam_hotel.setObjectName('GhostBtn')
        self.btn_sam_hotel.setCursor(Qt.PointingHandCursor)
        self.btn_sam_hotel.clicked.connect(lambda: self.sam_action('hospitality_menu'))
        txt_row.addWidget(self.sam_text_input, 2)
        txt_row.addWidget(self.btn_sam_send_text, 1)
        txt_row.addWidget(self.btn_sam_hotel)
        rem_lay.addLayout(txt_row)

        right.addWidget(rem_card)

        self.sam_term = NeonTerminal(on_save=self._save_log_dialog)
        right.addWidget(self.sam_term, 1)

        sam_strip = QGridLayout()
        sam_strip.setSpacing(8)
        self.btn_sam_sys_tune = QPushButton()
        self.btn_sam_sys_tune.setObjectName('NormalBtn')
        self.btn_sam_sys_tune.setCursor(Qt.PointingHandCursor)
        self.btn_sam_sys_tune.clicked.connect(self.open_samsung_system_tune)
        self.btn_sam_smarthub = QPushButton()
        self.btn_sam_smarthub.setObjectName('NormalBtn')
        self.btn_sam_smarthub.setCursor(Qt.PointingHandCursor)
        self.btn_sam_smarthub.clicked.connect(lambda: self.sam_action('smart_hub_region_unlock'))
        self.btn_sam_reset = QPushButton()
        self.btn_sam_reset.setObjectName('DangerBtn')
        self.btn_sam_reset.setCursor(Qt.PointingHandCursor)
        self.btn_sam_reset.clicked.connect(self.sam_factory_reset)
        self.btn_sam_power = QPushButton()
        self.btn_sam_power.setObjectName('NormalBtn')
        self.btn_sam_power.setCursor(Qt.PointingHandCursor)
        self.btn_sam_power.clicked.connect(lambda: self.sam_action('reboot_tv'))
        sam_strip.addWidget(self.btn_sam_sys_tune, 0, 0)
        sam_strip.addWidget(self.btn_sam_smarthub, 0, 1)
        sam_strip.addWidget(self.btn_sam_reset, 1, 0)
        sam_strip.addWidget(self.btn_sam_power, 1, 1)
        sam_strip.setColumnStretch(0, 1)
        sam_strip.setColumnStretch(1, 1)
        right.addLayout(sam_strip)

        grid.addWidget(self._make_split_page(left_shell, right_shell, left_init=436))
        self.stack.addWidget(page)

    def _build_hisense_page(self):
        page = QWidget()
        grid = QHBoxLayout(page)
        grid.setContentsMargins(20, 14, 20, 12)
        grid.setSpacing(0)

        left_inner = QWidget()
        left_inner.setObjectName('ScrollContent')
        left = QVBoxLayout(left_inner)
        left.setContentsMargins(0, 0, 6, 0)
        left.setSpacing(12)

        # Card 1: Connection & PIN Pairing
        c1, l1 = self._make_card('lbl_his_conn', 1)
        self.his_lbl_ip = QLabel()
        self.his_lbl_ip.setObjectName('FieldLabel')
        ip_row = QHBoxLayout()
        ip_row.setSpacing(6)
        self.his_ip = QLineEdit()
        self.his_ip.setPlaceholderText('192.168.1.102')
        self.his_ip.textChanged.connect(lambda: self._refresh_hisense_status_ui())
        self.btn_his_scan = QPushButton()
        self.btn_his_scan.setObjectName('NormalBtn')
        self.btn_his_scan.setCursor(Qt.PointingHandCursor)
        self.btn_his_scan.clicked.connect(self.his_scan)
        ip_row.addWidget(self.his_ip, 1)
        ip_row.addWidget(self.btn_his_scan)
        l1.addWidget(self.his_lbl_ip)
        l1.addLayout(ip_row)

        self.his_found_wrap = QWidget()
        fw_lay = QVBoxLayout(self.his_found_wrap)
        fw_lay.setContentsMargins(0, 2, 0, 2)
        fw_lay.setSpacing(4)
        self.his_lbl_found = QLabel()
        self.his_lbl_found.setObjectName('FieldLabel')
        self.his_found_combo = QComboBox()
        self.his_found_combo.currentIndexChanged.connect(self._on_his_found_selected)
        fw_lay.addWidget(self.his_lbl_found)
        fw_lay.addWidget(self.his_found_combo)
        self.his_found_wrap.setVisible(False)
        l1.addWidget(self.his_found_wrap)

        self.his_lbl_profile = QLabel()
        self.his_lbl_profile.setObjectName('FieldLabel')
        self.his_profile_combo = QComboBox()
        self.his_profile_combo.addItem('Auto (Static → Modern → Middle → RemoteNow)', 'auto')
        self.his_profile_combo.addItem('Static (Legacy / Toshiba)', 'static')
        self.his_profile_combo.addItem('Modern (VIDAA 2022–2026)', 'modern')
        self.his_profile_combo.addItem('Middle (VIDAA Mid)', 'middle')
        self.his_profile_combo.addItem('RemoteNow (Standard)', 'remotenow')
        l1.addWidget(self.his_lbl_profile)
        l1.addWidget(self.his_profile_combo)

        self.his_hint_pair = QLabel()
        self.his_hint_pair.setObjectName('HintLabel')
        self.his_hint_pair.setWordWrap(True)
        l1.addWidget(self.his_hint_pair)

        row_conn = QHBoxLayout()
        row_conn.setSpacing(8)
        self.btn_his_pair = QPushButton()
        self.btn_his_pair.setObjectName('PrimaryBtn')
        self.btn_his_pair.setCursor(Qt.PointingHandCursor)
        self.btn_his_pair.clicked.connect(self.his_start_pairing)
        self.btn_his_forget = QPushButton()
        self.btn_his_forget.setObjectName('GhostBtn')
        self.btn_his_forget.setCursor(Qt.PointingHandCursor)
        self.btn_his_forget.clicked.connect(self.his_forget_pairing)
        row_conn.addWidget(self.btn_his_pair, 2)
        row_conn.addWidget(self.btn_his_forget, 1)
        l1.addLayout(row_conn)

        self.btn_his_plan = QPushButton()
        self.btn_his_plan.setObjectName('NormalBtn')
        self.btn_his_plan.setCursor(Qt.PointingHandCursor)
        self.btn_his_plan.clicked.connect(self.his_run_plan)
        l1.addWidget(self.btn_his_plan)

        self.his_plan_lbl = QLabel()
        self.his_plan_lbl.setObjectName('HintLabel')
        self.his_plan_lbl.setWordWrap(True)
        self.his_plan_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.his_plan_lbl.setVisible(False)
        l1.addWidget(self.his_plan_lbl)

        self.his_pin_wrap = QFrame()
        self.his_pin_wrap.setStyleSheet('background:#0c171d;border:1px solid #2b6e52;border-radius:10px;')
        pw_lay = QVBoxLayout(self.his_pin_wrap)
        pw_lay.setContentsMargins(10, 9, 10, 9)
        pw_lay.setSpacing(6)
        self.his_lbl_pin = QLabel()
        self.his_lbl_pin.setObjectName('FieldLabel')
        pw_lay.addWidget(self.his_lbl_pin)
        pin_row = QHBoxLayout()
        pin_row.setSpacing(6)
        self.his_pin_input = QLineEdit()
        self.his_pin_input.setMaxLength(4)
        self.his_pin_input.setPlaceholderText('0000')
        self.his_pin_input.returnPressed.connect(self.his_confirm_pin)
        self.btn_his_confirm_pin = QPushButton()
        self.btn_his_confirm_pin.setObjectName('PrimaryBtn')
        self.btn_his_confirm_pin.setCursor(Qt.PointingHandCursor)
        self.btn_his_confirm_pin.clicked.connect(self.his_confirm_pin)
        self.btn_his_cancel_pin = QPushButton()
        self.btn_his_cancel_pin.setObjectName('GhostBtn')
        self.btn_his_cancel_pin.setCursor(Qt.PointingHandCursor)
        self.btn_his_cancel_pin.clicked.connect(self.his_cancel_pin)
        pin_row.addWidget(self.his_pin_input, 1)
        pin_row.addWidget(self.btn_his_confirm_pin, 1)
        pin_row.addWidget(self.btn_his_cancel_pin)
        pw_lay.addLayout(pin_row)
        self.his_pin_wrap.setVisible(False)
        l1.addWidget(self.his_pin_wrap)
        left.addWidget(c1)

        # Card 2: Belet TV
        c2, l2 = self._make_card('lbl_his_belet', 2)
        b_head = QHBoxLayout()
        b_head.setSpacing(10)
        b_ico = QLabel()
        b_ico.setFixedSize(36, 36)
        b_ico_path = resource('assets/belet_ui.png')
        if os.path.isfile(b_ico_path):
            b_ico.setPixmap(QPixmap(b_ico_path).scaled(36, 36, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.his_belet_desc = QLabel()
        self.his_belet_desc.setObjectName('HintLabel')
        self.his_belet_desc.setWordWrap(True)
        b_head.addWidget(b_ico)
        b_head.addWidget(self.his_belet_desc, 1)
        l2.addLayout(b_head)

        self.his_lbl_belet_mode = QLabel()
        self.his_lbl_belet_mode.setObjectName('FieldLabel')
        self.his_belet_mode_combo = QComboBox()
        self.his_belet_mode_combo.addItem('Полноценный клиент · Сервер NEON (LAN + Прокси)', 'lan_server')
        self.his_belet_mode_combo.addItem('Полноценный клиент · TV Flash (Память ТВ, без ПК)', 'tv_flash')
        self.his_belet_mode_combo.addItem('Полноценный клиент · Offline Data URI (HTML5)', 'data_url')
        self.his_belet_mode_combo.addItem('Веб-сайт / Свой URL (belet.tm)', 'custom_url')
        self.his_belet_mode_combo.currentIndexChanged.connect(self._on_his_belet_mode_changed)
        l2.addWidget(self.his_lbl_belet_mode)
        l2.addWidget(self.his_belet_mode_combo)

        self.his_belet_url_wrap = QWidget()
        bu_w = QVBoxLayout(self.his_belet_url_wrap)
        bu_w.setContentsMargins(0, 0, 0, 0)
        bu_w.setSpacing(4)
        self.his_lbl_belet_url = QLabel()
        self.his_lbl_belet_url.setObjectName('FieldLabel')
        self.his_belet_url = QLineEdit('https://belet.tm/')
        bu_w.addWidget(self.his_lbl_belet_url)
        bu_w.addWidget(self.his_belet_url)
        self.his_belet_url_wrap.setVisible(False)
        l2.addWidget(self.his_belet_url_wrap)

        b_btns = QHBoxLayout()
        b_btns.setSpacing(8)
        self.btn_his_belet_install = QPushButton()
        self.btn_his_belet_install.setObjectName('PrimaryBtn')
        self.btn_his_belet_install.setCursor(Qt.PointingHandCursor)
        self.btn_his_belet_install.clicked.connect(self.his_install_belet)
        self.btn_his_belet_launch = QPushButton()
        self.btn_his_belet_launch.setObjectName('NormalBtn')
        self.btn_his_belet_launch.setCursor(Qt.PointingHandCursor)
        self.btn_his_belet_launch.clicked.connect(self.his_launch_belet)
        b_btns.addWidget(self.btn_his_belet_install, 2)
        b_btns.addWidget(self.btn_his_belet_launch, 1)
        l2.addLayout(b_btns)
        left.addWidget(c2)

        # Card 3: Alem TV
        c3, l3 = self._make_card('lbl_his_alem', 3)
        a_head = QHBoxLayout()
        a_head.setSpacing(10)
        a_ico = QLabel()
        a_ico.setFixedSize(36, 36)
        a_ico_path = resource('assets/alemtv_ui.png')
        if os.path.isfile(a_ico_path):
            a_ico.setPixmap(QPixmap(a_ico_path).scaled(36, 36, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        self.his_alem_desc = QLabel()
        self.his_alem_desc.setObjectName('HintLabel')
        self.his_alem_desc.setWordWrap(True)
        a_head.addWidget(a_ico)
        a_head.addWidget(self.his_alem_desc, 1)
        l3.addLayout(a_head)

        self.his_lbl_alem_portal = QLabel()
        self.his_lbl_alem_portal.setObjectName('FieldLabel')
        self.his_alem_combo = QComboBox()
        for portal in ALEMTV_PORTALS:
            self.his_alem_combo.addItem(portal['name'], portal['url'])
        self.his_alem_combo.addItem('Свой адрес (URL / IP)', 'custom')
        def_alem_idx = self.his_alem_combo.findData(ALEMTV_DEFAULT_PORTAL)
        if def_alem_idx >= 0:
            self.his_alem_combo.setCurrentIndex(def_alem_idx)
        self.his_alem_combo.currentIndexChanged.connect(self._on_his_alem_portal_changed)
        self.his_alem_custom = QLineEdit()
        self.his_alem_custom.setPlaceholderText('http://192.168.1.50:8080 или http://portal.my.tm')
        self.his_alem_custom.setVisible(False)
        l3.addWidget(self.his_lbl_alem_portal)
        l3.addWidget(self.his_alem_combo)
        l3.addWidget(self.his_alem_custom)

        self.his_lbl_alem_mode = QLabel()
        self.his_lbl_alem_mode.setObjectName('FieldLabel')
        self.his_alem_mode_combo = QComboBox()
        self.his_alem_mode_combo.addItem('Локальный сервер NEON (LAN · Рекомендуется)', 'lan_server')
        self.his_alem_mode_combo.addItem('TV Flash / Браузер ТВ (Открыть / Память ТВ)', 'tv_flash')
        self.his_alem_mode_combo.addItem('Offline Data URI (Без ПК / HTML5)', 'data_url')
        self.his_alem_mode_combo.addItem('Прямой URL портала', 'portal_url')
        l3.addWidget(self.his_lbl_alem_mode)
        l3.addWidget(self.his_alem_mode_combo)

        a_btns = QHBoxLayout()
        a_btns.setSpacing(8)
        self.btn_his_alem_install = QPushButton()
        self.btn_his_alem_install.setObjectName('PrimaryBtn')
        self.btn_his_alem_install.setCursor(Qt.PointingHandCursor)
        self.btn_his_alem_install.clicked.connect(self.his_install_alemtv)
        self.btn_his_alem_launch = QPushButton()
        self.btn_his_alem_launch.setObjectName('NormalBtn')
        self.btn_his_alem_launch.setCursor(Qt.PointingHandCursor)
        self.btn_his_alem_launch.clicked.connect(self.his_launch_alemtv)
        a_btns.addWidget(self.btn_his_alem_install, 2)
        a_btns.addWidget(self.btn_his_alem_launch, 1)
        l3.addLayout(a_btns)
        left.addWidget(c3)

        # Card 4: MSB Callback
        c4, l4 = self._make_card('lbl_his_cb', 4)
        self.his_cb_desc = QLabel()
        self.his_cb_desc.setObjectName('HintLabel')
        self.his_cb_desc.setWordWrap(True)
        l4.addWidget(self.his_cb_desc)

        self.his_lbl_cb_mode = QLabel()
        self.his_lbl_cb_mode.setObjectName('FieldLabel')
        self.his_cb_mode_combo = QComboBox()
        self.his_cb_mode_combo.addItem('Offline Data URI (Без ПК и интернета)', 'data_url')
        self.his_cb_mode_combo.addItem('TV Flash / Браузер ТВ (Память ТВ)', 'tv_flash')
        self.his_cb_mode_combo.addItem('Локальный сервер NEON (LAN)', 'lan_server')
        self.his_cb_mode_combo.addItem('Свой HTTPS / LAN URL', 'custom_url')
        self.his_cb_mode_combo.currentIndexChanged.connect(self._on_his_cb_mode_changed)
        l4.addWidget(self.his_lbl_cb_mode)
        l4.addWidget(self.his_cb_mode_combo)

        self.his_cb_url_wrap = QWidget()
        cb_uw = QVBoxLayout(self.his_cb_url_wrap)
        cb_uw.setContentsMargins(0, 0, 0, 0)
        cb_uw.setSpacing(4)
        self.his_lbl_cb_url = QLabel()
        self.his_lbl_cb_url.setObjectName('FieldLabel')
        self.his_cb_custom_url = QLineEdit()
        self.his_cb_custom_url.setPlaceholderText('https://tvrepair.meryosab.com/callback.html')
        cb_uw.addWidget(self.his_lbl_cb_url)
        cb_uw.addWidget(self.his_cb_custom_url)
        self.his_cb_url_wrap.setVisible(False)
        l4.addWidget(self.his_cb_url_wrap)

        cb_btns = QHBoxLayout()
        cb_btns.setSpacing(8)
        self.btn_his_cb_install = QPushButton()
        self.btn_his_cb_install.setObjectName('PrimaryBtn')
        self.btn_his_cb_install.setCursor(Qt.PointingHandCursor)
        self.btn_his_cb_install.clicked.connect(self.his_install_callback)
        self.btn_his_cb_launch = QPushButton()
        self.btn_his_cb_launch.setObjectName('NormalBtn')
        self.btn_his_cb_launch.setCursor(Qt.PointingHandCursor)
        self.btn_his_cb_launch.clicked.connect(self.his_launch_callback)
        cb_btns.addWidget(self.btn_his_cb_install, 2)
        cb_btns.addWidget(self.btn_his_cb_launch, 1)
        l4.addLayout(cb_btns)
        left.addWidget(c4)

        # Card 5: Custom App & Installed Apps
        c5, l5 = self._make_card('lbl_his_custom', 5, collapsed=True)
        self.his_lbl_custom_id = QLabel()
        self.his_lbl_custom_id.setObjectName('FieldLabel')
        self.his_custom_id = QLineEdit('neon.customapp')
        self.his_lbl_custom_title = QLabel()
        self.his_lbl_custom_title.setObjectName('FieldLabel')
        self.his_custom_title = QLineEdit('My TV App')
        self.his_lbl_custom_url = QLabel()
        self.his_lbl_custom_url.setObjectName('FieldLabel')
        self.his_custom_url = QLineEdit()
        self.his_custom_url.setPlaceholderText('https://example.com/')
        self.his_lbl_custom_icon = QLabel()
        self.his_lbl_custom_icon.setObjectName('FieldLabel')
        self.his_custom_icon = QLineEdit()
        self.his_custom_icon.setPlaceholderText('https://example.com/icon.png')
        l5.addWidget(self.his_lbl_custom_id)
        l5.addWidget(self.his_custom_id)
        l5.addWidget(self.his_lbl_custom_title)
        l5.addWidget(self.his_custom_title)
        l5.addWidget(self.his_lbl_custom_url)
        l5.addWidget(self.his_custom_url)
        l5.addWidget(self.his_lbl_custom_icon)
        l5.addWidget(self.his_custom_icon)

        cu_btns = QHBoxLayout()
        cu_btns.setSpacing(8)
        self.btn_his_custom_install = QPushButton()
        self.btn_his_custom_install.setObjectName('NormalBtn')
        self.btn_his_custom_install.setCursor(Qt.PointingHandCursor)
        self.btn_his_custom_install.clicked.connect(self.his_install_custom)
        self.btn_his_custom_launch = QPushButton()
        self.btn_his_custom_launch.setObjectName('GhostBtn')
        self.btn_his_custom_launch.setCursor(Qt.PointingHandCursor)
        self.btn_his_custom_launch.clicked.connect(self.his_launch_custom)
        cu_btns.addWidget(self.btn_his_custom_install, 2)
        cu_btns.addWidget(self.btn_his_custom_launch, 1)
        l5.addLayout(cu_btns)

        self.his_apps_combo = QComboBox()
        l5.addWidget(self.his_apps_combo)
        ap_btns = QHBoxLayout()
        ap_btns.setSpacing(8)
        self.btn_his_list_apps = QPushButton()
        self.btn_his_list_apps.setObjectName('NormalBtn')
        self.btn_his_list_apps.setCursor(Qt.PointingHandCursor)
        self.btn_his_list_apps.clicked.connect(self.his_list_apps)
        self.btn_his_launch_sel = QPushButton()
        self.btn_his_launch_sel.setObjectName('GhostBtn')
        self.btn_his_launch_sel.setCursor(Qt.PointingHandCursor)
        self.btn_his_launch_sel.clicked.connect(self.his_launch_selected_app)
        ap_btns.addWidget(self.btn_his_list_apps, 1)
        ap_btns.addWidget(self.btn_his_launch_sel, 1)
        l5.addLayout(ap_btns)
        left.addWidget(c5)

        # Card 6: Browser Self-Installer & vidaahub.com Bridge
        c6, l6 = self._make_card('lbl_his_portal', 6, collapsed=True)
        self.his_portal_desc = QLabel()
        self.his_portal_desc.setObjectName('HintLabel')
        self.his_portal_desc.setWordWrap(True)
        l6.addWidget(self.his_portal_desc)

        self.his_portal_status_lbl = QLabel()
        self.his_portal_status_lbl.setStyleSheet('color:#7de8ff;font-family:"Consolas",monospace;font-size:11px;')
        self.his_portal_status_lbl.setWordWrap(True)
        self.his_portal_status_lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
        l6.addWidget(self.his_portal_status_lbl)

        pt_row1 = QHBoxLayout()
        pt_row1.setSpacing(8)
        self.btn_his_portal_start = QPushButton()
        self.btn_his_portal_start.setObjectName('NormalBtn')
        self.btn_his_portal_start.setCursor(Qt.PointingHandCursor)
        self.btn_his_portal_start.clicked.connect(lambda: self.his_start_portal(False))
        self.btn_his_portal_vidaahub = QPushButton()
        self.btn_his_portal_vidaahub.setObjectName('NormalBtn')
        self.btn_his_portal_vidaahub.setCursor(Qt.PointingHandCursor)
        self.btn_his_portal_vidaahub.clicked.connect(lambda: self.his_start_portal(True))
        pt_row1.addWidget(self.btn_his_portal_start, 1)
        pt_row1.addWidget(self.btn_his_portal_vidaahub, 1)
        l6.addLayout(pt_row1)

        pt_row2 = QHBoxLayout()
        pt_row2.setSpacing(8)
        self.btn_his_portal_open_tv = QPushButton()
        self.btn_his_portal_open_tv.setObjectName('PrimaryBtn')
        self.btn_his_portal_open_tv.setCursor(Qt.PointingHandCursor)
        self.btn_his_portal_open_tv.clicked.connect(self.his_open_portal_on_tv)
        self.btn_his_portal_diag = QPushButton()
        self.btn_his_portal_diag.setObjectName('NormalBtn')
        self.btn_his_portal_diag.setCursor(Qt.PointingHandCursor)
        self.btn_his_portal_diag.clicked.connect(self.his_diagnose_portal)
        self.btn_his_portal_stop = QPushButton()
        self.btn_his_portal_stop.setObjectName('DangerBtn')
        self.btn_his_portal_stop.setCursor(Qt.PointingHandCursor)
        self.btn_his_portal_stop.clicked.connect(self.his_stop_portal)
        pt_row2.addWidget(self.btn_his_portal_open_tv, 2)
        pt_row2.addWidget(self.btn_his_portal_diag, 1)
        pt_row2.addWidget(self.btn_his_portal_stop, 1)
        l6.addLayout(pt_row2)
        left.addWidget(c6)

        left.addStretch(1)

        his_cards_all = [c1, c2, c3, c4, c5, c6]
        his_seg = self._make_seg_bar([
            ('all', 'btn_his_seg_all', his_cards_all, []),
            ('ctrl', 'btn_his_seg_ctrl', [c1], [c1]),
            ('apps', 'btn_his_seg_apps', [c2, c3, c4], [c2, c3, c4]),
            ('tools', 'btn_his_seg_tools', [c5, c6], [c5, c6]),
        ], his_cards_all)

        left_shell = QWidget()
        left_shell.setObjectName('ScrollContent')
        ls_lay = QVBoxLayout(left_shell)
        ls_lay.setContentsMargins(0, 0, 6, 0)
        ls_lay.setSpacing(8)
        ls_lay.addWidget(his_seg)
        ls_lay.addWidget(self._wrap_scroll(left_inner), 1)

        # Right Column: KPIs + VIDAA Remote + Terminal
        right_shell = QWidget()
        right_shell.setObjectName('ScrollContent')
        right = QVBoxLayout(right_shell)
        right.setContentsMargins(6, 0, 0, 0)
        right.setSpacing(12)

        kpi_row = QHBoxLayout()
        kpi_row.setSpacing(12)
        self.kpi_his_tv = KpiCard('HISENSE VIDAA', '—', 'MQTT :36669')
        self.kpi_his_pair = KpiCard('PAIRING', '—', 'PIN 4 digits')
        self.kpi_his_portal = KpiCard('PORTAL', '—', 'HTTP / vidaahub')
        kpi_row.addWidget(self.kpi_his_tv)
        kpi_row.addWidget(self.kpi_his_pair)
        kpi_row.addWidget(self.kpi_his_portal)
        right.addLayout(kpi_row)

        rem_card = QFrame()
        rem_card.setObjectName('GlassCard')
        add_elevation(rem_card, blur=20, alpha=70)
        rem_lay = QVBoxLayout(rem_card)
        rem_lay.setContentsMargins(14, 10, 14, 12)
        rem_lay.setSpacing(8)
        r_head = QHBoxLayout()
        r_badge = QLabel('◆')
        r_badge.setObjectName('StepBadge')
        r_badge.setAlignment(Qt.AlignCenter)
        self.his_remote_title = QLabel()
        self.his_remote_title.setObjectName('CardTitle')
        r_head.addWidget(r_badge)
        r_head.addWidget(self.his_remote_title)
        r_head.addStretch(1)
        rem_lay.addLayout(r_head)

        pad_split = QHBoxLayout()
        pad_split.setSpacing(14)
        dpad = QGridLayout()
        dpad.setSpacing(5)
        for r, c, lbl, kcode, obj in [
            (0, 0, 'MENU', 'KEY_MENU', 'SamKeyBtn'),
            (0, 1, '▲', 'KEY_UP', 'SamKeyPrimary'),
            (0, 2, 'INFO', 'KEY_INFO', 'SamKeyBtn'),
            (1, 0, '◀', 'KEY_LEFT', 'SamKeyPrimary'),
            (1, 1, 'OK', 'KEY_OK', 'SamKeyPrimary'),
            (1, 2, '▶', 'KEY_RIGHT', 'SamKeyPrimary'),
            (2, 0, 'BACK', 'KEY_RETURNS', 'SamKeyBtn'),
            (2, 1, '▼', 'KEY_DOWN', 'SamKeyPrimary'),
            (2, 2, 'EXIT', 'KEY_EXIT', 'SamKeyBtn'),
        ]:
            b = QPushButton(lbl)
            b.setObjectName(obj)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, k=kcode: self.his_send_key(k))
            dpad.addWidget(b, r, c)

        svc_pad = QGridLayout()
        svc_pad.setSpacing(5)
        for r, c, lbl, kcode, obj in [
            (0, 0, 'HOME', 'KEY_HOME', 'SamKeyPrimary'),
            (0, 1, 'APPS', 'KEY_APPS', 'SamKeyBtn'),
            (0, 2, 'MUTE', 'KEY_MUTE', 'SamKeyBtn'),
            (1, 0, 'VOL +', 'KEY_VOLUMEUP', 'SamKeyBtn'),
            (1, 1, 'VOL -', 'KEY_VOLUMEDOWN', 'SamKeyBtn'),
            (1, 2, 'CH +', 'KEY_CHANNELUP', 'SamKeyBtn'),
            (2, 0, 'PLAY', 'KEY_PLAY', 'SamKeyBtn'),
            (2, 1, 'PAUSE', 'KEY_PAUSE', 'SamKeyBtn'),
            (2, 2, 'CH -', 'KEY_CHANNELDOWN', 'SamKeyBtn'),
            (3, 0, 'SOURCE', 'KEY_SOURCE', 'SamKeyBtn'),
            (3, 1, 'STOP', 'KEY_STOP', 'SamKeyBtn'),
            (3, 2, 'POWER', 'KEY_POWER', 'SamKeyWarn'),
        ]:
            b = QPushButton(lbl)
            b.setObjectName(obj)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _c=False, k=kcode: self.his_send_key(k))
            svc_pad.addWidget(b, r, c)

        pad_split.addLayout(dpad, 1)
        pad_split.addLayout(svc_pad, 1)
        rem_lay.addLayout(pad_split)
        right.addWidget(rem_card)

        self.his_term = NeonTerminal(on_save=self._save_log_dialog)
        right.addWidget(self.his_term, 1)

        grid.addWidget(self._make_split_page(left_shell, right_shell, left_init=456))
        self.stack.addWidget(page)

    def _build_vpn_page(self):
        page = QWidget()
        grid = QHBoxLayout(page)
        grid.setContentsMargins(20, 14, 20, 12)
        grid.setSpacing(0)

        left_inner = QWidget()
        left_inner.setObjectName('ScrollContent')
        left = QVBoxLayout(left_inner)
        left.setContentsMargins(0, 0, 6, 0)
        left.setSpacing(12)

        # Card 1: Built-in Happ-compatible Proxy & Tunnel (Xray-core + sing-box TUN) + Happ Desktop bridge
        c_happ, l_happ = self._make_card('lbl_happ', 1)
        self.happ_desc = QLabel()
        self.happ_desc.setObjectName('HintLabel')
        self.happ_desc.setWordWrap(True)
        l_happ.addWidget(self.happ_desc)

        self.lbl_happ_input = QLabel()
        self.lbl_happ_input.setObjectName('FieldLabel')
        l_happ.addWidget(self.lbl_happ_input)

        self.happ_input = QLineEdit()
        self.happ_input.returnPressed.connect(self.happ_import_clicked)
        l_happ.addWidget(self.happ_input)

        h_in_row = QHBoxLayout()
        h_in_row.setSpacing(6)
        self.btn_happ_paste = QPushButton()
        self.btn_happ_paste.setObjectName('GhostBtn')
        self.btn_happ_paste.setCursor(Qt.PointingHandCursor)
        self.btn_happ_paste.clicked.connect(self.happ_paste_input)

        self.btn_happ_import = QPushButton()
        self.btn_happ_import.setObjectName('PrimaryBtn')
        self.btn_happ_import.setCursor(Qt.PointingHandCursor)
        self.btn_happ_import.clicked.connect(self.happ_import_clicked)

        self.btn_happ_update = QPushButton()
        self.btn_happ_update.setObjectName('NormalBtn')
        self.btn_happ_update.setCursor(Qt.PointingHandCursor)
        self.btn_happ_update.clicked.connect(self.happ_update_clicked)

        h_in_row.addWidget(self.btn_happ_paste, 1)
        h_in_row.addWidget(self.btn_happ_import, 2)
        h_in_row.addWidget(self.btn_happ_update, 2)
        l_happ.addLayout(h_in_row)

        self.lbl_happ_sub = QLabel()
        self.lbl_happ_sub.setObjectName('FieldLabel')
        l_happ.addWidget(self.lbl_happ_sub)
        h_sub_row = QHBoxLayout()
        h_sub_row.setSpacing(6)
        self.happ_sub_combo = QComboBox()
        self.happ_sub_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.happ_sub_combo.setMinimumContentsLength(10)
        self.happ_sub_combo.currentIndexChanged.connect(self._on_happ_sub_changed)
        self.btn_happ_del_sub = QPushButton()
        self.btn_happ_del_sub.setObjectName('DangerBtn')
        self.btn_happ_del_sub.setCursor(Qt.PointingHandCursor)
        self.btn_happ_del_sub.clicked.connect(self.happ_delete_sub_clicked)
        h_sub_row.addWidget(self.happ_sub_combo, 1)
        h_sub_row.addWidget(self.btn_happ_del_sub)
        l_happ.addLayout(h_sub_row)

        self.happ_sub_info = QLabel()
        self.happ_sub_info.setObjectName('HintLabel')
        self.happ_sub_info.setWordWrap(True)
        self.happ_sub_info.setStyleSheet('color:#88d6b2;font-family:"Consolas",monospace;font-size:11px;')
        l_happ.addWidget(self.happ_sub_info)

        self.lbl_happ_nodes = QLabel()
        self.lbl_happ_nodes.setObjectName('FieldLabel')
        l_happ.addWidget(self.lbl_happ_nodes)

        self.happ_node_list = QListWidget()
        self.happ_node_list.setObjectName('HappNodeList')
        self.happ_node_list.setMinimumHeight(112)
        self.happ_node_list.setMaximumHeight(172)
        self.happ_node_list.itemClicked.connect(self._on_happ_node_clicked)
        self.happ_node_list.itemDoubleClicked.connect(lambda _item: self.happ_connect_clicked())
        l_happ.addWidget(self.happ_node_list)

        h_ping_row = QHBoxLayout()
        h_ping_row.setSpacing(6)
        self.btn_happ_ping = QPushButton()
        self.btn_happ_ping.setObjectName('NormalBtn')
        self.btn_happ_ping.setCursor(Qt.PointingHandCursor)
        self.btn_happ_ping.clicked.connect(self.happ_ping_clicked)

        self.btn_happ_best = QPushButton()
        self.btn_happ_best.setObjectName('GhostBtn')
        self.btn_happ_best.setCursor(Qt.PointingHandCursor)
        self.btn_happ_best.clicked.connect(self.happ_best_clicked)

        h_ping_row.addWidget(self.btn_happ_ping, 1)
        h_ping_row.addWidget(self.btn_happ_best, 1)
        l_happ.addLayout(h_ping_row)

        h_act_row = QHBoxLayout()
        h_act_row.setSpacing(8)
        self.btn_happ_conn = QPushButton()
        self.btn_happ_conn.setObjectName('PrimaryBtn')
        self.btn_happ_conn.setCursor(Qt.PointingHandCursor)
        self.btn_happ_conn.clicked.connect(self.happ_connect_clicked)

        self.btn_happ_disc = QPushButton()
        self.btn_happ_disc.setObjectName('DangerBtn')
        self.btn_happ_disc.setCursor(Qt.PointingHandCursor)
        self.btn_happ_disc.clicked.connect(self.disconnect_vpn)

        h_act_row.addWidget(self.btn_happ_conn, 2)
        h_act_row.addWidget(self.btn_happ_disc, 1)
        l_happ.addLayout(h_act_row)

        h_stat_row = QHBoxLayout()
        h_stat_row.setSpacing(8)
        self.happ_inline_badge = QLabel('IDLE')
        self.happ_inline_badge.setObjectName('InlineBadgeIdle')
        self.happ_stat_val = QLabel('DISCONNECTED')
        self.happ_stat_val.setStyleSheet('color:#8fa4b2;font-family:"Consolas",monospace;font-size:11px;font-weight:bold;')
        h_stat_row.addWidget(self.happ_inline_badge, 0)
        h_stat_row.addWidget(self.happ_stat_val, 1)
        l_happ.addLayout(h_stat_row)

        h_opts_row = QHBoxLayout()
        h_opts_row.setSpacing(8)
        hm_col = QVBoxLayout()
        hm_col.setSpacing(4)
        self.lbl_happ_mode = QLabel()
        self.lbl_happ_mode.setObjectName('FieldLabel')
        self.happ_mode_combo = QComboBox()
        self.happ_mode_combo.addItem('TUN (System + TV)', 'tun')
        self.happ_mode_combo.addItem('Mixed (TUN + Proxy)', 'mixed')
        self.happ_mode_combo.addItem('Proxy Only (HTTP/SOCKS)', 'proxy')
        self.happ_mode_combo.currentIndexChanged.connect(self.happ_settings_changed)
        hm_col.addWidget(self.lbl_happ_mode)
        hm_col.addWidget(self.happ_mode_combo)

        hr_col = QVBoxLayout()
        hr_col.setSpacing(4)
        self.lbl_happ_route = QLabel()
        self.lbl_happ_route.setObjectName('FieldLabel')
        self.happ_route_combo = QComboBox()
        self.happ_route_combo.addItem('Bypass RU + LAN', 'bypass_lan_ru')
        self.happ_route_combo.addItem('Global (All)', 'global')
        self.happ_route_combo.addItem('Custom (happ://routing)', 'custom')
        self.happ_route_combo.currentIndexChanged.connect(self.happ_settings_changed)
        hr_col.addWidget(self.lbl_happ_route)
        hr_col.addWidget(self.happ_route_combo)

        h_opts_row.addLayout(hm_col, 1)
        h_opts_row.addLayout(hr_col, 1)
        l_happ.addLayout(h_opts_row)

        self.chk_happ_frag = ToggleSwitch('', on_change=lambda _c: self.happ_settings_changed())
        self.chk_happ_hwid = ToggleSwitch('', checked=True, on_change=lambda _c: self.happ_settings_changed())
        self.chk_happ_sysproxy = ToggleSwitch('', checked=True, on_change=lambda _c: self.happ_settings_changed())
        self.chk_happ_lan = ToggleSwitch('', on_change=lambda _c: self.happ_settings_changed())
        l_happ.addWidget(self.chk_happ_frag)
        l_happ.addWidget(self.chk_happ_hwid)
        l_happ.addWidget(self.chk_happ_sysproxy)
        l_happ.addWidget(self.chk_happ_lan)

        self.happ_lan_hint = QLabel()
        self.happ_lan_hint.setObjectName('HintLabel')
        self.happ_lan_hint.setWordWrap(True)
        self.happ_lan_hint.setStyleSheet('color:#36e2ff;font-family:"Consolas",monospace;font-size:11px;')
        self.happ_lan_hint.setVisible(False)
        l_happ.addWidget(self.happ_lan_hint)

        self.happ_desktop_lbl = QLabel()
        self.happ_desktop_lbl.setObjectName('HintLabel')
        self.happ_desktop_lbl.setWordWrap(True)
        l_happ.addWidget(self.happ_desktop_lbl)

        self.btn_happ_desktop = QPushButton()
        self.btn_happ_desktop.setObjectName('GhostBtn')
        self.btn_happ_desktop.setCursor(Qt.PointingHandCursor)
        self.btn_happ_desktop.clicked.connect(self.happ_open_desktop_clicked)
        l_happ.addWidget(self.btn_happ_desktop)

        left.addWidget(c_happ)

        # Card 2: OpenVPN (.ovpn)
        c1, l1 = self._make_card('lbl_vpn1', 2)
        self.vpn_card1_desc = QLabel()
        self.vpn_card1_desc.setObjectName('HintLabel')
        self.vpn_card1_desc.setWordWrap(True)
        l1.addWidget(self.vpn_card1_desc)

        self.lbl_profile = QLabel()
        self.lbl_profile.setObjectName('FieldLabel')
        l1.addWidget(self.lbl_profile)
        self.profile_combo = QComboBox()
        self.profile_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.profile_combo.setMinimumContentsLength(10)
        self.profile_combo.currentTextChanged.connect(self._on_profile_changed)
        l1.addWidget(self.profile_combo)

        pr_row = QHBoxLayout()
        pr_row.setSpacing(8)
        self.btn_browse = QPushButton()
        self.btn_browse.setObjectName('GhostBtn')
        self.btn_browse.setCursor(Qt.PointingHandCursor)
        self.btn_browse.clicked.connect(self.browse_profile)

        self.btn_refresh_prof = QPushButton()
        self.btn_refresh_prof.setObjectName('NormalBtn')
        self.btn_refresh_prof.setCursor(Qt.PointingHandCursor)
        self.btn_refresh_prof.clicked.connect(self.refresh_profiles)

        pr_row.addWidget(self.btn_browse)
        pr_row.addWidget(self.btn_refresh_prof)
        l1.addLayout(pr_row)

        self.vpn_auth_box = QFrame()
        self.vpn_auth_box.setObjectName('AuthBox')
        self.vpn_auth_box.setVisible(False)
        al = QVBoxLayout(self.vpn_auth_box)
        al.setContentsMargins(12, 10, 12, 10)
        al.setSpacing(6)

        self.vpn_auth_user_wrap = QWidget()
        ul = QVBoxLayout(self.vpn_auth_user_wrap)
        ul.setContentsMargins(0, 0, 0, 0)
        ul.setSpacing(6)
        self.lbl_vpn_user = QLabel()
        self.lbl_vpn_user.setObjectName('FieldLabel')
        self.vpn_user = QLineEdit()
        self.lbl_vpn_pass = QLabel()
        self.lbl_vpn_pass.setObjectName('FieldLabel')
        vp_row = QHBoxLayout()
        vp_row.setSpacing(6)
        self.vpn_pass = QLineEdit()
        self.vpn_pass.setEchoMode(QLineEdit.Password)
        self.vpn_pass_eye = QPushButton('SHOW')
        self.vpn_pass_eye.setObjectName('EyeBtn')
        self.vpn_pass_eye.setCursor(Qt.PointingHandCursor)
        self.vpn_pass_eye.clicked.connect(lambda: self._toggle_echo(self.vpn_pass, self.vpn_pass_eye))
        vp_row.addWidget(self.vpn_pass, 1)
        vp_row.addWidget(self.vpn_pass_eye)
        ul.addWidget(self.lbl_vpn_user)
        ul.addWidget(self.vpn_user)
        ul.addWidget(self.lbl_vpn_pass)
        ul.addLayout(vp_row)
        al.addWidget(self.vpn_auth_user_wrap)

        self.vpn_auth_key_wrap = QWidget()
        kl = QVBoxLayout(self.vpn_auth_key_wrap)
        kl.setContentsMargins(0, 0, 0, 0)
        kl.setSpacing(6)
        self.lbl_vpn_key_pass = QLabel()
        self.lbl_vpn_key_pass.setObjectName('FieldLabel')
        kp_row = QHBoxLayout()
        kp_row.setSpacing(6)
        self.vpn_key_pass = QLineEdit()
        self.vpn_key_pass.setEchoMode(QLineEdit.Password)
        self.vpn_key_pass_eye = QPushButton('SHOW')
        self.vpn_key_pass_eye.setObjectName('EyeBtn')
        self.vpn_key_pass_eye.setCursor(Qt.PointingHandCursor)
        self.vpn_key_pass_eye.clicked.connect(lambda: self._toggle_echo(self.vpn_key_pass, self.vpn_key_pass_eye))
        kp_row.addWidget(self.vpn_key_pass, 1)
        kp_row.addWidget(self.vpn_key_pass_eye)
        kl.addWidget(self.lbl_vpn_key_pass)
        kl.addLayout(kp_row)
        self.vpn_auth_key_wrap.setVisible(False)
        al.addWidget(self.vpn_auth_key_wrap)

        l1.addWidget(self.vpn_auth_box)

        vc_row = QHBoxLayout()
        vc_row.setSpacing(8)
        self.btn_vpn_conn = QPushButton()
        self.btn_vpn_conn.setObjectName('PrimaryBtn')
        self.btn_vpn_conn.setCursor(Qt.PointingHandCursor)
        self.btn_vpn_conn.clicked.connect(self.connect_vpn)

        self.btn_vpn_disc = QPushButton()
        self.btn_vpn_disc.setObjectName('DangerBtn')
        self.btn_vpn_disc.setCursor(Qt.PointingHandCursor)
        self.btn_vpn_disc.clicked.connect(self.disconnect_vpn)

        vc_row.addWidget(self.btn_vpn_conn, 2)
        vc_row.addWidget(self.btn_vpn_disc, 1)
        l1.addLayout(vc_row)

        stat_row = QHBoxLayout()
        stat_row.setSpacing(6)
        self.vpn_inline_badge = QLabel('IDLE')
        self.vpn_inline_badge.setObjectName('InlineBadgeIdle')
        self.vpn_stat_lbl = QLabel()
        self.vpn_stat_lbl.setStyleSheet('color:#7d94a1;font-size:11px;font-weight:600;')
        self.vpn_stat_val = QLabel('DISCONNECTED')
        self.vpn_stat_val.setStyleSheet('color:#97ad9e;font-family:"Consolas",monospace;font-size:11px;font-weight:bold;')
        stat_row.addWidget(self.vpn_inline_badge)
        stat_row.addWidget(self.vpn_stat_lbl)
        stat_row.addWidget(self.vpn_stat_val, 1)
        l1.addLayout(stat_row)
        left.addWidget(c1)

        # Card 3: Custom DNS for Wi-Fi Hotspot & Ethernet Sharing
        c_dns, l_dns = self._make_card('lbl_dns', 3)
        self.dns_desc = QLabel()
        self.dns_desc.setObjectName('HintLabel')
        self.dns_desc.setWordWrap(True)
        l_dns.addWidget(self.dns_desc)

        self.lbl_dns_preset = QLabel()
        self.lbl_dns_preset.setObjectName('FieldLabel')
        self.dns_preset_combo = QComboBox()
        for pid, p in DNS_PRESETS.items():
            self.dns_preset_combo.addItem(p['label_en'], pid)
        self.dns_preset_combo.currentIndexChanged.connect(self._on_dns_preset_changed)
        l_dns.addWidget(self.lbl_dns_preset)
        l_dns.addWidget(self.dns_preset_combo)

        dns_ip_row = QHBoxLayout()
        dns_ip_row.setSpacing(8)
        dns_p_col = QVBoxLayout()
        dns_p_col.setSpacing(4)
        self.lbl_dns_primary = QLabel()
        self.lbl_dns_primary.setObjectName('FieldLabel')
        self.dns_primary = QLineEdit()
        self.dns_primary.setValidator(QRegExpValidator(QRegExp(r'^[0-9.]{0,15}$')))
        self.dns_primary.setStyleSheet('font-family:"Consolas",monospace;font-weight:bold;')
        self.dns_primary.textEdited.connect(self._on_dns_text_edited)
        dns_p_col.addWidget(self.lbl_dns_primary)
        dns_p_col.addWidget(self.dns_primary)

        dns_s_col = QVBoxLayout()
        dns_s_col.setSpacing(4)
        self.lbl_dns_secondary = QLabel()
        self.lbl_dns_secondary.setObjectName('FieldLabel')
        self.dns_secondary = QLineEdit()
        self.dns_secondary.setValidator(QRegExpValidator(QRegExp(r'^[0-9.]{0,15}$')))
        self.dns_secondary.setStyleSheet('font-family:"Consolas",monospace;font-weight:bold;')
        self.dns_secondary.textEdited.connect(self._on_dns_text_edited)
        dns_s_col.addWidget(self.lbl_dns_secondary)
        dns_s_col.addWidget(self.dns_secondary)

        dns_ip_row.addLayout(dns_p_col, 1)
        dns_ip_row.addLayout(dns_s_col, 1)
        l_dns.addLayout(dns_ip_row)

        self.chk_dns_uplink = ToggleSwitch('', on_change=lambda _c: self._sync_dns_status_label())
        self.chk_dns_uplink.lbl.setWordWrap(True)
        l_dns.addWidget(self.chk_dns_uplink)

        dns_btn_row = QHBoxLayout()
        dns_btn_row.setSpacing(8)
        self.btn_dns_apply = QPushButton()
        self.btn_dns_apply.setObjectName('PrimaryBtn')
        self.btn_dns_apply.setCursor(Qt.PointingHandCursor)
        self.btn_dns_apply.clicked.connect(self.apply_dns)

        self.btn_dns_reset = QPushButton()
        self.btn_dns_reset.setObjectName('GhostBtn')
        self.btn_dns_reset.setCursor(Qt.PointingHandCursor)
        self.btn_dns_reset.clicked.connect(self.reset_dns)

        dns_btn_row.addWidget(self.btn_dns_apply, 2)
        dns_btn_row.addWidget(self.btn_dns_reset, 1)
        l_dns.addLayout(dns_btn_row)

        dns_stat_row = QHBoxLayout()
        self.dns_stat_lbl = QLabel()
        self.dns_stat_lbl.setStyleSheet('color:#7d94a1;font-size:11px;font-weight:600;')
        self.dns_stat_val = QLabel('Auto (Conf / DHCP)')
        self.dns_stat_val.setStyleSheet('color:#97ad9e;font-family:"Consolas",monospace;font-size:11px;font-weight:bold;')
        dns_stat_row.addWidget(self.dns_stat_lbl)
        dns_stat_row.addSpacing(6)
        dns_stat_row.addWidget(self.dns_stat_val, 1)
        l_dns.addLayout(dns_stat_row)
        left.addWidget(c_dns)

        # Card 4: Ethernet Cable Sharing (Wi-Fi + Conf -> Ethernet)
        c_eth, l_eth = self._make_card('lbl_eth', 4)
        self.eth_desc = QLabel()
        self.eth_desc.setObjectName('HintLabel')
        self.eth_desc.setWordWrap(True)
        l_eth.addWidget(self.eth_desc)

        self.lbl_eth_iface = QLabel()
        self.lbl_eth_iface.setObjectName('FieldLabel')
        l_eth.addWidget(self.lbl_eth_iface)

        eth_sel_row = QHBoxLayout()
        eth_sel_row.setSpacing(6)
        self.eth_combo = QComboBox()
        self.eth_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.eth_combo.setMinimumContentsLength(10)
        self.eth_combo.addItem('Auto (Physical Ethernet)', '')
        self.btn_eth_refresh = QPushButton('⟳')
        self.btn_eth_refresh.setObjectName('NormalBtn')
        self.btn_eth_refresh.setFixedWidth(40)
        self.btn_eth_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_eth_refresh.clicked.connect(self.refresh_adapters)
        eth_sel_row.addWidget(self.eth_combo, 1)
        eth_sel_row.addWidget(self.btn_eth_refresh)
        l_eth.addLayout(eth_sel_row)

        self.eth_auto_hint = QLabel()
        self.eth_auto_hint.setObjectName('HintLabel')
        self.eth_auto_hint.setWordWrap(True)
        l_eth.addWidget(self.eth_auto_hint)

        eth_stat_row = QHBoxLayout()
        eth_stat_row.setSpacing(8)
        self.eth_inline_badge = QLabel('IDLE')
        self.eth_inline_badge.setObjectName('InlineBadgeIdle')
        self.eth_inline_lbl = QLabel('OFFLINE')
        self.eth_inline_lbl.setStyleSheet('color:#8fa4b2;font-family:"Consolas",monospace;font-size:11px;font-weight:bold;')
        eth_stat_row.addWidget(self.eth_inline_badge)
        eth_stat_row.addWidget(self.eth_inline_lbl, 1)
        l_eth.addLayout(eth_stat_row)

        eth_btn_row = QHBoxLayout()
        eth_btn_row.setSpacing(8)
        self.btn_eth_start = QPushButton()
        self.btn_eth_start.setObjectName('PrimaryBtn')
        self.btn_eth_start.setCursor(Qt.PointingHandCursor)
        self.btn_eth_start.clicked.connect(self.start_ethernet_share)

        self.btn_eth_stop = QPushButton()
        self.btn_eth_stop.setObjectName('DangerBtn')
        self.btn_eth_stop.setCursor(Qt.PointingHandCursor)
        self.btn_eth_stop.clicked.connect(self.stop_ethernet_share)

        eth_btn_row.addWidget(self.btn_eth_start, 2)
        eth_btn_row.addWidget(self.btn_eth_stop, 1)
        l_eth.addLayout(eth_btn_row)
        self.btn_eth_direct = QPushButton()
        self.btn_eth_direct.setObjectName('NormalBtn')
        self.btn_eth_direct.setCursor(Qt.PointingHandCursor)
        self.btn_eth_direct.clicked.connect(self.start_direct_ethernet_share)
        l_eth.addWidget(self.btn_eth_direct)
        left.addWidget(c_eth)

        # Card 5: Hotspot
        c2, l2 = self._make_card('lbl_hs', 5)
        self.hs_desc = QLabel()
        self.hs_desc.setObjectName('HintLabel')
        self.hs_desc.setWordWrap(True)
        l2.addWidget(self.hs_desc)

        self.lbl_ssid = QLabel()
        self.lbl_ssid.setObjectName('FieldLabel')
        self.hs_ssid = QLineEdit('NEON-NET')
        self.hs_ssid.setMaxLength(32)
        l2.addWidget(self.lbl_ssid)
        l2.addWidget(self.hs_ssid)

        self.lbl_hs_pass = QLabel()
        self.lbl_hs_pass.setObjectName('FieldLabel')
        l2.addWidget(self.lbl_hs_pass)
        hp_row = QHBoxLayout()
        hp_row.setSpacing(6)
        self.hs_pass = QLineEdit()
        self.hs_pass.setMaxLength(63)
        self.hs_pass.setEchoMode(QLineEdit.Password)
        self.hs_pass_eye = QPushButton('SHOW')
        self.hs_pass_eye.setObjectName('EyeBtn')
        self.hs_pass_eye.setCursor(Qt.PointingHandCursor)
        self.hs_pass_eye.clicked.connect(lambda: self._toggle_echo(self.hs_pass, self.hs_pass_eye))
        hp_row.addWidget(self.hs_pass, 1)
        hp_row.addWidget(self.hs_pass_eye)
        l2.addLayout(hp_row)

        hs_stat_row = QHBoxLayout()
        hs_stat_row.setSpacing(8)
        self.hs_inline_badge = QLabel('IDLE')
        self.hs_inline_badge.setObjectName('InlineBadgeIdle')
        self.hs_inline_lbl = QLabel('OFFLINE')
        self.hs_inline_lbl.setStyleSheet('color:#8fa4b2;font-family:"Consolas",monospace;font-size:11px;font-weight:bold;')
        hs_stat_row.addWidget(self.hs_inline_badge)
        hs_stat_row.addWidget(self.hs_inline_lbl, 1)
        l2.addLayout(hs_stat_row)

        hb_row = QHBoxLayout()
        hb_row.setSpacing(8)
        self.btn_hs_start = QPushButton()
        self.btn_hs_start.setObjectName('PrimaryBtn')
        self.btn_hs_start.setCursor(Qt.PointingHandCursor)
        self.btn_hs_start.clicked.connect(self.start_hotspot)

        self.btn_hs_stop = QPushButton()
        self.btn_hs_stop.setObjectName('DangerBtn')
        self.btn_hs_stop.setCursor(Qt.PointingHandCursor)
        self.btn_hs_stop.clicked.connect(self.stop_hotspot)

        hb_row.addWidget(self.btn_hs_start, 2)
        hb_row.addWidget(self.btn_hs_stop, 1)
        l2.addLayout(hb_row)

        comb_row = QHBoxLayout()
        comb_row.setSpacing(8)
        self.btn_combined_vpn = QPushButton()
        self.btn_combined_vpn.setObjectName('NormalBtn')
        self.btn_combined_vpn.setCursor(Qt.PointingHandCursor)
        self.btn_combined_vpn.clicked.connect(lambda: self.start_combined_share(True))
        self.btn_combined_direct = QPushButton()
        self.btn_combined_direct.setObjectName('NormalBtn')
        self.btn_combined_direct.setCursor(Qt.PointingHandCursor)
        self.btn_combined_direct.clicked.connect(lambda: self.start_combined_share(False))
        comb_row.addWidget(self.btn_combined_vpn, 1)
        comb_row.addWidget(self.btn_combined_direct, 1)
        l2.addLayout(comb_row)

        self.btn_hs_win = QPushButton()
        self.btn_hs_win.setObjectName('GhostBtn')
        self.btn_hs_win.setCursor(Qt.PointingHandCursor)
        self.btn_hs_win.clicked.connect(self.open_hotspot_settings)
        l2.addWidget(self.btn_hs_win)
        left.addWidget(c2)

        # Card 6: ICS Manual Fallback (collapsed by default to cut vertical clutter)
        c3, l3 = self._make_card('lbl_ics', 6, collapsed=True)
        self.ics_desc = QLabel()
        self.ics_desc.setObjectName('HintLabel')
        self.ics_desc.setWordWrap(True)
        l3.addWidget(self.ics_desc)

        self.btn_adapters = QPushButton()
        self.btn_adapters.setObjectName('NormalBtn')
        self.btn_adapters.setCursor(Qt.PointingHandCursor)
        self.btn_adapters.clicked.connect(self.refresh_adapters)
        l3.addWidget(self.btn_adapters)

        self.lbl_pub = QLabel()
        self.lbl_pub.setObjectName('FieldLabel')
        self.pub_combo = QComboBox()
        self.pub_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.pub_combo.setMinimumContentsLength(10)
        l3.addWidget(self.lbl_pub)
        l3.addWidget(self.pub_combo)

        self.lbl_priv = QLabel()
        self.lbl_priv.setObjectName('FieldLabel')
        self.priv_combo = QComboBox()
        self.priv_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.priv_combo.setMinimumContentsLength(10)
        l3.addWidget(self.lbl_priv)
        l3.addWidget(self.priv_combo)

        ir_row = QHBoxLayout()
        ir_row.setSpacing(8)
        self.btn_share = QPushButton()
        self.btn_share.setObjectName('NormalBtn')
        self.btn_share.setCursor(Qt.PointingHandCursor)
        self.btn_share.clicked.connect(self.share_vpn)

        self.btn_stop_ics = QPushButton()
        self.btn_stop_ics.setObjectName('DangerBtn')
        self.btn_stop_ics.setCursor(Qt.PointingHandCursor)
        self.btn_stop_ics.clicked.connect(self.stop_sharing)

        ir_row.addWidget(self.btn_share, 2)
        ir_row.addWidget(self.btn_stop_ics, 1)
        l3.addLayout(ir_row)

        self.failsafe_warn = QLabel()
        self.failsafe_warn.setObjectName('WarnBox')
        self.failsafe_warn.setWordWrap(True)
        l3.addWidget(self.failsafe_warn)
        left.addWidget(c3)
        left.addStretch(1)

        self._conf_card_happ = c_happ
        self._conf_card_ovpn = c1
        self._conf_card_dns = c_dns
        self._conf_card_eth = c_eth
        self._conf_card_hs = c2
        self._conf_card_ics = c3

        conf_cards_all = [c_happ, c1, c_dns, c_eth, c2, c3]
        conf_seg = self._make_seg_bar([
            ('all', 'btn_conf_seg_all', conf_cards_all, []),
            ('connect', 'btn_conf_seg_connect', [c_happ, c1], [c_happ, c1]),
            ('share', 'btn_conf_seg_share', [c_eth, c2], [c_eth, c2]),
            ('dns', 'btn_conf_seg_dns', [c_dns, c3], [c_dns, c3]),
        ], conf_cards_all)

        left_shell = QWidget()
        left_shell.setObjectName('ScrollContent')
        ls_lay = QVBoxLayout(left_shell)
        ls_lay.setContentsMargins(0, 0, 6, 0)
        ls_lay.setSpacing(8)
        ls_lay.addWidget(conf_seg)
        ls_lay.addWidget(self._wrap_scroll(left_inner), 1)

        right_shell = QWidget()
        right_shell.setObjectName('ScrollContent')
        right = QVBoxLayout(right_shell)
        right.setContentsMargins(6, 0, 0, 0)
        right.setSpacing(10)

        conf_kpi_row = QHBoxLayout()
        conf_kpi_row.setSpacing(12)
        self.kpi_conf_conn = KpiCard('TUNNEL / CONF', 'Idle', 'Happ / OpenVPN')
        self.kpi_conf_share = KpiCard('NETWORK SHARE', 'Off', 'Ethernet / Wi-Fi')
        self.kpi_conf_dns = KpiCard('SHARED DNS', 'Auto', 'DHCP / Conf')
        conf_kpi_row.addWidget(self.kpi_conf_conn, 1)
        conf_kpi_row.addWidget(self.kpi_conf_share, 1)
        conf_kpi_row.addWidget(self.kpi_conf_dns, 1)
        right.addLayout(conf_kpi_row)

        quick_row = QHBoxLayout()
        quick_row.setSpacing(8)
        self.btn_quick_disc = QPushButton()
        self.btn_quick_disc.setObjectName('GhostBtn')
        self.btn_quick_disc.setCursor(Qt.PointingHandCursor)
        self.btn_quick_disc.setEnabled(False)
        self.btn_quick_disc.clicked.connect(self.disconnect_vpn)

        self.btn_quick_stop_share = QPushButton()
        self.btn_quick_stop_share.setObjectName('GhostBtn')
        self.btn_quick_stop_share.setCursor(Qt.PointingHandCursor)
        self.btn_quick_stop_share.setEnabled(False)
        self.btn_quick_stop_share.clicked.connect(self.stop_sharing)

        self.btn_quick_adapters = QPushButton()
        self.btn_quick_adapters.setObjectName('NormalBtn')
        self.btn_quick_adapters.setCursor(Qt.PointingHandCursor)
        self.btn_quick_adapters.clicked.connect(self.refresh_adapters)

        quick_row.addWidget(self.btn_quick_disc, 1)
        quick_row.addWidget(self.btn_quick_stop_share, 1)
        quick_row.addWidget(self.btn_quick_adapters, 1)
        right.addLayout(quick_row)

        self.vpn_term = NeonTerminal(on_save=self._save_log_dialog)
        right.addWidget(self.vpn_term, 1)

        grid.addWidget(self._make_split_page(left_shell, right_shell, left_init=476))
        self.stack.addWidget(page)

    def _build_diag_page(self):
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(20, 16, 20, 12)
        lay.setSpacing(14)

        top_card = QFrame()
        top_card.setObjectName('GlassCard')
        add_elevation(top_card, blur=20, alpha=75)
        tl = QHBoxLayout(top_card)
        tl.setContentsMargins(18, 14, 18, 14)
        tl.setSpacing(12)

        info_col = QVBoxLayout()
        info_col.setSpacing(3)
        self.diag_title = QLabel()
        self.diag_title.setStyleSheet('color:#eef6fa;font-size:15px;font-weight:bold;')
        self.diag_sub = QLabel()
        self.diag_sub.setObjectName('HintLabel')
        self.diag_sub.setWordWrap(True)
        info_col.addWidget(self.diag_title)
        info_col.addWidget(self.diag_sub)
        tl.addLayout(info_col, 1)

        self.btn_diag_run = QPushButton()
        self.btn_diag_run.setObjectName('PrimaryBtn')
        self.btn_diag_run.setCursor(Qt.PointingHandCursor)
        self.btn_diag_run.clicked.connect(self.run_diagnostics)

        self.btn_diag_copy = QPushButton()
        self.btn_diag_copy.setObjectName('NormalBtn')
        self.btn_diag_copy.setCursor(Qt.PointingHandCursor)
        self.btn_diag_copy.clicked.connect(self.copy_diag_report)

        self.btn_diag_logs = QPushButton()
        self.btn_diag_logs.setObjectName('GhostBtn')
        self.btn_diag_logs.setCursor(Qt.PointingHandCursor)
        self.btn_diag_logs.clicked.connect(self.open_data_folder)

        tl.addWidget(self.btn_diag_run)
        tl.addWidget(self.btn_diag_copy)
        tl.addWidget(self.btn_diag_logs)
        lay.addWidget(top_card)

        cards_grid = QGridLayout()
        cards_grid.setSpacing(12)
        self.diag_os_card = KpiCard('OPERATING SYSTEM', '...', '')
        self.diag_admin_card = KpiCard('PRIVILEGES (UAC)', '...', '')
        self.diag_ovpn_card = KpiCard('CONF ENGINE', '...', '')
        self.diag_wifi_card = KpiCard('HOTSPOT DRIVER', '...', '')
        cards_grid.addWidget(self.diag_os_card, 0, 0)
        cards_grid.addWidget(self.diag_admin_card, 0, 1)
        cards_grid.addWidget(self.diag_ovpn_card, 1, 0)
        cards_grid.addWidget(self.diag_wifi_card, 1, 1)
        lay.addLayout(cards_grid)

        self.diag_adapters_lbl = QLabel()
        self.diag_adapters_lbl.setStyleSheet('color:#d8e6ee;font-size:13px;font-weight:bold;')
        lay.addWidget(self.diag_adapters_lbl)

        self.diag_table = QTableWidget(0, 4)
        self.diag_table.setAlternatingRowColors(True)
        self.diag_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.diag_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.diag_table.verticalHeader().setVisible(False)
        self.diag_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.diag_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.diag_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.diag_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        lay.addWidget(self.diag_table, 1)

        self.stack.addWidget(page)

    def _install_callback_lg(self):
        if not self.tv_connected:
            self.toast.show_toast('Сначала подключите LG на странице LG', 'warn')
            return
        self._run_async('tv', self.api.install_lg_callback,
                        lambda r: self.toast.show_toast('MSB Callback установлен на LG', 'info') if r.get('ok') else None)

    def _install_callback_samsung(self):
        ip = self.sam_ip.text().strip()
        if not ip:
            self.toast.show_toast('Введите IP Samsung на странице Samsung', 'warn')
            return
        self._run_async('sam', lambda: self.api.install_samsung_callback(ip),
                        lambda r: self.toast.show_toast('MSB Callback установлен на Samsung', 'info') if r.get('ok') else None)

    def _install_callback_hisense(self):
        ip = self.his_ip.text().strip()
        if not ip:
            self.toast.show_toast('Введите IP Hisense на странице Hisense VIDAA', 'warn')
            return
        mode = self.his_cb_mode_combo.currentData() or 'data_url'
        custom_url = self.his_cb_custom_url.text().strip()
        self._run_async(
            'his',
            lambda: self.api.install_hisense_callback(ip, mode=mode, custom_url=custom_url, launch=True),
            lambda r: self.toast.show_toast('MSB Callback установлен на Hisense VIDAA', 'info') if r.get('ok') else None,
        )

    def _build_callback_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(30, 24, 30, 20)
        heading = QLabel('MSB  /  CALLBACK')
        heading.setStyleSheet('color:#8fffb3;font-size:30px;font-weight:700;letter-spacing:2px;')
        layout.addWidget(heading)
        subtitle = QLabel('Meryosab Callback · По всем вопросам обращайтесь по номеру телефона или на сайт (Ашхабад) · Показывает LAN и Wi-Fi IP на ТВ')
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet('color:#9fb7aa;font-size:15px;margin-bottom:10px;')
        layout.addWidget(subtitle)
        actions = QHBoxLayout()
        for label, handler in [
            ('УСТАНОВИТЬ НА LG', self._install_callback_lg),
            ('УСТАНОВИТЬ НА SAMSUNG', self._install_callback_samsung),
            ('УСТАНОВИТЬ НА HISENSE', self._install_callback_hisense),
        ]:
            button = QPushButton(label)
            button.setObjectName('PrimaryBtn')
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(handler)
            actions.addWidget(button)
        layout.addLayout(actions)
        panels = QHBoxLayout()
        panels.setSpacing(18)
        details = QFrame()
        details.setObjectName('GlassCard')
        dl = QVBoxLayout(details)
        dl.setContentsMargins(24, 22, 24, 22)
        for title, value in [('СВЯЗАТЬСЯ', '+993 63 70 59 53'), ('E-MAIL', 'tvrepairmsb@gmail.com'), ('АДРЕС', 'Ашхабад, Парахат 3/2, дом 14'), ('ОНЛАЙН', 'tvrepair.meryosab.com'), ('МЕССЕНДЖЕРЫ', 'WhatsApp · Telegram @meryosab_shop')]:
            cap = QLabel(title)
            cap.setStyleSheet('color:#7a9a87;font-size:11px;letter-spacing:1px;')
            text = QLabel(value)
            text.setWordWrap(True)
            text.setTextInteractionFlags(Qt.TextSelectableByMouse)
            text.setStyleSheet('color:#e8f4eb;font-size:17px;font-weight:600;')
            dl.addWidget(cap)
            dl.addWidget(text)
        dl.addStretch(1)
        panels.addWidget(details, 1)
        for caption, image, helper in [('ОФИЦИАЛЬНЫЙ САЙТ', 'msb_website_qr.png', 'Открыть сайт'), ('КОНТАКТНАЯ КАРТОЧКА', 'msb_contact_qr.png', 'Сканируйте и подтвердите сохранение контакта')]:
            card = QFrame()
            card.setObjectName('GlassCard')
            cl = QVBoxLayout(card)
            cl.setContentsMargins(18, 18, 18, 18)
            lbl = QLabel(caption)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet('color:#a5e7b2;font-weight:bold;font-size:12px;')
            qr = QLabel()
            qr.setAlignment(Qt.AlignCenter)
            qr.setPixmap(QPixmap(resource('assets/' + image)).scaled(210, 210, Qt.KeepAspectRatio, Qt.FastTransformation))
            note = QLabel(helper)
            note.setWordWrap(True)
            note.setAlignment(Qt.AlignCenter)
            note.setStyleSheet('color:#9fb7aa;font-size:12px;')
            cl.addWidget(lbl)
            cl.addWidget(qr)
            cl.addWidget(note)
            cl.addStretch(1)
            panels.addWidget(card)
        layout.addLayout(panels)
        footer = QLabel('По всем вопросам обращайтесь по номеру телефона, в мессенджеры или на сайт tvrepair.meryosab.com. После установки на ТВ отображаются LAN и Wi-Fi IP-адреса.')
        footer.setWordWrap(True)
        footer.setStyleSheet('color:#819a89;font-size:12px;padding-top:14px;')
        layout.addWidget(footer)
        layout.addStretch(1)
        self.stack.addWidget(page)

    def _build_samsung_apps_page(self):
        page = QWidget()
        grid = QHBoxLayout(page)
        grid.setContentsMargins(20, 14, 20, 12)
        grid.setSpacing(0)

        left_inner = QWidget()
        left_inner.setObjectName('ScrollContent')
        left = QVBoxLayout(left_inner)
        left.setContentsMargins(2, 2, 10, 6)
        left.setSpacing(12)

        # Card 1: Catalog source & TV connection
        c_src, l_src = self._make_card('lbl_sam_apps_src_card', 1, collapsible=True, collapsed=False)
        attr_row = QHBoxLayout()
        attr_row.setSpacing(6)
        self.sam_apps_attr_lbl = QLabel()
        self.sam_apps_attr_lbl.setObjectName('HintLabel')
        self.sam_apps_attr_lbl.setWordWrap(True)
        self.btn_sam_apps_repo = QPushButton()
        self.btn_sam_apps_repo.setObjectName('NormalBtn')
        self.btn_sam_apps_repo.setCursor(Qt.PointingHandCursor)
        self.btn_sam_apps_repo.clicked.connect(
            lambda: self._open_url_external('https://github.com/Apps2Samsung/tizen-community-packages')
        )
        attr_row.addWidget(self.sam_apps_attr_lbl, 1)
        attr_row.addWidget(self.btn_sam_apps_repo)
        l_src.addLayout(attr_row)

        self.sam_apps_release_lbl = QLabel('')
        self.sam_apps_release_lbl.setStyleSheet('color:#72ffab;font-family:"Consolas",monospace;font-size:11px;')
        self.sam_apps_release_lbl.setWordWrap(True)
        l_src.addWidget(self.sam_apps_release_lbl)

        self.lbl_sam_apps_ip = QLabel()
        self.lbl_sam_apps_ip.setObjectName('FieldLabel')
        l_src.addWidget(self.lbl_sam_apps_ip)

        ip_row = QHBoxLayout()
        ip_row.setSpacing(8)
        self.sam_apps_ip = QLineEdit()
        self.sam_apps_ip.setPlaceholderText('192.168.1.101')
        self.sam_apps_ip.textChanged.connect(lambda t: self._sync_sam_ip_fields(t, source='apps'))
        self.btn_sam_apps_check_tv = QPushButton()
        self.btn_sam_apps_check_tv.setObjectName('NormalBtn')
        self.btn_sam_apps_check_tv.setCursor(Qt.PointingHandCursor)
        self.btn_sam_apps_check_tv.clicked.connect(self.check_samsung_apps_tv)
        self.btn_sam_apps_refresh = QPushButton()
        self.btn_sam_apps_refresh.setObjectName('AccentBtn')
        self.btn_sam_apps_refresh.setCursor(Qt.PointingHandCursor)
        self.btn_sam_apps_refresh.clicked.connect(lambda: self.refresh_samsung_catalog(force=True))
        ip_row.addWidget(self.sam_apps_ip, 1)
        ip_row.addWidget(self.btn_sam_apps_check_tv)
        ip_row.addWidget(self.btn_sam_apps_refresh)
        l_src.addLayout(ip_row)

        self.sam_apps_adult_chk = ToggleSwitch('', checked=False, on_change=self._on_sam_apps_adult_toggled)
        l_src.addWidget(self.sam_apps_adult_chk)
        left.addWidget(c_src)

        # Card 2: Filter & Application List
        c_list, l_list = self._make_card('lbl_sam_apps_list_card', 2, collapsible=False)
        self.sam_apps_search = QLineEdit()
        self.sam_apps_search.textChanged.connect(self._render_samsung_apps_list)
        l_list.addWidget(self.sam_apps_search)

        self.sam_apps_cat_combo = QComboBox()
        self.sam_apps_cat_combo.currentIndexChanged.connect(self._render_samsung_apps_list)
        l_list.addWidget(self.sam_apps_cat_combo)

        self.sam_apps_list = QListWidget()
        self.sam_apps_list.setMinimumHeight(290)
        self.sam_apps_list.setStyleSheet(
            'QListWidget{background:#0b1318;border:1px solid #1d2f3a;border-radius:10px;padding:4px;}'
            'QListWidget::item{padding:7px 9px;border-radius:7px;color:#dceaf0;margin:2px 0;}'
            'QListWidget::item:selected{background:#153829;border:1px solid #2b7555;color:#72ffab;}'
            'QListWidget::item:hover{background:#12222b;}'
        )
        self.sam_apps_list.currentRowChanged.connect(self._on_samsung_app_selected)
        l_list.addWidget(self.sam_apps_list, 1)
        left.addWidget(c_list, 1)

        left_scroll = self._wrap_scroll(left_inner)

        # Right pane: App Details & Settings + Live Console
        right_shell = QWidget()
        right_shell.setObjectName('ScrollContent')
        right = QVBoxLayout(right_shell)
        right.setContentsMargins(10, 2, 2, 4)
        right.setSpacing(10)

        detail_card = QFrame()
        detail_card.setObjectName('GlassCard')
        add_elevation(detail_card, blur=24, alpha=85)
        dlay = QVBoxLayout(detail_card)
        dlay.setContentsMargins(16, 13, 16, 14)
        dlay.setSpacing(8)

        top_head = QHBoxLayout()
        top_head.setSpacing(10)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.sam_apps_detail_title = QLabel()
        self.sam_apps_detail_title.setStyleSheet('color:#f0f8f4;font-size:16px;font-weight:bold;')
        self.sam_apps_detail_title.setWordWrap(True)
        self.sam_apps_detail_sub = QLabel('')
        self.sam_apps_detail_sub.setStyleSheet('color:#7d95a3;font-family:"Consolas",monospace;font-size:11px;')
        self.sam_apps_detail_sub.setWordWrap(True)
        title_col.addWidget(self.sam_apps_detail_title)
        title_col.addWidget(self.sam_apps_detail_sub)
        top_head.addLayout(title_col, 1)

        self.btn_sam_apps_app_repo = QPushButton()
        self.btn_sam_apps_app_repo.setObjectName('NormalBtn')
        self.btn_sam_apps_app_repo.setCursor(Qt.PointingHandCursor)
        self.btn_sam_apps_app_repo.setVisible(False)
        self.btn_sam_apps_app_repo.clicked.connect(self._open_selected_app_repo)
        top_head.addWidget(self.btn_sam_apps_app_repo, 0, Qt.AlignTop)
        dlay.addLayout(top_head)

        self.sam_apps_badges_lbl = QLabel('')
        self.sam_apps_badges_lbl.setWordWrap(True)
        self.sam_apps_badges_lbl.setTextFormat(Qt.RichText)
        self.sam_apps_badges_lbl.setVisible(False)
        dlay.addWidget(self.sam_apps_badges_lbl)

        self.sam_apps_notice_lbl = QLabel('')
        self.sam_apps_notice_lbl.setWordWrap(True)
        self.sam_apps_notice_lbl.setVisible(False)
        self.sam_apps_notice_lbl.setStyleSheet(
            'background:#241b0f;border:1px solid #755922;border-radius:8px;padding:7px 10px;color:#ffd87a;font-size:11.5px;'
        )
        dlay.addWidget(self.sam_apps_notice_lbl)

        self.sam_apps_desc_lbl = QLabel()
        self.sam_apps_desc_lbl.setWordWrap(True)
        self.sam_apps_desc_lbl.setStyleSheet('color:#c7dce5;font-size:12.5px;')
        dlay.addWidget(self.sam_apps_desc_lbl)

        # Variant selector (visible when a group has multiple variants or single variant info)
        self.sam_apps_variant_wrap = QWidget()
        vrow = QHBoxLayout(self.sam_apps_variant_wrap)
        vrow.setContentsMargins(0, 2, 0, 2)
        vrow.setSpacing(8)
        self.lbl_sam_apps_variant = QLabel()
        self.lbl_sam_apps_variant.setObjectName('FieldLabel')
        self.sam_apps_variant_combo = QComboBox()
        self.sam_apps_variant_combo.currentIndexChanged.connect(self._on_samsung_variant_changed)
        vrow.addWidget(self.lbl_sam_apps_variant)
        vrow.addWidget(self.sam_apps_variant_combo, 1)
        self.sam_apps_variant_wrap.setVisible(False)
        dlay.addWidget(self.sam_apps_variant_wrap)

        # Dynamic user_settings form
        self.sam_apps_settings_wrap = QFrame()
        self.sam_apps_settings_wrap.setStyleSheet(
            'QFrame{background:rgba(13,22,28,210);border:1px solid #1e333e;border-radius:10px;}'
        )
        sw_lay = QVBoxLayout(self.sam_apps_settings_wrap)
        sw_lay.setContentsMargins(11, 9, 11, 9)
        sw_lay.setSpacing(6)
        self.sam_apps_settings_title = QLabel()
        self.sam_apps_settings_title.setStyleSheet('color:#72ffab;font-size:11.5px;font-weight:bold;border:none;background:transparent;')
        sw_lay.addWidget(self.sam_apps_settings_title)
        self.sam_apps_settings_form = QVBoxLayout()
        self.sam_apps_settings_form.setSpacing(6)
        sw_lay.addLayout(self.sam_apps_settings_form)
        self.sam_apps_settings_wrap.setVisible(False)
        dlay.addWidget(self.sam_apps_settings_wrap)

        # Action row
        act_row = QHBoxLayout()
        act_row.setSpacing(8)
        self.btn_sam_apps_install = QPushButton()
        self.btn_sam_apps_install.setObjectName('PrimaryBtn')
        self.btn_sam_apps_install.setCursor(Qt.PointingHandCursor)
        self.btn_sam_apps_install.setEnabled(False)
        self.btn_sam_apps_install.clicked.connect(self.install_selected_samsung_catalog_app)

        self.btn_sam_apps_launch = QPushButton()
        self.btn_sam_apps_launch.setObjectName('AccentBtn')
        self.btn_sam_apps_launch.setCursor(Qt.PointingHandCursor)
        self.btn_sam_apps_launch.setEnabled(False)
        self.btn_sam_apps_launch.clicked.connect(self.launch_selected_samsung_catalog_app)

        self.btn_sam_apps_uninstall = QPushButton()
        self.btn_sam_apps_uninstall.setObjectName('DangerBtn')
        self.btn_sam_apps_uninstall.setCursor(Qt.PointingHandCursor)
        self.btn_sam_apps_uninstall.setEnabled(False)
        self.btn_sam_apps_uninstall.clicked.connect(self.uninstall_selected_samsung_catalog_app)

        act_row.addWidget(self.btn_sam_apps_install, 2)
        act_row.addWidget(self.btn_sam_apps_launch, 1)
        act_row.addWidget(self.btn_sam_apps_uninstall, 1)
        dlay.addLayout(act_row)

        detail_scroll = self._wrap_scroll(detail_card)
        detail_scroll.setMinimumHeight(230)
        detail_scroll.setMaximumHeight(360)
        right.addWidget(detail_scroll)

        self.sam_apps_term = NeonTerminal(on_save=self._save_log_dialog)
        right.addWidget(self.sam_apps_term, 1)

        grid.addWidget(self._make_split_page(left_scroll, right_shell, left_init=436))
        self.stack.addWidget(page)

    # ------------------------------------------------------------------
    # Android TV · ADB (APK install over the LAN)
    # ------------------------------------------------------------------
    def _build_android_page(self):
        page = QWidget()
        grid = QHBoxLayout(page)
        grid.setContentsMargins(20, 14, 20, 12)
        grid.setSpacing(0)

        left_inner = QWidget()
        left_inner.setObjectName('ScrollContent')
        left = QVBoxLayout(left_inner)
        left.setContentsMargins(2, 2, 10, 6)
        left.setSpacing(12)

        # Card 1: connection
        card_conn, lay_conn = self._make_card('lbl_card_and_conn', '01', collapsible=True)
        self.lbl_and_ip = QLabel()
        self.lbl_and_ip.setObjectName('FieldLabel')
        lay_conn.addWidget(self.lbl_and_ip)

        ip_row = QHBoxLayout()
        ip_row.setSpacing(8)
        self.and_ip = QLineEdit()
        self.and_ip.setPlaceholderText('192.168.1.102')
        self.btn_and_scan = QPushButton()
        self.btn_and_scan.setObjectName('NormalBtn')
        self.btn_and_scan.setCursor(Qt.PointingHandCursor)
        self.btn_and_scan.clicked.connect(self.adb_scan)
        ip_row.addWidget(self.and_ip, 1)
        ip_row.addWidget(self.btn_and_scan)
        lay_conn.addLayout(ip_row)

        self.lbl_and_found = QLabel()
        self.lbl_and_found.setObjectName('FieldLabel')
        self.lbl_and_found.setVisible(False)
        lay_conn.addWidget(self.lbl_and_found)
        self.and_found = QComboBox()
        self.and_found.setVisible(False)
        self.and_found.currentTextChanged.connect(self._adb_found_selected)
        lay_conn.addWidget(self.and_found)

        self.lbl_and_port = QLabel()
        self.lbl_and_port.setObjectName('FieldLabel')
        lay_conn.addWidget(self.lbl_and_port)
        self.and_port = QLineEdit('5555')
        self.and_port.setMaximumWidth(140)
        self.and_port.setValidator(QRegExpValidator(QRegExp(r'^[0-9]{1,5}$')))
        lay_conn.addWidget(self.and_port)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_and_connect = QPushButton()
        self.btn_and_connect.setObjectName('PrimaryBtn')
        self.btn_and_connect.setCursor(Qt.PointingHandCursor)
        self.btn_and_connect.clicked.connect(self.adb_connect)
        self.btn_and_disconnect = QPushButton()
        self.btn_and_disconnect.setObjectName('GhostBtn')
        self.btn_and_disconnect.setCursor(Qt.PointingHandCursor)
        self.btn_and_disconnect.clicked.connect(self.adb_disconnect)
        self.btn_and_info = QPushButton()
        self.btn_and_info.setObjectName('NormalBtn')
        self.btn_and_info.setCursor(Qt.PointingHandCursor)
        self.btn_and_info.clicked.connect(self.adb_info)
        btn_row.addWidget(self.btn_and_connect, 2)
        btn_row.addWidget(self.btn_and_disconnect, 2)
        btn_row.addWidget(self.btn_and_info, 1)
        lay_conn.addLayout(btn_row)

        status_row = QHBoxLayout()
        status_row.setSpacing(9)
        self.and_status = StatusPill('DISCONNECTED')
        status_row.addWidget(self.and_status)
        status_row.addStretch(1)
        lay_conn.addLayout(status_row)

        self.and_info = QLabel()
        self.and_info.setObjectName('HintLabel')
        self.and_info.setWordWrap(True)
        lay_conn.addWidget(self.and_info)

        self.and_hint = QLabel()
        self.and_hint.setObjectName('HintLabel')
        self.and_hint.setWordWrap(True)
        lay_conn.addWidget(self.and_hint)

        self.lbl_and_pair = QLabel()
        self.lbl_and_pair.setObjectName('FieldLabel')
        lay_conn.addWidget(self.lbl_and_pair)
        pair_row = QHBoxLayout()
        pair_row.setSpacing(8)
        self.and_pair_port = QLineEdit()
        self.and_pair_port.setPlaceholderText('37711')
        self.and_pair_port.setValidator(QRegExpValidator(QRegExp(r'^[0-9]{1,5}$')))
        self.and_pair_code = QLineEdit()
        self.and_pair_code.setPlaceholderText('123456')
        self.and_pair_code.setValidator(QRegExpValidator(QRegExp(r'^[0-9]{6}$')))
        self.btn_and_pair = QPushButton()
        self.btn_and_pair.setObjectName('NormalBtn')
        self.btn_and_pair.setCursor(Qt.PointingHandCursor)
        self.btn_and_pair.clicked.connect(self.adb_pair)
        pair_row.addWidget(self.and_pair_port, 1)
        pair_row.addWidget(self.and_pair_code, 1)
        pair_row.addWidget(self.btn_and_pair)
        lay_conn.addLayout(pair_row)
        self.and_pair_hint = QLabel()
        self.and_pair_hint.setObjectName('HintLabel')
        self.and_pair_hint.setWordWrap(True)
        lay_conn.addWidget(self.and_pair_hint)
        left.addWidget(card_conn)

        # Card 2: APK install + installed apps
        card_apk, lay_apk = self._make_card('lbl_card_and_apk', '02', collapsible=False)
        self.lbl_and_apk = QLabel()
        self.lbl_and_apk.setObjectName('FieldLabel')
        lay_apk.addWidget(self.lbl_and_apk)
        apk_row = QHBoxLayout()
        apk_row.setSpacing(8)
        self.and_apk = QLineEdit()
        self.and_apk.setPlaceholderText('app.apk')
        self.btn_and_pick = QPushButton()
        self.btn_and_pick.setObjectName('NormalBtn')
        self.btn_and_pick.setCursor(Qt.PointingHandCursor)
        self.btn_and_pick.clicked.connect(self.adb_browse_apk)
        apk_row.addWidget(self.and_apk, 1)
        apk_row.addWidget(self.btn_and_pick)
        lay_apk.addLayout(apk_row)

        install_row = QHBoxLayout()
        install_row.setSpacing(8)
        self.btn_and_install = QPushButton()
        self.btn_and_install.setObjectName('PrimaryBtn')
        self.btn_and_install.setCursor(Qt.PointingHandCursor)
        self.btn_and_install.clicked.connect(lambda _c=False: self.adb_install(False))
        self.btn_and_install_launch = QPushButton()
        self.btn_and_install_launch.setObjectName('AccentBtn')
        self.btn_and_install_launch.setCursor(Qt.PointingHandCursor)
        self.btn_and_install_launch.clicked.connect(lambda _c=False: self.adb_install(True))
        install_row.addWidget(self.btn_and_install, 1)
        install_row.addWidget(self.btn_and_install_launch, 1)
        lay_apk.addLayout(install_row)

        self.and_progress = QProgressBar()
        self.and_progress.setRange(0, 100)
        self.and_progress.setValue(0)
        self.and_progress.setTextVisible(False)
        self.and_progress.setFixedHeight(8)
        lay_apk.addWidget(self.and_progress)
        self.and_progress_lbl = QLabel('—')
        self.and_progress_lbl.setObjectName('HintLabel')
        lay_apk.addWidget(self.and_progress_lbl)

        self.lbl_and_apps = QLabel()
        self.lbl_and_apps.setObjectName('FieldLabel')
        lay_apk.addWidget(self.lbl_and_apps)
        apps_row = QHBoxLayout()
        apps_row.setSpacing(8)
        self.and_apps = QComboBox()
        self.and_apps.setMinimumContentsLength(18)
        self.btn_and_refresh_apps = QPushButton()
        self.btn_and_refresh_apps.setObjectName('NormalBtn')
        self.btn_and_refresh_apps.setCursor(Qt.PointingHandCursor)
        self.btn_and_refresh_apps.clicked.connect(self.adb_refresh_apps)
        apps_row.addWidget(self.and_apps, 1)
        apps_row.addWidget(self.btn_and_refresh_apps)
        lay_apk.addLayout(apps_row)

        app_actions = QHBoxLayout()
        app_actions.setSpacing(8)
        self.btn_and_launch_app = QPushButton()
        self.btn_and_launch_app.setObjectName('AccentBtn')
        self.btn_and_launch_app.setCursor(Qt.PointingHandCursor)
        self.btn_and_launch_app.clicked.connect(self.adb_launch_app)
        self.btn_and_uninstall_app = QPushButton()
        self.btn_and_uninstall_app.setObjectName('DangerBtn')
        self.btn_and_uninstall_app.setCursor(Qt.PointingHandCursor)
        self.btn_and_uninstall_app.clicked.connect(self.adb_uninstall_app)
        self.btn_and_reboot = QPushButton()
        self.btn_and_reboot.setObjectName('GhostBtn')
        self.btn_and_reboot.setCursor(Qt.PointingHandCursor)
        self.btn_and_reboot.clicked.connect(self.adb_reboot)
        app_actions.addWidget(self.btn_and_launch_app, 1)
        app_actions.addWidget(self.btn_and_uninstall_app, 1)
        app_actions.addWidget(self.btn_and_reboot, 1)
        lay_apk.addLayout(app_actions)

        self.lbl_and_shell = QLabel()
        self.lbl_and_shell.setObjectName('FieldLabel')
        lay_apk.addWidget(self.lbl_and_shell)
        shell_row = QHBoxLayout()
        shell_row.setSpacing(8)
        self.and_shell = QLineEdit()
        self.and_shell.setPlaceholderText('pm list packages -3')
        self.and_shell.returnPressed.connect(self.adb_shell_run)
        self.btn_and_shell_run = QPushButton()
        self.btn_and_shell_run.setObjectName('NormalBtn')
        self.btn_and_shell_run.setCursor(Qt.PointingHandCursor)
        self.btn_and_shell_run.clicked.connect(self.adb_shell_run)
        shell_row.addWidget(self.and_shell, 1)
        shell_row.addWidget(self.btn_and_shell_run)
        lay_apk.addLayout(shell_row)
        left.addWidget(card_apk)
        left.addStretch(1)

        left_scroll = self._wrap_scroll(left_inner)

        right_shell = QWidget()
        right_shell.setObjectName('ScrollContent')
        right = QVBoxLayout(right_shell)
        right.setContentsMargins(10, 2, 2, 4)
        right.setSpacing(10)
        self.and_summary = KpiCard('ANDROID TV', '—', '')
        right.addWidget(self.and_summary)
        self.and_term = NeonTerminal(on_save=self._save_log_dialog)
        right.addWidget(self.and_term, 1)

        grid.addWidget(self._make_split_page(left_scroll, right_shell, left_init=452))
        self.stack.addWidget(page)
        self._adb_sync_status()

    def _apply_android_translations(self):
        self.tab_buttons[7].setText('▤   ' + self.t('nav_and'))
        self.lbl_card_and_conn.setText(self.t('card_and_conn'))
        self.lbl_card_and_apk.setText(self.t('card_and_apk'))
        self.lbl_and_ip.setText(self.t('lbl_and_ip'))
        self.lbl_and_port.setText(self.t('lbl_and_port'))
        self.lbl_and_found.setText(self.t('lbl_and_found'))
        self.btn_and_scan.setText(self.t('btn_and_scan'))
        self.btn_and_connect.setText(self.t('btn_and_connect'))
        self.btn_and_disconnect.setText(self.t('btn_and_disconnect'))
        self.btn_and_info.setText(self.t('btn_and_info'))
        self.lbl_and_pair.setText(self.t('lbl_and_pair'))
        self.btn_and_pair.setText(self.t('btn_and_pair'))
        self.and_hint.setText(self.t('hint_and_conn'))
        self.and_pair_hint.setText(self.t('hint_and_pair'))
        self.lbl_and_apk.setText(self.t('lbl_and_apk'))
        self.btn_and_pick.setText(self.t('btn_and_pick'))
        self.btn_and_install.setText(self.t('btn_and_install'))
        self.btn_and_install_launch.setText(self.t('btn_and_install_launch'))
        self.lbl_and_apps.setText(self.t('lbl_and_apps'))
        self.btn_and_refresh_apps.setText(self.t('btn_and_refresh_apps'))
        self.btn_and_launch_app.setText(self.t('btn_and_launch_app'))
        self.btn_and_uninstall_app.setText(self.t('btn_and_uninstall_app'))
        self.btn_and_reboot.setText(self.t('btn_and_reboot'))
        self.lbl_and_shell.setText(self.t('lbl_and_shell'))
        self.btn_and_shell_run.setText(self.t('btn_and_shell_run'))
        if not self.and_connected:
            self.and_status.set_state('DISCONNECTED', self.t('and_status_idle'))
            if not self.and_info.text():
                self.and_info.setText(self.t('and_idle_hint'))

    def _adb_sync_status(self):
        try:
            st = self.api.adb_status() or {}
        except Exception:
            st = {}
        self.and_connected = bool(st.get('connected'))
        self._adb_render_status(st)

    def _adb_render_status(self, st):
        st = st or {}
        if st.get('connected'):
            model = st.get('model') or st.get('device') or st.get('host') or 'TV'
            self.and_status.set_state('CONNECTED', 'CONNECTED · ' + model)
            details = [st.get('manufacturer'), st.get('model'),
                       'Android ' + (st.get('android') or '?'),
                       'SDK ' + (st.get('sdk') or '?'), st.get('abi'), st.get('host')]
            self.and_info.setText(' · '.join([part for part in details if part]))
            self.and_summary.set_data(model, sub='Android ' + (st.get('android') or '?') +
                                      (' · ' + st['host'] if st.get('host') else ''))
        else:
            self.and_status.set_state('DISCONNECTED', self.t('and_status_idle'))
            self.and_summary.set_data('—', sub='не подключен' if self.lang == 'ru' else 'not connected')
            self.and_info.setText(self.t('and_idle_hint'))

    def _adb_render_progress(self, progress):
        if not hasattr(self, 'and_progress'):
            return
        total = progress.get('total') or 0
        phase = progress.get('phase') or ''
        if total:
            percent = int(progress.get('percent') or 0)
            self.and_progress.setValue(percent)
            sent_mb = (progress.get('sent') or 0) / 1048576.0
            total_mb = total / 1048576.0
            state = {'install': '', 'done': ' · установлено', 'error': ' · ошибка'}.get(phase, '')
            self.and_progress_lbl.setText('%d%% · %.1f / %.1f МБ%s' % (percent, sent_mb, total_mb, state))
        elif progress.get('message'):
            self.and_progress_lbl.setText(str(progress['message']))

    def _adb_found_selected(self, ip):
        if ip:
            self.and_ip.setText(ip)

    def _adb_require_connection(self):
        self._adb_sync_status()
        if self.and_connected:
            return True
        self.toast.show_toast('Сначала подключитесь к Android TV по ADB' if self.lang == 'ru'
                              else 'Connect to the Android TV over ADB first', 'warn')
        return False

    def adb_scan(self):
        self.log('$ adb scan · TCP 5555')
        self._run_async('and', self.api.adb_scan, self._adb_scan_done,
                        scan_title='SCANNING LAN FOR ADB 5555')

    def _adb_scan_done(self, result):
        if not isinstance(result, dict):
            return
        hosts = result.get('hosts') or []
        if not hosts:
            self.toast.show_toast('ADB-устройства не найдены' if self.lang == 'ru'
                                  else 'No ADB devices found', 'warn')
            return
        self.and_found.blockSignals(True)
        self.and_found.clear()
        for host in hosts:
            self.and_found.addItem(host)
        self.and_found.blockSignals(False)
        self.and_found.setVisible(True)
        self.lbl_and_found.setVisible(True)
        self.and_found.setCurrentIndex(0)
        self.and_ip.setText(hosts[0])
        self.toast.show_toast(('Найдено устройств: %d' if self.lang == 'ru' else 'Devices found: %d') % len(hosts), 'info')

    def adb_connect(self):
        ip = self.and_ip.text().strip()
        port = self.and_port.text().strip() or '5555'
        if not ip:
            self.toast.show_toast('Введите IP Android TV' if self.lang == 'ru' else 'Enter the Android TV IP', 'warn')
            return
        self.log('$ adb connect %s:%s' % (ip, port))
        self.and_status.set_state('CONNECTING', self.t('and_status_connecting'))
        self.and_info.setText('Ожидание ответа ТВ… Подтвердите запрос на экране телевизора.' if self.lang == 'ru'
                              else 'Waiting for the TV… Accept the prompt on the TV screen.')
        self._run_async('and', lambda: self.api.adb_connect(ip, port), self._adb_connect_done)

    def _adb_connect_done(self, result):
        if not isinstance(result, dict):
            return
        if result.get('ok') or result.get('connected'):
            self.and_connected = True
            self._adb_render_status(result)
            try:
                self.api.save_settings({'adb_ip': self.and_ip.text().strip(),
                                        'adb_port': self.and_port.text().strip()})
            except Exception:
                pass
            self.toast.show_toast('Подключено: ' + (result.get('model') or result.get('host') or 'Android TV'), 'info')
            self.adb_refresh_apps()
        else:
            self.and_connected = False
            self.and_status.set_state('ERROR', 'NOT AUTHORIZED' if result.get('needs_authorization') else 'DISCONNECTED')
            if result.get('needs_authorization'):
                self.and_info.setText('ТВ ждёт подтверждения на экране. Разрешите отладку и нажмите ПОДКЛЮЧИТЬ снова.'
                                      if self.lang == 'ru' else
                                      'The TV is waiting for on-screen confirmation. Allow debugging and press CONNECT again.')
            elif result.get('error'):
                self.and_info.setText(result['error'])

    def adb_disconnect(self):
        self._run_async('and', self.api.adb_disconnect, lambda _r: self._adb_sync_status())

    def adb_info(self):
        self._adb_sync_status()
        st = self.api.adb_status() or {}
        if not st.get('connected'):
            self.toast.show_toast('Сначала подключитесь к Android TV' if self.lang == 'ru'
                                  else 'Connect to the Android TV first', 'warn')
            return
        self.log('[i] ' + ' · '.join('%s=%s' % (k, v) for k, v in st.items() if v))

    def adb_pair(self):
        ip = self.and_ip.text().strip()
        port = self.and_pair_port.text().strip()
        code = self.and_pair_code.text().strip()
        if not ip or not port or not code:
            self.toast.show_toast('Нужны IP, порт сопряжения и код с экрана ТВ' if self.lang == 'ru'
                                  else 'IP, pairing port and the on-screen code are required', 'warn')
            return
        self.log('$ adb pair %s:%s' % (ip, port))
        self._run_async('and', lambda: self.api.adb_pair(ip, port, code), self._adb_pair_done)

    def _adb_pair_done(self, result):
        if isinstance(result, dict) and result.get('ok'):
            self.and_pair_code.setText('')
            self.toast.show_toast('Сопряжение выполнено, подключаюсь…' if self.lang == 'ru'
                                  else 'Paired — connecting…', 'info')
            self.adb_connect()

    def adb_browse_apk(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Выберите APK' if self.lang == 'ru' else 'Select an APK',
                                              '', 'Android package (*.apk);;All files (*)')
        if path:
            self.and_apk.setText(path)
        return path

    def adb_install(self, launch=False):
        if not self._adb_require_connection():
            return
        path = self.and_apk.text().strip()
        if not path:
            path = self.adb_browse_apk()
            if not path:
                return
        if not os.path.isfile(path):
            self.toast.show_toast('Файл APK не найден' if self.lang == 'ru' else 'APK file not found', 'error')
            return
        self.log('[!] Только доверенные APK: устанавливайте файлы из проверенных источников.' if self.lang == 'ru'
                 else '[!] Trusted APKs only: install files from sources you trust.')
        self.log('$ adb install %s%s' % ('--launch ' if launch else '', os.path.basename(path)))
        self.and_progress.setValue(0)
        self.and_progress_lbl.setText('0%')
        self._run_async('and', lambda: self.api.adb_install_apk(path, bool(launch)), self._adb_install_done,
                        scan_title='UPLOADING APK')

    def _adb_install_done(self, result):
        if not isinstance(result, dict):
            return
        if result.get('ok'):
            self.and_progress.setValue(100)
            package = result.get('package') or ''
            self.toast.show_toast('APK установлен' + (' · ' + package if package else ''), 'info')
            if package:
                self.and_summary.set_data(package, sub='установлено' if self.lang == 'ru' else 'installed')
            self.adb_refresh_apps()
        elif not result.get('cancelled'):
            self.and_progress.setValue(0)
            self.and_progress_lbl.setText('ошибка' if self.lang == 'ru' else 'failed')

    def adb_refresh_apps(self):
        if not self.and_connected:
            self._adb_sync_status()
        if not self.and_connected:
            return
        self._run_async('and', self.api.adb_list_packages, self._adb_apps_done)

    def _adb_apps_done(self, result):
        if not isinstance(result, dict) or not result.get('ok'):
            return
        packages = result.get('packages') or []
        self.and_apps.blockSignals(True)
        self.and_apps.clear()
        for pkg in packages:
            self.and_apps.addItem(pkg)
        self.and_apps.blockSignals(False)
        self.log('[i] Приложений на ТВ: %d' % len(packages) if self.lang == 'ru'
                 else '[i] Apps on the TV: %d' % len(packages))

    def _adb_selected_package(self):
        pkg = self.and_apps.currentText().strip()
        if not pkg:
            self.toast.show_toast('Выберите приложение из списка' if self.lang == 'ru'
                                  else 'Pick an app from the list', 'warn')
        return pkg

    def adb_launch_app(self):
        if not self._adb_require_connection():
            return
        pkg = self._adb_selected_package()
        if not pkg:
            return
        self.log('$ monkey -p %s' % pkg)
        self._run_async('and', lambda: self.api.adb_launch(pkg))

    def adb_uninstall_app(self):
        if not self._adb_require_connection():
            return
        pkg = self._adb_selected_package()
        if not pkg:
            return
        body = ('Удалить с телевизора ' + pkg + '?' if self.lang == 'ru'
                else 'Uninstall ' + pkg + ' from the TV?')
        if ConfirmDialog(self, 'ADB uninstall' if self.lang != 'ru' else 'Удаление приложения',
                         body, 'Удалить' if self.lang == 'ru' else 'Uninstall',
                         'Отмена' if self.lang == 'ru' else 'Cancel', danger=True).exec_() != ConfirmDialog.Accepted:
            return
        self.log('$ pm uninstall %s' % pkg)
        self._run_async('and', lambda: self.api.adb_uninstall(pkg),
                        lambda r: self.adb_refresh_apps() if isinstance(r, dict) and r.get('ok') else None)

    def adb_reboot(self):
        if not self._adb_require_connection():
            return
        body = 'Перезагрузить Android TV?' if self.lang == 'ru' else 'Reboot the Android TV?'
        if ConfirmDialog(self, 'ADB reboot' if self.lang != 'ru' else 'Перезагрузка ТВ',
                         body, 'Перезагрузить' if self.lang == 'ru' else 'Reboot',
                         'Отмена' if self.lang == 'ru' else 'Cancel', danger=True).exec_() != ConfirmDialog.Accepted:
            return
        self.and_status.set_state('CONNECTING', self.t('and_status_rebooting'))
        self._run_async('and', lambda: self.api.adb_reboot(''), self._adb_reboot_done)

    def _adb_reboot_done(self, result):
        if isinstance(result, dict) and result.get('ok'):
            self.and_connected = False
            self.and_status.set_state('DISCONNECTED', self.t('and_status_rebooting'))
            self.toast.show_toast('ТВ перезагружается' if self.lang == 'ru' else 'The TV is rebooting', 'info')

    def adb_shell_run(self):
        if not self._adb_require_connection():
            return
        command = self.and_shell.text().strip()
        if not command:
            self.toast.show_toast('Введите команду' if self.lang == 'ru' else 'Enter a command', 'warn')
            return
        self.log('$ adb shell %s' % command)
        self._run_async('and', lambda: self.api.adb_shell(command), self._adb_shell_done)

    def _adb_shell_done(self, result):
        if isinstance(result, dict) and result.get('ok') and result.get('output'):
            for line in str(result['output']).splitlines():
                self.and_term.append_line(line)

    def _build_footer(self):
        foot = QFrame()
        foot.setFixedHeight(26)
        foot.setStyleSheet('background:rgba(9,14,18,220);border-top:1px solid #18232b;')
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(20, 0, 6, 0)
        self.footer_lbl = QLabel()
        self.footer_lbl.setStyleSheet('color:#5d7380;font-size:10px;')
        fl.addWidget(self.footer_lbl)
        fl.addStretch(1)
        grip = QSizeGrip(foot)
        grip.setFixedSize(16, 16)
        grip.setStyleSheet('background:transparent;')
        fl.addWidget(grip)
        self.right_layout.addWidget(foot)

    # ------------------------------------------------------------------
    # Translations & Persistence
    # ------------------------------------------------------------------
    def _apply_translations(self):
        self.brand_sub.setText(self.t('app_sub'))
        self.tab_buttons[0].setText('▣   ' + self.t('nav_tv'))
        self.tab_buttons[1].setText('◈   ' + self.t('nav_sam'))
        self.tab_buttons[2].setText('◆   ' + self.t('nav_his'))
        self.tab_buttons[3].setText('◉   ' + self.t('nav_vpn'))
        self.tab_buttons[4].setText('✦   ' + self.t('nav_diag'))
        self.tab_buttons[5].setText('☎   MSB CALLBACK')
        self.tab_buttons[6].setText('⊞   ' + self.t('nav_sam_apps'))
        self.tab_buttons[7].setText('▤   ' + self.t('nav_and'))
        self.side_status_cap.setText(self.t('side_status'))
        self.side_tv_lbl.setText(self.t('side_tv'))
        self.side_sam_lbl.setText(self.t('side_sam'))
        self.side_his_lbl.setText(self.t('side_his'))
        self.side_vpn_lbl.setText(self.t('side_vpn'))
        self.side_hs_lbl.setText(self.t('side_hs'))
        self.side_eth_lbl.setText(self.t('side_eth'))
        self.fx_switch.setText(self.t('side_fx'))

        self._update_page_header()
        self._apply_android_translations()

        self.lbl_card_conn.setText(self.t('card_conn'))
        self.lbl_ip.setText(self.t('lbl_ip'))
        self.lbl_tv_pass.setText(self.t('lbl_tv_pass'))
        self.tv_pass.setPlaceholderText(self.t('ph_tv_pass'))
        self.chk_os26.setText(self.t('chk_os26'))
        self.hint_tv.setText(self.t('hint_tv'))
        self.btn_connect_tv.setText(self.t('btn_connect_tv'))
        self.btn_disconnect_tv.setText(self.t('btn_disconnect_tv'))

        self.lbl_card_reg.setText(self.t('card_reg'))
        self.lbl_area.setText(self.t('lbl_area'))
        self.lbl_area_custom.setText(self.t('lbl_area_custom'))
        self.region_code_input.setPlaceholderText(self.t('ph_area_custom'))

        cur_code = self.region_code_input.text().strip()
        cur_idx = max(0, self.region_combo.currentIndex())
        self.region_combo.blockSignals(True)
        self.region_combo.clear()
        for en_lbl, ru_lbl, _code, _verified in REGIONS:
            self.region_combo.addItem(ru_lbl if self.lang == 'ru' else en_lbl)
        self.region_combo.addItem(self.t('region_custom_item'))
        if cur_code:
            matched = next((i for i, (_e, _r, c, _v) in enumerate(REGIONS) if c == cur_code), None)
            self.region_combo.setCurrentIndex(matched if matched is not None else len(REGIONS))
        else:
            self.region_combo.setCurrentIndex(min(cur_idx, len(REGIONS)))
        self.region_combo.blockSignals(False)

        self.btn_read.setText(self.t('btn_read'))
        self.btn_verify.setText(self.t('btn_verify'))
        self.btn_write.setText(self.t('btn_write'))
        self.warn_nvram.setText(self.t('warn_nvram'))
        self.lbl_belet.setText(self.t('card_belet'))
        self.belet_desc.setText(self.t('belet_desc'))
        self.btn_belet_install.setText(self.t('btn_belet_install'))
        self.btn_belet_launch.setText(self.t('btn_belet_launch'))
        self.btn_belet_remove.setText(self.t('btn_belet_remove'))
        self.belet_lg_hint.setText(self.t('belet_lg_hint'))
        self.btn_belet_lg_install.setText(self.t('btn_belet_lg_install'))
        self.btn_belet_lg_launch.setText(self.t('btn_belet_lg_launch'))
        self.btn_belet_lg_remove.setText(self.t('btn_belet_lg_remove'))
        self.btn_lg_timesync.setText(self.t('btn_lg_timesync'))
        self.lg_timesync_hint.setText(self.t('lg_timesync_hint'))
        self.btn_lg_clock_on.setText(self.t('btn_lg_clock_on'))
        self.btn_lg_clock_off.setText(self.t('btn_lg_clock_off'))
        self.btn_lg_devmode_install.setText(self.t('btn_lg_devmode_install'))
        self.btn_lg_devmode_status.setText(self.t('btn_lg_devmode_status'))
        self.btn_lg_devmode_remove.setText(self.t('btn_lg_devmode_remove'))

        self.lbl_alem.setText(self.t('card_alemtv'))
        self.alem_desc.setText(self.t('alemtv_desc'))
        self.lbl_alem_portal.setText(self.t('lbl_alem_portal'))
        self.btn_alem_install.setText(self.t('btn_alemtv_install'))
        self.btn_alem_launch.setText(self.t('btn_alemtv_launch'))
        self.btn_alem_remove.setText(self.t('btn_alemtv_remove'))

        self.kpi_tv.lbl.setText(self.t('kpi_tv'))
        if not self.tv_connected:
            backup = self.settings.get('last_tv_area_backup')
            sub = (self.t('backup_prefix') + backup) if backup else self.t('backup_none')
            self.kpi_tv.set_data(self.t('kpi_tv_idle'), '#edf5fa', sub)
        self.kpi_area.lbl.setText(self.t('kpi_area'))
        self.kpi_vpn.lbl.setText(self.t('kpi_vpn'))
        if cur_code:
            self._update_area_kpi(cur_code)
        else:
            self._on_region_changed()

        for term in (self.tv_term, self.sam_term, self.his_term, self.vpn_term):
            term.set_labels(self.t('term_title'), self.t('btn_copy'), self.t('btn_save'), self.t('btn_clear'))

        self.lbl_his_conn.setText(self.t('his_card_conn'))
        self.his_lbl_ip.setText(self.t('his_lbl_ip'))
        self.btn_his_scan.setText(self.t('his_btn_scan'))
        self.his_lbl_found.setText(self.t('his_lbl_found'))
        self.his_lbl_profile.setText(self.t('his_lbl_profile'))
        self.his_hint_pair.setText(self.t('his_hint_pair'))
        self.btn_his_pair.setText(self.t('his_btn_pair'))
        self.btn_his_forget.setText(self.t('his_btn_forget'))
        self.btn_his_plan.setText(self.t('his_btn_plan'))
        self.his_lbl_pin.setText(self.t('his_lbl_pin'))
        self.btn_his_confirm_pin.setText(self.t('his_btn_confirm_pin'))
        self.btn_his_cancel_pin.setText(self.t('his_btn_cancel_pin'))

        self.lbl_his_belet.setText(self.t('his_card_belet'))
        self.his_belet_desc.setText(self.t('his_belet_desc'))
        self.his_lbl_belet_mode.setText(self.t('his_lbl_belet_mode'))
        self.his_lbl_belet_url.setText(self.t('his_lbl_belet_url'))
        self.btn_his_belet_install.setText(self.t('his_btn_belet_install'))
        self.btn_his_belet_launch.setText(self.t('his_btn_belet_launch'))

        self.lbl_his_alem.setText(self.t('his_card_alem'))
        self.his_alem_desc.setText(self.t('his_alem_desc'))
        self.his_lbl_alem_portal.setText(self.t('his_lbl_alem_portal'))
        self.his_lbl_alem_mode.setText(self.t('his_lbl_alem_mode'))
        self.btn_his_alem_install.setText(self.t('his_btn_alem_install'))
        self.btn_his_alem_launch.setText(self.t('his_btn_alem_launch'))

        self.lbl_his_cb.setText(self.t('his_card_cb'))
        self.his_cb_desc.setText(self.t('his_cb_desc'))
        self.his_lbl_cb_mode.setText(self.t('his_lbl_cb_mode'))
        self.his_lbl_cb_url.setText(self.t('his_lbl_cb_url'))
        self.btn_his_cb_install.setText(self.t('his_btn_cb_install'))
        self.btn_his_cb_launch.setText(self.t('his_btn_cb_launch'))

        self.lbl_his_custom.setText(self.t('his_card_custom'))
        self.his_lbl_custom_id.setText(self.t('his_lbl_custom_id'))
        self.his_lbl_custom_title.setText(self.t('his_lbl_custom_title'))
        self.his_lbl_custom_url.setText(self.t('his_lbl_custom_url'))
        self.his_lbl_custom_icon.setText(self.t('his_lbl_custom_icon'))
        self.btn_his_custom_install.setText(self.t('his_btn_custom_install'))
        self.btn_his_custom_launch.setText(self.t('his_btn_custom_launch'))
        self.btn_his_list_apps.setText(self.t('his_btn_list_apps'))
        self.btn_his_launch_sel.setText(self.t('his_btn_launch_sel'))

        self.lbl_his_portal.setText(self.t('his_card_portal'))
        self.his_portal_desc.setText(self.t('his_portal_desc'))
        self.btn_his_portal_start.setText(self.t('his_btn_portal_start'))
        self.btn_his_portal_vidaahub.setText(self.t('his_btn_portal_vidaahub'))
        self.btn_his_portal_open_tv.setText(self.t('his_btn_portal_open_tv'))
        self.btn_his_portal_diag.setText(self.t('his_btn_portal_diag'))
        self.btn_his_portal_stop.setText(self.t('his_btn_portal_stop'))

        self.kpi_his_tv.lbl.setText(self.t('his_kpi_tv'))
        self.kpi_his_pair.lbl.setText(self.t('his_kpi_pair'))
        self.kpi_his_portal.lbl.setText(self.t('his_kpi_portal'))
        self.his_remote_title.setText(self.t('his_remote_title'))
        self._refresh_hisense_status_ui()

        self.lbl_sam_conn.setText(self.t('sam_card_conn'))
        self.sam_lbl_ip.setText(self.t('sam_lbl_ip'))
        self.btn_sam_scan.setText(self.t('sam_btn_scan'))
        self.sam_lbl_found.setText(self.t('sam_lbl_found'))
        self.sam_lbl_proto.setText(self.t('sam_lbl_proto'))
        self.sam_hint_pair.setText(self.t('sam_hint_pair'))
        self.btn_sam_conn.setText(self.t('sam_btn_conn'))
        self.btn_sam_disc.setText(self.t('sam_btn_disc'))

        self.lbl_sam_svc.setText(self.t('sam_card_svc'))
        self.sam_svc_hint.setText(self.t('sam_svc_hint'))
        self.btn_sam_sm.setText(self.t('sam_btn_sm'))
        self.btn_sam_3spd.setText(self.t('sam_btn_3spd'))
        self.btn_sam_adv.setText(self.t('sam_btn_adv'))
        self.btn_sam_opt.setText(self.t('sam_btn_opt'))
        self.btn_sam_exit.setText(self.t('sam_btn_exit'))
        self.sam_lbl_hosp.setText(self.t('sam_lbl_hosp'))
        self.sam_lbl_localset.setText(self.t('sam_lbl_localset'))
        self._on_sam_localset_changed()
        self.btn_sam_sys_tune.setText(self.t('btn_sys_tune'))
        self.btn_sam_smarthub.setText(self.t('sam_btn_smarthub'))
        self.btn_sam_reset.setText(self.t('sam_btn_reset'))
        self.btn_sam_power.setText(self.t('sam_btn_power'))
        self.lbl_sam_belet.setText(self.t('sam_card_belet'))
        self.sam_belet_desc.setText(self.t('sam_belet_desc'))
        self.btn_sam_sdb_check.setText(self.t('sam_btn_sdb_check'))
        self.btn_sam_cert.setText(self.t('sam_btn_cert'))
        self.btn_sam_belet_install.setText(self.t('sam_btn_belet_install'))
        self.btn_sam_belet_direct.setText(self.t('sam_btn_belet_direct'))
        self.btn_sam_belet_launch.setText(self.t('sam_btn_belet_launch'))
        self.btn_sam_belet_remove.setText(self.t('sam_btn_belet_remove'))

        self.lbl_sam_alem.setText(self.t('sam_card_alemtv'))
        self.sam_alem_desc.setText(self.t('sam_alemtv_desc'))
        self.lbl_sam_alem_portal.setText(self.t('sam_lbl_alem_portal'))
        self.btn_sam_alem_install.setText(self.t('sam_btn_alemtv_install'))
        self.btn_sam_alem_launch.setText(self.t('sam_btn_alemtv_launch'))
        self.btn_sam_alem_remove.setText(self.t('sam_btn_alemtv_remove'))

        self.lbl_sam_time.setText(self.t('sam_card_time'))
        self.sam_time_desc.setText(self.t('sam_time_desc'))
        self.sam_time_lbl_mode.setText(self.t('sam_time_lbl_mode'))
        cur_stm_mode = self.sam_time_mode_combo.currentData() or 'gateway'
        self.sam_time_mode_combo.blockSignals(True)
        self.sam_time_mode_combo.setItemText(
            0,
            'Шлюз времени NEON (DNS :53 + /openapi/timesync :80 + NTP :123)'
            if self.lang == 'ru'
            else 'NEON Time Gateway (DNS :53 + /openapi/timesync :80 + NTP :123)',
        )
        self.sam_time_mode_combo.setItemText(
            1,
            'Прямая DNS A-запись (DNS :53 → IP целевого сервера)'
            if self.lang == 'ru'
            else 'Direct DNS A-record rewrite (DNS :53 → Target IP)',
        )
        m_idx = self.sam_time_mode_combo.findData(cur_stm_mode)
        if m_idx >= 0:
            self.sam_time_mode_combo.setCurrentIndex(m_idx)
        self.sam_time_mode_combo.blockSignals(False)
        self.sam_time_lbl_target.setText(self.t('sam_time_lbl_target'))
        cur_target_txt = self.sam_time_target_input.text().strip()
        self.sam_time_preset_combo.blockSignals(True)
        self.sam_time_preset_combo.clear()
        for p in TIME_TARGET_PRESETS:
            self.sam_time_preset_combo.addItem(p['label_ru'] if self.lang == 'ru' else p['label_en'], p['id'])
        self.sam_time_preset_combo.addItem(
            'Свой домен или IPv4...' if self.lang == 'ru' else 'Custom domain or IPv4...',
            'custom',
        )
        p_match = self.sam_time_preset_combo.findData(cur_target_txt)
        self.sam_time_preset_combo.setCurrentIndex(p_match if p_match >= 0 else self.sam_time_preset_combo.count() - 1)
        self.sam_time_preset_combo.blockSignals(False)
        self.sam_time_lbl_sources.setText(self.t('sam_time_lbl_sources'))
        self.sam_time_chk_check.setText(self.t('sam_time_chk_check'))
        self.sam_time_chk_autostop.setText(self.t('sam_time_chk_autostop'))
        self.sam_time_lbl_upstream.setText(self.t('sam_time_lbl_upstream'))
        self.btn_sam_time_start.setText(self.t('sam_time_btn_start'))
        self.btn_sam_time_stop.setText(self.t('sam_time_btn_stop'))
        self.btn_sam_time_sync.setText(self.t('sam_time_btn_sync'))
        self.btn_sam_time_diag.setText(self.t('sam_time_btn_diag'))
        self.sam_time_note_nopc.setText(self.t('sam_time_note_nopc'))
        self.sam_time_remote_title.setText(self.t('sam_time_remote_title'))
        self.sam_time_lbl_remote_host.setText(self.t('sam_time_lbl_remote_host'))
        self.sam_time_lbl_remote_user.setText(self.t('sam_time_lbl_remote_user'))
        self.sam_time_lbl_remote_pass.setText(self.t('sam_time_lbl_remote_pass'))
        self.btn_sam_time_deploy.setText(self.t('sam_time_btn_deploy'))
        self.btn_sam_time_export.setText(self.t('sam_time_btn_export'))
        self.btn_sam_time_snippets.setText(self.t('sam_time_btn_snippets'))
        self.sam_text_input.setPlaceholderText(self.t('sam_txt_placeholder'))
        self.btn_sam_send_text.setText(self.t('sam_btn_send_text'))
        self.btn_sam_hotel.setText(self.t('sam_btn_hotel'))
        self._refresh_sam_time_status()

        self._update_sam_host_ip_label()

        self.kpi_sam.lbl.setText(self.t('sam_kpi_tv'))
        self.kpi_sam_proto.lbl.setText(self.t('sam_kpi_proto'))
        self.kpi_sam_country.lbl.setText(self.t('sam_kpi_country'))
        if not self.sam_connected:
            self.kpi_sam.set_data(self.t('sam_kpi_idle'), '#edf5fa', 'LAN 8002 / 8001')
            self.kpi_sam_proto.set_data(self.t('sam_kpi_proto_idle'), '#8fa4b2', self.sam_port_combo.currentData() or 'auto')
        self.sam_remote_title.setText(self.t('sam_remote_title'))
        self.sam_kb_toggle.setText(self.t('sam_kb_nav'))

        self.btn_sys_tune.setText(self.t('btn_sys_tune'))
        self.btn_reboot.setText(self.t('btn_reboot'))
        self.reboot_hint.setText(self.t('reboot_hint'))

        self.lbl_happ.setText(self.t('happ_card'))
        self.happ_desc.setText(self.t('happ_desc'))
        self.lbl_happ_input.setText(self.t('happ_lbl_input'))
        self.happ_input.setPlaceholderText(self.t('happ_ph_input'))
        self.btn_happ_paste.setText(self.t('happ_btn_paste'))
        self.btn_happ_import.setText(self.t('happ_btn_import'))
        self.btn_happ_update.setText(self.t('happ_btn_update'))
        self.lbl_happ_sub.setText(self.t('happ_lbl_sub'))
        self.btn_happ_del_sub.setText(self.t('happ_btn_del_sub'))
        self.lbl_happ_nodes.setText(self.t('happ_lbl_nodes'))
        self.btn_happ_ping.setText(self.t('happ_btn_ping'))
        self.btn_happ_best.setText(self.t('happ_btn_best'))
        self.btn_happ_conn.setText(self.t('happ_btn_conn'))
        self.btn_happ_disc.setText(self.t('happ_btn_disc'))
        self.lbl_happ_mode.setText(self.t('happ_lbl_mode'))
        self.lbl_happ_route.setText(self.t('happ_lbl_route'))
        cur_hm = self.happ_mode_combo.currentData() or 'tun'
        self.happ_mode_combo.blockSignals(True)
        self.happ_mode_combo.setItemText(0, 'TUN (Весь ПК + ТВ)' if self.lang == 'ru' else 'TUN (System + TV)')
        self.happ_mode_combo.setItemText(1, 'Mixed (TUN + Прокси)' if self.lang == 'ru' else 'Mixed (TUN + Proxy)')
        self.happ_mode_combo.setItemText(2, 'Только Прокси (HTTP/SOCKS)' if self.lang == 'ru' else 'Proxy Only (HTTP/SOCKS)')
        idx_hm = self.happ_mode_combo.findData(cur_hm)
        if idx_hm >= 0:
            self.happ_mode_combo.setCurrentIndex(idx_hm)
        self.happ_mode_combo.blockSignals(False)

        cur_hr = self.happ_route_combo.currentData() or 'bypass_lan_ru'
        self.happ_route_combo.blockSignals(True)
        self.happ_route_combo.setItemText(0, 'Без РФ и LAN (Bypass RU+LAN)' if self.lang == 'ru' else 'Bypass RU + LAN')
        self.happ_route_combo.setItemText(1, 'Весь трафик (Global)' if self.lang == 'ru' else 'Global (All)')
        self.happ_route_combo.setItemText(2, 'Правило подписки (happ://routing)' if self.lang == 'ru' else 'Custom (happ://routing)')
        idx_hr = self.happ_route_combo.findData(cur_hr)
        if idx_hr >= 0:
            self.happ_route_combo.setCurrentIndex(idx_hr)
        self.happ_route_combo.blockSignals(False)

        self.chk_happ_frag.setText(self.t('happ_chk_frag'))
        self.chk_happ_hwid.setText(self.t('happ_chk_hwid'))
        self.chk_happ_sysproxy.setText(self.t('happ_chk_sysproxy'))
        self.chk_happ_lan.setText(self.t('happ_chk_lan'))
        self.btn_happ_desktop.setText(self.t('happ_btn_desktop'))
        if self._happ_state:
            self._render_happ_state(self._happ_state)

        self.lbl_vpn1.setText(self.t('vpn_card1'))
        self.vpn_card1_desc.setText(self.t('vpn_card1_desc'))
        self.lbl_profile.setText(self.t('lbl_profile'))
        self.btn_browse.setText(self.t('btn_browse'))
        self.btn_refresh_prof.setText(self.t('btn_refresh'))
        self.lbl_vpn_user.setText(self.t('lbl_vpn_user'))
        self.vpn_user.setPlaceholderText(self.t('ph_vpn_user'))
        self.lbl_vpn_pass.setText(self.t('lbl_vpn_pass'))
        self.vpn_pass.setPlaceholderText(self.t('ph_vpn_pass'))
        self.lbl_vpn_key_pass.setText(self.t('lbl_vpn_key_pass'))
        self.vpn_key_pass.setPlaceholderText(self.t('ph_vpn_key_pass'))
        self.btn_vpn_conn.setText(self.t('btn_vpn_conn'))
        self.btn_vpn_disc.setText(self.t('btn_vpn_disc'))
        self.vpn_stat_lbl.setText(self.t('vpn_stat_lbl'))

        self.lbl_dns.setText(self.t('dns_card'))
        self.dns_desc.setText(self.t('dns_desc'))
        self.lbl_dns_preset.setText(self.t('lbl_dns_preset'))
        cur_dns_mode = self.dns_preset_combo.currentData() or 'auto'
        self.dns_preset_combo.blockSignals(True)
        self.dns_preset_combo.clear()
        for pid, p in DNS_PRESETS.items():
            self.dns_preset_combo.addItem(p['label_ru'] if self.lang == 'ru' else p['label_en'], pid)
        d_idx = self.dns_preset_combo.findData(cur_dns_mode)
        if d_idx >= 0:
            self.dns_preset_combo.setCurrentIndex(d_idx)
        self.dns_preset_combo.blockSignals(False)
        self.lbl_dns_primary.setText(self.t('lbl_dns_primary'))
        self.lbl_dns_secondary.setText(self.t('lbl_dns_secondary'))
        is_auto_dns = (self.dns_preset_combo.currentData() or 'auto') == 'auto'
        self.dns_primary.setPlaceholderText(self.t('ph_dns_auto') if is_auto_dns else self.t('ph_dns_primary'))
        self.dns_secondary.setPlaceholderText(self.t('ph_dns_auto') if is_auto_dns else self.t('ph_dns_secondary'))
        self.chk_dns_uplink.setText(self.t('chk_dns_uplink'))
        self.btn_dns_apply.setText(self.t('btn_dns_apply'))
        self.btn_dns_reset.setText(self.t('btn_dns_reset'))
        self.dns_stat_lbl.setText(self.t('dns_stat_lbl'))
        self._sync_dns_status_label()

        self.lbl_eth.setText(self.t('eth_card'))
        self.eth_desc.setText(self.t('eth_desc'))
        self.lbl_eth_iface.setText(self.t('lbl_eth_iface'))
        self.eth_auto_hint.setText(self.t('eth_auto_hint'))
        self.btn_eth_start.setText(self.t('btn_eth_start'))
        self.btn_eth_direct.setText('Share internet without VPN' if self.lang == 'en' else 'Раздать интернет без VPN')
        self.btn_eth_stop.setText(self.t('btn_eth_stop'))
        if self.eth_combo.count() > 0 and self.eth_combo.itemData(0) == '':
            self.eth_combo.setItemText(0, 'Автовыбор (физический Ethernet)' if self.lang == 'ru' else 'Auto (Physical Ethernet)')

        self.lbl_hs.setText(self.t('hs_card'))
        self.hs_desc.setText(self.t('hs_desc'))
        self.lbl_ssid.setText(self.t('lbl_ssid'))
        self.lbl_hs_pass.setText(self.t('lbl_hs_pass'))
        self.hs_pass.setPlaceholderText(self.t('ph_hs_pass'))
        self.btn_hs_start.setText(self.t('btn_hs_start'))
        self.btn_combined_vpn.setText('Ethernet + hotspot via VPN' if self.lang == 'en' else 'Ethernet + точка через VPN')
        self.btn_combined_direct.setText('Ethernet + hotspot without VPN' if self.lang == 'en' else 'Ethernet + точка без VPN')
        self.btn_hs_stop.setText(self.t('btn_hs_stop'))
        self.btn_hs_win.setText(self.t('btn_hs_win'))

        self.lbl_ics.setText(self.t('ics_card'))
        self.ics_desc.setText(self.t('ics_desc'))
        self.btn_adapters.setText(self.t('btn_adapters'))
        self.lbl_pub.setText(self.t('lbl_pub'))
        self.lbl_priv.setText(self.t('lbl_priv'))
        self.btn_share.setText(self.t('btn_share'))
        self.btn_stop_ics.setText(self.t('btn_stop_ics'))
        self.failsafe_warn.setText(self.t('failsafe_warn'))

        # Segmented section filter pills & Conf right-pane quick bar / KPIs
        self.btn_sam_seg_all.setText(self.t('seg_all'))
        self.btn_sam_seg_ctrl.setText(self.t('sam_seg_ctrl'))
        self.btn_sam_seg_apps.setText(self.t('sam_seg_apps'))
        self.btn_sam_seg_time.setText(self.t('sam_seg_time'))

        self.btn_his_seg_all.setText(self.t('seg_all'))
        self.btn_his_seg_ctrl.setText(self.t('his_seg_ctrl'))
        self.btn_his_seg_apps.setText(self.t('his_seg_apps'))
        self.btn_his_seg_tools.setText(self.t('his_seg_tools'))

        self.btn_conf_seg_all.setText(self.t('seg_all'))
        self.btn_conf_seg_connect.setText(self.t('conf_seg_connect'))
        self.btn_conf_seg_share.setText(self.t('conf_seg_share'))
        self.btn_conf_seg_dns.setText(self.t('conf_seg_dns'))

        self.kpi_conf_conn.lbl.setText(self.t('kpi_conf_tunnel'))
        self.kpi_conf_share.lbl.setText(self.t('kpi_conf_share'))
        self.kpi_conf_dns.lbl.setText(self.t('kpi_conf_dns'))
        self.btn_quick_disc.setText(self.t('btn_quick_disc'))
        self.btn_quick_stop_share.setText(self.t('btn_quick_stop_share'))
        self.btn_quick_adapters.setText('⟳ Адаптеры' if self.lang == 'ru' else '⟳ Adapters')
        c_tip = 'Свернуть / развернуть блок' if self.lang == 'ru' else 'Collapse / expand section'
        for cbtn in self.findChildren(QPushButton, 'CardCollapseBtn'):
            cbtn.setToolTip(c_tip)

        self.diag_title.setText(self.t('diag_title'))
        self.diag_sub.setText(self.t('diag_sub'))
        self.btn_diag_run.setText(self.t('btn_diag_run'))
        self.btn_diag_copy.setText(self.t('btn_diag_copy'))
        self.btn_diag_logs.setText(self.t('btn_diag_logs'))
        self.diag_os_card.lbl.setText(self.t('diag_os'))
        self.diag_admin_card.lbl.setText(self.t('diag_admin'))
        self.diag_ovpn_card.lbl.setText(self.t('diag_ovpn'))
        self.diag_wifi_card.lbl.setText(self.t('diag_wifi'))
        self.diag_adapters_lbl.setText(self.t('diag_adapters'))
        self.diag_table.setHorizontalHeaderLabels([
            self.t('col_name'),
            self.t('col_device'),
            self.t('col_status'),
            self.t('col_ics'),
        ])

        # Samsung Apps Catalog tab translations
        self.lbl_sam_apps_src_card.setText(self.t('nav_sam_apps'))
        self.lbl_sam_apps_list_card.setText('Apps2Samsung Catalog' if self.lang == 'en' else 'Каталог Apps2Samsung')
        self.sam_apps_attr_lbl.setText(self.t('sam_apps_attr_prefix') + 'Apps2Samsung/tizen-community-packages')
        self.btn_sam_apps_repo.setText(self.t('sam_apps_btn_catalog_repo'))
        self.lbl_sam_apps_ip.setText(self.t('sam_apps_lbl_ip'))
        self.btn_sam_apps_check_tv.setText(self.t('sam_apps_btn_check_tv'))
        self.btn_sam_apps_refresh.setText(self.t('sam_apps_btn_refresh'))
        self.sam_apps_adult_chk.setText(self.t('sam_apps_chk_adult'))
        self.sam_apps_search.setPlaceholderText(self.t('sam_apps_ph_search'))
        self.lbl_sam_apps_variant.setText(self.t('sam_apps_lbl_variant'))
        self.sam_apps_settings_title.setText(self.t('sam_apps_lbl_settings'))
        self.btn_sam_apps_install.setText(self.t('sam_apps_btn_install'))
        self.btn_sam_apps_launch.setText(self.t('sam_apps_btn_launch'))
        self.btn_sam_apps_uninstall.setText(self.t('sam_apps_btn_uninstall'))
        self.btn_sam_apps_app_repo.setText(self.t('sam_apps_btn_repo'))
        self._rebuild_sam_apps_categories()
        self._render_samsung_apps_list()

        self.footer_lbl.setText(self.t('footer'))
        self._refresh_env_badge()
        self._sync_status_badges()

    def _update_page_header(self):
        titles = [
            ('page_tv_title', 'page_tv_sub'),
            ('page_sam_title', 'page_sam_sub'),
            ('page_his_title', 'page_his_sub'),
            ('page_vpn_title', 'page_vpn_sub'),
            ('page_diag_title', 'page_diag_sub'),
            None,
            ('page_sam_apps_title', 'page_sam_apps_sub'),
            ('page_and_title', 'page_and_sub'),
        ]
        if self.current_tab == 5:
            self.page_title.setText('MSB CALLBACK')
            self.page_sub.setText('Meryosab Callback · Ашхабад')
            return
        tk, sk = titles[self.current_tab]
        self.page_title.setText(self.t(tk))
        self.page_sub.setText(self.t(sk))

    def _restore_saved_inputs(self):
        self.and_ip.setText(self.settings.get('adb_ip', '192.168.1.102'))
        self.and_port.setText(str(self.settings.get('adb_port', '5555')))
        self.tv_ip.setText(self.settings.get('tv_ip', '192.168.1.100'))
        self.chk_os26.setChecked(bool(self.settings.get('webos26', False)))
        sam_ip_val = self.settings.get('samsung_ip', '192.168.1.101')
        self.sam_ip.setText(sam_ip_val)
        self.sam_apps_ip.setText(sam_ip_val)
        self.sam_apps_adult_chk.setChecked(bool(self.settings.get('samsung_catalog_show_adult', False)))
        self.his_ip.setText(self.settings.get('hisense_ip', '192.168.1.102'))
        hp_idx = self.his_profile_combo.findData(str(self.settings.get('hisense_auth_profile', 'auto') or 'auto'))
        if hp_idx >= 0:
            self.his_profile_combo.setCurrentIndex(hp_idx)
        hbm_idx = self.his_belet_mode_combo.findData(str(self.settings.get('hisense_belet_mode') or 'lan_server'))
        if hbm_idx >= 0:
            self.his_belet_mode_combo.setCurrentIndex(hbm_idx)
        self.his_belet_url.setText(str(self.settings.get('hisense_belet_url') or 'https://belet.tm/'))
        self._on_his_belet_mode_changed()
        saved_ha_portal = str(self.settings.get('hisense_alem_portal') or ALEMTV_DEFAULT_PORTAL)
        ha_idx = self.his_alem_combo.findData(saved_ha_portal)
        if ha_idx >= 0:
            self.his_alem_combo.setCurrentIndex(ha_idx)
        else:
            self.his_alem_combo.setCurrentIndex(self.his_alem_combo.count() - 1)
            self.his_alem_custom.setText(saved_ha_portal)
            self.his_alem_custom.setVisible(True)
        ham_idx = self.his_alem_mode_combo.findData(str(self.settings.get('hisense_alem_mode') or 'lan_server'))
        if ham_idx >= 0:
            self.his_alem_mode_combo.setCurrentIndex(ham_idx)
        hcb_idx = self.his_cb_mode_combo.findData(str(self.settings.get('hisense_callback_mode') or 'data_url'))
        if hcb_idx >= 0:
            self.his_cb_mode_combo.setCurrentIndex(hcb_idx)
        self.his_cb_custom_url.setText(str(self.settings.get('hisense_callback_custom_url') or ''))
        self._on_his_cb_mode_changed()
        self.his_custom_id.setText(str(self.settings.get('hisense_custom_id') or 'neon.customapp'))
        self.his_custom_title.setText(str(self.settings.get('hisense_custom_title') or 'My TV App'))
        self.his_custom_url.setText(str(self.settings.get('hisense_custom_url') or ''))
        self.his_custom_icon.setText(str(self.settings.get('hisense_custom_icon') or ''))
        self._refresh_hisense_status_ui()
        saved_sam_port = str(self.settings.get('samsung_port', 'auto') or 'auto')
        p_idx = self.sam_port_combo.findData(saved_sam_port)
        if p_idx >= 0:
            self.sam_port_combo.setCurrentIndex(p_idx)
        saved_st_mode = str(self.settings.get('samsung_time_mode', 'gateway') or 'gateway')
        stm_idx = self.sam_time_mode_combo.findData(saved_st_mode)
        if stm_idx >= 0:
            self.sam_time_mode_combo.setCurrentIndex(stm_idx)
        saved_st_target = str(self.settings.get('samsung_time_target', 'time.cloudflare.com') or 'time.cloudflare.com')
        self.sam_time_target_input.blockSignals(True)
        self.sam_time_target_input.setText(saved_st_target)
        self.sam_time_target_input.blockSignals(False)
        self._on_sam_time_target_edited(saved_st_target)
        self.sam_time_sources_input.setText(
            str(self.settings.get('samsung_time_sources') or ', '.join(SAMSUNG_TIME_DEFAULT_SOURCES))
        )
        self.sam_time_chk_check.setChecked(bool(self.settings.get('samsung_time_intercept_check', True)))
        self.sam_time_chk_autostop.setChecked(bool(self.settings.get('samsung_time_autostop', False)))
        self.sam_time_upstream_input.setText(str(self.settings.get('samsung_time_upstream_dns', '') or ''))
        self.sam_time_remote_host.setText(str(self.settings.get('samsung_time_remote_host', '') or ''))
        self.sam_time_remote_user.setText(str(self.settings.get('samsung_time_remote_user', 'root') or 'root'))
        self.sam_time_remote_port.setText(str(self.settings.get('samsung_time_remote_port', 22) or 22))
        self._refresh_sam_time_status()
        self.hs_ssid.setText(self.settings.get('hotspot_ssid', 'NEON-NET') or 'NEON-NET')
        self._apply_dns_ui_state(
            self.settings.get('dns_mode', 'auto'),
            self.settings.get('dns_primary', ''),
            self.settings.get('dns_secondary', ''),
            self.settings.get('dns_apply_uplink', False),
        )
        saved_code = str(self.settings.get('region_code', '22282') or '22282').strip()
        self.region_code_input.blockSignals(True)
        self.region_code_input.setText(saved_code)
        self.region_code_input.blockSignals(False)
        matched = next((idx for idx, (_e, _r, code, _v) in enumerate(REGIONS) if code == saved_code), None)
        self.region_combo.blockSignals(True)
        self.region_combo.setCurrentIndex(matched if matched is not None else len(REGIONS))
        self.region_combo.blockSignals(False)
        self._update_area_kpi(saved_code)

    def _refresh_env_badge(self):
        win = self.api.windows_info()
        adm = self.api.is_admin()
        os_tag = win['label']
        if win['is_windows']:
            adm_tag = self.t('admin_ok') if adm else self.t('admin_no')
            self.env_badge.setText(f'{os_tag} · {adm_tag}')
            self.env_badge.setProperty('warn', 'false' if adm else 'true')
        else:
            self.env_badge.setText(f'{os_tag} · Preview')
            self.env_badge.setProperty('warn', 'true')
        self.env_badge.style().unpolish(self.env_badge)
        self.env_badge.style().polish(self.env_badge)

    # ------------------------------------------------------------------
    # Navigation, Drag/Resize & Tray
    # ------------------------------------------------------------------
    def switch_tab(self, index):
        self.current_tab = index
        self.stack.setCurrentIndex(index)
        for i, btn in enumerate(self.tab_buttons):
            btn.setProperty('active', 'true' if i == index else 'false')
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        if hasattr(self, 'page_title'):
            self._update_page_header()
        if index == 6 and not self._sam_apps_loaded and not self.sam_apps_busy:
            self.refresh_samsung_catalog(force=False)
        if index == 7:
            self._adb_sync_status()

    def _on_fx_toggled(self, enabled):
        self.backdrop.set_fx_enabled(enabled)

    def toggle_fx(self):
        new_state = not self.backdrop.fx_enabled
        self.fx_switch.setChecked(new_state)
        self.backdrop.set_fx_enabled(new_state)

    def toggle_language(self):
        self.lang = 'en' if self.lang == 'ru' else 'ru'
        self.api.save_settings({'language': self.lang})
        self._apply_translations()
        if hasattr(self, '_last_diag'):
            self._render_diagnostics(self._last_diag)

    def _toggle_echo(self, line_edit, btn):
        is_pw = line_edit.echoMode() == QLineEdit.Password
        line_edit.setEchoMode(QLineEdit.Normal if is_pw else QLineEdit.Password)
        btn.setText('HIDE' if is_pw else 'SHOW')

    def _toggle_maximize(self):
        if self.isMaximized():
            self.showNormal()
            self.max_btn.setText('□')
        else:
            self.showMaximized()
            self.max_btn.setText('❐')

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Wheel and isinstance(obj, QComboBox):
            view = obj.view()
            if view is None or not view.isVisible():
                p = obj.parentWidget()
                while p is not None and not isinstance(p, QScrollArea):
                    p = p.parentWidget()
                if p is not None:
                    QApplication.sendEvent(p.viewport(), event)
                return True
        topbar = getattr(self, 'topbar', None)
        sidebar = getattr(self, 'sidebar', None)
        if obj in (topbar, sidebar):
            if obj is topbar and event.type() == event.MouseButtonDblClick and event.button() == Qt.LeftButton:
                self._toggle_maximize()
                return True
            if event.type() == event.MouseButtonPress and event.button() == Qt.LeftButton:
                child = obj.childAt(event.pos())
                if not isinstance(child, (QPushButton, ToggleSwitch)):
                    wh = self.windowHandle()
                    if wh and hasattr(wh, 'startSystemMove') and wh.startSystemMove():
                        return True
                    self._drag_pos = event.globalPos() - self.frameGeometry().topLeft()
                    return True
            if event.type() == event.MouseMove and self._drag_pos is not None:
                if not self.isMaximized():
                    self.move(event.globalPos() - self._drag_pos)
                return True
            if event.type() == event.MouseButtonRelease:
                self._drag_pos = None
        return super().eventFilter(obj, event)

    def _detect_edges(self, pos):
        if self.isMaximized():
            return Qt.Edges()
        m = self.RESIZE_MARGIN
        edges = Qt.Edges()
        if pos.x() <= m:
            edges |= Qt.LeftEdge
        elif pos.x() >= self.width() - m:
            edges |= Qt.RightEdge
        if pos.y() <= m:
            edges |= Qt.TopEdge
        elif pos.y() >= self.height() - m:
            edges |= Qt.BottomEdge
        return edges

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            edges = self._detect_edges(event.pos())
            if edges:
                wh = self.windowHandle()
                if wh and hasattr(wh, 'startSystemResize') and wh.startSystemResize(edges):
                    return
                self._resize_edges = edges
                self._resize_origin = event.globalPos()
                self._resize_geom = self.geometry()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._resize_edges:
            delta = event.globalPos() - self._resize_origin
            g = QRectF(self._resize_geom).toRect()
            min_w, min_h = self.minimumWidth(), self.minimumHeight()
            if self._resize_edges & Qt.RightEdge:
                g.setWidth(max(min_w, g.width() + delta.x()))
            if self._resize_edges & Qt.BottomEdge:
                g.setHeight(max(min_h, g.height() + delta.y()))
            if self._resize_edges & Qt.LeftEdge:
                g.setLeft(min(g.right() - min_w, g.left() + delta.x()))
            if self._resize_edges & Qt.TopEdge:
                g.setTop(min(g.bottom() - min_h, g.top() + delta.y()))
            self.setGeometry(g)
            return
        edges = self._detect_edges(event.pos())
        if edges in (Qt.LeftEdge | Qt.TopEdge, Qt.RightEdge | Qt.BottomEdge):
            self.setCursor(Qt.SizeFDiagCursor)
        elif edges in (Qt.RightEdge | Qt.TopEdge, Qt.LeftEdge | Qt.BottomEdge):
            self.setCursor(Qt.SizeBDiagCursor)
        elif edges & (Qt.LeftEdge | Qt.RightEdge):
            self.setCursor(Qt.SizeHorCursor)
        elif edges & (Qt.TopEdge | Qt.BottomEdge):
            self.setCursor(Qt.SizeVerCursor)
        else:
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._resize_edges = None
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if getattr(self, 'current_tab', 0) == 1 and getattr(self, 'sam_kb_toggle', None) and self.sam_kb_toggle.isChecked():
            fw = QApplication.focusWidget()
            if not isinstance(fw, (QLineEdit, QComboBox)):
                key_map = {
                    Qt.Key_Up: 'KEY_UP',
                    Qt.Key_Down: 'KEY_DOWN',
                    Qt.Key_Left: 'KEY_LEFT',
                    Qt.Key_Right: 'KEY_RIGHT',
                    Qt.Key_Return: 'KEY_ENTER',
                    Qt.Key_Enter: 'KEY_ENTER',
                    Qt.Key_Backspace: 'KEY_RETURN',
                    Qt.Key_Escape: 'KEY_EXIT',
                    Qt.Key_0: 'KEY_0',
                    Qt.Key_1: 'KEY_1',
                    Qt.Key_2: 'KEY_2',
                    Qt.Key_3: 'KEY_3',
                    Qt.Key_4: 'KEY_4',
                    Qt.Key_5: 'KEY_5',
                    Qt.Key_6: 'KEY_6',
                    Qt.Key_7: 'KEY_7',
                    Qt.Key_8: 'KEY_8',
                    Qt.Key_9: 'KEY_9',
                }
                sam_code = key_map.get(event.key())
                if sam_code:
                    self.sam_key(sam_code)
                    event.accept()
                    return
        super().keyPressEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'toast') and self.toast.isVisible():
            self.toast.move(
                max(16, self.backdrop.width() - self.toast.width() - 24),
                max(72, self.backdrop.height() - self.toast.height() - 36),
            )

    def _init_tray(self):
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable() or self._app_icon.isNull():
            return
        tray = QSystemTrayIcon(self._app_icon, self)
        menu = QMenu()
        menu.setStyleSheet(
            'QMenu{background:#0f171d;color:#e6eff4;border:1px solid #26493d;padding:4px;}'
            'QMenu::item{padding:6px 16px;}'
            'QMenu::item:selected{background:#183a2c;color:#72ffab;}'
        )
        act_show = menu.addAction('Show NEON')
        act_show.triggered.connect(self._restore_from_tray)
        act_stop_eth = menu.addAction('Stop Ethernet Sharing')
        act_stop_eth.triggered.connect(self.stop_ethernet_share)
        act_stop_hs = menu.addAction('Stop Hotspot')
        act_stop_hs.triggered.connect(self.stop_hotspot)
        act_disc_vpn = menu.addAction('Disconnect Conf')
        act_disc_vpn.triggered.connect(self.disconnect_vpn)
        menu.addSeparator()
        act_exit = menu.addAction('Exit NEON')
        act_exit.triggered.connect(self._exit_completely)
        tray.setContextMenu(menu)
        tray.activated.connect(lambda reason: self._restore_from_tray() if reason == QSystemTrayIcon.Trigger else None)
        tray.setToolTip('NEON — Smart TV & Conf Console')
        tray.show()
        self.tray = tray

    def _restore_from_tray(self):
        self.show()
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def _exit_completely(self):
        self._force_exit = True
        self.close()

    # ------------------------------------------------------------------
    # Logging, Async Queue & Status Sync
    # ------------------------------------------------------------------
    def log(self, msg, kind=None):
        for line in str(msg).splitlines():
            self.tv_term.append_line(line, kind=kind)
            self.sam_term.append_line(line, kind=kind)
            self.sam_apps_term.append_line(line, kind=kind)
            self.his_term.append_line(line, kind=kind)
            self.vpn_term.append_line(line, kind=kind)
            self.and_term.append_line(line, kind=kind)

    def _save_log_dialog(self, text):
        path, _ = QFileDialog.getSaveFileName(self, 'Save NEON Log', 'neon-log.txt', 'Text files (*.txt);;All files (*.*)')
        if path:
            try:
                with open(path, 'w', encoding='utf-8') as f:
                    f.write(text)
                self.toast.show_toast('Log saved: ' + os.path.basename(path), 'info')
            except Exception as exc:
                self.toast.show_toast(str(exc), 'error')

    def _run_async(self, channel, fn, done=None, scan_title=None):
        if channel == 'tv' and self.tv_busy:
            return
        if channel == 'sam' and self.sam_busy:
            return
        if channel == 'sam_apps' and self.sam_apps_busy:
            return
        if channel == 'his' and self.his_busy:
            return
        if channel == 'net' and self.net_busy:
            return
        if channel == 'and' and self.and_busy:
            return
        if channel == 'tv':
            self.tv_busy = True
            self.tv_term.scanner.start(scan_title or self.t('scanner_title'), self.t('scanner_tag'))
        elif channel == 'sam':
            self.sam_busy = True
            self.sam_term.scanner.start(scan_title or self.t('scanner_title'), self.t('scanner_tag'))
        elif channel == 'sam_apps':
            self.sam_apps_busy = True
            self.sam_apps_term.scanner.start(scan_title or self.t('scanner_title'), self.t('scanner_tag'))
        elif channel == 'his':
            self.his_busy = True
            self.his_term.scanner.start(scan_title or self.t('scanner_title'), self.t('scanner_tag'))
        elif channel == 'net':
            self.net_busy = True
            self.vpn_term.scanner.start(scan_title or self.t('scanner_title'), self.t('scanner_tag'))
        elif channel == 'and':
            self.and_busy = True
            self.and_term.scanner.start(scan_title or self.t('scanner_title'), self.t('scanner_tag'))

        self._sync_status_badges()

        def worker():
            try:
                res = fn()
                self.events.put((channel, res, None, done))
            except Exception as exc:
                self.events.put((channel, None, str(exc), done))

        threading.Thread(target=worker, daemon=True).start()

    def _pump(self):
        try:
            while True:
                channel, result, error, done = self.events.get_nowait()
                if channel == 'tv':
                    self.tv_busy = False
                    self.tv_term.scanner.stop()
                elif channel == 'sam':
                    self.sam_busy = False
                    self.sam_term.scanner.stop()
                elif channel == 'sam_apps':
                    self.sam_apps_busy = False
                    self.sam_apps_term.scanner.stop()
                elif channel == 'his':
                    self.his_busy = False
                    self.his_term.scanner.stop()
                elif channel == 'net':
                    self.net_busy = False
                    self.vpn_term.scanner.stop()
                elif channel == 'and':
                    self.and_busy = False
                    self.and_term.scanner.stop()

                if error:
                    self.log('[!] ' + error, 'bad')
                    self.toast.show_toast(error, 'error')
                elif isinstance(result, dict):
                    out = result.get('output', '')
                    if out:
                        for line in out.splitlines():
                            self.log(line)
                    if result.get('error') and not result.get('needs_version_confirm'):
                        self.log('[!] ' + result['error'], 'bad')
                        self.toast.show_toast(result['error'], 'error')
                    if result.get('disconnected'):
                        self.tv_connected = False
                        self.btn_disconnect_tv.setEnabled(False)
                    if done:
                        done(result)
                elif result is not None and done:
                    done(result)
                self._sync_status_badges()
        except queue.Empty:
            pass

        try:
            sam = self.api.read_samsung_logs()
            for line in sam.get('logs', []):
                self.sam_term.append_line(line)
                self.sam_apps_term.append_line(line)
        except Exception:
            pass

        try:
            his = self.api.read_hisense_logs()
            for line in his.get('logs', []):
                self.his_term.append_line(line)
        except Exception:
            pass

        try:
            seen = getattr(self, '_adb_log_seen', 0)
            adb_lines = self.api.read_adb_logs() or []
            for line in adb_lines[seen:]:
                self.and_term.append_line(line)
            self._adb_log_seen = len(adb_lines)
        except Exception:
            pass

        try:
            self._adb_render_progress(self.api.adb_progress() or {})
        except Exception:
            pass

        try:
            vpn = self.api.read_vpn_logs()
            for line in vpn.get('logs', []):
                self.log('[CONF] ' + line)
            new_state = vpn.get('state', 'DISCONNECTED')
            new_share = (bool(vpn.get('hotspot_active')), bool(vpn.get('ethernet_active')))
            prev_share = getattr(self, '_last_share_sig', (False, False))
            if new_state != self.vpn_state or new_share != prev_share:
                if new_state != self.vpn_state:
                    if new_state == 'CONNECTED':
                        self.toast.show_toast('Conf active (Initialization Sequence Completed).', 'info')
                        self.refresh_adapters()
                    elif new_state == 'ERROR':
                        self.toast.show_toast('Conf engine stopped with error. Check live log.', 'error')
                self.vpn_state = new_state
                self._last_share_sig = new_share
                self._sync_status_badges()
        except Exception:
            pass

        try:
            srv = getattr(self.api, '_samsung_time_server', None)
            if srv is not None:
                is_run = bool(getattr(srv, '_running', False))
                was_run = bool(getattr(self, '_sam_time_was_running', False))
                if is_run:
                    tick = getattr(self, '_sam_time_tick', 0) + 1
                    self._sam_time_tick = tick
                    if (not was_run) or (tick % 12 == 0):
                        self._refresh_sam_time_status(srv.get_status())
                elif was_run:
                    self._refresh_sam_time_status(srv.get_status())
                    self.toast.show_toast(
                        'ТВ синхронизировал время — одноразовый сервер ПК остановлен. Верните DNS на ТВ (Авто / 1.1.1.1) перед выключением ПК!'
                        if self.lang == 'ru'
                        else 'TV time synced — one-time PC server auto-stopped. Restore TV DNS (Auto / 1.1.1.1) before turning PC off!',
                        'info',
                    )
                self._sam_time_was_running = is_run
        except Exception:
            pass

    @staticmethod
    def _set_inline_badge(badge_lbl, obj_name, text):
        if badge_lbl is None:
            return
        changed = badge_lbl.objectName() != obj_name
        if badge_lbl.text() != text:
            badge_lbl.setText(text)
        if changed:
            badge_lbl.setObjectName(obj_name)
            badge_lbl.style().unpolish(badge_lbl)
            badge_lbl.style().polish(badge_lbl)

    def _sync_status_badges(self):
        hs = getattr(self.api, 'hotspot_active', False)
        eth = getattr(self.api, 'ethernet_active', False)
        if self.tv_busy or self.sam_busy or self.his_busy or self.net_busy:
            self.status_pill.set_state('CONNECTING', self.t('status_conn_ing'))
        elif eth:
            self.status_pill.set_state('ETHERNET', self.t('status_eth'))
        elif self.vpn_state == 'CONNECTED' and hs:
            self.status_pill.set_state('HOTSPOT', self.t('status_hot'))
        elif self.vpn_state == 'CONNECTED':
            self.status_pill.set_state('VPN', self.t('status_vpn'))
        elif self.vpn_state == 'CONNECTING':
            self.status_pill.set_state('CONNECTING', self.t('status_vpn_ing'))
        elif self.vpn_state == 'ERROR':
            self.status_pill.set_state('ERROR', self.t('status_err'))
        elif self.tv_connected or self.sam_connected or self.his_connected:
            self.status_pill.set_state('CONNECTED', self.t('status_conn'))
        else:
            self.status_pill.set_state('DISCONNECTED', self.t('status_disc'))

        # Sidebar dots
        self.side_tv_dot.setStyleSheet(
            f'color:{"#3ee68f" if self.tv_connected else "#5a6e7a"};font-size:9px;background:transparent;'
        )
        self.side_sam_dot.setStyleSheet(
            f'color:{"#36e2ff" if self.sam_connected else "#5a6e7a"};font-size:9px;background:transparent;'
        )
        self.side_his_dot.setStyleSheet(
            f'color:{"#ffba5a" if self.his_connected else "#5a6e7a"};font-size:9px;background:transparent;'
        )
        vpn_dot_c = {
            'CONNECTED': '#5bff9d',
            'CONNECTING': '#ffd166',
            'ERROR': '#ff6b7d',
            'DISCONNECTED': '#5a6e7a',
        }.get(self.vpn_state, '#5a6e7a')
        self.side_vpn_dot.setStyleSheet(f'color:{vpn_dot_c};font-size:9px;background:transparent;')
        self.side_hs_dot.setStyleSheet(
            f'color:{"#a3ff70" if hs else "#5a6e7a"};font-size:9px;background:transparent;'
        )
        self.side_eth_dot.setStyleSheet(
            f'color:{"#45f0ff" if eth else "#5a6e7a"};font-size:9px;background:transparent;'
        )

        # VPN card label & KPI
        vpn_colors = {
            'CONNECTED': '#5ef2a0',
            'CONNECTING': '#ffd166',
            'ERROR': '#ff8292',
            'DISCONNECTED': '#8fa4b2',
        }
        v_col = vpn_colors.get(self.vpn_state, '#8fa4b2')
        extra = ' + ETHERNET' if eth else (' + HOTSPOT' if hs else '')
        v_txt = f'{self.vpn_state}{extra}'
        prof = str(getattr(self.api, 'vpn_profile', '') or '')
        is_happ_prof = prof.startswith('Happ:')
        self.vpn_stat_val.setText(v_txt)
        self.vpn_stat_val.setStyleSheet(f'color:{v_col};font-family:"Consolas",monospace;font-size:11px;font-weight:bold;')
        if hasattr(self, 'happ_stat_val'):
            h_txt = f'{v_txt} · {prof}' if is_happ_prof and self.vpn_state != 'DISCONNECTED' else v_txt
            self.happ_stat_val.setText(h_txt)
            self.happ_stat_val.setStyleSheet(f'color:{v_col};font-family:"Consolas",monospace;font-size:11px;font-weight:bold;')

        badge_obj_map = {
            'CONNECTED': ('InlineBadgeOk', 'ACTIVE'),
            'CONNECTING': ('InlineBadgeWarn', 'WAIT'),
            'ERROR': ('InlineBadgeErr', 'ERROR'),
            'DISCONNECTED': ('InlineBadgeIdle', 'IDLE'),
        }
        b_obj, b_txt = badge_obj_map.get(self.vpn_state, ('InlineBadgeIdle', 'IDLE'))
        if is_happ_prof or self.vpn_state == 'DISCONNECTED':
            self._set_inline_badge(getattr(self, 'happ_inline_badge', None), b_obj, b_txt)
        else:
            self._set_inline_badge(getattr(self, 'happ_inline_badge', None), 'InlineBadgeIdle', 'IDLE')
        if (not is_happ_prof) or self.vpn_state == 'DISCONNECTED':
            self._set_inline_badge(getattr(self, 'vpn_inline_badge', None), b_obj, b_txt)
        else:
            self._set_inline_badge(getattr(self, 'vpn_inline_badge', None), 'InlineBadgeIdle', 'IDLE')

        if eth:
            eth_if = str(getattr(self.api, 'ethernet_iface', '') or '').strip()
            self._set_inline_badge(getattr(self, 'eth_inline_badge', None), 'InlineBadgeOk', 'ACTIVE')
            if hasattr(self, 'eth_inline_lbl'):
                self.eth_inline_lbl.setText(eth_if or ('Ethernet активен' if self.lang == 'ru' else 'Ethernet active'))
                self.eth_inline_lbl.setStyleSheet('color:#45f0ff;font-family:"Consolas",monospace;font-size:11px;font-weight:bold;')
        else:
            self._set_inline_badge(getattr(self, 'eth_inline_badge', None), 'InlineBadgeIdle', 'IDLE')
            if hasattr(self, 'eth_inline_lbl'):
                self.eth_inline_lbl.setText('Неактивно' if self.lang == 'ru' else 'Offline')
                self.eth_inline_lbl.setStyleSheet('color:#8fa4b2;font-family:"Consolas",monospace;font-size:11px;font-weight:bold;')

        if hs:
            ssid = self.hs_ssid.text().strip() or 'NEON-NET'
            self._set_inline_badge(getattr(self, 'hs_inline_badge', None), 'InlineBadgeOk', 'ACTIVE')
            if hasattr(self, 'hs_inline_lbl'):
                self.hs_inline_lbl.setText(f'Wi-Fi · {ssid}')
                self.hs_inline_lbl.setStyleSheet('color:#a3ff70;font-family:"Consolas",monospace;font-size:11px;font-weight:bold;')
        else:
            self._set_inline_badge(getattr(self, 'hs_inline_badge', None), 'InlineBadgeIdle', 'IDLE')
            if hasattr(self, 'hs_inline_lbl'):
                self.hs_inline_lbl.setText('Неактивно' if self.lang == 'ru' else 'Offline')
                self.hs_inline_lbl.setStyleSheet('color:#8fa4b2;font-family:"Consolas",monospace;font-size:11px;font-weight:bold;')

        if self.vpn_state == 'DISCONNECTED' and not hs and not eth:
            self.kpi_vpn.set_data(self.t('kpi_vpn_idle'), '#edf5fa', 'Conf Engine')
        else:
            self.kpi_vpn.set_data(v_txt, v_col, prof or 'Conf Engine')

        if hasattr(self, 'kpi_conf_conn'):
            if self.vpn_state == 'DISCONNECTED':
                self.kpi_conf_conn.set_data(self.t('kpi_vpn_idle'), '#edf5fa', 'Happ / OpenVPN')
            else:
                self.kpi_conf_conn.set_data(self.vpn_state, v_col, prof or 'Conf Engine')

        if hasattr(self, 'kpi_conf_share'):
            if eth and hs:
                self.kpi_conf_share.set_data('Ethernet + Wi-Fi', '#45f0ff', self.hs_ssid.text().strip() or 'ICS Bridge')
            elif eth:
                self.kpi_conf_share.set_data('Ethernet LAN', '#45f0ff', str(getattr(self.api, 'ethernet_iface', '') or 'ICS Bridge'))
            elif hs:
                self.kpi_conf_share.set_data('Wi-Fi Hotspot', '#a3ff70', self.hs_ssid.text().strip() or 'NEON-NET')
            else:
                self.kpi_conf_share.set_data(self.t('kpi_share_idle'), '#edf5fa', 'Ethernet / Wi-Fi')

        if hasattr(self, 'btn_quick_disc'):
            can_disc = self.vpn_state != 'DISCONNECTED'
            self.btn_quick_disc.setEnabled(can_disc)
            q_obj = 'DangerBtn' if can_disc else 'GhostBtn'
            if self.btn_quick_disc.objectName() != q_obj:
                self.btn_quick_disc.setObjectName(q_obj)
                self.btn_quick_disc.style().unpolish(self.btn_quick_disc)
                self.btn_quick_disc.style().polish(self.btn_quick_disc)

        if hasattr(self, 'btn_quick_stop_share'):
            can_stop = bool(eth or hs)
            self.btn_quick_stop_share.setEnabled(can_stop)
            s_obj = 'DangerBtn' if can_stop else 'GhostBtn'
            if self.btn_quick_stop_share.objectName() != s_obj:
                self.btn_quick_stop_share.setObjectName(s_obj)
                self.btn_quick_stop_share.style().unpolish(self.btn_quick_stop_share)
                self.btn_quick_stop_share.style().polish(self.btn_quick_stop_share)

    # ------------------------------------------------------------------
    # TV Actions
    # ------------------------------------------------------------------
    def _lg_remote_connect(self):
        ip = self.tv_ip.text().strip()
        self.lg_remote_status.setText('Подтвердите запрос на телевизоре…')
        def done(result):
            self.lg_remote_status.setText('Пульт: подключён' if result.get('ok') else 'Пульт: отключён')
        self._run_async('tv', lambda: self.api.connect_lg_remote(ip), done, 'Подключение пульта LG')

    def _lg_remote_disconnect(self):
        self._run_async('tv', self.api.disconnect_lg_remote,
                        lambda result: self.lg_remote_status.setText('Пульт: отключён'))

    def _lg_remote_key(self, key):
        def done(result):
            if not result.get('ok'):
                self.lg_remote_status.setText('Пульт: отключён')
        self._run_async('tv', lambda: self.api.lg_remote_send_key(key), done)

    def _update_area_kpi(self, code):
        clean = str(code or '').strip()
        if not clean:
            self.kpi_area.set_data('—', '#8fa4b2', self.t('err_area_code'))
            return
        matched = next((r for r in REGIONS if r[2] == clean), None)
        if matched is not None:
            _en, _ru, pcode, verified = matched
            tag = 'US · Verified' if verified else 'Unverified / Best-effort'
            if self.lang == 'ru':
                tag = 'США · Проверен' if verified else 'Не проверен / Best-effort'
            self.kpi_area.set_data(pcode, '#5ef2a0', tag)
            return
        if clean.isdigit() and 1 <= int(clean) <= 0xFFFFFFFF:
            val = int(clean)
            ci = val & 0x7F
            lc = (val >> 7) & 0x1F
            hw = (val >> 12) & 0xF
            self.kpi_area.set_data(clean, '#ffd166', f"{self.t('custom_tag')} · ci={ci} lc={lc} hw={hw}")
        else:
            self.kpi_area.set_data(clean, '#ff8292', self.t('err_area_code'))

    def _on_region_changed(self):
        idx = self.region_combo.currentIndex()
        if 0 <= idx < len(REGIONS):
            _en, _ru, code, _verified = REGIONS[idx]
            self.region_code_input.blockSignals(True)
            self.region_code_input.setText(code)
            self.region_code_input.blockSignals(False)
            self._update_area_kpi(code)
        else:
            self._update_area_kpi(self.region_code_input.text().strip())
            if self.region_code_input.isVisible():
                self.region_code_input.setFocus()
                self.region_code_input.selectAll()

    def _on_region_code_edited(self, text):
        clean = str(text or '').strip()
        matched = next((i for i, (_e, _r, code, _v) in enumerate(REGIONS) if code == clean), None)
        self.region_combo.blockSignals(True)
        self.region_combo.setCurrentIndex(matched if matched is not None else len(REGIONS))
        self.region_combo.blockSignals(False)
        self._update_area_kpi(clean)

    def connect_tv(self):
        ip = self.tv_ip.text().strip()
        pw = self.tv_pass.text()
        os26 = self.chk_os26.isChecked()
        if not ip or not pw:
            self.toast.show_toast('Enter TV IP address and Developer Mode passphrase.', 'warn')
            return
        self.log(f'$ GET http://{ip}:9991/webos_rsa  (SSH 9922)')

        def done(r):
            if r.get('ok'):
                self.tv_connected = True
                self.btn_disconnect_tv.setEnabled(True)
                clean_ip = r.get('ip', ip)
                self.tv_ip.setText(clean_ip)
                backup = self.settings.get('last_tv_area_backup')
                sub = (self.t('backup_prefix') + backup) if backup else r.get('remote_script', 'SSH 9922')
                self.kpi_tv.set_data(clean_ip, '#5ef2a0', sub)
                self.toast.show_toast(f'Connected to LG webOS ({clean_ip})', 'info')
            else:
                self.tv_connected = False
                self.btn_disconnect_tv.setEnabled(False)
                self.kpi_tv.set_data('Connection failed', '#ff8292', 'Check IP / Key Server')

        self._run_async('tv', lambda: self.api.connect(ip, pw, os26), done)

    def disconnect_tv(self):
        self._run_async(
            'tv',
            self.api.disconnect_tv,
            lambda _r: (
                setattr(self, 'tv_connected', False),
                self.btn_disconnect_tv.setEnabled(False),
                self.kpi_tv.set_data(self.t('kpi_tv_idle'), '#edf5fa', 'SSH 9922'),
            ),
        )

    def tv_action(self, cmd):
        if not self.tv_connected:
            self.toast.show_toast('Connect to the TV first.', 'warn')
            return
        self.log('$ sh change_region.sh ' + cmd)

        def done(r):
            if r.get('current_area'):
                area = r['current_area']
                self.settings['last_tv_area_backup'] = area
                self.kpi_tv.sub.setText(self.t('backup_prefix') + area)
                self.toast.show_toast(f'Current NVRAM area option: {area}', 'info')
            elif r.get('disconnected'):
                self.kpi_tv.set_data(self.t('kpi_tv_idle'), '#edf5fa', 'Session closed')
            elif r.get('ok'):
                self.toast.show_toast('TV command completed.', 'info')

        self._run_async('tv', lambda: self.api.action(cmd), done)

    def write_region(self):
        if not self.tv_connected:
            self.toast.show_toast('Connect to the TV first.', 'warn')
            return
        raw_code = self.region_code_input.text().strip()
        if not raw_code.isdigit() or not (1 <= int(raw_code) <= 0xFFFFFFFF):
            self.toast.show_toast(self.t('err_area_code'), 'warn')
            self.region_code_input.setFocus()
            return
        code = str(int(raw_code))
        if code != raw_code:
            self.region_code_input.setText(code)

        matched = next((r for r in REGIONS if r[2] == code), None)
        if matched is not None:
            label = matched[1] if self.lang == 'ru' else matched[0]
        else:
            label = self.t('region_custom_item')
        backup = self.settings.get('last_tv_area_backup') or 'unknown (run Read Current first)'
        body = (
            f'Target area option: {code} ({label})\n'
            f'Last read NVRAM value: {backup}\n\n'
            'Writing to NVRAM can affect TV apps and regional features. Continue?'
        )
        if self.lang == 'ru':
            body = (
                f'Целевой код региона: {code} ({label})\n'
                f'Последний прочитанный код NVRAM: {backup}\n\n'
                'Запись в память NVRAM влияет на приложения и региональные функции ТВ. Продолжить?'
            )
        dlg = ConfirmDialog(
            self,
            'Write NVRAM Region' if self.lang == 'en' else 'Запись региона в NVRAM',
            body,
            self.t('confirm_ok'),
            self.t('confirm_cancel'),
            danger=True,
        )
        if dlg.exec_() == ConfirmDialog.Accepted:
            self.settings['region_code'] = code
            self.tv_action(code)

    def reboot_tv(self):
        if not self.tv_connected:
            self.toast.show_toast('Connect to the TV first.', 'warn')
            return
        body = (
            'Reboot the television now? The SSH session will disconnect.'
            if self.lang == 'en'
            else 'Перезагрузить телевизор сейчас? SSH-сессия будет закрыта.'
        )
        dlg = ConfirmDialog(
            self,
            'Reboot TV' if self.lang == 'en' else 'Перезагрузка ТВ',
            body,
            self.t('confirm_ok'),
            self.t('confirm_cancel'),
            danger=True,
        )
        if dlg.exec_() == ConfirmDialog.Accepted:
            self.tv_action('reboot')

    def open_system_tune(self):
        dlg = SystemTuneDialog(self, lang=self.lang)
        dlg.exec_()

    def install_local_lg_ipk(self):
        if not self.tv_connected:
            self.toast.show_toast('Сначала подключите LG по SSH', 'warn')
            return
        path, _ = QFileDialog.getOpenFileName(self, 'Выберите приложение для LG', '', 'webOS IPK (*.ipk)')
        if not path:
            return
        body = ('Установить файл: ' + os.path.basename(path) + '?\n'
                'Используйте только доверенные приложения. Существующее приложение с тем же ID может быть обновлено. IPK не переподписывается.')
        if ConfirmDialog(self, 'Установка IPK на LG', body, 'Установить', 'Отмена').exec_() != ConfirmDialog.Accepted:
            return
        self._run_async('tv', lambda: self.api.install_local_lg_ipk(path),
                        lambda r: self.toast.show_toast('LG подтвердил установку', 'info') if r.get('ok') else None)

    def install_belet(self):
        if not self.tv_connected:
            self.toast.show_toast(
                'Сначала подключитесь к телевизору.' if self.lang == 'ru' else 'Connect to the TV first.',
                'warn',
            )
            return
        self.log('$ luna-send-pub dev/install tm.belet.webos.ipk')

        def done(r):
            if r.get('ok'):
                self.toast.show_toast(
                    'Belet установлен на ТВ! Нажмите «Запустить» или откройте с пульта.'
                    if self.lang == 'ru'
                    else 'Belet installed on TV! Click Launch or open from Home.',
                    'info',
                )

        self._run_async('tv', self.api.install_belet_app, done)

    def install_lg_belet_client(self):
        if not self.tv_connected:
            self.toast.show_toast(
                'Сначала подключитесь к телевизору.' if self.lang == 'ru' else 'Connect to the TV first.',
                'warn',
            )
            return
        self.log('$ luna-send-pub dev/install tm.belet.neonclient.ipk')
        self._run_async('tv', self.api.install_belet_lg_client, lambda r: self.toast.show_toast(
            'Новый клиент Belet установлен на LG; откройте его с пульта.'
            if self.lang == 'ru'
            else 'New Belet client installed on the LG TV; open it from Home.',
            'info',
        ) if r.get('ok') else None)

    def launch_lg_belet_client(self):
        if not self.tv_connected:
            self.toast.show_toast(
                'Сначала подключитесь к телевизору.' if self.lang == 'ru' else 'Connect to the TV first.',
                'warn',
            )
            return
        self.log('$ luna-send-pub launch tm.belet.neonclient')
        self._run_async('tv', self.api.launch_belet_lg_client, lambda r: self.toast.show_toast(
            'Новый клиент Belet запущен на LG.' if self.lang == 'ru' else 'New Belet client launched on the LG TV.',
            'info',
        ) if r.get('ok') else None)

    def sync_lg_time(self):
        if not self.tv_connected:
            self.toast.show_toast(
                'Сначала подключитесь к телевизору.' if self.lang == 'ru' else 'Connect to the TV first.',
                'warn',
            )
            return
        self.log('$ date -u -s "@$(date +%s)" (время ТВ = время ПК)')
        self._run_async('tv', self.api.sync_lg_time, self._on_lg_time_synced)

    def _on_lg_time_synced(self, result):
        result = result or {}
        for line in str(result.get('output') or '').splitlines():
            if line.strip():
                self.log(line)
        if result.get('ok'):
            message = (
                'Время ТВ выставлено по ПК. Сторож: %s.' % (
                    'работает' if result.get('watchdog') else 'не подтверждён',
                )
                if self.lang == 'ru'
                else 'TV clock set from the PC. Watchdog: %s.' % (
                    'running' if result.get('watchdog') else 'not confirmed',
                )
            )
            self.toast.show_toast(message, 'info')
        else:
            self.toast.show_toast(
                str(result.get('error') or 'Не удалось выставить время ТВ.'),
                'warn',
            )

    def install_lg_clock_service(self):
        if not self.tv_connected:
            self.toast.show_toast(
                'Сначала подключитесь к телевизору.' if self.lang == 'ru' else 'Connect to the TV first.',
                'warn',
            )
            return
        self.log('$ appInstallService/dev/install com.neon.clockfix (launchOnBoot)')
        self._run_async('tv', self.api.install_lg_clock_service,
                        lambda r: self._on_lg_clock_service_changed(r, self.t('lg_clock_on_done')))

    def remove_lg_clock_service(self):
        if not self.tv_connected:
            self.toast.show_toast(
                'Сначала подключитесь к телевизору.' if self.lang == 'ru' else 'Connect to the TV first.',
                'warn',
            )
            return
        self.log('$ appInstallService/dev/remove com.neon.clockfix')
        self._run_async('tv', self.api.remove_lg_clock_service,
                        lambda r: self._on_lg_clock_service_changed(r, self.t('lg_clock_off_done')))

    def _on_lg_clock_service_changed(self, result, done_message):
        result = result or {}
        for line in str(result.get('output') or '').splitlines():
            if line.strip():
                self.log(line)
        if result.get('ok'):
            self.toast.show_toast(done_message, 'info')
        else:
            self.toast.show_toast(
                str(result.get('error') or self.t('lg_clock_failed')),
                'warn',
            )

    def install_lg_devmode_renewal(self):
        if not self.tv_connected:
            self.toast.show_toast(
                'Сначала подключитесь к телевизору.' if self.lang == 'ru' else 'Connect to the TV first.',
                'warn',
            )
            return
        self.log('$ appInstallService/dev/install com.neon.devmode.renewal (start weekly service)')
        self._run_async('tv', self.api.install_lg_devmode_renewal,
                        lambda result: self._on_lg_devmode_renewal_result(result, 'install'))

    def check_lg_devmode_renewal(self):
        if not self.tv_connected:
            self.toast.show_toast(
                'Сначала подключитесь к телевизору.' if self.lang == 'ru' else 'Connect to the TV first.',
                'warn',
            )
            return
        self.log('$ check com.neon.devmode.renewal state and log')
        self._run_async('tv', self.api.lg_devmode_renewal_state,
                        lambda result: self._on_lg_devmode_renewal_result(result, 'status'))

    def remove_lg_devmode_renewal(self):
        if not self.tv_connected:
            self.toast.show_toast(
                'Сначала подключитесь к телевизору.' if self.lang == 'ru' else 'Connect to the TV first.',
                'warn',
            )
            return
        self.log('$ appInstallService/dev/remove com.neon.devmode.renewal')
        self._run_async('tv', self.api.remove_lg_devmode_renewal,
                        lambda result: self._on_lg_devmode_renewal_result(result, 'remove'))

    def _on_lg_devmode_renewal_result(self, result, action):
        result = result or {}
        for line in str(result.get('output') or '').splitlines():
            if line.strip():
                self.log(line)
        if not result.get('ok'):
            self.toast.show_toast(str(result.get('error') or 'DevMode renewal failed.'), 'warn')
            return
        state = result.get('state') or {}
        if action == 'status':
            if result.get('installed'):
                message = 'Продление DevMode: %s' % (state.get('status') or 'сервис установлен')
            else:
                message = 'Сервис продления DevMode не установлен.'
        elif action == 'remove':
            message = 'Сервис продления DevMode удалён.'
        else:
            message = 'Сервис установлен; статус: %s' % (state.get('status') or 'проверьте журнал')
        self.toast.show_toast(message, 'info')

    def remove_lg_belet_client(self):
        if not self.tv_connected:
            self.toast.show_toast(
                'Сначала подключитесь к телевизору.' if self.lang == 'ru' else 'Connect to the TV first.',
                'warn',
            )
            return
        body = (
            'Удалить новый клиент Belet (tm.belet.neonclient) с телевизора?'
            if self.lang == 'ru'
            else 'Uninstall the new Belet client (tm.belet.neonclient) from the TV?'
        )
        dlg = ConfirmDialog(
            self,
            'Удаление Belet' if self.lang == 'ru' else 'Remove Belet App',
            body,
            self.t('confirm_ok'),
            self.t('confirm_cancel'),
            danger=True,
        )
        if dlg.exec_() != ConfirmDialog.Accepted:
            return
        self.log('$ luna-send-pub dev/remove tm.belet.neonclient')
        self._run_async('tv', self.api.remove_belet_lg_client, lambda r: self.toast.show_toast(
            'Новый клиент Belet удалён с ТВ.' if self.lang == 'ru' else 'New Belet client removed from the TV.',
            'info',
        ) if r.get('ok') else None)

    def launch_belet(self):
        if not self.tv_connected:
            self.toast.show_toast(
                'Сначала подключитесь к телевизору.' if self.lang == 'ru' else 'Connect to the TV first.',
                'warn',
            )
            return
        self.log('$ luna-send-pub launch tm.belet.webos')

        def done(r):
            if r.get('ok'):
                self.toast.show_toast(
                    'Запрос на запуск Belet отправлен на ТВ.'
                    if self.lang == 'ru'
                    else 'Belet launch command sent to TV.',
                    'info',
                )

        self._run_async('tv', self.api.launch_belet_app, done)

    def remove_belet(self):
        if not self.tv_connected:
            self.toast.show_toast(
                'Сначала подключитесь к телевизору.' if self.lang == 'ru' else 'Connect to the TV first.',
                'warn',
            )
            return
        body = (
            'Удалить приложение Belet (tm.belet.webos) с телевизора?'
            if self.lang == 'ru'
            else 'Uninstall Belet (tm.belet.webos) from the TV?'
        )
        dlg = ConfirmDialog(
            self,
            'Удаление Belet' if self.lang == 'ru' else 'Remove Belet App',
            body,
            self.t('confirm_ok'),
            self.t('confirm_cancel'),
            danger=True,
        )
        if dlg.exec_() != ConfirmDialog.Accepted:
            return
        self.log('$ luna-send-pub dev/remove tm.belet.webos')

        def done(r):
            if r.get('ok'):
                self.toast.show_toast(
                    'Приложение Belet удалено с ТВ.' if self.lang == 'ru' else 'Belet removed from TV.',
                    'info',
                )

        self._run_async('tv', self.api.remove_belet_app, done)

    def install_alem(self):
        if not self.tv_connected:
            self.toast.show_toast(
                'Сначала подключитесь к телевизору.' if self.lang == 'ru' else 'Connect to the TV first.',
                'warn',
            )
            return
        portal = self.alem_portal_combo.currentData() or ALEMTV_DEFAULT_PORTAL
        self.log(f'$ luna-send-pub dev/install tm.alemtv.webos.ipk ({portal})')

        def done(r):
            if r.get('ok'):
                self.toast.show_toast(
                    'Alem TV установлен на ТВ! Нажмите «Запустить» или откройте с пульта.'
                    if self.lang == 'ru'
                    else 'Alem TV installed on TV! Click Launch or open from Home.',
                    'info',
                )

        self._run_async('tv', lambda: self.api.install_alemtv_app(target_url=portal), done)

    def launch_alem(self):
        if not self.tv_connected:
            self.toast.show_toast(
                'Сначала подключитесь к телевизору.' if self.lang == 'ru' else 'Connect to the TV first.',
                'warn',
            )
            return
        self.log('$ luna-send-pub launch tm.alemtv.webos')

        def done(r):
            if r.get('ok'):
                self.toast.show_toast(
                    'Запрос на запуск Alem TV отправлен на ТВ.'
                    if self.lang == 'ru'
                    else 'Alem TV launch command sent to TV.',
                    'info',
                )

        self._run_async('tv', self.api.launch_alemtv_app, done)

    def remove_alem(self):
        if not self.tv_connected:
            self.toast.show_toast(
                'Сначала подключитесь к телевизору.' if self.lang == 'ru' else 'Connect to the TV first.',
                'warn',
            )
            return
        body = (
            'Удалить приложение Alem TV (tm.alemtv.webos) с телевизора?'
            if self.lang == 'ru'
            else 'Uninstall Alem TV (tm.alemtv.webos) from the TV?'
        )
        dlg = ConfirmDialog(
            self,
            'Удаление Alem TV' if self.lang == 'ru' else 'Remove Alem TV App',
            body,
            self.t('confirm_ok'),
            self.t('confirm_cancel'),
            danger=True,
        )
        if dlg.exec_() != ConfirmDialog.Accepted:
            return
        self.log('$ luna-send-pub dev/remove tm.alemtv.webos')

        def done(r):
            if r.get('ok'):
                self.toast.show_toast(
                    'Приложение Alem TV удалено с ТВ.' if self.lang == 'ru' else 'Alem TV removed from TV.',
                    'info',
                )

        self._run_async('tv', self.api.remove_alemtv_app, done)

    # ------------------------------------------------------------------
    # Samsung Smart TV Actions
    # ------------------------------------------------------------------
    def _on_sam_localset_changed(self):
        idx = self.sam_localset_combo.currentIndex()
        if 0 <= idx < len(SAMSUNG_LOCAL_SETS):
            code, en_desc, ru_desc = SAMSUNG_LOCAL_SETS[idx]
            desc = ru_desc if self.lang == 'ru' else en_desc
            if self.lang == 'ru':
                self.sam_localset_hint.setText(
                    f'{code}: {desc}. Выберите в Service Menu: Option → MRT Option → Local Set (или Option → Local Set).'
                )
            else:
                self.sam_localset_hint.setText(
                    f'{code}: {desc}. Select inside Service Menu: Option → MRT Option → Local Set.'
                )

    def _on_sam_found_selected(self):
        ip = self.sam_found_combo.currentData()
        if ip:
            self.sam_ip.setText(str(ip))
            self._update_sam_host_ip_label()

    def discover_samsung(self):
        self.log('$ SSDP M-SEARCH Samsung TVs on LAN...')

        def done(r):
            devs = r.get('devices') or []
            self._sam_found_devices = devs
            self.sam_found_combo.blockSignals(True)
            self.sam_found_combo.clear()
            for d in devs:
                label = f"{d.get('name', 'Samsung')} ({d.get('model', '')}) · {d.get('ip')} [{d.get('port')}]"
                self.sam_found_combo.addItem(label, d.get('ip'))
            self.sam_found_combo.blockSignals(False)
            self.sam_found_box.setVisible(bool(devs))
            if devs:
                self.sam_ip.setText(devs[0].get('ip', ''))
                self._update_sam_host_ip_label()
                self.log(f'[+] Found {len(devs)} Samsung TV(s): ' + ', '.join(d.get('ip', '') for d in devs), 'ok')
                self.toast.show_toast(
                    f'Найдено ТВ: {len(devs)}' if self.lang == 'ru' else f'Found {len(devs)} Samsung TV(s)',
                    'info',
                )
            else:
                self.log('[!] No Samsung TV responded to SSDP; enter IP manually and ensure TV is ON.', 'warn')
                self.toast.show_toast(
                    'ТВ не найден по SSDP — введите IP вручную и включите ТВ.'
                    if self.lang == 'ru'
                    else 'No Samsung TV found via SSDP; enter IP manually with TV powered ON.',
                    'warn',
                )

        self._run_async('sam', self.api.discover_samsung, done)

    def connect_samsung(self):
        ip = self.sam_ip.text().strip()
        port_mode = self.sam_port_combo.currentData() or 'auto'
        if not ip:
            self.toast.show_toast(
                'Введите IP-адрес Samsung ТВ.' if self.lang == 'ru' else 'Enter Samsung TV IP address.',
                'warn',
            )
            return
        self.log(f'$ Samsung connect {ip} (mode={port_mode}) — accept prompt on TV if shown...')

        def done(r):
            if r.get('ok'):
                self.sam_connected = True
                self.btn_sam_disc.setEnabled(True)
                clean_ip = r.get('ip', ip)
                self.sam_ip.setText(clean_ip)
                self._update_sam_host_ip_label()
                info = r.get('info') or {}
                tv_name = info.get('name') or 'Samsung TV'
                tv_model = info.get('model') or ''
                tv_os = info.get('os') or 'Tizen'
                self.kpi_sam.set_data(clean_ip, '#36e2ff', f'{tv_name} · {tv_model} ({tv_os})')
                tok_note = 'Token saved' if r.get('token_saved') else 'Session open'
                if self.lang == 'ru':
                    tok_note = 'Токен сохранён' if r.get('token_saved') else 'Сессия открыта'
                self.kpi_sam_proto.set_data(str(r.get('protocol', '')).upper(), '#5ef2a0', tok_note)
                country = info.get('country') or '—'
                lang_code = info.get('language') or ''
                pwr = info.get('power_state') or 'on'
                self.kpi_sam_country.set_data(
                    f'{country}' + (f' / {lang_code}' if lang_code else ''),
                    '#72ffab',
                    f'PowerState: {pwr}',
                )
                self.toast.show_toast(
                    f'Подключено к Samsung ({clean_ip})' if self.lang == 'ru' else f'Connected to Samsung ({clean_ip})',
                    'info',
                )
            else:
                self.sam_connected = False
                self.btn_sam_disc.setEnabled(False)
                self.kpi_sam.set_data('Connection failed', '#ff8292', 'Verify TV is ON & same LAN')

        self._run_async('sam', lambda: self.api.connect_samsung(ip, port=port_mode), done)

    def disconnect_samsung(self):
        self._run_async(
            'sam',
            self.api.disconnect_samsung,
            lambda _r: (
                setattr(self, 'sam_connected', False),
                self.btn_sam_disc.setEnabled(False),
                self.kpi_sam.set_data(self.t('sam_kpi_idle'), '#edf5fa', 'LAN 8002 / 8001'),
                self.kpi_sam_proto.set_data(self.t('sam_kpi_proto_idle'), '#8fa4b2', 'Disconnected'),
            ),
        )

    def sam_key(self, key_code):
        if not self.sam_connected:
            self.toast.show_toast(
                'Сначала подключитесь к Samsung ТВ.' if self.lang == 'ru' else 'Connect to Samsung TV first.',
                'warn',
            )
            return
        self._run_async('sam', lambda: self.api.samsung_send_key(key_code))

    def sam_action(self, action_id):
        if not self.sam_connected:
            self.toast.show_toast(
                'Сначала подключитесь к Samsung ТВ.' if self.lang == 'ru' else 'Connect to Samsung TV first.',
                'warn',
            )
            return
        if action_id == 'exit_service_menu':
            self.toast.show_toast(
                'Выход (~3 сек, экран моргнёт цветами — не нажимайте повторно)...'
                if self.lang == 'ru'
                else 'Exiting Service Menu (~3s RGB cycle — wait, do not double-click)...',
                'info',
            )
        self.log(f'$ samsung_action {action_id}')

        def done(r):
            if r.get('ok'):
                self.toast.show_toast(
                    f'Команда выполнена: {action_id}' if self.lang == 'ru' else f'Executed: {action_id}',
                    'info',
                )

        self._run_async('sam', lambda: self.api.samsung_action(action_id), done)

    def sam_factory_reset(self):
        if not self.sam_connected:
            self.toast.show_toast(
                'Сначала подключитесь к Samsung ТВ.' if self.lang == 'ru' else 'Connect to Samsung TV first.',
                'warn',
            )
            return
        if self.lang == 'ru':
            body = (
                'Выполнить сервисный сброс (Factory Reset)?\n\n'
                '• Убедитесь, что открыто главное окно Service Menu и курсор стоит на «Option»\n'
                '  (пункт «Factory Reset» находится первым внутри Option).\n'
                '• Если меню «Option» уже открыто на экране ТВ — можно нажать «OK» на пульте справа.\n\n'
                'Внимание: будут сброшены настройки, каналы, приложения и токен сопряжения ТВ!'
            )
            title = 'Factory Reset Samsung ТВ'
        else:
            body = (
                'Execute Service Menu Factory Reset?\n\n'
                '• Ensure the top Service Menu is open with "Option" highlighted\n'
                '  (Factory Reset is item #1 inside Option).\n'
                '• All settings, apps, channels, and pairing tokens will be erased!'
            )
            title = 'Samsung TV Factory Reset'
        dlg = ConfirmDialog(
            self,
            title,
            body,
            self.t('confirm_ok'),
            self.t('confirm_cancel'),
            danger=True,
        )
        if dlg.exec_() == ConfirmDialog.Accepted:
            self.sam_action('factory_reset_from_option')

    def open_samsung_system_tune(self):
        dlg = SystemTuneDialog(self, lang=self.lang, mode='samsung')
        dlg.exec_()

    def _update_sam_host_ip_label(self):
        try:
            res = self.api.get_local_ip_for_tv(self.sam_ip.text().strip())
            pc_ip = res.get('pc_ip', '192.168.1.x')
        except Exception:
            pc_ip = '192.168.1.x'
        self.sam_host_ip_lbl.setText(self.t('sam_belet_host_prefix') + pc_ip)
        if hasattr(self, 'sam_time_dns_hint_lbl'):
            self.sam_time_dns_hint_lbl.setText(self.t('sam_time_dns_prefix') + pc_ip)

    def _on_sam_time_preset_changed(self):
        val = self.sam_time_preset_combo.currentData()
        if val and val != 'custom':
            self.sam_time_target_input.blockSignals(True)
            self.sam_time_target_input.setText(str(val))
            self.sam_time_target_input.blockSignals(False)
        elif val == 'custom':
            self.sam_time_target_input.setFocus()

    def _on_sam_time_target_edited(self, text):
        clean = str(text or '').strip()
        idx = self.sam_time_preset_combo.findData(clean)
        self.sam_time_preset_combo.blockSignals(True)
        self.sam_time_preset_combo.setCurrentIndex(idx if idx >= 0 else self.sam_time_preset_combo.count() - 1)
        self.sam_time_preset_combo.blockSignals(False)

    def _refresh_sam_time_status(self, st=None):
        if not hasattr(self, 'sam_time_status_lbl'):
            return
        try:
            st = st or self.api.get_samsung_time_status(self.sam_ip.text().strip())
        except Exception:
            return
        running = bool(st.get('running'))
        pc_ip = st.get('pc_ip') or '192.168.1.x'
        if hasattr(self, 'sam_time_dns_hint_lbl'):
            self.sam_time_dns_hint_lbl.setText(self.t('sam_time_dns_prefix') + pc_ip)
        self.btn_sam_time_stop.setEnabled(running)
        if running:
            stats = st.get('stats') or {}
            dns_hits = stats.get('dns_overridden', 0)
            http_hits = stats.get('http_timesync', 0)
            chk_hits = stats.get('http_check', 0)
            ntp_hits = stats.get('ntp_hits', 0)
            off = st.get('offset_ms', 0)
            method = st.get('sync_method') or st.get('mode')
            ports_txt = f"DNS:{st.get('dns_port') or 53}"
            if st.get('http_port'):
                ports_txt += f" · HTTP:{st.get('http_port')}"
            if st.get('ntp_port'):
                ports_txt += f" · NTP:{st.get('ntp_port')}"
            auto_tag = ' · AUTO-STOP' if st.get('auto_stop_after_sync') else ''
            self.sam_time_status_lbl.setStyleSheet('color:#5ef2a0;font-weight:bold;')
            self.sam_time_status_lbl.setText(
                f"{self.t('sam_time_status_active')} ({ports_txt} | {method} | {off:+d}ms{auto_tag}) · "
                f"DNS:{dns_hits} · timesync:{http_hits} · check:{chk_hits} · NTP:{ntp_hits}"
            )
        else:
            self.sam_time_status_lbl.setStyleSheet('')
            extra = ''
            if st.get('auto_stopped_reason'):
                extra = f" ({st.get('auto_stopped_reason')})"
            self.sam_time_status_lbl.setText(self.t('sam_time_status_idle') + extra)

    def start_samsung_time_override(self):
        target = self.sam_time_target_input.text().strip()
        mode = self.sam_time_mode_combo.currentData() or 'gateway'
        sources = self.sam_time_sources_input.text().strip()
        chk = self.sam_time_chk_check.isChecked()
        autostop = self.sam_time_chk_autostop.isChecked()
        upstream = self.sam_time_upstream_input.text().strip()
        tv_ip = self.sam_ip.text().strip()
        self.log(f'$ start samsung_time_override mode={mode} target={target} auto_stop={autostop}')

        def done(r):
            self._refresh_sam_time_status(r if r.get('ok') else None)
            if r.get('ok'):
                self.toast.show_toast(
                    'Перехват времени Samsung запущен! Укажите DNS ПК на ТВ.'
                    if self.lang == 'ru'
                    else 'Samsung Time Override active! Set TV DNS to PC IP.',
                    'info',
                )

        self._run_async(
            'sam',
            lambda: self.api.start_samsung_time_override(
                target=target,
                mode=mode,
                source_domains=sources,
                intercept_check=chk,
                upstream_dns=upstream,
                tv_ip=tv_ip,
                auto_stop_after_sync=autostop,
            ),
            done,
        )

    def stop_samsung_time_override(self):
        self.log('$ stop samsung_time_override')

        def done(r):
            self._refresh_sam_time_status(r)
            if r.get('ok'):
                self.toast.show_toast(
                    'Перехват времени Samsung остановлен.' if self.lang == 'ru' else 'Samsung Time Override stopped.',
                    'info',
                )

        self._run_async('sam', self.api.stop_samsung_time_override, done)

    def sync_samsung_time_now(self):
        target = self.sam_time_target_input.text().strip()
        self.log(f'$ sync samsung_time_now target={target}')

        def done(r):
            if r.get('status'):
                self._refresh_sam_time_status(r['status'])
            if r.get('ok'):
                self.toast.show_toast(
                    f"Время синхронизировано ({r.get('offset_ms', 0):+d} ms)"
                    if self.lang == 'ru'
                    else f"Time synced ({r.get('offset_ms', 0):+d} ms)",
                    'info',
                )

        self._run_async('sam', lambda: self.api.sync_samsung_time_now(target=target), done)

    def diagnose_samsung_time_reachability(self):
        self.log('$ diagnose time.samsungcloudsolution.com via 1.1.1.1 / 8.8.8.8')

        def done(r):
            if r.get('ok'):
                best = r.get('best_public_dns')
                if best:
                    self.toast.show_toast(
                        f'Хорошая новость: DNS {best} отвечает без ПК! Введите {best} в DNS ТВ.'
                        if self.lang == 'ru'
                        else f'Direct DNS {best} works without PC! Enter {best} as TV DNS.',
                        'info',
                    )
                else:
                    self.toast.show_toast(
                        'Публичный timesync не отвечает напрямую — нужен 24/7 шлюз (роутер/VPS) или Belet/Alem с обходом.'
                        if self.lang == 'ru'
                        else 'Public timesync failed directly — deploy 24/7 gateway on router/VPS or use Belet/Alem bypass.',
                        'warn',
                    )

        self._run_async('sam', self.api.diagnose_samsung_time_reachability, done)

    def deploy_samsung_time_remote(self):
        host = self.sam_time_remote_host.text().strip()
        user = self.sam_time_remote_user.text().strip() or 'root'
        pw = self.sam_time_remote_pass.text()
        try:
            port = int(self.sam_time_remote_port.text().strip() or '22')
        except ValueError:
            self.toast.show_toast('Invalid SSH port', 'error')
            return
        if not host:
            self.toast.show_toast(
                'Введите IP роутера / Linux / VPS' if self.lang == 'ru' else 'Enter Router / Linux / VPS IP',
                'warn',
            )
            return
        target = self.sam_time_target_input.text().strip()
        sources = self.sam_time_sources_input.text().strip()
        chk = self.sam_time_chk_check.isChecked()
        upstream = self.sam_time_upstream_input.text().strip()
        self.log(f'$ ssh deploy 24/7 samsung_time_gateway -> {user}@{host}:{port}')

        def done(r):
            if r.get('ok'):
                dns_ip = r.get('tv_dns_ip') or host
                self.sam_text_input.setText(dns_ip)
                self.toast.show_toast(
                    f'Установлено 24/7 ({r.get("platform", "")})! Введите на ТВ DNS: {dns_ip} (ПК можно выкл.)'
                    if self.lang == 'ru'
                    else f'24/7 installed ({r.get("platform", "")})! Set TV DNS: {dns_ip} (PC not needed)',
                    'info',
                )

        self._run_async(
            'sam',
            lambda: self.api.deploy_samsung_time_remote(
                host=host,
                username=user,
                password=pw,
                port=port,
                target=target,
                source_domains=sources,
                intercept_check=chk,
                upstream_dns=upstream,
                gateway_ip=host,
            ),
            done,
        )

    def export_samsung_time_gateway(self):
        default_name = 'neon_samsung_time_gateway.py'
        path, _ = QFileDialog.getSaveFileName(
            self,
            'Сохранить 24/7 скрипт шлюза' if self.lang == 'ru' else 'Save 24/7 Gateway Script',
            default_name,
            'Python scripts (*.py);;All files (*.*)',
        )
        if not path:
            return
        target = self.sam_time_target_input.text().strip()
        sources = self.sam_time_sources_input.text().strip()
        chk = self.sam_time_chk_check.isChecked()
        upstream = self.sam_time_upstream_input.text().strip()

        def done(r):
            if r.get('ok'):
                self.toast.show_toast(
                    f'Скрипт сохранён: {os.path.basename(r.get("path", path))}'
                    if self.lang == 'ru'
                    else f'Script saved: {os.path.basename(r.get("path", path))}',
                    'info',
                )

        self._run_async(
            'sam',
            lambda: self.api.export_samsung_time_gateway(
                save_path=path,
                target=target,
                source_domains=sources,
                intercept_check=chk,
                upstream_dns=upstream,
            ),
            done,
        )

    def show_samsung_time_snippets(self):
        gw_ip = self.sam_time_remote_host.text().strip()
        sources = self.sam_time_sources_input.text().strip()
        chk = self.sam_time_chk_check.isChecked()

        def done(r):
            if r.get('ok'):
                self.log('=== OpenWrt /etc/dnsmasq.conf ===\n' + r.get('openwrt_dnsmasq', ''))
                self.log('=== MikroTik RouterOS CLI ===\n' + r.get('mikrotik_cli', ''))
                self.log('=== Keenetic / dnsmasq ===\n' + r.get('keenetic_cli', ''))
                self.log('=== systemd service ===\n' + r.get('linux_systemd', ''))
                self.toast.show_toast(
                    'Правила роутеров выведены в консоль справа.'
                    if self.lang == 'ru'
                    else 'Router rules printed in console.',
                    'info',
                )

        self._run_async(
            'sam',
            lambda: self.api.get_samsung_time_router_snippets(
                gateway_ip=gw_ip,
                source_domains=sources,
                intercept_check=chk,
            ),
            done,
        )

    def sam_send_text(self):
        txt = self.sam_text_input.text().strip()
        if not txt:
            self.toast.show_toast(
                'Введите текст или IP (напр. 1.1.1.1)' if self.lang == 'ru' else 'Enter text or IP (e.g. 1.1.1.1)',
                'warn',
            )
            return
        self.log(f'$ samsung_send_text "{txt}"')
        self._run_async('sam', lambda: self.api.samsung_send_text(txt))

    def check_samsung_sdb(self):
        ip = self.sam_ip.text().strip()
        if not ip:
            self.toast.show_toast(
                'Введите IP-адрес Samsung ТВ.' if self.lang == 'ru' else 'Enter Samsung TV IP address.',
                'warn',
            )
            return
        self.log(f'$ sdb connect {ip}:26101 && sdb capability && 0 getduid')

        def done(r):
            if r.get('ok'):
                duid = r.get('duid', '')
                ver = r.get('platform_version', '?')
                self.toast.show_toast(
                    f'SDB 26101 открыт · Tizen {ver} · DUID {duid}'
                    if self.lang == 'ru'
                    else f'SDB 26101 open · Tizen {ver} · DUID {duid}',
                    'info',
                )
            self._update_sam_host_ip_label()

        self._run_async('sam', lambda: self.api.check_samsung_dev_mode(ip), done)

    def auth_samsung_cert(self):
        ip = self.sam_ip.text().strip()
        if not ip:
            self.toast.show_toast(
                'Введите IP-адрес Samsung ТВ.' if self.lang == 'ru' else 'Enter Samsung TV IP address.',
                'warn',
            )
            return
        self.log(f'$ samsung-cert provision {ip} (OAuth port 4794)')
        self.toast.show_toast(
            'Откроется вход в Samsung Account в браузере (если нет готового сертификата)...'
            if self.lang == 'ru'
            else 'Checking saved cert or opening Samsung Account sign-in in browser...',
            'info',
        )

        def done(r):
            if r.get('ok'):
                self.toast.show_toast(
                    f'Сертификат Samsung готов (DUID {r.get("duid", "")})'
                    if self.lang == 'ru'
                    else f'Samsung certificate ready (DUID {r.get("duid", "")})',
                    'info',
                )

        self._run_async('sam', lambda: self.api.samsung_auth_create_cert(ip), done)

    def install_local_samsung_wgt(self):
        ip = self.sam_ip.text().strip()
        if not ip:
            self.toast.show_toast('Введите IP Samsung', 'warn')
            return
        path, _ = QFileDialog.getOpenFileName(self, 'Выберите приложение для Samsung', '', 'Tizen WGT (*.wgt)')
        if not path:
            return
        body = ('Подписать и установить файл: ' + os.path.basename(path) + '?\n'
                'Только доверенные приложения. Старая подпись автора будет заменена. Установка может обновить приложение с тем же ID или быть отклонена телевизором.')
        if ConfirmDialog(self, 'Установка WGT на Samsung', body, 'Установить', 'Отмена').exec_() != ConfirmDialog.Accepted:
            return
        self._run_async('sam', lambda: self.api.install_local_samsung_wgt(ip, path),
                        lambda r: self.toast.show_toast('Samsung подтвердил установку', 'info') if r.get('ok') else None)

    def install_samsung_belet_client(self):
        ip = self.sam_ip.text().strip()
        if not ip:
            self.toast.show_toast(
                'Введите IP-адрес Samsung ТВ.' if self.lang == 'ru' else 'Enter Samsung TV IP address.',
                'warn',
            )
            return
        self.log(f'$ sdb {ip}:26101 install BeletFilm1.wgt (with bypass)')
        self._run_async(
            'sam',
            lambda: self.api.install_samsung_belet_client(ip),
            lambda r: self.toast.show_toast(
                'Belet TV (с обходом) установлен на Samsung ТВ!'
                if self.lang == 'ru'
                else 'Belet TV (with bypass) installed on Samsung TV!',
                'info',
            ) if r.get('ok') else None,
        )

    def install_samsung_belet_direct_client(self):
        ip = self.sam_ip.text().strip()
        if not ip:
            self.toast.show_toast(
                'Введите IP-адрес Samsung ТВ.' if self.lang == 'ru' else 'Enter Samsung TV IP address.',
                'warn',
            )
            return
        self.log(f'$ sdb {ip}:26101 install BeletFilm1.wgt (direct, without bypass)')
        self._run_async(
            'sam',
            lambda: self.api.install_samsung_belet_direct_client(ip),
            lambda r: self.toast.show_toast(
                'Belet TV (без обхода) установлен на Samsung ТВ!'
                if self.lang == 'ru'
                else 'Belet TV (without bypass) installed on Samsung TV!',
                'info',
            ) if r.get('ok') else None,
        )

    def launch_samsung_belet_client(self):
        ip = self.sam_ip.text().strip()
        if not ip:
            self.toast.show_toast(
                'Введите IP-адрес Samsung ТВ.' if self.lang == 'ru' else 'Enter Samsung TV IP address.',
                'warn',
            )
            return
        self.log(f'$ sdb {ip}:26101 0 was_execute BeletFilm1.BeletClient')

        def done(r):
            if r.get('ok'):
                self.toast.show_toast(
                    'Команда запуска Belet отправлена на Samsung ТВ.'
                    if self.lang == 'ru'
                    else 'Belet launch command sent to Samsung TV.',
                    'info',
                )

        self._run_async('sam', lambda: self.api.launch_samsung_belet_client(ip), done)

    def remove_samsung_belet_client(self):
        ip = self.sam_ip.text().strip()
        if not ip:
            self.toast.show_toast(
                'Введите IP-адрес Samsung ТВ.' if self.lang == 'ru' else 'Enter Samsung TV IP address.',
                'warn',
            )
            return
        body = (
            'Удалить приложение Belet (BeletFilm1) с Samsung ТВ?'
            if self.lang == 'ru'
            else 'Uninstall Belet (BeletFilm1) from Samsung TV?'
        )
        dlg = ConfirmDialog(
            self,
            'Удаление Belet (Samsung)' if self.lang == 'ru' else 'Remove Belet (Samsung)',
            body,
            self.t('confirm_ok'),
            self.t('confirm_cancel'),
            danger=True,
        )
        if dlg.exec_() != ConfirmDialog.Accepted:
            return
        self.log(f'$ sdb {ip}:26101 0 vd_appuninstall BeletFilm1')

        def done(r):
            if r.get('ok'):
                self.toast.show_toast(
                    'Belet удалён с Samsung ТВ.' if self.lang == 'ru' else 'Belet removed from Samsung TV.',
                    'info',
                )

        self._run_async('sam', lambda: self.api.remove_samsung_belet_client(ip), done)

    def install_samsung_alemtv(self):
        ip = self.sam_ip.text().strip()
        if not ip:
            self.toast.show_toast(
                'Введите IP-адрес Samsung ТВ.' if self.lang == 'ru' else 'Enter Samsung TV IP address.',
                'warn',
            )
            return
        portal = self.sam_alem_portal_combo.currentData() or ALEMTV_DEFAULT_PORTAL
        self.log(f'$ sdb {ip}:26101 install AlemTV0001.wgt ({portal})')

        def done(r):
            if r.get('ok'):
                self.toast.show_toast(
                    'Alem TV установлен на Samsung ТВ и запущен!'
                    if self.lang == 'ru'
                    else 'Alem TV installed on Samsung TV & launched!',
                    'info',
                )

        self._run_async('sam', lambda: self.api.install_samsung_alemtv(ip, target_url=portal), done)

    def launch_samsung_alemtv(self):
        ip = self.sam_ip.text().strip()
        if not ip:
            self.toast.show_toast(
                'Введите IP-адрес Samsung ТВ.' if self.lang == 'ru' else 'Enter Samsung TV IP address.',
                'warn',
            )
            return
        self.log(f'$ sdb {ip}:26101 0 was_execute AlemTV0001.AlemTV')

        def done(r):
            if r.get('ok'):
                self.toast.show_toast(
                    'Команда запуска Alem TV отправлена на Samsung ТВ.'
                    if self.lang == 'ru'
                    else 'Alem TV launch command sent to Samsung TV.',
                    'info',
                )

        self._run_async('sam', lambda: self.api.launch_samsung_alemtv(ip), done)

    def remove_samsung_alemtv(self):
        ip = self.sam_ip.text().strip()
        if not ip:
            self.toast.show_toast(
                'Введите IP-адрес Samsung ТВ.' if self.lang == 'ru' else 'Enter Samsung TV IP address.',
                'warn',
            )
            return
        body = (
            'Удалить приложение Alem TV (AlemTV0001) с Samsung ТВ?'
            if self.lang == 'ru'
            else 'Uninstall Alem TV (AlemTV0001) from Samsung TV?'
        )
        dlg = ConfirmDialog(
            self,
            'Удаление Alem TV (Samsung)' if self.lang == 'ru' else 'Remove Alem TV (Samsung)',
            body,
            self.t('confirm_ok'),
            self.t('confirm_cancel'),
            danger=True,
        )
        if dlg.exec_() != ConfirmDialog.Accepted:
            return
        self.log(f'$ sdb {ip}:26101 0 vd_appuninstall AlemTV0001')

        def done(r):
            if r.get('ok'):
                self.toast.show_toast(
                    'Alem TV удалён с Samsung ТВ.' if self.lang == 'ru' else 'Alem TV removed from Samsung TV.',
                    'info',
                )

        self._run_async('sam', lambda: self.api.remove_samsung_alemtv(ip), done)

    # ------------------------------------------------------------------
    # Samsung Community Apps Catalog (Apps2Samsung)
    # ------------------------------------------------------------------
    def _open_url_external(self, url):
        target = str(url or '').strip()
        if target.startswith('https://'):
            try:
                webbrowser.open(target)
            except Exception as exc:
                self.toast.show_toast(str(exc), 'warn')

    def _open_selected_app_repo(self):
        entry = self._sam_selected_entry
        if isinstance(entry, dict) and entry.get('repo_url'):
            self._open_url_external(entry['repo_url'])

    def _sync_sam_ip_fields(self, text, source='tv'):
        if source == 'tv':
            target = getattr(self, 'sam_apps_ip', None)
        else:
            target = getattr(self, 'sam_ip', None)
        if target is not None and target.text() != text:
            target.blockSignals(True)
            target.setText(text)
            target.blockSignals(False)
            if source == 'apps':
                self._update_sam_host_ip_label()

    def _on_sam_apps_adult_toggled(self, enabled):
        self.api.set_samsung_catalog_preferences(show_adult=bool(enabled))
        if isinstance(self._sam_catalog_data, dict):
            self._sam_catalog_groups = build_catalog_groups(
                self._sam_catalog_data.get('apps'),
                show_adult=bool(enabled),
            )
            self._rebuild_sam_apps_categories()
            self._render_samsung_apps_list()

    def refresh_samsung_catalog(self, force=True):
        self.log(f'$ fetch Apps2Samsung/tizen-community-packages (force={bool(force)})')

        def done(res):
            if not isinstance(res, dict) or not res.get('ok'):
                return
            self._sam_apps_loaded = True
            self._sam_catalog_data = res.get('catalog') or {}
            self._sam_catalog_groups = list(res.get('groups') or [])
            self._sam_saved_settings = dict(res.get('saved_settings') or {})
            show_adult = bool(res.get('show_adult', False))
            self.sam_apps_adult_chk.blockSignals(True)
            self.sam_apps_adult_chk.setChecked(show_adult)
            self.sam_apps_adult_chk.blockSignals(False)

            cat = self._sam_catalog_data
            tag = cat.get('release_tag') or 'latest'
            pub = (cat.get('published_at') or '')[:10]
            cache_tag = 'cached' if cat.get('from_cache') else 'live'
            n_apps = len(self._sam_catalog_groups)
            n_rem = len(cat.get('removed') or ())
            rel_txt = f'Release: {tag}' + (f' ({pub})' if pub else '') + f' · {n_apps} app(s), {n_rem} removed [{cache_tag}]'
            self.sam_apps_release_lbl.setText(rel_txt)
            for w in cat.get('warnings') or ():
                self.log('[!] ' + w, 'bad')
            self._rebuild_sam_apps_categories()
            self._render_samsung_apps_list()

        self._run_async('sam_apps', lambda: self.api.get_samsung_catalog(force_refresh=force), done)

    def check_samsung_apps_tv(self):
        ip = self.sam_apps_ip.text().strip() or self.sam_ip.text().strip()
        if not ip:
            self.toast.show_toast(
                'Введите IP-адрес Samsung ТВ.' if self.lang == 'ru' else 'Enter Samsung TV IP address.',
                'warn',
            )
            return
        self.log(f'$ sdb {ip}:26101 0 vd_applist')

        def done(res):
            if not isinstance(res, dict) or not res.get('ok'):
                return
            self._sam_installed_pkgs = set(res.get('package_ids') or ())
            self._sam_installed_apps = set(res.get('app_ids') or ())
            self._render_samsung_apps_list()
            self.toast.show_toast(
                f'Найдено пакетов на ТВ: {len(self._sam_installed_pkgs)}'
                if self.lang == 'ru'
                else f'Found {len(self._sam_installed_pkgs)} package(s) on TV',
                'info',
            )

        self._run_async('sam_apps', lambda: self.api.check_samsung_tv_installed(ip), done)

    def _rebuild_sam_apps_categories(self):
        combo = getattr(self, 'sam_apps_cat_combo', None)
        if combo is None:
            return
        prev_key = combo.currentData() or '__all__'
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(self.t('sam_apps_cat_all'), '__all__')
        cat = self._sam_catalog_data or {}
        for c in cat.get('categories') or ():
            combo.addItem(c.capitalize(), c)
        if cat.get('removed'):
            rem_cnt = len(cat.get('removed') or ())
            combo.addItem(f"{self.t('sam_apps_cat_removed')} ({rem_cnt})", '__removed__')
        idx = combo.findData(prev_key)
        combo.setCurrentIndex(idx if idx >= 0 else 0)
        combo.blockSignals(False)

    def _is_entry_installed(self, entry):
        if not isinstance(entry, dict):
            return False
        pkg = entry.get('package_id') or ''
        aid = entry.get('app_id') or ''
        return bool((pkg and pkg in self._sam_installed_pkgs) or (aid and aid in self._sam_installed_apps))

    def _render_samsung_apps_list(self):
        lw = getattr(self, 'sam_apps_list', None)
        if lw is None:
            return
        prev_key = None
        cur_item = lw.currentItem()
        if cur_item is not None:
            prev_key = cur_item.data(Qt.UserRole + 1)

        lw.blockSignals(True)
        lw.clear()

        cat_data = self._sam_catalog_data
        if not isinstance(cat_data, dict):
            self._render_sam_app_detail(None)
            lw.blockSignals(False)
            return

        query = self.sam_apps_search.text().strip().lower()
        cat_filter = self.sam_apps_cat_combo.currentData() or '__all__'
        colors = cat_data.get('category_colors') or {}

        restore_row = -1
        if cat_filter == '__removed__':
            for rem in cat_data.get('removed') or ():
                hay = ' '.join([
                    rem.get('title', ''),
                    rem.get('reason', ''),
                    rem.get('note', ''),
                    ' '.join(rem.get('package_ids') or ()),
                ]).lower()
                if query and query not in hay:
                    continue
                item = QListWidgetItem(f"[Removed] {rem.get('title')}")
                item.setForeground(QColor('#ff98a4'))
                item.setData(Qt.UserRole, {'kind': 'removed', 'data': rem})
                item.setData(Qt.UserRole + 1, f"removed:{rem.get('title')}")
                lw.addItem(item)
                if prev_key == item.data(Qt.UserRole + 1):
                    restore_row = lw.count() - 1
        else:
            for grp in self._sam_catalog_groups:
                if cat_filter != '__all__' and grp.get('category') != cat_filter:
                    continue
                variants = grp.get('variants') or ()
                hay_parts = [grp.get('name', ''), grp.get('description', ''), grp.get('category', '')]
                for v in variants:
                    hay_parts.extend([v.get('file', ''), v.get('package_id', ''), v.get('app_id', ''), v.get('variant', '')])
                if query and query not in ' '.join(hay_parts).lower():
                    continue
                prim = grp['primary']
                tags = []
                if any(self._is_entry_installed(v) for v in variants):
                    tags.append('✓ TV')
                if len(variants) > 1:
                    tags.append(f'{len(variants)}x')
                if any(v.get('cert_level') == 'partner' for v in variants):
                    tags.append('Partner')
                if any(v.get('is_root') for v in variants):
                    tags.append('Root')
                if any(v.get('pkg_kind') == 'tpk' for v in variants):
                    tags.append('TPK')
                if any(v.get('adult') for v in variants):
                    tags.append('18+')
                suffix = f"  [{' · '.join(tags)}]" if tags else ''
                item = QListWidgetItem(f"{grp['name']}  ({grp['category']}){suffix}")
                dot_hex = colors.get(grp.get('category'), '#72ffab')
                if any(self._is_entry_installed(v) for v in variants):
                    item.setForeground(QColor('#5ef2a0'))
                else:
                    item.setForeground(QColor(dot_hex if dot_hex != '#607d8b' else '#dceaf0'))
                item.setData(Qt.UserRole, {'kind': 'group', 'data': grp})
                item.setData(Qt.UserRole + 1, grp['group_key'])
                lw.addItem(item)
                if prev_key == grp['group_key']:
                    restore_row = lw.count() - 1

        lw.blockSignals(False)
        if lw.count() > 0:
            row = restore_row if restore_row >= 0 else 0
            lw.setCurrentRow(row)
            self._on_samsung_app_selected(row)
        else:
            self._render_sam_app_detail(None)

    def _on_samsung_app_selected(self, row):
        if row < 0 or row >= self.sam_apps_list.count():
            self._render_sam_app_detail(None)
            return
        item = self.sam_apps_list.item(row)
        payload = item.data(Qt.UserRole) if item else None
        if not isinstance(payload, dict):
            self._render_sam_app_detail(None)
            return

        if payload.get('kind') == 'removed':
            self._render_sam_removed_detail(payload.get('data'))
            return

        grp = payload.get('data') or {}
        variants = grp.get('variants') or []
        self.sam_apps_variant_combo.blockSignals(True)
        self.sam_apps_variant_combo.clear()
        for v in variants:
            lbl = v.get('variant') or v.get('file')
            if v.get('version'):
                lbl += f" · v{v['version']}"
            if v.get('required_version'):
                lbl += f" (Tizen {v['required_version']}+)"
            self.sam_apps_variant_combo.addItem(lbl, v)
        self.sam_apps_variant_combo.blockSignals(False)
        self.sam_apps_variant_wrap.setVisible(len(variants) > 1)
        self._render_sam_app_detail(variants[0] if variants else None)

    def _on_samsung_variant_changed(self, _idx):
        entry = self.sam_apps_variant_combo.currentData()
        if isinstance(entry, dict):
            self._render_sam_app_detail(entry)

    def _clear_layout_widgets(self, layout):
        while layout.count():
            child = layout.takeAt(0)
            w = child.widget()
            if w is not None:
                w.deleteLater()
            elif child.layout() is not None:
                self._clear_layout_widgets(child.layout())

    def _build_sam_apps_settings_form(self, app_entry):
        self._sam_setting_inputs = {}
        self._clear_layout_widgets(self.sam_apps_settings_form)
        if not app_entry or not app_entry.get('has_user_settings'):
            self.sam_apps_settings_wrap.setVisible(False)
            return
        if not app_entry.get('user_settings_valid'):
            err_lbl = QLabel(app_entry.get('user_settings_error') or 'Invalid settings schema.')
            err_lbl.setWordWrap(True)
            err_lbl.setStyleSheet('color:#ff8292;border:none;background:transparent;font-size:11.5px;')
            self.sam_apps_settings_form.addWidget(err_lbl)
            self.sam_apps_settings_wrap.setVisible(True)
            return

        saved_map = getattr(self, '_sam_saved_settings', {}) or {}
        group_key = app_entry.get('group') or app_entry.get('file')
        saved_vals = saved_map.get(group_key) or saved_map.get(app_entry.get('file')) or {}

        for field in app_entry.get('user_settings_fields') or ():
            fid = field['id']
            req_mark = ' *' if field.get('required', True) else ''
            lbl = QLabel(f"{field['label']}{req_mark}")
            lbl.setWordWrap(True)
            lbl.setStyleSheet('color:#d8ebf2;font-weight:600;font-size:11.5px;border:none;background:transparent;')
            self.sam_apps_settings_form.addWidget(lbl)

            inp = QLineEdit()
            inp.setPlaceholderText(field.get('placeholder') or field.get('default') or '')
            init_val = saved_vals.get(fid)
            if init_val is None or init_val == '':
                init_val = field.get('default') or ''
            inp.setText(str(init_val))
            if field.get('secret'):
                inp.setEchoMode(QLineEdit.Password)
            self.sam_apps_settings_form.addWidget(inp)

            if field.get('description'):
                hint = QLabel(field['description'])
                hint.setWordWrap(True)
                hint.setStyleSheet('color:#7d95a3;font-size:10.5px;border:none;background:transparent;')
                self.sam_apps_settings_form.addWidget(hint)

            self._sam_setting_inputs[fid] = inp

        self.sam_apps_settings_wrap.setVisible(True)

    def _render_sam_removed_detail(self, rem):
        self._sam_selected_entry = rem
        self._sam_selected_is_removed = True
        self.sam_apps_variant_wrap.setVisible(False)
        self.sam_apps_settings_wrap.setVisible(False)
        self._sam_setting_inputs = {}
        self.btn_sam_apps_app_repo.setVisible(False)
        self.sam_apps_detail_title.setText(rem.get('title') or 'Removed package')
        since = f" · since {rem['since']}" if rem.get('since') else ''
        self.sam_apps_detail_sub.setText(f"reason={rem.get('reason') or '?'}{since}")
        self.sam_apps_badges_lbl.setText(
            '<span style="background:#3a161c;color:#ff8f9b;border:1px solid #8a313e;padding:2px 7px;border-radius:5px;font-size:10px;font-weight:bold;">REMOVED</span>'
        )
        self.sam_apps_badges_lbl.setVisible(True)
        reason_txt = rem.get('reason_ru') if self.lang == 'ru' else rem.get('reason_en')
        note_txt = f"\n{rem['note']}" if rem.get('note') else ''
        self.sam_apps_notice_lbl.setText(f"{self.t('sam_apps_warn_removed')}\n{reason_txt}{note_txt}")
        self.sam_apps_notice_lbl.setVisible(True)
        self.sam_apps_desc_lbl.setText(rem.get('note') or reason_txt)
        self.btn_sam_apps_install.setEnabled(False)
        self.btn_sam_apps_launch.setEnabled(False)
        pkg_ids = rem.get('package_ids') or ()
        self.btn_sam_apps_uninstall.setEnabled(bool(pkg_ids))

    def _render_sam_app_detail(self, entry):
        self._sam_selected_entry = entry
        self._sam_selected_is_removed = False
        if not isinstance(entry, dict):
            self.sam_apps_detail_title.setText(self.t('nav_sam_apps'))
            self.sam_apps_detail_sub.setText('')
            self.sam_apps_badges_lbl.setVisible(False)
            self.sam_apps_notice_lbl.setVisible(False)
            self.sam_apps_desc_lbl.setText(
                self.t('sam_apps_loading') if not self._sam_apps_loaded else self.t('sam_apps_select_hint')
            )
            self.sam_apps_variant_wrap.setVisible(False)
            self.sam_apps_settings_wrap.setVisible(False)
            self.btn_sam_apps_app_repo.setVisible(False)
            self.btn_sam_apps_install.setEnabled(False)
            self.btn_sam_apps_launch.setEnabled(False)
            self.btn_sam_apps_uninstall.setEnabled(False)
            return

        self.sam_apps_detail_title.setText(entry.get('name') or entry.get('file'))
        meta_parts = [entry.get('file', '')]
        if entry.get('version'):
            meta_parts.append(f"v{entry['version']}")
        if entry.get('package_id'):
            meta_parts.append(f"pkg={entry['package_id']}")
        if entry.get('app_id'):
            meta_parts.append(f"app={entry['app_id']}")
        if entry.get('required_version'):
            meta_parts.append(f"Tizen {entry['required_version']}+")
        self.sam_apps_detail_sub.setText(' · '.join(meta_parts))

        self.btn_sam_apps_app_repo.setVisible(bool(entry.get('repo_url')))

        # Rich badges bar
        cat_colors = (self._sam_catalog_data or {}).get('category_colors') or {}
        cat_bg = cat_colors.get(entry.get('category'), '#2f6f55')
        pills = [
            f'<span style="background:#12242d;color:#d6eef8;border:1px solid {cat_bg};padding:2px 7px;border-radius:5px;font-size:10px;font-weight:bold;">{entry.get("category", "other").upper()}</span>',
            f'<span style="background:#101e26;color:#9cc2d2;border:1px solid #284250;padding:2px 7px;border-radius:5px;font-size:10px;">.{entry.get("pkg_kind", "wgt").upper()}</span>',
        ]
        if self._is_entry_installed(entry):
            pills.append(f'<span style="background:#113624;color:#5ef2a0;border:1px solid #2a7852;padding:2px 7px;border-radius:5px;font-size:10px;font-weight:bold;">✓ {self.t("sam_apps_badge_installed")}</span>')
        if entry.get('cert_level') == 'partner':
            pills.append(f'<span style="background:#2e220f;color:#ffd166;border:1px solid #755820;padding:2px 7px;border-radius:5px;font-size:10px;font-weight:bold;">{self.t("sam_apps_badge_partner")}</span>')
        if entry.get('is_root'):
            pills.append(f'<span style="background:#38171d;color:#ff8a96;border:1px solid #7c2d38;padding:2px 7px;border-radius:5px;font-size:10px;font-weight:bold;">{self.t("sam_apps_badge_root")}</span>')
        if entry.get('is_closed_source'):
            pills.append(f'<span style="background:#1f2730;color:#b2c4d0;border:1px solid #3c4b59;padding:2px 7px;border-radius:5px;font-size:10px;">{self.t("sam_apps_badge_closed")}</span>')
        if entry.get('is_self_updating'):
            pills.append(f'<span style="background:#142836;color:#6be8d4;border:1px solid #2b6475;padding:2px 7px;border-radius:5px;font-size:10px;">{self.t("sam_apps_badge_selfup")}</span>')
        if entry.get('adult'):
            pills.append(f'<span style="background:#3a1628;color:#ff86c0;border:1px solid #7a2d55;padding:2px 7px;border-radius:5px;font-size:10px;font-weight:bold;">{self.t("sam_apps_badge_adult")}</span>')

        self.sam_apps_badges_lbl.setText(' '.join(pills))
        self.sam_apps_badges_lbl.setVisible(True)

        notices = []
        if entry.get('moved_to'):
            notices.append(self.t('sam_apps_warn_moved') + entry['moved_to'])
        if entry.get('is_root'):
            notices.append(self.t('sam_apps_warn_root'))
        if entry.get('cert_level') == 'partner':
            notices.append(self.t('sam_apps_warn_partner'))
        if notices:
            self.sam_apps_notice_lbl.setText('\n'.join(notices))
            self.sam_apps_notice_lbl.setVisible(True)
        else:
            self.sam_apps_notice_lbl.setVisible(False)

        self.sam_apps_desc_lbl.setText(entry.get('description') or '')
        self._build_sam_apps_settings_form(entry)

        can_install = not (entry.get('has_user_settings') and not entry.get('user_settings_valid'))
        self.btn_sam_apps_install.setEnabled(can_install)
        self.btn_sam_apps_launch.setEnabled(bool(entry.get('app_id')))
        self.btn_sam_apps_uninstall.setEnabled(bool(entry.get('package_id')))

    def _collect_sam_apps_user_values(self):
        return {fid: inp.text() for fid, inp in (self._sam_setting_inputs or {}).items()}

    def install_selected_samsung_catalog_app(self, force_version_override=False):
        if self._sam_selected_is_removed or not isinstance(self._sam_selected_entry, dict):
            return
        entry = self._sam_selected_entry
        ip = self.sam_apps_ip.text().strip() or self.sam_ip.text().strip()
        if not ip:
            self.toast.show_toast(
                'Введите IP-адрес Samsung ТВ.' if self.lang == 'ru' else 'Enter Samsung TV IP address.',
                'warn',
            )
            return

        user_values = self._collect_sam_apps_user_values()
        if entry.get('user_settings'):
            try:
                validate_user_values(entry['user_settings'], user_values)
            except Exception as exc:
                self.toast.show_toast(str(exc), 'warn')
                return

        fname = entry['file']
        self.log(f'$ neon samsung-catalog install {fname} -> {ip}:26101')

        def done(res):
            if not isinstance(res, dict):
                return
            if res.get('needs_version_confirm'):
                tv_v = res.get('tv_version') or '?'
                req_v = res.get('required_version') or '?'
                body = (
                    f"{entry.get('name')} требует Tizen {req_v}+, а на ТВ версия {tv_v}. Всё равно попробовать установить?"
                    if self.lang == 'ru'
                    else f"{entry.get('name')} requires Tizen {req_v}+, and your TV reports Tizen {tv_v}. Install anyway?"
                )
                dlg = ConfirmDialog(
                    self,
                    self.t('sam_apps_ver_title'),
                    body,
                    self.t('sam_apps_ver_confirm'),
                    self.t('confirm_cancel'),
                    danger=False,
                )
                if dlg.exec_() == ConfirmDialog.Accepted:
                    self.install_selected_samsung_catalog_app(force_version_override=True)
                return
            if res.get('ok'):
                if res.get('pkg_id'):
                    self._sam_installed_pkgs.add(res['pkg_id'])
                if res.get('app_id'):
                    self._sam_installed_apps.add(res['app_id'])
                self._render_samsung_apps_list()
                self.toast.show_toast(
                    f"{entry.get('name')} установлен на Samsung ТВ!"
                    if self.lang == 'ru'
                    else f"{entry.get('name')} installed on Samsung TV!",
                    'info',
                )

        self._run_async(
            'sam_apps',
            lambda: self.api.install_samsung_catalog_app(
                ip=ip,
                file_name=fname,
                user_values=user_values,
                force_version_override=bool(force_version_override),
            ),
            done,
        )

    def launch_selected_samsung_catalog_app(self):
        entry = self._sam_selected_entry
        if self._sam_selected_is_removed or not isinstance(entry, dict) or not entry.get('app_id'):
            return
        ip = self.sam_apps_ip.text().strip() or self.sam_ip.text().strip()
        if not ip:
            self.toast.show_toast(
                'Введите IP-адрес Samsung ТВ.' if self.lang == 'ru' else 'Enter Samsung TV IP address.',
                'warn',
            )
            return
        app_id = entry['app_id']
        self.log(f'$ sdb {ip}:26101 0 was_execute {app_id}')

        def done(r):
            if r.get('ok'):
                self.toast.show_toast(
                    f"Запущено {entry.get('name')}" if self.lang == 'ru' else f"Launched {entry.get('name')}",
                    'info',
                )

        self._run_async('sam_apps', lambda: self.api.launch_samsung_app(ip=ip, app_id=app_id), done)

    def uninstall_selected_samsung_catalog_app(self):
        entry = self._sam_selected_entry
        if not isinstance(entry, dict):
            return
        if self._sam_selected_is_removed:
            pkg_ids = entry.get('package_ids') or ()
            if not pkg_ids:
                return
            pkg_id = pkg_ids[0]
            app_name = entry.get('title') or pkg_id
        else:
            pkg_id = entry.get('package_id') or ''
            app_name = entry.get('name') or pkg_id
        if not pkg_id:
            return
        ip = self.sam_apps_ip.text().strip() or self.sam_ip.text().strip()
        if not ip:
            self.toast.show_toast(
                'Введите IP-адрес Samsung ТВ.' if self.lang == 'ru' else 'Enter Samsung TV IP address.',
                'warn',
            )
            return
        body = (
            f'Удалить {app_name} ({pkg_id}) с Samsung ТВ?'
            if self.lang == 'ru'
            else f'Uninstall {app_name} ({pkg_id}) from Samsung TV?'
        )
        dlg = ConfirmDialog(
            self,
            'Удаление приложения Samsung' if self.lang == 'ru' else 'Uninstall Samsung App',
            body,
            self.t('confirm_ok'),
            self.t('confirm_cancel'),
            danger=True,
        )
        if dlg.exec_() != ConfirmDialog.Accepted:
            return
        self.log(f'$ sdb {ip}:26101 0 vd_appuninstall {pkg_id}')

        def done(r):
            if r.get('ok'):
                self._sam_installed_pkgs.discard(pkg_id)
                self._render_samsung_apps_list()
                self.toast.show_toast(
                    f'Удалено: {app_name}' if self.lang == 'ru' else f'Uninstalled {app_name}',
                    'info',
                )

        self._run_async('sam_apps', lambda: self.api.uninstall_samsung_app(ip=ip, pkg_id=pkg_id), done)
    # ------------------------------------------------------------------
    def _on_profile_changed(self, profile_name):
        if not profile_name:
            self._last_inspected_profile = None
            self.vpn_auth_box.setVisible(False)
            self.vpn_auth_user_wrap.setVisible(False)
            self.vpn_auth_key_wrap.setVisible(False)
            return
        if self._last_inspected_profile != profile_name:
            self.vpn_user.clear()
            self.vpn_pass.clear()
            self.vpn_key_pass.clear()
            self._last_inspected_profile = profile_name
        info = self.api.inspect_profile(profile_name)
        need_auth = bool(info.get('needs_auth'))
        need_ask = bool(info.get('needs_askpass'))
        self.vpn_auth_user_wrap.setVisible(need_auth)
        self.vpn_auth_key_wrap.setVisible(need_ask)
        self.vpn_auth_box.setVisible(need_auth or need_ask)
        if (need_auth or need_ask) and getattr(self, '_conf_card_ovpn', None) is not None:
            self._conf_card_ovpn.set_collapsed(False)

    def browse_profile(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Conf Profile', '', 'Conf profile (*.ovpn)')
        if not path:
            return
        res = self.api.remember_profile(path)
        if res.get('error'):
            self.toast.show_toast(res['error'], 'error')
            return
        name = res['profile']
        self._last_inspected_profile = None
        if self.profile_combo.findText(name) == -1:
            self.profile_combo.addItem(name)
        self.profile_combo.blockSignals(True)
        self.profile_combo.setCurrentText(name)
        self.profile_combo.blockSignals(False)
        self._on_profile_changed(name)
        info = self.api.inspect_profile(name)
        if info.get('needs_auth'):
            self.vpn_user.setFocus()
            self.toast.show_toast(
                'Профиль требует логин и пароль — введите их ниже.'
                if self.lang == 'ru'
                else 'Profile requires username & password — enter them below.',
                'info',
            )
        elif info.get('needs_askpass'):
            self.vpn_key_pass.setFocus()
            self.toast.show_toast(
                'Профиль защищён паролем ключа / PKCS#12 — введите его ниже.'
                if self.lang == 'ru'
                else 'Profile requires key / PKCS#12 passphrase — enter it below.',
                'info',
            )
        else:
            self.toast.show_toast('Profile selected: ' + name, 'info')

    def refresh_profiles(self):
        def done(r):
            vals = list(r.get('profiles') or [])
            current = self.profile_combo.currentText() or self.settings.get('last_profile', '')
            # Keep a manually picked profile even when the rescan does not know
            # about it yet, so a background refresh never blanks the selection
            # (and the auth box that depends on it).
            if current and current not in vals:
                vals.append(current)
            self.profile_combo.blockSignals(True)
            self.profile_combo.clear()
            self.profile_combo.addItems(vals)
            if current:
                self.profile_combo.setCurrentText(current)
            self.profile_combo.blockSignals(False)
            self._on_profile_changed(self.profile_combo.currentText())

        self._run_async('net', self.api.list_profiles, done)

    # ------------------------------------------------------------------
    # Hisense VIDAA Smart TV Actions
    # ------------------------------------------------------------------
    def _refresh_hisense_status_ui(self):
        if not hasattr(self, 'his_ip'):
            return
        ip = self.his_ip.text().strip()
        try:
            st = self.api.get_hisense_status(ip)
        except Exception:
            return
        paired = bool(st.get('paired'))
        self.his_connected = paired
        if paired:
            title = st.get('friendly_name') or st.get('model_name') or ip
            self.kpi_his_tv.set_data(title, '#5ef2a0', ip)
            self.kpi_his_pair.set_data(
                (st.get('auth_profile') or 'paired').upper(),
                '#36e2ff',
                f"brand={st.get('brand', 'his')}",
            )
        else:
            self.kpi_his_tv.set_data(self.t('his_kpi_idle'), '#edf5fa', ip or 'MQTT :36669')
            self.kpi_his_pair.set_data(self.t('his_kpi_pair_idle'), '#8fa4b2', 'PIN 4 digits')

        if st.get('portal_running'):
            purl = st.get('portal_url') or ''
            surl = st.get('short_url') or ''
            vh = st.get('vidaahub_running')
            self.kpi_his_portal.set_data(
                'VIDAAHUB + LAN' if vh else 'LAN ACTIVE',
                '#5ef2a0',
                'https://vidaahub.com' if vh else (surl or purl),
            )
            lan_txt = f'LAN: {surl}  |  {purl}' if surl else f'LAN: {purl}'
            alts = st.get('alt_ips') or []
            if alts:
                lan_txt += '\nAlt IP: ' + ', '.join(alts)
            if vh:
                lan_txt += '\nvidaahub.com: https://vidaahub.com (DNS -> ' + str(st.get('pc_ip')) + ')'
            self.his_portal_status_lbl.setText(lan_txt)
        else:
            self.kpi_his_portal.set_data(self.t('his_kpi_portal_idle'), '#8fa4b2', 'HTTP / vidaahub')
            alts = st.get('alt_ips') or []
            alt_note = (' · Alt: ' + ', '.join(alts)) if alts else ''
            self.his_portal_status_lbl.setText(f"PC IP: {st.get('pc_ip', '192.168.1.x')}{alt_note}")
        self._sync_status_badges()

    def _on_his_found_selected(self, idx):
        ip = self.his_found_combo.itemData(idx)
        if ip:
            self.his_ip.setText(str(ip))

    def _on_his_alem_portal_changed(self):
        val = self.his_alem_combo.currentData()
        self.his_alem_custom.setVisible(val == 'custom')

    def _selected_his_alem_portal(self):
        val = self.his_alem_combo.currentData()
        if val == 'custom':
            return self.his_alem_custom.text().strip() or ALEMTV_DEFAULT_PORTAL
        return str(val or ALEMTV_DEFAULT_PORTAL)

    def _on_his_belet_mode_changed(self):
        mode = self.his_belet_mode_combo.currentData()
        self.his_belet_url_wrap.setVisible(mode == 'custom_url')

    def _on_his_cb_mode_changed(self):
        mode = self.his_cb_mode_combo.currentData()
        self.his_cb_url_wrap.setVisible(mode == 'custom_url')

    def his_run_plan(self):
        ip = self.his_ip.text().strip()

        def done(r):
            if not isinstance(r, dict):
                return
            summary = str(r.get('summary') or '').strip()
            if summary:
                self.his_plan_lbl.setText(summary)
                self.his_plan_lbl.setVisible(True)
            for line in r.get('lines') or []:
                self.log('[HIS] ' + str(line), 'info')
            if r.get('ok') is False and r.get('error'):
                self.toast.show_toast(str(r['error']), 'warn')
                return
            rec = str(r.get('recommended_title') or r.get('recommended') or '')
            self.toast.show_toast(
                (f'Рабочий способ: {rec}' if self.lang == 'ru' else f'Working method: {rec}'),
                'info',
            )

        self._run_async('his', lambda: self.api.hisense_install_plan(ip), done, 'Подбор способа установки')

    def his_scan(self):
        def done(r):
            devs = r.get('devices') or []
            self._his_found_devices = devs
            self.his_found_combo.blockSignals(True)
            self.his_found_combo.clear()
            for d in devs:
                self.his_found_combo.addItem(f"{d['name']} ({d['model']}) · {d['ip']}", d['ip'])
            self.his_found_combo.blockSignals(False)
            self.his_found_wrap.setVisible(bool(devs))
            if devs:
                self.his_ip.setText(devs[0]['ip'])
                self.toast.show_toast(
                    f'Найдено Hisense VIDAA: {len(devs)}' if self.lang == 'ru' else f'Found {len(devs)} VIDAA TV(s)',
                    'info',
                )
            else:
                self.toast.show_toast(
                    'Hisense VIDAA по SSDP не ответил — введите IP вручную.' if self.lang == 'ru' else 'No VIDAA TV answered SSDP — enter IP manually.',
                    'warn',
                )
        self._run_async('his', self.api.discover_hisense, done, 'Поиск Hisense VIDAA')

    def his_start_pairing(self):
        ip = self.his_ip.text().strip()
        prof = self.his_profile_combo.currentData() or 'auto'
        def done(r):
            if r.get('ok'):
                if r.get('status') == 'paired':
                    self.his_pin_wrap.setVisible(False)
                    self._refresh_hisense_status_ui()
                    self.toast.show_toast('Hisense VIDAA сопряжён!' if self.lang == 'ru' else 'Hisense paired!', 'info')
                else:
                    self._his_pairing_id = r.get('pairing_id', '')
                    self.his_pin_wrap.setVisible(True)
                    self.his_pin_input.clear()
                    self.his_pin_input.setFocus()
                    self.toast.show_toast(
                        'Введите 4-значный PIN с экрана телевизора' if self.lang == 'ru' else 'Enter 4-digit PIN from TV screen',
                        'info',
                    )
        self._run_async('his', lambda: self.api.start_hisense_pairing(ip, prof), done, 'Запрос PIN Hisense')

    def his_confirm_pin(self):
        pin = self.his_pin_input.text().strip()
        pid = self._his_pairing_id
        def done(r):
            if r.get('ok'):
                self.his_pin_wrap.setVisible(False)
                self._his_pairing_id = ''
                self._refresh_hisense_status_ui()
                self.toast.show_toast('Hisense VIDAA успешно подключён!' if self.lang == 'ru' else 'Hisense VIDAA paired!', 'info')
        self._run_async('his', lambda: self.api.confirm_hisense_pairing(pid, pin), done, 'Подтверждение PIN')

    def his_cancel_pin(self):
        pid = self._his_pairing_id
        self._his_pairing_id = ''
        self.his_pin_wrap.setVisible(False)
        self.api.cancel_hisense_pairing(pid)

    def his_forget_pairing(self):
        ip = self.his_ip.text().strip()
        self.api.forget_hisense_pairing(ip)
        self._refresh_hisense_status_ui()
        self.toast.show_toast('Сессия Hisense удалена' if self.lang == 'ru' else 'Hisense pairing cleared', 'info')

    def _his_report_install(self, app_label, r):
        self._refresh_hisense_status_ui()
        if not isinstance(r, dict):
            return
        for w in (r.get('warnings') or []):
            self.log('[!] ' + w, 'bad')
        if r.get('guidance'):
            self.log('[HIS] ' + str(r.get('guidance')), 'info' if r.get('confirmed') else 'warn')
            self.his_plan_lbl.setText(str(r.get('guidance')))
            self.his_plan_lbl.setVisible(True)
        if not r.get('ok'):
            return
        if r.get('mode') == 'tv_flash':
            msg = (
                ('Установщик открыт в браузере ТВ!' if self.lang == 'ru' else 'Installer opened in TV Browser!')
                if r.get('launched')
                else (('Откройте в браузере ТВ: ' if self.lang == 'ru' else 'Open in TV Browser: ') + str(r.get('portal_url', '')))
            )
            self.toast.show_toast(msg, 'info')
            return
        if r.get('status') == 'sent_unconfirmed':
            if r.get('browser_opened'):
                self.toast.show_toast(
                    f'{app_label}: открыто через браузер ТВ (плитка не подтверждена)'
                    if self.lang == 'ru' else f'{app_label}: opened in TV Browser (tile unconfirmed)',
                    'info',
                )
            else:
                self.toast.show_toast(
                    f'{app_label}: команда отправлена, но ТВ не добавил плитку — откройте установщик на ТВ'
                    if self.lang == 'ru' else f'{app_label}: sent, but TV did not confirm tile — open TV Installer',
                    'warn',
                )
            return
        self.toast.show_toast(
            f'{app_label} установлен на Hisense!' if self.lang == 'ru' else f'{app_label} installed on Hisense!',
            'info',
        )

    def _his_report_launch(self, r):
        self._refresh_hisense_status_ui()
        if isinstance(r, dict) and r.get('ok') and r.get('browser_opened'):
            self.toast.show_toast(
                'Открыто в браузере ТВ!' if self.lang == 'ru' else 'Opened in TV Browser!',
                'info',
            )

    def his_install_belet(self):
        ip = self.his_ip.text().strip()
        mode = self.his_belet_mode_combo.currentData() or 'lan_server'
        url = self.his_belet_url.text().strip() or 'https://belet.tm/'
        self._run_async(
            'his',
            lambda: self.api.install_hisense_belet(ip, mode=mode, target_url=url, launch=True),
            lambda r: self._his_report_install('Belet', r),
            'Установка Belet',
        )

    def his_launch_belet(self):
        ip = self.his_ip.text().strip()
        mode = self.his_belet_mode_combo.currentData() or 'lan_server'
        url = self.his_belet_url.text().strip() or 'https://belet.tm/'
        self._run_async('his', lambda: self.api.launch_hisense_belet(ip, mode=mode, target_url=url), self._his_report_launch)

    def his_install_alemtv(self):
        ip = self.his_ip.text().strip()
        portal = self._selected_his_alem_portal()
        mode = self.his_alem_mode_combo.currentData() or 'lan_server'
        self._run_async(
            'his',
            lambda: self.api.install_hisense_alemtv(ip, target_url=portal, mode=mode, launch=True),
            lambda r: self._his_report_install('Alem TV', r),
            'Установка Alem TV',
        )

    def his_launch_alemtv(self):
        ip = self.his_ip.text().strip()
        portal = self._selected_his_alem_portal()
        mode = self.his_alem_mode_combo.currentData() or 'lan_server'
        self._run_async('his', lambda: self.api.launch_hisense_alemtv(ip, target_url=portal, mode=mode), self._his_report_launch)

    def his_install_callback(self):
        ip = self.his_ip.text().strip()
        mode = self.his_cb_mode_combo.currentData() or 'data_url'
        c_url = self.his_cb_custom_url.text().strip()
        self._run_async(
            'his',
            lambda: self.api.install_hisense_callback(ip, mode=mode, custom_url=c_url, launch=True),
            lambda r: self._his_report_install('MSB Callback', r),
            'Установка MSB Callback',
        )

    def his_launch_callback(self):
        ip = self.his_ip.text().strip()
        mode = self.his_cb_mode_combo.currentData() or 'data_url'
        c_url = self.his_cb_custom_url.text().strip()
        self._run_async('his', lambda: self.api.launch_hisense_callback(ip, mode=mode, custom_url=c_url), self._his_report_launch)

    def his_install_custom(self):
        ip = self.his_ip.text().strip()
        app_id = self.his_custom_id.text().strip()
        title = self.his_custom_title.text().strip()
        url = self.his_custom_url.text().strip()
        icon = self.his_custom_icon.text().strip()
        self._run_async(
            'his',
            lambda: self.api.install_hisense_custom_app(ip, app_id=app_id, title=title, url=url, icon_url=icon, launch=True),
            lambda r: self._his_report_install(title or 'App', r),
            'Установка приложения',
        )

    def his_launch_custom(self):
        ip = self.his_ip.text().strip()
        app_id = self.his_custom_id.text().strip()
        title = self.his_custom_title.text().strip()
        url = self.his_custom_url.text().strip()
        self._run_async('his', lambda: self.api.launch_hisense_app(ip, app_id=app_id, title=title, url=url), self._his_report_launch)

    def his_list_apps(self):
        ip = self.his_ip.text().strip()
        def done(r):
            apps = r.get('apps') or []
            self.his_apps_combo.clear()
            for a in apps:
                self.his_apps_combo.addItem(f"{a.get('name') or a.get('appId')} ({a.get('appId')})", a)
            if r.get('ok'):
                self.toast.show_toast(
                    f'Загружено приложений: {len(apps)}' if self.lang == 'ru' else f'Loaded {len(apps)} apps',
                    'info',
                )
        self._run_async('his', lambda: self.api.list_hisense_apps(ip), done, 'Список приложений Hisense')

    def his_launch_selected_app(self):
        data = self.his_apps_combo.currentData()
        if not isinstance(data, dict):
            return
        ip = self.his_ip.text().strip()
        self._run_async(
            'his',
            lambda: self.api.launch_hisense_app(ip, app_id=data.get('appId', ''), title=data.get('name', ''), url=data.get('url', '')),
            self._his_report_launch,
        )

    def his_start_portal(self, vidaahub=False):
        ip = self.his_ip.text().strip()
        portal = self._selected_his_alem_portal()
        def done(r):
            self._refresh_hisense_status_ui()
            for w in (r.get('warnings') or []):
                self.log('[!] ' + w, 'bad')
            if r.get('ok'):
                shown = (
                    r.get('vidaahub_url') if r.get('vidaahub_running')
                    else (r.get('short_url') or r.get('url', ''))
                )
                self.toast.show_toast('Портал Hisense запущен: ' + str(shown), 'info')
        self._run_async('his', lambda: self.api.start_hisense_portal_server(ip, start_vidaahub=vidaahub, alem_portal=portal), done, 'Запуск установщика VIDAA')

    def his_open_portal_on_tv(self):
        ip = self.his_ip.text().strip()
        portal = self._selected_his_alem_portal()
        def done(r):
            self._refresh_hisense_status_ui()
            for w in (r.get('warnings') or []):
                self.log('[!] ' + w, 'bad')
            if r.get('ok'):
                msg = (
                    'Установщик открыт на ТВ!' if r.get('launched')
                    else ('Откройте в браузере ТВ: ' + str(r.get('short_url') or r.get('portal_url', '')))
                )
                self.toast.show_toast(msg, 'info')
        self._run_async('his', lambda: self.api.open_hisense_portal_on_tv(ip, alem_portal=portal), done, 'Открытие на ТВ')

    def his_diagnose_portal(self):
        ip = self.his_ip.text().strip()
        def done(r):
            self._refresh_hisense_status_ui()
            if isinstance(r, dict):
                issues = r.get('issues') or []
                if issues:
                    self.toast.show_toast(issues[0], 'warn')
                else:
                    urls = ' · '.join(r.get('urls') or [])
                    self.toast.show_toast(
                        ('Портал готов: ' + urls) if self.lang == 'ru' else ('Portal ready: ' + urls),
                        'info',
                    )
        self._run_async('his', lambda: self.api.diagnose_hisense_connection(ip), done, 'Диагностика сети Hisense')

    def his_stop_portal(self):
        self.api.stop_hisense_portal_server()
        self._refresh_hisense_status_ui()
        self.toast.show_toast('Сервер Hisense остановлен' if self.lang == 'ru' else 'Hisense server stopped', 'info')

    def his_send_key(self, key):
        ip = self.his_ip.text().strip()
        self._run_async('his', lambda: self.api.hisense_send_key(ip, key))

    def connect_vpn(self):
        profile = self.profile_combo.currentText()
        if not profile:
            self.toast.show_toast('Choose a Conf profile (.ovpn) first.', 'warn')
            return
        info = self.api.inspect_profile(profile)
        need_auth = bool(info.get('needs_auth'))
        need_ask = bool(info.get('needs_askpass'))
        self.vpn_auth_user_wrap.setVisible(need_auth)
        self.vpn_auth_key_wrap.setVisible(need_ask)
        self.vpn_auth_box.setVisible(need_auth or need_ask)

        username = self.vpn_user.text().strip()
        password = self.vpn_pass.text()
        key_passphrase = self.vpn_key_pass.text()

        missing_auth = need_auth and (not username or not password)
        missing_key = need_ask and not key_passphrase
        if missing_auth or missing_key:
            dlg = ConfAuthDialog(
                self,
                title=self.t('vpn_auth_dialog_title'),
                hint=self.t('vpn_auth_dialog_hint'),
                needs_auth=need_auth,
                needs_askpass=need_ask,
                user_label=self.t('lbl_vpn_user'),
                pass_label=self.t('lbl_vpn_pass'),
                key_label=self.t('lbl_vpn_key_pass'),
                initial_user=username,
                initial_pass=password,
                initial_key=key_passphrase,
                ok_text=self.t('confirm_ok'),
                cancel_text=self.t('confirm_cancel'),
            )
            if dlg.exec_() != ConfAuthDialog.Accepted:
                return
            username, password, key_passphrase = dlg.values()
            if need_auth:
                self.vpn_user.setText(username)
                self.vpn_pass.setText(password)
            if need_ask:
                self.vpn_key_pass.setText(key_passphrase)
            if (need_auth and (not username or not password)) or (need_ask and not key_passphrase):
                self.toast.show_toast(
                    'Заполните обязательные поля пароля.' if self.lang == 'ru' else 'Fill in the required credential fields.',
                    'warn',
                )
                return

        if not self._collect_and_validate_dns(persist=True):
            return
        self.log(f'$ start conf --config {profile}')

        def done(r):
            if r.get('needs_auth') or r.get('needs_askpass'):
                self.vpn_auth_user_wrap.setVisible(bool(r.get('needs_auth')))
                self.vpn_auth_key_wrap.setVisible(bool(r.get('needs_askpass')))
                self.vpn_auth_box.setVisible(True)
            elif r.get('ok'):
                self.toast.show_toast('Conf engine started in background.', 'info')

        self._run_async('net', lambda: self.api.connect_vpn(profile, username, password, key_passphrase), done)

    # ------------------------------------------------------------------
    # Built-in Happ / Xray-core + sing-box Actions
    # ------------------------------------------------------------------
    @staticmethod
    def _fmt_bytes(num):
        try:
            n = float(num)
        except (TypeError, ValueError):
            return ''
        for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
            if n < 1024.0:
                return f'{n:.1f} {unit}' if unit != 'B' else f'{int(n)} B'
            n /= 1024.0
        return f'{n:.1f} PB'

    def _render_happ_state(self, state):
        if not isinstance(state, dict) or not hasattr(self, 'happ_sub_combo'):
            return
        self._happ_state = state
        subs = state.get('subscriptions') or []
        active_sub_id = state.get('active_sub_id')
        active_node_id = state.get('active_node_id')

        self.happ_sub_combo.blockSignals(True)
        self.happ_sub_combo.clear()
        for s in subs:
            cnt = len(s.get('nodes') or [])
            self.happ_sub_combo.addItem(f"{s.get('title', 'Sub')} ({cnt})", s.get('id'))
        if active_sub_id:
            sidx = self.happ_sub_combo.findData(active_sub_id)
            if sidx >= 0:
                self.happ_sub_combo.setCurrentIndex(sidx)
        self.happ_sub_combo.blockSignals(False)

        active_sub = next((s for s in subs if s.get('id') == active_sub_id), subs[0] if subs else None)
        if active_sub:
            meta = active_sub.get('meta') or {}
            parts = []
            uinfo = meta.get('userinfo') or {}
            if uinfo.get('summary'):
                parts.append(uinfo['summary'])
            ann = meta.get('announce')
            if ann:
                parts.append(str(ann)[:90])
            self.happ_sub_info.setText(
                ' · '.join(parts) if parts else (active_sub.get('title') or 'Local import')
            )
            self.happ_sub_info.setVisible(True)
        else:
            self.happ_sub_info.setText(
                'Нет подписок — вставьте ссылку выше.' if self.lang == 'ru' else 'No subscriptions yet — paste a link above.'
            )
            self.happ_sub_info.setVisible(True)

        self.happ_node_list.blockSignals(True)
        self.happ_node_list.clear()
        nodes = (active_sub.get('nodes') or []) if active_sub else []
        for n in nodes:
            sel = n.get('id') == active_node_id
            proto = str(n.get('protocol', '')).upper()
            summary = str(n.get('summary') or proto)
            lat = n.get('latency_ms')
            if isinstance(lat, (int, float)) and lat > 0:
                lat_tag = f'  ·  {int(lat)} ms'
                color = '#5ef2a0' if lat < 130 else ('#ffd166' if lat < 260 else '#ff9e66')
            elif lat == -1:
                lat_tag = '  ·  timeout'
                color = '#ff8292'
            else:
                lat_tag = ''
                color = '#d9ebf5'
            mark = '✓ ' if sel else '   '
            item = QListWidgetItem(f"{mark}{n.get('name', 'Node')}  [{summary}]{lat_tag}")
            item.setData(Qt.UserRole, (active_sub['id'], n['id']))
            item.setForeground(QColor('#72ffab' if sel else color))
            self.happ_node_list.addItem(item)
            if sel:
                self.happ_node_list.setCurrentItem(item)
        self.happ_node_list.blockSignals(False)

        cfg = state.get('settings') or {}
        for combo, key in ((self.happ_mode_combo, 'mode'), (self.happ_route_combo, 'routing_mode')):
            combo.blockSignals(True)
            idx = combo.findData(cfg.get(key))
            if idx >= 0:
                combo.setCurrentIndex(idx)
            combo.blockSignals(False)

        for sw, key, default in (
            (self.chk_happ_frag, 'fragment_enabled', False),
            (self.chk_happ_hwid, 'send_hwid', True),
            (self.chk_happ_sysproxy, 'system_proxy', True),
            (self.chk_happ_lan, 'allow_lan', False),
        ):
            sw.blockSignals(True)
            sw.setChecked(bool(cfg.get(key, default)))
            sw.blockSignals(False)

        lan_ips = state.get('lan_ips') or []
        hp = int(cfg.get('http_port') or 10809)
        sp = int(cfg.get('socks_port') or 10808)
        if cfg.get('allow_lan') and lan_ips:
            self.happ_lan_hint.setText(f"TV Proxy: http://{lan_ips[0]}:{hp}  ·  socks5://{lan_ips[0]}:{sp}")
            self.happ_lan_hint.setVisible(True)
        else:
            self.happ_lan_hint.setVisible(False)

        eng = state.get('engines') or {}
        x_ok = 'OK' if eng.get('xray_ready') else 'missing'
        s_ok = 'OK' if eng.get('singbox_ready') else 'missing'
        hd = eng.get('happ_desktop_path') or ''
        if hd:
            self.happ_desktop_lbl.setText(
                f"Xray: {x_ok} · sing-box: {s_ok} · Happ Desktop: {hd}"
            )
            self.btn_happ_desktop.setVisible(True)
        else:
            self.happ_desktop_lbl.setText(
                (f"Ядра: Xray ({x_ok}) + sing-box ({s_ok}) · Happ Desktop не установлен"
                 if self.lang == 'ru'
                 else f"Engines: Xray ({x_ok}) + sing-box ({s_ok}) · Happ Desktop not installed")
            )
            self.btn_happ_desktop.setVisible(bool(self._last_happ_crypt_uri))

    def happ_refresh_ui(self):
        try:
            st = self.api.happ_get_state()
        except Exception:
            return
        if st.get('ok'):
            self._render_happ_state(st)

    def happ_paste_input(self):
        cb = QApplication.clipboard()
        if cb is not None:
            txt = (cb.text() or '').strip()
            if txt:
                self.happ_input.setText(txt)
                self.happ_input.setFocus()

    def happ_import_clicked(self):
        raw = self.happ_input.text().strip()
        if not raw:
            self.toast.show_toast(
                'Вставьте ссылку подписки, happ:// или прокси-URI.'
                if self.lang == 'ru'
                else 'Paste a subscription URL, happ:// link, or proxy URI.',
                'warn',
            )
            return

        def done(r):
            if r.get('crypt_link'):
                self._last_happ_crypt_uri = raw
                self.btn_happ_desktop.setVisible(True)
                self.toast.show_toast(r.get('error', 'happ://crypt requires Happ Desktop.'), 'warn')
                return
            if r.get('ok'):
                self._last_happ_crypt_uri = ''
                self.happ_input.clear()
                self._render_happ_state(r)
                if r.get('routing_imported'):
                    self.toast.show_toast(
                        f"Правило маршрутизации сохранено: {r['routing_imported'].get('name', 'Custom')}"
                        if self.lang == 'ru'
                        else f"Routing rule saved: {r['routing_imported'].get('name', 'Custom')}",
                        'info',
                    )
                else:
                    sub = r.get('subscription') or {}
                    cnt = len(sub.get('nodes') or [])
                    self.toast.show_toast(
                        f"Импортировано: {sub.get('title', 'Sub')} ({cnt})"
                        if self.lang == 'ru'
                        else f"Imported: {sub.get('title', 'Sub')} ({cnt} nodes)",
                        'info',
                    )

        self._run_async('net', lambda: self.api.happ_import(raw), done, 'Импорт подписки')

    def happ_update_clicked(self):
        def done(r):
            if r.get('ok'):
                self._render_happ_state(r)
                self.toast.show_toast(
                    f"Обновлено подписок: {r.get('updated_count', 0)}"
                    if self.lang == 'ru'
                    else f"Updated subscriptions: {r.get('updated_count', 0)}",
                    'info',
                )

        self._run_async('net', lambda: self.api.happ_update_subscription(), done, 'Обновление подписок')

    def happ_delete_sub_clicked(self):
        sub_id = self.happ_sub_combo.currentData()
        if not sub_id:
            return
        title = self.happ_sub_combo.currentText()
        dlg = ConfirmDialog(
            self,
            'Удалить подписку?' if self.lang == 'ru' else 'Delete subscription?',
            title,
            self.t('confirm_ok'),
            self.t('confirm_cancel'),
            danger=True,
        )
        if dlg.exec_() != ConfirmDialog.Accepted:
            return

        def done(r):
            if r.get('ok'):
                self._render_happ_state(r)
                self.toast.show_toast('Подписка удалена.' if self.lang == 'ru' else 'Subscription removed.', 'info')

        self._run_async('net', lambda: self.api.happ_delete_subscription(sub_id), done)

    def _on_happ_sub_changed(self, _idx):
        sub_id = self.happ_sub_combo.currentData()
        if not sub_id:
            return
        subs = self._happ_state.get('subscriptions') or []
        sub = next((s for s in subs if s.get('id') == sub_id), None)
        if sub and sub.get('nodes'):
            first_node_id = sub['nodes'][0].get('id')
            res = self.api.happ_select_node(sub_id, first_node_id)
            if res.get('ok'):
                self._render_happ_state(res)

    def _on_happ_node_clicked(self, item):
        data = item.data(Qt.UserRole)
        if not data:
            return
        sub_id, node_id = data
        res = self.api.happ_select_node(sub_id, node_id)
        if res.get('ok'):
            self._render_happ_state(res)

    def happ_ping_clicked(self):
        sub_id = self.happ_sub_combo.currentData()

        def done(r):
            if r.get('ok'):
                self._render_happ_state(r)
                self.toast.show_toast('Пинг завершён.' if self.lang == 'ru' else 'Latency check finished.', 'info')

        self._run_async('net', lambda: self.api.happ_ping_nodes(sub_id), done, 'Проверка пинга')

    def happ_best_clicked(self):
        sub_id = self.happ_sub_combo.currentData()

        def done(r):
            if r.get('ok'):
                self._render_happ_state(r)
                best = r.get('fastest_node') or {}
                if best:
                    self.toast.show_toast(
                        f"Лучший: {best.get('name', '')} ({best.get('latency_ms')} ms)",
                        'info',
                    )
                else:
                    self.toast.show_toast('Нет доступных узлов.' if self.lang == 'ru' else 'No reachable nodes.', 'warn')

        self._run_async('net', lambda: self.api.happ_select_fastest(sub_id), done, 'Поиск быстрого узла')

    def happ_settings_changed(self):
        patch = {
            'mode': self.happ_mode_combo.currentData() or 'tun',
            'routing_mode': self.happ_route_combo.currentData() or 'bypass_lan_ru',
            'fragment_enabled': self.chk_happ_frag.isChecked(),
            'send_hwid': self.chk_happ_hwid.isChecked(),
            'system_proxy': self.chk_happ_sysproxy.isChecked(),
            'allow_lan': self.chk_happ_lan.isChecked(),
        }
        res = self.api.happ_update_settings(patch)
        if res.get('ok'):
            self._render_happ_state(res)

    def happ_connect_clicked(self):
        sub_id = self.happ_sub_combo.currentData()
        cur = self.happ_node_list.currentItem()
        node_id = cur.data(Qt.UserRole)[1] if (cur and cur.data(Qt.UserRole)) else None

        def done(r):
            if r.get('ok'):
                self.toast.show_toast(r.get('output', 'Started.'), 'info')

        self._run_async('net', lambda: self.api.happ_connect(sub_id, node_id), done, 'Запуск прокси/туннеля')

    def happ_open_desktop_clicked(self):
        uri = self._last_happ_crypt_uri or self.happ_input.text().strip()
        self._run_async(
            'net',
            lambda: self.api.happ_open_in_official(uri),
            lambda r: self.toast.show_toast(r.get('output', ''), 'info') if r.get('ok') else None,
        )

    def disconnect_vpn(self):
        self.log('$ disconnect conf engine + stop NEON sharing')
        self._run_async(
            'net',
            self.api.disconnect_vpn,
            lambda r: self.toast.show_toast('Conf disconnected.', 'info') if r.get('ok') else None,
        )

    def _apply_dns_ui_state(self, mode, primary, secondary, apply_uplink=False):
        mode = str(mode or 'auto').strip().lower()
        idx = self.dns_preset_combo.findData(mode)
        if idx < 0:
            idx = 0
            mode = 'auto'
        self.dns_preset_combo.blockSignals(True)
        self.dns_preset_combo.setCurrentIndex(idx)
        self.dns_preset_combo.blockSignals(False)

        self.dns_primary.blockSignals(True)
        self.dns_secondary.blockSignals(True)
        if mode == 'auto':
            self.dns_primary.setText('')
            self.dns_secondary.setText('')
            self.dns_primary.setEnabled(False)
            self.dns_secondary.setEnabled(False)
            self.dns_primary.setPlaceholderText(self.t('ph_dns_auto'))
            self.dns_secondary.setPlaceholderText(self.t('ph_dns_auto'))
        else:
            self.dns_primary.setText(str(primary or '').strip())
            self.dns_secondary.setText(str(secondary or '').strip())
            self.dns_primary.setEnabled(True)
            self.dns_secondary.setEnabled(True)
            self.dns_primary.setPlaceholderText(self.t('ph_dns_primary'))
            self.dns_secondary.setPlaceholderText(self.t('ph_dns_secondary'))
        self.dns_primary.blockSignals(False)
        self.dns_secondary.blockSignals(False)
        self.chk_dns_uplink.setChecked(bool(apply_uplink))
        self._sync_dns_status_label()

    def _sync_dns_status_label(self):
        mode = self.dns_preset_combo.currentData() or 'auto'
        p = self.dns_primary.text().strip()
        s = self.dns_secondary.text().strip()
        servers = [x for x in (p, s) if x]
        if mode == 'auto' or not servers:
            lbl_txt = 'Авто (Conf / DHCP)' if self.lang == 'ru' else 'Auto (Conf / DHCP)'
            self.dns_stat_val.setText(lbl_txt)
            self.dns_stat_val.setStyleSheet('color:#97ad9e;font-family:"Consolas",monospace;font-size:11px;font-weight:bold;')
            if hasattr(self, 'kpi_conf_dns'):
                self.kpi_conf_dns.set_data('Авто' if self.lang == 'ru' else 'Auto', '#edf5fa', 'DHCP / Conf')
        else:
            up_tag = ' + Uplink' if self.chk_dns_uplink.isChecked() else ''
            dns_txt = f"{', '.join(servers)}{up_tag}"
            self.dns_stat_val.setText(dns_txt)
            self.dns_stat_val.setStyleSheet('color:#5ef2a0;font-family:"Consolas",monospace;font-size:11px;font-weight:bold;')
            if hasattr(self, 'kpi_conf_dns'):
                self.kpi_conf_dns.set_data(servers[0], '#5ef2a0', dns_txt)

    def _on_dns_preset_changed(self):
        mode = self.dns_preset_combo.currentData() or 'auto'
        preset = DNS_PRESETS.get(mode)
        if mode == 'auto':
            self._apply_dns_ui_state('auto', '', '', self.chk_dns_uplink.isChecked())
            return
        if preset and preset.get('servers'):
            sv = preset['servers']
            self._apply_dns_ui_state(
                mode,
                sv[0],
                sv[1] if len(sv) > 1 else '',
                self.chk_dns_uplink.isChecked(),
            )
            return
        # Custom mode: keep existing values if any, enable inputs
        self._apply_dns_ui_state(
            'custom',
            self.dns_primary.text().strip(),
            self.dns_secondary.text().strip(),
            self.chk_dns_uplink.isChecked(),
        )
        self.dns_primary.setFocus()

    def _on_dns_text_edited(self):
        p = self.dns_primary.text().strip()
        s = self.dns_secondary.text().strip()
        matched_mode = 'custom'
        if p:
            pair = [x for x in (p, s) if x]
            for pid, pr in DNS_PRESETS.items():
                if pid not in ('auto', 'custom') and pr.get('servers') == pair:
                    matched_mode = pid
                    break
        idx = self.dns_preset_combo.findData(matched_mode)
        if idx >= 0 and self.dns_preset_combo.currentIndex() != idx:
            self.dns_preset_combo.blockSignals(True)
            self.dns_preset_combo.setCurrentIndex(idx)
            self.dns_preset_combo.blockSignals(False)
        self._sync_dns_status_label()

    def _collect_and_validate_dns(self, persist=False):
        mode = self.dns_preset_combo.currentData() or 'auto'
        p = self.dns_primary.text().strip()
        s = self.dns_secondary.text().strip()
        uplink = self.chk_dns_uplink.isChecked()
        res = self.api.validate_dns_config(mode, p, s, uplink)
        if not res.get('ok'):
            self.toast.show_toast(res.get('error') or 'Invalid DNS configuration.', 'warn')
            return None
        if persist:
            self.api.save_settings({
                'dns_mode': res['mode'],
                'dns_primary': res['primary'],
                'dns_secondary': res['secondary'],
                'dns_apply_uplink': res['apply_uplink'],
            })
            self.settings.update({
                'dns_mode': res['mode'],
                'dns_primary': res['primary'],
                'dns_secondary': res['secondary'],
                'dns_apply_uplink': res['apply_uplink'],
            })
        return res

    def apply_dns(self):
        cfg = self._collect_and_validate_dns(persist=False)
        if not cfg:
            return
        desc = ', '.join(cfg['servers']) if cfg['servers'] else 'Auto (DHCP)'
        self.log(f"$ apply sharing DNS ({cfg['mode']}): {desc}")

        def done(r):
            if r.get('ok'):
                self._apply_dns_ui_state(
                    r.get('dns_mode', r.get('mode', cfg['mode'])),
                    r.get('dns_primary', r.get('primary', cfg['primary'])),
                    r.get('dns_secondary', r.get('secondary', cfg['secondary'])),
                    r.get('apply_uplink', cfg['apply_uplink']),
                )
                self.toast.show_toast(
                    (f'DNS применён: {desc}' if self.lang == 'ru' else f'DNS applied: {desc}')
                    if cfg['servers']
                    else ('DNS сброшен на Авто (DHCP).' if self.lang == 'ru' else 'DNS reset to Auto (DHCP).'),
                    'info',
                )

        self._run_async(
            'net',
            lambda: self.api.apply_sharing_dns(cfg['mode'], cfg['primary'], cfg['secondary'], cfg['apply_uplink']),
            done,
        )

    def reset_dns(self):
        self.log('$ reset sharing DNS -> Auto (DHCP)')

        def done(r):
            if r.get('ok'):
                self._apply_dns_ui_state('auto', '', '', False)
                self.toast.show_toast(
                    'DNS сброшен на Авто (от Conf / DHCP).' if self.lang == 'ru' else 'DNS reset to Auto (Conf / DHCP).',
                    'info',
                )

        self._run_async('net', self.api.reset_sharing_dns, done)

    def start_ethernet_share(self):
        if not self._collect_and_validate_dns(persist=True):
            return
        eth_name = self.eth_combo.currentData() or ''
        disp = eth_name or ('auto-detected physical Ethernet' if self.lang == 'en' else 'физический Ethernet')
        body = (
            f'Share the active Conf connection out through "{disp}"?\n\n'
            'Windows ICS will assign 192.168.137.1 on Ethernet and route plugged-in TV/device traffic (DHCP) through Conf.'
            if self.lang == 'en'
            else f'Раздавать активное подключение Conf через кабель Ethernet («{disp}»)?\n\n'
            'Windows ICS назначит адрес 192.168.137.1 на Ethernet-порт и направит трафик подключённого ТВ/устройства (DHCP) через Conf.'
        )
        dlg = ConfirmDialog(
            self,
            'Start Ethernet Conf Sharing' if self.lang == 'en' else 'Раздача Conf по Ethernet',
            body,
            self.t('confirm_ok'),
            self.t('confirm_cancel'),
        )
        if dlg.exec_() != ConfirmDialog.Accepted:
            return
        self.log(f'$ enable Ethernet ICS: Conf -> {disp}')

        def done(r):
            if r.get('ok'):
                eth_used = r.get('ethernet_adapter') or disp
                self._update_sam_host_ip_label()
                self.toast.show_toast(
                    f'Conf shared via Ethernet ({eth_used}) · 192.168.137.1'
                    if self.lang == 'en'
                    else f'Conf раздаётся по Ethernet ({eth_used}) · 192.168.137.1',
                    'info',
                )
            elif r.get('error'):
                self.refresh_adapters()

        self._run_async('net', lambda: self.api.start_vpn_ethernet(eth_name or None), done)

    def start_direct_ethernet_share(self):
        if not self._collect_and_validate_dns(persist=True):
            return
        eth_name = self.eth_combo.currentData() or ''
        body = ('Share the regular internet connection over Ethernet without NEON VPN? '
                'Traffic is not protected by NEON VPN. Stop other sharing first. '
                'Other VPN software may affect routing.' if self.lang == 'en' else
                'Раздать обычный интернет по Ethernet без VPN NEON? '
                'Трафик не защищён VPN NEON. Сначала остановите другую раздачу. '
                'Другие VPN могут влиять на маршрутизацию.')
        dlg = ConfirmDialog(self, 'Direct Ethernet' if self.lang == 'en' else 'Ethernet без VPN',
                            body, self.t('confirm_ok'), self.t('confirm_cancel'))
        if dlg.exec_() != ConfirmDialog.Accepted:
            return
        self.log('$ enable direct Ethernet ICS (no NEON VPN)')
        def done(r):
            if r.get('ok'):
                self._update_sam_host_ip_label()
                self.toast.show_toast('Ethernet: no NEON VPN' if self.lang == 'en' else 'Ethernet: без VPN NEON', 'info')
            elif r.get('error'):
                self.refresh_adapters()
        self._run_async('net', lambda: self.api.start_direct_ethernet(eth_name or None), done)

    def stop_ethernet_share(self):
        self.log('$ stop Ethernet Conf ICS sharing')
        self._run_async(
            'net',
            self.api.stop_vpn_ethernet,
            lambda r: self.toast.show_toast(
                ('Stop failed: ' + r['error']) if r.get('error') else
                ('Ethernet stopped (combined mode stops both outputs).' if self.lang == 'en' else 'Ethernet остановлен (в совместном режиме — оба выхода).'),
                'warn' if r.get('error') else 'info',
            ),
        )

    def start_combined_share(self, use_vpn):
        if not self._collect_and_validate_dns(persist=True):
            return
        ssid, password = self.hs_ssid.text().strip(), self.hs_pass.text()
        eth = self.eth_combo.currentData() or None
        body = ('Share over Ethernet and Wi-Fi together? Requires Hosted Network support. '
                + ('Traffic should use NEON VPN; verify IP and DNS on BOTH devices. This is not a guaranteed kill switch.'
                   if use_vpn else 'Traffic is NOT protected by NEON VPN. Other VPN software may affect routing.')
                if self.lang == 'en' else
                'Раздать интернет одновременно по Ethernet и Wi-Fi? Требуется поддержка Hosted Network. '
                + ('Трафик должен идти через VPN NEON: проверьте IP и DNS на ОБОИХ устройствах. Это не гарантированный kill switch.'
                   if use_vpn else 'Трафик НЕ защищён VPN NEON. Другие VPN могут влиять на маршрутизацию.'))
        dlg = ConfirmDialog(self, 'Ethernet + Wi-Fi', body, self.t('confirm_ok'), self.t('confirm_cancel'))
        if dlg.exec_() != ConfirmDialog.Accepted:
            return
        self.log('$ start combined Ethernet + hotspot (' + ('Conf' if use_vpn else 'direct') + ')')
        def done(result):
            if result.get('ok'):
                self.toast.show_toast('Ethernet + Wi-Fi: check both clients' if self.lang == 'en' else 'Ethernet + Wi-Fi: проверьте оба устройства', 'info')
            else:
                self.refresh_adapters()
        self._run_async('net', lambda: self.api.start_combined_sharing(ssid, password, eth, use_vpn), done)

    def start_hotspot(self):
        if not self._collect_and_validate_dns(persist=True):
            return
        ssid = self.hs_ssid.text().strip()
        password = self.hs_pass.text()
        if len(password) < 8:
            self.toast.show_toast('Hotspot password must be at least 8 characters.', 'warn')
            return
        body = (
            f'Start Wi-Fi hotspot "{ssid}" and route traffic through the active Conf channel?'
            if self.lang == 'en'
            else f'Запустить Wi-Fi точку доступа «{ssid}» и направить трафик через модуль Conf?'
        )
        dlg = ConfirmDialog(
            self,
            'Start Conf Hotspot' if self.lang == 'en' else 'Запуск Conf-точки',
            body,
            self.t('confirm_ok'),
            self.t('confirm_cancel'),
        )
        if dlg.exec_() != ConfirmDialog.Accepted:
            return
        self.log(f'$ start hotspot "{ssid}" -> Conf ICS')

        def done(r):
            if r.get('ok'):
                self.toast.show_toast(f'Hotspot "{ssid}" active. Verify client IP.', 'info')
            elif r.get('hotspot_started'):
                self.refresh_adapters()
                self.toast.show_toast('Hotspot started; select adapters manually below.', 'warn')

        self._run_async('net', lambda: self.api.start_vpn_hotspot(ssid, password), done)

    def stop_hotspot(self):
        self.log('$ stop Wi-Fi hotspot + NEON ICS route')
        self._run_async(
            'net',
            self.api.stop_vpn_hotspot,
            lambda r: self.toast.show_toast(('Stop failed: ' + r['error']) if r.get('error') else ('Hotspot stopped (combined mode stops both outputs).' if self.lang == 'en' else 'Точка остановлена (в совместном режиме — оба выхода).'), 'warn' if r.get('error') else 'info'),
        )

    def open_hotspot_settings(self):
        res = self.api.open_hotspot_settings()
        if res.get('error'):
            self.toast.show_toast(res['error'], 'error')
        elif res.get('output'):
            self.log(res['output'])

    def refresh_adapters(self):
        def done(r):
            adapters = r.get('adapters', [])
            self.adapter_map = {}
            labels = []
            for a in adapters:
                name = str(a.get('name', ''))
                dev = str(a.get('device', ''))
                cat = a.get('category') or self.api._classify_adapter(a)
                st = '[Connected]' if a.get('status') == 2 else '[Disconnected]'
                ics = ' [ICS]' if a.get('shared') else ''
                role = ' [VPN]' if cat == 'vpn' else (' [Uplink]' if a.get('has_default_gw') else '')
                disp = f'{name}  —  {dev}  {st}{role}{ics}' if dev and dev != name else f'{name}  {st}{role}{ics}'
                labels.append(disp)
                self.adapter_map[disp] = name

            self.pub_combo.clear()
            self.priv_combo.clear()
            self.pub_combo.addItems(labels)
            self.priv_combo.addItems(labels)

            prev_eth = self.eth_combo.currentData() or self.settings.get('ethernet_adapter', '')
            self.eth_combo.blockSignals(True)
            self.eth_combo.clear()
            self.eth_combo.addItem(
                'Автовыбор (физический Ethernet)' if self.lang == 'ru' else 'Auto (Physical Ethernet)',
                '',
            )
            eth_items = []
            other_items = []
            for a in adapters:
                name = str(a.get('name', ''))
                dev = str(a.get('device', ''))
                cat = a.get('category') or self.api._classify_adapter(a)
                if cat in ('vpn', 'hotspot', 'wifi'):
                    continue
                is_uplink = bool(a.get('has_default_gw'))
                st = '[Connected]' if a.get('status') == 2 else '[Unplugged]'
                tag = ' [Internet Uplink]' if is_uplink else ''
                disp = f'{name} — {dev} {st}{tag}' if dev and dev != name else f'{name} {st}{tag}'
                entry = (a, name, disp, cat, is_uplink)
                if cat == 'ethernet' and not is_uplink:
                    eth_items.append(entry)
                else:
                    other_items.append(entry)
            eth_items.sort(key=lambda e: 0 if e[0].get('status') == 2 else 1)
            for _a, name, disp, _cat, _up in eth_items + other_items:
                self.eth_combo.addItem(disp, name)
            target_idx = 0
            valid_eth_names = {e[1] for e in eth_items}
            if prev_eth and prev_eth in valid_eth_names:
                idx = self.eth_combo.findData(prev_eth)
                if idx > 0:
                    target_idx = idx
            elif eth_items:
                idx = self.eth_combo.findData(eth_items[0][1])
                if idx > 0:
                    target_idx = idx
            self.eth_combo.setCurrentIndex(target_idx)
            self.eth_combo.blockSignals(False)

            best_pub = self.api._select_vpn_public_adapter(adapters)
            if best_pub:
                for i, a in enumerate(adapters):
                    if a.get('name') == best_pub.get('name'):
                        self.pub_combo.setCurrentIndex(i)
                        break
            for i, a in enumerate(adapters):
                txt = (str(a.get('name', '')) + ' ' + str(a.get('device', ''))).lower()
                if any(k in txt for k in (
                    'microsoft hosted network virtual adapter',
                    'wi-fi direct',
                    'hosted network',
                    'размещенной сети',
                    'размещённой сети',
                    'local area connection*',
                    'подключение по локальной сети*',
                )):
                    self.priv_combo.setCurrentIndex(i)
                    if a.get('status') == 2:
                        break

        self._run_async('net', self.api.network_connections, done)

    def share_vpn(self):
        if not self._collect_and_validate_dns(persist=True):
            return
        pub_disp = self.pub_combo.currentText()
        priv_disp = self.priv_combo.currentText()
        pub = self.adapter_map.get(pub_disp, pub_disp)
        priv = self.adapter_map.get(priv_disp, priv_disp)
        if not pub or not priv or pub == priv:
            self.toast.show_toast('Select two different adapters.', 'warn')
            return
        body = (
            f'Route ICS from "{pub}" to "{priv}"?'
            if self.lang == 'en'
            else f'Направить трафик ICS из «{pub}» → «{priv}»?'
        )
        dlg = ConfirmDialog(
            self,
            'ICS Routing' if self.lang == 'en' else 'Маршрутизация ICS',
            body,
            self.t('confirm_ok'),
            self.t('confirm_cancel'),
        )
        if dlg.exec_() == ConfirmDialog.Accepted:
            self._run_async(
                'net',
                lambda: self.api.set_sharing(pub, priv),
                lambda r: self.toast.show_toast('ICS route enabled.', 'info') if r.get('ok') else None,
            )

    def stop_sharing(self):
        body = (
            'Disable ALL active Windows Internet Connection Sharing on this PC?'
            if self.lang == 'en'
            else 'Отключить все активные общие подключения ICS на этом ПК?'
        )
        dlg = ConfirmDialog(
            self,
            'Disable All ICS' if self.lang == 'en' else 'Остановка ICS',
            body,
            self.t('confirm_ok'),
            self.t('confirm_cancel'),
            danger=True,
        )
        if dlg.exec_() == ConfirmDialog.Accepted:
            self._run_async(
                'net',
                self.api.stop_sharing,
                lambda r: self.toast.show_toast('All ICS sharing disabled.', 'info') if r.get('ok') else None,
            )

    # ------------------------------------------------------------------
    # Diagnostics Tab
    # ------------------------------------------------------------------
    def run_diagnostics(self):
        self._run_async('diag', self.api.system_diagnostics, self._render_diagnostics)

    def _render_diagnostics(self, diag):
        if not isinstance(diag, dict):
            return
        self._last_diag = diag
        os_info = diag.get('os', {})
        build = os_info.get('build', 0)
        os_label = os_info.get('label', 'Unknown')
        hs_engine = 'WinRT + HostedNet' if os_info.get('supports_winrt_hotspot') else 'Hosted Network'
        self.diag_os_card.set_data(os_label, '#5ef2a0', f'Build {build} · {hs_engine}')

        is_adm = bool(diag.get('is_admin'))
        self.diag_admin_card.set_data(
            'ELEVATED' if is_adm else 'STANDARD USER',
            '#5ef2a0' if is_adm else '#ffd166',
            'Full network control' if is_adm else 'Restart as Admin for ICS/Hotspot',
        )

        ovpn = diag.get('openvpn_path', '')
        xr = bool(diag.get('xray_path'))
        sb = bool(diag.get('singbox_path'))
        core_notes = []
        if xr:
            core_notes.append('Xray')
        if sb:
            core_notes.append('sing-box')
        detail_ovpn = ovpn or 'Install Conf runtime package once'
        if core_notes:
            detail_ovpn = f"{detail_ovpn} · Embedded: {' + '.join(core_notes)}"
        self.diag_ovpn_card.set_data(
            'INSTALLED' if (ovpn or core_notes) else 'NOT FOUND',
            '#5ef2a0' if (ovpn or core_notes) else '#ff8292',
            detail_ovpn,
        )

        hosted = diag.get('hosted_network_supported')
        if hosted is True:
            wifi_val, wifi_col = 'SUPPORTED (HostedNet)', '#5ef2a0'
        elif hosted is False and os_info.get('supports_winrt_hotspot'):
            wifi_val, wifi_col = 'WIN10/11 MOBILE HOTSPOT', '#5ef2a0'
        elif hosted is False:
            wifi_val, wifi_col = 'DRIVER UNSUPPORTED', '#ff8292'
        else:
            wifi_val, wifi_col = 'N/A ON THIS OS', '#9cb3a3'
        vpn_cnt = len(diag.get('vpn_adapters', []))
        ics_cnt = len(diag.get('active_ics', []))
        self.diag_wifi_card.set_data(wifi_val, wifi_col, f'Conf adapters: {vpn_cnt} · Active ICS: {ics_cnt}')

        adapters = diag.get('adapters', [])
        self.diag_table.setRowCount(len(adapters))
        for row, a in enumerate(adapters):
            name = str(a.get('name', ''))
            dev = str(a.get('device', ''))
            status = 'Connected' if a.get('status') == 2 else 'Disconnected'
            if a.get('shared'):
                stype = a.get('sharing_type')
                ics = 'Public (0)' if stype == 0 else ('Private (1)' if stype == 1 else 'Active')
            else:
                ics = 'Off'
            for col, val in enumerate((name, dev, status, ics)):
                item = QTableWidgetItem(val)
                if col == 2:
                    item.setForeground(QColor('#5ef2a0' if status == 'Connected' else '#7d9284'))
                elif col == 3 and ics != 'Off':
                    item.setForeground(QColor('#e4ff82'))
                self.diag_table.setItem(row, col, item)

    def copy_diag_report(self):
        diag = getattr(self, '_last_diag', None) or self.api.system_diagnostics()
        lines = [
            f"OS: {diag.get('os', {}).get('label')} (build {diag.get('os', {}).get('build')})",
            f"Admin: {diag.get('is_admin')}",
            f"Conf Engine: {diag.get('openvpn_path') or 'NOT FOUND'}",
            f"Hosted Network: {diag.get('hosted_network_supported')}",
            f"Active ICS: {diag.get('active_ics')}",
            f"Conf State: {diag.get('vpn_state')} | Hotspot: {diag.get('hotspot_active')} | Ethernet: {diag.get('ethernet_active')} ({diag.get('ethernet_adapter') or '-'})",
            f"DNS Config: {diag.get('dns_config')}",
            f"Log File: {diag.get('log_path')}",
        ]
        QApplication.clipboard().setText('\n'.join(lines))
        self.toast.show_toast('Diagnostic report copied to clipboard.', 'info')

    def open_data_folder(self):
        folder = os.path.dirname(self.api._log_path())
        os.makedirs(folder, exist_ok=True)
        if platform.system() == 'Windows':
            os.startfile(folder)
        else:
            self.toast.show_toast('Data folder: ' + folder, 'info')

    # ------------------------------------------------------------------
    # Clean Shutdown
    # ------------------------------------------------------------------
    def closeEvent(self, event):
        vpn_or_hs = (
            self.vpn_state in ('CONNECTED', 'CONNECTING')
            or getattr(self.api, 'hotspot_active', False)
            or getattr(self.api, 'ethernet_active', False)
        )
        if not self._force_exit and vpn_or_hs and self.tray is not None:
            body = (
                'Conf or network sharing (Hotspot/Ethernet) is currently active. Stop them and exit, or Cancel to keep running?'
                if self.lang == 'en'
                else 'Сейчас активен модуль Conf или раздача сети (точка/Ethernet). Остановить их и выйти?'
            )
            dlg = ConfirmDialog(
                self,
                'Active Conf Session' if self.lang == 'en' else 'Активный модуль Conf',
                body,
                'Stop & Exit' if self.lang == 'en' else 'Остановить и выйти',
                self.t('confirm_cancel'),
                danger=True,
            )
            if dlg.exec_() != ConfirmDialog.Accepted:
                event.ignore()
                return
        self._pump_timer.stop()
        self._cancel_boot_timers()
        self.backdrop._timer.stop()
        try:
            self.api.close()
        except Exception:
            pass
        if self.tray is not None:
            self.tray.hide()
        event.accept()


def main():
    _setup_windows_environment()
    app = QApplication(sys.argv)
    win = NeonWindow()
    win.show()
    sys.exit(app.exec_())


if __name__ == '__main__':
    main()
