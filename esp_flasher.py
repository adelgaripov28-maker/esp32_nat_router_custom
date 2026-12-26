#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ESP32 NAT Router — программа для прошивки и мониторинга ESP32/ESP32-C3/C5/C6/S3.

Запуск:
    python esp_flasher.py                         # графический интерфейс
    python esp_flasher.py --list                  # список портов и прошивок
    python esp_flasher.py --port COM3             # прошить свежую firmware_esp32
    python esp_flasher.py --port COM3 --variant esp32s3 --erase --monitor
    python esp_flasher.py --port COM3 -v esp32_oled --version custom4

Прошивальщик видит ВСЕ сборки, а не только последнюю. Папка firmware_<вариант>
это текущая (последняя) сборка, папка firmware_<вариант>__<версия> — сохранённая
старая (например firmware_esp32_oled__custom3). В GUI выбираешь вариант, затем
версию; самый свежий вариант по Build Time помечается 👑 и выбирается сам.

Требуется: esptool (v4/v5) и pyserial.
"""

import argparse
import glob
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field

ROOT = os.path.dirname(os.path.abspath(__file__))

# Смещение загрузчика для чипов, если нет манифеста (из manifest_*.json / wiki)
BOOTLOADER_OFFSET = {
    "esp32": "0x1000",
    "esp32s3": "0x0",
    "esp32c3": "0x0",
    "esp32c6": "0x0",
    "esp32c5": "0x2000",
}
OTHER_OFFSETS = [
    ("0x8000", "partition-table.bin"),
    ("0xf000", "ota_data_initial.bin"),
    ("0x20000", "esp32_nat_router.bin"),
]
VARIANT_CHIP = {
    "esp32": "esp32",
    "esp32_oled": "esp32",
    "tdisplay": "esp32",
    "esp32s3": "esp32s3",
    "esp32c3": "esp32c3",
    "esp32c5": "esp32c5",
    "esp32c6": "esp32c6",
    "wt32_eth01": "esp32",
    "esp32_poe_iso": "esp32",
}
VARIANT_LABEL = {
    "esp32": "ESP32 (Wemos Lolin / классика)",
    "esp32_oled": "ESP32 + OLED (кастомная сборка)",
    "tdisplay": "TTGO T-Display (ST7789 SPI)",
    "esp32s3": "ESP32-S3",
    "esp32c3": "ESP32-C3",
    "esp32c5": "ESP32-C5",
    "esp32c6": "ESP32-C6",
    "wt32_eth01": "WT32-ETH01 (Ethernet)",
    "esp32_poe_iso": "Olimex ESP32-POE-ISO",
}
# Алиасы на случай опечатки в имени папки/варианта
VARIANT_ALIAS = {
    "tddisplay": "tdisplay",
}
BAUD_CHOICES = [921600, 460800, 230400, 115200]
MONITOR_BAUD = 115200


@dataclass
class Firmware:
    key: str                      # вариант: esp32, esp32_oled, tdisplay, ...
    chip: str
    folder: str                   # папка с бинарниками (может содержать __версию)
    parts: list                   # [(offset, absolute path)]
    info: str = ""
    version: str = ""             # "custom4", "v2.5.0-custom4", "latest"...


@dataclass
class Variant:
    key: str
    chip: str
    firmwares: list = field(default_factory=list)   # [Firmware], первая — свежая

    @property
    def latest(self):
        return self.firmwares[0] if self.firmwares else None


def log_line(text: str, tag: str = "INFO"):
    print(f"[{tag}] {text}", flush=True)


def load_manifest_parts():
    """Читает смещения из manifest_*.json, чтобы не расходиться с веб-установщиком."""
    result = {}
    for path in glob.glob(os.path.join(ROOT, "manifest_*.json")):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        for build in data.get("builds", []):
            parts = []
            for part in build.get("parts", []):
                rel = part["path"].replace("\\", "/")
                folder = rel.split("/")[0]
                if folder.startswith("firmware_"):
                    parts.append((hex(int(part["offset"])), os.path.join(ROOT, *rel.split("/"))))
            if parts:
                result.setdefault(folder, []).extend(parts)
    # Убираем дубликаты, оставляя первый порядок
    for folder, parts in list(result.items()):
        seen, unique = set(), []
        for off, path in parts:
            if path not in seen:
                seen.add(path)
                unique.append((off, path))
        result[folder] = unique
    return result


def _read_build_time(info: str) -> str:
    m = re.search(r"Build Time:\s*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})", info or "")
    return m.group(1) if m else ""


def _read_version(folder_path: str, info: str = "") -> str:
    """Версия сборки: суффикс "__<ver>" в имени папки, иначе PROJECT_VER/release."""
    name = os.path.basename(folder_path)
    if "__" in name:
        ver = name.split("__", 1)[1].strip()
        if ver:
            return ver
    vf = os.path.join(folder_path, "version.txt")
    if os.path.isfile(vf):
        try:
            with open(vf, encoding="utf-8", errors="replace") as f:
                ver = f.read().strip()
            if ver:
                return ver
        except OSError:
            pass
    return "latest"


def _split_variant(raw_key: str):
    """firmware_esp32_oled__custom3 -> ("esp32_oled", "custom3")."""
    if "__" in raw_key:
        base, ver = raw_key.split("__", 1)
        return VARIANT_ALIAS.get(base, base), ver or "latest"
    return VARIANT_ALIAS.get(raw_key, raw_key), ""


def list_firmwares():
    """Все сборки: [{variant: Variant(key, chip, [Firmware, ...по свежести])}].

    firmware_<variant>          -> текущая сборка (версия "latest")
    firmware_<variant>__<ver>   -> сохранённая сборка version=<ver>
    Внутри варианта прошивки отсортированы по Build Time (свежая первой).
    """
    manifest = load_manifest_parts()
    by_variant = {}
    for folder_path in sorted(glob.glob(os.path.join(ROOT, "firmware_*"))):
        if not os.path.isdir(folder_path):
            continue
        raw_key = os.path.basename(folder_path).replace("firmware_", "")
        key, suffix_ver = _split_variant(raw_key)
        if key not in VARIANT_CHIP:
            continue
        chip = VARIANT_CHIP[key]
        app = os.path.join(folder_path, "esp32_nat_router.bin")
        if not os.path.isfile(app):
            continue
        parts = manifest.get(os.path.basename(folder_path))
        if not parts:
            parts = [(BOOTLOADER_OFFSET[chip], os.path.join(folder_path, "bootloader.bin"))]
            parts += [(off, os.path.join(folder_path, name)) for off, name in OTHER_OFFSETS]
        parts = [(off, path) for off, path in parts if os.path.isfile(path)]
        if not any(path == app for _, path in parts):
            parts.append(("0x20000", app))
        info_path = os.path.join(folder_path, "build_info.txt")
        info = ""
        if os.path.isfile(info_path):
            try:
                with open(info_path, encoding="utf-8", errors="replace") as f:
                    info = f.read().strip()
            except OSError:
                pass
        version = _read_version(folder_path, info)
        by_variant.setdefault(key, Variant(key, chip)).firmwares.append(
            Firmware(key, chip, os.path.basename(folder_path), parts, info, version))

    for variant in by_variant.values():
        # Свежая первой; записи без Build Time — в конце
        variant.firmwares.sort(key=lambda fw: (_read_build_time(fw.info) or "0"), reverse=True)

    order = list(VARIANT_CHIP)
    return sorted(by_variant.values(), key=lambda v: order.index(v.key) if v.key in order else 99)


def newest_firmware(variants):
    """Самый свежий вариант (для пометки 👑) по Build Time."""
    best, best_time = None, ""
    for variant in variants:
        for fw in variant.firmwares:
            t = _read_build_time(fw.info)
            if t and t > best_time:
                best, best_time = variant, t
    return best



def find_esptool():
    """Возвращает (команда-список, версия) или (None, причина)."""
    candidates = []
    for name in ("esptool", "esptool.py"):
        exe = shutil.which(name)
        if exe:
            candidates.append([exe])
    candidates.append([sys.executable, "-m", "esptool"])
    envs = [
        os.path.join(os.path.expanduser("~"), ".espressif", "python_env", "*", "Scripts", "python.exe"),
        os.path.join(os.environ.get("SystemDrive", "C:") + os.sep, "Espressif", "python_env", "*", "Scripts", "python.exe"),
        os.path.join(os.environ.get("SystemDrive", "C:") + os.sep, "Espressif", "tools", "*", "python_env", "*", "Scripts", "python.exe"),
    ]
    if os.environ.get("IDF_PYTHON_ENV_PATH"):
        envs.insert(0, os.path.join(os.environ["IDF_PYTHON_ENV_PATH"], "Scripts", "python.exe"))
    for pattern in envs:
        for py in glob.glob(pattern):
            candidates.append([py, "-m", "esptool"])

    for cmd in candidates:
        try:
            r = subprocess.run(cmd + ["version"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=10)
            if r.returncode == 0:
                ver = (r.stdout or r.stderr).strip().splitlines()[0] if (r.stdout or r.stderr).strip() else "?"
                return cmd, ver
        except (OSError, subprocess.SubprocessError):
            continue
    return None, "esptool не найден. Установи: pip install esptool"


def list_ports():
    try:
        from serial.tools import list_ports as lp
    except ImportError:
        return [], "pyserial не установлен (pip install pyserial)"
    ports = []
    for p in lp.comports():
        desc = (f"{p.description} [{p.vid:04X}:{p.pid:04X}]" if p.vid and p.pid else p.description)
        ports.append((p.device, desc or "Без описания"))
    return ports, None


def esptool_major(ver: str) -> int:
    m = re.search(r"v?(\d+)\.", ver or "")
    return int(m.group(1)) if m else 4


def build_cmd(esp_cmd, esp_ver, fw, port, baud, erase, subcmd):
    cmd = list(esp_cmd) + [
        "--chip", fw.chip,
        "--port", port,
        "--baud", str(baud),
        "--before", "default_reset",
        "--after", "hard_reset",
    ]
    if erase:
        return cmd + ["erase-flash" if esptool_major(esp_ver) >= 5 else "erase_flash"]
    cmd.append(subcmd)
    cmd.append("-z")
    for off, path in fw.parts:
        cmd += [off, path]
    return cmd


def run_command(cmd, emit):
    """Запускает esptool, потоково отдаёт строки и проценты в emit."""
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    emit("log", ">>> " + " ".join(f'"{c}"' if " " in c else c for c in cmd), "DIM")
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace", env=env, bufsize=1)
    pct_re = re.compile(r"\(?(\d{1,3})\s*%\)?")
    for line in proc.stdout:
        line = line.rstrip("\r\n")
        if not line:
            continue
        tag = "OK" if ("Successfully" in line or "Hash of data verified" in line or "Hard resetting" in line) else "INFO"
        if "error" in line.lower() or "failed" in line.lower() or "timed out" in line.lower():
            tag = "ERR"
        emit("log", line, tag)
        m = pct_re.search(line)
        if m and ("Writing" in line or "Erasing" in line or "%" in line):
            emit("progress", min(100, max(0, int(m.group(1)))))
    proc.wait()
    return proc.returncode


def do_flash(esp_cmd, esp_ver, fw, port, baud, erase, fallback, emit):
    subcmd = "write-flash" if esptool_major(esp_ver) >= 5 else "write_flash"
    tag = f"{fw.key} / {fw.version}"
    emit("status", f"Прошивка {tag} → {port} ({baud} бод)...")
    emit("progress", 0)
    attempts = [(baud, False)]
    if fallback and baud != 115200:
        attempts.append((115200, False))
    elif fallback and erase:
        attempts.append((baud, True))

    for idx, (cur_baud, force_reset) in enumerate(attempts):
        if idx:
            emit("log", "", "INFO")
            emit("log", f"[-] Не получилось на {baud} бод, пробую {cur_baud}...", "WARN")
            emit("status", f"Повторная попытка: {cur_baud} бод...")
            emit("progress", 0)
        if erase:
            rc = run_command(build_cmd(esp_cmd, esp_ver, fw, port, cur_baud, True, subcmd), emit)
            if rc != 0:
                continue
            emit("progress", 25)
        rc = run_command(build_cmd(esp_cmd, esp_ver, fw, port, cur_baud, False, subcmd), emit)
        if rc == 0:
            emit("progress", 100)
            emit("log", "", "INFO")
            emit("log", f"[+] ГОТОВО! Прошивка {tag} залита на {port}", "OK")
            emit("status", "Готово ✅")
            emit("done", True)
            return True
    emit("log", "", "INFO")
    emit("log", "[-] Прошивка не удалась. Проверь:", "ERR")
    emit("log", "  • драйвер CP210x / CH340 и что кабель передаёт данные, не только заряжает", "ERR")
    emit("log", "  • зажми кнопку BOOT на плате на время подключения (режим загрузки)", "ERR")
    emit("log", "  • выбран правильный вариант прошивки под твой чип", "ERR")
    emit("status", "Ошибка прошивки ❌")
    emit("done", False)
    return False


def do_monitor(port, emit, stop_event):
    import serial
    emit("log", f"=== Монитор {port} @ {MONITOR_BAUD} бод (Ctrl+C / кнопка «Стоп») ===", "OK")
    try:
        with serial.Serial(port, MONITOR_BAUD, timeout=0.2) as ser:
            while not stop_event.is_set():
                try:
                    data = ser.read(256)
                except serial.SerialException as e:
                    emit("log", f"Порт отключился: {e}", "ERR")
                    break
                if data:
                    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").rstrip("\n")
                    for line in text.split("\n"):
                        emit("monitor", line)
    except (OSError, serial.SerialException) as e:
        emit("log", f"Не удалось открыть {port}: {e}", "ERR")
    finally:
        emit("log", "=== Монитор остановлен ===", "DIM")
        emit("monitor_stopped", True)


def resolve_firmware(variants, key, version=None):
    """Найти прошивку по варианту и (опционально) версии.

    version=None -> самая свежая;
    "latest"/""  -> папка firmware_<key> (или самая свежая, если её нет);
    иначе        -> точное совпадение: "custom4", "v2.5.0-custom4" и т.п.
    """
    key = VARIANT_ALIAS.get(key, key)
    variant = next((v for v in variants if v.key == key), None)
    if variant is None:
        return None, f"Нет варианта '{key}'. Доступны: {', '.join(v.key for v in variants)}"
    if not version:
        return variant.latest, None
    want = version.strip().lower()
    if want in ("latest", "current", "last"):
        raw = next((fw for fw in variant.firmwares if "__" not in fw.folder), None)
        return (raw or variant.latest), None
    for fw in variant.firmwares:
        candidates = {fw.version.lower(), fw.version.lower().lstrip("v")}
        for m in re.finditer(r"custom(\d+)", fw.version, re.IGNORECASE):
            candidates.add(m.group(1))
            candidates.add("custom" + m.group(1))
            candidates.add("v2.5.0-custom" + m.group(1))
        if want in candidates or want == fw.version.lower():
            return fw, None
    vers = ", ".join(fw.version for fw in variant.firmwares)
    return None, f"У '{key}' нет версии '{version}'. Есть: {vers}"


def cli_main(args):
    ports, err = list_ports()
    variants = list_firmwares()
    if args.list:
        log_line("Порты:", "INFO")
        for dev, desc in ports or [("—", err or "не найдены")]:
            log_line(f"  {dev}: {desc}")
        log_line("Прошивки:", "INFO")
        crowned = newest_firmware(variants)
        crown_key = crowned.key if crowned else None
        for variant in variants:
            crown = "👑 " if variant.key == crown_key else "   "
            log_line(f"{crown}{variant.key} ({variant.chip}) — {len(variant.firmwares)} версий:")
            for i, fw in enumerate(variant.firmwares):
                mark = "*" if i == 0 else " "
                bt = _read_build_time(fw.info) or "нет Build Time"
                log_line(f"     {mark} {fw.version:<22} {bt}   {fw.folder}/")
    return 0
    if err:
        log_line(err, "ERR")
        return 1
    esp_cmd, esp_ver = find_esptool()
    if not esp_cmd:
        log_line(esp_ver, "ERR")
        return 1
    log_line(f"esptool: {esp_ver}", "INFO")
    if not variants:
        log_line("Не найдены папки firmware_* с esp32_nat_router.bin", "ERR")
        return 1
    key = args.variant or "esp32"
    fw, why = resolve_firmware(variants, key, getattr(args, "version", None))
    if not fw:
        log_line(why, "ERR")
        return 1
    log_line(f"Выбрана сборка: {fw.key} / {fw.version}  ({fw.folder}/)", "INFO")
    port = args.port
    if not port:
        if len(ports) == 1:
            port = ports[0][0]
        else:
            log_line("Укажи --port COMx. Найдены: " + ", ".join(p for p, _ in ports), "ERR")
            return 1
    emit = lambda kind, *vals: (
        log_line(vals[0], vals[1]) if kind == "log" else None
    )
    ok = do_flash(esp_cmd, esp_ver, fw, port, args.baud, args.erase, not args.no_fallback, emit)
    if ok and args.monitor:
        try:
            stop = threading.Event()
            do_monitor(port, emit, stop)
        except KeyboardInterrupt:
            pass
    return 0 if ok else 1


def gui_main():
    import tkinter as tk
    from tkinter import ttk, scrolledtext, messagebox

    class App:
        def __init__(self, root):
            self.root = root
            self.root.title("ESP32 NAT Router — Прошивальщик")
            self.root.geometry("840x640")
            self.root.minsize(700, 520)
            self.q = queue.Queue()
            self.busy = False
            self.monitor_stop = threading.Event()
            self.monitor_running = False
            self.esptool, self.esp_ver = find_esptool()
            self.variants = list_firmwares()
            self.variant_by_label = {}
            self.fw_by_version = {}
            self._build_ui()
            self.refresh_ports()
            self.root.after(80, self._poll)

        def _build_ui(self):
            style = ttk.Style()
            try:
                style.theme_use("clam")
            except tk.TclError:
                pass
            style.configure("TFrame", background="#f4f6f9")
            style.configure("TLabelframe", background="#f4f6f9", bordercolor="#cdd5df")
            style.configure("TLabelframe.Label", background="#f4f6f9", foreground="#243447", font=("Segoe UI", 10, "bold"))
            style.configure("TLabel", background="#f4f6f9", foreground="#243447", font=("Segoe UI", 10))
            style.configure("TButton", font=("Segoe UI", 10, "bold"), padding=6)
            style.configure("Accent.TButton", font=("Segoe UI", 11, "bold"), padding=9,
                            background="#2563eb", foreground="#ffffff")
            style.map("Accent.TButton", background=[("active", "#1d4ed8"), ("disabled", "#9db4e8")])

            root = self.root
            root.configure(bg="#f4f6f9")
            head = tk.Frame(root, bg="#1e293b", height=62)
            head.pack(fill="x")
            head.pack_propagate(False)
            tk.Label(head, text="⚡ ESP32 NAT Router — Прошивка", bg="#1e293b", fg="#f8fafc",
                     font=("Segoe UI", 15, "bold")).pack(side="left", padx=18)
            self.tool_lbl = tk.Label(head, text="", bg="#1e293b", fg="#93c5fd", font=("Segoe UI", 9))
            self.tool_lbl.pack(side="right", padx=18)
            self.tool_lbl.config(text=f"esptool: {self.esp_ver}" if self.esptool else "esptool: НЕ НАЙДЕН")

            body = ttk.Frame(root, padding=12)
            body.pack(fill="both", expand=True)

            # Порт
            f_port = ttk.LabelFrame(body, text=" 1. Подключение ", padding=10)
            f_port.pack(fill="x", pady=(0, 8))
            ttk.Label(f_port, text="COM-порт:").pack(side="left", padx=(0, 8))
            self.port_var = tk.StringVar()
            self.port_cb = ttk.Combobox(f_port, textvariable=self.port_var, state="readonly", width=48)
            self.port_cb.pack(side="left", fill="x", expand=True, padx=(0, 8))
            ttk.Button(f_port, text="Обновить", command=self.refresh_ports).pack(side="left")
            self.port_cb.bind("<<ComboboxSelected>>", lambda e: self.update_info())

            # Прошивка
            f_fw = ttk.LabelFrame(body, text=" 2. Прошивка ", padding=10)
            f_fw.pack(fill="x", pady=(0, 8))
            row = ttk.Frame(f_fw)
            row.pack(fill="x")
            ttk.Label(row, text="Вариант:").pack(side="left", padx=(0, 8))
            self.fw_var = tk.StringVar()
            self.fw_cb = ttk.Combobox(row, textvariable=self.fw_var, state="readonly", width=40)
            crowned = newest_firmware(self.variants)
            self.crown_key = crowned.key if crowned else None
            labels = []
            for variant in self.variants:
                crown = "👑 " if variant.key == self.crown_key else ""
                label = f"{crown}{VARIANT_LABEL.get(variant.key, variant.key)}  [{variant.chip}]"
                self.variant_by_label[label] = variant
                labels.append(label)
            self.fw_cb["values"] = labels
            if labels:
                self.fw_cb.current(next((i for i, l in enumerate(labels) if l.startswith("👑 ")), 0))
            self.fw_cb.pack(side="left", fill="x", expand=True, padx=(0, 8))
            self.fw_cb.bind("<<ComboboxSelected>>", lambda e: self.on_variant_change())

            # Версия (все сохранённые сборки варианта, свежая сверху)
            vrow = ttk.Frame(f_fw)
            vrow.pack(fill="x", pady=(6, 0))
            ttk.Label(vrow, text="Версия:").pack(side="left", padx=(0, 8))
            self.ver_var = tk.StringVar()
            self.ver_cb = ttk.Combobox(vrow, textvariable=self.ver_var, state="readonly", width=40)
            self.ver_cb.pack(side="left", fill="x", expand=True, padx=(0, 8))
            self.ver_cb.bind("<<ComboboxSelected>>", lambda e: self.update_info())
            if not self.esptool:
                ttk.Button(vrow, text="Установить esptool", command=self.install_esptool).pack(side="left")

            opts = ttk.Frame(f_fw)
            opts.pack(fill="x", pady=(8, 0))
            ttk.Label(opts, text="Скорость:").pack(side="left", padx=(0, 6))
            self.baud_var = tk.StringVar(value="921600")
            ttk.Combobox(opts, textvariable=self.baud_var, values=[str(b) for b in BAUD_CHOICES],
                         state="readonly", width=10).pack(side="left", padx=(0, 18))
            self.erase_var = tk.BooleanVar(value=False)
            ttk.Checkbutton(opts, text="Стереть флеш перед прошивкой", variable=self.erase_var).pack(side="left", padx=(0, 18))
            self.fallback_var = tk.BooleanVar(value=True)
            ttk.Checkbutton(opts, text="Повтор на 115200 при ошибке", variable=self.fallback_var).pack(side="left")

            self.info_lbl = ttk.Label(f_fw, text="", foreground="#64748b", font=("Consolas", 9),
                                      justify="left", wraplength=790)
            self.info_lbl.pack(fill="x", pady=(8, 0))

            # Кнопки
            bar = ttk.Frame(body)
            bar.pack(fill="x", pady=(0, 8))
            self.flash_btn = ttk.Button(bar, text="⚡ ПРОШИТЬ", style="Accent.TButton", command=self.start_flash)
            self.flash_btn.pack(side="left", padx=(0, 8))
            self.monitor_btn = ttk.Button(bar, text="▶ Монитор COM", command=self.toggle_monitor)
            self.monitor_btn.pack(side="left", padx=(0, 8))
            ttk.Button(bar, text="Очистить лог", command=lambda: self.log_text.delete("1.0", "end")).pack(side="left")
            self.status_var = tk.StringVar(value="Готов к работе")
            ttk.Label(bar, textvariable=self.status_var, foreground="#2563eb",
                      font=("Segoe UI", 10, "bold")).pack(side="right")

            self.prog = ttk.Progressbar(body, mode="determinate", maximum=100)
            self.prog.pack(fill="x", pady=(0, 8))

            # Лог
            f_log = ttk.LabelFrame(body, text=" Лог ", padding=6)
            f_log.pack(fill="both", expand=True)
            self.log_text = scrolledtext.ScrolledText(f_log, wrap="word", font=("Consolas", 9),
                                                      bg="#0f172a", fg="#e2e8f0", insertbackground="#e2e8f0",
                                                      relief="flat", padx=8, pady=6)
            self.log_text.pack(fill="both", expand=True)
            for tag, color in [("INFO", "#cbd5e1"), ("OK", "#4ade80"), ("ERR", "#f87171"),
                               ("WARN", "#fbbf24"), ("DIM", "#64748b"), ("MON", "#93c5fd")]:
                self.log_text.tag_config(tag, foreground=color)

            self.log("Программа готова. Подключи ESP32 по USB и выбери нужную прошивку.", "DIM")
            self.on_variant_change()

        def log(self, text, tag="INFO"):
            self.log_text.insert("end", text + "\n", tag)
            self.log_text.see("end")

        def emit(self, kind, *vals):
            self.q.put((kind, vals))

        def _poll(self):
            try:
                while True:
                    kind, vals = self.q.get_nowait()
                    if kind == "log":
                        self.log(vals[0], vals[1] if len(vals) > 1 else "INFO")
                    elif kind == "monitor":
                        self.log(vals[0], "MON")
                    elif kind == "status":
                        self.status_var.set(vals[0])
                    elif kind == "progress":
                        self.prog["value"] = vals[0]
                    elif kind == "done":
                        self.busy = False
                        self.flash_btn["state"] = "normal"
                        self.prog["value"] = 0 if not vals[0] else 100
                    elif kind == "monitor_stopped":
                        self.monitor_running = False
                        self.monitor_btn.config(text="▶ Монитор COM")
            except queue.Empty:
                pass
            self.root.after(80, self._poll)

        def refresh_ports(self):
            ports, err = list_ports()
            self.ports = ports
            items = [f"{dev} — {desc}" for dev, desc in ports]
            self.port_cb["values"] = items
            if items:
                if self.port_var.get() not in items:
                    self.port_cb.current(0)
            else:
                self.port_var.set("")
                self.port_cb["values"] = [err or "Порты не найдены — подключи ESP32"]
                self.port_cb.current(0)
            self.update_info()

        def current_variant(self):
            return self.variant_by_label.get(self.fw_var.get())

        def on_variant_change(self):
            variant = self.current_variant()
            ver_labels = []
            self.fw_by_version = {}
            if variant:
                for i, fw in enumerate(variant.firmwares):
                    bt = _read_build_time(fw.info)
                    tag = "👑 " if i == 0 else "   "
                    label = f"{tag}{fw.version}" + (f"  ({bt})" if bt else "")
                    self.fw_by_version[label] = fw
                    ver_labels.append(label)
            self.ver_cb["values"] = ver_labels
            if ver_labels:
                self.ver_cb.current(0)
            self.update_info()

        def current_fw(self):
            return self.fw_by_version.get(self.ver_var.get())

        def current_port(self):
            val = self.port_var.get()
            return val.split(" — ")[0] if " — " in val else ""

        def update_info(self):
            fw = self.current_fw()
            if not fw:
                self.info_lbl.config(text="Папки firmware_* не найдены.")
                return
            crown = "👑 " if fw.key == getattr(self, "crown_key", None) else ""
            lines = [f"{crown}Чип: {fw.chip}   Папка: {fw.folder}/   Версия: {fw.version}   Файлов: {len(fw.parts)}"]
            for off, path in fw.parts:
                try:
                    sz = os.path.getsize(path)
                    size_s = f"{sz / 1024:.1f} КБ" if sz < 1024 * 1024 else f"{sz / 1024 / 1024:.2f} МБ"
                except OSError:
                    size_s = "?"
                lines.append(f"  {off:<8} {os.path.basename(path):<26} {size_s}")
            if "Build Time:" in fw.info:
                for l in fw.info.splitlines():
                    if l.startswith(("Build Time:", "Git Hash:")):
                        lines.append(l.strip())
            # Инфо по экрану для кастомных сборок
            if fw.key == "esp32_oled":
                lines.append("  ---")
                lines.append("  Wemos Lolin OLED config:")
                lines.append("  • SSD1306 128x64 I2C (0x3C)")
                lines.append("  • SDA GPIO25 / SCL GPIO26")
                lines.append("  • 5 стр. x 5 с: DOWN/UP GB → CLIENTS → UPTIME → RSSI → RATE/HEAP/SSID/CH")
            elif fw.key == "tdisplay":
                lines.append("  ---")
                lines.append("  TTGO T-Display config:")
                lines.append("  • ST7789 240x135 SPI")
                lines.append("  • Hyper bright white (0xFFFF)")
                lines.append("  • Backlight GPIO4: ON (max)")
                lines.append("  • 3 стр. x 5 с: DOWN/UP GB → CLIENTS → UPTIME")
                lines.append("  • No color output - white only")
            self.info_lbl.config(text="\n".join(lines))

        def start_flash(self):
            if self.busy:
                return
            if not self.esptool:
                messagebox.showerror("Нет esptool", "Установи esptool (кнопка «Установить esptool» или pip install esptool).")
                return
            port = self.current_port()
            fw = self.current_fw()
            if not port:
                messagebox.showerror("Нет порта", "Подключи ESP32 по USB и нажми «Обновить».")
                return
            if not fw:
                messagebox.showerror("Нет прошивки", "Выбери вариант прошивки.")
                return
            if self.monitor_running:
                self.toggle_monitor()
            baud = int(self.baud_var.get())
            erase = self.erase_var.get()
            self.busy = True
            self.flash_btn["state"] = "disabled"
            self.log("", "INFO")
            self.log(f"=== Старт: {fw.key} / {fw.version} ({fw.chip}) → {port} @ {baud} ===", "OK")
            threading.Thread(target=do_flash,
                             args=(self.esptool, self.esp_ver, fw, port, baud, erase,
                                   self.fallback_var.get(), self.emit),
                             daemon=True).start()

        def toggle_monitor(self):
            if self.monitor_running:
                self.monitor_stop.set()
                return
            port = self.current_port()
            if not port:
                messagebox.showerror("Нет порта", "Выбери COM-порт.")
                return
            self.monitor_stop.clear()
            self.monitor_running = True
            self.monitor_btn.config(text="■ Стоп монитор")
            threading.Thread(target=do_monitor, args=(port, self.emit, self.monitor_stop), daemon=True).start()

        def install_esptool(self):
            self.status_var.set("Устанавливаю esptool...")
            self.log(">>> pip install esptool", "DIM")

            def job():
                r = subprocess.run([sys.executable, "-m", "pip", "install", "esptool"],
                                   capture_output=True, text=True, encoding="utf-8", errors="replace")
                for line in (r.stdout + r.stderr).splitlines():
                    self.emit("log", line, "OK" if r.returncode == 0 else "ERR")
                if r.returncode == 0:
                    cmd, ver = find_esptool()
                    self.esptool, self.esp_ver = cmd, ver
                    self.tool_lbl.config(text=f"esptool: {ver or 'готов'}")
                    self.emit("status", "esptool установлен ✅")
                else:
                    self.emit("status", "Ошибка установки esptool")

            threading.Thread(target=job, daemon=True).start()

    root = tk.Tk()
    App(root)
    root.mainloop()


def main():
    p = argparse.ArgumentParser(description="Прошивка ESP32 NAT Router")
    p.add_argument("--port", "-p", help="COM-порт, например COM3")
    p.add_argument("--variant", "-v", default="esp32", help="вариант прошивки (esp32, esp32s3, esp32c3, esp32_oled, ...)")
    p.add_argument("--version", "-V", default=None,
                   help="версия сборки: latest | custom4 | v2.5.0-custom4 (по умолчанию самая свежая)")
    p.add_argument("--baud", "-b", type=int, default=921600, help="скорость прошивки")
    p.add_argument("--erase", action="store_true", help="стереть флеш перед прошивкой")
    p.add_argument("--monitor", "-m", action="store_true", help="открыть монитор после прошивки")
    p.add_argument("--no-fallback", action="store_true", help="не повторять на 115200")
    p.add_argument("--list", "-l", action="store_true", help="показать порты и прошивки")
    args = p.parse_args()
    if args.list or args.port:
        sys.exit(cli_main(args))
    gui_main()


if __name__ == "__main__":
    main()
