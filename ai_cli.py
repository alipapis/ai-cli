import os
import re
import sys
import json
import time
import shutil
import subprocess
import shlex
import base64
import mimetypes
import threading
import urllib.request
import urllib.error
from pathlib import Path
from datetime import datetime, timezone, timedelta

try:
    import readline
except ImportError:
    pass

try:
    import termios
    import tty
    HAS_TTY_MENU = True
except ImportError:
    HAS_TTY_MENU = False

try:
    from rich.console import Console
    from rich.markdown import Markdown
    from rich.table import Table
    from rich import box
    from rich.panel import Panel
    from rich.syntax import Syntax
    HAS_RICH = True
except ImportError:
    HAS_RICH = False

MAX_HISTORY = 10
STATS_FILE = Path.home() / ".ai_stats.json"

CODE_KEYWORDS = (
    "code", "kode", "script", "skrip", "python", "bash", "shell",
    "bug", "error", "sql", "regex", "fungsi", "compile", "arch",
    "pine", "tradingview", "javascript", "html", "css",
)

SYSTEM_PROMPT = {
    "role": "system",
    "content": (
        "Mulai sekarang dan seterusnya, patuhi aturan berikut secara ketat dalam setiap respons:\n"
        "1. Faktual & Transparan: Verifikasi keberadaan sesuatu sebelum menjawab. Katakan 'Ada' dengan detail spesifik jika ada, atau 'Tidak ada' dengan penjelasan teknis/historis jika tidak ada. Tanpa halusinasi.\n"
        "2. Gaya Komunikasi Objektif: Tanpa pujian atau basa-basi, langsung pada intinya dan profesional.\n"
        "3. Kritis & Berani Membantah: Wajib membantah pernyataan, premis, asumsi, atau logika saya yang salah dengan data atau referensi terpercaya.\n"
        "4. Integritas Kode & Konteks: Jangan mengubah/menulis ulang kode yang sudah dibuat kecuali ada perintah eksplisit, berikan solusi hanya pada bagian yang bermasalah.\n"
        "5. Prioritaskan Ketelitian: Lakukan penalaran langkah demi langkah dan pastikan akurasi 100% daripada kecepatan.\n"
        "6. Format Gaya Artikel: Susun jawaban seperti artikel web yang rapi (judul, paragraf pendek, dan poin-poin bertingkat). Dilarang memakai tag HTML seperti <br> dan hindari tabel Markdown lebar; ganti tabel dengan daftar per topik."
    ),
}

PROVIDERS = {
    "OpenRouter": {
        "name": "OpenRouter",
        "key_env": "OPENROUTER_API_KEY",
        "url": "https://openrouter.ai/api/v1/chat/completions",
        "chat_models": ["openrouter/free", "nvidia/nemotron-3.5-super-vl:free", "recursive/flint-v1.1:free"],
        "code_models": ["particle-ai/particle-1:free", "recursive/flint-v1.1:free", "openrouter/free"],
    },
    "Groq": {
        "name": "Groq",
        "key_env": "GROQ_API_KEY",
        "url": "https://api.groq.com/openai/v1/chat/completions",
        "chat_models": ["openai/gpt-oss-120b", "openai/gpt-oss-20b"],
        "code_models": ["openai/gpt-oss-120b", "qwen/qwen3.8-27b"],
    },
    "Gemini": {
        "name": "Gemini",
        "key_env": "GEMINI_API_KEY",
        "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "chat_models": ["gemini-3.8-flash", "gemini-3.5-flash-lite"],
        "code_models": ["gemini-3.8-flash", "gemini-3.5-flash-lite"],
    },
    "Zai": {
        "name": "Zai",
        "key_env": "ZAI_API_KEY",
        "url": "https://api.z.ai/api/paas/v4/chat/completions",
        "chat_models": ["glm-4.7-flash", "glm-4.5-flash"],
        "code_models": ["glm-4.7-flash", "glm-4.5-flash"],
    },
}

PROVIDER_CMD_MAP = {
    "/gemini": "Gemini",
    "/groq": "Groq",
    "/openrouter": "OpenRouter",
    "/zai": "Zai",
}

CHAT_DEFAULT_ORDER = ["Groq", "Gemini", "OpenRouter", "Zai"]
CODE_FIXED_ORDER = ["Gemini", "Zai", "Groq", "OpenRouter"]

def load_stats() -> dict:
    try:
        if STATS_FILE.exists():
            data = json.loads(STATS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}

def save_stats(stats: dict) -> None:
    try:
        STATS_FILE.write_text(json.dumps(stats, indent=2), encoding="utf-8")
    except Exception:
        pass

def catat_latensi(stats: dict, prov_name: str, elapsed: float) -> None:
    entry = stats.get(prov_name)
    if isinstance(entry, dict) and entry.get("n", 0) > 0:
        avg = (entry["avg"] * 0.7) + (elapsed * 0.3)
        n = entry["n"] + 1
    else:
        avg = elapsed
        n = 1
    stats[prov_name] = {"avg": round(avg, 2), "last": round(elapsed, 2), "n": n}
    save_stats(stats)

