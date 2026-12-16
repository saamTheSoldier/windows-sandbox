<div align="center">

# windows-sandbox

**یک ویندوز ۱۱ ایزوله و دورریختنی روی دسکتاپ لینوکس شما.**

برنامه‌های مخصوص ویندوز، یا برنامه‌هایی را که به آن‌ها اعتماد ندارید، در یک ماشین
مجازی KVM اجرا کنید که به فایل‌ها، شبکه‌ی محلی و دستگاه‌های شما دسترسی ندارد. آن را
با یک فرمان، یک پنل کنترل یا یک ایجنت هوش مصنوعی کنترل کنید.

[![License: PolyForm NC / Small Business](https://img.shields.io/badge/license-PolyForm%20NC%20%2F%20Small%20Business-4b7bec)](LICENSE.md)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776ab)
![Host: Ubuntu + KVM](https://img.shields.io/badge/host-Ubuntu%20%2B%20KVM-e95420)
![Guest: Windows 11 LTSC](https://img.shields.io/badge/guest-Windows%2011%20LTSC-0078d4)
![MCP server](https://img.shields.io/badge/MCP-21%20tools-8a2be2)

[وب‌سایت](https://saamthesoldier.github.io/windows-sandbox/) ·
[English](README.md) ·
[شروع سریع](#شروع-سریع) ·
[مدل امنیتی](#مدل-امنیتی) ·
[لایسنس](#لایسنس)

</div>

## این پروژه چیست

windows-sandbox روی یک میزبان اوبونتو با libvirt و KVM یک ماشین مجازی (VM) ایزوله‌ی
ویندوز ۱۱ بالا می‌آورد و برای کار با آن یک فرمان به شما می‌دهد: `winvm`. با آن
برنامه‌هایی را که فقط روی ویندوز اجرا می‌شوند، یا برنامه‌هایی را که به آن‌ها اعتماد
ندارید، باز کنید، بی‌آنکه به فایل‌ها، شبکه‌ی محلی یا دستگاه‌هایتان دسترسی پیدا کنند.

| | |
| --- | --- |
| 🔒 **به‌طور پیش‌فرض آفلاین** | ماشین مهمان بدون اینترنت روشن می‌شود. `winvm net online` فقط اینترنت عمومی را باز می‌کند؛ شبکه‌های خصوصی، خود میزبان، Tailscale و سرویس متادیتای ابری در هر دو حالت بسته می‌مانند. |
| 🧱 **هیچ چیز مشترک نیست** | پوشه‌ی مشترک و انتقال USB یا درایو وجود ندارد، و کلیپ‌بورد RDP تا وقتی خودتان روشنش نکنید خاموش است. فایل‌ها فقط از یک پوشه‌ی ارسال و یک پوشه‌ی دریافت رد و بدل می‌شوند. |
| ⏪ **نقطه‌های بازگشت** | از دیسک، متغیرهای UEFI و XML دامنه نقطه‌ی بازگشت بسازید و بعد از امتحان کردن یک چیز پرخطر به عقب برگردید. پشتیبان فشرده‌ی کامل هم هست. |
| ⚡ **دسکتاپ سریع** | ماشین مجازی GPU ندارد، برای همین `winvm rdp` به‌جای تصویرهای بیت‌مپی SPICE، FreeRDP را با کدک GFX progressive باز می‌کند. اندازه‌ی دسکتاپ با پنجره عوض می‌شود. |
| 🎛️ **سه رابط** | خط فرمان `winvm`، پنل کنترل GTK 4 به نام `winvm-gui` (انگلیسی و فارسی)، و سرور `winvm-mcp` برای ایجنت‌های هوش مصنوعی. |
| 🤖 **آماده برای ایجنت** | ابزارهای `vm_*` و `windows_*` سرور MCP به یک ایجنت اجازه می‌دهند ماشین را روشن کند، کلیک کند، تایپ کند، درخت UI را بخواند و عکس صفحه بگیرد. کارهای پرخطر `confirm=true` لازم دارند و خروجی مهمان با برچسب «نامطمئن» برمی‌گردد. |
| 📦 **ساخت تکرارپذیر** | نصب بدون دخالت ویندوز، نصب‌کننده‌هایی که از سایت سازنده دانلود و با SHA-256 (و هر جا سازنده امضا کرده، با Authenticode) بررسی می‌شوند، و مرحله‌های آماده‌سازی که بارها قابل اجرا هستند. |

این ابزار شامل این بخش‌هاست:

- اسکریپت‌های میزبان که شبکه‌ی ایزوله را تعریف می‌کنند، نصب‌کننده‌های بررسی‌شده را
  دانلود می‌کنند، ماشین مجازی را می‌سازند و ویندوز را بدون دخالت نصب می‌کنند.
- اسکریپت‌های مهمان که درایورها و برنامه‌ها را نصب می‌کنند، ویندوز را سخت‌گیرانه
  تنظیم می‌کنند و SSH، ریموت دسکتاپ (RDP) و یک Worker برای خودکارسازی رابط گرافیکی
  را راه می‌اندازند.
- خط فرمان `winvm`، پنل کنترل `winvm-gui` (GTK 4)، و سرور `winvm-mcp` بر پایه‌ی
  Model Context Protocol (MCP) برای ایجنت‌های هوش مصنوعی.

```mermaid
flowchart LR
    subgraph host["Ubuntu host"]
        cli["winvm CLI"]
        gui["winvm-gui"]
        mcp["winvm-mcp<br/>(AI agents)"]
        lv["libvirt / QEMU-KVM"]
        cli & gui & mcp --> lv
    end
    subgraph net["wsb-net + nwfilter"]
        fw["offline: DHCP, SSH, RDP from host<br/>online: + public Internet<br/>always blocked: LAN, host, CGNAT, link-local"]
    end
    subgraph guest["Windows 11 guest"]
        agent["QEMU guest agent"]
        ssh["OpenSSH + RDP"]
        worker["GUI worker"]
    end
    lv -- "guest agent channel" --> agent
    host -- "SSH / RDP (host-initiated only)" --> fw --> ssh
```

## پیش‌نیازها

- اوبونتو 24.04 یا جدیدتر (روی 26.04 آزمایش شده) روی x86-64 با مجازی‌سازی سخت‌افزاری
  فعال. ماشین مجازی پیش‌فرض 4 vCPU، 4 GiB رم (با balloon تا 6 GiB) و یک دیسک 80 GiB
  با تخصیص تدریجی (thin-provisioned) دارد.
- پایتون 3.12 یا جدیدتر.
- حدود 10 GB فضای خالی برای فایل‌های نصب ویندوز و نصب‌کننده‌ها، به‌علاوه‌ی فضایی که
  دیسک مهمان به آن می‌رسد.
- یک نشست دسکتاپ با Keyring سازگار با Secret Service (مثل GNOME Keyring). رمزها با
  `secret-tool` در آن ذخیره می‌شوند.

بسته‌های میزبان را نصب کنید و کاربرتان را به گروه‌های `libvirt` و `kvm` اضافه کنید:

```sh
sudo apt install qemu-system-x86 qemu-utils libvirt-daemon-system python3-libvirt \
  python3-venv ovmf swtpm swtpm-tools xorriso curl libsecret-tools openssh-client
sudo usermod -aG libvirt,kvm "$USER"   # sign out and in again afterwards
```

بعد از این فرمان یک بار از حساب کاربری خارج و دوباره وارد شوید.

بسته‌های اختیاری:

| بسته | برای |
| --- | --- |
| `freerdp3-sdl` | `winvm rdp`، مسیر نمایش سریع |
| `virt-viewer` | `winvm viewer`، کنسول SPICE و پخش صدای مهمان |
| `python3-gi`، `gir1.2-adw-1` | `winvm-gui` |

## شروع سریع

مرحله‌های زیر ماشین مجازی را از صفر می‌سازند. همه‌ی فرمان‌ها را از ریشه‌ی مخزن اجرا
کنید.

### نصب ابزار

محیط مجازی پایتون از `python3-libvirt` توزیع استفاده می‌کند، پس آن را با
`--system-site-packages` بسازید:

```sh
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -e .
cp config/sandbox.example.toml config/sandbox.toml
```

فایل `config/sandbox.toml` را بازبینی کنید. مقدارهای پیش‌فرض روی بیشتر میزبان‌ها
کار می‌کنند. دست‌کم `[guest] timezone` را عوض کنید (یک شناسه‌ی منطقه‌ی زمانی ویندوز،
از فهرست `tzutil /l`)، و هر نشانی عمومی‌ای را که مهمان هرگز نباید به آن برسد به
`[network] extra_blocked_cidrs` اضافه کنید. تا وقتی این فایل وجود نداشته باشد،
`winvm`، پنل گرافیکی و سرور MCP با خطای `no_config` متوقف می‌شوند.

### ساختن Storage Pool

ابزار انتظار دارد یک pool دایرکتوری libvirt به نام `windows-sandbox` در
`/var/lib/libvirt/images/windows-sandbox` وجود داشته باشد (`[vm] pool` و
`pool_path`) که مالکش کاربر شما باشد، تا ابزارهای میزبان بتوانند نقطه‌های بازگشت را
مدیریت کنند. هیچ اسکریپتی آن را نمی‌سازد؛ یک بار با این فرمان‌ها بسازیدش:

```sh
sudo install -d -m 0711 -o "$USER" -g "$USER" /var/lib/libvirt/images/windows-sandbox
mkdir /var/lib/libvirt/images/windows-sandbox/downloads
virsh -c qemu:///system pool-define-as windows-sandbox dir \
  --target /var/lib/libvirt/images/windows-sandbox
virsh -c qemu:///system pool-start windows-sandbox
```

### دانلود فایل‌های نصب

دو فایل ISO را در `/var/lib/libvirt/images/windows-sandbox/downloads` بگذارید:

- ISO نسخه‌ی ارزیابی Windows 11 Enterprise LTSC 2024، انگلیسی (United States)، از
  [Microsoft Evaluation Center](https://www.microsoft.com/evalcenter). نام فایل باید
  به `CLIENT_LTSC_EVAL_x64FRE_en-us.iso` ختم شود.
- یک `virtio-win-*.iso` پایدار از
  [پروژه‌ی virtio-win](https://fedorapeople.org/groups/virt/virtio-win/direct-downloads/stable-virtio/).

### تعریف شبکه‌ی ایزوله

`setup_network.py` شبکه‌ی `wsb-net` و چهار nwfilter را که مهمان را ایزوله می‌کنند
تعریف می‌کند. اجرای دوباره‌اش بی‌خطر است و فیلترهای تغییرکرده را روی مهمانِ در حال
اجرا هم اعمال می‌کند:

```sh
.venv/bin/python provisioning/host/setup_network.py
```

برای دیدن XML ساخته‌شده بدون هیچ تغییری، `--print` را اضافه کنید.

### دانلود برنامه‌های ویندوز

`fetch_software.py` آخرین نسخه‌ی پایدار هر نصب‌کننده را از سازنده‌اش پیدا می‌کند،
آن را با HTTPS دانلود می‌کند، هر جا سازنده SHA-256 منتشر کرده آن را بررسی می‌کند، و
`manifest.json` را می‌نویسد. مهمان بعداً همه‌ی hashها را دوباره بررسی می‌کند، و هر جا
سازنده فایل را امضا کرده، ناشر Authenticode را هم.

```sh
.venv/bin/python provisioning/host/fetch_software.py \
  /var/lib/libvirt/images/windows-sandbox/software
```

فهرست برنامه‌ها: Visual Studio Code، Git، Notepad++، PowerShell 7، Win32-OpenSSH
(فقط به‌عنوان جایگزین)، Windows Terminal، NekoBox، Python 3.14، Firefox، Chrome،
7-Zip، Visual C++ Redistributable، WebView2 و Sysinternals Suite. برای تغییر آن،
تابع `resolve()` را در اسکریپت ویرایش کنید. فرمان از جایی که قطع شده ادامه می‌دهد:
فایل‌هایی که hash آن‌ها درست است دوباره دانلود نمی‌شوند.

### ساختن ماشین مجازی و نصب ویندوز

`create_vm.py` دیسک و فایل متغیرهای UEFI را می‌سازد، یک ISO کوچک unattend با یک
رمز bootstrap یک‌بارمصرف درست می‌کند، دامنه را با Secure Boot و vTPM تعریف می‌کند و
نصب ویندوز را شروع می‌کند:

```sh
.venv/bin/python provisioning/host/create_vm.py
```

این اسکریپت هیچ‌وقت دامنه‌ی موجود را دوباره تعریف نمی‌کند. اگر بعد از روشن شدن
ماشین، حافظه‌ی در دسترس میزبان کمتر از `min_host_available_mib_after_start` مگابایت
(پیش‌فرض 2048) شود، ماشین را روشن نمی‌کند؛ برای اینکه فقط ماشین تعریف شود،
`--no-start` بدهید.

نصب ویندوز بدون دخالت انجام می‌شود. در پایان، `SetupComplete.cmd` درایورهای VirtIO
و QEMU guest agent را نصب می‌کند. وقتی `winvm status` مقدار `guest_agent: True` را
گزارش کند، نصب تمام شده است.

### عوض کردن فایل نصب با ISO نرم‌افزارها

این مرحله هنوز اسکریپت ندارد. وقتی نصب ویندوز تمام شد، ماشین را خاموش کنید
(`winvm shutdown`)، نصب‌کننده‌ها و اسکریپت‌های مهمان را در یک ISO فقط‌خواندنی
بسته‌بندی کنید، و دامنه را بدون فایل نصب ویندوز دوباره تعریف کنید:

```sh
.venv/bin/python - <<'EOF'
import libvirt
from windows_sandbox import config, provision
cfg = config.load()
iso = provision.build_software_iso(cfg)
conn = libvirt.open(cfg.uri)
uuid = conn.lookupByName(cfg.vm_name).UUIDString()
conn.defineXML(provision.domain_xml(cfg, install=False, cdroms=[iso], uuid=uuid))
print("redefined with", iso)
EOF
rm /var/lib/libvirt/images/windows-sandbox/wsb-unattend.iso
```

ماشینِ دوباره‌تعریف‌شده آفلاین روشن می‌شود، میکروفونش خاموش است و کل
`max_memory_mib` در اختیار balloon است.

### آماده‌سازی مهمان

`provision_guest.py` در صورت نیاز ماشین را روشن می‌کند و مرحله‌های مهمان را از طریق
QEMU guest agent اجرا می‌کند:

```sh
.venv/bin/python provisioning/host/provision_guest.py drivers apps harden automation finalize
```

| مرحله | کاری که می‌کند |
| --- | --- |
| `drivers` | درایورهای VirtIO را بررسی می‌کند، ارسال نمونه‌ی Defender را خاموش می‌کند و جلوی BitLocker را می‌گیرد. |
| `apps` | برنامه‌ها را بعد از بررسی hash و امضا از ISO نرم‌افزارها نصب می‌کند. |
| `harden` | حساب‌های مایکروسافت و قابلیت‌های مصرفی را مسدود می‌کند، همگام‌سازی مرورگر را خاموش می‌کند و تنظیمات کارایی را اعمال می‌کند. |
| `automation` | کاربر محدود، سرور OpenSSH، بسته‌های پایتون، Worker رابط گرافیکی و `C:\Sandbox` را می‌سازد. |
| `finalize` | رمز کاربر محدود را از Keyring تنظیم می‌کند، کلید میزبان SSH مهمان را در `config/known_hosts` ثابت می‌کند و SSH با کلید را بررسی می‌کند. |

اگر کلید SSH در `~/.ssh/windows-sandbox_ed25519` وجود نداشته باشد، ساخته می‌شود. اجرای
دوباره‌ی هر مرحله بی‌خطر است، پس می‌توانید مرحله‌ی شکست‌خورده را دوباره اجرا کنید.
لاگ هر مرحله با `winvm logs provision-STAGE` در دسترس است.

### روشن کردن ریموت دسکتاپ و ساختن نقطه‌ی بازگشت

```sh
.venv/bin/winvm login
.venv/bin/winvm rdp --setup
.venv/bin/winvm shutdown
.venv/bin/winvm snapshot 01-provisioned --description "clean install"
```

`winvm login` کاربر محدود را در کنسول وارد می‌کند و این کار Worker رابط گرافیکی را
راه می‌اندازد. `winvm rdp --setup` فایل `provisioning/windows/enable_rdp.ps1` را در
مهمان اجرا می‌کند.

### اختیاری: تغییر نام کاربر و تنظیم کارایی

- برای تغییر نام کاربر محدود ویندوز یا تنظیم رمزش، وقتی ماشین روشن است
  `provisioning/host/set_user.py --name NEWNAME` را اجرا کنید. رمز را از stdin می‌خواند
  یا از شما می‌پرسد، و مهمان، Keyring و `config/sandbox.toml` را به‌روز می‌کند. بعد از آن
  کاربر را یک بار خارج و دوباره وارد کنید.
- برای خاموش کردن فشرده‌سازی SPICE، انتخاب طرح برق High performance و کم کردن
  جلوه‌های دسکتاپ، `provisioning/host/tune_performance.py` را اجرا کنید. برای اعمال
  فوری تنظیمات گرافیکی، `--restart` بدهید.

نتیجه را با `winvm health` و `winvm diagnose` بررسی کنید.

## استفاده‌ی روزمره

همه‌ی فرمان‌ها در `.venv/bin/` هستند. برای خروجی ماشین‌خوان، `--json` را پیش از نام
فرمان بگذارید. کد خروج `0` یعنی موفقیت، `1` یعنی عملیات شکست خورد، `2` یعنی خطای
استفاده، و `3` یعنی یک بررسی امنیتی درخواست را رد کرد.

| کار | فرمان |
| --- | --- |
| نمایش وضعیت، منابع و حافظه‌ی میزبان | `winvm status` |
| روشن کردن، خاموش کردن، راه‌اندازی دوباره | `winvm start`، `winvm shutdown`، `winvm reboot` |
| خاموشی اجباری | `winvm force-off --yes` |
| باز کردن پنجره‌ی سریع ریموت دسکتاپ | `winvm rdp` (با `--fullscreen` برای تمام‌صفحه) |
| باز کردن کنسول SPICE | `winvm viewer` |
| وارد کردن کاربر در کنسول | `winvm login` |
| نمایش یا تغییر شبکه | `winvm net [online\|offline]` |
| نمایش یا تغییر کلیپ‌بورد در RDP | `winvm clipboard [on\|off]` |
| نمایش یا تغییر میکروفون | `winvm mic [on\|off] [--yes]` |
| وصل یا جدا کردن وبکم | `winvm camera [on\|off]` |
| کپی فایل به `C:\Sandbox` | `winvm upload FILE [--as NAME]` |
| کپی فایل از `C:\Sandbox` | `winvm download 'C:\Sandbox\NAME'` |
| اجرای PowerShell با کاربر محدود | `winvm exec 'COMMAND'` |
| اجرای PowerShell در دسکتاپِ واردشده | `winvm exec --desktop 'COMMAND'` |
| گرفتن عکس از صفحه | `winvm screenshot [NAME]` |
| بررسی سلامت و پیکربندی | `winvm health`، `winvm diagnose`، `winvm metrics` |

`winvm upload` فقط از `artifacts/transfer/upload` می‌خواند و `winvm download` فقط در
`artifacts/transfer/download` می‌نویسد. عکس‌های صفحه در `artifacts/screenshots`
ذخیره می‌شوند. برای فهرست کامل، `winvm --help` و `winvm COMMAND --help` را اجرا کنید؛
این فهرست خودکارسازی رابط گرافیکی (`windows`، `ui-tree`، `click`، `click-element`،
`type`، `press`، `launch`، `close`، `focus`) و لاگ‌های مهمان (`logs`، `processes`) را
هم پوشش می‌دهد.

### ریموت دسکتاپ

ماشین مجازی GPU ندارد، برای همین کنسول SPICE هر فریم را به شکل بیت‌مپ می‌فرستد.
`winvm rdp` به‌جای آن FreeRDP را با کدک GFX progressive باز می‌کند و اندازه‌ی دسکتاپ با
پنجره عوض می‌شود. برای کار عادی از RDP استفاده کنید. وقتی پنجره‌ی RDP بسته شود،
نشست ویندوز به کنسول برمی‌گردد، پس عکس صفحه، Worker رابط گرافیکی و `winvm viewer`
همچنان کار می‌کنند.

### پنل کنترل

`winvm-gui` یک پنجره‌ی GTK 4 روی همان عملیات است: روشن و خاموش کردن، کلیدهای اینترنت،
دوربین و میکروفون، نقطه‌های بازگشت، و پنجره‌های RDP و SPICE. هر کلیدی که خط فرمان آن
را با `--yes` محافظت می‌کند، در پنل هم تأیید می‌خواهد. زبان پنل انگلیسی است و دکمه‌ی
بالای پنجره آن را فارسی می‌کند.

### سرور MCP

`winvm-mcp` یک سرور MCP از نوع stdio است و روی شبکه گوش نمی‌دهد. `.venv/bin/winvm-mcp`
را به‌عنوان سرور stdio در کلاینت MCP خود ثبت کنید. این سرور ابزارهای `vm_*` را برای
کار روی ماشین از سمت میزبان و ابزارهای `windows_*` را برای کار داخل مهمان ارائه
می‌دهد.

## مدل امنیتی

با مهمان مثل یک طرف متخاصم رفتار می‌شود. کنترل‌های زیر در
`src/windows_sandbox/netpolicy.py`، `rdp.py`، `provision.py`، `camera.py`، `audio.py`
و `mcp_server.py` پیاده‌سازی شده‌اند.

- **ایزوله بودن شبکه.** مهمان روی شبکه‌ی NAT جداگانه‌ی خودش، `wsb-net`، قرار دارد و
  روی پورتش یک nwfilter در سطح ebtables هست. حالت `offline` (پیش‌فرض) فقط DHCP و
  اتصال‌های SSH و RDP را که میزبان شروع کرده اجازه می‌دهد. حالت `online` علاوه بر آن
  DNS از طریق gateway و اینترنت عمومی را باز می‌کند. هر دو حالت مقصدهای خصوصی
  (RFC 1918)، CGNAT، link-local، loopback، multicast و رزروشده، نشانی‌های خود میزبان،
  مدخل‌های `extra_blocked_cidrs` و همه‌ی ترافیک غیر IPv4 را دور می‌ریزند.
- **دسترسی فقط از میزبان.** فقط میزبان می‌تواند به مهمان اتصال SSH (پورت 22) و RDP
  (پورت 3389) باز کند. مهمان نمی‌تواند هیچ اتصالی به میزبان باز کند. کلید میزبان SSH
  در `config/known_hosts` ثابت شده و اثر انگشت گواهی RDP پیش از هر اتصال از طریق
  guest agent خوانده می‌شود.
- **بدون اشتراک.** پوشه‌ی مشترک و انتقال USB وجود ندارد. در SPICE کلیپ‌بورد و انتقال
  فایل خاموش است. سیاست RDP مهمان انتقال درایو، چاپگر، پورت سریال و موازی، دستگاه‌های
  Plug and Play و دوربین را غیرفعال می‌کند.
- **کلیپ‌بورد.** اشتراک کلیپ‌بورد در RDP به‌طور پیش‌فرض خاموش است. `winvm clipboard on`
  کپی و چسباندن را در هر دو جهت روشن می‌کند؛ کپی فایل خاموش می‌ماند.
- **میکروفون و دوربین.** هر دو به‌طور پیش‌فرض خاموش‌اند. `winvm mic on` کدک صدا را عوض
  می‌کند و ماشینِ روشن را باید یک بار درست خاموش و روشن کرد. `winvm camera on` وبکم را
  به‌عنوان یک دستگاه USB زنده وصل می‌کند و تا `winvm camera off`، میزبان به آن دسترسی
  ندارد؛ این اتصال بعد از روشن شدن تازه‌ی ماشین باقی نمی‌ماند. اول بخش `[camera]` را
  تنظیم کنید.
- **رازها.** رمزها در Keyring دسکتاپ نگه داشته می‌شوند. از طریق guest agent یا به شکل
  فشردن کلید در کنسول (`winvm login`) به ویندوز می‌رسند، و از طریق stdin به FreeRDP؛
  هیچ‌وقت از طریق فایل، آرگومان یا متغیر محیطی. `winvm` برای ورودی `exec` و `type` فقط
  طولش را لاگ می‌کند، نه خود متن را.
- **تأییدهای MCP.** آنلاین شدن، وصل کردن دوربین، روشن کردن میکروفون (یا تغییرش وقتی
  ماشین روشن است)، خاموشی اجباری، برگرداندن یک نقطه‌ی بازگشت و اجرای فرمان با SYSTEM،
  همه علاوه بر تأیید خود کلاینت، `confirm=true` لازم دارند. خروجی مهمان در قالب
  `untrusted_guest_data` برمی‌گردد.

صدای خروجی همیشه روشن است و از پنجره‌ی RDP یا `winvm viewer` پخش می‌شود.

## نقطه‌های بازگشت و پشتیبان‌ها

نقطه‌ی بازگشت یک snapshot داخلی qcow2 از دیسک است، به‌علاوه‌ی نسخه‌ای از متغیرهای
UEFI و XML دامنه. ساختن و برگرداندنش فقط وقتی ماشین خاموش است ممکن است:

```sh
winvm shutdown
winvm snapshot NAME --description "TEXT"
winvm snapshots
winvm restore NAME --yes
winvm delete-snapshot NAME --yes
```

نقطه‌ی بازگشت هیچ‌وقت روی نقطه‌ی موجود نوشته نمی‌شود. وضعیت vTPM در آن نیست؛
BitLocker و رمزگذاری دستگاه در مهمان غیرفعال‌اند، پس چیزی به آن وابسته نیست.

`winvm backup [NAME]` یک نسخه‌ی کامل فشرده از دیسک، متغیرهای UEFI و XML دامنه را در
دایرکتوری `backups` در pool می‌نویسد. `winvm restore-backup NAME --yes` آن را برمی‌گرداند
و دیسک جایگزین‌شده را کنارش نگه می‌دارد.

## عیب‌یابی

| نشانه | علت و راه‌حل |
| --- | --- |
| `error (no_config)` | `config/sandbox.toml` وجود ندارد. آن را از `config/sandbox.example.toml` کپی کنید. |
| `error (host_memory)` هنگام `winvm start` | حافظه‌ی میزبان کم می‌آید. برنامه‌ها را ببندید، یا `--force-memory` بدهید. |
| `missing win_iso` از `create_vm.py` | ISO ویندوز در `downloads/` نیست، یا نامش به `CLIENT_LTSC_EVAL_x64FRE_en-us.iso` ختم نمی‌شود. |
| `software ISO (label WSB_SOFTWARE) is not attached` | پیش از `provision_guest.py` مرحله‌ی عوض کردن فایل نصب را انجام دهید. |
| `error (missing_tool)` هنگام `winvm rdp` | `freerdp3-sdl` را نصب کنید. |
| `could not read the guest RDP certificate` | `winvm rdp --setup` را اجرا کنید. |
| `error (not_signed_in)` یا `login_timeout` | `winvm login` و بعد `winvm worker-restart` را اجرا کنید. `winvm screenshot` را بررسی کنید. |
| `error (no_secret)` | Keyring رمزی برای کاربر ندارد. `provision_guest.py finalize` یا `set_user.py` را اجرا کنید. |
| `error (vm_running)` هنگام کار با نقطه‌ی بازگشت | اول `winvm shutdown` را اجرا کنید. |
| `error (no_camera)` | بخش `[camera]` را به `config/sandbox.toml` اضافه کنید. |

برای جزئیات بیشتر، `winvm diagnose` را اجرا کنید، `logs/winvm.log` و `logs/mcp.log` را
روی میزبان بخوانید، و برای لاگ‌های مهمان از `winvm logs NAME` استفاده کنید
(`setupcomplete`، `provision-*`، `gui-worker`، `system`، `application`، `defender`،
`sshd`، `powershell`).

## تست‌ها

تست‌های `tests/` روی یک ماشین مجازی زنده اجرا می‌شوند و وضعیتش را تغییر می‌دهند:

- `tests/net_isolation.py` دسترسی‌پذیری را از داخل مهمان در حالت آفلاین و آنلاین
  بررسی می‌کند و حالت اصلی را برمی‌گرداند.
- `tests/mic_test.py` روی میزبان یک بوق پخش می‌کند و بررسی می‌کند که ویندوز آن را ضبط
  کند. صدای بوق شنیده می‌شود.

## محدودیت‌ها

- نسخه‌ی ارزیابی ویندوز باید یک بار آنلاین فعال شود. بعد از آماده‌سازی، با
  `winvm net online` آن را به اینترنت وصل کنید.
- Live Captions به بسته‌ی زبان گفتار ویندوز نیاز دارد که آماده‌سازی آفلاین نصبش
  نمی‌کند.
- GPU passthrough یا شتاب‌دهی سه‌بعدی وجود ندارد. RDP مسیر نمایش سریع است و کنسول
  SPICE کندتر است.
- `create_vm.py` فقط دنبال image ارزیابی انگلیسی (United States) از Windows 11
  Enterprise LTSC 2024 می‌گردد.
- ساختن storage pool و عوض کردن فایل نصب بعد از نصب ویندوز، مرحله‌های دستی‌اند.

## لایسنس

windows-sandbox متن‌دسترس (source-available) است و می‌توانید آن را به انتخاب خودتان
تحت یکی از این دو لایسنس استفاده کنید:
[PolyForm Noncommercial 1.0.0](LICENSES/PolyForm-Noncommercial-1.0.0.md) یا
[PolyForm Small Business 1.0.0](LICENSES/PolyForm-Small-Business-1.0.0.md). به‌طور
خلاصه:

- **رایگان** برای افراد، برای مطالعه، پژوهش و کارهای سرگرمی، و برای خیریه‌ها،
  مدرسه‌ها، دانشگاه‌ها و نهادهای عمومی در هر اندازه‌ای.
- **رایگان** برای شرکت‌هایی که کمتر از 100 نفر دارند و درآمدشان در سال مالی قبل کمتر
  از 1,000,000 دلار آمریکا (به ارزش 2019، تعدیل‌شده با تورم) بوده است.
- **نیازمند لایسنس تجاری** برای هر شرکت دیگری که از آن به نفع شرکت استفاده کند. به
  [soldier.mh.2001@gmail.com](mailto:soldier.mh.2001@gmail.com) ایمیل بزنید؛
  [COMMERCIAL.md](COMMERCIAL.md) را ببینید.

متن انگلیسی لایسنس‌ها شرایط الزام‌آور است؛ این خلاصه فقط برای راحتی است.
[LICENSE.md](LICENSE.md) خلاصه و Required Notice را دارد.

گزارش باگ و ایده‌ها را در
[issueهای گیت‌هاب](https://github.com/saamTheSoldier/windows-sandbox/issues) بنویسید.
