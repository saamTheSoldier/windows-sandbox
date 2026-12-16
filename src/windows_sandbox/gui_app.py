"""Windows Sandbox control panel: a GNOME (GTK 4 / libadwaita) window over the
same operations as the winvm CLI.

Every action goes through ops.Sandbox, so the GUI has the same safety rules as
the CLI and MCP server: the same validation, the same refusals, and an explicit
confirmation dialog wherever the CLI asks for --yes or MCP asks for confirm.
Operations run one at a time on a worker thread; the window never blocks.
Text that comes from the guest is shown as plain text only.

Languages: English (default) and Persian (right-to-left). The header button
switches language; the choice is kept in ~/.config/windows-sandbox/gui.json.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import traceback
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from .errors import WinVMError  # noqa: E402
from .ops import Sandbox  # noqa: E402
from .rdp import RDP, client_path  # noqa: E402
from .security import SecurityError  # noqa: E402

APP_ID = "local.windows_sandbox.Panel"
POLL_S = 5
SETTINGS = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "windows-sandbox" / "gui.json"
LANGS = ("en", "fa")

# key: (English, Persian)
STRINGS: dict[str, tuple[str, str]] = {
    "refresh": ("Refresh", "تازه‌سازی"),
    "switch_lang": ("فارسی", "English"),
    "switch_lang_tip": ("نمایش به فارسی", "Show in English"),
    # status
    "g_status": ("Status", "وضعیت"),
    "vm": ("Virtual machine", "ماشین مجازی"),
    "host_mem": ("Laptop memory", "حافظه‌ی لپ‌تاپ"),
    "disk": ("Windows disk", "دیسک ویندوز"),
    "agent_ready": ("guest agent ready", "ایجنت مهمان آماده"),
    "booting": ("Windows is starting…", "ویندوز در حال بالا آمدن…"),
    "mem_line": ("{a} GB free of {t} GB · swap used {s} of {st} GB",
                 "{a} گیگابایت آزاد از {t} گیگابایت؛ سواپ پر: {s} از {st} گیگابایت"),
    "disk_line": ("{u} GB used of {v} GB", "{u} گیگابایت مصرف‌شده از {v} گیگابایت"),
    "st_running": ("Running", "روشن"), "st_shut off": ("Shut off", "خاموش"), "st_paused": ("Paused", "متوقف"),
    "st_crashed": ("Crashed", "از کار افتاده"), "st_pmsuspended": ("Suspended", "معلق"),
    "st_in shutdown": ("Shutting down", "در حال خاموش شدن"),
    # power
    "g_power": ("Power", "روشن و خاموش"),
    "g_power_d": ("“Show Windows” opens a fast Remote Desktop window and signs you in. “Console view” shows the "
                  "VM screen itself (boot and sign-in screens too) and is slower.",
                  "«نمایش ویندوز» یک پنجره‌ی سریع ریموت دسکتاپ باز می‌کند و خودش وارد می‌شود. «نمای کنسول» خود صفحه‌ی "
                  "ماشین مجازی را نشان می‌دهد (صفحه‌ی بوت و ورود هم) و کندتر است."),
    "start": ("Start", "روشن کردن"), "viewer": ("Show Windows", "نمایش ویندوز"),
    "console": ("Console view", "نمای کنسول"),
    "m_rdp": ("Opening the fast Remote Desktop window…", "پنجره‌ی سریع ریموت دسکتاپ باز می‌شود…"),
    "m_no_rdp": ("Fast window needs: sudo apt install freerdp3-sdl. Opening the console view.",
                 "برای پنجره‌ی سریع این لازم است: sudo apt install freerdp3-sdl. نمای کنسول باز می‌شود."),
    "login": ("Sign in", "ورود خودکار"), "shutdown": ("Shut down", "خاموش کردن"),
    "reboot": ("Restart", "راه‌اندازی دوباره"), "force_off": ("Force off", "خاموشی اجباری"),
    # access
    "g_access": ("Access", "دسترسی‌ها"),
    "g_access_d": ("While Internet, camera or microphone is on, every program in Windows "
                   "can use it. Sound output is always on and plays through the “Show Windows” window.",
                   "تا وقتی اینترنت، دوربین یا میکروفون روشن است، هر برنامه‌ای داخل ویندوز "
                   "به آن دسترسی دارد. صدای خروجی همیشه روشن است و از پنجره‌ی «نمایش ویندوز» پخش می‌شود."),
    "net": ("Internet", "اینترنت"),
    "net_d": ("Public Internet only; company network and the laptop stay blocked",
              "فقط اینترنت عمومی؛ شبکه‌ی شرکت و لپ‌تاپ همیشه بسته است"),
    "cam": ("Laptop camera", "دوربین لپ‌تاپ"),
    "cam_d": ("While on, Ubuntu cannot use the camera", "تا وقتی روشن است، اوبونتو به دوربین دسترسی ندارد"),
    "mic": ("Microphone", "میکروفون"),
    "mic_d": ("Changing it restarts Windows once", "تغییرش ویندوز را یک بار خاموش و روشن می‌کند"),
    "mic_pending": ("Takes effect the next time Windows starts", "تغییر در روشن شدن بعدی ویندوز اعمال می‌شود"),
    "clipboard": ("Clipboard sharing", "کلیپ‌بورد مشترک"),
    "clipboard_d": ("Copy and paste through Show Windows. Changing this reconnects Remote Desktop.",
                    "برای کپی و چسباندن از «نمایش ویندوز» استفاده کنید. تغییر کلید اتصال ریموت دسکتاپ را تازه می‌کند."),
    "clipboard_on": ("Clipboard sharing is on", "کلیپ‌بورد مشترک روشن است"),
    "clipboard_off": ("Clipboard sharing is off", "کلیپ‌بورد مشترک خاموش است"),
    # apps
    "g_apps": ("Programs", "برنامه‌ها"),
    "g_apps_d": ("Opens the program inside Windows (the user must be signed in).",
                 "برنامه داخل ویندوز باز می‌شود (کاربر باید وارد شده باشد)."),
    "program": ("Program", "برنامه"), "open": ("Open", "باز کن"),
    # files
    "g_files": ("Files", "فایل‌ها"),
    "g_files_d": ("Files move only through C:\\Sandbox in Windows. Never run a file from Windows on the laptop.",
                  "فایل‌ها فقط از پوشه‌ی C:\\Sandbox ویندوز رد و بدل می‌شوند. فایلی که از ویندوز می‌آید را روی لپ‌تاپ اجرا نکنید."),
    "upload": ("Send a file to Windows", "فرستادن فایل به ویندوز"), "upload_d": ("to C:\\Sandbox", "به C:\\Sandbox"),
    "choose": ("Choose file…", "انتخاب فایل…"),
    "download": ("Get a file from Windows (file name in C:\\Sandbox)", "گرفتن فایل از ویندوز (نام فایل در C:\\Sandbox)"),
    "get": ("Get", "بگیر"),
    "folders": ("Received files and screenshots", "پوشه‌ی فایل‌های گرفته‌شده و عکس‌ها"),
    "f_files": ("Files", "فایل‌ها"), "f_shots": ("Screenshots", "عکس‌ها"),
    "shot": ("Screenshot of Windows", "عکس از صفحه‌ی ویندوز"), "take": ("Take", "بگیر"),
    # recovery points
    "g_snap": ("Recovery points", "نقطه‌های بازگشت"),
    "g_snap_d": ("Create and restore only while Windows is shut off. Restoring erases every change made after that point.",
                 "ساختن و برگرداندن فقط وقتی ویندوز خاموش است. برگرداندن، تغییرات بعد از آن نقطه را پاک می‌کند."),
    "new_snap": ("New point name (English letters, digits, - _ .)", "نام نقطه‌ی جدید (حروف انگلیسی، عدد، - _ .)"),
    "create": ("Create", "بساز"), "restore": ("Restore", "برگرداندن"),
    # checks
    "g_checks": ("Checks", "بررسی و عیب‌یابی"),
    "health": ("Health", "سلامت"), "health_d": ("KVM, guest agent, SSH, automation", "KVM، ایجنت مهمان، SSH، اتوماسیون"),
    "diag": ("Full configuration check", "بررسی کامل تنظیمات"),
    "diag_d": ("Isolation, USB, sound, Secure Boot, TPM…", "ایزوله بودن، USB، صدا، Secure Boot، TPM و …"),
    "run": ("Run", "اجرا"),
    # plumbing
    "already": ("{x} is already running", "{x} همین الان در جریان است"),
    "failed": ("{x}: failed", "{x}: انجام نشد"), "refused": ("Refused: {e}", "رد شد: {e}"),
    "cancel": ("Cancel", "انصراف"), "close": ("Close", "بستن"),
    # actions and messages
    "a_refresh": ("Refreshing", "تازه‌سازی"),
    "a_start": ("Starting Windows", "روشن کردن ویندوز"),
    "m_started": ("Windows is up ({s} s)", "ویندوز روشن شد ({s} ثانیه)"),
    "m_already": ("Windows is already running", "ویندوز از قبل روشن است"),
    "m_start_first": ("Start Windows first", "اول ویندوز را روشن کنید"),
    "no_viewer": ("virt-viewer is not installed", "virt-viewer نصب نیست"),
    "no_viewer_d": ("The virt-viewer package is needed.", "بسته‌ی virt-viewer لازم است."),
    "m_viewer": ("Windows window opened", "پنجره‌ی ویندوز باز شد"),
    "a_login": ("Signing in", "ورود کاربر"),
    "m_signed_in": ("Signed in", "وارد شد"),
    "q_shutdown": ("Shut down Windows?", "ویندوز خاموش شود؟"),
    "q_shutdown_d": ("Open programs in Windows will close. Save your work first.",
                     "برنامه‌های باز داخل ویندوز بسته می‌شوند. کارهای ذخیره‌نشده را اول ذخیره کنید."),
    "a_shutdown": ("Shutting down Windows", "خاموش کردن ویندوز"), "m_off": ("Windows is off", "ویندوز خاموش شد"),
    "q_reboot": ("Restart Windows?", "ویندوز دوباره راه‌اندازی شود؟"),
    "q_reboot_d": ("The camera is detached first.", "دوربین قبلش جدا می‌شود."),
    "a_reboot": ("Restarting", "راه‌اندازی دوباره"), "m_reboot": ("Restarting Windows", "در حال راه‌اندازی دوباره"),
    "q_force": ("Force off?", "خاموشی اجباری؟"),
    "q_force_d": ("Like pulling the plug: unsaved work is lost and Windows may be damaged. Use it only when Windows "
                  "is stuck and “Shut down” does not work.",
                  "مثل کشیدن دوشاخه است: کارهای ذخیره‌نشده از بین می‌رود و ممکن است ویندوز آسیب ببیند. فقط وقتی "
                  "ویندوز گیر کرده و «خاموش کردن» جواب نمی‌دهد."),
    "a_force": ("Forcing off", "خاموشی اجباری"), "m_forced": ("Powered off", "خاموش شد"),
    "q_net": ("Connect Windows to the Internet?", "اینترنت ویندوز وصل شود؟"),
    "q_net_d": ("Windows reaches the public Internet only; the company network, VPN, Tailscale, Docker and the "
                "laptop itself stay blocked. Every program in Windows can go online.",
                "ویندوز فقط به اینترنت عمومی وصل می‌شود؛ شبکه‌ی شرکت، VPN، Tailscale، Docker و خود لپ‌تاپ همچنان "
                "بسته‌اند. هر برنامه‌ای داخل ویندوز می‌تواند به اینترنت وصل شود."),
    "connect": ("Connect", "وصل کن"),
    "a_online": ("Connecting the Internet", "وصل کردن اینترنت"), "m_online": ("Internet connected", "اینترنت وصل شد"),
    "a_offline": ("Disconnecting the Internet", "قطع اینترنت"), "m_offline": ("Internet disconnected", "اینترنت قطع شد"),
    "q_cam": ("Give the camera to Windows?", "دوربین به ویندوز داده شود؟"),
    "q_cam_d": ("While on, every program in Windows sees the camera and Ubuntu cannot use it. "
                "The camera light shows when it is on.",
                "تا وقتی روشن است، هر برنامه‌ای داخل ویندوز تصویر دوربین را می‌بیند و اوبونتو به "
                "دوربین دسترسی ندارد. چراغ دوربین روشن شدنش را نشان می‌دهد."),
    "give": ("Give", "بده"),
    "a_cam_on": ("Attaching the camera", "وصل کردن دوربین"), "m_cam_on": ("Camera attached to Windows", "دوربین به ویندوز وصل شد"),
    "a_cam_off": ("Detaching the camera", "جدا کردن دوربین"), "m_cam_off": ("Camera back on Ubuntu", "دوربین به اوبونتو برگشت"),
    "q_mic_on": ("Turn the microphone on?", "میکروفون روشن شود؟"),
    "q_mic_off": ("Turn the microphone off?", "میکروفون خاموش شود؟"),
    "q_mic_on_d": ("Every program in Windows hears the laptop microphone whenever the “Show "
                   "Windows” window is open.",
                   "هر برنامه‌ای داخل ویندوز صدای میکروفون لپ‌تاپ را می‌شنود، هر وقت پنجره‌ی "
                   "«نمایش ویندوز» باز باشد."),
    "q_mic_off_d": ("Windows will have no sound input at all.", "ویندوز دیگر هیچ ورودی صدایی نخواهد داشت."),
    "q_mic_restart": ("Windows shuts down cleanly and starts again for this change. Save your work first.",
                      "برای این تغییر ویندوز یک بار به‌صورت امن خاموش و دوباره روشن می‌شود. کارهای ذخیره‌نشده را اول ذخیره کنید."),
    "do_it": ("Do it", "انجام بده"),
    "a_mic_on": ("Microphone on", "روشن کردن میکروفون"), "a_mic_off": ("Microphone off", "خاموش کردن میکروفون"),
    "m_mic_on": ("Microphone is on", "میکروفون روشن شد"), "m_mic_off": ("Microphone is off", "میکروفون خاموش شد"),
    "a_launch": ("Opening {x}", "باز کردن {x}"), "m_launched": ("{x} opened", "{x} باز شد"),
    "pick_file": ("A file to send to Windows", "فایلی برای فرستادن به ویندوز"),
    "a_upload": ("Sending {x}", "فرستادن {x}"), "m_uploaded": ("In Windows: {x}", "در ویندوز: {x}"),
    "m_need_name": ("Type a file name", "نام فایل را بنویسید"),
    "a_download": ("Getting {x}", "گرفتن {x}"), "m_saved": ("Saved: {x}", "ذخیره شد: {x}"),
    "a_shot": ("Screenshot", "عکس از صفحه"), "m_shot": ("Screenshot saved", "عکس ذخیره شد"),
    "m_need_snap": ("Type a name, for example before-test", "یک نام بنویسید، مثلاً before-test"),
    "off_first": ("Shut Windows down first", "اول ویندوز را خاموش کنید"),
    "off_first_snap": ("Recovery points are created only while Windows is shut off.",
                       "نقطه‌ی بازگشت فقط وقتی ویندوز خاموش است ساخته می‌شود."),
    "off_first_restore": ("Restoring works only while Windows is shut off.",
                          "برگرداندن فقط وقتی ویندوز خاموش است انجام می‌شود."),
    "a_create": ("Creating {x}", "ساختن {x}"), "m_created": ("Recovery point {x} created", "نقطه‌ی بازگشت {x} ساخته شد"),
    "q_restore": ("Restore {x}?", "برگرداندن به {x}؟"),
    "q_restore_d": ("The Windows disk goes back to that moment and every later change (files, programs, settings) "
                    "is erased. This cannot be undone unless you create a new recovery point first.",
                    "دیسک ویندوز به همان لحظه برمی‌گردد و همه‌ی تغییرات بعد از آن (فایل‌ها، برنامه‌ها، تنظیمات) پاک "
                    "می‌شود. این کار برگشت‌پذیر نیست، مگر اینکه قبلش یک نقطه‌ی بازگشت تازه بسازید."),
    "a_restore": ("Restoring {x}", "برگرداندن {x}"), "m_restored": ("Back at {x}", "به {x} برگشت"),
    "a_health": ("Health check", "بررسی سلامت"),
    "h_agent": ("Guest agent (QGA)", "ایجنت مهمان (QGA)"),
    "h_gui": ("GUI automation (the user must be signed in)", "اتوماسیون گرافیکی (کاربر باید وارد شده باشد)"),
    "h_net": ("Network: {x}", "شبکه: {x}"), "h_os": ("System: {x}", "سیستم: {x}"),
    "healthy": ("Healthy", "سالم است"), "unhealthy": ("Something is wrong", "مشکلی هست"),
    "not_running": ("Windows is not running.", "ویندوز روشن نیست."),
    "a_diag": ("Full check", "بررسی کامل"),
    "diag_ok": ("Everything is correct", "همه چیز درست است"), "diag_bad": ("Some checks failed", "چند مورد درست نیست"),
    "snap_desc": ("created from the control panel", "created from the control panel"),
}

LAUNCHABLE = [("chrome", "Chrome"), ("firefox", "Firefox"), ("vscode", "VS Code"), ("notepad", "Notepad"),
              ("notepadpp", "Notepad++"), ("terminal", "Terminal"), ("explorer", "File Explorer"),
              ("nekobox", "NekoBox"), ("teams", "Microsoft Teams"), ("pwsh", "PowerShell 7"), ("taskmgr", "Task Manager"),
              ("procmon", "Process Monitor"), ("procexp", "Process Explorer"), ("tcpview", "TCPView")]


def load_lang() -> str:
    env = os.environ.get("WINVM_GUI_LANG")
    if env in LANGS:
        return env
    try:
        lang = json.loads(SETTINGS.read_text()).get("lang")
        return lang if lang in LANGS else "en"
    except (OSError, ValueError):
        return "en"


def save_lang(lang: str) -> None:
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    data = {}
    try:
        data = json.loads(SETTINGS.read_text())
    except (OSError, ValueError):
        pass
    data["lang"] = lang
    SETTINGS.write_text(json.dumps(data, indent=2) + "\n")


class Panel(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application, sb: Sandbox | None = None):
        self.lang = load_lang()
        Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL if self.lang == "fa" else Gtk.TextDirection.LTR)
        super().__init__(application=app, title="Windows Sandbox", default_width=580, default_height=820)
        self.sb = sb or Sandbox()
        self.running: set = set()
        self.active = 0
        self.group_locks: dict = {}
        self.last: dict = {}
        self._syncing = False
        self._closed = False
        self.connect("close-request", self._on_close)
        t = self.t

        self.toasts = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.spinner = Adw.Spinner(visible=False)
        header.pack_start(self.spinner)
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text=t("refresh"))
        refresh.connect("clicked", lambda *_: (self.refresh(), self.refresh_snapshots()))
        header.pack_end(refresh)
        lang_btn = Gtk.Button(label=t("switch_lang"), tooltip_text=t("switch_lang_tip"))
        lang_btn.connect("clicked", lambda *_: self.switch_lang())
        header.pack_end(lang_btn)
        view.add_top_bar(header)
        page = Adw.PreferencesPage()
        view.set_content(page)
        self.toasts.set_child(view)
        self.set_content(self.toasts)

        # ---------------------------------------------------------------- status
        g = Adw.PreferencesGroup(title=t("g_status"))
        self.row_state = Adw.ActionRow(title=t("vm"), subtitle="…")
        self.row_mem = Adw.ActionRow(title=t("host_mem"), subtitle="…")
        self.row_disk = Adw.ActionRow(title=t("disk"), subtitle="…")
        for r in (self.row_state, self.row_mem, self.row_disk):
            r.set_subtitle_selectable(True)
            g.add(r)
        page.add(g)

        # ---------------------------------------------------------------- power
        g = Adw.PreferencesGroup(title=t("g_power"), description=t("g_power_d"))
        box = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=3, min_children_per_line=3,
                          column_spacing=6, row_spacing=6, homogeneous=True)
        self.power_buttons = []
        # (label, handler, style, needs the VM running)
        for key, cb, style, need_run in [
            ("start", self.on_start, "suggested-action", False),
            ("viewer", self.on_viewer, "suggested-action", True),
            ("console", self.on_console, None, True),
            ("login", self.on_login, None, True),
            ("shutdown", self.on_shutdown, None, True),
            ("reboot", self.on_reboot, None, True),
            ("force_off", self.on_force_off, "destructive-action", True),
        ]:
            b = Gtk.Button(label=t(key))
            if style:
                b.add_css_class(style)
            b.connect("clicked", lambda _b, f=cb: f())
            box.append(b)
            self.power_buttons.append((b, need_run))
        g.add(box)
        page.add(g)

        # ---------------------------------------------------------------- access
        g = Adw.PreferencesGroup(title=t("g_access"), description=t("g_access_d"))
        self.sw_net = Adw.SwitchRow(title=t("net"), subtitle=t("net_d"))
        self.sw_cam = Adw.SwitchRow(title=t("cam"), subtitle=t("cam_d"))
        self.sw_mic = Adw.SwitchRow(title=t("mic"), subtitle=t("mic_d"))
        self.sw_clipboard = Adw.SwitchRow(title=t("clipboard"), subtitle=t("clipboard_d"), sensitive=False)
        for sw, f in ((self.sw_net, self.on_net), (self.sw_cam, self.on_cam), (self.sw_mic, self.on_mic),
                      (self.sw_clipboard, self.on_clipboard)):
            sw.connect("notify::active", lambda s, _p, f=f: None if self._syncing else f(s.get_active()))
            g.add(sw)
        page.add(g)

        # ---------------------------------------------------------------- apps
        g = Adw.PreferencesGroup(title=t("g_apps"), description=t("g_apps_d"))
        self.row_app = Adw.ComboRow(title=t("program"), model=Gtk.StringList.new([n for _, n in LAUNCHABLE]))
        b = Gtk.Button(label=t("open"), valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda *_: self.on_launch())
        self.row_app.add_suffix(b)
        g.add(self.row_app)
        page.add(g)

        # ---------------------------------------------------------------- files
        g = Adw.PreferencesGroup(title=t("g_files"), description=t("g_files_d"))
        r = Adw.ActionRow(title=t("upload"), subtitle=t("upload_d"))
        b = Gtk.Button(label=t("choose"), valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda *_: self.on_upload())
        r.add_suffix(b)
        g.add(r)
        self.row_dl = Adw.EntryRow(title=t("download"))
        b = Gtk.Button(label=t("get"), valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda *_: self.on_download())
        self.row_dl.add_suffix(b)
        g.add(self.row_dl)
        r = Adw.ActionRow(title=t("folders"))
        for key, d in (("f_files", self.sb.cfg.download_dir), ("f_shots", self.sb.cfg.screenshot_dir)):
            b = Gtk.Button(label=t(key), valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda _b, d=d: self.open_path(d))
            r.add_suffix(b)
        g.add(r)
        r = Adw.ActionRow(title=t("shot"))
        b = Gtk.Button(label=t("take"), valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda *_: self.on_screenshot())
        r.add_suffix(b)
        g.add(r)
        page.add(g)

        # ---------------------------------------------------------------- recovery points
        self.g_snap = Adw.PreferencesGroup(title=t("g_snap"), description=t("g_snap_d"))
        self.row_new = Adw.EntryRow(title=t("new_snap"))
        b = Gtk.Button(label=t("create"), valign=Gtk.Align.CENTER)
        b.connect("clicked", lambda *_: self.on_snapshot())
        self.row_new.add_suffix(b)
        self.g_snap.add(self.row_new)
        self.snap_rows: list = []
        page.add(self.g_snap)

        # ---------------------------------------------------------------- checks
        g = Adw.PreferencesGroup(title=t("g_checks"))
        for key, cb in (("health", self.on_health), ("diag", self.on_diagnose)):
            r = Adw.ActionRow(title=t(key), subtitle=t(key + "_d"))
            b = Gtk.Button(label=t("run"), valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda _b, f=cb: f())
            r.add_suffix(b)
            g.add(r)
        page.add(g)

        self.refresh()
        self.refresh_snapshots()
        self._timer = GLib.timeout_add_seconds(POLL_S, self._poll)

    # ================================================================ language
    def t(self, key: str, **kw) -> str:
        en, fa = STRINGS[key]
        s = fa if self.lang == "fa" else en
        return s.format(**kw) if kw else s

    def switch_lang(self):
        save_lang("en" if self.lang == "fa" else "fa")
        app = self.get_application()
        new = Panel(app, self.sb)
        new.present()
        self.close()

    def _on_close(self, *_):
        self._closed = True
        GLib.source_remove(self._timer)
        return False

    # ================================================================ plumbing
    def toast(self, text: str, timeout: int = 4):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=timeout))

    def run(self, label: str, fn, done=None, quiet: bool = False, group: str | None = None):
        """Run fn() on its own worker thread. Any number of actions run at the same
        time. Only actions in the same group (power: start, shut down, restart,
        force off, mic switch, recovery points) wait for each other, in order,
        instead of being refused. The same action is not started twice at once."""
        key = label
        if key in self.running:
            if not quiet:
                self.toast(self.t("already", x=label), 2)
            return
        self.running.add(key)
        if not quiet:
            self.active += 1
            self.spinner.set_visible(True)
            self.toast(f"{label}…", 2)
        lock = self.group_locks.setdefault(group, threading.Lock()) if group else None

        def work():
            try:
                if lock:
                    with lock:
                        res, err = fn(), None
                else:
                    res, err = fn(), None
            except Exception as e:  # shown to the user, never raised into GTK
                res, err = None, e
                if not isinstance(e, (WinVMError, SecurityError)):
                    traceback.print_exc()
            GLib.idle_add(finish, res, err)

        def finish(res, err):
            self.running.discard(key)
            if not quiet:
                self.active -= 1
                self.spinner.set_visible(self.active > 0)
            if self._closed:
                return False
            if err is not None:
                if not quiet:
                    self.alert(self.t("failed", x=label), self.err_text(err))
                    self.refresh()
            elif done:
                done(res)
            return False

        threading.Thread(target=work, daemon=True).start()

    def run_power(self, label: str, fn, done=None):
        self.run(label, fn, done, group="power")

    def err_text(self, e: Exception) -> str:
        if isinstance(e, WinVMError):
            return e.message
        if isinstance(e, SecurityError):
            return self.t("refused", e=e)
        return f"{type(e).__name__}: {e}"

    def confirm(self, heading: str, body: str, ok_label: str, on_ok, destructive: bool = True, on_cancel=None):
        d = Adw.AlertDialog(heading=heading, body=body)
        d.add_response("cancel", self.t("cancel"))
        d.add_response("ok", ok_label)
        d.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE if destructive
                                  else Adw.ResponseAppearance.SUGGESTED)
        d.set_default_response("cancel")
        d.set_close_response("cancel")

        def resp(_d, r):
            if r == "ok":
                on_ok()
            elif on_cancel:
                on_cancel()
        d.connect("response", resp)
        d.present(self)

    def alert(self, heading: str, body: str, extra: str | None = None):
        d = Adw.AlertDialog(heading=heading, body=body)
        if extra:
            lbl = Gtk.Label(label=extra, selectable=True, wrap=True, xalign=0)
            lbl.add_css_class("monospace")
            d.set_extra_child(Gtk.ScrolledWindow(min_content_height=320, child=lbl))
        d.add_response("close", self.t("close"))
        d.present(self)

    def open_path(self, p: Path):
        p.mkdir(parents=True, exist_ok=True)
        Gio.AppInfo.launch_default_for_uri(p.as_uri(), None)

    # ================================================================ status
    def _poll(self):
        if self.is_visible():
            self.refresh()
        return True

    def refresh(self):
        self.run("status", self.read_status, self.show_status, quiet=True)

    def read_status(self) -> dict:
        st = self.sb.status()
        if st.get("guest_agent") and client_path():
            try:
                st["clipboard"] = RDP(self.sb).clipboard_policy()
            except WinVMError:
                pass
        return st

    def show_status(self, st: dict):
        t = self.t
        self.last = st
        running = st.get("state") == "running"
        key = "st_" + str(st.get("state"))
        parts = [t(key) if key in STRINGS else str(st.get("state"))]
        if running:
            parts.append(t("agent_ready") if st.get("guest_agent") else t("booting"))
        self.row_state.set_subtitle(" · ".join(parts))
        m = st.get("host_memory") or {}
        gb = lambda mib: f"{mib / 1024:.1f}" if isinstance(mib, (int, float)) else "?"  # noqa: E731
        self.row_mem.set_subtitle(t("mem_line", a=gb(m.get("available_mib")), t=gb(m.get("total_mib")),
                                    s=gb(m.get("swap_used_mib")), st=gb(m.get("swap_total_mib"))))
        d = st.get("disk") or {}
        self.row_disk.set_subtitle(t("disk_line", u=d.get("allocated_gib", "?"), v=d.get("virtual_gib", "?")))
        for b, need_run in self.power_buttons:
            b.set_sensitive(running == need_run)
        a = st.get("audio") or {}
        self._syncing = True
        try:
            self.sw_net.set_active(st.get("network_mode") == "online")
            self.sw_cam.set_active(st.get("camera") == "on")
            self.sw_mic.set_active(a.get("mic") == "on")
            self.sw_clipboard.set_active(st.get("clipboard") is True)
        finally:
            self._syncing = False
        self.sw_cam.set_sensitive(running)
        self.sw_clipboard.set_sensitive("clipboard" in st)
        self.sw_mic.set_subtitle(t("mic_pending") if a.get("restart_pending") else t("mic_d"))
        return False

    # ================================================================ power
    def on_start(self):
        def done(r):
            self.toast(self.t("m_started", s=r.get("guest_agent_ready_s", "?")) if r.get("started")
                       else self.t("m_already"))
            self.refresh()
        self.run_power(self.t("a_start"), self.sb.start, done)

    def on_viewer(self):
        if self.last.get("state") != "running":
            self.toast(self.t("m_start_first"))
            return
        if not client_path():
            self.toast(self.t("m_no_rdp"), 8)
            self.on_console()
            return
        self.run(self.t("viewer"), lambda: RDP(self.sb).open_detached(), lambda r: self.toast(self.t("m_rdp")))

    def on_console(self):
        if self.last.get("state") != "running":
            self.toast(self.t("m_start_first"))
            return
        if not shutil.which("virt-viewer"):
            self.alert(self.t("no_viewer"), self.t("no_viewer_d"))
            return
        subprocess.Popen(["virt-viewer", "--reconnect", "--connect", self.sb.cfg.uri, "--attach", self.sb.cfg.vm_name],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        self.toast(self.t("m_viewer"))

    def on_login(self):
        self.run(self.t("a_login"), self.sb.login, lambda r: self.toast(self.t("m_signed_in")))

    def on_shutdown(self):
        self.confirm(self.t("q_shutdown"), self.t("q_shutdown_d"), self.t("shutdown"),
                     lambda: self.run_power(self.t("a_shutdown"), self.sb.shutdown,
                                      lambda r: (self.toast(self.t("m_off")), self.refresh())))

    def on_reboot(self):
        self.confirm(self.t("q_reboot"), self.t("q_reboot_d"), self.t("reboot"),
                     lambda: self.run_power(self.t("a_reboot"), self.sb.reboot,
                                      lambda r: (self.toast(self.t("m_reboot")), self.refresh())))

    def on_force_off(self):
        self.confirm(self.t("q_force"), self.t("q_force_d"), self.t("force_off"),
                     lambda: self.run_power(self.t("a_force"), self.sb.force_off,
                                      lambda r: (self.toast(self.t("m_forced")), self.refresh())))

    # ================================================================ access switches
    def on_clipboard(self, on: bool):
        mode = "on" if on else "off"
        self.run(self.t("clipboard"), lambda: RDP(self.sb).clipboard(mode),
                 lambda _r: (self.toast(self.t(f"clipboard_{mode}")), self.refresh()))

    def on_net(self, on: bool):
        t = self.t
        if on:
            self.confirm(t("q_net"), t("q_net_d"), t("connect"),
                         lambda: self.run(t("a_online"), lambda: self.sb.net("online"),
                                          lambda r: (self.toast(t("m_online")), self.refresh())),
                         destructive=False, on_cancel=self.refresh)
        else:
            self.run(t("a_offline"), lambda: self.sb.net("offline"),
                     lambda r: (self.toast(t("m_offline")), self.refresh()))

    def on_cam(self, on: bool):
        t = self.t
        if on:
            self.confirm(t("q_cam"), t("q_cam_d"), t("give"),
                         lambda: self.run(t("a_cam_on"), lambda: self.sb.camera("on"),
                                          lambda r: (self.toast(t("m_cam_on")), self.refresh())),
                         destructive=False, on_cancel=self.refresh)
        else:
            self.run(t("a_cam_off"), lambda: self.sb.camera("off"),
                     lambda r: (self.toast(t("m_cam_off")), self.refresh()))

    def on_mic(self, on: bool):
        t = self.t
        running = self.last.get("state") == "running"
        body = t("q_mic_on_d" if on else "q_mic_off_d")
        if running:
            body += "\n\n" + t("q_mic_restart")
        self.confirm(t("q_mic_on" if on else "q_mic_off"), body, t("do_it"),
                     lambda: self.run_power(t("a_mic_on" if on else "a_mic_off"),
                                      lambda: self.sb.mic("on" if on else "off", restart=True),
                                      lambda r: (self.toast(t("m_mic_on" if on else "m_mic_off")), self.refresh())),
                     destructive=running, on_cancel=self.refresh)

    # ================================================================ apps and files
    def on_launch(self):
        key, name = LAUNCHABLE[self.row_app.get_selected()]
        self.run(self.t("a_launch", x=name), lambda: self.sb.launch(key),
                 lambda r: self.toast(self.t("m_launched", x=name)))

    def on_upload(self):
        dlg = Gtk.FileDialog(title=self.t("pick_file"))

        def picked(d, res):
            try:
                f = d.open_finish(res)
            except GLib.Error:
                return
            src = Path(f.get_path())
            up = self.sb.cfg.upload_dir

            def work():
                # The CLI only sends files from the upload folder: copy the chosen file there first.
                up.mkdir(parents=True, exist_ok=True)
                dest = up / src.name
                if dest.resolve() != src.resolve():
                    n = 1
                    while dest.exists():
                        dest = up / f"{src.stem}.{n}{src.suffix}"
                        n += 1
                    shutil.copy2(src, dest)
                return self.sb.upload(str(dest), src.name)
            self.run(self.t("a_upload", x=src.name), work,
                     lambda r: self.toast(self.t("m_uploaded", x=r["guest_path"]), 6))
        dlg.open(self, None, picked)

    def on_download(self):
        name = self.row_dl.get_text().strip()
        if not name:
            self.toast(self.t("m_need_name"))
            return
        self.run(self.t("a_download", x=name), lambda: self.sb.download(name),
                 lambda r: self.toast(self.t("m_saved", x=Path(r["saved_to"]).name), 6))

    def on_screenshot(self):
        def done(r):
            self.toast(self.t("m_shot"))
            Gio.AppInfo.launch_default_for_uri(Path(r["path"]).as_uri(), None)
        self.run(self.t("a_shot"), self.sb.screenshot, done)

    # ================================================================ recovery points
    def refresh_snapshots(self):
        self.run("snapshots", self.sb.snapshots, self.show_snapshots, quiet=True)

    def show_snapshots(self, snaps: list):
        for r in self.snap_rows:
            self.g_snap.remove(r)
        self.snap_rows = []
        for s in snaps:
            if s.get("kind") != "point":
                continue
            when = str(s.get("created", ""))[:16].replace("T", " ")
            r = Adw.ActionRow(title=s["name"], subtitle=f"{when} · {s.get('description', '')}")
            r.set_subtitle_lines(2)
            b = Gtk.Button(label=self.t("restore"), valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda _b, n=s["name"]: self.on_restore(n))
            r.add_suffix(b)
            self.g_snap.add(r)
            self.snap_rows.append(r)
        return False

    def on_snapshot(self):
        t = self.t
        name = self.row_new.get_text().strip()
        if not name:
            self.toast(t("m_need_snap"))
            return
        if self.last.get("state") == "running":
            self.alert(t("off_first"), t("off_first_snap"))
            return

        def done(r):
            self.toast(t("m_created", x=name))
            self.row_new.set_text("")
            self.refresh_snapshots()
        self.run_power(t("a_create", x=name), lambda: self.sb.snapshot(name, t("snap_desc")), done)

    def on_restore(self, name: str):
        t = self.t
        if self.last.get("state") == "running":
            self.alert(t("off_first"), t("off_first_restore"))
            return
        self.confirm(t("q_restore", x=name), t("q_restore_d"), t("restore"),
                     lambda: self.run_power(t("a_restore", x=name), lambda: self.sb.restore(name),
                                      lambda r: (self.toast(t("m_restored", x=name)), self.refresh())))

    # ================================================================ checks
    def on_health(self):
        t = self.t

        def done(h):
            yes = lambda v: "✓" if v else "✗"  # noqa: E731
            lines = [f"{yes(h.get('kvm'))} KVM", f"{yes(h.get('guest_agent'))} {t('h_agent')}",
                     f"{yes(h.get('ssh'))} SSH ({h.get('ssh_user', '-')})",
                     f"{yes(h.get('gui_worker'))} {t('h_gui')}",
                     t("h_net", x=h.get("network_mode", "-")), t("h_os", x=h.get("os", "-"))]
            self.alert(t("healthy") if h.get("healthy") else t("unhealthy"),
                       "" if h.get("state") == "running" else t("not_running"), "\n".join(lines))
        self.run(t("a_health"), self.sb.health, done)

    def on_diagnose(self):
        t = self.t

        def done(d):
            # Check names come from our own code (English); they are technical identifiers.
            lines = [f"{'✓' if c['ok'] else '✗'} {c['check']}" + (f" — {c['detail']}" if c.get("detail") else "")
                     for c in d["checks"]]
            self.alert(t("diag_ok") if d.get("ok") else t("diag_bad"), "", "\n".join(lines))
        self.run(t("a_diag"), self.sb.diagnose, done)


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_activate(self):
        win = self.get_active_window() or Panel(self)
        win.present()


def main() -> int:
    return App().run(sys.argv[:1])


if __name__ == "__main__":
    sys.exit(main())