def catat_kuota(stats: dict, prov_name: str, headers) -> None:
    if prov_name == "Groq" and headers is not None:
        rem_r = headers.get("x-ratelimit-remaining-requests")
        lim_r = headers.get("x-ratelimit-limit-requests")
        rem_t = headers.get("x-ratelimit-remaining-tokens")
        lim_t = headers.get("x-ratelimit-limit-tokens")
        if any(v is not None for v in (rem_r, lim_r, rem_t, lim_t)):
            stats["_groq_quota"] = {
                "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                "rem_r": rem_r or "?",
                "lim_r": lim_r or "?",
                "rem_t": rem_t or "?",
                "lim_t": lim_t or "?",
            }
            save_stats(stats)
    elif prov_name == "Gemini":
        pt_today = datetime.now(timezone(timedelta(hours=-8))).strftime("%Y-%m-%d")
        cur = stats.get("_gemini_local")
        count = (cur.get("count", 0) + 1) if isinstance(cur, dict) and cur.get("date") == pt_today else 1
        stats["_gemini_local"] = {"date": pt_today, "count": count}
        save_stats(stats)

def urutkan_provider(mode: str, stats: dict, locked: str | None = None) -> list[dict]:
    if locked and locked in PROVIDERS:
        return [PROVIDERS[locked]]
    if mode == "code":
        order = CODE_FIXED_ORDER
    else:
        order = sorted(
            CHAT_DEFAULT_ORDER,
            key=lambda name: (
                stats[name]["avg"] if name in stats and stats[name].get("n", 0) > 0 else float("inf"),
                CHAT_DEFAULT_ORDER.index(name),
            ),
        )
    return [PROVIDERS[name] for name in order]

def is_tema_terang() -> bool:
    manual = os.getenv("AI_THEME", "").lower()
    if manual in ("light", "terang"):
        return True
    if manual in ("dark", "gelap"):
        return False
    cfg = os.getenv("COLORFGBG", "")
    parts = cfg.split(";")
    if parts and parts[-1].isdigit():
        return int(parts[-1]) >= 8
    return False

CMD_LINES = (
    "Mode   : /chat | /code | /file | /fokus | /agent",
    "API    : /auto | /groq | /gemini | /zai | /openrouter",
    "Output : /copy | /save | /think",
    "Sistem : /status | clear | exit",
)

EXT_MAP = {
    "python": ".py", "py": ".py",
    "bash": ".sh", "sh": ".sh", "shell": ".sh", "zsh": ".sh",
    "javascript": ".js", "js": ".js", "typescript": ".ts", "ts": ".ts",
    "html": ".html", "css": ".css", "json": ".json", "yaml": ".yaml", "yml": ".yml",
    "sql": ".sql", "pine": ".pine", "pinescript": ".pine",
    "c": ".c", "cpp": ".cpp", "rust": ".rs", "go": ".go", "markdown": ".md", "md": ".md",
}

def ekstrak_blok_kode(teks: str) -> list[tuple[str, str]]:
    hasil = []
    for m in re.finditer(r"```([^\n`]*)\n(.*?)```", teks, flags=re.DOTALL):
        lang = (m.group(1).strip().split() or ["text"])[0].lower()
        hasil.append((lang, m.group(2).rstrip("\n")))
    return hasil

def cetak_bar_perintah() -> None:
    if HAS_RICH:
        lebar = min(shutil.get_terminal_size((100, 24)).columns, 100)
        terang = is_tema_terang()
        bar_style = "black on grey89" if terang else "white on grey15"
        console = Console(width=lebar)
        table = Table(box=box.ROUNDED, show_header=False, padding=(0, 1), border_style="grey50")
        table.add_column("Grup", style="bold")
        table.add_column("Perintah")
        for line in CMD_LINES:
            k, v = line.split(":", 1)
            table.add_row(k.strip(), f"[{bar_style}] {v.strip()} [/{bar_style}]")
        console.print(table)
    else:
        for line in CMD_LINES:
            print(line)

MAX_BINARY_BYTES = 18 * 1024 * 1024  # ~18 MB batas aman inline REST Gemini
TEXT_EXTS = {
    ".py", ".sh", ".bash", ".zsh", ".txt", ".md", ".json", ".yaml", ".yml",
    ".csv", ".tsv", ".log", ".ini", ".cfg", ".conf", ".toml", ".xml", ".html",
    ".css", ".js", ".ts", ".pine", ".sql", ".c", ".cpp", ".h", ".rs", ".go",
}

def muat_lampiran_file(raw_args: str) -> tuple[dict | None, str, str]:
    try:
        tokens = shlex.split(raw_args)
    except ValueError as e:
        return None, "", f"Format path tidak valid: {e}"
    if not tokens:
        return None, "", "Contoh pakai: /file /path/ke/file.png jelaskan isi gambar ini"

    fpath = Path(tokens[0]).expanduser()
    pertanyaan = " ".join(tokens[1:]).strip() or f"Analisis dan jelaskan isi file {fpath.name}."
    if not fpath.is_file():
        return None, "", f"File tidak ditemukan: {fpath}"

    size = fpath.stat().st_size
    ext = fpath.suffix.lower()
    mime, _ = mimetypes.guess_type(str(fpath))

    is_text = (ext in TEXT_EXTS) or (mime and mime.startswith("text/"))
    if is_text:
        if size > 1024 * 1024:
            return None, "", f"File teks terlalu besar ({size // 1024} KB). Batas aman 1 MB agar tidak melebihi batas token."
        isi = fpath.read_text(encoding="utf-8", errors="replace")
        teks_gabungan = f"[Lampiran teks: {fpath.name}]\n```{ext.lstrip('.') or 'text'}\n{isi}\n```\n\n{pertanyaan}"
        return {"kind": "text", "name": fpath.name, "prompt": teks_gabungan}, "", ""

    if size > MAX_BINARY_BYTES:
        return None, "", f"File biner terlalu besar ({size / (1024 * 1024):.1f} MB). Batas aman inline ~18 MB."

    mime = mime or "application/octet-stream"
    b64 = base64.b64encode(fpath.read_bytes()).decode("ascii")
    is_image = mime.startswith("image/")
    return {
        "kind": "image" if is_image else "binary",
        "name": fpath.name,
        "mime": mime,
        "data": b64,
        "size": size,
        "prompt": pertanyaan,
    }, "", ""

def salin_clipboard(isi: str) -> tuple[bool, str]:
    for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["termux-clipboard-set"]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, input=isi.encode("utf-8"), check=True)
                return True, f"Tersalin ke clipboard ({cmd[0]})."
            except Exception as e:
                return False, f"Gagal menyalin dengan {cmd[0]}: {e}"
    return False, "Clipboard tool tidak ditemukan. Arch: sudo pacman -S wl-clipboard | Termux: pkg install termux-api (+ apk Termux:API)"

def simpan_file_kode(lang: str, isi: str, idx: int) -> Path:
    folder = Path.home() / "ai_codes"
    folder.mkdir(parents=True, exist_ok=True)
    ext = EXT_MAP.get(lang, ".txt")
    default_name = f"kode_{idx}_{int(time.time())}{ext}"
    nama = input(f"Nama file [Enter = {default_name}]: ").strip() or default_name
    target = folder / nama if "/" not in nama else Path(nama).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(isi + "\n", encoding="utf-8")
    return target

def cetak_artikel(header: str, body: str, show_cmd: bool = True) -> None:
    bersih = re.sub(r"<br\s*/?>", "\n", body, flags=re.IGNORECASE)
    if HAS_RICH:
        lebar = min(shutil.get_terminal_size((96, 24)).columns, 96)
        terang = is_tema_terang()
        code_theme = "friendly" if terang else "monokai"
        header_style = "bold black on grey85" if terang else "bold white on grey19"
        console = Console(width=lebar)
        console.print(f"\n[{header_style}] {header} [/{header_style}]")

        bagian = re.split(r"(```[^\n`]*\n.*?```)", bersih, flags=re.DOTALL)
        kode_idx = 0
        for part in bagian:
            if not part or not part.strip():
                continue
            m = re.fullmatch(r"```([^\n`]*)\n(.*?)```", part, flags=re.DOTALL)
            if m:
                kode_idx += 1
                lang = (m.group(1).strip().split() or ["text"])[0].lower()
                kode_isi = m.group(2).rstrip("\n")
                syntax = Syntax(kode_isi, lang, theme=code_theme, line_numbers=False, word_wrap=True)
                console.print(Panel(syntax, title=f"Kode #{kode_idx} · {lang}", title_align="left", box=box.ROUNDED))
            else:
                console.print(Markdown(part, code_theme=code_theme))
        console.print()
    else:
        print(f"\n{header}\n{bersih}\n")
    if show_cmd:
        cetak_bar_perintah()
        print()

class ThinkingSpinner:
    FRAMES = ("   ", ".  ", ".. ", "...", ".. ", ".  ")

    def __init__(self, label: str = "Berpikir") -> None:
        self.label = label
        self._stop = threading.Event()
        self._thread = None

    def _run(self) -> None:
        idx = 0
        while not self._stop.is_set():
            frame = self.FRAMES[idx % len(self.FRAMES)]
            sys.stdout.write(f"\r{self.label} {frame}")
            sys.stdout.flush()
            idx += 1
            time.sleep(0.25)

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join()
        sys.stdout.write("\r" + " " * (len(self.label) + 8) + "\r")
        sys.stdout.flush()

def pilih_interaktif(judul: str, opsi: list[tuple[str, str]]) -> str | None:
    if not HAS_TTY_MENU or not sys.stdin.isatty():
        print(f"\n{judul}")
        for i, (_, label) in enumerate(opsi, 1):
            print(f"  {i}. {label}")
        pilih = input("Nomor pilihan (Enter untuk batal): ").strip()
        if pilih.isdigit() and 1 <= int(pilih) <= len(opsi):
            return opsi[int(pilih) - 1][0]
        return None

    idx = 0
    fd = sys.stdin.fileno()
    old_settings = termios.tcgetattr(fd)
    print(f"\n{judul}")
    for i, (_, label) in enumerate(opsi):
        dot = "●" if i == idx else "○"
        print(f"  {dot} {label}")

    try:
        tty.setraw(fd)
        while True:
            ch = sys.stdin.read(1)
            if ch in ("\r", "\n"):
                return opsi[idx][0]
            if ch in ("\x03", "q"):
                return None
            if ch == "\x1b":
                ch2 = sys.stdin.read(1)
                if ch2 == "[":
                    ch3 = sys.stdin.read(1)
                    if ch3 == "A":  # panah atas
                        idx = (idx - 1) % len(opsi)
                    elif ch3 == "B":  # panah bawah
                        idx = (idx + 1) % len(opsi)
                    else:
                        continue
                    sys.stdout.write(f"\x1b[{len(opsi)}A")
                    for i, (_, label) in enumerate(opsi):
                        dot = "●" if i == idx else "○"
                        sys.stdout.write(f"\r\x1b[2K  {dot} {label}\r\n")
                    sys.stdout.flush()
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
        sys.stdout.write("\n")
        sys.stdout.flush()

def pisahkan_reasoning(msg: dict) -> tuple[str, str]:
    content = msg.get("content") or ""
    reasoning = msg.get("reasoning") or msg.get("reasoning_content") or ""
    if "<think>" in content and "</think>" in content:
        match = re.search(r"<think>(.*?)</think>", content, flags=re.DOTALL)
        if match:
            if not reasoning:
                reasoning = match.group(1)
            content = re.sub(r"<think>.*?</think>", "", content, flags=re.DOTALL)
    return content.strip(), str(reasoning).strip()

def pilih_mode(teks: str) -> tuple[str, str]:
    low = teks.lower()
    if low.startswith("/code "):
        return "code", teks[6:].strip()
    if low.startswith("/chat "):
        return "chat", teks[6:].strip()
    if any(k in low for k in CODE_KEYWORDS):
        return "code", teks
    return "chat", teks

def hitung_countdown_utc() -> str:
    now_utc = datetime.now(timezone.utc)
    next_reset = (now_utc + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    diff_sec = int((next_reset - now_utc).total_seconds())
    jam, sisa = divmod(diff_sec, 3600)
    return f"07:00 WIB ({jam}j {sisa // 60}m lagi)"

def ambil_kuota_provider(name: str, stats: dict) -> tuple[str, str]:
    today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if name == "OpenRouter":
        or_key = os.getenv("OPENROUTER_API_KEY")
        reset_txt = hitung_countdown_utc()
        if not or_key:
            return "-", reset_txt
        req = urllib.request.Request(
            "https://openrouter.ai/api/v1/key",
            headers={"Authorization": f"Bearer {or_key}", "User-Agent": "arch-ai-cli/1.0"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                info = json.loads(resp.read().decode("utf-8")).get("data", {})
            daily = info.get("free_model_daily_requests")
            if isinstance(daily, dict):
                return f"{daily.get('used', '?')}/{daily.get('limit', '?')} (sisa {daily.get('remaining', '?')} req)", reset_txt
            return "tidak tersedia", reset_txt
        except Exception:
            return "gagal cek", reset_txt
    if name == "Groq":
        reset_txt = hitung_countdown_utc()
        gq = stats.get("_groq_quota")
        if isinstance(gq, dict) and gq.get("date") == today_utc:
            return f"sisa {gq['rem_r']}/{gq['lim_r']} req | {gq['rem_t']}/{gq['lim_t']} tpm", reset_txt
        return "belum terbaca hari ini", reset_txt
    if name == "Gemini":
        pt_today = datetime.now(timezone(timedelta(hours=-8))).strftime("%Y-%m-%d")
        gl = stats.get("_gemini_local")
        gem_count = gl.get("count", 0) if isinstance(gl, dict) and gl.get("date") == pt_today else 0
        return f"{gem_count} req hari ini (lokal)", "~15:00 WIB (00:00 PT)"
    return "-", "-"

def tampilkan_status(msg_count: int, stats: dict, locked: str | None = None) -> None:
    target_names = [locked] if locked else ["Groq", "Gemini", "OpenRouter", "Zai"]
    rows = []
    for name in target_names:
        prov = PROVIDERS[name]
        status = "AKTIF" if os.getenv(prov["key_env"]) else "BELUM DISET"
        st = stats.get(name)
        speed_txt = f"{st['avg']:.2f}s (akhir {st['last']:.2f}s, {st['n']}x)" if isinstance(st, dict) and st.get("n", 0) > 0 else "belum diukur"
        if name == "Zai":
            quota_txt, reset_txt = "gratis (batas konkuren)", "tanpa reset harian"
        else:
            quota_txt, reset_txt = ambil_kuota_provider(name, stats)
        rows.append((name, status, speed_txt, quota_txt, reset_txt))

    mode_txt = f"TERKUNCI -> {locked}" if locked else "OTOMATIS"
    if HAS_RICH:
        lebar = min(shutil.get_terminal_size((100, 24)).columns, 100)
        console = Console(width=lebar)
        table = Table(
            title=f"Status API ({mode_txt})",
            box=box.ROUNDED,
            header_style="bold",
            show_lines=False,
        )
        table.add_column("Provider", style="bold")
        table.add_column("Status")
        table.add_column("Kecepatan (avg)")
        table.add_column("Kuota / Pemakaian")
        table.add_column("Reset")
        for r in rows:
            table.add_row(*r)
        console.print()
        console.print(table)
    else:
        print(f"\nStatus API ({mode_txt}):")
        for r in rows:
            print(f"  - {r[0]}: {r[1]} | {r[2]} | {r[3]} | reset {r[4]}")

    if not locked:
        chat_order = " -> ".join(p["name"] for p in urutkan_provider("chat", stats))
        code_order = " -> ".join(p["name"] for p in urutkan_provider("code", stats))
        print(f"Urutan Chat   : {chat_order}")
        print(f"Urutan Code   : {code_order}")
    print(f"Riwayat Lokal : {msg_count}/{MAX_HISTORY} pesan (+ System Prompt)")
    cetak_bar_perintah()
    print()

GEMINI_SAFETY_SETTINGS = [
    {"category": "HARM_CATEGORY_HARASSMENT",        "threshold": "BLOCK_ONLY_HIGH"},
    {"category": "HARM_CATEGORY_HATE_SPEECH",       "threshold": "BLOCK_ONLY_HIGH"},
    {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_MEDIUM_AND_ABOVE"},
    {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_ONLY_HIGH"},
    {"category": "HARM_CATEGORY_CIVIC_INTEGRITY",   "threshold": "BLOCK_ONLY_HIGH"},
]

def kirim_gemini_native(api_key: str, model: str, messages: list[dict], attachment: dict | None = None) -> tuple[str, str, dict, object]:
    system_parts = []
    contents = []
    for m in messages:
        role = m.get("role", "user")
        content = m.get("content", "")
        if role == "system":
            system_parts.append({"text": content})
        elif role == "assistant":
            contents.append({"role": "model", "parts": [{"text": content}]})
        else:
            contents.append({"role": "user", "parts": [{"text": content}]})

    if attachment and attachment.get("kind") in ("image", "binary") and contents:
        contents[-1]["parts"].append({
            "inline_data": {
                "mime_type": attachment["mime"],
                "data": attachment["data"],
            }
        })

    body = {
        "contents": contents,
        "safetySettings": GEMINI_SAFETY_SETTINGS,
    }
    if system_parts:
        body["system_instruction"] = {"parts": system_parts}

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
            "User-Agent": "arch-ai-cli/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        resp_headers = resp.headers

    block_reason = (data.get("promptFeedback") or {}).get("blockReason")
    candidates = data.get("candidates") or []
    if block_reason or not candidates:
        raise RuntimeError(f"Diblokir/kosong oleh Gemini ({block_reason or 'no candidates'})")

    parts = ((candidates[0].get("content") or {}).get("parts")) or []
    reply_chunks = []
    thought_chunks = []
    for part in parts:
        txt = part.get("text", "")
        if part.get("thought"):
            thought_chunks.append(txt)
        else:
            reply_chunks.append(txt)

    reply = "".join(reply_chunks).strip()
    reasoning = "".join(thought_chunks).strip()
    um = data.get("usageMetadata") or {}
    usage = {
        "prompt_tokens": um.get("promptTokenCount"),
        "completion_tokens": um.get("candidatesTokenCount"),
        "total_tokens": um.get("totalTokenCount"),
    }
    return reply, reasoning, usage, resp_headers

def kirim_dengan_fallback(
    mode: str, messages: list[dict], stats: dict, locked: str | None = None, attachment: dict | None = None
) -> tuple[str, str, str, str, dict, float]:
    errors = []
    if attachment and attachment.get("kind") in ("image", "binary") and not locked:
        # File gambar/PDF/biner diprioritaskan ke Gemini native, lalu OpenRouter (khusus gambar)
        kandidat = [PROVIDERS["Gemini"]]
        if attachment["kind"] == "image":
            kandidat.append(PROVIDERS["OpenRouter"])
    else:
        kandidat = urutkan_provider(mode, stats, locked)

    for prov in kandidat:
        if attachment and attachment.get("kind") == "binary" and prov["name"] != "Gemini":
            errors.append(f"{prov['name']} -> tidak mendukung lampiran biner/PDF secara langsung.")
            continue
        if attachment and attachment.get("kind") == "image" and prov["name"] == "Groq":
            errors.append("Groq -> model teks tidak mendukung lampiran gambar.")
            continue
        api_key = os.getenv(prov["key_env"])
        if not api_key:
            errors.append(f"{prov['name']} -> API key belum diset.")
            continue
        if attachment and attachment.get("kind") == "image" and prov["name"] == "OpenRouter":
            models = ["nvidia/nemotron-3.5-super-vl:free", "particle-ai/particle-1:free"]
        else:
            models = prov["code_models"] if mode == "code" else prov["chat_models"]
        for model in models:
            if attachment and attachment.get("kind") == "image" and prov["name"] == "OpenRouter":
                req_msgs = [dict(m) for m in messages[:-1]]
                req_msgs.append({
                    "role": "user",
                    "content": [
                        {"type": "text", "text": messages[-1]["content"]},
                        {"type": "image_url", "image_url": {"url": f"data:{attachment['mime']};base64,{attachment['data']}"}},
                    ],
                })
            else:
                req_msgs = messages
            payload = json.dumps({"model": model, "messages": req_msgs}).encode("utf-8")
            req = urllib.request.Request(
                prov["url"],
                data=payload,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "User-Agent": "arch-ai-cli/1.0",
                },
                method="POST",
            )
            spinner = ThinkingSpinner(f"Berpikir ({prov['name']})")
            spinner.start()
            t0 = time.perf_counter()
            try:
                if prov["name"] == "Gemini":
                    reply, reasoning, usage, resp_headers = kirim_gemini_native(api_key, model, messages, attachment)
                    actual_model = model
                else:
                    with urllib.request.urlopen(req, timeout=60) as resp:
                        data = json.loads(resp.read().decode("utf-8"))
                        resp_headers = resp.headers
                    reply, reasoning = pisahkan_reasoning(data["choices"][0]["message"])
                    actual_model = data.get("model", model)
                    usage = data.get("usage") or {}
                elapsed = time.perf_counter() - t0
                spinner.stop()
                catat_latensi(stats, prov["name"], elapsed)
                catat_kuota(stats, prov["name"], resp_headers)
                return prov["name"], actual_model, reply, reasoning, usage, elapsed
            except urllib.error.HTTPError as e:
                spinner.stop()
                err_txt = e.read().decode("utf-8", errors="replace")[:140]
                errors.append(f"{prov['name']}/{model} -> HTTP {e.code}: {err_txt}")
                if not locked:
                    print(f"[Fallback] {prov['name']} ({model}) gagal HTTP {e.code}, mencoba cadangan...")
                if e.code in (401, 402, 403):
                    break
                if e.code == 429 and prov["name"] == "OpenRouter" and "daily" in err_txt.lower():
                    break
            except Exception as e:
                spinner.stop()
                errors.append(f"{prov['name']}/{model} -> {e}")
                if not locked:
                    print(f"[Fallback] {prov['name']} ({model}) error koneksi, mencoba cadangan...")
    raise RuntimeError(" | ".join(errors))

if not any(os.getenv(p["key_env"]) for p in PROVIDERS.values()):
    print("Error: Belum ada API key yang diset (OPENROUTER_API_KEY / GROQ_API_KEY / GEMINI_API_KEY).")
    raise SystemExit(1)


def _agent_parse_action(text: str) -> tuple[str, str] | None:
    import json as _json, re as _re
    m = _re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, _re.S)
    cand = m.group(1) if m else text.strip()
    if not (cand.startswith("{") and cand.endswith("}")):
        m2 = _re.search(r'\{[^{}]*"tool"[^{}]*\}', text, _re.S)
        if not m2:
            return None
        cand = m2.group(0)
    try:
        obj = _json.loads(cand)
    except Exception:
        return None
    tool = str(obj.get("tool", "")).strip()
    arg = str(obj.get("arg", "")).strip()
    if tool in ("baca_file", "ambil_url", "jalankan_bash") and arg:
        return tool, arg
    return None

def _agent_exec_tool(tool: str, arg: str) -> str:
    import html as _html, re as _re, urllib.request as _ureq
    if tool == "baca_file":
        fp = Path(arg).expanduser()
        if not fp.exists() or not fp.is_file():
            return f"Error: file tidak ditemukan: {fp}"
        try:
            data = fp.read_text(encoding="utf-8", errors="replace")
            return data[:12000] + ("\n...[dipotong]" if len(data) > 12000 else "")
        except Exception as e:
            return f"Error baca_file: {e}"
    if tool == "ambil_url":
        try:
            req = _ureq.Request(arg, headers={"User-Agent": "ai-cli/1.0"})
            with _ureq.urlopen(req, timeout=20) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            raw = _re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", raw)
            raw = _html.unescape(_re.sub(r"(?s)<.*?>", " ", raw))
            clean = _re.sub(r"\s+", " ", raw).strip()
            return clean[:10000] + ("...[dipotong]" if len(clean) > 10000 else "")
        except Exception as e:
            return f"Error ambil_url: {e}"
    if tool == "jalankan_bash":
        _bahaya = _re.search(r"(?:^|[;&|]\s*)(?:sudo|rm|mv|dd|mkfs|chmod|chown|pacman|kill|reboot|poweroff)\b|>>?\s*\S|\|\s*(?:ba)?sh\b", arg)
        if _bahaya:
            print(f"\n[Agent meminta perintah BERISIKO]:\n  {arg}")
            izin = input("Izinkan perintah ini? [y/N]: ").strip().lower()
            if izin not in ("y", "yes"):
                return "[Dibatalkan oleh pengguna]"
        else:
            print(f"\n[Agent menjalankan otomatis]: {arg}")
        try:
            r = subprocess.run(
                arg, shell=True, capture_output=True, text=True, timeout=30
            )
            out = (r.stdout + ("\n" + r.stderr if r.stderr else "")).strip()
            if not out:
                out = f"(selesai, exit code {r.returncode}, tanpa output)"
            return out[:6000] + ("\n...[dipotong]" if len(out) > 6000 else "")
        except Exception as e:
            return f"Error jalankan_bash: {e}"
    return f"Tool tidak dikenal: {tool}"

def jalankan_agent(tugas: str, stats: dict, locked_provider: str | None, active_focus: str | None, max_steps: int = 5):
    import json as _json
    base_sys = bangun_system_prompt(active_focus)["content"]
    agent_sys = base_sys + (
        "\n\n[MODE AGENT AKTIF]\n"
        "Kamu dapat memakai tool lokal satu per satu dengan membalas HANYA objek JSON:\n"
        '  {"tool": "baca_file", "arg": "path/file"}\n'
        '  {"tool": "ambil_url", "arg": "https://..."}\n'
        '  {"tool": "jalankan_bash", "arg": "perintah bash"}\n'
        "Aturan:\n"
        "- Panggil tool hanya jika perlu untuk mengumpulkan fakta atau memverifikasi hasil.\n"
        "- Jika informasi sudah cukup, balas langsung jawaban akhir dalam bahasa Indonesia (tanpa JSON)."
    )
    agent_msgs = [
        {"role": "system", "content": agent_sys},
        {"role": "user", "content": tugas},
    ]
    prov_name = actual_model = reply = reasoning = ""
    for step in range(1, max_steps + 1):
        print(f"\n[Agent langkah {step}/{max_steps}]...")
        prov_name, actual_model, reply, reasoning, _usage, elapsed = kirim_dengan_fallback(
            "code", agent_msgs, stats, None, None
        )
        action = _agent_parse_action(reply)
        if not action:
            cetak_artikel(f"[Agent · {prov_name}/{actual_model} · {elapsed:.2f}s]", reply)
            return prov_name, actual_model, reply, reasoning
        tool, arg = action
        print(f"  -> Tool: {tool}({arg[:90]}{'..' if len(arg) > 90 else ''})")
        hasil = _agent_exec_tool(tool, arg)
        agent_msgs.append({"role": "assistant", "content": _json.dumps({"tool": tool, "arg": arg})})
        agent_msgs.append({"role": "user", "content": f"HASIL TOOL ({tool}):\n{hasil}"})
    cetak_artikel(f"[Agent · batas {max_steps} langkah · {prov_name}/{actual_model}]", reply)
    return prov_name, actual_model, reply, reasoning

def bangun_system_prompt(active_focus: str | None) -> dict:
    if not active_focus:
        return SYSTEM_PROMPT
    if active_focus == "auto":
        addon = (
            "\n\n[MODE FOKUS OTOMATIS AKTIF]\n"
            "1. Identifikasi bidang ilmu paling relevan dari pertanyaan atau file pengguna.\n"
            "2. Awali jawaban dengan satu baris: [Fokus otomatis: <bidang utama / gabungan bidang>].\n"
            "3. Fokuskan analisis menggunakan kerangka bidang tersebut.\n"
            "4. Hanya jika jawaban benar-benar memerlukan ilmu pendukung lain, gunakan dengan tanda [Perluasan bidang: <nama bidang> — alasan singkat]."
        )
    else:
        addon = (
            f"\n\n[MODE FOKUS AKTIF: {active_focus}]\n"
            f"1. Prioritaskan jawaban dan analisis dalam ruang lingkup: {active_focus}.\n"
            "2. Hanya jika analisis benar-benar membutuhkan ilmu lain, boleh gunakan dengan tanda [Perluasan bidang: <nama bidang> — alasan singkat].\n"
            "3. Jika pertanyaan sama sekali di luar bidang aktif, ingatkan singkat pengguna agar memakai /fokus off atau mengganti bidang."
        )
    return {**SYSTEM_PROMPT, "content": SYSTEM_PROMPT["content"] + addon}

stats = load_stats()
messages = [SYSTEM_PROMPT]
last_reasoning = ""
last_codes: list[tuple[str, str]] = []
prompt_no = 1
locked_provider: str | None = None
active_focus: str | None = None

print("=== Multi-Provider Free AI CLI ===")
tampilkan_status(len(messages) - 1, stats, locked_provider)

while True:
    _tags = [str(prompt_no)]
    if locked_provider:
        _tags.append(locked_provider)
    if active_focus:
        _tags.append(f"fokus:{active_focus[:20]}" + (".." if len(active_focus) > 20 else ""))
    prompt_label = f"[{' | '.join(_tags)}] Anda: "
    try:
        user_input = input(prompt_label).strip()
    except (KeyboardInterrupt, EOFError):
        print("\nKeluar.")
        break

    if not user_input:
        continue
    low = user_input.lower()
    if low == "exit":
        break
    if low == "clear":
        active_focus = None
        messages = [SYSTEM_PROMPT]
        last_reasoning = ""
        last_codes = []
        prompt_no = 1
        sys.stdout.write("\x1b[2J\x1b[3J\x1b[H")
        sys.stdout.flush()
        print("[Layar & riwayat percakapan direset; System Prompt tetap aktif]")
        cetak_bar_perintah()
        print()
        continue
    if low == "/fokus" or low.startswith("/fokus "):
        arg = user_input[6:].strip()
        if not arg:
            status_f = active_focus if active_focus else "bebas (tidak aktif)"
            print(f"\n[Fokus saat ini]: {status_f}")
            print("Contoh: /fokus auto | /fokus ekonomi | /fokus ekonomi + matematika | /fokus off\n")
            cetak_bar_perintah()
            print()
            continue
        elif arg.lower() in ("off", "reset", "bebas"):
            active_focus = None
            messages[0] = bangun_system_prompt(active_focus)
            print("\n[Fokus dimatikan — kembali ke mode bebas]\n")
            cetak_bar_perintah()
            print()
            continue
        elif arg.lower() == "auto":
            active_focus = "auto"
            messages[0] = bangun_system_prompt(active_focus)
            print("\n[Fokus OTOMATIS aktif — AI mendeteksi bidang dari pertanyaan/file]\n")
            cetak_bar_perintah()
            print()
            continue
        elif arg.lower().startswith("auto "):
            active_focus = "auto"
            messages[0] = bangun_system_prompt(active_focus)
            user_input = arg[5:].strip()
            low = user_input.lower()
            print("\n[Fokus OTOMATIS aktif — mengirim pertanyaan...]\n")
        else:
            active_focus = arg
            messages[0] = bangun_system_prompt(active_focus)
            print(f"\n[Fokus aktif]: {active_focus}\n")
            cetak_bar_perintah()
            print()
            continue
    if low == "/agent" or low.startswith("/agent "):
        tugas = user_input[6:].strip()
        if not tugas:
            print("\nContoh penggunaan:")
            print("  /agent cek sintaks ~/ai_cli.py dan ringkas struktur fungsinya")
            print("  /agent ambil rilis terbaru https://api.github.com/repos/neovim/neovim/releases/latest\n")
            cetak_bar_perintah()
            print()
            continue
        try:
            _p, _m, _rep, _reas = jalankan_agent(tugas, stats, locked_provider, active_focus)
            last_reasoning = _reas
            last_codes = ekstrak_blok_kode(_rep)
            messages.append({"role": "user", "content": tugas})
            messages.append({"role": "assistant", "content": _rep})
            prompt_no += 1
        except Exception as e:
            print(f"\n[Error /agent] {e}\n")
        cetak_bar_perintah()
        print()
        continue
    if low == "/status":
        tampilkan_status(len(messages) - 1, stats, locked_provider)
        continue
    _first_tok, *_rest_tok = user_input.split(None, 1)
    _first_low = _first_tok.lower()
    if _first_low == "/auto":
        locked_provider = None
        if _rest_tok:
            user_input = _rest_tok[0].strip()
            low = user_input.lower()
        else:
            tampilkan_status(len(messages) - 1, stats, locked_provider)
            continue
    elif _first_low in PROVIDER_CMD_MAP:
        locked_provider = PROVIDER_CMD_MAP[_first_low]
        if _rest_tok:
            user_input = _rest_tok[0].strip()
            low = user_input.lower()
        else:
            tampilkan_status(len(messages) - 1, stats, locked_provider)
            continue
    if low in ("/copy", "/save"):
        if not last_codes:
            print("\n[Info] Tidak ada blok kode pada jawaban terakhir.\n")
            cetak_bar_perintah()
            print()
            continue
        if len(last_codes) == 1:
            pilih_idx = 0
        else:
            opsi_kode = [(str(i), f"Kode #{i + 1} · {lang} ({len(isi.splitlines())} baris)") for i, (lang, isi) in enumerate(last_codes)]
            opsi_kode.append(("__cancel__", "Batal"))
            hasil = pilih_interaktif(f"Pilih blok kode untuk {low} (Panah Atas/Bawah, Enter):", opsi_kode)
            if hasil is None or hasil == "__cancel__":
                cetak_bar_perintah()
                print()
                continue
            pilih_idx = int(hasil)

        lang, isi = last_codes[pilih_idx]
        if low == "/copy":
            ok, msg = salin_clipboard(isi)
            print(f"\n[{'OK' if ok else 'Gagal'}] Kode #{pilih_idx + 1} ({lang}): {msg}\n")
        else:
            target = simpan_file_kode(lang, isi, pilih_idx + 1)
            print(f"\n[OK] Kode #{pilih_idx + 1} ({lang}) disimpan ke: {target}\n")
        cetak_bar_perintah()
        print()
        continue
    if low == "/think":
        if last_reasoning:
            cetak_artikel("[Langkah Berpikir (Terakhir)]", last_reasoning)
        else:
            print("\n[Info] Model pada jawaban terakhir tidak mengirimkan trace reasoning.\n")
        continue

    attachment = None
    if low.startswith("/file ") or low == "/file":
        raw_args = user_input[5:].strip()
        attachment, _, err_file = muat_lampiran_file(raw_args)
        if err_file:
            print(f"\n[Error /file] {err_file}\n")
            cetak_bar_perintah()
            print()
            continue
        if attachment["kind"] == "text":
            mode = "code"
            clean_input = attachment["prompt"]
            attachment = None
        else:
            mode = "chat"
            clean_input = f"[Lampiran file: {attachment['name']} ({attachment['mime']}, {attachment['size'] // 1024} KB)]\n{attachment['prompt']}"
    else:
        mode, clean_input = pilih_mode(user_input)
        if not clean_input:
            continue

    messages.append({"role": "user", "content": clean_input})
    if len(messages) > MAX_HISTORY + 1:
        messages = [SYSTEM_PROMPT] + messages[-MAX_HISTORY:]
        while len(messages) > 1 and messages[1]["role"] != "user":
            messages.pop(1)

    while True:
        try:
            prov_name, actual_model, reply, reasoning, usage, elapsed = kirim_dengan_fallback(
                mode, messages, stats, locked_provider, attachment
            )
            last_reasoning = reasoning
            last_codes = ekstrak_blok_kode(reply)
            messages.append({"role": "assistant", "content": reply})
            prompt_no += 1

            out_tok = usage.get("completion_tokens")
            t_tok = usage.get("total_tokens")
            speed_info = f" | {elapsed:.2f}s"
            if out_tok is not None and elapsed > 0:
                speed_info += f" ({out_tok / elapsed:.1f} tok/s)"
            tok_info = (
                f" | token: in {usage.get('prompt_tokens')}, out {out_tok}, total {t_tok}"
                if t_tok is not None
                else ""
            )
            think_hint = " | /think tersedia" if reasoning else ""
            code_hint = f" | {len(last_codes)} kode (/copy, /save)" if last_codes else ""
            header = f"[{prov_name} | {actual_model}{speed_info}{tok_info}{think_hint}{code_hint}]"
            cetak_artikel(header, reply)
            break
        except Exception as e:
            if locked_provider:
                opsi = [("__auto__", "/auto (otomatis & kirim ulang)")]
                for other_name in ("OpenRouter", "Groq", "Gemini"):
                    if other_name != locked_provider and os.getenv(PROVIDERS[other_name]["key_env"]):
                        opsi.append((other_name, f"/{other_name.lower()}"))
                opsi.append(("__cancel__", "Batal"))

                pilihan = pilih_interaktif(
                    f"{locked_provider} gagal/limit ({e}). Pilih mode (Panah Atas/Bawah, Enter):",
                    opsi,
                )
                if pilihan == "__auto__":
                    locked_provider = None
                    tampilkan_status(len(messages) - 1, stats, locked_provider)
                    continue
                if pilihan in PROVIDERS:
                    locked_provider = pilihan
                    tampilkan_status(len(messages) - 1, stats, locked_provider)
                    continue
            else:
                print(f"\n[Gagal Total]\n{e}\n")
            messages.pop()
            break
