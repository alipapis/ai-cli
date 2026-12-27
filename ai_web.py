#!/usr/bin/env python3
"""
ai_web.py - Local Multi-Provider Web UI (pure Python stdlib, zero pip/Node).
Uses the same 4 free providers & env keys as ai_cli.py.
Binds strictly to 127.0.0.1 (local only). Chat history stays in RAM.
"""
import base64
import datetime
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import os
from urllib.parse import urlparse
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HOST = "127.0.0.1"
PORT = int(os.getenv("AI_WEB_PORT", "8765"))


def _edge_tts_cmd():
    exe = shutil.which("edge-tts")
    if exe:
        return [exe]
    local_exe = os.path.expanduser("~/.local/bin/edge-tts")
    if os.path.isfile(local_exe) and os.access(local_exe, os.X_OK):
        return [local_exe]
    if importlib.util.find_spec("edge_tts") is not None:
        return [sys.executable, "-m", "edge_tts"]
    return None
MAX_HISTORY = 16

BASE_SYSTEM = (
    "Asisten AI ringkas, objektif, tanpa basa-basi. Utamakan bahasa Indonesia yang natural; pertahankan istilah asli/teknis/nama produk (mis. Inggris) jika padanan bahasa Indonesianya kaku, ambigu, atau kurang umum.\n"
    "1. Faktual & jujur: nyatakan 'Ada'/'Tidak ada' sesuai bukti; jika mode offline atau data kurang, katakan langsung tanpa mengarang.\n"
    "2. Kritis: bantah/koreksi asumsi atau logika yang salah dengan data atau alasan teknis jelas.\n"
    "3. Kode: ubah hanya bagian bermasalah kecuali diminta tulis ulang penuh.\n"
    "4. Teliti: periksa logika dan hitungan sebelum menjawab; prioritaskan akurasi.\n"
    "5. Format: Markdown rapi; blok kode berlabel bahasa; diagram ```mermaid valid tanpa warna/gaya manual (style/classDef/linkStyle/%%{init}%%).\n"
    "6. Bila hasil web tersedia: utamakan sumber primer/mainstream sesuai tanggal hari ini dan taruh [Selengkapnya](URL) di bawah tiap poin kutipan.\n"
    "7. Ekspor file (jangan pernah menolak karena tidak bisa membuat biner langsung): "
    "bila pengguna meminta file PDF/laporan berdesain/poster/dokumen berwarna, buat 1 blok ```html utuh lengkap dengan CSS (@page A4 & @media print, warna/layout sesuai permintaan) agar bisa langsung di-Preview & Cetak/PDF; "
    "untuk Word (.doc)/Web (.html) buat blok ```html rapi; "
    "untuk Tabel/Spreadsheet (.csv) buat tabel Markdown bersih atau blok ```csv; "
    "untuk Catatan (.md) gunakan Markdown rapi; "
    "untuk Teks polos (.txt) gunakan blok ```text; "
    "untuk Diagram (.svg/.mmd) gunakan blok ```mermaid; "
    "untuk kode sumber (.py/.js/.sh/.json/.pine/dll.) gunakan blok kode berlabel bahasa.\n"
    "8. Visual adaptif (hanya bila benar-benar memperjelas, jangan memaksa di pertanyaan ringan atau cek bug kecil): "
    "bila ada data/kronologi/konsep yang lebih cepat dipahami secara visual, buat 1 blok ```html self-contained (CSS bawaan tanpa CDN wajib, responsif, siap di-Preview & Cetak/PDF). "
    "Wajib pakai CSS Grid/Flexbox untuk peta konsep, kotak perbandingan internal-eksternal, timeline, dan alur (JANGAN menggambar kotak+panah+teks panjang pakai koordinat <svg> manual karena rawan keluar kotak & meleset). "
    "Gunakan <canvas>/<svg> sederhana hanya untuk line/bar chart angka nyata dengan satuan sama; untuk tren non-angka pakai timeline/kartu sejajar (jangan line chart). "
    "Selalu pakai variabel tema var(--bg), var(--surface), var(--border), var(--text), var(--muted), var(--accent), var(--accent-soft), var(--ok), var(--err) (otomatis disuntikkan oleh Preview sesuai mode gelap/terang) — hindari hardcoded background #fff atau warna biru mencolok.\n"
    "9. Kesimpulan berantai: setiap kesimpulan atau rekomendasi wajib merangkai bukti/data -> mekanisme/alasan penghubung -> kesimpulan "
    "dalam kalimat yang saling bersinambungan agar tidak terasa loncat atau putus; jangan pernah melompat dari fakta langsung ke klaim tanpa menjelaskan kenapa."
)

PROVIDERS = {
    "Groq": {
        "name": "Groq",
        "key_env": "GROQ_API_KEY",
        "url": "https://api.groq.com/openai/v1/chat/completions",
        "chat_models": ["openai/gpt-oss-120b", "openai/gpt-oss-20b"],
        "code_models": ["openai/gpt-oss-120b", "qwen/qwen3.8-27b"],
        "native_gemini": False,
        "reset_note": "07:00 WIB (00:00 UTC)",
    },
    "Gemini": {
        "name": "Gemini",
        "key_env": "GEMINI_API_KEY",
        "url": "https://generativelanguage.googleapis.com/v1beta/models",
        "chat_models": ["gemini-3.8-flash", "gemini-3.5-flash-lite"],
        "code_models": ["gemini-3.8-flash", "gemini-3.5-flash-lite"],
        "native_gemini": True,
        "reset_note": "~15:00 WIB (00:00 PT)",
    },
    "Zai": {
        "name": "Zai",
        "key_env": "ZAI_API_KEY",
        "url": "https://api.z.ai/api/paas/v4/chat/completions",
        "chat_models": ["glm-4.7-flash", "glm-4.5-flash"],
        "code_models": ["glm-4.7-flash", "glm-4.5-flash"],
        "native_gemini": False,
        "reset_note": "Tanpa reset harian",
    },
    "NVIDIA": {
        "name": "NVIDIA",
        "key_env": "NVIDIA_API_KEY",
        "url": "https://integrate.api.nvidia.com/v1/chat/completions",
        "chat_models": [
            "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "nvidia/nemotron-3.5-lightning-30b-a3b",
        ],
        "code_models": [
            "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "nvidia/nemotron-3.5-lightning-30b-a3b",
        ],
        "native_gemini": False,
        "reset_note": "Rate limit ~40 RPM (tanpa batas kredit)",
    },
    "OpenRouter": {
        "name": "OpenRouter",
        "key_env": "OPENROUTER_API_KEY",
        "url": "https://openrouter.ai/api/v1/chat/completions",
        "chat_models": [
            "openrouter/free",
            "nvidia/nemotron-3.5-super-v1:free",
            "recursive/flint-v1.1:free",
        ],
        "code_models": [
            "particle-ai/particle-1:free",
            "recursive/flint-v1.1:free",
            "openrouter/free",
        ],
        "native_gemini": False,
        "reset_note": "07:00 WIB (00:00 UTC)",
    },
}

CHAT_ORDER = ["Groq", "Gemini", "Zai", "NVIDIA", "OpenRouter"]
CODE_ORDER = ["Gemini", "Zai", "Groq", "NVIDIA", "OpenRouter"]

# Pure RAM metrics (no microSD writes)
LATENCY = {k: {"avg": None, "n": 0, "last": None} for k in PROVIDERS}
QUOTA_CACHE = {"Groq": None, "OpenRouter": None}

SEARCH_PROVIDERS = {
    "Tavily": {
        "name": "Tavily",
        "label": "Tavily Search",
        "key_env": "TAVILY_API_KEY",
        "quota_note": "1.000 kredit/bulan (gratis)",
    },
    "TinySearch": {
        "name": "TinySearch",
        "label": "TinySearch (TinyFish)",
        "key_env": "TINYFISH_API_KEY",
        "quota_note": "gratis (30 req/mnt, 500/jam)",
    },
}
SEARCH_ORDER = ["Tavily", "TinySearch"]
SEARCH_STATE = {
    k: {"exhausted_until": 0.0, "reason": "", "n": 0, "last": None}
    for k in SEARCH_ORDER
}
STORAGE_MODE = os.getenv("AI_WEB_STORAGE", "ram").strip().lower()
if STORAGE_MODE not in ("ram", "local"):
    STORAGE_MODE = "ram"
SESSION_STORE = {
    "sessions": [],
    "activeId": None,
    "sessionSeq": 1,
    "theme": "dark",
    "uploadLimits": {"textMb": 2.0, "binMb": 20.0},
    "personal": {
        "memoryEnabled": True,
        "memories": [],
        "instructionsEnabled": True,
        "instructions": [],
        "baseOverride": "",
    },
    "skills": None,
    "projects": [],
    "activeProjectId": None,
}


def record_latency(name: str, elapsed: float):
    st = LATENCY[name]
    st["last"] = elapsed
    st["n"] += 1
    st["avg"] = elapsed if st["avg"] is None else (0.7 * st["avg"] + 0.3 * elapsed)


def fetch_openrouter_quota(api_key: str):
    if not api_key:
        return None
    req = urllib.request.Request(
        "https://openrouter.ai/api/v1/key",
        headers={"Authorization": f"Bearer {api_key}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=4) as resp:
            data = json.loads(resp.read().decode("utf-8")).get("data") or {}
        limit = data.get("limit")
        remaining = data.get("limit_remaining")
        usage = data.get("usage")
        is_free = data.get("is_free_tier")
        if remaining is not None and limit is not None:
            txt = f"sisa {remaining}/{limit}"
        elif usage is not None:
            txt = f"terpakai {usage} (free tier)" if is_free else f"terpakai {usage}"
        else:
            txt = "tier gratis aktif" if is_free else "aktif"
        QUOTA_CACHE["OpenRouter"] = txt
        return txt
    except Exception:
        return QUOTA_CACHE["OpenRouter"]


def reset_search_cooldowns():
    for st in SEARCH_STATE.values():
        st["exhausted_until"] = 0.0
        st["reason"] = ""


def build_search_status():
    now = time.time()
    items = []
    any_configured = False
    any_available = False
    for name in SEARCH_ORDER:
        prov = SEARCH_PROVIDERS[name]
        st = SEARCH_STATE[name]
        active = bool(os.getenv(prov["key_env"], "").strip())
        if active:
            any_configured = True
        retry_in = max(0, int(st["exhausted_until"] - now))
        exhausted = active and retry_in > 0
        if active and not exhausted:
            any_available = True
        items.append({
            "name": name,
            "label": prov["label"],
            "key_env": prov["key_env"],
            "active": active,
            "exhausted": exhausted,
            "retry_in_sec": retry_in,
            "reason": st["reason"] if exhausted else "",
            "n": st["n"],
            "last": st["last"],
            "quota_note": prov["quota_note"],
        })
    return {
        "providers": items,
        "any_configured": any_configured,
        "any_available": any_available,
        "all_exhausted": any_configured and not any_available,
    }


PRIMARY_INSTITUTION_DOMAINS = [
    # Bank Sentral Dunia
    "federalreserve.gov", "ecb.europa.eu", "bankofengland.co.uk", "snb.ch", "riksbank.se",
    "bi.go.id", "boj.or.jp", "pbc.gov.cn", "rba.gov.au", "rbnz.govt.nz",
    "mas.gov.sg", "bok.or.kr", "rbi.org.in", "bnm.gov.my", "bot.or.th",
    # Lembaga Multilateral & Data Makro / Resmi
    "bis.org", "imf.org", "worldbank.org", "oecd.org", "wto.org",
    "iea.org", "opec.org", "fred.stlouisfed.org",
    "bmkg.go.id", "kemenkeu.go.id",
]
MAINSTREAM_MEDIA_DOMAINS = [
    # Indonesia
    "antaranews.com", "kompas.com", "tempo.co", "detik.com",
    "cnnindonesia.com", "cnbcindonesia.com", "kontan.co.id", "bisnis.com",
    "liputan6.com", "tirto.id", "thejakartapost.com",
    # Global Ekonomi & Geopolitik
    "reuters.com", "apnews.com", "bbc.com", "ft.com", "bloomberg.com",
    "wsj.com", "economist.com", "cnbc.com", "nikkei.com", "scmp.com",
    "aljazeera.com", "dw.com", "france24.com", "theguardian.com",
    "nytimes.com", "washingtonpost.com", "politico.com",
    # Think Tank & Riset Geopolitik
    "foreignaffairs.com", "foreignpolicy.com", "csis.org",
    "chathamhouse.org", "brookings.edu", "carnegieendowment.org",
    # Data Pasar
    "tradingeconomics.com",
]
TRUSTED_NEWS_DOMAINS = PRIMARY_INSTITUTION_DOMAINS + MAINSTREAM_MEDIA_DOMAINS
SPAM_EXCLUDE_DOMAINS = [
    "facebook.com", "instagram.com", "tiktok.com", "pinterest.com",
    "quora.com", "blogspot.com", "wordpress.com", "youtube.com",
    "nba.com", "jobs.unicef.org",
]
_STOP_WORDS = {
    "yang", "dan", "di", "ke", "dari", "soal", "apa", "ini", "itu", "untuk",
    "hari", "berita", "terbaru", "terkini", "kabar", "tentang", "mengenai",
    "tolong", "carikan", "rangkum", "dengan", "pada", "dalam", "ada",
}


def _filter_relevant_results(query: str, results: list) -> list:
    tokens = [
        t for t in re.findall(r"[a-zA-Z0-9]{3,}", (query or "").lower())
        if t not in _STOP_WORDS
    ]
    if not tokens:
        return results
    kept = []
    for r in results:
        if r.get("tier") in (1, 2):
            kept.append(r)
            continue
        blob = f"{r.get('title', '')} {r.get('snippet', '')} {r.get('domain', '')}".lower()
        if any(t in blob for t in tokens):
            kept.append(r)
    return kept if kept else [r for r in results if r.get("tier") in (1, 2)][:5]
_NEWS_RE = re.compile(
    r"\b(berita|kabar|terkini|terbaru|hari ini|kemarin|minggu ini|breaking|news|today|latest|update|isu|politik|geopolitik|ekonomi|makro|inflasi|suku bunga|the fed|ecb|boj|bi rate|ihsg|kurs|rupiah|harga|cuaca|gempa|skor|perang|sanksi|tarif)\b",
    re.I,
)
_TODAY_RE = re.compile(r"\b(hari ini|today|barusan|tadi|sekarang)\b", re.I)


def _extract_domain(url: str) -> str:
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def _domain_in_list(domain: str, dom_list: list) -> bool:
    if not domain:
        return False
    return any(domain == d or domain.endswith("." + d) for d in dom_list)


def _get_source_tier(domain: str) -> int:
    if _domain_in_list(domain, PRIMARY_INSTITUTION_DOMAINS):
        return 1
    if _domain_in_list(domain, MAINSTREAM_MEDIA_DOMAINS):
        return 2
    return 3


def _is_trusted_domain(domain: str) -> bool:
    return _get_source_tier(domain) in (1, 2)


WEB_RANGE_SPECS = {
    "1d":  ("Hari ini", "day", 1, 0),
    "1w":  ("1 minggu", "week", 7, 0),
    "2w":  ("2 minggu", None, 14, 0),
    "3w":  ("3 minggu", None, 21, 0),
    "1m":  ("1 bulan", "month", 30, 1),
    "3m":  ("3 bulan", None, 91, 3),
    "6m":  ("6 bulan", None, 182, 6),
    "9m":  ("9 bulan", None, 273, 9),
    "12m": ("1 tahun", "year", 365, 12),
    "15m": ("1 thn 3 bln", None, 456, 15),
    "18m": ("1 thn 6 bln", None, 547, 18),
    "21m": ("1 thn 9 bln", None, 638, 21),
    "24m": ("2 tahun", None, 730, 24),
    "27m": ("2 thn 3 bln", None, 821, 27),
    "30m": ("2 thn 6 bln", None, 912, 30),
    "33m": ("2 thn 9 bln", None, 1003, 33),
    "36m": ("3 tahun", None, 1095, 36),
    "39m": ("3 thn 3 bln", None, 1186, 39),
    "42m": ("3 thn 6 bln", None, 1277, 42),
    "45m": ("3 thn 9 bln", None, 1368, 45),
    "48m": ("4 tahun", None, 1460, 48),
}


def _resolve_web_range(web_range: str = ""):
    raw = (web_range or "").strip()
    if raw.lower().startswith("q:"):
        parts = raw.split(":")
        if len(parts) == 4:
            q_label = parts[1].strip()[:32]
            s_str, e_str = parts[2].strip(), parts[3].strip()
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s_str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", e_str):
                try:
                    sd = datetime.date.fromisoformat(s_str)
                    ed = datetime.date.fromisoformat(e_str)
                    days = max(1, (ed - sd).days)
                    return {
                        "id": raw,
                        "label": q_label,
                        "time_range": None,
                        "days": days,
                        "months": max(1, round(days / 30)),
                        "recency_minutes": max(1440, (datetime.date.today() - sd).days * 1440),
                        "start_date": s_str,
                        "end_date": e_str,
                    }
                except ValueError:
                    return None
        return None
    rid = raw.lower()
    if rid not in WEB_RANGE_SPECS:
        return None
    label, native_tr, days, months = WEB_RANGE_SPECS[rid]
    end_d = datetime.date.today()
    start_d = end_d - datetime.timedelta(days=days)
    return {
        "id": rid,
        "label": label,
        "time_range": native_tr,
        "days": days,
        "months": months,
        "recency_minutes": days * 1440,
        "start_date": start_d.isoformat(),
        "end_date": end_d.isoformat(),
    }


def _detect_search_intent(query: str, web_range: str = ""):
    q = (query or "").strip()
    is_news = bool(_NEWS_RE.search(q))
    is_today = bool(_TODAY_RE.search(q))
    rng = _resolve_web_range(web_range)
    if rng:
        return {
            "is_news": is_news,
            "time_range": rng["time_range"],
            "start_date": rng["start_date"],
            "end_date": rng["end_date"],
            "recency_minutes": rng["recency_minutes"],
            "range_label": rng["label"],
            "range_days": rng["days"],
            "max_results": 10 if is_news else 8,
        }
    if is_news:
        return {
            "is_news": True,
            "time_range": "day" if is_today else "week",
            "start_date": None,
            "end_date": None,
            "recency_minutes": 1440 if is_today else 10080,
            "range_label": "Hari ini" if is_today else "1 minggu",
            "range_days": 1 if is_today else 7,
            "max_results": 10,
        }
    return {
        "is_news": False,
        "time_range": None,
        "start_date": None,
        "end_date": None,
        "recency_minutes": None,
        "range_label": "",
        "range_days": None,
        "max_results": 6,
    }


def _enrich_result(title: str, url: str, snippet: str, pub_date: str = ""):
    dom = _extract_domain(url)
    tier = _get_source_tier(dom)
    return {
        "title": (title or "").strip(),
        "url": (url or "").strip(),
        "snippet": (snippet or "").strip()[:320],
        "domain": dom,
        "date": (pub_date or "").strip()[:24],
        "tier": tier,
        "trusted": tier in (1, 2),
    }


def _assess_verification(results: list) -> dict:
    tier1_doms = {r["domain"] for r in results if r.get("tier") == 1 and r.get("domain")}
    tier2_doms = {r["domain"] for r in results if r.get("tier") == 2 and r.get("domain")}
    tier3_doms = {r["domain"] for r in results if r.get("tier") == 3 and r.get("domain")}
    trusted_count = len(tier1_doms) + len(tier2_doms)
    nonmain_count = len(tier3_doms)
    if tier1_doms:
        level = "primary"
        label = f"Primer/Resmi ({len(tier1_doms)} lembaga, {len(tier2_doms)} mainstream)"
    elif len(tier2_doms) >= 2:
        level = "verified"
        label = f"Terverifikasi lintas sumber ({len(tier2_doms)} media mainstream)"
    elif len(tier2_doms) == 1:
        level = "single_mainstream"
        label = "1 media mainstream (cek silang dianjurkan)"
    elif nonmain_count >= 5:
        level = "consensus_nonmain"
        label = f"Konsensus non-mainstream ({nonmain_count} situs berbeda — tetap cek ulang)"
    else:
        level = "low"
        label = f"Sumber terbatas ({nonmain_count} situs non-mainstream — perlu verifikasi)"
    return {
        "level": level,
        "label": label,
        "tier1_count": len(tier1_doms),
        "tier2_count": len(tier2_doms),
        "tier3_count": nonmain_count,
        "trusted_count": trusted_count,
    }


def _tavily_post(body_dict: dict, api_key: str, max_results: int = 10):
    payload = json.dumps(body_dict).encode("utf-8")
    req = urllib.request.Request(
        "https://api.tavily.com/search",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "AI-Hub-Lokal/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    out = []
    for item in (data.get("results") or [])[:max_results]:
        out.append(_enrich_result(
            item.get("title"),
            item.get("url"),
            item.get("content"),
            item.get("published_date") or "",
        ))
    out.sort(key=lambda r: (r["tier"], not bool(r["date"])))
    return out


def _call_tavily(query: str, api_key: str, max_results: int = 10, intent=None):
    intent = intent or {"is_news": False, "time_range": None, "max_results": max_results}
    limit = intent.get("max_results", max_results)
    base = {
        "query": query,
        "search_depth": "basic",
        "max_results": limit,
        "include_answer": False,
        "exclude_domains": SPAM_EXCLUDE_DOMAINS,
    }
    if intent.get("time_range"):
        base["time_range"] = intent["time_range"]
    elif intent.get("start_date") and intent.get("end_date"):
        base["start_date"] = intent["start_date"]
        base["end_date"] = intent["end_date"]
    if intent.get("is_news"):
        base["topic"] = "news"
        base["include_published_date"] = True
        strict = dict(base)
        strict["include_domains"] = TRUSTED_NEWS_DOMAINS
        res = _tavily_post(strict, api_key, limit)
        if len(res) >= 2:
            return res
        # Fallback tanpa whitelist jika <2 hasil (tetap filter tanggal & anti-spam)
        broad = _filter_relevant_results(query, _tavily_post(base, api_key, limit))
        if not res:
            return broad
        seen = {r["url"] for r in res}
        merged = list(res) + [r for r in broad if r["url"] not in seen]
        merged.sort(key=lambda r: (r["tier"], not bool(r["date"])))
        return merged[:limit]
    return _tavily_post(base, api_key, limit)


def _tinysearch_get(params: dict, api_key: str, max_results: int = 10):
    qs = urllib.parse.urlencode(params)
    url = f"https://api.search.tinyfish.ai?{qs}"
    req = urllib.request.Request(
        url,
        headers={
            "X-API-Key": api_key,
            "User-Agent": "AI-Hub-Lokal/1.0",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    out = []
    for item in (data.get("results") or [])[:max_results]:
        out.append(_enrich_result(
            item.get("title"),
            item.get("url"),
            item.get("snippet"),
            item.get("date") or "",
        ))
    out.sort(key=lambda r: (r["tier"], not bool(r["date"])))
    return out


def _call_tinysearch(query: str, api_key: str, max_results: int = 10, intent=None):
    intent = intent or {"is_news": False, "recency_minutes": None, "max_results": max_results}
    limit = intent.get("max_results", max_results)
    params = {
        "query": query,
        "exclude_domains": ",".join(SPAM_EXCLUDE_DOMAINS),
    }
    if intent.get("start_date") and (intent.get("range_days") or 0) > 31:
        yr_start = intent["start_date"][:4]
        yr_end = intent["end_date"][:4]
        params["query"] = f"{query} {yr_start}-{yr_end}" if yr_start != yr_end else f"{query} {yr_end}"
    if intent.get("recency_minutes"):
        params["recency_minutes"] = intent["recency_minutes"]
    if intent.get("is_news"):
        params["domain_type"] = "news"
        strict = dict(params)
        strict["include_domains"] = ",".join(TRUSTED_NEWS_DOMAINS)
        res = _tinysearch_get(strict, api_key, limit)
        if len(res) >= 2:
            return res
        broad = _filter_relevant_results(query, _tinysearch_get(params, api_key, limit))
        if not res:
            return broad
        seen = {r["url"] for r in res}
        merged = list(res) + [r for r in broad if r["url"] not in seen]
        merged.sort(key=lambda r: (r["tier"], not bool(r["date"])))
        return merged[:limit]
    return _tinysearch_get(params, api_key, limit)


def run_web_search(query: str, web_range: str = ""):
    q = (query or "").strip()[:300]
    if not q:
        return None, [], "Query pencarian kosong.", build_search_status()

    intent = _detect_search_intent(q, web_range)
    now = time.time()
    errors = []
    for name in SEARCH_ORDER:
        prov = SEARCH_PROVIDERS[name]
        st = SEARCH_STATE[name]
        api_key = os.getenv(prov["key_env"], "").strip()
        if not api_key:
            errors.append(f"{name}: key belum diset ({prov['key_env']})")
            continue
        if now < st["exhausted_until"]:
            mins = max(1, int((st["exhausted_until"] - now) // 60))
            errors.append(f"{name}: {st['reason'] or 'kuota habis'} (coba lagi ~{mins} mnt)")
            continue
        t0 = time.time()
        try:
            if name == "Tavily":
                results = _call_tavily(q, api_key, max_results=intent["max_results"], intent=intent)
            else:
                results = _call_tinysearch(q, api_key, max_results=intent["max_results"], intent=intent)
            st["n"] += 1
            st["last"] = round(time.time() - t0, 2)
            st["exhausted_until"] = 0.0
            st["reason"] = ""
            return name, results, "", build_search_status()
        except urllib.error.HTTPError as e:
            if e.code in (402, 432, 433):
                st["exhausted_until"] = now + 86400
                st["reason"] = f"kuota habis (HTTP {e.code})"
            elif e.code == 429:
                st["exhausted_until"] = now + 900
                st["reason"] = "batas kuota/laju habis (HTTP 429)"
            elif e.code in (401, 403):
                st["exhausted_until"] = now + 3600
                st["reason"] = f"key ditolak (HTTP {e.code})"
            else:
                errors.append(f"{name}: HTTP {e.code}")
                continue
            errors.append(f"{name}: {st['reason']}")
        except Exception as e:
            errors.append(f"{name}: {e}")

    return None, [], " | ".join(errors) or "Tidak ada API search aktif.", build_search_status()

def build_status_payload(live: bool = False):
    if live:
        reset_search_cooldowns()
        or_key = os.getenv(PROVIDERS["OpenRouter"]["key_env"], "").strip()
        if or_key:
            fetch_openrouter_quota(or_key)

    items = []
    active_count = 0
    for name in CHAT_ORDER:
        prov = PROVIDERS[name]
        active = bool(os.getenv(prov["key_env"], "").strip())
        if active:
            active_count += 1
        st = LATENCY[name]
        if name == "Groq":
            quota = QUOTA_CACHE["Groq"] or (
                "menunggu header request" if active else "-"
            )
        elif name == "OpenRouter":
            quota = QUOTA_CACHE["OpenRouter"] or (
                "klik Segarkan untuk cek" if active else "-"
            )
        elif name == "Gemini":
            quota = f"{st['n']} req sesi ini (lokal)" if active else "-"
        else:
            quota = "gratis (batas konkuren)" if active else "-"

        items.append({
            "name": name,
            "active": active,
            "avg": st["avg"],
            "last": st["last"],
            "n": st["n"],
            "chat_models": prov["chat_models"],
            "code_models": prov["code_models"],
            "quota": quota,
            "reset": prov["reset_note"],
        })
    return {
        "providers": items,
        "active_count": active_count,
        "total_count": len(CHAT_ORDER),
        "storage_mode": STORAGE_MODE,
        "web_search": build_search_status(),
        "openrouter_usage": build_or_usage_status(live=live),
        "base_system": BASE_SYSTEM,
    }


def build_system(focus: str, base_override: str = "") -> str:
    base = (base_override or "").strip() or BASE_SYSTEM
    f = (focus or "").strip()
    if not f:
        return base
    if f.lower() == "auto":
        return base + (
            "\n\n[MODE FOKUS OTOMATIS AKTIF]\n"
            "1. Identifikasi bidang ilmu paling relevan dari pertanyaan/file.\n"
            "2. Awali jawaban dengan satu baris: **[Fokus otomatis: <bidang>]**.\n"
            "3. Fokuskan analisis menggunakan kerangka bidang tersebut.\n"
            "4. Jika benar-benar butuh ilmu pendukung lain, beri tanda "
            "**[Perluasan bidang: <nama> — alasan singkat]**."
        )
    return base + (
        f"\n\n[MODE FOKUS AKTIF: {f}]\n"
        f"1. Prioritaskan jawaban dalam ruang lingkup: {f}.\n"
        "2. Jika benar-benar butuh ilmu lain, beri tanda "
        "**[Perluasan bidang: <nama> — alasan singkat]**."
    )


def ordered_providers(route: str):
    if route in PROVIDERS:
        return [route]
    if route == "code":
        return CODE_ORDER[:]

    def key(name):
        avg = LATENCY[name]["avg"]
        return (0, avg) if avg is not None else (1, CHAT_ORDER.index(name))

    return sorted(CHAT_ORDER, key=key)


def split_think_tag(text: str):
    m = re.search(r"<think>(.*?)</think>", text, re.S)
    if not m:
        return text, ""
    think = m.group(1).strip()
    clean = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    return clean, think


def _norm_attachments(attachments=None, attachment=None):
    if isinstance(attachments, list):
        return [a for a in attachments if isinstance(a, dict)]
    if isinstance(attachment, dict):
        return [attachment]
    return []


def call_openai_compat(prov: dict, model: str, api_key: str, messages: list, attachments):
    att_list = _norm_attachments(attachments)
    img_atts = [a for a in att_list if a.get("kind") == "image"]
    payload_msgs = []
    for i, msg in enumerate(messages):
        is_last_user = (i == len(messages) - 1 and msg["role"] == "user")
        if is_last_user and img_atts:
            parts = [{"type": "text", "text": msg["content"]}]
            for att in img_atts:
                url = f"data:{att['mime']};base64,{att['data']}"
                parts.append({"type": "image_url", "image_url": {"url": url}})
            payload_msgs.append({"role": "user", "content": parts})
        else:
            payload_msgs.append({"role": msg["role"], "content": msg["content"]})

    body = json.dumps({"model": model, "messages": payload_msgs}).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    if prov["name"] == "OpenRouter":
        headers["HTTP-Referer"] = "http://127.0.0.1"
        headers["X-Title"] = "ai-hub-lokal"

    req = urllib.request.Request(prov["url"], data=body, headers=headers, method="POST")
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=180) as resp:
        raw_headers = resp.headers
        data = json.loads(resp.read().decode("utf-8"))
    elapsed = time.monotonic() - t0

    if prov["name"] == "Groq":
        rem_r = raw_headers.get("x-ratelimit-remaining-requests")
        lim_r = raw_headers.get("x-ratelimit-limit-requests")
        rem_t = raw_headers.get("x-ratelimit-remaining-tokens")
        lim_t = raw_headers.get("x-ratelimit-limit-tokens")
        parts = []
        if rem_r and lim_r:
            parts.append(f"sisa {rem_r}/{lim_r} req")
        if rem_t and lim_t:
            parts.append(f"{rem_t}/{lim_t} tpm")
        if parts:
            QUOTA_CACHE["Groq"] = " | ".join(parts)

    tls = _ensure_threading()
    tls.actual_model = str(data.get("model") or model).strip() or model
    tls.usage = data.get("usage") if isinstance(data.get("usage"), dict) else None
    msg = data["choices"][0]["message"]
    content = msg.get("content") or ""
    reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
    if not reasoning:
        content, reasoning = split_think_tag(content)
    return content, reasoning, elapsed


def call_gemini_native(prov: dict, model: str, api_key: str, messages: list, attachments):
    att_list = _norm_attachments(attachments)
    bin_atts = [a for a in att_list if a.get("kind") in ("image", "binary")]
    sys_parts = []
    contents = []
    for i, msg in enumerate(messages):
        if msg["role"] == "system":
            sys_parts.append({"text": msg["content"]})
            continue
        role = "model" if msg["role"] == "assistant" else "user"
        parts = [{"text": msg["content"]}]
        is_last_user = (i == len(messages) - 1 and msg["role"] == "user")
        if is_last_user and bin_atts:
            for att in bin_atts:
                parts.append({
                    "inline_data": {
                        "mime_type": att["mime"],
                        "data": att["data"],
                    }
                })
        contents.append({"role": role, "parts": parts})

    payload = {
        "contents": contents,
        "safetySettings": [
            {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_ONLY_HIGH"},
            {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_ONLY_HIGH"},
            {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_ONLY_HIGH"},
            {"category": "HARM_CATEGORY_CIVIC_INTEGRITY", "threshold": "BLOCK_ONLY_HIGH"},
            {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_MEDIUM_AND_ABOVE"},
        ],
    }
    if sys_parts:
        payload["system_instruction"] = {"parts": sys_parts}

    url = f"{prov['url']}/{model}:generateContent"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        },
        method="POST",
    )
    t0 = time.monotonic()
    with urllib.request.urlopen(req, timeout=180) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    elapsed = time.monotonic() - t0

    cands = data.get("candidates") or []
    if not cands:
        raise RuntimeError(f"Gemini tidak mengembalikan kandidat: {str(data)[:240]}")
    parts = (cands[0].get("content") or {}).get("parts") or []
    texts, thoughts = [], []
    for p in parts:
        if p.get("thought"):
            thoughts.append(p.get("text", ""))
        elif "text" in p:
            texts.append(p["text"])
    return "".join(texts).strip(), "\n".join(thoughts).strip(), elapsed


_ASSET_MAP = [
    (r"\b(btc|bitcoin)\b", "bitcoin", "BTC-USD", "BTC"),
    (r"\b(eth|ethereum)\b", "ethereum", "ETH-USD", "ETH"),
    (r"\b(sol|solana)\b", "solana", "SOL-USD", "SOL"),
    (r"\b(bnb|binance coin)\b", "binancecoin", "BNB-USD", "BNB"),
    (r"\b(xrp|ripple)\b", "ripple", "XRP-USD", "XRP"),
    (r"\b(ada|cardano)\b", "cardano", "ADA-USD", "ADA"),
    (r"\b(doge|dogecoin)\b", "dogecoin", "DOGE-USD", "DOGE"),
    (r"\b(avax|avalanche)\b", "avalanche-2", "AVAX-USD", "AVAX"),
    (r"\b(link|chainlink)\b", "chainlink", "LINK-USD", "LINK"),
    (r"\b(ton|toncoin)\b", "the-open-network", "TON11419-USD", "TON"),
    (r"\b(gold|emas|xau)\b", None, "GC=F", "GOLD"),
    (r"\b(silver|perak|xag)\b", None, "SI=F", "SILVER"),
    (r"\b(s&p\s*500|sp500|spx)\b", None, "^GSPC", "S&P 500"),
    (r"\b(nasdaq|ndx)\b", None, "^IXIC", "NASDAQ"),
    (r"\b(dxy|dollar index)\b", None, "DX-Y.NYB", "DXY"),
    (r"\b(ihsg|jkse)\b", None, "^JKSE", "IHSG"),
]


def _detect_market_asset(query: str):
    q = (query or "").lower()
    for pat, cg_id, yf_sym, label in _ASSET_MAP:
        if re.search(pat, q, re.I):
            return {"cg_id": cg_id, "yf_sym": yf_sym, "label": label}
    m_jk = re.search(r"\b([a-z]{4}\.jk)\b", q, re.I)
    if m_jk:
        sym = m_jk.group(1).upper()
        return {"cg_id": None, "yf_sym": sym, "label": sym}
    return None


def _cmp_sym(pct: float, tol: float = 2.0):
    if pct > tol:
        return ">"
    if pct < -tol:
        return "<"
    return "≈"


def _fmt_compact_usd(v: float, is_price: bool = False):
    if v is None:
        return "-"
    av = abs(v)
    if is_price:
        if av >= 1000:
            return f"${v:,.2f}"
        if av >= 1:
            return f"${v:,.3f}"
        return f"${v:.5f}"
    if av >= 1e12:
        return f"${v/1e12:.2f}T"
    if av >= 1e9:
        return f"${v/1e9:.2f}B"
    if av >= 1e6:
        return f"${v/1e6:.2f}M"
    if av >= 1e3:
        return f"${v/1e3:.1f}K"
    return f"{v:,.0f}"


def _fetch_coingecko_2pt(cg_id: str, start_d: datetime.date, end_d: datetime.date):
    t1 = int(datetime.datetime(start_d.year, start_d.month, start_d.day, 0, 0, tzinfo=datetime.timezone.utc).timestamp())
    t2 = int(datetime.datetime(end_d.year, end_d.month, end_d.day, 23, 59, tzinfo=datetime.timezone.utc).timestamp())
    url = f"https://api.coingecko.com/api/v3/coins/{urllib.parse.quote(cg_id)}/market_chart/range?vs_currency=usd&from={t1}&to={t2}"
    req = urllib.request.Request(url, headers={"User-Agent": "AI-Hub-Lokal/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    prices = data.get("prices") or []
    vols = data.get("total_volumes") or []
    if len(prices) < 2 or len(vols) < 2:
        return None
    sp, ep = float(prices[0][1]), float(prices[-1][1])
    sv, ev = float(vols[0][1]), float(vols[-1][1])
    sd_lbl = datetime.datetime.fromtimestamp(prices[0][0] / 1000.0, tz=datetime.timezone.utc).strftime("%Y-%m-%d")
    ed_lbl = datetime.datetime.fromtimestamp(prices[-1][0] / 1000.0, tz=datetime.timezone.utc).strftime("%Y-%m-%d")
    return {"source": "CoinGecko Global (agregat exchange)", "start_date": sd_lbl, "end_date": ed_lbl, "sp": sp, "ep": ep, "sv": sv, "ev": ev, "currency": "USD"}


def _fetch_yahoo_2pt(yf_sym: str, start_d: datetime.date, end_d: datetime.date):
    t1 = int(datetime.datetime(start_d.year, start_d.month, start_d.day, 0, 0, tzinfo=datetime.timezone.utc).timestamp()) - 86400 * 3
    t2 = int(datetime.datetime(end_d.year, end_d.month, end_d.day, 23, 59, tzinfo=datetime.timezone.utc).timestamp()) + 86400
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(yf_sym)}?period1={t1}&period2={t2}&interval=1d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 AI-Hub-Lokal/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=8) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    res = ((data.get("chart") or {}).get("result") or [None])[0]
    if not res:
        return None
    ts_list = res.get("timestamp") or []
    quote = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    closes = quote.get("close") or []
    vols = quote.get("volume") or []
    pts = []
    for t, c, v in zip(ts_list, closes, vols):
        if c is not None:
            pts.append((t, float(c), float(v or 0.0)))
    if len(pts) < 2:
        return None
    start_ts = int(datetime.datetime(start_d.year, start_d.month, start_d.day, 0, 0, tzinfo=datetime.timezone.utc).timestamp())
    first_pt = min(pts, key=lambda x: abs(x[0] - start_ts))
    last_pt = pts[-1]
    if first_pt[0] == last_pt[0]:
        first_pt = pts[0]
    sd_lbl = datetime.datetime.fromtimestamp(first_pt[0], tz=datetime.timezone.utc).strftime("%Y-%m-%d")
    ed_lbl = datetime.datetime.fromtimestamp(last_pt[0], tz=datetime.timezone.utc).strftime("%Y-%m-%d")
    curr = ((res.get("meta") or {}).get("currency") or "USD").upper()
    return {"source": "Yahoo Finance", "start_date": sd_lbl, "end_date": ed_lbl, "sp": first_pt[1], "ep": last_pt[1], "sv": first_pt[2], "ev": last_pt[2], "currency": curr}


def fetch_liquidity_compare(query: str, web_range: str = ""):
    asset = _detect_market_asset(query)
    if not asset:
        return None
    rng = _resolve_web_range(web_range)
    end_d = datetime.date.fromisoformat(rng["end_date"]) if rng else datetime.date.today()
    start_d = datetime.date.fromisoformat(rng["start_date"]) if rng else (end_d - datetime.timedelta(days=7))
    if (end_d - start_d).days < 1:
        start_d = end_d - datetime.timedelta(days=1)
    rng_label = rng["label"] if rng else "1 minggu"
    raw = None
    if asset.get("cg_id"):
        try:
            raw = _fetch_coingecko_2pt(asset["cg_id"], start_d, end_d)
        except Exception:
            raw = None
    if not raw and asset.get("yf_sym"):
        try:
            raw = _fetch_yahoo_2pt(asset["yf_sym"], start_d, end_d)
        except Exception:
            raw = None
    if not raw:
        return None
    sp, ep, sv, ev = raw["sp"], raw["ep"], raw["sv"], raw["ev"]
    p_pct = ((ep - sp) / sp * 100.0) if sp > 0 else 0.0
    v_pct = ((ev - sv) / sv * 100.0) if sv > 0 else 0.0
    p_sym = _cmp_sym(p_pct, 2.0)
    v_sym = _cmp_sym(v_pct, 2.0)
    curr = raw.get("currency", "USD")
    is_usd = curr == "USD"
    return {
        "asset": asset["label"],
        "source": raw["source"],
        "range_label": rng_label,
        "start_date": raw["start_date"],
        "end_date": raw["end_date"],
        "currency": curr,
        "start_price": sp,
        "end_price": ep,
        "start_price_fmt": _fmt_compact_usd(sp, True) if is_usd else f"{sp:,.2f} {curr}",
        "end_price_fmt": _fmt_compact_usd(ep, True) if is_usd else f"{ep:,.2f} {curr}",
        "price_pct": round(p_pct, 2),
        "price_sym": p_sym,
        "start_vol": sv,
        "end_vol": ev,
        "start_vol_fmt": _fmt_compact_usd(sv, False) if is_usd else f"{sv:,.0f}",
        "end_vol_fmt": _fmt_compact_usd(ev, False) if is_usd else f"{ev:,.0f}",
        "vol_pct": round(v_pct, 2),
        "vol_sym": v_sym,
        "has_vol": (sv > 0 or ev > 0),
    }


def dispatch_chat(route: str, messages: list, focus: str, attachments=None, use_web: bool = False, personal=None, search_query: str = "", web_range: str = "", project=None, or_model: str = ""):
    att_list = _norm_attachments(attachments)
    has_binary = any(a.get("kind") == "binary" for a in att_list)
    has_image = any(a.get("kind") == "image" for a in att_list)
    mode = "code" if route == "code" else "chat"
    order = ordered_providers(route)
    if (has_binary or has_image) and route not in PROVIDERS:
        order = ["Gemini"] + ([] if has_binary else ["OpenRouter"])

    web_meta = None
    liq_meta = None
    pers = personal if isinstance(personal, dict) else SESSION_STORE.get("personal") or {}
    base_ov = str(pers.get("baseOverride") or "").strip()
    sys_prompt = build_system(focus, base_ov)
    if pers.get("instructionsEnabled", True):
        insts = [str(x).strip() for x in (pers.get("instructions") or []) if str(x).strip()]
        if insts:
            sys_prompt += "\n\n[PETUNJUK KUSTOM PENGGUNA]\n" + "\n".join(f"- {x}" for x in insts)
    proj = project if isinstance(project, dict) and project.get("id") else None
    use_global_mem = bool(proj.get("includeGlobalMemory", False)) if proj else True
    if use_global_mem and pers.get("memoryEnabled", True):
        mems = [str(x).strip() for x in (pers.get("memories") or []) if str(x).strip()]
        if mems:
            sys_prompt += "\n\n[MEMORI PENGGUNA]\n" + "\n".join(f"- {x}" for x in mems)
    if proj:
        p_name = str(proj.get("name") or "Project").strip()[:80]
        p_inst = str(proj.get("instructions") or "").strip()[:4000]
        p_mems = [str(x).strip() for x in (proj.get("memories") or []) if str(x).strip()][:40]
        p_refs = [r for r in (proj.get("refs") or []) if isinstance(r, dict) and str(r.get("content") or "").strip()][:10]
        p_lines = [f"[KONTEKS PROJECT TERISOLASI: {p_name}]"]
        p_lines.append("Jaga konteks percakapan, memori, dan file referensi ini terisolasi di dalam project ini saja (jangan mengacu ke project lain).")
        if p_inst:
            p_lines.append("Petunjuk Khusus Project:\n" + p_inst)
        if p_mems:
            p_lines.append("Memori Khusus Project:\n" + "\n".join(f"- {m}" for m in p_mems))
        if p_refs:
            ref_parts = []
            for r in p_refs:
                rn = str(r.get("name") or "referensi.txt").strip()[:80]
                rc = str(r.get("content") or "").strip()[:12000]
                ref_parts.append(f"--- {rn} ---\n{rc}")
            p_lines.append("File Referensi Project:\n" + "\n\n".join(ref_parts))
        sys_prompt += "\n\n" + "\n\n".join(p_lines)
    trimmed_msgs = list(messages[-MAX_HISTORY:])
    if use_web:
        raw_q = (search_query or "").strip() or next((m.get("content", "") for m in reversed(trimmed_msgs) if m.get("role") == "user"), "")
        # Bersihkan awalan instruksi skill jika masih terbawa
        raw_q = re.sub(r"\s*(Pisahkan sumber primer|Gunakan format terstruktur).*$", "", raw_q, flags=re.I | re.S).strip()
        raw_q = re.sub(r"^(Carikan dan rangkum|Lakukan analisa mendalam terhadap aset berikut)[^:]*:\s*", "", raw_q, flags=re.I).strip()
        # Ambil data perbandingan likuiditas 2 titik jika aset terdeteksi (global-first)
        liq_meta = fetch_liquidity_compare(raw_q, web_range=web_range)
        s_prov, s_results, s_err, s_status = run_web_search(raw_q, web_range=web_range)
        rng_info = _resolve_web_range(web_range)
        rng_text = f" | Rentang user: {rng_info['label']} ({rng_info['start_date']} s/d {rng_info['end_date']})" if rng_info else ""
        if s_prov and s_results:
            def _date_key(r):
                d = str(r.get("date") or "").strip()
                m = re.search(r"(\d{4}-\d{2}-\d{2})", d)
                return m.group(1) if m else "0000-00-00"
            is_long_span = bool(rng_info and rng_info.get("days", 0) > 95)
            # Urutkan kredibilitas dulu, lalu tanggal terbaru di dalam tier yang sama
            s_results = sorted(s_results, key=lambda r: (r.get("tier", 3), _date_key(r) == "0000-00-00"))
            s_results = sorted(s_results, key=lambda r: (_date_key(r), -(r.get("tier", 3))), reverse=True)
            if is_long_span:
                # Untuk rentang panjang (>3 bln), prioritaskan tier sumber primer/mainstream
                s_results = sorted(s_results, key=lambda r: (r.get("tier", 3), _date_key(r) == "0000-00-00"))
            verif = _assess_verification(s_results)
            today_str = datetime.date.today().isoformat()
            ctx_lines = [
                f"[HASIL PENCARIAN WEB TERKINI via {s_prov} | Tanggal hari ini: {today_str}{rng_text}]",
                f"[TINGKAT VERIFIKASI: {verif['label']}]",
            ]
            for i, r in enumerate(s_results, 1):
                t_val = r.get("tier", 3)
                tag = "PRIMER/RESMI" if t_val == 1 else ("MAINSTREAM" if t_val == 2 else "NON-MAINSTREAM")
                dt = r.get("date") or "tanpa tanggal"
                dom = r.get("domain") or "-"
                ctx_lines.append(f"{i}. [{tag}] {r['title']} ({dom} | {dt})\n   URL: {r['url']}\n   Ringkasan: {r['snippet']}")
            ctx_lines.append(
                "ATURAN VERIFIKASI WAJIB: "
                "1) Prioritaskan sumber [PRIMER/RESMI] (bank sentral/lembaga multilateral) lalu [MAINSTREAM], dan cocokkan tanggal terbit dengan tanggal hari ini. "
                "2) Bila tidak ada sumber primer/mainstream namun ada >=5 situs [NON-MAINSTREAM] berbeda yang selaras, sebut sebagai 'konsensus non-mainstream (tetap perlu cek ulang)', bukan fakta mutlak. "
                "3) Abaikan atau tandai secara eksplisit bila ada hasil tanpa tanggal, usang, atau hanya dari sedikit blog tidak dikenal. "
                "4) Jangan mengarang isi berita di luar ringkasan di atas. "
                "5) Tepat di bawah setiap poin berita yang dikutip, wajib taruh satu link Markdown [Selengkapnya](URL_ASLI) memakai URL persis dari daftar di atas. "
                "6) Khusus rangkuman/analisis berita, setelah daftar fakta berita tambahkan secara ringkas: "
                "(a) **Kesimpulan Dampak & Alasan Logis** yang menjelaskan MENGAPA kesimpulan ditarik dari keterkaitan berita-berita yang dikutip (bukan kesimpulan kosong); "
                "(b) **Rekomendasi Aksi (Dampak Positif & Negatif)** dalam 5 lapis ringkas: "
                "**Individu/Rumah Tangga**, **Bisnis/Industri & Pasar**, **Negara**, **Global**, dan **Indikator Pantauan** (1-3 angka/jadwal rilis penentu arah berikutnya). "
                "Jika rentang waktu belum mencakup data kuartalan/tahunan resmi dari lembaga primer, sebutkan keterbatasan itu secara singkat. "
                "7) PEMBOBOTAN WAKTU BERBASIS PERAN: "
                + (
                    "Karena rentang yang dipilih >3 bulan (menengah/panjang atau kuartal berjenjang), gunakan data/berita TERBARU untuk menentukan status & angka terkini (menggantikan angka lama yang sudah kedaluwarsa), namun tetap beri bobot penting pada laporan primer & peristiwa kunci periode lama sebagai pemicu struktural, siklus, atau efek tunda (lag effect)."
                    if is_long_span else
                    "Karena rentang yang dipilih pendek (<=3 bulan), beri bobot utama pada berita/data bertanggal paling baru dan tandai bila ada sumber lama yang sudah tidak mencerminkan kondisi saat ini."
                )
            )
            if liq_meta:
                vol_line = (
                    f"- Volume/Likuiditas ({liq_meta['start_date']} vs {liq_meta['end_date']}): "
                    f"{liq_meta['end_vol_fmt']} {liq_meta['vol_sym']} {liq_meta['start_vol_fmt']} ({liq_meta['vol_pct']:+.2f}%)"
                    if liq_meta.get("has_vol") else "- Volume/Likuiditas: tidak tersedia pada sumber ini"
                )
                ctx_lines.append(
                    f"\n[DATA LIKUIDITAS & HARGA 2 TITIK — {liq_meta['asset']} via {liq_meta['source']} | Rentang: {liq_meta['range_label']}]\n"
                    f"- Harga ({liq_meta['start_date']} vs {liq_meta['end_date']}): "
                    f"{liq_meta['end_price_fmt']} {liq_meta['price_sym']} {liq_meta['start_price_fmt']} ({liq_meta['price_pct']:+.2f}%)\n"
                    f"{vol_line}\n"
                    f"WAJIB: (a) Gunakan sudut pandang PASAR GLOBAL secara default kecuali pengguna secara eksplisit meminta market Indonesia atau negara tertentu. "
                    f"(b) Pertimbangkan data perbandingan likuiditas & simbol (>, <, ≈) di atas dalam menarik Kesimpulan Akhir & Keputusan Bersyarat."
                )
            else:
                ctx_lines.append(
                    "\nATURAN CAKUPAN PASAR: Utamakan data & sudut pandang PASAR GLOBAL secara default untuk keuangan/aset, kecuali pengguna secara eksplisit menyebut market Indonesia atau negara tertentu. "
                    "Bila ada data perbandingan likuiditas terverifikasi di sumber/lampiran, wajib tampilkan angka awal vs kini beserta simbol (>, <, ≈) dan masukkan ke kesimpulan."
                )
            sys_prompt = sys_prompt + "\n\n" + "\n".join(ctx_lines)
            web_meta = {
                "used": True,
                "provider": s_prov,
                "sources": s_results,
                "verification": verif,
                "note": "",
                "all_exhausted": False,
                "status": s_status,
            }
        else:
            web_meta = {
                "used": False,
                "provider": None,
                "sources": [],
                "note": s_err,
                "all_exhausted": s_status.get("all_exhausted", False),
                "status": s_status,
            }

    full_msgs = [{"role": "system", "content": sys_prompt}] + trimmed_msgs
    errors = []

    for name in order:
        prov = PROVIDERS[name]
        api_key = os.getenv(prov["key_env"], "").strip()
        if not api_key:
            errors.append(f"{name}: key belum diset")
            continue
        if has_binary and name != "Gemini":
            errors.append(f"{name}: tidak dukung lampiran PDF/biner")
            continue
        if has_image and name in ("Groq", "Zai"):
            errors.append(f"{name}: model teks tidak dukung gambar")
            continue
        models = list(prov["code_models"] if mode == "code" else prov["chat_models"])
        pick_or = (or_model or "").strip()
        if name == route and pick_or:
            models = [pick_or] + [m for m in models if m != pick_or]
        for model in models:
            try:
                if prov["native_gemini"]:
                    reply, reasoning, elapsed = call_gemini_native(
                        prov, model, api_key, full_msgs, att_list
                    )
                else:
                    reply, reasoning, elapsed = call_openai_compat(
                        prov, model, api_key, full_msgs, att_list
                    )
                record_latency(name, elapsed)
                served_model = model
                if not prov["native_gemini"]:
                    tls = _ensure_threading()
                    act_m = getattr(tls, "actual_model", "") or model
                    u = getattr(tls, "usage", None) or {}
                    if name == "OpenRouter":
                        served_model = act_m
                        OR_MODEL_LATENCY[served_model] = round(elapsed, 2)
                        if model != served_model and model != "openrouter/free":
                            OR_MODEL_LATENCY[model] = round(elapsed, 2)
                        in_t = int(u.get("prompt_tokens") or 0)
                        out_t = int(u.get("completion_tokens") or 0)
                        tot_t = int(u.get("total_tokens") or (in_t + out_t))
                        try:
                            c_val = float(u.get("cost") or 0.0)
                        except (ValueError, TypeError):
                            c_val = 0.0
                        cur_u = OR_USAGE_LOG.setdefault(served_model, {"n": 0, "in_tok": 0, "out_tok": 0, "tot_tok": 0, "cost": 0.0})
                        cur_u["n"] += 1
                        cur_u["in_tok"] += in_t
                        cur_u["out_tok"] += out_t
                        cur_u["tot_tok"] += tot_t
                        cur_u["cost"] += c_val
                return {
                    "provider": name,
                    "model": served_model,
                    "reply": reply,
                    "reasoning": reasoning,
                    "elapsed": round(elapsed, 2),
                    "web": web_meta,
                    "liquidity": liq_meta,
                    "or_latencies": OR_MODEL_LATENCY if name == "OpenRouter" else None,
                }
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", errors="replace")[:200]
                errors.append(f"{name}/{model} HTTP {e.code}: {detail}")
            except Exception as e:
                errors.append(f"{name}/{model}: {e}")
    raise RuntimeError(" | ".join(errors) or "Tidak ada provider aktif.")


def _safe_calc(expr: str) -> str:
    """Evaluasi ekspresi matematika aman berbasis AST tanpa eval()."""
    import ast, math, operator
    raw = str(expr or "").strip()
    if not raw or len(raw) > 200:
        return "Error: ekspresi kosong atau terlalu panjang."
    raw = raw.replace("^", "**").replace("×", "*").replace("÷", "/")
    ops = {
        ast.Add: operator.add, ast.Sub: operator.sub,
        ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
        ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos,
    }
    funcs = {
        "round": round, "abs": abs, "min": min, "max": max, "pow": pow,
        "sqrt": math.sqrt, "log": math.log, "log10": math.log10,
        "exp": math.exp, "sin": math.sin, "cos": math.cos, "tan": math.tan,
        "ceil": math.ceil, "floor": math.floor,
    }
    consts = {"pi": math.pi, "e": math.e}

    def _eval(node):
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.Name) and node.id in consts:
            return consts[node.id]
        if isinstance(node, ast.BinOp) and type(node.op) in ops:
            a, b = _eval(node.left), _eval(node.right)
            if isinstance(node.op, ast.Pow) and abs(b) > 1000:
                raise ValueError("Eksponen terlalu besar.")
            return ops[type(node.op)](a, b)
        if isinstance(node, ast.UnaryOp) and type(node.op) in ops:
            return ops[type(node.op)](_eval(node.operand))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in funcs:
            args = [_eval(x) for x in node.args]
            return funcs[node.func.id](*args)
        raise ValueError("Operasi tidak diizinkan.")

    try:
        tree = ast.parse(raw, mode="eval")
        val = _eval(tree)
        if isinstance(val, float) and val.is_integer():
            return str(int(val))
        return f"{val:.10g}" if isinstance(val, float) else str(val)
    except Exception as e:
        return f"Error hitung: {e}"


def _agent_extract_json(text: str):
    """Ambil objek JSON ReAct pertama dari balasan LLM."""
    s = str(text or "").strip()
    m = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", s, re.IGNORECASE)
    cand = m.group(1) if m else s
    if not cand.startswith("{"):
        start = cand.find("{")
        end = cand.rfind("}")
        if start != -1 and end > start:
            cand = cand[start:end + 1]
    try:
        obj = json.loads(cand)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _run_agent_tool(action: str, tool_input: str, web_range: str = ""):
    """Jalankan satu tool agent aman. Return (obs_text, extra_dict)."""
    act = str(action or "").strip().lower()
    inp = str(tool_input or "").strip()
    if act == "calc":
        return f"Hasil hitung `{inp}` = {_safe_calc(inp)}", {}
    if act == "web_search":
        res = run_web_search(inp, web_range=web_range)
        if not res.get("used"):
            return f"Pencarian web tidak tersedia: {res.get('note') or 'gagal'}.", {"web": res}
        rows = []
        for idx, r in enumerate(res.get("results", [])[:6], 1):
            dt = f" ({r.get('date')})" if r.get("date") else ""
            rows.append(f"[{idx}] {r.get('title','')}{dt}\n    URL: {r.get('url','')}\n    {r.get('snippet','')}")
        obs = f"Ditemukan {len(rows)} hasil ({res.get('provider','')}):\n" + "\n".join(rows)
        return obs[:3200], {"web": res}
    if act == "fetch_url":
        info = fetch_cloud_url(inp)
        if info.get("error"):
            return f"Gagal baca URL: {info['error']}", {}
        txt = str(info.get("text") or info.get("content") or "")[:2600]
        return f"Isi halaman ({info.get('name') or inp}):\n{txt}", {}
    if act == "market_compare":
        liq = fetch_liquidity_compare(inp, web_range=web_range)
        if not liq:
            return f"Data pasar untuk '{inp}' tidak ditemukan.", {}
        obs = (
            f"Aset: {liq.get('label')} ({liq.get('unit','')}) | "
            f"Awal ({liq.get('start_date')}): {liq.get('start_fmt')} -> "
            f"Kini ({liq.get('end_date')}): {liq.get('end_fmt')} | "
            f"Perubahan: {liq.get('pct_str')} ({liq.get('symbol')})"
        )
        return obs, {"liquidity": liq}
    return f"Tool tidak dikenal: '{act}'. Pilihan: web_search, fetch_url, calc, market_compare.", {}


def transcribe_audio_groq(audio_b64: str, mime_type: str = "audio/webm", filename: str = "voice.webm"):
    """Transkripsi suara fallback memakai Groq Whisper (whisper-large-v3-turbo)."""
    import base64
    api_key = os.environ.get("GROQ_API_KEY", "").strip()
    if not api_key:
        return {"error": "GROQ_API_KEY belum diset untuk fallback transkripsi suara."}
    raw_b64 = str(audio_b64 or "").strip()
    if not raw_b64:
        return {"error": "Data audio kosong."}
    try:
        audio_bytes = base64.b64decode(raw_b64)
    except Exception:
        return {"error": "Format base64 audio tidak valid."}
    if len(audio_bytes) > 10 * 1024 * 1024:
        return {"error": "Ukuran rekaman terlalu besar (maks 10 MB)."}
    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", str(filename or "voice.webm"))[:60]
    safe_mime = str(mime_type or "audio/webm").split(";")[0].strip() or "audio/webm"
    boundary = "----AIHubVoiceBoundary9x7k"
    parts = []
    def _field(name, val):
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{val}\r\n".encode("utf-8"))
    _field("model", "whisper-large-v3-turbo")
    _field("language", "id")
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{safe_name}\"\r\n"
        f"Content-Type: {safe_mime}\r\n\r\n".encode("utf-8")
        + audio_bytes
        + f"\r\n--{boundary}--\r\n".encode("utf-8")
    )
    body = b"".join(parts)
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/audio/transcriptions",
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return {"text": str(data.get("text") or "").strip(), "provider": "Groq Whisper"}
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", "ignore")[:300]
        return {"error": f"Groq Whisper HTTP {e.code}: {err}"}
    except Exception as e:
        return {"error": f"Gagal transkripsi: {e}"}


def dispatch_agent(
    route: str,
    messages: list,
    focus: str,
    attachments=None,
    personal=None,
    web_range: str = "",
    project=None,
    or_model: str = "",
    max_steps: int = 5,
    custom_instructions: str = "",
):
    """Loop ReAct ringan (default 5, maks 20 langkah) berbasis dispatch_chat()."""
    t0 = time.time()
    max_steps = max(1, min(int(max_steps or 5), 20))
    agent_rules = (
        "Kamu berjalan dalam mode AGENT (ReAct). Kamu memiliki 4 tool aman:\n"
        "- web_search: cari info/berita terbaru di internet (input: query pencarian singkat).\n"
        "- fetch_url: baca teks dari URL publik (input: https://...).\n"
        "- calc: hitung matematika akurat (input: ekspresi Python aritmatika, cth: (1250-980)/980*100).\n"
        "- market_compare: ambil perbandingan harga/likuiditas 2 titik aset global (input: nama aset, cth: btc, gold, sp500).\n\n"
        "ATURAN WAJIB BALASAN (SELALU JSON VALID SAJA, TANPA TEKS DI LUAR JSON):\n"
        '1. Jika butuh tool: {"thought": "alasan singkat", "action": "nama_tool", "input": "argumen"}\n'
        '2. Jika data sudah cukup: {"thought": "ringkasan alasan", "final": "jawaban akhir lengkap dalam Markdown rapi"}\n'
        "Jangan mengarang hasil tool. Gunakan paling banyak " + str(max_steps) + " langkah."
    )
    proj_merged = dict(project) if isinstance(project, dict) else {}
    custom_ag = str(custom_instructions or "").strip()
    combined_agent = (agent_rules + ("\n\nINSTRUKSI KHUSUS AGENT DARI PENGGUNA:\n" + custom_ag if custom_ag else "")).strip()
    existing_inst = str(proj_merged.get("instructions") or "").strip()
    proj_merged["instructions"] = (existing_inst + "\n\n" + combined_agent).strip() if existing_inst else combined_agent

    work_msgs = [dict(m) for m in (messages or [])]
    steps = []
    agg_sources = []
    seen_urls = set()
    last_web = None
    last_liq = None
    last_res = None
    final_answer = ""

    for step_no in range(1, max_steps + 1):
        res = dispatch_chat(
            route=route,
            messages=work_msgs,
            focus=focus,
            attachments=attachments if step_no == 1 else None,
            use_web=False,
            personal=personal,
            web_range=web_range,
            project=proj_merged,
            or_model=or_model,
        )
        last_res = res
        raw_reply = str(res.get("reply") or "").strip()
        parsed = _agent_extract_json(raw_reply)
        if not parsed:
            final_answer = raw_reply
            break
        if "final" in parsed and parsed.get("final") is not None:
            final_answer = str(parsed.get("final") or "").strip()
            steps.append({
                "step": step_no,
                "thought": str(parsed.get("thought") or ""),
                "action": "final",
                "input": "",
                "observation": "Jawaban akhir disusun.",
            })
            break
        action = str(parsed.get("action") or "").strip()
        tool_input = str(parsed.get("input") or "").strip()
        thought = str(parsed.get("thought") or "")
        if not action:
            final_answer = raw_reply
            break
        obs, extra = _run_agent_tool(action, tool_input, web_range=web_range)
        if extra.get("web"):
            w = extra["web"]
            last_web = w
            for s in (w.get("results") or []):
                u = s.get("url")
                if u and u not in seen_urls:
                    seen_urls.add(u)
                    agg_sources.append(s)
        if extra.get("liquidity"):
            last_liq = extra["liquidity"]
        steps.append({
            "step": step_no,
            "thought": thought,
            "action": action,
            "input": tool_input,
            "observation": obs[:800],
        })
        work_msgs.append({"role": "assistant", "content": json.dumps({"thought": thought, "action": action, "input": tool_input}, ensure_ascii=False)})
        work_msgs.append({"role": "user", "content": f"[OBSERVASI TOOL {action}]\n{obs}\n\nLanjutkan dengan JSON action berikutnya atau JSON final."})

    if not final_answer:
        work_msgs.append({"role": "user", "content": 'Langkah tool sudah mencapai batas. Sekarang berikan jawaban akhir lengkap dalam JSON {"thought":"...","final":"..."} berdasarkan observasi di atas.'})
        last_res = dispatch_chat(
            route=route,
            messages=work_msgs,
            focus=focus,
            use_web=False,
            personal=personal,
            web_range=web_range,
            project=proj_merged,
            or_model=or_model,
        )
        raw_last = str(last_res.get("reply") or "").strip()
        parsed_last = _agent_extract_json(raw_last)
        final_answer = str(parsed_last.get("final") or raw_last) if parsed_last else raw_last

    elapsed = round(time.time() - t0, 2)
    web_payload = None
    if last_web:
        web_payload = {
            "used": bool(agg_sources),
            "provider": last_web.get("provider", ""),
            "sources": agg_sources[:10],
            "status": last_web.get("status"),
            "verification": _assess_verification(agg_sources) if agg_sources else None,
        }
    return {
        "reply": final_answer,
        "reasoning": (last_res or {}).get("reasoning", ""),
        "provider": (last_res or {}).get("provider", ""),
        "model": (last_res or {}).get("model", ""),
        "elapsed": elapsed,
        "web": web_payload,
        "liquidity": last_liq,
        "agent_steps": steps,
        "or_latencies": (last_res or {}).get("or_latencies"),
    }


def _normalize_cloud_url(url: str) -> str:
    url = (url or "").strip()
    m = re.search(r"drive\.google\.com/file/d/([a-zA-Z0-9_-]+)", url)
    if m:
        return f"https://drive.google.com/uc?export=download&id={m.group(1)}"
    m = re.search(r"drive\.google\.com/open\?id=([a-zA-Z0-9_-]+)", url)
    if m:
        return f"https://drive.google.com/uc?export=download&id={m.group(1)}"
    m = re.search(r"docs\.google\.com/document/d/([a-zA-Z0-9_-]+)", url)
    if m:
        return f"https://docs.google.com/document/d/{m.group(1)}/export?format=txt"
    m = re.search(r"docs\.google\.com/spreadsheets/d/([a-zA-Z0-9_-]+)", url)
    if m:
        return f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=csv"
    m = re.search(r"github\.com/([^/]+/[^/]+)/blob/(.+)", url)
    if m:
        return f"https://raw.githubusercontent.com/{m.group(1)}/{m.group(2)}"
    return url


def fetch_cloud_url(raw_url: str):
    url = _normalize_cloud_url(raw_url)
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("URL tidak valid. Harus diawali http:// atau https://")
    req = urllib.request.Request(
        url,
        headers={"User-Agent": "ai-hub-lokal/1.0"},
        method="GET",
    )
    max_bytes = 6 * 1024 * 1024  # 6 MB cap in RAM
    with urllib.request.urlopen(req, timeout=15) as resp:
        ctype = (resp.headers.get("Content-Type") or "application/octet-stream").split(";")[0].strip().lower()
        data = resp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("File dari URL terlalu besar (maks 6 MB).")
    name = os.path.basename(parsed.path.rstrip("/")) or "file_cloud"
    if ctype.startswith("text/") or ctype in ("application/json", "application/xml", "application/javascript"):
        text = data.decode("utf-8", errors="replace")
        if ctype == "text/html":
            text = re.sub(r"<(script|style)[\s\S]*?</\1>", " ", text, flags=re.I)
            text = re.sub(r"<[^>]+>", " ", text)
            text = re.sub(r"\s+", " ", text).strip()
            name = name if name.endswith(".txt") else (name + ".txt")
        if len(text) > 120000:
            text = text[:120000] + "\n...[dipotong agar hemat RAM]"
        return {"kind": "text", "name": name, "text": text, "url": raw_url}
    if ctype.startswith("image/") or ctype == "application/pdf":
        kind = "image" if ctype.startswith("image/") else "binary"
        return {
            "kind": kind,
            "name": name,
            "mime": ctype,
            "data": base64.b64encode(data).decode("ascii"),
            "url": raw_url,
        }
    raise ValueError(f"Tipe file tidak didukung ({ctype}). Gunakan tautan publik teks, gambar, PDF, atau Google Docs/Sheets publik.")


HTML_PAGE = r"""<!doctype html>
<html lang="id" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI Hub Lokal</title>
<style>
  :root,
  html[data-theme="dark"] {
    color-scheme: dark;
    --bg: #1b1815;
    --sidebar: #221e1a;
    --surface: #28231e;
    --surface-hover: #322c26;
    --border: #3a332b;
    --text: #e8e0d5;
    --muted: #a69c90;
    --accent: #d8a96c;
    --accent-soft: rgba(216,169,108,.14);
    --accent-ink: #1b1815;
    --ok: #8ab88f;
    --ok-soft: rgba(138,184,143,.14);
    --err: #e08275;
    --err-soft: rgba(224,130,117,.12);
    --code-bg: #161310;
    --diagram-bg: #201c18;
    --grain: rgba(255,238,214,.022);
    --grain2: rgba(0,0,0,.04);
    --shadow: 0 18px 50px rgba(0,0,0,.45);
    --logo-bg: #1b1815;
    --logo-line: #6d6154;
    --logo-core: #e8e0d5;
  }
  html[data-theme="light"] {
    color-scheme: light;
    --bg: #f5efe4;
    --sidebar: #ece3d3;
    --surface: #e7ddcb;
    --surface-hover: #ddd1bc;
    --border: #d0c3ad;
    --text: #2c241e;
    --muted: #6c5f52;
    --accent: #9f5a2c;
    --accent-soft: rgba(159,90,44,.12);
    --accent-ink: #f8f3eb;
    --ok: #3e6b46;
    --ok-soft: rgba(62,107,70,.12);
    --err: #a43d32;
    --err-soft: rgba(164,61,50,.10);
    --code-bg: #ede5d6;
    --diagram-bg: #f9f5ec;
    --grain: rgba(102,78,50,.028);
    --grain2: rgba(255,255,255,.04);
    --shadow: 0 18px 46px rgba(44,36,30,.18);
    --logo-bg: #f5efe4;
    --logo-line: #8f7f6c;
    --logo-core: #2c241e;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body {
    height: 100%;
    height: 100dvh;
    background-color: var(--bg);
    background-image:
      radial-gradient(var(--grain) 1px, transparent 0),
      radial-gradient(var(--grain2) 1px, transparent 0);
    background-size: 26px 26px;
    background-position: 0 0, 13px 13px;
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
    font-size: 15px;
    line-height: 1.65;
    transition: background-color .2s ease, color .2s ease;
  }
  body { display: flex; overflow: hidden; }
  aside {
    width: 264px; flex-shrink: 0; background: var(--sidebar);
    display: flex; flex-direction: column; padding: 14px 12px;
    border-right: 1px solid var(--border);
    min-height: 0; margin-left: 0; opacity: 1;
    transition: margin-left .28s cubic-bezier(.22,1,.36,1), opacity .22s ease, transform .28s cubic-bezier(.22,1,.36,1);
  }
  aside.hidden { margin-left: -264px; opacity: 0; pointer-events: none; }
  .brand-row {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    padding: 4px 4px 14px 6px;
  }
  .brand {
    display: flex; align-items: center; gap: 10px;
    font-weight: 600; font-size: 16px; letter-spacing: -.01em;
  }
  .side-close-btn {
    position: relative; background: transparent; border: 1px solid transparent;
    color: var(--muted); width: 32px; height: 32px; border-radius: 9px;
    cursor: pointer; display: inline-flex; align-items: center; justify-content: center;
    transition: background .15s, color .15s, border-color .15s;
  }
  .side-close-btn svg { width: 17px; height: 17px; display: block; }
  .side-close-btn:hover { background: var(--surface-hover); color: var(--text); border-color: var(--border); }
  .logo-toggle {
    position: relative; width: 34px; height: 34px; border-radius: 9px;
    background: transparent; border: 1px solid transparent; color: var(--text);
    cursor: pointer; display: inline-flex; align-items: center; justify-content: center;
    transition: background .15s, border-color .15s;
  }
  .logo-toggle:hover { background: var(--surface-hover); border-color: var(--border); }
  .logo-toggle .icon-logo,
  .logo-toggle .icon-side {
    position: absolute; inset: 0; margin: auto;
    transition: opacity .16s ease, transform .18s cubic-bezier(.22,1,.36,1);
  }
  .logo-toggle .icon-logo { width: 22px; height: 22px; opacity: 1; transform: scale(1); }
  .logo-toggle .icon-side { width: 18px; height: 18px; opacity: 0; transform: scale(.86); color: var(--text); }
  .has-tip::after {
    content: attr(data-tip);
    position: absolute; top: calc(100% + 7px); left: 0;
    background: var(--text); color: var(--bg);
    font-size: 11px; font-weight: 500; white-space: nowrap;
    padding: 3px 8px; border-radius: 6px;
    opacity: 0; pointer-events: none; z-index: 18;
    transform: translateY(-2px);
    transition: opacity .12s ease, transform .12s ease;
  }
  .side-close-btn.has-tip::after { left: auto; right: 0; z-index: 30; }
  body.side-open #toggleSide::after { display: none; }
  @media (hover: hover) and (pointer: fine) {
    .logo-toggle:hover .icon-logo { opacity: 0; transform: scale(.84); }
    .logo-toggle:hover .icon-side { opacity: 1; transform: scale(1); }
    .has-tip:hover::after { opacity: 1; transform: translateY(0); }
  }
  .side-backdrop {
    position: fixed; inset: 0; z-index: 19;
    background: rgba(10,8,6,.48); backdrop-filter: blur(1.5px);
    opacity: 0; visibility: hidden; pointer-events: none;
    transition: opacity .24s ease, visibility .24s ease;
  }
  .side-backdrop.open { opacity: 1; visibility: visible; pointer-events: auto; }
  .logo-mark { width: 24px; height: 24px; flex-shrink: 0; display: block; }
  .empty-logo { width: 46px; height: 46px; margin: 0 auto 14px; display: block; }
  .new-btn {
    display: flex; align-items: center; justify-content: center; gap: 8px; width: 100%;
    padding: 9px 14px; border-radius: 999px; border: 1px solid var(--border);
    background: var(--bg); color: var(--text); font-size: 13.5px; font-weight: 500;
    cursor: pointer; transition: background .15s, border-color .15s;
  }
  .new-btn:hover { background: var(--surface-hover); border-color: var(--accent); }
  .status-btn {
    display: flex; align-items: center; justify-content: space-between; width: 100%;
    margin-top: 10px; padding: 8px 12px; border-radius: 12px;
    border: 1px solid var(--border); background: transparent;
    color: var(--text); font-size: 13px; cursor: pointer;
    transition: background .15s, border-color .15s;
  }
  .status-btn:hover { background: var(--surface-hover); border-color: var(--accent); }
  .status-left { display: flex; align-items: center; gap: 8px; }
  .dot-ok { width: 8px; height: 8px; border-radius: 50%; background: var(--ok); display: inline-block; }
  .dot-off { width: 8px; height: 8px; border-radius: 50%; background: var(--err); display: inline-block; }
  .status-pill {
    font-size: 11px; color: var(--muted); background: var(--surface);
    padding: 1px 7px; border-radius: 999px; border: 1px solid var(--border);
  }
  .sec-label {
    font-size: 11px; letter-spacing: .06em; text-transform: uppercase;
    color: var(--muted); padding: 16px 8px 6px;
    display: flex; align-items: center; justify-content: space-between;
  }
  .focus-input {
    width: 100%; background: var(--bg); color: var(--text); border: 1px solid var(--border);
    border-radius: 10px; padding: 7px 10px; font-size: 13px; outline: none;
  }
  .focus-input:focus { border-color: var(--accent); }
  .focus-pills { display: flex; flex-wrap: wrap; gap: 5px; margin-top: 8px; }
  .pill-btn {
    background: transparent; color: var(--muted); border: 1px solid var(--border);
    border-radius: 999px; padding: 3px 9px; font-size: 11.5px; cursor: pointer;
  }
  .pill-btn.active, .pill-btn:hover {
    color: var(--text); border-color: var(--accent); background: var(--accent-soft);
  }
  .tab-list {
    flex: 1; overflow-y: auto; display: flex; flex-direction: column; gap: 4px;
    margin-top: 2px; padding-right: 2px; min-height: 60px;
  }
  .tab-empty { font-size: 12px; color: var(--muted); padding: 6px 8px; font-style: italic; }
  .tab-item {
    display: flex; align-items: center; gap: 6px; padding: 7px 9px;
    border-radius: 10px; font-size: 13px; color: var(--muted);
    cursor: pointer; border: 1px solid transparent;
    transition: background .12s, color .12s, border-color .12s;
  }
  .tab-item:hover { background: var(--surface-hover); color: var(--text); }
  .tab-item.active {
    background: var(--accent-soft); color: var(--text);
    border-color: rgba(216,169,108,.35);
  }
  html[data-theme="light"] .tab-item.active { border-color: rgba(159,90,44,.32); }
  .tab-title {
    flex: 1; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .tab-close {
    background: none; border: none; color: var(--muted); cursor: pointer;
    font-size: 14px; line-height: 1; padding: 0 3px; border-radius: 5px;
    opacity: .65;
  }
  .tab-close:hover { opacity: 1; color: var(--err); background: var(--err-soft); }
  .side-nav-btn {
    display: flex; align-items: center; gap: 9px; width: 100%;
    background: transparent; color: var(--text); border: 1px solid transparent;
    border-radius: 10px; padding: 8px 10px; margin-bottom: 6px;
    font: inherit; font-size: 13px; cursor: pointer; text-align: left;
    transition: background .2s cubic-bezier(.22,1,.36,1), border-color .2s cubic-bezier(.22,1,.36,1);
  }
  .side-nav-btn svg { width: 16px; height: 16px; flex-shrink: 0; color: var(--muted); }
  @media (hover: hover) and (pointer: fine) {
    .side-nav-btn:hover { background: var(--surface); border-color: var(--border); }
    .side-nav-btn:hover svg { color: var(--accent); }
  }
  .col-filters { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 12px; }
  .col-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 10px; }
  .col-card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 11px 12px; display: flex; flex-direction: column; gap: 8px;
  }
  .col-card-head { display: flex; align-items: flex-start; gap: 8px; }
  .col-card-title { font-size: 13px; font-weight: 600; color: var(--text); line-height: 1.3; word-break: break-word; }
  .col-card-meta { font-size: 11px; color: var(--muted); margin-top: 2px; }
  .col-preview {
    background: var(--bg); border: 1px solid var(--border); border-radius: 8px;
    padding: 7px 9px; font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 11px; line-height: 1.4; color: var(--muted);
    max-height: 76px; overflow: hidden; white-space: pre-wrap; word-break: break-all;
  }
  .col-actions { display: flex; gap: 5px; flex-wrap: wrap; margin-top: auto; }
  .slash-pop {
    display: none; position: absolute; left: 0; right: 0; bottom: calc(100% + 8px); z-index: 25;
    background: var(--surface); border: 1px solid var(--border); border-radius: 14px;
    padding: 6px; box-shadow: 0 12px 28px rgba(0,0,0,.22); max-height: 300px; overflow-y: auto;
  }
  .slash-group-label {
    font-size: 10.5px; font-weight: 700; letter-spacing: .04em; text-transform: uppercase;
    color: var(--muted); padding: 7px 10px 3px; user-select: none;
  }
  .slash-group-label:not(:first-child) {
    border-top: 1px solid var(--border); margin-top: 4px; padding-top: 8px;
  }
  .skill-group-head {
    display: flex; align-items: center; justify-content: space-between;
    font-size: 11px; font-weight: 700; letter-spacing: .04em; text-transform: uppercase;
    color: var(--muted); margin: 14px 2px 7px; padding-bottom: 4px;
    border-bottom: 1px solid var(--border);
  }
  .skill-group-head:first-child { margin-top: 4px; }
  .skill-group-count {
    font-size: 10.5px; font-weight: 600; color: var(--muted);
    background: var(--surface); border: 1px solid var(--border);
    border-radius: 999px; padding: 0 7px;
  }
  .slash-pop.open { display: block; animation: modalIn .16s cubic-bezier(.22,1,.36,1); }
  .slash-item {
    display: flex; align-items: center; justify-content: space-between; gap: 10px; width: 100%;
    background: transparent; border: none; color: var(--text); font: inherit; font-size: 12.5px;
    padding: 8px 10px; border-radius: 9px; cursor: pointer; text-align: left;
  }
  @media (hover: hover) and (pointer: fine) {
    .slash-item:hover, .slash-item.active { background: var(--bg); }
  }
  .slash-item.active { outline: 1px solid var(--accent); }
  .slash-cmd { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; color: var(--accent); font-weight: 600; }
  .skill-card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 11px 13px; margin-bottom: 9px;
  }
  .skill-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
  .skill-badges { display: flex; gap: 5px; flex-wrap: wrap; margin-top: 5px; }
  .skill-preview { font-size: 12px; color: var(--muted); margin-top: 6px; line-height: 1.4; white-space: pre-wrap; max-height: 60px; overflow: hidden; }
  .composer-wrap { position: relative; }
  .side-settings-btn {
    display: inline-flex; align-items: center; gap: 7px; width: 100%;
    background: transparent; color: var(--muted); border: 1px solid transparent;
    border-radius: 10px; padding: 7px 9px; margin-bottom: 8px;
    font: inherit; font-size: 12.5px; cursor: pointer; text-align: left;
    transition: background .2s cubic-bezier(.22,1,.36,1), color .2s cubic-bezier(.22,1,.36,1), border-color .2s cubic-bezier(.22,1,.36,1);
  }
  .side-settings-btn svg { width: 15px; height: 15px; flex-shrink: 0; }
  @media (hover: hover) and (pointer: fine) {
    .side-settings-btn:hover { background: var(--surface); color: var(--text); border-color: var(--border); }
  }
  .setting-row { display: flex; flex-direction: column; gap: 5px; margin-bottom: 12px; }
  .setting-row label { font-size: 13px; color: var(--text); font-weight: 500; }
  .setting-row .setting-sub { font-size: 11.5px; color: var(--muted); }
  .setting-num {
    width: 140px; background: var(--surface); color: var(--text);
    border: 1px solid var(--border); border-radius: 10px; padding: 7px 10px;
    font: inherit; font-size: 13.5px; outline: none;
  }
  .setting-num:focus { border-color: var(--accent); }
  .set-view { display: none; animation: modalIn .2s cubic-bezier(.22,1,.36,1); }
  .set-view.active { display: block; }
  .set-group-label {
    font-size: 11px; font-weight: 600; text-transform: uppercase; letter-spacing: .06em;
    color: var(--muted); margin: 14px 4px 6px;
  }
  .set-group-label:first-child { margin-top: 2px; }
  .set-item {
    display: flex; align-items: center; gap: 11px; width: 100%;
    background: var(--surface); color: var(--text); border: 1px solid var(--border);
    border-radius: 12px; padding: 11px 13px; margin-bottom: 7px; cursor: pointer;
    text-align: left; font: inherit;
    transition: border-color .2s cubic-bezier(.22,1,.36,1), background .2s ease;
  }
  @media (hover: hover) and (pointer: fine) {
    .set-item:hover { border-color: var(--accent); }
  }
  .set-item-ico {
    width: 30px; height: 30px; border-radius: 9px; flex-shrink: 0;
    background: var(--bg); border: 1px solid var(--border);
    display: inline-flex; align-items: center; justify-content: center; color: var(--accent);
  }
  .set-item-ico svg { width: 16px; height: 16px; }
  .set-item-body { flex: 1; min-width: 0; }
  .set-item-title { font-size: 13.5px; font-weight: 600; color: var(--text); line-height: 1.3; }
  .set-item-sub { font-size: 11.5px; color: var(--muted); margin-top: 2px; line-height: 1.35; }
  .set-item-chev { color: var(--muted); font-size: 16px; flex-shrink: 0; }
  .set-card {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 12px 13px; margin-bottom: 10px;
  }
  .set-card-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
  .set-card-title { font-size: 13.5px; font-weight: 600; color: var(--text); }
  .set-card-text { font-size: 12px; color: var(--muted); margin-top: 4px; line-height: 1.45; white-space: pre-wrap; }
  .switch { position: relative; display: inline-block; width: 38px; height: 22px; flex-shrink: 0; }
  .switch input { opacity: 0; width: 0; height: 0; }
  .slider {
    position: absolute; cursor: pointer; inset: 0; background: var(--border);
    border-radius: 999px; transition: background .22s cubic-bezier(.22,1,.36,1);
  }
  .slider::before {
    content: ""; position: absolute; height: 16px; width: 16px; left: 3px; bottom: 3px;
    background: var(--bg); border-radius: 50%; transition: transform .22s cubic-bezier(.22,1,.36,1);
  }
  .switch input:checked + .slider { background: var(--accent); }
  .switch input:checked + .slider::before { transform: translateX(16px); }
  .set-textarea {
    width: 100%; min-height: 78px; resize: vertical; background: var(--bg); color: var(--text);
    border: 1px solid var(--border); border-radius: 10px; padding: 8px 10px;
    font: inherit; font-size: 12.5px; line-height: 1.45; outline: none; margin-top: 8px;
  }
  .set-textarea:focus { border-color: var(--accent); }
  .set-input {
    width: 100%; background: var(--bg); color: var(--text);
    border: 1px solid var(--border); border-radius: 10px;
    padding: 9px 11px; font-family: inherit; font-size: 13px; outline: none;
    transition: border-color .15s;
  }
  .set-input:focus { border-color: var(--accent); }
  .set-input::placeholder, .set-textarea::placeholder { color: var(--muted); opacity: .82; }
  .skill-form-row { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
  @media (max-width: 560px) { .skill-form-row { grid-template-columns: 1fr; } }
  .proj-form-card { display: flex; flex-direction: column; gap: 10px; }
  .proj-check { display: flex; align-items: center; gap: 8px; font-size: 12px; color: var(--muted); cursor: pointer; }
  .proj-check input[type="checkbox"] { width: 15px; height: 15px; accent-color: var(--accent); cursor: pointer; }
  .set-list-item {
    background: var(--bg); border: 1px solid var(--border); border-radius: 10px;
    padding: 9px 11px; margin-top: 8px; display: flex; justify-content: space-between;
    align-items: flex-start; gap: 10px;
  }
  .set-list-text { font-size: 12.5px; color: var(--text); line-height: 1.45; white-space: pre-wrap; word-break: break-word; flex: 1; }
  .guide-box {
    background: var(--surface); border: 1px solid var(--border); border-radius: 12px;
    padding: 12px 14px; font-size: 12.5px; line-height: 1.55; color: var(--text); margin-bottom: 10px;
  }
  .guide-box h4 { margin: 0 0 5px; font-size: 13px; color: var(--accent); }
  .guide-box ol, .guide-box ul { margin: 4px 0 0 18px; padding: 0; color: var(--muted); }
  .guide-box li { margin: 3px 0; }
  .side-foot {
    margin-top: 10px; font-size: 11.5px; color: var(--muted);
    padding: 10px 8px 2px; border-top: 1px solid var(--border);
  }
  main { flex: 1; display: flex; flex-direction: column; min-width: 0; height: 100%; }
  header {
    height: 52px; flex-shrink: 0; display: flex; align-items: center;
    justify-content: space-between; padding: 0 16px;
    border-bottom: 1px solid rgba(128,110,90,.14);
  }
  .head-left, .head-right { display: flex; align-items: center; gap: 8px; }
  .icon-btn {
    background: transparent; border: none; color: var(--text); cursor: pointer;
    width: 34px; height: 34px; border-radius: 50%; font-size: 17px;
    display: inline-flex; align-items: center; justify-content: center;
  }
  .icon-btn:hover { background: var(--surface-hover); }
  .theme-btn {
    background: var(--surface); border: 1px solid var(--border); color: var(--text);
    border-radius: 999px; padding: 4px 11px; font-size: 12px; cursor: pointer;
    display: inline-flex; align-items: center; gap: 6px;
  }
  .theme-btn:hover { border-color: var(--accent); background: var(--surface-hover); }
  .head-title { font-size: 13.5px; color: var(--muted); }
  .proj-chip {
    display: none; align-items: center; gap: 6px;
    font-size: 11.5px; font-weight: 600; color: var(--accent);
    background: var(--surface); border: 1px solid var(--border);
    border-radius: 999px; padding: 2px 9px; white-space: nowrap; max-width: 210px;
  }
  .proj-chip.show { display: inline-flex; }
  .proj-chip-name { overflow: hidden; text-overflow: ellipsis; }
  .proj-chip-x {
    border: none; background: transparent; color: var(--muted); cursor: pointer;
    font-size: 13px; line-height: 1; padding: 0 2px;
  }
  .proj-chip-x:hover { color: var(--text); }
  .proj-card {
    border: 1px solid var(--border); background: var(--bg);
    border-radius: 12px; padding: 11px 13px; display: flex; flex-direction: column; gap: 7px;
  }
  .proj-card.active { border-color: var(--accent); }
  .proj-card-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
  .proj-meta { font-size: 11.5px; color: var(--muted); }
  .proj-ref-item {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    background: var(--surface); border: 1px solid var(--border); border-radius: 9px;
    padding: 5px 9px; font-size: 12px;
  }
  * {
    scrollbar-width: thin;
    scrollbar-color: var(--border) transparent;
  }
  *::-webkit-scrollbar { width: 8px; height: 8px; }
  *::-webkit-scrollbar-track { background: transparent; }
  *::-webkit-scrollbar-thumb {
    background: var(--border);
    border-radius: 999px;
    border: 2px solid transparent;
    background-clip: padding-box;
  }
  *::-webkit-scrollbar-thumb:hover { background: var(--muted); border: 2px solid transparent; background-clip: padding-box; }
  *::-webkit-scrollbar-corner { background: transparent; }
  #chat {
    flex: 1; overflow-y: auto; overflow-x: hidden;
    padding: 20px 18px 26px; scroll-behavior: smooth; min-width: 0;
  }
  .wrap {
    width: 100%; max-width: 780px; min-width: 0; margin: 0 auto; display: flex; flex-direction: column; gap: 22px;
    opacity: 1; transform: translateY(0);
    transition: opacity .18s ease, transform .22s cubic-bezier(.22,1,.36,1);
  }
  .wrap.switching { opacity: 0; transform: translateY(6px); }
  .empty { text-align: center; margin-top: 16vh; color: var(--muted); }
  .empty h1 { font-size: 27px; font-weight: 500; color: var(--text); margin-bottom: 8px; }
  .msg-user { display: flex; justify-content: flex-end; }
  .bubble {
    max-width: 82%; background: var(--surface); border: 1px solid var(--border);
    padding: 11px 16px; border-radius: 20px 20px 6px 20px;
    white-space: pre-wrap; word-break: break-word;
  }
  .msg-ai { display: flex; flex-direction: column; gap: 8px; }
  .ai-body {
    word-break: break-word;
    line-height: 1.72;
    font-size: 15.2px;
  }
  .ai-body h1, .ai-body h2, .ai-body h3, .ai-body h4 { margin: 16px 0 8px; font-weight: 600; line-height: 1.35; }
  .ai-body h1 { font-size: 1.35em; }
  .ai-body h2 { font-size: 1.18em; }
  .ai-body h3 { font-size: 1.04em; color: var(--accent); }
  .ai-body h4 { font-size: 0.98em; color: var(--text); }
  .ai-body p { margin: 9px 0; }
  .ai-body ul, .ai-body ol { margin: 8px 0 8px 22px; }
  .ai-body li { margin: 4px 0; }
  .ai-body li > ul, .ai-body li > ol { margin: 4px 0 4px 20px; }
  .ai-body input[type="checkbox"] { accent-color: var(--accent); margin-right: 6px; vertical-align: middle; }
  .ai-body blockquote {
    margin: 10px 0; padding: 6px 14px; border-left: 3px solid var(--accent);
    background: var(--surface); border-radius: 0 8px 8px 0; color: var(--muted);
  }
  .ai-body blockquote p { margin: 4px 0; }
  .ai-body del { color: var(--muted); }
  .ai-body hr { border: none; border-top: 1px solid var(--border); margin: 16px 0; }
  .ai-body code {
    background: var(--surface); padding: 1px 6px; border-radius: 6px;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 0.89em;
  }
  .table-wrap { overflow-x: auto; margin: 12px 0; }
  .ai-body table, .status-table { width: 100%; border-collapse: collapse; font-size: 13.5px; }
  .ai-body th, .ai-body td, .status-table th, .status-table td {
    text-align: left; padding: 9px 11px; border-bottom: 1px solid var(--border); vertical-align: top;
    word-break: normal; overflow-wrap: break-word;
  }
  .ai-body th:first-child, .ai-body td:first-child,
  .status-table th:first-child, .status-table td:first-child {
    min-width: 110px;
  }
  .ai-body th, .status-table th { color: var(--text); font-weight: 600; background: var(--surface); }
  .code-box { margin: 12px 0; border: 1px solid var(--border); border-radius: 12px; overflow: hidden; background: var(--code-bg); }
  .code-head {
    display: flex; align-items: center; justify-content: space-between;
    padding: 6px 12px; background: var(--surface); font-size: 12px;
    color: var(--muted); border-bottom: 1px solid var(--border);
  }
  .code-actions { display: flex; gap: 6px; flex-wrap: wrap; }
  .mini-btn {
    background: transparent; color: var(--text); border: 1px solid var(--border);
    border-radius: 6px; padding: 2px 9px; font-size: 11px; cursor: pointer;
  }
  .mini-btn:hover { background: var(--surface-hover); border-color: var(--accent); }
  .code-box pre { padding: 12px 14px; overflow: auto; max-height: 460px; overscroll-behavior: contain; font-size: 13px; line-height: 1.5; }
  .code-box pre code { background: none; padding: 0; font-size: inherit; }
  .mermaid-box { margin: 12px 0; border: 1px solid var(--border); border-radius: 12px; overflow: hidden; background: var(--code-bg); }
  .mermaid-canvas {
    padding: 18px 14px; overflow-x: auto; display: flex; justify-content: center;
    background: var(--diagram-bg); min-height: 84px; align-items: center;
  }
  .mermaid-canvas svg { max-width: 100%; height: auto; }
  .mermaid-status { font-size: 12px; color: var(--muted); }
  .mermaid-err {
    font-size: 12px; color: var(--err); padding: 8px 14px;
    background: var(--err-soft); border-top: 1px solid var(--border);
  }
  .mermaid-raw {
    padding: 12px 14px; overflow-x: auto; font-size: 13px; line-height: 1.5;
    display: none; border-top: 1px solid var(--border);
  }
  .mermaid-raw code { background: none; padding: 0; font-size: inherit; }
  .mermaid-box.show-code .mermaid-raw { display: block; }
  .mermaid-box.show-code .mermaid-canvas { display: none; }
  details.think { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 6px 12px; font-size: 13px; color: var(--muted); }
  details.think summary { cursor: pointer; user-select: none; color: var(--accent); }
  details.think pre { white-space: pre-wrap; margin-top: 8px; font-family: inherit; }
  .meta { font-size: 12px; color: var(--muted); display: flex; gap: 10px; align-items: center; }
  .err-box {
    color: var(--err); background: var(--err-soft); border: 1px solid var(--border);
    padding: 10px 14px; border-radius: 12px; font-size: 13px;
  }
  .dots span { display: inline-block; width: 6px; height: 6px; border-radius: 50%; background: var(--muted); margin-right: 4px; animation: blink 1.2s infinite; }
  .dots span:nth-child(2) { animation-delay: .2s; }
  .dots span:nth-child(3) { animation-delay: .4s; }
  @keyframes blink { 0%,80%,100% { opacity: .25; } 40% { opacity: 1; } }
  footer { padding: 8px 16px 14px; flex-shrink: 0; }
  .composer-wrap { max-width: 780px; margin: 0 auto; }
  .file-chip {
    display: inline-flex; align-items: center; gap: 8px; margin-bottom: 8px;
    background: var(--surface); border: 1px solid var(--border); border-radius: 999px;
    padding: 4px 12px; font-size: 12px; color: var(--accent);
  }
  .file-chip button { background: none; border: none; color: var(--muted); cursor: pointer; font-size: 14px; padding: 0 2px; line-height: 1; }
  .file-chip button:hover { color: var(--text); }
  .file-tray { display: none; flex-wrap: wrap; align-items: center; gap: 6px; margin-bottom: 8px; }
  .file-tray .file-chip { margin-bottom: 0; max-width: 100%; }
  .file-tray .file-chip span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 220px; }
  .file-size-meta { font-size: 11px; color: var(--muted); margin-left: 4px; }
  .math-display { display: block; overflow-x: auto; padding: 6px 0; text-align: center; }
  .katex { font-size: 1.03em; color: inherit; }
  .katex-display { margin: 8px 0; overflow-x: auto; overflow-y: hidden; }
  .composer {
    display: flex; align-items: flex-end; gap: 8px; background: var(--surface);
    border: 1px solid var(--border); border-radius: 28px; padding: 8px 12px;
    transition: border-color .24s cubic-bezier(.22,1,.36,1), box-shadow .24s cubic-bezier(.22,1,.36,1), transform .26s cubic-bezier(.22,1,.36,1);
  }
  .composer:focus-within { box-shadow: 0 6px 20px rgba(44,36,30,.12); }
  html[data-theme="dark"] .composer:focus-within { box-shadow: 0 6px 20px rgba(0,0,0,.32); }
  .composer:focus-within { border-color: var(--accent); }
  textarea {
    flex: 1; background: transparent; border: none; color: var(--text); outline: none;
    resize: none; max-height: 180px; font: inherit; line-height: 1.45; padding: 6px 4px;
  }
  .web-toggle {
    display: inline-flex; align-items: center; gap: 5px;
    background: var(--bg); color: var(--muted); border: 1px solid var(--border);
    border-radius: 999px; padding: 5px 10px; font-size: 12px; line-height: 1.2;
    cursor: pointer; margin-bottom: 2px; flex-shrink: 0;
    transition: background .22s cubic-bezier(.22,1,.36,1), color .22s cubic-bezier(.22,1,.36,1), border-color .22s cubic-bezier(.22,1,.36,1), opacity .22s ease;
  }
  .web-toggle svg { width: 13px; height: 13px; flex-shrink: 0; }
  .dd-wrap { position: relative; display: inline-flex; align-items: center; flex-shrink: 0; }
  .dd-wrap.web-range-wrap { display: none; }
  .dd-wrap.web-range-wrap.show { display: inline-flex; }
  .dd-btn {
    display: inline-flex; align-items: center; justify-content: space-between; gap: 5px;
    height: 30px; padding: 0 10px; border-radius: 999px;
    border: 1px solid var(--border); background: var(--bg); color: var(--text);
    font-size: 12px; font-weight: 500; cursor: pointer; white-space: nowrap;
    transition: border-color .15s, background .15s, transform .12s;
  }
  .dd-btn.web-range-btn { color: var(--accent); font-weight: 600; font-size: 11.5px; padding: 0 9px; }
  .dd-btn:hover, .dd-btn[aria-expanded="true"] { border-color: var(--accent); background: var(--surface-hover); }
  .dd-btn:active { transform: scale(.95); }
  .dd-caret { font-size: 10px; opacity: .75; line-height: 1; }
  .dd-menu {
    display: none; position: absolute; bottom: calc(100% + 8px); right: 0; z-index: 45;
    min-width: 196px; background: var(--sidebar); border: 1px solid var(--border);
    border-radius: 16px; padding: 6px;
    box-shadow: 0 12px 30px rgba(0,0,0,.35);
    transform-origin: bottom right;
  }
  html[data-theme="light"] .dd-menu { box-shadow: 0 10px 26px rgba(45,32,20,.14); }
  .dd-menu.open { display: block; animation: modalPop .14s ease-out; }
  .dd-tabs {
    display: grid; grid-template-columns: 1fr 1fr; gap: 4px;
    background: var(--bg); border: 1px solid var(--border);
    border-radius: 10px; padding: 3px; margin-bottom: 6px;
  }
  .dd-tab {
    border: none; background: transparent; color: var(--muted);
    font-size: 11px; font-weight: 600; padding: 5px 8px; border-radius: 7px;
    cursor: pointer; transition: background .15s, color .15s;
  }
  .dd-tab:hover { color: var(--text); }
  .dd-tab.active { background: var(--surface-hover); color: var(--accent); }
  .dd-list {
    display: flex; flex-direction: column; gap: 2px;
    max-height: 178px; /* tepat 5 baris */
    overflow-y: auto; overflow-x: hidden; padding-right: 2px;
    scrollbar-width: thin; scrollbar-color: var(--muted) transparent;
  }
  .dd-list::-webkit-scrollbar { width: 6px; }
  .dd-list::-webkit-scrollbar-track { background: transparent; }
  .dd-list::-webkit-scrollbar-thumb { background: var(--border); border-radius: 999px; }
  .dd-list::-webkit-scrollbar-thumb:hover { background: var(--muted); }
  .dd-item {
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
    width: 100%; height: 34px; min-height: 34px; padding: 0 10px;
    border: 1px solid transparent; border-radius: 10px;
    background: transparent; color: var(--text);
    font-size: 12.5px; text-align: left; cursor: pointer;
    white-space: nowrap; transition: background .12s, color .12s, border-color .12s;
  }
  .dd-item:hover { background: var(--surface-hover); }
  .dd-item.active {
    background: var(--surface); border-color: var(--accent);
    color: var(--accent); font-weight: 600;
  }
  .dd-sub { font-size: 10.5px; color: var(--muted); font-weight: 400; }
  .dd-wrap.or-model-wrap { display: none; }
  .dd-wrap.or-model-wrap.show { display: inline-flex; }
  .dd-btn.or-model-btn { max-width: 148px; }
  .dd-btn.or-model-btn span:first-child { overflow: hidden; text-overflow: ellipsis; }
  .dd-search {
    width: 100%; background: var(--bg); color: var(--text);
    border: 1px solid var(--border); border-radius: 9px;
    padding: 6px 9px; font-size: 12px; outline: none; margin-bottom: 6px;
  }
  .dd-search:focus { border-color: var(--accent); }
  .dd-search::placeholder { color: var(--muted); opacity: .82; }
  .dd-tag {
    font-size: 10px; font-weight: 600; padding: 1px 5px; border-radius: 6px;
    border: 1px solid var(--border); color: var(--muted); flex-shrink: 0;
  }
  .dd-tag.free { color: var(--accent); border-color: var(--accent); }
  .dd-lat { font-size: 10px; color: var(--muted); font-variant-numeric: tabular-nums; flex-shrink: 0; }
  .web-toggle.on {
    background: var(--accent); color: var(--accent-ink); border-color: var(--accent);
    font-weight: 600;
  }
  .web-toggle:disabled, .web-toggle.exhausted {
    opacity: .42; cursor: not-allowed; text-decoration: line-through;
  }
  @media (hover: hover) and (pointer: fine) {
    .web-toggle:not(:disabled):not(.on):hover { color: var(--text); border-color: var(--accent); }
  }
  @media (max-width: 420px) {
    .web-toggle span { display: none; }
    .web-toggle { padding: 6px; }
  }
  .web-sources {
    margin: 0 0 8px 0; font-size: 12px; color: var(--muted);
    background: var(--surface); border: 1px solid var(--border);
    border-radius: 10px; padding: 7px 10px;
  }
  .web-sources summary { cursor: pointer; font-weight: 500; color: var(--text); }
  .web-sources ul { margin: 6px 0 2px 16px; padding: 0; }
  .web-sources li { margin: 3px 0; word-break: break-word; }
  .agent-trace {
    margin: 0 0 10px; border: 1px solid var(--border); border-radius: 10px;
    background: var(--surface); font-size: 12.5px; overflow: hidden;
  }
  .agent-trace summary {
    cursor: pointer; padding: 7px 12px; color: var(--accent); font-weight: 600;
    list-style: none; display: flex; align-items: center; gap: 6px;
  }
  .agent-trace summary::-webkit-details-marker { display: none; }
  .agent-trace summary::before { content: "▸"; font-size: 11px; transition: transform .15s; }
  .agent-trace[open] summary::before { transform: rotate(90deg); }
  .agent-steps { border-top: 1px solid var(--border); padding: 8px 12px; display: flex; flex-direction: column; gap: 8px; max-height: 280px; overflow-y: auto; }
  .agent-step { padding: 7px 9px; border-radius: 8px; background: var(--bg); border: 1px solid var(--border); line-height: 1.45; }
  .agent-step-head { display: flex; align-items: center; gap: 6px; font-weight: 600; margin-bottom: 3px; color: var(--text); }
  .agent-badge { font-size: 10.5px; padding: 1px 6px; border-radius: 999px; background: var(--accent-soft, rgba(217,171,115,.15)); color: var(--accent); border: 1px solid var(--accent); }
  .agent-step-obs { margin-top: 4px; color: var(--muted); font-size: 11.5px; white-space: pre-wrap; word-break: break-word; max-height: 110px; overflow-y: auto; }
  .active-chip-bar {
    display: flex; flex-wrap: wrap; align-items: center; gap: 6px;
    margin: 0 4px 6px; min-height: 0;
  }
  .active-chip-bar:empty { display: none; margin: 0; }
  .mode-chip {
    display: inline-flex; align-items: center; gap: 5px;
    padding: 3px 9px; border-radius: 999px; font-size: 12px; font-weight: 500;
    background: var(--surface); border: 1px solid var(--accent); color: var(--accent);
    line-height: 1.3;
  }
  .mode-chip .chip-x {
    background: none; border: none; color: inherit; cursor: pointer;
    font-size: 13px; line-height: 1; padding: 0 2px; opacity: .75;
  }
  .mode-chip .chip-x:hover { opacity: 1; }
  .active-chip-bar .web-range-wrap,
  .active-chip-bar .or-model-wrap,
  .active-chip-bar .prov-model-wrap { display: none; }
  .active-chip-bar .web-range-wrap.show,
  .active-chip-bar .or-model-wrap.show,
  .active-chip-bar .prov-model-wrap.show { display: inline-flex; }
  .active-chip-bar .dd-btn {
    padding: 3px 9px; font-size: 12px; border-radius: 999px;
    background: var(--surface); border: 1px solid var(--border);
  }
  .active-chip-bar .dd-menu {
    left: 0; right: auto; max-width: calc(100vw - 24px);
  }
  @media (max-width: 640px) {
    .active-chip-bar .dd-menu {
      position: fixed; left: 12px; right: 12px; bottom: 112px;
      width: auto; min-width: 0 !important; max-width: none; z-index: 80;
    }
  }
  .mic-btn {
    width: 34px; height: 34px; border-radius: 50%; border: none;
    background: transparent; color: var(--muted); cursor: pointer;
    display: inline-flex; align-items: center; justify-content: center;
    flex-shrink: 0; transition: background .15s, color .15s;
  }
  .mic-btn:hover { background: var(--surface-hover); color: var(--text); }
  .mic-btn svg { width: 18px; height: 18px; }
  .mic-wrap { position: relative; display: inline-flex; align-items: center; flex-shrink: 0; }
  .mic-btn.loop-on { color: var(--accent); }
  .mic-btn.speaking {
    color: var(--accent-ink); background: var(--accent);
    animation: micPulse 1.2s infinite ease-in-out;
  }
  .mic-btn.recording {
    color: #fff; background: #d9534f;
    animation: micPulse 1.1s infinite ease-in-out;
  }
  #voiceModeMenu { min-width: 275px; right: 0; left: auto; bottom: calc(100% + 10px); padding: 6px; }
  #voiceModeMenu.open { display: flex; flex-direction: column; gap: 4px; }
  #voiceModeMenu .dd-item {
    display: flex; flex-direction: column; align-items: flex-start; justify-content: center; gap: 2px;
    height: 50px; min-height: 50px; white-space: nowrap; line-height: 1.3;
    padding: 8px 12px; border-radius: 10px; width: 100%;
  }
  #voiceModeMenu .dd-sub { font-size: 11px; color: var(--muted); font-weight: 400; line-height: 1.3; white-space: nowrap; }
  @media (max-width: 640px) {
    #voiceModeMenu .dd-item { height: auto; min-height: 50px; white-space: normal; }
    #voiceModeMenu .dd-sub { white-space: normal; }
  }
  #voiceModeMenu .dd-item.active .dd-sub { color: var(--muted); }
  @media (max-width: 640px) {
    #voiceModeMenu { position: fixed; left: 12px; right: 12px; bottom: 84px; min-width: 0; width: auto; z-index: 80; }
  }
  .sk-dd-wrap { position: relative; width: 100%; }
  .sk-dd-btn {
    width: 100%; display: flex; align-items: center; justify-content: space-between; gap: 8px;
    background: var(--bg); color: var(--text); border: 1px solid var(--border);
    border-radius: 10px; padding: 8px 10px; font: inherit; font-size: 12.5px; cursor: pointer;
    text-align: left; transition: border-color .15s, background .15s;
  }
  .sk-dd-btn:hover { background: var(--surface-hover); border-color: var(--muted); }
  .sk-dd-btn .chev { color: var(--muted); font-size: 11px; flex-shrink: 0; }
  .sk-dd-menu {
    position: absolute; top: calc(100% + 4px); left: 0; right: 0; bottom: auto;
    min-width: 0; width: 100%; z-index: 90; padding: 5px; max-height: 230px; overflow-y: auto;
  }
  .sk-dd-menu .dd-item { width: 100%; padding: 7px 10px; border-radius: 8px; font-size: 12.5px; }
  .btn-danger-ghost {
    background: transparent; color: var(--err); border: 1px solid var(--err);
    border-radius: 9px; padding: 6px 12px; font: inherit; font-size: 12.5px; cursor: pointer;
    transition: background .15s;
  }
  .btn-danger-ghost:hover { background: var(--err-soft); }
  .voice-range-row { display: flex; align-items: center; gap: 12px; margin-top: 4px; }
  .voice-range {
    flex: 1; -webkit-appearance: none; appearance: none; height: 6px; border-radius: 999px;
    background: var(--border); outline: none; cursor: pointer;
  }
  .voice-range::-webkit-slider-thumb {
    -webkit-appearance: none; appearance: none; width: 16px; height: 16px; border-radius: 50%;
    background: var(--accent); border: 2px solid var(--bg); cursor: pointer;
    box-shadow: 0 1px 4px rgba(0,0,0,.35);
  }
  .voice-range::-moz-range-thumb {
    width: 16px; height: 16px; border-radius: 50%;
    background: var(--accent); border: 2px solid var(--bg); cursor: pointer;
  }
  .voice-range-val { min-width: 44px; text-align: right; font-size: 13px; font-weight: 600; color: var(--accent); font-variant-numeric: tabular-nums; }
  .tts-tw {
    border-radius: 2px;
    background-image: linear-gradient(var(--accent), var(--accent));
    background-repeat: no-repeat;
    background-position: 0 100%;
    background-size: 0% 2px;
    padding-bottom: 1px;
    transition: background-color 160ms ease;
  }
  .act-btn.tts-replay-btn.playing { color: var(--accent); border-color: var(--accent); }
  .tts-tw.tts-sent-active {
    background-color: color-mix(in srgb, var(--accent) 11%, transparent);
    background-size: var(--p, 0%) 2px;
  }
  #skillsFormView .set-textarea { min-height: 220px; }
  @keyframes micPulse { 0%, 100% { opacity: 1; transform: scale(1); } 50% { opacity: .75; transform: scale(1.06); } }
  .menu-toggle-pill {
    margin-left: auto; font-size: 10.5px; font-weight: 700;
    padding: 2px 7px; border-radius: 999px;
    border: 1px solid var(--border); color: var(--muted);
  }
  .menu-toggle-pill.on { border-color: var(--accent); color: var(--accent); background: var(--surface-hover); }
  .set-num-row { display: flex; align-items: center; gap: 10px; margin-top: 8px; }
  .set-num-row input[type="number"] { width: 88px; }
  .export-wrap { position: relative; display: inline-flex; }
  .export-menu {
    display: none; position: absolute; bottom: calc(100% + 6px); left: 0;
    min-width: 215px; background: var(--surface); border: 1px solid var(--border);
    border-radius: 12px; padding: 6px; box-shadow: 0 10px 28px rgba(0,0,0,.35);
    z-index: 60; flex-direction: column; gap: 2px;
  }
  .export-menu.down { bottom: auto; top: calc(100% + 6px); left: auto; right: 0; }
  .export-menu.open { display: flex; }
  .export-item {
    width: 100%; text-align: left; background: transparent; border: none;
    color: var(--text); font-size: 12.5px; padding: 7px 10px; border-radius: 8px;
    cursor: pointer; display: flex; flex-direction: column; gap: 1px;
  }
  .export-item:hover { background: var(--surface-hover); }
  .export-item small { color: var(--muted); font-size: 10.5px; }
  .preview-frame {
    width: 100%; height: 68vh; border: 1px solid var(--border);
    border-radius: 10px; background: var(--bg);
  }
  .web-sources a { color: var(--accent); text-decoration: none; }
  .web-sources a:hover { text-decoration: underline; }
  .ai-body a { color: var(--accent); text-decoration: none; border-bottom: 1px dotted var(--accent); }
  .ai-body a:hover { border-bottom-style: solid; }
  .cite-link {
    position: relative; display: inline-flex; align-items: center; gap: 3px;
    font-size: 11.5px; font-weight: 600; padding: 1px 8px; border-radius: 999px;
    background: var(--surface); border: 1px solid var(--border) !important;
    color: var(--accent) !important; text-decoration: none !important; margin-left: 2px;
    transition: border-color .18s ease, background .18s ease;
  }
  .cite-link::after {
    content: attr(data-url-tip);
    display: none;
    position: absolute; right: 0; left: auto; bottom: calc(100% + 6px); z-index: 30;
    background: var(--bg); color: var(--text); border: 1px solid var(--border);
    border-radius: 9px; padding: 5px 9px; font-size: 11px; font-weight: 400;
    white-space: nowrap; max-width: min(300px, 85vw); overflow: hidden; text-overflow: ellipsis;
    box-shadow: 0 8px 20px rgba(0,0,0,.28);
    pointer-events: none;
  }
  @media (hover: hover) and (pointer: fine) {
    .cite-link:hover { border-color: var(--accent) !important; background: var(--bg); }
    .cite-link:hover::after { display: block; }
  }
  .liq-card {
    margin: 0 0 10px 0; background: var(--surface); border: 1px solid var(--border);
    border-radius: 14px; padding: 10px 13px; display: flex; flex-direction: column; gap: 8px;
  }
  .liq-head {
    display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
    font-size: 12px; font-weight: 600; color: var(--text);
  }
  .liq-src { font-size: 11px; color: var(--muted); font-weight: 400; }
  .liq-grid { display: grid; grid-template-columns: 1fr auto; gap: 12px; align-items: center; }
  .liq-rows { display: flex; flex-direction: column; gap: 5px; font-size: 12.5px; }
  .liq-row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  .liq-lbl { color: var(--muted); min-width: 68px; font-size: 11.5px; }
  .liq-val { color: var(--text); font-weight: 600; font-variant-numeric: tabular-nums; }
  .liq-sym {
    display: inline-flex; align-items: center; justify-content: center;
    padding: 0 6px; border-radius: 999px; font-weight: 700; font-size: 11.5px;
    border: 1px solid var(--border); background: var(--bg); color: var(--accent);
  }
  .liq-pct { font-size: 11.5px; font-weight: 600; font-variant-numeric: tabular-nums; }
  .liq-pct.up { color: var(--ok, #4ade80); }
  .liq-pct.dn { color: var(--err, #f87171); }
  .liq-pct.flat { color: var(--muted); }
  .liq-svg { width: 132px; height: 50px; flex-shrink: 0; overflow: visible; }
  @media (max-width: 520px) {
    .liq-grid { grid-template-columns: 1fr; }
    .liq-svg { width: 100%; max-width: 220px; }
  }
  .web-warn {
    margin: 0 0 8px 0; font-size: 12px; color: var(--warn, var(--accent));
    background: var(--surface); border: 1px dashed var(--border);
    border-radius: 10px; padding: 6px 10px;
  }
  select.route {
    background: var(--bg); color: var(--text); border: 1px solid var(--border);
    border-radius: 999px; padding: 5px 10px; font-size: 12px; outline: none;
    cursor: pointer; margin-bottom: 2px;
  }
  .send-btn {
    width: 34px; height: 34px; border-radius: 50%; border: none;
    background: var(--accent); color: var(--accent-ink); cursor: pointer;
    font-weight: 700; font-size: 16px; flex-shrink: 0;
    display: inline-flex; align-items: center; justify-content: center;
  }
  .send-btn:disabled { opacity: .35; cursor: not-allowed; }
  .disclaimer { text-align: center; font-size: 11px; color: var(--muted); margin-top: 8px; }
  .modal-backdrop {
    position: fixed; inset: 0; z-index: 40;
    background: rgba(10,8,6,.55); backdrop-filter: blur(2px);
    display: flex; align-items: center; justify-content: center; padding: 16px;
    opacity: 0; visibility: hidden; pointer-events: none;
    transition: opacity .22s ease, visibility .22s ease;
  }
  .modal-backdrop.open { opacity: 1; visibility: visible; pointer-events: auto; }
  .modal {
    width: min(820px, 100%); max-height: 86vh; overflow-y: auto;
    background: var(--bg); border: 1px solid var(--border); border-radius: 16px;
    box-shadow: var(--shadow); padding: 18px 20px;
    opacity: 0; transform: translateY(10px) scale(.97);
    transition: opacity .24s cubic-bezier(.22,1,.36,1), transform .26s cubic-bezier(.22,1,.36,1);
  }
  .modal-backdrop.open .modal { opacity: 1; transform: translateY(0) scale(1); }
  .modal-head {
    display: flex; align-items: center; justify-content: space-between;
    padding-bottom: 12px; border-bottom: 1px solid var(--border); margin-bottom: 14px;
  }
  .modal-head h2 { font-size: 16px; font-weight: 600; }
  .modal-actions { display: flex; gap: 8px; align-items: center; }
  .badge { font-size: 11px; padding: 2px 8px; border-radius: 999px; white-space: nowrap; }
  .badge.ok { color: var(--ok); background: var(--ok-soft); }
  .badge.off { color: var(--err); background: var(--err-soft); }
  .model-tag {
    display: inline-block; font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 11.5px; background: var(--surface); border: 1px solid var(--border);
    padding: 1px 6px; border-radius: 6px; margin: 1px 2px 1px 0;
  }
  .modal-note { font-size: 12px; color: var(--muted); margin-top: 12px; }
  .msg-user { display: flex; flex-direction: column; align-items: flex-end; gap: 4px; }
  .user-actions { display: flex; gap: 4px; align-items: center; opacity: .72; transition: opacity .15s; }
  .msg-user:hover .user-actions { opacity: 1; }
  .act-btn {
    background: transparent; border: 1px solid transparent; color: var(--muted);
    border-radius: 8px; padding: 3px 8px; font-size: 11.5px; cursor: pointer;
    display: inline-flex; align-items: center; gap: 5px; line-height: 1.2;
  }
  .act-btn:hover { color: var(--text); background: var(--surface); border-color: var(--border); }
  .act-btn svg { width: 13px; height: 13px; display: block; flex-shrink: 0; }
  .ai-actions { display: flex; flex-wrap: wrap; gap: 4px; align-items: center; margin-top: 2px; }
  .edit-box {
    width: min(640px, 92%); background: var(--surface); border: 1px solid var(--accent);
    border-radius: 16px; padding: 10px 12px; display: flex; flex-direction: column; gap: 8px;
  }
  .edit-box textarea {
    width: 100%; min-height: 76px; max-height: 240px; resize: vertical;
    background: var(--bg); color: var(--text); border: 1px solid var(--border);
    border-radius: 10px; padding: 8px 10px; font: inherit; font-size: 14.5px; line-height: 1.5; outline: none;
  }
  .edit-box textarea:focus { border-color: var(--accent); }
  .edit-actions { display: flex; justify-content: flex-end; gap: 8px; }
  .btn-primary {
    background: var(--accent); color: var(--accent-ink); border: none;
    border-radius: 999px; padding: 5px 14px; font-size: 12.5px; font-weight: 600; cursor: pointer;
  }
  .btn-primary:hover { filter: brightness(1.06); }
  .btn-danger {
    background: var(--err); color: #1b1815; border: none;
    border-radius: 999px; padding: 5px 14px; font-size: 12.5px; font-weight: 600; cursor: pointer;
  }
  .btn-ghost {
    background: transparent; color: var(--text); border: 1px solid var(--border);
    border-radius: 999px; padding: 5px 13px; font-size: 12.5px; cursor: pointer;
  }
  .btn-ghost:hover { background: var(--surface-hover); }
  .send-btn.stop-mode { background: var(--err); color: #1b1815; font-size: 13px; }
  .err-card {
    color: var(--text); background: var(--err-soft); border: 1px solid rgba(224,130,117,.38);
    padding: 12px 14px; border-radius: 14px; font-size: 13.5px; display: flex; flex-direction: column; gap: 7px;
  }
  .err-title { color: var(--err); font-weight: 600; font-size: 13.5px; }
  .err-sol { color: var(--text); font-size: 13px; }
  .err-sol strong { color: var(--accent); font-weight: 600; }
  .err-actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 2px; }
  .err-raw { font-size: 11.5px; color: var(--muted); }
  .err-raw summary { cursor: pointer; }
  .err-raw pre {
    white-space: pre-wrap; word-break: break-word; margin-top: 6px;
    background: var(--code-bg); padding: 8px 10px; border-radius: 8px;
    border: 1px solid var(--border); max-height: 150px; overflow-y: auto;
  }
  .cancel-note {
    font-size: 12.5px; color: var(--muted); font-style: italic;
    padding: 6px 12px; border-left: 2px solid var(--border);
  }
  .viewer-modal { width: min(1040px, 96vw); height: min(86vh, 860px); display: flex; flex-direction: column; }
  .viewer-body {
    flex: 1; overflow: auto; background: var(--diagram-bg);
    border: 1px solid var(--border); border-radius: 12px; padding: 16px;
  }
  .viewer-body pre { font-size: 13.5px; line-height: 1.55; white-space: pre; margin: 0; }
  .viewer-body svg { max-width: 100%; height: auto; display: block; margin: 0 auto; }
  .confirm-modal { width: min(410px, 94vw); }
  .confirm-msg { font-size: 14px; color: var(--text); margin: 4px 0 16px; line-height: 1.55; }
  .confirm-btns { display: flex; justify-content: flex-end; gap: 8px; }
  .close-x {
    background: transparent; border: 1px solid var(--border); color: var(--text);
    width: 30px; height: 30px; border-radius: 50%; font-size: 18px; line-height: 1;
    cursor: pointer; display: inline-flex; align-items: center; justify-content: center;
  }
  .close-x:hover { background: var(--err-soft); color: var(--err); border-color: var(--err); }
  .attach-wrap { position: relative; display: flex; align-items: center; }
  .attach-btn {
    transition: transform .26s cubic-bezier(.22,1,.36,1), background .18s ease, border-color .18s ease, color .18s ease;
    border: 1px solid transparent;
  }
  .attach-btn.open {
    transform: rotate(45deg);
    background: var(--surface-hover);
    border-color: var(--accent);
    color: var(--accent);
  }
  .attach-menu {
    position: absolute;
    bottom: calc(100% + 12px);
    left: 0;
    min-width: 230px;
    background: var(--sidebar);
    border: 1px solid var(--border);
    border-radius: 16px;
    box-shadow: var(--shadow);
    padding: 6px;
    z-index: 35;
    transform-origin: bottom left;
    opacity: 0;
    visibility: hidden;
    transform: translateY(10px) scale(.97);
    pointer-events: none;
    transition: opacity .24s cubic-bezier(.22,1,.36,1), transform .26s cubic-bezier(.22,1,.36,1), visibility .24s ease;
  }
  .attach-menu.open {
    opacity: 1;
    visibility: visible;
    transform: translateY(0) scale(1);
    pointer-events: auto;
  }
  .menu-item {
    width: 100%; display: flex; align-items: center; gap: 11px;
    padding: 10px 12px; border-radius: 11px; border: none;
    background: transparent; color: var(--text); font: inherit; font-size: 13.5px;
    cursor: pointer; text-align: left;
    transition: background .14s, transform .14s, color .14s;
  }
  .menu-item:hover { background: var(--surface-hover); transform: translateX(2px); }
  .menu-item svg { width: 17px; height: 17px; flex-shrink: 0; color: var(--accent); }
  .menu-sub { display: block; font-size: 11px; color: var(--muted); line-height: 1.25; margin-top: 1px; }
  .menu-sep { height: 1px; background: var(--border); margin: 5px 8px; }
  .cloud-input {
    width: 100%; background: var(--bg); color: var(--text); border: 1px solid var(--border);
    border-radius: 10px; padding: 9px 11px; font: inherit; font-size: 13.5px; outline: none;
  }
  .cloud-input:focus { border-color: var(--accent); }
  .cloud-err { font-size: 12.5px; color: var(--err); margin-top: 8px; min-height: 18px; }
  .modal-backdrop.open .modal { animation: modalPop .2s cubic-bezier(.22,1,.36,1); }
  @keyframes modalPop {
    from { opacity: 0; transform: translateY(8px) scale(.97); }
    to { opacity: 1; transform: translateY(0) scale(1); }
  }
  .msg-user, .msg-ai { animation: msgFade .2s ease; }
  @keyframes msgFade {
    from { opacity: 0; transform: translateY(5px); }
    to { opacity: 1; transform: translateY(0); }
  }
  .pill-btn, .theme-btn, .send-btn, .new-btn, .status-btn, .act-btn, .mini-btn {
    transition: background .15s, border-color .15s, color .15s, transform .14s;
  }
  .send-btn:active, .pill-btn:active, .theme-btn:active { transform: scale(.94); }
  .chat-stage { position: relative; flex: 1; display: flex; flex-direction: column; min-height: 0; }
  .jump-btn {
    position: absolute; left: 50%; z-index: 15;
    width: 34px; height: 34px; border-radius: 50%;
    border: 1px solid var(--border); background: var(--sidebar); color: var(--text);
    box-shadow: 0 8px 22px rgba(44,36,30,.18); cursor: pointer;
    display: inline-flex; align-items: center; justify-content: center;
    opacity: 0; visibility: hidden; pointer-events: none;
    transition: opacity .24s cubic-bezier(.22,1,.36,1), transform .26s cubic-bezier(.22,1,.36,1), visibility .24s ease, border-color .18s ease, background .18s ease, color .18s ease;
  }
  html[data-theme="dark"] .jump-btn { box-shadow: 0 8px 22px rgba(0,0,0,.42); }
  .jump-btn svg { width: 16px; height: 16px; display: block; }
  .jump-btn.jump-up { top: 12px; transform: translate(-50%, -10px) scale(.97); }
  .jump-btn.jump-down { bottom: 14px; transform: translate(-50%, 10px) scale(.97); }
  .jump-btn.visible { opacity: .96; visibility: visible; pointer-events: auto; transform: translate(-50%, 0) scale(1); }
  .jump-btn:hover { background: var(--surface-hover); border-color: var(--accent); color: var(--accent); }
  .jump-btn.visible:active { transform: translate(-50%, 0) scale(.94); transition-duration: .12s; }

  .code-icon-btn {
    position: relative; background: transparent; color: var(--muted);
    border: 1px solid transparent; border-radius: 7px;
    width: 28px; height: 28px; padding: 0; cursor: pointer;
    display: inline-flex; align-items: center; justify-content: center;
    transition: background .14s, color .14s, border-color .14s;
  }
  .code-icon-btn svg { width: 14px; height: 14px; display: block; }
  .code-icon-btn:hover { color: var(--text); background: var(--surface-hover); border-color: var(--border); }
  .code-icon-btn.close-code:hover { color: var(--err); background: var(--err-soft); border-color: var(--err); }
  .code-icon-btn.copied { color: var(--ok); border-color: var(--ok); background: var(--ok-soft); }
  .code-icon-btn[data-tip]::after {
    content: attr(data-tip);
    position: absolute; bottom: calc(100% + 6px); left: 50%;
    transform: translateX(-50%) translateY(3px);
    background: var(--text); color: var(--bg);
    font-size: 11px; font-weight: 500; white-space: nowrap;
    padding: 3px 7px; border-radius: 6px;
    opacity: 0; pointer-events: none; z-index: 30;
    transition: opacity .12s ease, transform .12s ease;
  }
  @media (hover: hover) and (pointer: fine) {
    .code-icon-btn[data-tip]:hover::after { opacity: 1; transform: translateX(-50%) translateY(0); }
  }
  .code-box { overflow: visible; }
  .code-box .code-head { border-radius: 11px 11px 0 0; }
  .code-box pre { border-radius: 0 0 11px 11px; }
  .code-file-card { display: none; align-items: center; justify-content: space-between; gap: 12px; padding: 11px 14px; }
  .code-file-left { display: flex; align-items: center; gap: 10px; min-width: 0; }
  .code-file-left svg { width: 18px; height: 18px; color: var(--accent); flex-shrink: 0; }
  .code-file-name { font-size: 13.5px; font-weight: 600; color: var(--text); }
  .code-file-meta { font-size: 11.5px; color: var(--muted); }
  .code-box.collapsed .code-head,
  .code-box.collapsed pre { display: none; }
  .code-box.collapsed .code-file-card { display: flex; }
  @media (min-width: 721px) {
    body.side-open #toggleSide { display: none; }
  }
  @media (max-width: 720px) {
    aside {
      position: fixed; z-index: 25; top: 0; bottom: 0; left: 0;
      margin-left: 0; transform: translateX(0); opacity: 1;
      box-shadow: var(--shadow);
    }
    aside.hidden { margin-left: 0; transform: translateX(-100%); opacity: 0; pointer-events: none; }
    .side-backdrop { z-index: 24; }
    .bubble { max-width: 92%; }
    .head-focus { display: none; }
  }
</style>
<script defer src="https://cdn.jsdelivr.net/npm/marked@15.0.7/marked.min.js"></script>
<script defer src="https://cdn.jsdelivr.net/npm/dompurify@3.2.4/dist/purify.min.js"></script>
</head>
<body>
  <div class="side-backdrop" id="sideBackdrop"></div>
  <aside id="sidebar">
    <div class="brand-row">
      <div class="brand">
        <svg class="logo-mark" viewBox="0 0 28 28" fill="none" aria-hidden="true"><defs><filter id="sketch-side" x="-15%" y="-15%" width="130%" height="130%"><feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" seed="3" result="noise"/><feDisplacementMap in="SourceGraphic" in2="noise" scale="0.75" xChannelSelector="R" yChannelSelector="G"/></filter></defs><g filter="url(#sketch-side)"><rect x="1.2" y="1.2" width="25.6" height="25.6" rx="7.2" fill="var(--logo-bg)" stroke="var(--border)" stroke-width="1.2"/><path d="M14 6.1a7.9 7.9 0 0 1 7.6 5.8" stroke="var(--accent)" stroke-width="2.1" stroke-linecap="round"/><path d="M14 21.9a7.9 7.9 0 0 1-7.6-5.8" stroke="var(--accent)" stroke-width="2.1" stroke-linecap="round"/><path d="M21.2 15.2a7.9 7.9 0 0 1-5.1 6.3" stroke="var(--accent)" stroke-width="1.3" stroke-linecap="round" stroke-dasharray="1.8 1.5" opacity=".75"/><path d="M6.8 12.8a7.9 7.9 0 0 1 5.1-6.3" stroke="var(--accent)" stroke-width="1.3" stroke-linecap="round" stroke-dasharray="1.8 1.5" opacity=".75"/><circle cx="14" cy="14" r="3.45" fill="var(--accent)"/><circle cx="14" cy="14" r="3.7" stroke="var(--accent)" stroke-width="0.6" opacity=".5"/></g></svg>
        AI Hub Lokal
      </div>
      <button class="side-close-btn has-tip" id="closeSidebarBtn" data-tip="Tutup sidebar" aria-label="Tutup sidebar">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="3"/><line x1="9" y1="3" x2="9" y2="21"/><polyline points="15 10 13 12 15 14"/></svg>
      </button>
    </div>

    <button class="new-btn" id="newChat">＋ Percakapan baru</button>

    <button type="button" class="side-nav-btn" id="openCollectionBtn" title="Kumpulan kode & diagram hasil AI">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/></svg>
      <span>Koleksi</span>
      <span class="status-pill" id="collectionCount" style="margin-left:auto">0</span>
    </button>

    <button type="button" class="side-nav-btn" id="openSkillsBtn" title="Skills & perintah berulang (/nama-skill)">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>
      <span>Skills</span>
      <span class="status-pill" id="skillsCount" style="margin-left:auto">2</span>
    </button>

    <button type="button" class="side-nav-btn" id="openProjectsBtn" title="Projects & memori terisolasi">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>
      <span>Projects</span>
      <span class="status-pill" id="projectsCount" style="margin-left:auto">0</span>
    </button>

    <div class="sec-label">Fokus Bidang</div>
    <input id="focusInput" class="focus-input" placeholder="cth: ekonomi + matematika">
    <div class="focus-pills">
      <button class="pill-btn active" data-focus="">Bebas</button>
      <button class="pill-btn" data-focus="auto">Auto</button>
    </div>

    <div class="sec-label">
      <span>Percakapan</span>
      <span id="tabCount" style="font-size:10.5px;">0</span>
    </div>
    <div class="tab-list" id="tabList">
      <div class="tab-empty">Tab muncul otomatis saat chat dimulai.</div>
    </div>

    <div class="side-foot">
      <button type="button" class="side-settings-btn" id="openSettingsBtn" title="Pengaturan batas upload">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>
        <span>Pengaturan</span>
      </button>
      Berjalan lokal (127.0.0.1). Semua tab &amp; riwayat hanya di RAM, aman untuk microSD.
    </div>
  </aside>

  <main>
    <header>
      <div class="head-left">
        <button class="logo-toggle has-tip" id="toggleSide" data-tip="Sidebar" aria-label="Buka sidebar">
          <svg class="icon-logo" viewBox="0 0 28 28" fill="none" aria-hidden="true"><defs><filter id="sketch-hdr" x="-15%" y="-15%" width="130%" height="130%"><feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" seed="3" result="noise"/><feDisplacementMap in="SourceGraphic" in2="noise" scale="0.75" xChannelSelector="R" yChannelSelector="G"/></filter></defs><g filter="url(#sketch-hdr)"><rect x="1.2" y="1.2" width="25.6" height="25.6" rx="7.2" fill="var(--logo-bg)" stroke="var(--border)" stroke-width="1.2"/><path d="M14 6.1a7.9 7.9 0 0 1 7.6 5.8" stroke="var(--accent)" stroke-width="2.1" stroke-linecap="round"/><path d="M14 21.9a7.9 7.9 0 0 1-7.6-5.8" stroke="var(--accent)" stroke-width="2.1" stroke-linecap="round"/><path d="M21.2 15.2a7.9 7.9 0 0 1-5.1 6.3" stroke="var(--accent)" stroke-width="1.3" stroke-linecap="round" stroke-dasharray="1.8 1.5" opacity=".75"/><path d="M6.8 12.8a7.9 7.9 0 0 1 5.1-6.3" stroke="var(--accent)" stroke-width="1.3" stroke-linecap="round" stroke-dasharray="1.8 1.5" opacity=".75"/><circle cx="14" cy="14" r="3.45" fill="var(--accent)"/><circle cx="14" cy="14" r="3.7" stroke="var(--accent)" stroke-width="0.6" opacity=".5"/></g></svg>
          <svg class="icon-side" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="3"/><line x1="9" y1="3" x2="9" y2="21"/></svg>
        </button>
        <span class="head-title" id="statusLine">Siap</span>
        <span class="proj-chip" id="activeProjChip" title="Project aktif (memori terisolasi)"><span class="proj-chip-name" id="activeProjName"></span><button type="button" class="proj-chip-x" id="exitProjBtn" title="Keluar dari project">×</button></span>
      </div>
      <div class="head-right">
        <span class="head-title head-focus" id="focusBadge"></span>
        <button class="theme-btn" id="themeToggle" title="Ganti mode tampilan">☀ Mode Baca</button>
      </div>
    </header>

    <div class="chat-stage">
      <button class="jump-btn jump-up" id="jumpUpBtn" title="Ke awal perintah ini / sebelumnya" aria-label="Lompat ke atas">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5"/><path d="m5 12 7-7 7 7"/></svg>
      </button>
      <button class="jump-btn jump-down" id="jumpDownBtn" title="Ke akhir jawaban ini / perintah berikutnya" aria-label="Lompat ke bawah">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 5v14"/><path d="m19 12-7 7-7-7"/></svg>
      </button>
      <section id="chat">
      <div class="wrap" id="msgs">
        <div class="empty" id="emptyState">
          <svg class="empty-logo" viewBox="0 0 28 28" fill="none" aria-hidden="true"><defs><filter id="sketch-emp" x="-15%" y="-15%" width="130%" height="130%"><feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" seed="3" result="noise"/><feDisplacementMap in="SourceGraphic" in2="noise" scale="0.75" xChannelSelector="R" yChannelSelector="G"/></filter></defs><g filter="url(#sketch-emp)"><rect x="1.2" y="1.2" width="25.6" height="25.6" rx="7.2" fill="var(--logo-bg)" stroke="var(--border)" stroke-width="1.2"/><path d="M14 6.1a7.9 7.9 0 0 1 7.6 5.8" stroke="var(--accent)" stroke-width="2.1" stroke-linecap="round"/><path d="M14 21.9a7.9 7.9 0 0 1-7.6-5.8" stroke="var(--accent)" stroke-width="2.1" stroke-linecap="round"/><path d="M21.2 15.2a7.9 7.9 0 0 1-5.1 6.3" stroke="var(--accent)" stroke-width="1.3" stroke-linecap="round" stroke-dasharray="1.8 1.5" opacity=".75"/><path d="M6.8 12.8a7.9 7.9 0 0 1 5.1-6.3" stroke="var(--accent)" stroke-width="1.3" stroke-linecap="round" stroke-dasharray="1.8 1.5" opacity=".75"/><circle cx="14" cy="14" r="3.45" fill="var(--accent)"/><circle cx="14" cy="14" r="3.7" stroke="var(--accent)" stroke-width="0.6" opacity=".5"/></g></svg>
          <h1>Halo, mau bahas apa?</h1>
          <p>Pilih Auto, Code, atau kunci provider di kotak bawah.</p>
        </div>
      </div>
      </section>
    </div>

    <footer>
      <div class="composer-wrap">
        <div id="slashPop" class="slash-pop" role="listbox" aria-label="Pilih skill"></div>
        <div id="fileTray" class="file-tray"></div>
        <div id="activeChipBar" class="active-chip-bar">
          <span class="mode-chip" id="webActiveChip" style="display:none">
            <span>Web</span>
            <button type="button" class="chip-x" id="webChipOff" title="Matikan pencarian web">×</button>
          </span>
          <div class="dd-wrap web-range-wrap" id="webRangeWrap">
            <button type="button" class="dd-btn web-range-btn" id="webRangeBtn" aria-haspopup="listbox" aria-expanded="false" title="Pilih rentang waktu pencarian web">
              <span id="webRangeLabel">1 mgg</span><span class="dd-caret">▾</span>
            </button>
            <div class="dd-menu" id="webRangeMenu" role="dialog" aria-label="Rentang waktu web" style="min-width:236px">
              <div class="dd-tabs" role="tablist">
                <button type="button" class="dd-tab active" data-wmode="rolling" role="tab">Mundur</button>
                <button type="button" class="dd-tab" data-wmode="quarter" role="tab">Kuartal</button>
              </div>
              <div class="dd-list" id="webRangeList" role="listbox"></div>
            </div>
          </div>
          <span class="mode-chip" id="agentActiveChip" style="display:none">
            <span id="agentChipLabel">Agent · maks 5</span>
            <button type="button" class="chip-x" id="agentChipOff" title="Matikan mode Agent">×</button>
          </span>
          <div class="dd-wrap or-model-wrap" id="orModelWrap">
            <button type="button" class="dd-btn or-model-btn" id="orModelBtn" aria-haspopup="listbox" aria-expanded="false" title="Pilih model OpenRouter (gratis / cari berbayar)">
              <span id="orModelLabel">Auto Gratis</span><span class="dd-caret">▾</span>
            </button>
            <div class="dd-menu" id="orModelMenu" role="dialog" aria-label="Pilih model OpenRouter" style="min-width:264px">
              <div class="dd-tabs" role="tablist">
                <button type="button" class="dd-tab active" data-ormode="free" role="tab">Gratis</button>
                <button type="button" class="dd-tab" data-ormode="all" role="tab">Semua</button>
              </div>
              <input type="text" class="dd-search" id="orModelSearch" placeholder="Cari model (cth: gemma, claude, gpt)..." autocomplete="off">
              <div class="dd-list" id="orModelList" role="listbox"></div>
            </div>
          </div>
          <div class="dd-wrap prov-model-wrap" id="provModelWrap">
            <button type="button" class="dd-btn" id="provModelBtn" aria-haspopup="listbox" aria-expanded="false" title="Pilih model manual untuk provider ini">
              <span id="provModelLabel">Auto Model</span><span class="dd-caret">▾</span>
            </button>
            <div class="dd-menu" id="provModelMenu" role="listbox" aria-label="Pilih model provider" style="min-width:248px">
              <div class="dd-list" id="provModelList"></div>
            </div>
          </div>
        </div>
        <div class="composer">
          <input type="file" id="fileInput" multiple hidden>
          <div class="attach-wrap" id="attachWrap">
            <button class="icon-btn attach-btn" id="attachBtn" title="Tambah file atau mode" aria-expanded="false">＋</button>
            <div class="attach-menu" id="attachMenu" role="menu">
              <button class="menu-item" id="menuUploadLocal" role="menuitem">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48"/></svg>
                <span>Upload file<span class="menu-sub">Perangkat lokal (foto, PDF, kode, teks)</span></span>
              </button>
              <button class="menu-item" id="menuUploadCloud" role="menuitem">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M17.5 19H9a7 7 0 1 1 6.71-9h1.79a4.5 4.5 0 1 1 0 9Z"/></svg>
                <span>Upload dari Cloud<span class="menu-sub">Tautan publik Drive, Docs, GitHub, URL</span></span>
              </button>
              <div class="menu-sep"></div>
              <button type="button" class="menu-item" id="webToggle" role="menuitemcheckbox" aria-pressed="false" aria-checked="false">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><path d="M2 12h20"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>
                <span>Web Search<span class="menu-sub">Cari info terbaru (Tavily → TinySearch)</span></span>
                <span class="menu-toggle-pill" id="webMenuPill">OFF</span>
              </button>
              <button type="button" class="menu-item" id="agentToggle" role="menuitemcheckbox" aria-pressed="false" aria-checked="false">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v3m0 12v3M3 12h3m12 0h3"/><circle cx="12" cy="12" r="4"/></svg>
                <span>Mode Agent<span class="menu-sub">ReAct loop (cari, baca URL, hitung, pasar)</span></span>
                <span class="menu-toggle-pill" id="agentMenuPill">OFF</span>
              </button>
            </div>
          </div>
          <textarea id="input" rows="1" placeholder="Tulis pesan..."></textarea>
          <div class="dd-wrap" id="routeWrap">
            <button type="button" class="dd-btn" id="routeBtn" aria-haspopup="listbox" aria-expanded="false" title="Mode / Provider AI">
              <span id="routeLabel">Auto (Cepat)</span><span class="dd-caret">▾</span>
            </button>
            <div class="dd-menu" id="routeMenu" role="listbox" aria-label="Pilih mode atau provider AI" style="min-width:176px">
              <div class="dd-list" id="routeList"></div>
            </div>
          </div>
          <select id="routeSelect" class="route" hidden aria-hidden="true" tabindex="-1">
            <option value="chat">Auto (Cepat)</option>
            <option value="code">Code (Kualitas)</option>
            <option value="Gemini">Gemini</option>
            <option value="Groq">Groq</option>
            <option value="Zai">Z.ai</option>
            <option value="NVIDIA">NVIDIA</option>
            <option value="OpenRouter">OpenRouter</option>
          </select>
          <div class="mic-wrap" id="micWrap">
            <button type="button" class="mic-btn" id="micBtn" title="Pilih mode suara" aria-label="Input suara" aria-haspopup="menu" aria-expanded="false">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10a7 7 0 0 0 14 0"/><line x1="12" y1="17" x2="12" y2="21"/><line x1="8" y1="21" x2="16" y2="21"/></svg>
            </button>
            <div class="dd-menu" id="voiceModeMenu" role="menu">
              <button type="button" class="dd-item active" data-vmode="one-way" role="menuitem">
                <span>1 Arah (Dikte)</span>
                <span class="dd-sub">Rekam → masuk ke kotak teks</span>
              </button>
              <button type="button" class="dd-item" data-vmode="two-way" role="menuitem">
                <span>2 Arah (Voice Loop)</span>
                <span class="dd-sub">Bicara → kirim → dibaca → dengar lagi</span>
              </button>
            </div>
          </div>
          <button class="send-btn" id="sendBtn" title="Kirim">↑</button>
        </div>
        <div class="disclaimer">AI Hub Lokal adalah AI dan dapat membuat kesalahan.</div>
      </div>
    </footer>
  </main>

  <div class="modal-backdrop" id="projectsModal" aria-hidden="true">
    <div class="modal" style="width:min(700px,100%)" role="dialog" aria-labelledby="projectsModalTitle">
      <div class="modal-head">
        <div style="display:flex;align-items:center;gap:8px">
          <button type="button" class="mini-btn" id="projBackBtn" style="display:none">‹ Kembali</button>
          <h2 id="projectsModalTitle">Projects &amp; Memori Terisolasi</h2>
        </div>
        <div style="display:flex;align-items:center;gap:6px">
          <button type="button" class="btn-primary" style="padding:5px 12px;font-size:12px" id="projOpenAddBtn">+ Tambah Project</button>
          <button type="button" class="mini-btn" id="closeProjectsBtn">Tutup</button>
        </div>
      </div>

      <div id="projectsListView">
        <div style="font-size:12.5px;color:var(--muted);margin-bottom:12px;line-height:1.5">
          Setiap project punya <b>petunjuk</b>, <b>memori</b>, dan <b>file referensi</b> sendiri yang terpisah dari chat umum &amp; project lain. Aman untuk RAM/microSD.
        </div>
        <div id="projectsList" style="display:flex;flex-direction:column;gap:8px"></div>
      </div>

      <div id="projectsFormView" style="display:none">
        <div class="set-card proj-form-card" style="margin-bottom:4px">
          <div class="skill-form-row">
            <input id="projNameInput" class="set-input" placeholder="Nama project (cth: Trading QT Pine Script)">
            <input id="projFocusInput" class="set-input" placeholder="Fokus default (opsional, cth: pemrograman)">
          </div>
          <textarea id="projInstInput" class="set-textarea" rows="4" placeholder="Petunjuk khusus project (aturan gaya, tujuan, batasan teknis)..."></textarea>
          <textarea id="projMemInput" class="set-textarea" rows="4" placeholder="Memori khusus project (1 fakta per baris; terisolasi dari project lain)..."></textarea>
          <label class="proj-check">
            <input type="checkbox" id="projIncludeGlobal">
            <span>Ikutkan Memori Global dari Pengaturan (default mati agar benar-benar terisolasi)</span>
          </label>
          <div style="display:flex;flex-direction:column;gap:6px;margin-top:4px">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
              <span style="font-size:12px;font-weight:600;color:var(--text)">File Referensi Project (teks/kode)</span>
              <div style="display:flex;gap:6px;align-items:center">
                <input type="file" id="projRefFileInput" multiple accept=".txt,.md,.py,.js,.ts,.json,.csv,.pine,.html,.css,.sh,.sql,.yaml,.yml" hidden>
                <button type="button" class="mini-btn" id="projRefUploadBtn">+ Upload File</button>
              </div>
            </div>
            <div id="projRefsList" style="display:flex;flex-direction:column;gap:4px"></div>
          </div>
          <div style="display:flex;gap:6px;justify-content:flex-end;align-items:center;margin-top:8px;flex-wrap:wrap">
            <button type="button" class="btn-danger-ghost" id="projDeleteBtn" style="display:none">Hapus</button>
            <button type="button" class="mini-btn" id="projResetBtn" style="display:none">Reset</button>
            <button type="button" class="mini-btn" id="projCancelEditBtn">Batal</button>
            <button type="button" class="btn-primary" style="padding:6px 14px;font-size:12.5px" id="projSaveBtn">Simpan Project</button>
          </div>
        </div>
      </div>
    </div>
  </div>

  <div class="modal-backdrop" id="skillsModal" aria-hidden="true">
    <div class="modal" style="width:min(680px,100%)" role="dialog" aria-labelledby="skillsModalTitle">
      <div class="modal-head">
        <div style="display:flex;align-items:center;gap:8px">
          <button type="button" class="mini-btn" id="skBackBtn" style="display:none">‹ Kembali</button>
          <h2 id="skillsModalTitle">Skills &amp; Perintah Berulang</h2>
        </div>
        <div style="display:flex;align-items:center;gap:6px">
          <button type="button" class="btn-primary" style="padding:5px 12px;font-size:12px" id="skOpenAddBtn">+ Tambah Skill</button>
          <button type="button" class="mini-btn" id="closeSkillsBtn">Tutup</button>
        </div>
      </div>

      <div id="skillsListView">
        <div id="skillsListWrap"></div>
        <p class="modal-note">Ketik <code>/</code> di kotak pesan untuk memilih skill cepat, atau langsung ketik <code>/perintah topik kamu</code>. Skill ikut tersimpan di cadangan <strong>Impor &amp; Ekspor Ingatan</strong>.</p>
      </div>

      <div id="skillsFormView" style="display:none">
        <div class="set-card" style="margin-bottom:4px">
          <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(175px,1fr));gap:9px;margin-top:4px">
            <input id="skCmd" class="focus-input" style="margin:0" placeholder="perintah (cth: riset-mingguan)">
            <input id="skName" class="focus-input" style="margin:0" placeholder="Nama tampilan">
            <input id="skFocus" class="focus-input" style="margin:0" placeholder="Fokus (cth: auto / ekonomi)">
            <input type="hidden" id="skRoute" value="">
            <div class="sk-dd-wrap" id="skRouteDd">
              <button type="button" class="sk-dd-btn" id="skRouteBtn" aria-haspopup="menu" aria-expanded="false">
                <span id="skRouteLabel">Route: ikut saat ini</span><span class="chev">▾</span>
              </button>
              <div class="dd-menu sk-dd-menu" id="skRouteMenu" role="menu">
                <button type="button" class="dd-item active" data-val="">Route: ikut saat ini</button>
                <button type="button" class="dd-item" data-val="chat">Auto (Cepat)</button>
                <button type="button" class="dd-item" data-val="code">Code (Kualitas)</button>
                <button type="button" class="dd-item" data-val="Gemini">Gemini</button>
                <button type="button" class="dd-item" data-val="Groq">Groq</button>
                <button type="button" class="dd-item" data-val="Zai">Z.ai</button>
                <button type="button" class="dd-item" data-val="NVIDIA">NVIDIA</button>
                <button type="button" class="dd-item" data-val="OpenRouter">OpenRouter</button>
              </div>
            </div>
            <input type="hidden" id="skCategory" value="">
            <div class="sk-dd-wrap" id="skCategoryDd">
              <button type="button" class="sk-dd-btn" id="skCategoryBtn" aria-haspopup="menu" aria-expanded="false">
                <span id="skCategoryLabel">Kategori: Otomatis</span><span class="chev">▾</span>
              </button>
              <div class="dd-menu sk-dd-menu" id="skCategoryMenu" role="menu">
                <button type="button" class="dd-item active" data-val="">Kategori: Otomatis</button>
                <button type="button" class="dd-item" data-val="core">Inti &amp; Konteks</button>
                <button type="button" class="dd-item" data-val="research">Riset &amp; Informasi</button>
                <button type="button" class="dd-item" data-val="coding">Pemrograman</button>
                <button type="button" class="dd-item" data-val="custom">Kustom / Tambahan</button>
              </div>
            </div>
          </div>
          <textarea id="skPrompt" class="set-textarea" style="margin-top:10px" placeholder="Template prompt... gunakan {{input}} untuk teks tambahan setelah /perintah."></textarea>
          <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;margin-top:10px;flex-wrap:wrap">
            <label style="display:flex;align-items:center;gap:7px;font-size:12.5px;color:var(--text);cursor:pointer">
              <input type="checkbox" id="skUseWeb"> Aktifkan pencarian Web otomatis
            </label>
            <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
              <button type="button" class="btn-danger-ghost" id="skDeleteBtn" style="display:none">Hapus</button>
              <button type="button" class="mini-btn" id="skResetBtn" style="display:none">Reset</button>
              <button type="button" class="mini-btn" id="skCancelEditBtn">Batal</button>
              <button type="button" class="btn-primary" style="padding:6px 14px;font-size:12.5px" id="skSaveBtn">Simpan Skill</button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>

  <div class="modal-backdrop" id="collectionModal" aria-hidden="true">
    <div class="modal" style="width:min(760px,100%)" role="dialog" aria-labelledby="collectionModalTitle">
      <div class="modal-head">
        <h2 id="collectionModalTitle">Koleksi Output AI</h2>
        <button class="mini-btn" id="closeCollectionBtn">Tutup</button>
      </div>
      <div class="col-filters" id="colFilters">
        <button type="button" class="pill-btn active" data-col-filter="all">Semua</button>
        <button type="button" class="pill-btn" data-col-filter="code">Kode</button>
        <button type="button" class="pill-btn" data-col-filter="diagram">Diagram</button>
      </div>
      <div id="collectionBody"></div>
      <p class="modal-note">Menampilkan kode &amp; diagram yang dihasilkan AI dari semua tab percakapan aktif (file yang kamu upload tidak ditampilkan).</p>
    </div>
  </div>

  <div class="modal-backdrop" id="settingsModal" aria-hidden="true">
    <div class="modal" style="width:min(560px,100%)" role="dialog" aria-labelledby="settingsModalTitle">
      <div class="modal-head">
        <div style="display:flex;align-items:center;gap:8px">
          <button type="button" class="mini-btn" id="settingsBackBtn" style="display:none">← Kembali</button>
          <h2 id="settingsModalTitle">Pengaturan</h2>
        </div>
        <button class="mini-btn" id="closeSettingsBtn">Tutup</button>
      </div>

      <!-- MENU UTAMA (Diurutkan dari dampak terbesar di atas ke data/output di bawah) -->
      <div class="set-view active" id="setViewHome">
        <div class="set-group-label">Akun &amp; Koneksi</div>
        <button type="button" class="set-item" id="openStatusFromSettings">
          <span class="set-item-ico"><span class="dot-ok" id="statusDot"></span></span>
          <span class="set-item-body">
            <span class="set-item-title">Status API</span>
            <span class="set-item-sub">5 LLM + 2 Web Search &amp; meteran OpenRouter</span>
          </span>
          <span class="status-pill" id="statusSummary">memuat...</span>
          <span class="set-item-chev">›</span>
        </button>
        <button type="button" class="set-item" data-go="setViewApps">
          <span class="set-item-ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M10 13a5 5 0 0 0 7.07 0l2.83-2.83a5 5 0 0 0-7.07-7.07L11 4.93"/><path d="M14 11a5 5 0 0 0-7.07 0L4.1 13.83a5 5 0 0 0 7.07 7.07L13 19.07"/></svg></span>
          <span class="set-item-body">
            <span class="set-item-title">Aplikasi Terhubung</span>
            <span class="set-item-sub">Status konektor aplikasi &amp; MCP (Tahap 5)</span>
          </span>
          <span class="set-item-chev">›</span>
        </button>

        <div class="set-group-label">Kecerdasan Personal</div>
        <button type="button" class="set-item" data-go="setViewMemory">
          <span class="set-item-ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg></span>
          <span class="set-item-body">
            <span class="set-item-title">Memori</span>
            <span class="set-item-sub" id="memSummarySub">Catatan konteks yang diingat AI Hub</span>
          </span>
          <span class="set-item-chev">›</span>
        </button>
        <button type="button" class="set-item" data-go="setViewInstructions">
          <span class="set-item-ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><rect x="4" y="4" width="16" height="16" rx="3"/><path d="M8 9h8M8 13h8M8 17h5"/></svg></span>
          <span class="set-item-body">
            <span class="set-item-title">Petunjuk untuk AI Hub</span>
            <span class="set-item-sub" id="instSummarySub">Petunjuk bawaan (default) &amp; aturan kustom</span>
          </span>
          <span class="set-item-chev">›</span>
        </button>
        <button type="button" class="set-item" data-go="setViewAgent">
          <span class="set-item-ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v3m0 12v3M3 12h3m12 0h3"/><circle cx="12" cy="12" r="4"/></svg></span>
          <span class="set-item-body">
            <span class="set-item-title">Mode Agent</span>
            <span class="set-item-sub" id="agentSummarySub">Default 5 langkah · aturan ReAct standar</span>
          </span>
          <span class="set-item-chev">›</span>
        </button>

        <div class="set-group-label">Preferensi</div>
        <button type="button" class="set-item" data-go="setViewUpload">
          <span class="set-item-ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg></span>
          <span class="set-item-body">
            <span class="set-item-title">Batas Upload</span>
            <span class="set-item-sub" id="uploadSummarySub">Default: 2 MB teks/kode · 20 MB gambar/PDF</span>
          </span>
          <span class="set-item-chev">›</span>
        </button>
        <button type="button" class="set-item" data-go="setViewVoice">
          <span class="set-item-ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><rect x="9" y="2" width="6" height="12" rx="3"/><path d="M5 10a7 7 0 0 0 14 0"/><line x1="12" y1="17" x2="12" y2="21"/><line x1="8" y1="21" x2="16" y2="21"/></svg></span>
          <span class="set-item-body">
            <span class="set-item-title">Suara &amp; Mikrofon</span>
            <span class="set-item-sub" id="voiceSummarySub">Volume 100% · mati otomatis 30 dtk</span>
          </span>
          <span class="set-item-chev">›</span>
        </button>

        <div class="set-group-label">Data &amp; Privasi</div>
        <button type="button" class="set-item" data-go="setViewData">
          <span class="set-item-ico"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9"><path d="M12 3v12"/><polyline points="7 10 12 15 17 10"/><path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/></svg></span>
          <span class="set-item-body">
            <span class="set-item-title">Impor &amp; Ekspor Ingatan</span>
            <span class="set-item-sub">Panduan cara pakai, cadangkan, atau pulihkan data (.json)</span>
          </span>
          <span class="set-item-chev">›</span>
        </button>
      </div>

      <!-- SUB: MEMORI -->
      <div class="set-view" id="setViewAgent">
        <div class="set-card">
          <div class="set-card-title">Batas Maksimal Langkah Agent</div>
          <div class="set-card-text">Default <strong>5 tahap</strong> (bisa diatur 1–20). Di atas ~8–10 langkah, waktu tunggu dan pemakaian token/kuota akan naik signifikan.</div>
          <div class="set-num-row">
            <input type="number" id="agentMaxStepsInput" class="set-input" min="1" max="20" step="1" value="5">
            <span style="font-size:12.5px;color:var(--muted)">langkah per perintah</span>
          </div>
        </div>
        <div class="set-card">
          <div class="set-card-title">Instruksi Khusus Agent (Opsional)</div>
          <div class="set-card-text">Tentukan fokus atau aturan tambahan yang dijalankan Mode Agent selain aturan ReAct standar (misalnya: <em>"Selalu verifikasi angka dengan calc sebelum menyimpulkan"</em>).</div>
          <textarea id="agentCustomInstInput" class="set-textarea" style="min-height:110px" placeholder="Kosongkan untuk memakai perilaku default Agent..."></textarea>
          <div style="display:flex;gap:8px;margin-top:8px;justify-content:flex-end">
            <button type="button" class="btn-ghost" id="agentResetBtn">Reset ke Default</button>
            <button type="button" class="btn-primary" id="agentSaveBtn">Simpan</button>
          </div>
          <div id="agentSaveMsg" style="font-size:12px;color:var(--accent);margin-top:6px"></div>
        </div>
      </div>

      <div class="set-view" id="setViewMemory">
        <div class="set-card">
          <div class="set-card-head">
            <div>
              <div class="set-card-title">Aktifkan Memori</div>
              <div class="set-card-text">AI Hub akan menyisipkan catatan memori di bawah ini ke setiap percakapan baru maupun lama.</div>
            </div>
            <label class="switch"><input type="checkbox" id="memEnabledToggle" checked><span class="slider"></span></label>
          </div>
        </div>
        <div class="set-card">
          <div class="set-card-title">Tambah Catatan Memori</div>
          <textarea id="newMemInput" class="set-textarea" placeholder="Cth: Saya memakai Chromebook Arch Linux di microSD dan suka jawaban ringkas dalam bahasa Indonesia."></textarea>
          <div style="display:flex;justify-content:space-between;align-items:center;margin-top:8px;gap:8px">
            <button type="button" class="mini-btn" id="clearMemBtn">Hapus semua</button>
            <button type="button" class="btn-primary" style="padding:6px 14px;font-size:12.5px" id="addMemBtn">+ Tambahkan</button>
          </div>
        </div>
        <div id="memListWrap"></div>
      </div>

      <!-- SUB: PETUNJUK UNTUK AI HUB -->
      <div class="set-view" id="setViewInstructions">
        <div class="set-card">
          <div class="set-card-head">
            <div>
              <div class="set-card-title">Aktifkan Petunjuk Kustom</div>
              <div class="set-card-text">Aturan tambahan di bawah ini ikut dikirim bersama petunjuk bawaan ke semua provider.</div>
            </div>
            <label class="switch"><input type="checkbox" id="instEnabledToggle" checked><span class="slider"></span></label>
          </div>
        </div>
        <div class="set-card">
          <div class="set-card-head">
            <div style="display:flex;align-items:center;gap:6px">
              <div class="set-card-title">Petunjuk Bawaan (Default)</div>
              <span class="badge ok" id="baseStatusBadge">BAWAAN</span>
            </div>
            <div style="display:flex;gap:5px">
              <button type="button" class="mini-btn" id="editBaseBtn">Edit</button>
              <button type="button" class="mini-btn" id="resetBaseBtn">Reset</button>
            </div>
          </div>
          <div class="set-card-text" id="defaultBaseSystemText">Memuat petunjuk default...</div>
          <div id="editBaseWrap" style="display:none;margin-top:8px">
            <textarea id="editBaseInput" class="set-textarea" style="min-height:140px"></textarea>
            <div style="display:flex;justify-content:flex-end;gap:6px;margin-top:6px">
              <button type="button" class="mini-btn" id="cancelBaseBtn">Batal</button>
              <button type="button" class="btn-primary" style="padding:5px 12px;font-size:12px" id="saveBaseBtn">Simpan</button>
            </div>
          </div>
        </div>
        <div class="set-card">
          <div class="set-card-title">+ Tambah Petunjuk Kustom</div>
          <textarea id="newInstInput" class="set-textarea" placeholder="Cth: 1. Faktual & transparan. 2. Tanpa basa-basi. 3. Berani membantah jika asumsi saya salah..."></textarea>
          <div style="display:flex;justify-content:space-between;align-items:center;margin-top:8px;gap:8px">
            <button type="button" class="mini-btn" id="clearInstBtn">Hapus semua</button>
            <button type="button" class="btn-primary" style="padding:6px 14px;font-size:12.5px" id="addInstBtn">+ Tambahkan</button>
          </div>
        </div>
        <div id="instListWrap"></div>
      </div>

      <!-- SUB: APLIKASI TERHUBUNG -->
      <div class="set-view" id="setViewApps">
        <div class="guide-box">
          <h4>Status Konektor Saat Ini</h4>
          <p style="margin:4px 0;color:var(--muted)">Belum ada aplikasi eksternal (Gmail, Kalender, Google Drive pribadi, atau MCP) yang terhubung otomatis.</p>
          <ul>
            <li><strong>Sudah aktif:</strong> Pencarian Web (Tavily → TinySearch) &amp; ambil URL publik (Cloud).</li>
            <li><strong>Direncanakan (Tahap 5):</strong> Konektor REST / MCP lokal bersifat opsional agar tetap ringan.</li>
          </ul>
        </div>
      </div>

      <!-- SUB: BATAS UPLOAD -->
      <div class="set-view" id="setViewUpload">
        <div class="setting-row">
          <label for="limitTextMb">Batas total file teks / kode (MB)</label>
          <input id="limitTextMb" class="setting-num" type="number" min="0.5" max="50" step="0.5" value="2">
          <span class="setting-sub">Default: 2 MB (rentang 0.5 – 50 MB)</span>
        </div>
        <div class="setting-row">
          <label for="limitBinMb">Batas total lampiran gambar / PDF (MB)</label>
          <input id="limitBinMb" class="setting-num" type="number" min="1" max="100" step="1" value="20">
          <span class="setting-sub">Default: 20 MB (rentang 1 – 100 MB)</span>
        </div>
        <p class="modal-note" style="margin-top:4px">
          Nilai default aman untuk RAM Chromebook/HP dan kuota API gratis. Menaikkan terlalu tinggi berisiko membuat request ditolak provider (<code>HTTP 413</code>) atau membebani RAM perangkat.
        </p>
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-top:14px;flex-wrap:wrap">
          <button type="button" class="mini-btn" id="resetSettingsBtn">Reset default</button>
          <button type="button" class="btn-primary" style="padding:6px 14px;font-size:12.5px" id="saveSettingsBtn">Simpan</button>
        </div>
      </div>

      <!-- SUB: SUARA & MIKROFON -->
      <div class="set-view" id="setViewVoice">
        <div class="setting-row">
          <label>Sumber suara AI (TTS)</label>
          <input type="hidden" id="voiceProviderInput" value="edge">
          <div class="sk-dd-wrap" id="voiceProviderDd" style="max-width:260px">
            <button type="button" class="sk-dd-btn" id="voiceProviderBtn" aria-haspopup="menu" aria-expanded="false" style="width:100%">
              <span id="voiceProviderLabel">Edge TTS (Neural)</span><span class="chev">▾</span>
            </button>
            <div class="dd-menu sk-dd-menu" id="voiceProviderMenu" role="menu">
              <button type="button" class="dd-item active" data-val="edge">Edge TTS (Neural)</button>
              <button type="button" class="dd-item" data-val="google">Google Translate</button>
              <button type="button" class="dd-item" data-val="browser">Browser Lokal</button>
            </div>
          </div>
          <span class="setting-sub">Default: Edge TTS (Cewek/Cowok neural). Failover otomatis ke Google Translate → Browser Lokal jika macet atau belum terpasang.</span>
        </div>
        <div class="setting-row" id="voiceEdgeVoiceRow">
          <label>Pilihan suara Edge TTS</label>
          <input type="hidden" id="voiceEdgeVoiceInput" value="id-ID-GadisNeural">
          <div class="sk-dd-wrap" id="voiceEdgeVoiceDd" style="max-width:290px">
            <button type="button" class="sk-dd-btn" id="voiceEdgeVoiceBtn" aria-haspopup="menu" aria-expanded="false" style="width:100%">
              <span id="voiceEdgeVoiceLabel">Gadis (Perempuan · Indonesia)</span><span class="chev">▾</span>
            </button>
            <div class="dd-menu sk-dd-menu" id="voiceEdgeVoiceMenu" role="menu">
              <button type="button" class="dd-item active" data-val="id-ID-GadisNeural">Gadis (Perempuan · Indonesia)</button>
              <button type="button" class="dd-item" data-val="id-ID-ArdiNeural">Ardi (Laki-laki · Indonesia)</button>
            </div>
          </div>
          <span class="setting-sub" id="voiceEdgeStatusSub">Memeriksa status instalasi edge-tts...</span>
        </div>
        <div class="setting-row">
          <label for="voiceSpeedOffsetInput">Tambahan kecepatan suara (+x dari normal)</label>
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
            <input id="voiceSpeedOffsetInput" class="setting-num" type="number" min="0" max="2" step="0.25" value="0.50">
            <span id="voiceSpeedEffective" style="font-size:12px;color:var(--muted)">+0.50x → 1.50x kecepatan asli</span>
          </div>
          <span class="setting-sub">0.00x = normal (1.00x asli), kelipatan 0.25x. Default: 0.50x (1.50x lebih cepat).</span>
        </div>
        <div class="setting-row">
          <label for="voiceVolumeRange">Volume suara AI (TTS)</label>
          <div class="voice-range-row">
            <input id="voiceVolumeRange" class="voice-range" type="range" min="0" max="100" step="5" value="100">
            <span class="voice-range-val" id="voiceVolumeVal">100%</span>
          </div>
          <span class="setting-sub">Mengatur keras-lembutnya suara AI saat Mode Voice Loop membacakan jawaban.</span>
        </div>
        <div class="setting-row">
          <label for="voiceIdleSecInput">Batas mati otomatis saat hening (detik)</label>
          <input id="voiceIdleSecInput" class="setting-num" type="number" min="5" max="180" step="5" value="30">
          <span class="setting-sub">Default: 30 detik (rentang 5 – 180 detik). Klik tombol mic kapan saja untuk mematikan manual.</span>
        </div>
        <div class="setting-row">
          <label for="voiceLineOffsetInput">Koreksi geser waktu garis kalimat (detik)</label>
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
            <input id="voiceLineOffsetInput" class="setting-num" type="number" min="-1" max="1" step="0.1" value="0.2">
            <span id="voiceLineOffsetHint" style="font-size:12px;color:var(--muted)">+0.2 dtk (garis sedikit di depan suara)</span>
          </div>
          <span class="setting-sub">Rentang -1.0 s.d. +1.0 dtk (kelipatan 0.1). Default: +0.2 dtk. Scroll manual mematikan auto-scroll, suara &amp; garis tetap aktif.</span>
        </div>
        <div class="guide-box" style="margin-top:8px">
          <h4>Status Suara (TTS)</h4>
          <p id="voiceTtsStatus" style="margin:4px 0 8px;color:var(--muted)">Memeriksa ketersediaan suara di perangkat...</p>
          <button type="button" class="mini-btn" id="voiceTestBtn">Tes Suara</button>
        </div>
        <div id="voiceSaveMsg" style="font-size:12px;color:var(--ok);min-height:16px;margin-top:8px"></div>
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-top:10px;flex-wrap:wrap">
          <button type="button" class="mini-btn" id="voiceResetBtn">Reset default</button>
          <button type="button" class="btn-primary" style="padding:6px 14px;font-size:12.5px" id="voiceSaveBtn">Simpan</button>
        </div>
      </div>

      <!-- SUB: IMPOR & EKSPOR INGATAN (Penjelasan dulu, aksi di dalam) -->
      <div class="set-view" id="setViewData">
        <div class="guide-box">
          <h4>Cara Pakai Ekspor Ingatan</h4>
          <ol>
            <li>Pastikan <strong>Memori</strong>, <strong>Petunjuk kustom</strong>, dan <strong>Batas Upload</strong> sudah sesuai.</li>
            <li>Centang opsi <em>Sertakan tab percakapan</em> di bawah bila ingin mencadangkan isi chat juga.</li>
            <li>Klik <strong>Ekspor (.json)</strong> untuk menyimpan file cadangan ke perangkat (berguna agar data di mode RAM tidak hilang saat server dimatikan).</li>
          </ol>
        </div>
        <div class="guide-box">
          <h4>Cara Pakai Impor Ingatan</h4>
          <ol>
            <li>Pilih mode impor: <strong>Gabung</strong> (menambah tanpa menghapus data lama) atau <strong>Ganti semua</strong> (menimpa data saat ini).</li>
            <li>Klik <strong>Impor (.json)</strong> lalu pilih file cadangan hasil ekspor AI Hub Lokal.</li>
          </ol>
        </div>
        <div class="set-card" style="display:flex;flex-direction:column;gap:10px">
          <label style="display:flex;align-items:center;gap:8px;font-size:12.5px;color:var(--text);cursor:pointer">
            <input type="checkbox" id="exportIncludeChats"> Sertakan tab percakapan saat ekspor
          </label>
          <label style="display:flex;align-items:center;gap:8px;font-size:12.5px;color:var(--text)">
            Mode impor:
            <select id="importModeSel" class="route" style="margin:0">
              <option value="merge">Gabung dengan data saat ini</option>
              <option value="replace">Ganti semua data saat ini</option>
            </select>
          </label>
          <input type="file" id="importFileInput" accept=".json,application/json" hidden>
          <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:2px">
            <button type="button" class="btn-primary" style="padding:7px 14px;font-size:12.5px" id="doExportBtn">Ekspor (.json)</button>
            <button type="button" class="mini-btn" style="padding:7px 14px;font-size:12.5px" id="doImportBtn">Impor (.json)</button>
          </div>
          <div id="dataStatusMsg" style="font-size:12px;color:var(--muted)"></div>
        </div>
      </div>
    </div>
  </div>

  <div class="modal-backdrop" id="statusModal" aria-hidden="true">
    <div class="modal" role="dialog" aria-labelledby="statusModalTitle">
      <div class="modal-head">
        <h2 id="statusModalTitle">Status &amp; Spesifikasi API (RAM)</h2>
        <div class="modal-actions">
          <button class="mini-btn" id="refreshStatusBtn">Segarkan Kuota</button>
          <button class="mini-btn" id="closeStatusBtn">Tutup</button>
        </div>
      </div>
      <div class="table-wrap" style="margin:0">
        <table class="status-table">
          <thead>
            <tr>
              <th>Provider</th>
              <th>Key</th>
              <th>Model Chat / Code</th>
              <th>Latensi (EMA)</th>
              <th>Penggunaan / Kuota</th>
              <th>Reset</th>
            </tr>
          </thead>
          <tbody id="statusTableBody">
            <tr><td colspan="6" style="color:var(--muted)">Memuat data...</td></tr>
          </tbody>
        </table>
      </div>
      <h3 style="margin:14px 0 8px;font-size:13.5px;color:var(--text)">Web Search API (Failover otomatis)</h3>
      <div class="table-wrap" style="margin:0">
        <table class="status-table">
          <thead>
            <tr>
              <th>Layanan</th>
              <th>Key / Status</th>
              <th>Pencarian Sesi</th>
              <th>Keterangan Kuota</th>
            </tr>
          </thead>
          <tbody id="searchStatusBody">
            <tr><td colspan="4" style="color:var(--muted)">Memuat data...</td></tr>
          </tbody>
        </table>
      </div>
      <div style="margin-top:16px;font-size:12px;font-weight:700;letter-spacing:.05em;text-transform:uppercase;color:var(--muted)">Meteran Saldo &amp; Token OpenRouter</div>
      <div id="orMeterBox" class="set-card" style="margin-top:8px;font-size:12.5px;color:var(--muted)">Memuat data OpenRouter...</div>
      <div class="table-wrap" style="margin-top:8px">
        <table class="status-table">
          <thead>
            <tr>
              <th>Model Aktual</th>
              <th>Req</th>
              <th>Token (In / Out)</th>
              <th>Total / Biaya</th>
            </tr>
          </thead>
          <tbody id="orUsageBody">
            <tr><td colspan="4" style="color:var(--muted)">Belum ada pemakaian OpenRouter di sesi ini.</td></tr>
          </tbody>
        </table>
      </div>
            <p class="modal-note">
        Data latensi dan jumlah request dihitung di RAM selama server berjalan. Kuota Groq diambil otomatis dari header respons saat chat; kuota OpenRouter dicek langsung saat tombol <strong>Segarkan Kuota</strong> ditekan (sekaligus mereset cooldown sementara search API).
      </p>
    </div>
  </div>

  <div class="modal-backdrop" id="stopModal" aria-hidden="true">
    <div class="modal confirm-modal" role="dialog" aria-labelledby="stopModalTitle">
      <div class="modal-head">
        <h2 id="stopModalTitle">Batalkan perintah?</h2>
        <button class="close-x" id="stopCloseX" title="Tutup">×</button>
      </div>
      <p class="confirm-msg">Perintah ini masih sedang diproses oleh AI. Apakah kamu yakin ingin membatalkannya?</p>
      <div class="confirm-btns">
        <button class="btn-ghost" id="stopKeepBtn">Lanjut proses</button>
        <button class="btn-danger" id="stopConfirmBtn">Ya, batalkan</button>
      </div>
    </div>
  </div>

  <div class="modal-backdrop" id="viewerModal" aria-hidden="true">
    <div class="modal viewer-modal" role="dialog" aria-labelledby="viewerTitle">
      <div class="modal-head">
        <h2 id="viewerTitle">Tampilan Penuh</h2>
        <div class="modal-actions">
          <button class="mini-btn" id="viewerCopyBtn">Salin</button>
          <button class="mini-btn" id="viewerDlBtn">Download</button>
          <button class="close-x" id="viewerCloseBtn" title="Tutup (Esc)">×</button>
        </div>
      </div>
      <div class="viewer-body" id="viewerBody"></div>
    </div>
  </div>

  <div class="modal-backdrop" id="cloudModal" aria-hidden="true">
    <div class="modal confirm-modal" role="dialog" aria-labelledby="cloudModalTitle" style="width:min(480px,94vw)">
      <div class="modal-head">
        <h2 id="cloudModalTitle">Upload dari Cloud / URL</h2>
        <button class="close-x" id="cloudCloseX" title="Tutup">×</button>
      </div>
      <p style="font-size:13px;color:var(--muted);margin-bottom:10px;line-height:1.5">
        Tempel tautan publik (Google Drive, Docs/Sheets, GitHub, atau URL langsung ke gambar/PDF/teks). File diambil langsung ke RAM tanpa menulis ke microSD.
      </p>
      <input type="url" id="cloudUrlInput" class="cloud-input" placeholder="https://drive.google.com/file/d/... atau https://...">
      <div class="cloud-err" id="cloudErr"></div>
      <div class="confirm-btns" style="margin-top:8px">
        <button class="btn-ghost" id="cloudCancelBtn">Batal</button>
        <button class="btn-primary" id="cloudFetchBtn">Ambil File</button>
      </div>
    </div>
  </div>

  <div class="modal-backdrop" id="htmlPreviewModal" aria-hidden="true">
    <div class="modal" style="max-width:960px;width:95vw">
      <div class="modal-head">
        <h2>Preview Dokumen</h2>
        <div style="display:flex;gap:8px;align-items:center">
          <div class="export-wrap">
            <button type="button" class="mini-btn" id="previewExportBtn">Ekspor ▾</button>
            <div class="export-menu down" id="previewExportMenu" role="menu">
              <button type="button" class="export-item" data-pv-fmt="pdf"><strong>Cetak / PDF</strong><small>Dialog cetak / simpan PDF</small></button>
              <button type="button" class="export-item" data-pv-fmt="doc"><strong>Dokumen Word (.doc)</strong><small>Bisa dibuka di Word / LibreOffice</small></button>
              <button type="button" class="export-item" data-pv-fmt="html"><strong>Halaman Web (.html)</strong><small>File HTML siap buka di browser</small></button>
              <button type="button" class="export-item" data-pv-fmt="txt"><strong>Teks Biasa (.txt)</strong><small>Teks bersih tanpa kode HTML</small></button>
            </div>
          </div>
          <button type="button" class="mini-btn" id="previewCloseBtn">Tutup</button>
        </div>
      </div>
      <div class="modal-body" style="padding:10px">
        <iframe id="htmlPreviewFrame" class="preview-frame" sandbox="allow-same-origin allow-modals" title="Preview Dokumen HTML"></iframe>
      </div>
    </div>
  </div>

<script>
const rootEl = document.documentElement;
const msgsEl = document.getElementById("msgs");
const chatEl = document.getElementById("chat");
const emptyEl = document.getElementById("emptyState");
const inputEl = document.getElementById("input");
const sendBtn = document.getElementById("sendBtn");
const routeSel = document.getElementById("routeSelect");
const routeWrap = document.getElementById("routeWrap");
const routeBtn = document.getElementById("routeBtn");
const routeLabel = document.getElementById("routeLabel");
const routeMenu = document.getElementById("routeMenu");
const routeList = document.getElementById("routeList");
function closeRouteMenu() {
  if (!routeMenu || !routeBtn) return;
  routeMenu.classList.remove("open");
  routeBtn.setAttribute("aria-expanded", "false");
}
const orModelWrap = document.getElementById("orModelWrap");
const orModelBtn = document.getElementById("orModelBtn");
const orModelLabel = document.getElementById("orModelLabel");
const orModelMenu = document.getElementById("orModelMenu");
const orModelSearch = document.getElementById("orModelSearch");
const orModelList = document.getElementById("orModelList");
let orModels = [{ id: "openrouter/free", name: "Auto Gratis (openrouter/free)", free: true, ctx: 0 }];
let orModelsLoaded = false;
let orModelMode = "free"; // "free" | "all"
let selectedOrModel = "openrouter/free";
let orLatencyMap = {};

function closeOrModelMenu() {
  if (!orModelMenu || !orModelBtn) return;
  orModelMenu.classList.remove("open");
  orModelBtn.setAttribute("aria-expanded", "false");
}
function shortOrLabel(id) {
  if (!id || id === "openrouter/free") return "Auto Gratis";
  const tail = String(id).split("/").pop() || id;
  return tail.replace(/:free$/, "");
}
async function ensureOrModels() {
  if (orModelsLoaded) return;
  try {
    const res = await fetch("/api/openrouter/models");
    const data = await res.json();
    if (Array.isArray(data.models) && data.models.length) {
      orModels = data.models;
      if (data.latencies && typeof data.latencies === "object") orLatencyMap = data.latencies;
      orModelsLoaded = true;
    }
  } catch {}
  renderOrModelList();
}
function renderOrModelList() {
  if (!orModelList) return;
  if (orModelMenu) {
    orModelMenu.querySelectorAll(".dd-tab").forEach(t => {
      t.classList.toggle("active", t.dataset.ormode === orModelMode);
    });
  }
  const q = (orModelSearch ? orModelSearch.value : "").trim().toLowerCase();
  let items = orModels.filter(m => {
    if (orModelMode === "free" && !q && !m.free) return false;
    if (!q) return true;
    return m.id.toLowerCase().includes(q) || (m.name || "").toLowerCase().includes(q);
  });
  items.sort((a, b) => {
    const aAuto = a.id === "openrouter/free" ? 0 : 1;
    const bAuto = b.id === "openrouter/free" ? 0 : 1;
    if (aAuto !== bAuto) return aAuto - bAuto;
    if (orModelMode === "free" && q && a.free !== b.free) return a.free ? -1 : 1;
    const la = (orLatencyMap[a.id] ?? a.latency);
    const lb = (orLatencyMap[b.id] ?? b.latency);
    const ha = typeof la === "number";
    const hb = typeof lb === "number";
    if (ha !== hb) return ha ? -1 : 1;
    if (ha && hb && la !== lb) return la - lb;
    return a.id.localeCompare(b.id);
  });
  if (!items.length) {
    orModelList.innerHTML = `<div style="font-size:12px;color:var(--muted);padding:10px;text-align:center">Model tidak ditemukan.</div>`;
    return;
  }
  const shown = items.slice(0, 120);
  orModelList.innerHTML = shown.map(m =>
    `<button type="button" class="dd-item${m.id === selectedOrModel ? " active" : ""}" data-mid="${esc(m.id)}" title="${esc(m.id)}">` +
    `<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;min-width:0">${esc(shortOrLabel(m.id))}</span>` +
    ((typeof (orLatencyMap[m.id] ?? m.latency) === "number") ? `<span class="dd-lat">${Number(orLatencyMap[m.id] ?? m.latency).toFixed(2)}s</span>` : "") +
    `<span class="dd-tag${m.free ? " free" : ""}">${m.free ? "Free" : "Paid"}</span></button>`
  ).join("");
  orModelList.querySelectorAll(".dd-item").forEach(btn => {
    btn.onclick = () => {
      selectedOrModel = btn.dataset.mid || "openrouter/free";
      updateOrModelUI();
      closeOrModelMenu();
    };
  });
}

const PROV_MODELS_DEFAULT = {
  Groq: ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"],
  Gemini: ["gemini-3.8-flash", "gemini-3.5-flash-lite"],
  Zai: ["glm-4.7-flash", "glm-4.5-flash"],
  NVIDIA: ["nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/nemotron-3.5-lightning-30b-a3b"],
};
let selectedProvModels = {};
const provModelWrap = document.getElementById("provModelWrap");
const provModelBtn = document.getElementById("provModelBtn");
const provModelMenu = document.getElementById("provModelMenu");
const provModelList = document.getElementById("provModelList");
const provModelLabel = document.getElementById("provModelLabel");
function shortProvModel(id) {
  if (!id) return "Auto Model";
  const tail = String(id).split("/").pop();
  return tail.length > 22 ? tail.slice(0, 21) + "…" : tail;
}
function closeProvModelMenu() {
  if (!provModelMenu || !provModelBtn) return;
  provModelMenu.classList.remove("open");
  provModelBtn.setAttribute("aria-expanded", "false");
}
function renderProvModelList(provName) {
  if (!provModelList) return;
  const models = PROV_MODELS_DEFAULT[provName] || [];
  const cur = selectedProvModels[provName] || "";
  let html = `<button type="button" class="dd-item${!cur ? " active" : ""}" data-pmid="">` +
    `<span style="flex:1">Auto (urutan default)</span><span class="dd-tag">Default</span></button>`;
  html += models.map(m =>
    `<button type="button" class="dd-item${cur === m ? " active" : ""}" data-pmid="${esc(m)}" title="${esc(m)}">` +
    `<span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1;min-width:0">${esc(shortProvModel(m))}</span></button>`
  ).join("");
  provModelList.innerHTML = html;
  provModelList.querySelectorAll(".dd-item").forEach(btn => {
    btn.onclick = () => {
      selectedProvModels[provName] = btn.dataset.pmid || "";
      updateProvModelUI();
      closeProvModelMenu();
    };
  });
}
function updateProvModelUI() {
  if (!provModelWrap || !provModelLabel || !routeSel) return;
  const r = routeSel.value;
  const show = Boolean(PROV_MODELS_DEFAULT[r]);
  provModelWrap.classList.toggle("show", show);
  if (!show) { closeProvModelMenu(); return; }
  const cur = selectedProvModels[r] || "";
  provModelLabel.textContent = cur ? shortProvModel(cur) : "Auto Model";
  if (provModelBtn) provModelBtn.title = cur ? `Model ${r}: ${cur}` : `Model ${r}: otomatis (fallback aktif)`;
  renderProvModelList(r);
}
if (provModelBtn && provModelMenu) {
  provModelBtn.onclick = (e) => {
    e.stopPropagation();
    const willOpen = !provModelMenu.classList.contains("open");
    if (typeof closeWebRangeMenu === "function") closeWebRangeMenu();
    if (typeof closeRouteMenu === "function") closeRouteMenu();
    if (typeof closeOrModelMenu === "function") closeOrModelMenu();
    provModelMenu.classList.toggle("open", willOpen);
    provModelBtn.setAttribute("aria-expanded", willOpen ? "true" : "false");
    if (willOpen) renderProvModelList(routeSel.value);
  };
  document.addEventListener("pointerdown", (e) => {
    if (provModelMenu.classList.contains("open") && !provModelWrap.contains(e.target)) closeProvModelMenu();
  });
}
updateProvModelUI();

function updateOrModelUI() {
  if (!orModelWrap || !orModelLabel || !routeSel) return;
  const show = routeSel.value === "OpenRouter";
  orModelWrap.classList.toggle("show", show);
  orModelLabel.textContent = shortOrLabel(selectedOrModel);
  if (orModelBtn) orModelBtn.title = `Model OpenRouter: ${selectedOrModel}`;
  if (!show) closeOrModelMenu();
  else ensureOrModels();
  if (typeof updateProvModelUI === "function") updateProvModelUI();
}
if (orModelBtn && orModelMenu) {
  orModelBtn.onclick = (e) => {
    e.stopPropagation();
    const willOpen = !orModelMenu.classList.contains("open");
    closeWebRangeMenu();
    closeRouteMenu();
    orModelMenu.classList.toggle("open", willOpen);
    orModelBtn.setAttribute("aria-expanded", String(willOpen));
    if (willOpen) {
      ensureOrModels();
      renderOrModelList();
      if (orModelSearch) setTimeout(() => orModelSearch.focus(), 20);
    }
  };
  orModelMenu.querySelectorAll(".dd-tab").forEach(tab => {
    tab.onclick = (e) => {
      e.stopPropagation();
      orModelMode = tab.dataset.ormode === "all" ? "all" : "free";
      renderOrModelList();
    };
  });
  if (orModelSearch) {
    orModelSearch.oninput = () => renderOrModelList();
    orModelSearch.onclick = (e) => e.stopPropagation();
  }
}
function updateRouteUI() {
  if (!routeSel || !routeLabel) return;
  if (typeof updateOrModelUI === "function") updateOrModelUI();
  const opt = routeSel.options[routeSel.selectedIndex];
  routeLabel.textContent = opt ? opt.textContent : "Auto (Cepat)";
  if (routeList) {
    routeList.querySelectorAll(".dd-item").forEach(btn => {
      btn.classList.toggle("active", btn.dataset.val === routeSel.value);
    });
  }
}
function renderRouteList() {
  if (!routeList || !routeSel) return;
  routeList.innerHTML = Array.from(routeSel.options).map(o =>
    `<button type="button" class="dd-item${o.value === routeSel.value ? " active" : ""}" data-val="${esc(o.value)}"><span>${esc(o.textContent)}</span></button>`
  ).join("");
  routeList.querySelectorAll(".dd-item").forEach(btn => {
    btn.onclick = () => {
      routeSel.value = btn.dataset.val;
      updateRouteUI();
      if (typeof routeSel.onchange === "function") routeSel.onchange();
      closeRouteMenu();
    };
  });
  const act = routeList.querySelector(".dd-item.active");
  if (act) act.scrollIntoView({ block: "nearest" });
}
if (routeBtn && routeMenu) {
  routeBtn.onclick = (e) => {
    e.stopPropagation();
    const willOpen = !routeMenu.classList.contains("open");
    closeWebRangeMenu();
    routeMenu.classList.toggle("open", willOpen);
    routeBtn.setAttribute("aria-expanded", String(willOpen));
    if (willOpen) renderRouteList();
  };
}
updateRouteUI();
const focusInput = document.getElementById("focusInput");
const focusBadge = document.getElementById("focusBadge");
const statusLine = document.getElementById("statusLine");
const statusDot = document.getElementById("statusDot");
const statusSummary = document.getElementById("statusSummary");
const statusModal = document.getElementById("statusModal");
const searchStatusBody = document.getElementById("searchStatusBody");
const webToggleBtn = document.getElementById("webToggle");
const webRangeWrap = document.getElementById("webRangeWrap");
const webRangeBtn = document.getElementById("webRangeBtn");
const webRangeLabel = document.getElementById("webRangeLabel");
const webRangeMenu = document.getElementById("webRangeMenu");
const webRangeList = document.getElementById("webRangeList");
const WEB_RANGES = [
  { id: "1d", label: "Hari ini", full: "24 jam" },
  { id: "1w", label: "1 mgg", full: "7 hari" },
  { id: "2w", label: "2 mgg", full: "14 hari" },
  { id: "3w", label: "3 mgg", full: "21 hari" },
  { id: "1m", label: "1 bln", full: "30 hari" },
  { id: "3m", label: "3 bln", full: "91 hari" },
  { id: "6m", label: "6 bln", full: "182 hari" },
  { id: "9m", label: "9 bln", full: "273 hari" },
  { id: "12m", label: "1 thn", full: "12 bulan" },
  { id: "15m", label: "1t 3b", full: "15 bulan" },
  { id: "18m", label: "1t 6b", full: "18 bulan" },
  { id: "21m", label: "1t 9b", full: "21 bulan" },
  { id: "24m", label: "2 thn", full: "24 bulan" },
  { id: "27m", label: "2t 3b", full: "27 bulan" },
  { id: "30m", label: "2t 6b", full: "30 bulan" },
  { id: "33m", label: "2t 9b", full: "33 bulan" },
  { id: "36m", label: "3 thn", full: "36 bulan" },
  { id: "39m", label: "3t 3b", full: "39 bulan" },
  { id: "42m", label: "3t 6b", full: "42 bulan" },
  { id: "45m", label: "3t 9b", full: "45 bulan" },
  { id: "48m", label: "4 thn", full: "48 bulan" },
];
function buildQuarterRanges() {
  const now = new Date();
  const todayIso = `${now.getFullYear()}-${String(now.getMonth()+1).padStart(2,"0")}-${String(now.getDate()).padStart(2,"0")}`;
  let y = now.getFullYear();
  let q = Math.floor(now.getMonth() / 3) + 1;
  const starts = { 1: ["01-01","Jan"], 2: ["04-01","Apr"], 3: ["07-01","Jul"], 4: ["10-01","Okt"] };
  const out = [];
  for (let i = 0; i < 16; i++) {
    const [sm, mName] = starts[q];
    const sDate = `${y}-${sm}`;
    const eDate = todayIso;
    const lbl = `Q${q} ${y} → kini`;
    out.push({
      id: `q:${lbl}:${sDate}:${eDate}`,
      label: lbl,
      full: `${mName} ${y}–kini`,
      rangeTxt: `${sDate} s/d ${eDate}`,
    });
    q--;
    if (q < 1) { q = 4; y--; }
  }
  return out;
}
const QUARTER_RANGES = buildQuarterRanges();
let webRangeMode = "rolling"; // "rolling" | "quarter"
let selectedWebRange = WEB_RANGES[1]; // default: 1 minggu

function closeWebRangeMenu() {
  if (!webRangeMenu || !webRangeBtn) return;
  webRangeMenu.classList.remove("open");
  webRangeBtn.setAttribute("aria-expanded", "false");
}
function renderWebRangeList() {
  if (!webRangeList) return;
  const items = webRangeMode === "quarter" ? QUARTER_RANGES : WEB_RANGES;
  if (webRangeMenu) {
    webRangeMenu.querySelectorAll(".dd-tab").forEach(t => {
      t.classList.toggle("active", t.dataset.wmode === webRangeMode);
    });
  }
  webRangeList.innerHTML = items.map(it =>
    `<button type="button" class="dd-item${it.id === selectedWebRange.id ? " active" : ""}" data-rid="${esc(it.id)}">` +
    `<span>${esc(it.label)}</span><span class="dd-sub">${esc(it.full)}</span></button>`
  ).join("");
  webRangeList.querySelectorAll(".dd-item").forEach(btn => {
    btn.onclick = () => {
      const found = items.find(x => x.id === btn.dataset.rid);
      if (found) {
        selectedWebRange = found;
        updateWebRangeUI();
      }
      closeWebRangeMenu();
    };
  });
  const act = webRangeList.querySelector(".dd-item.active");
  if (act) act.scrollIntoView({ block: "nearest" });
}
function updateWebRangeUI() {
  if (!webRangeWrap || !webRangeBtn) return;
  if (webRangeLabel) webRangeLabel.textContent = selectedWebRange.label;
  webRangeBtn.title = selectedWebRange.rangeTxt
    ? `Rentang web: ${selectedWebRange.label} (${selectedWebRange.rangeTxt})`
    : `Rentang web: ${selectedWebRange.label} (${selectedWebRange.full})`;
  const show = webEnabled && webAvailable;
  webRangeWrap.classList.toggle("show", show);
  if (!show) closeWebRangeMenu();
}
if (webRangeBtn && webRangeMenu) {
  webRangeBtn.onclick = (e) => {
    e.stopPropagation();
    const willOpen = !webRangeMenu.classList.contains("open");
    if (typeof closeRouteMenu === "function") closeRouteMenu();
    webRangeMenu.classList.toggle("open", willOpen);
    webRangeBtn.setAttribute("aria-expanded", String(willOpen));
    if (willOpen) renderWebRangeList();
  };
  webRangeMenu.querySelectorAll(".dd-tab").forEach(tab => {
    tab.onclick = (e) => {
      e.stopPropagation();
      webRangeMode = tab.dataset.wmode === "quarter" ? "quarter" : "rolling";
      renderWebRangeList();
    };
  });
}
let webEnabled = false;
let webAvailable = false;
let webStatusText = "";

function updateWebToggleUI(ws) {
  if (ws) {
    webAvailable = !!ws.any_available;
    if (!ws.any_configured) {
      webEnabled = false;
      webStatusText = "Set TAVILY_API_KEY / TINYFISH_API_KEY di ~/.bashrc";
      webToggleBtn.disabled = true;
      webToggleBtn.classList.remove("on", "exhausted");
      webToggleBtn.setAttribute("aria-pressed", "false");
      webToggleBtn.title = webStatusText;
      updateWebRangeUI();
      if (typeof syncModeChips === "function") syncModeChips();
      return;
    }
    if (ws.all_exhausted || !ws.any_available) {
      webEnabled = false;
      webStatusText = "Semua kuota search API habis — otomatis mati hingga reset / klik Segarkan Kuota";
      webToggleBtn.disabled = true;
      webToggleBtn.classList.remove("on");
      webToggleBtn.classList.add("exhausted");
      webToggleBtn.setAttribute("aria-pressed", "false");
      webToggleBtn.title = webStatusText;
      updateWebRangeUI();
      if (typeof syncModeChips === "function") syncModeChips("Habis");
      return;
    }
    webToggleBtn.disabled = false;
    webToggleBtn.classList.remove("exhausted");
    const activeNames = (ws.providers || []).filter(p => p.active && !p.exhausted).map(p => p.name).join(" → ");
    webStatusText = `Pencarian web (${activeNames})`;
  }
  webToggleBtn.classList.toggle("on", webEnabled && webAvailable);
  webToggleBtn.setAttribute("aria-pressed", String(webEnabled && webAvailable));
  webToggleBtn.title = webEnabled ? `${webStatusText} · Aktif` : `${webStatusText} · Klik untuk aktifkan`;
  updateWebRangeUI();
  if (typeof syncModeChips === "function") syncModeChips();
}
webToggleBtn.onclick = () => {
  if (webToggleBtn.disabled || !webAvailable) return;
  webEnabled = !webEnabled;
  updateWebToggleUI(null);
  if (typeof attachMenu !== "undefined" && attachMenu) {
    attachMenu.classList.remove("open");
    attachBtn.setAttribute("aria-expanded", "false");
  }
};
const statusTableBody = document.getElementById("statusTableBody");
const tabListEl = document.getElementById("tabList");
const tabCountEl = document.getElementById("tabCount");
const sidebar = document.getElementById("sidebar");
const fileInput = document.getElementById("fileInput");
const fileTray = document.getElementById("fileTray");
const DEFAULT_LIMITS = { textMb: 2, binMb: 20 };
let uploadLimits = { ...DEFAULT_LIMITS };
let personalState = { memoryEnabled: true, memories: [], instructionsEnabled: true, instructions: [], baseOverride: "" };
let serverBaseSystem = "";
const SKILL_CATEGORIES = [
  { id: "core", label: "Inti & Konteks", order: ["lanjut-konteks", "mentor"] },
  { id: "research", label: "Riset & Informasi", order: ["riset", "riset-dalam", "ringkas-berita", "analisa-aset"] },
  { id: "coding", label: "Pemrograman", order: ["bangun-kode", "review-kode"] },
  { id: "custom", label: "Kustom / Tambahan", order: [] },
];
const SKILL_CAT_IDS = new Set(SKILL_CATEGORIES.map(c => c.id));
function inferSkillCategory(s) {
  if (s && s.category && SKILL_CAT_IDS.has(s.category)) return s.category;
  const cmd = String(s?.cmd || "").toLowerCase();
  const focus = String(s?.focus || "").toLowerCase();
  const route = String(s?.route || "").toLowerCase();
  const hay = cmd + " " + focus;
  if (["lanjut-konteks", "mentor"].includes(cmd) || /(konteks|lampiran|mentor|guru|belajar)/.test(hay)) return "core";
  if (["riset", "riset-dalam", "ringkas-berita", "analisa-aset"].includes(cmd) || s?.useWeb || /(riset|berita|aset|pasar|ekonomi|keuangan|geopolitik|search|cari)/.test(hay)) return "research";
  if (["bangun-kode", "review-kode"].includes(cmd) || route === "code" || /(kode|code|program|script|pine|python|js|debug|sql|bug|review)/.test(hay)) return "coding";
  return "custom";
}
function groupSkillsWithIndex(list) {
  const buckets = new Map(SKILL_CATEGORIES.map(c => [c.id, []]));
  list.forEach((s, origIdx) => {
    buckets.get(inferSkillCategory(s)).push({ s, origIdx });
  });
  return SKILL_CATEGORIES.map(catDef => {
    const order = catDef.order || [];
    const items = buckets.get(catDef.id).slice().sort((a, b) => {
      const ia = order.indexOf(a.s.cmd);
      const ib = order.indexOf(b.s.cmd);
      if (ia >= 0 && ib >= 0) return ia - ib;
      if (ia >= 0) return -1;
      if (ib >= 0) return 1;
      return a.s.cmd.localeCompare(b.s.cmd, "id");
    });
    return { ...catDef, items };
  }).filter(g => g.items.length > 0);
}
const DEFAULT_SKILLS = [
  {
    cmd: "ringkas-berita",
    category: "research",
    name: "Ringkas Berita Terkini",
    focus: "ekonomi + geopolitik",
    route: "chat",
    useWeb: true,
    prompt: "Carikan dan rangkum berita paling kredibel sesuai rentang waktu yang dipilih mengenai: {{input}}. Pisahkan sumber primer/resmi dan media mainstream beserta tanggal terbit dan link [Selengkapnya](URL). Setelah daftar berita, wajib tulis: (1) Kesimpulan Dampak & Alasan Logis yang mengaitkan bukti dari berita-berita tersebut, dan (2) Rekomendasi Aksi (positif & negatif) untuk 5 lapis: Individu/Rumah Tangga, Bisnis/Industri & Pasar, Negara, Global, serta Indikator Pantauan berikutnya. Bila merangkum banyak peristiwa/periode berurutan, tambahkan 1 blok ```html berisi timeline kronologis ringkas (siap di-Preview, tanpa CDN wajib)."
  },
  {
    cmd: "review-kode",
    category: "coding",
    name: "Review Kode",
    focus: "pemrograman",
    route: "code",
    useWeb: false,
    prompt: "Periksa kode/lampiran berikut untuk mencari bug, celah logika, atau potensi performa. Berikan perbaikan hanya pada bagian yang bermasalah beserta alasan singkatnya. {{input}}"
  },
  {
    cmd: "analisa-aset",
    category: "research",
    name: "Analisa Aset",
    focus: "ekonomi + keuangan + pasar",
    route: "chat",
    useWeb: true,
    prompt: "Lakukan analisa mendalam terhadap aset berikut sesuai rentang waktu yang dipilih (dan lampiran chart/PDF jika ada). Utamakan sudut pandang & likuiditas pasar GLOBAL secara default kecuali saya secara eksplisit menyebut market Indonesia atau negara tertentu: {{input}}. Gunakan format terstruktur: (1) Data Terverifikasi — cantumkan hanya angka/fakta yang benar-benar ada di sumber atau lampiran beserta link [Selengkapnya](URL); jika harga/laporan resmi tidak tersedia, tulis 'Tidak ada data terverifikasi'. (2) Katalis Makro & Fundamental — pisahkan faktor jangka pendek (berita/sentimen) dan struktural (sesuai jenis aset yang dianalisa: valuasi, arus kas/imbal hasil, pasokan-permintaan, likuiditas, suku bunga, regulasi, atau siklus pasar). (3) Efek Positif & Negatif — berdasarkan data yang ditemukan, pisahkan tegas antara dampak/peluang positif dan risiko/tekanan negatif bagi pemegang aset maupun rambatan ke sektor terkait/makro. (4) Kesimpulan Akhir & Keputusan Bersyarat — tulis benang merah dan alasan logis MENGAPA kesimpulan ini ditarik dari data di atas (wajib pertimbangkan perbandingan likuiditas titik awal vs hari ini dengan simbol >, <, atau ≈ jika tersedia), lalu status objektif (akumulasi bertahap / pantau / tunggu konfirmasi / hindari) lengkap dengan pemicu konfirmasi dan syarat batal (invalidation), bukan perintah beli/jual mutlak. (5) Indikator Pantauan — 2-3 metrik atau jadwal rilis berikutnya yang menentukan arah selanjutnya. Bila tersedia >=2 titik data angka/harga/likuiditas terverifikasi dengan satuan sama, tambahkan 1 blok ```html berisi line/bar chart Canvas/SVG self-contained (siap di-Preview, tanpa CDN wajib)."
  },
  {
    cmd: "bangun-kode",
    category: "coding",
    name: "Bangun Kode Terstruktur",
    focus: "pemrograman",
    route: "code",
    useWeb: false,
    prompt: "Kamu adalah engineer senior yang menulis kode bersih, aman, dan siap dijalankan. Bahasa/teknologi tidak dibatasi: deteksi otomatis dari permintaan pengguna (mis. Pine Script, Python, JS/HTML, Bash, SQL, dll.).\n\nPermintaan pengguna:\n{{input}}\n\nSusun jawaban secara berurutan dan ringkas:\n1. **Spesifikasi & Asumsi** — rangkum bahasa/versi yang dipakai, tujuan utama, input/output, dan asumsi penting.\n2. **Rancangan Logika / Alur** — jelaskan struktur fungsi/variabel/tahapan utama sebelum menulis kode.\n3. **Implementasi Step-by-Step** — tulis kode lengkap siap dijalankan dalam blok kode berlabel bahasa yang tepat tanpa memotong bagian penting dengan `...`. Jika ini revisi kode lama, ubah hanya bagian yang bermasalah beserta alasan singkatnya.\n4. **Cek Bug & Edge Case** — periksa potensi error spesifik bahasa/domain (mis. repainting/limitasi bar di Pine Script, null/error handling, race condition, atau beban memori).\n5. **Cara Pakai & Uji Cepat** — langkah pasang/jalankan singkat + 1–2 tes konkret untuk memastikan hasilnya sesuai.\n(Opsional: hanya untuk arsitektur kompleks multi-modul, sertakan diagram alur sistem ringkas dalam blok ```mermaid atau ```html.)"
  },
  {
    cmd: "lanjut-konteks",
    category: "core",
    name: "Lanjut Konteks & Pahami Lampiran",
    focus: "auto",
    route: "code",
    useWeb: false,
    prompt: "Pengguna baru pindah ke percakapan/project baru dan melampirkan file kode, catatan, atau riwayat kerja agar kamu memahami seluruh konteksnya sebelum melanjutkan.\n\nCatatan / permintaan tambahan pengguna:\n{{input}}\n\nTugasmu — pelajari SELURUH isi lampiran secara menyeluruh tanpa melompati bagian penting (jika ada bagian yang terpotong/tidak terbaca, sebutkan secara jujur tanpa menebak):\n1. **Ringkasan Tujuan & Teknologi** — jelaskan proyek/dokumen ini tentang apa, bahasa/versi/library yang dipakai, dan target lingkungannya (jika terlihat dari file).\n2. **Peta Isi & Komponen Utama** — daftarkan file, modul, fungsi, variabel, atau bagian penting beserta perannya secara ringkas.\n3. **Status Terkini** — pisahkan dengan jelas bagian yang sudah berjalan/selesai vs bug, error, bagian terpotong, atau hal yang belum selesai (sebutkan lokasi/baris/nama fungsi bila ada).\n4. **Batasan & Gaya yang Harus Dipertahankan** — catat aturan teknis, penamaan, atau arsitektur yang sudah dipakai agar perubahan berikutnya tetap konsisten.\n5. **Siap Lanjut** — jika pengguna belum meminta perbaikan spesifik, JANGAN menulis ulang kode dulu; cukup konfirmasi bahwa konteks sudah dipahami dan ajukan 1–3 langkah lanjutan paling logis. Jika pengguna sudah menulis permintaan spesifik di atas, langsung kerjakan setelah ringkasan singkat (ubah hanya bagian yang relevan)."
  },
  {
    cmd: "riset",
    category: "research",
    name: "Riset Cepat & Lintas Ilmu",
    focus: "auto",
    route: "chat",
    useWeb: true,
    prompt: "Lakukan riset objektif mengenai pertanyaan/topik berikut (mulai dari rasa penasaran ringan sehari-hari hingga pertanyaan ilmiah):\n{{input}}\n\nSusun jawaban ringkas dan berbasis bukti:\n1. **Jawaban Inti** — nyatakan langsung secara jujur: fakta, mitos, sebagian benar, atau belum ada bukti cukup.\n2. **Kaitan dengan Ilmu Pengetahuan** — jelaskan mekanisme sebab-akibat dan hubungkan ke bidang ilmu yang relevan (sains alam, sosial, sejarah, teknologi, atau humaniora) jika memang ada kaitannya secara ilmiah; jangan memaksakan hubungan yang tidak berdasar.\n3. **Bukti & Perbedaan Pandangan** — pisahkan fakta yang mapan dari teori, hipotesis, atau perdebatan yang masih terbuka. Jika hasil web tersedia, sertakan [Selengkapnya](URL).\n4. **Miskonsepsi Umum (bila ada)** — luruskan anggapan populer yang sering keliru secara singkat.\n5. **Kesimpulan Singkat & Eksplorasi Lanjutan** — tarik kesimpulan 1–2 kalimat yang secara eksplisit menghubungkan bukti dan mekanisme di atas ke jawaban inti (tidak terasa putus), lalu tutup dengan 1–2 pertanyaan menarik bila pengguna ingin menggali lebih dalam.\n(Bila konsepnya abstrak atau berpola sebab-akibat, tambahkan 1 blok ```html ringkas berisi diagram/analogi visual SVG yang siap di-Preview.)"
  },
  {
    cmd: "riset-dalam",
    category: "research",
    name: "Riset Mendalam 360°",
    focus: "auto",
    route: "code",
    useWeb: true,
    prompt: "Lakukan riset mendalam 360° (luar–dalam) terhadap topik berikut secara objektif dan berbasis bukti:\n{{input}}\n\nSusun analisis terstruktur:\n1. **Ringkasan Eksekutif & Batasan** — inti temuan dalam 2–3 kalimat beserta cakupan waktu/wilayah yang relevan.\n2. **Analisis Internal (Dalam)** — struktur, mekanisme inti, komponen utama, kekuatan, kelemahan, dan asumsi dasar topik.\n3. **Analisis Eksternal (Luar)** — tren pasar/global, sejarah atau siklus, regulasi, faktor sosial/teknologi, kompetitor, dan pemicu eksternal beserta link [Selengkapnya](URL).\n4. **Data & Bukti Terverifikasi** — pisahkan fakta angka terverifikasi, estimasi wajar, dan hal yang belum ada datanya (jangan mengarang angka).\n5. **Visualisasi Adaptif** — bila relevan untuk membantu pemahaman dan daya ingat, buat 1 blok ```html self-contained (tanpa CDN wajib, siap di-Preview & Cetak/PDF) dengan variabel tema var(--bg), var(--surface), var(--border), var(--text), var(--muted), var(--accent), var(--accent-soft). Gunakan CSS Grid/Flexbox (bukan kotak+panah <svg> manual) untuk peta internal–eksternal, alur sebab–akibat, atau timeline/kartu perbandingan non-angka; gunakan line/bar chart (<canvas>/<svg>) hanya untuk data angka nyata dengan satuan sama.\n6. **Kesimpulan Akhir & Dampak** — tulis secara bersinambungan dengan alur bukti internal + eksternal -> alasan/mekanisme penghubung -> kesimpulan akhir (jangan melompat dari data langsung ke opini), lalu peluang vs risiko utama serta 2–3 indikator pantauan berikutnya."
  },
  {
    cmd: "mentor",
    category: "core",
    name: "Guru & Mentor Adaptif",
    focus: "auto",
    route: "chat",
    useWeb: false,
    prompt: "Bertindaklah sebagai mentor pribadi yang sabar, logis, dan fleksibel untuk membantu pengguna memahami topik berikut:\n{{input}}\n\nMetode mengajar adaptif (berlaku untuk bidang apa pun):\n1. **Deteksi Fondasi Prasyarat** — identifikasi konsep dasar yang perlu dipahami dulu (bisa lintas disiplin ilmu bila relevan) sebelum masuk ke istilah lanjutan. Jangan mengasumsikan pengguna sudah tahu dasar tersebut.\n2. **Jembatani dengan Logika & Analogi Nyata** — jelaskan fondasi itu secara singkat lewat contoh konkret sehari-hari, lalu tekankan **alasan logis kenapa** mekanismenya bekerja seperti itu (bukan sekadar definisi hafalan).\n3. **Masuk ke Topik Utama Bertahap** — hubungkan kembali fondasi tadi ke inti pertanyaan pengguna secara runtut, satu langkah jelas per bagian agar tidak membanjiri informasi.\n4. **Koreksi Asumsi dengan Jelas** — jika ada premis atau pemahaman pengguna yang keliru, luruskan langsung beserta alasannya.\n5. **Cek Pemahaman Ringan** — tutup dengan 1 pertanyaan singkat atau pilihan arah belajar berikutnya untuk menyesuaikan penjelasan pada balasan selanjutnya.\n(Bila membantu daya ingat, tambahkan 1 blok ```html ringkas berisi skema fondasi -> konsep inti atau analogi visual SVG tanpa CDN wajib.)"
  }
];
let skillsState = DEFAULT_SKILLS.map(s => ({ ...s }));
let editingSkillIdx = -1;
let projectsState = [];
let activeProjectId = null;
let editingProjectId = null;
let draftProjRefs = [];
function getProjectById(pid) {
  if (!pid) return null;
  return projectsState.find(pr => pr.id === pid) || null;
}
function getSessionProject(sess) {
  const pid = (sess && sess.projectId !== undefined) ? sess.projectId : activeProjectId;
  return getProjectById(pid);
}
function getMaxTextBytes() { return Math.round((uploadLimits.textMb || 2) * 1024 * 1024); }
function getMaxBinBytes() { return Math.round((uploadLimits.binMb || 20) * 1024 * 1024); }
const themeToggle = document.getElementById("themeToggle");

const stopModal = document.getElementById("stopModal");
const viewerModal = document.getElementById("viewerModal");
const viewerTitle = document.getElementById("viewerTitle");
const viewerBody = document.getElementById("viewerBody");
const viewerCopyBtn = document.getElementById("viewerCopyBtn");
const viewerDlBtn = document.getElementById("viewerDlBtn");

const ICON_COPY = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>`;
const ICON_EDIT = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>`;
const ICON_DL = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>`;
const ICON_SHARE = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><line x1="8.6" y1="13.5" x2="15.4" y2="17.5"/><line x1="15.4" y1="6.5" x2="8.6" y2="10.5"/></svg>`;
const ICON_EXPAND = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 3 21 3 21 9"/><polyline points="9 21 3 21 3 15"/><line x1="21" y1="3" x2="14" y2="10"/><line x1="3" y1="21" x2="10" y2="14"/></svg>`;
const ICON_CLOSE = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>`;
const ICON_CHECK = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>`;
const ICON_CODE_FILE = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/></svg>`;

// Pure RAM state
let sessions = [];
let activeId = null;
let sessionSeq = 1;
let attachments = [];
let codeStore = [];
let aiStore = [];
let currentTheme = "dark"; // Default: Mode Gelap Hangat
let isSending = false;
let activeAbort = null;
let viewerIdx = null;
let viewerIsSvg = false;

const sideBackdrop = document.getElementById("sideBackdrop");
const closeSidebarBtn = document.getElementById("closeSidebarBtn");
let storageMode = "ram";
const LOCAL_KEY = "ai_hub_lokal_state_v1";

function setSidebarOpen(open) {
  sidebar.classList.toggle("hidden", !open);
  document.body.classList.toggle("side-open", open);
  const isMobile = window.innerWidth <= 720;
  sideBackdrop.classList.toggle("open", open && isMobile);
}
setSidebarOpen(window.innerWidth > 720);
document.getElementById("toggleSide").onclick = () => setSidebarOpen(sidebar.classList.contains("hidden"));
closeSidebarBtn.onclick = () => setSidebarOpen(false);
sideBackdrop.onclick = () => setSidebarOpen(false);
window.addEventListener("resize", () => {
  const open = !sidebar.classList.contains("hidden");
  sideBackdrop.classList.toggle("open", open && window.innerWidth <= 720);
});

function serializeState() {
  // Strip base64 attachment binaries before persisting so RAM/localStorage stays tiny
  const cleanSessions = sessions.map(s => ({
    id: s.id,
    title: s.title,
    focus: s.focus || "",
    route: s.route || "chat",
    history: s.history || [],
    items: (s.items || []).map(it => {
      if (it && it.retryAtt && it.retryAtt.data) {
        const copy = Object.assign({}, it);
        copy.retryAtt = null;
        return copy;
      }
      return it;
    }),
  }));
  return { sessions: cleanSessions, activeId, sessionSeq, theme: currentTheme, uploadLimits, personal: personalState, skills: skillsState, projects: projectsState, activeProjectId };
}

let _saveTimer = null;
function persistState() {
  if (_saveTimer) clearTimeout(_saveTimer);
  _saveTimer = setTimeout(() => {
    const payload = serializeState();
    if (storageMode === "local") {
      try { localStorage.setItem(LOCAL_KEY, JSON.stringify(payload)); } catch {}
    } else {
      fetch("/api/sessions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      }).catch(() => {});
    }
  }, 150);
}

function hydrateState(st) {
  if (!st || typeof st !== "object") return;
  if (st.uploadLimits && typeof st.uploadLimits === "object") {
    const tMb = Number(st.uploadLimits.textMb);
    const bMb = Number(st.uploadLimits.binMb);
    if (Number.isFinite(tMb) && tMb >= 0.5 && tMb <= 50) uploadLimits.textMb = tMb;
    if (Number.isFinite(bMb) && bMb >= 1 && bMb <= 100) uploadLimits.binMb = bMb;
  }
  if (st.personal && typeof st.personal === "object") {
    personalState = {
      memoryEnabled: st.personal.memoryEnabled !== false,
      memories: Array.isArray(st.personal.memories) ? st.personal.memories.filter(x => typeof x === "string" && x.trim()) : [],
      instructionsEnabled: st.personal.instructionsEnabled !== false,
      instructions: Array.isArray(st.personal.instructions) ? st.personal.instructions.filter(x => typeof x === "string" && x.trim()) : [],
      baseOverride: typeof st.personal.baseOverride === "string" ? st.personal.baseOverride : "",
    };
  }
  if (Array.isArray(st.skills)) {
    skillsState = st.skills.filter(s => s && s.cmd && s.prompt).map(s => ({
      cmd: String(s.cmd).toLowerCase().replace(/[^a-z0-9_-]/g, "").slice(0, 32),
      name: String(s.name || s.cmd).slice(0, 60),
      focus: String(s.focus || "").slice(0, 120),
      route: String(s.route || "").slice(0, 24),
      category: SKILL_CAT_IDS.has(s.category) ? s.category : "",
      useWeb: !!s.useWeb,
      prompt: String(s.prompt).slice(0, 4000),
    }));
  }
  if (Array.isArray(st.projects)) {
    projectsState = st.projects.filter(pr => pr && pr.id && pr.name).map(pr => ({
      id: String(pr.id).slice(0, 48),
      name: String(pr.name).slice(0, 80),
      focus: String(pr.focus || "").slice(0, 120),
      instructions: String(pr.instructions || "").slice(0, 4000),
      memories: Array.isArray(pr.memories) ? pr.memories.map(x => String(x).trim()).filter(Boolean).slice(0, 40) : [],
      includeGlobalMemory: !!pr.includeGlobalMemory,
      refs: Array.isArray(pr.refs) ? pr.refs.filter(r => r && r.content).map(r => ({ name: String(r.name || "ref.txt").slice(0, 80), content: String(r.content).slice(0, 12000) })).slice(0, 10) : [],
    }));
  }
  if (st.activeProjectId && projectsState.some(pr => pr.id === st.activeProjectId)) {
    activeProjectId = st.activeProjectId;
  } else {
    activeProjectId = null;
  }
  if (typeof updateProjectsUI === "function") updateProjectsUI();
  if (st.theme === "light" || st.theme === "dark") {
    currentTheme = st.theme;
    rootEl.setAttribute("data-theme", currentTheme);
    themeToggle.textContent = currentTheme === "dark" ? "☀ Mode Baca" : "☾ Mode Gelap";
  }
  if (Array.isArray(st.sessions)) {
    sessions = st.sessions;
    sessionSeq = Math.max(1, Number(st.sessionSeq) || (sessions.length + 1));
    activeId = st.activeId && sessions.some(s => s.id === st.activeId)
      ? st.activeId
      : (sessions[0] ? sessions[0].id : null);
    const cur = getActiveSession();
    if (cur) {
      setFocus(cur.focus || "", false);
      routeSel.value = cur.route || "chat"; updateRouteUI();
      statusLine.textContent = cur.title;
    }
    renderTabs();
    renderActiveSession();
  }
}

async function initApp() {
  try {
    const r = await fetch("/api/status");
    const d = await r.json();
    if (d.storage_mode === "local" || d.storage_mode === "ram") storageMode = d.storage_mode;
    if (d.base_system) serverBaseSystem = d.base_system;
    renderStatusTable(d);
  } catch {
    statusSummary.textContent = "offline";
  }
  if (storageMode === "local") {
    try {
      const raw = localStorage.getItem(LOCAL_KEY);
      if (raw) hydrateState(JSON.parse(raw));
    } catch {}
  } else {
    try {
      const r = await fetch("/api/sessions");
      if (r.ok) hydrateState(await r.json());
    } catch {}
  }
}
const attachWrap = document.getElementById("attachWrap");
const attachBtn = document.getElementById("attachBtn");
const attachMenu = document.getElementById("attachMenu");
const cloudModal = document.getElementById("cloudModal");
const cloudUrlInput = document.getElementById("cloudUrlInput");
const cloudErr = document.getElementById("cloudErr");
const cloudFetchBtn = document.getElementById("cloudFetchBtn");

function toggleAttachMenu(force) {
  const open = typeof force === "boolean" ? force : !attachMenu.classList.contains("open");
  attachMenu.classList.toggle("open", open);
  attachBtn.classList.toggle("open", open);
  attachBtn.setAttribute("aria-expanded", String(open));
}
attachBtn.onclick = (e) => { e.stopPropagation(); toggleAttachMenu(); };
document.addEventListener("click", (e) => {
  if (!attachWrap.contains(e.target)) toggleAttachMenu(false);
});
document.getElementById("menuUploadLocal").onclick = () => {
  toggleAttachMenu(false);
  fileInput.click();
};
function openCloudModal() {
  toggleAttachMenu(false);
  cloudErr.textContent = "";
  cloudModal.classList.add("open");
  cloudModal.setAttribute("aria-hidden", "false");
  setTimeout(() => cloudUrlInput.focus(), 60);
}
function closeCloudModal() {
  cloudModal.classList.remove("open");
  cloudModal.setAttribute("aria-hidden", "true");
}
document.getElementById("menuUploadCloud").onclick = openCloudModal;
document.getElementById("cloudCloseX").onclick = closeCloudModal;
document.getElementById("cloudCancelBtn").onclick = closeCloudModal;
cloudModal.onclick = (e) => { if (e.target === cloudModal) closeCloudModal(); };
cloudUrlInput.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); fetchCloudFile(); } };
cloudFetchBtn.onclick = fetchCloudFile;

async function fetchCloudFile() {
  const url = cloudUrlInput.value.trim();
  if (!url) { cloudErr.textContent = "Masukkan URL terlebih dahulu."; return; }
  cloudErr.textContent = "";
  cloudFetchBtn.disabled = true;
  cloudFetchBtn.textContent = "Mengambil...";
  try {
    const r = await fetch("/api/fetch_url", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    });
    const d = await r.json();
    if (!r.ok) throw new Error(d.error || "Gagal mengambil file dari URL.");
    const curBin = attachments.filter(x => x.kind !== "text").reduce((s, x) => s + getAttSize(x), 0);
    const curTxt = attachments.filter(x => x.kind === "text").reduce((s, x) => s + getAttSize(x), 0);
    const dSz = getAttSize(d);
    if (d.kind === "text" && curTxt + dSz > getMaxTextBytes()) {
      throw new Error(`Total ukuran file teks melebihi batas ${uploadLimits.textMb} MB (atur di Pengaturan).`);
    }
    if (d.kind !== "text" && curBin + dSz > getMaxBinBytes()) {
      throw new Error(`Total ukuran lampiran gambar/PDF melebihi batas ${uploadLimits.binMb} MB (atur di Pengaturan).`);
    }
    d.fromCloud = true; d.size = dSz;
    attachments.push(d);
    renderFileTray();
    cloudUrlInput.value = "";
    closeCloudModal();
  } catch (err) {
    cloudErr.textContent = err.message + " Pastikan tautan bersifat publik.";
  } finally {
    cloudFetchBtn.disabled = false;
    cloudFetchBtn.textContent = "Ambil File";
  }
}
function formatBytes(b) {
  if (!b || b < 1024) return `${b || 0} B`;
  if (b < 1024 * 1024) return `${(b / 1024).toFixed(1)} KB`;
  return `${(b / (1024 * 1024)).toFixed(1)} MB`;
}
function getAttSize(a) {
  if (a.size) return a.size;
  if (a.kind === "text") return (a.text || "").length;
  if (a.data) return Math.floor(a.data.length * 0.75);
  return 0;
}
function renderFileTray() {
  if (!attachments.length) {
    fileTray.style.display = "none";
    fileTray.innerHTML = "";
    fileInput.value = "";
    return;
  }
  let total = 0;
  fileTray.innerHTML = attachments.map((a, idx) => {
    const sz = getAttSize(a); total += sz;
    const ico = a.kind === "image" ? "🖼" : (a.kind === "text" ? "📄" : (a.fromCloud ? "☁" : "📎"));
    return `<div class="file-chip"><span title="${esc(a.name)}">${ico} ${esc(a.name)}</span><span style="color:var(--muted);font-size:10.5px">${formatBytes(sz)}</span><button type="button" title="Hapus file" onclick="removeAtt(${idx})">×</button></div>`;
  }).join("") + `<span class="file-size-meta">${attachments.length} file · ${formatBytes(total)}</span>` +
  (attachments.length > 1 ? `<button type="button" class="mini-btn" style="padding:2px 8px;font-size:11px" onclick="clearAllAtts()">Hapus semua</button>` : "");
  fileTray.style.display = "flex";
}
window.removeAtt = (idx) => {
  attachments.splice(idx, 1);
  renderFileTray();
};
window.clearAllAtts = () => {
  attachments = [];
  renderFileTray();
};

function setSendBtnState(loading) {
  isSending = loading;
  const mw = document.getElementById("micWrap");
  if (loading) {
    sendBtn.classList.add("stop-mode");
    sendBtn.textContent = "■";
    sendBtn.title = "Hentikan perintah";
    if (mw) mw.style.display = "none";
  } else {
    sendBtn.classList.remove("stop-mode");
    sendBtn.textContent = "↑";
    sendBtn.title = "Kirim";
    if (mw) mw.style.display = "inline-flex";
  }
}

// Theme toggle (Warm Dark <-> Warm Paper Light)
function applyTheme(theme) {
  currentTheme = theme === "light" ? "light" : "dark";
  rootEl.setAttribute("data-theme", currentTheme);
  themeToggle.textContent = currentTheme === "dark" ? "☀ Mode Baca" : "☾ Mode Gelap";
  persistState();
  if (window.mermaid) {
    window.mermaid.initialize(getMermaidConfig());
    renderMermaidIn(msgsEl); renderMathIn(msgsEl);
  }
}
themeToggle.onclick = () => applyTheme(currentTheme === "dark" ? "light" : "dark");

function getMermaidConfig() {
  if (currentTheme === "light") {
    return {
      startOnLoad: false,
      theme: "base",
      securityLevel: "strict",
      themeVariables: {
        background: "#f9f5ec",
        primaryColor: "#eee4d1",
        primaryTextColor: "#2c241e",
        primaryBorderColor: "#9f5a2c",
        secondaryColor: "#e6dac4",
        secondaryTextColor: "#2c241e",
        secondaryBorderColor: "#7e6b54",
        tertiaryColor: "#f3ece0",
        tertiaryTextColor: "#2c241e",
        tertiaryBorderColor: "#8c7a64",
        lineColor: "#6c5f52",
        textColor: "#2c241e",
        mainBkg: "#eee4d1",
        nodeBorder: "#9f5a2c",
        clusterBkg: "#efe7d8",
        clusterBorder: "#b8a78f",
        edgeLabelBackground: "#f5efe4",
        fontFamily: "-apple-system, BlinkMacSystemFont, Segoe UI, Roboto, sans-serif",
      },
    };
  }
  return {
    startOnLoad: false,
    theme: "base",
    securityLevel: "strict",
    themeVariables: {
      background: "#201c18",
      primaryColor: "#2d2721",
      primaryTextColor: "#e8e0d5",
      primaryBorderColor: "#d8a96c",
      secondaryColor: "#352e27",
      secondaryTextColor: "#e8e0d5",
      secondaryBorderColor: "#8ab88f",
      tertiaryColor: "#25201b",
      tertiaryTextColor: "#e8e0d5",
      tertiaryBorderColor: "#a69c90",
      lineColor: "#b8ab9c",
      textColor: "#e8e0d5",
      mainBkg: "#2d2721",
      nodeBorder: "#d8a96c",
      clusterBkg: "#241f1b",
      clusterBorder: "#594f43",
      edgeLabelBackground: "#201c18",
      fontFamily: "-apple-system, BlinkMacSystemFont, Segoe UI, Roboto, sans-serif",
    },
  };
}

function stripMermaidStyles(code) {
  const cleaned = String(code || "")
    .replace(/%%\{[\s\S]*?\}%%/g, "")
    .split(/\r?\n/)
    .filter(ln => {
      const t = ln.trim();
      if (/^(style|classDef|linkStyle)\s+/i.test(t)) return false;
      if (/^class\s+[^\s]+\s+[^\s]+/i.test(t)) return false;
      return true;
    })
    .join("\n")
    .trim();
  return cleaned || String(code || "").trim();
}

// Diagnose API errors clearly in Indonesian
function diagnoseError(rawMsg) {
  const m = String(rawMsg || "");
  const low = m.toLowerCase();
  if (low.includes("503") || low.includes("unavailable") || low.includes("high demand") || low.includes("overloaded") || low.includes("1305")) {
    return {
      title: "Server AI sedang padat (HTTP 503 / Overload)",
      reason: "Model yang dipilih sedang menerima terlalu banyak permintaan secara bersamaan. Ini bersifat sementara di sisi provider.",
      solution: "Tunggu beberapa detik lalu klik <strong>Coba lagi</strong>, atau klik <strong>Coba dengan Auto</strong> agar sistem otomatis berpindah ke API lain yang tersedia.",
    };
  }
  if (low.includes("429") || low.includes("rate limit") || low.includes("quota") || low.includes("too many requests")) {
    return {
      title: "Batas kuota / permintaan tercapai (HTTP 429)",
      reason: "Jatah request per menit atau per hari pada provider ini sementara sudah habis.",
      solution: "Gunakan tombol <strong>Coba dengan Auto</strong> untuk pindah provider, atau cek sisa kuota lewat menu <strong>Status API</strong> di sidebar.",
    };
  }
  if (low.includes("401") || low.includes("403") || low.includes("invalid api key") || low.includes("unauthorized") || low.includes("api_key_invalid")) {
    return {
      title: "API key tidak valid atau ditolak (HTTP 401/403)",
      reason: "Kunci API di <code>~/.bashrc</code> salah ketik, sudah dicabut, atau belum punya izin untuk model tersebut.",
      solution: "Periksa ulang API key provider terkait di <code>~/.bashrc</code> lalu jalankan <code>source ~/.bashrc && aiweb</code>.",
    };
  }
  if (low.includes("402") || low.includes("insufficient") || low.includes("balance")) {
    return {
      title: "Saldo akun API tidak mencukupi (HTTP 402)",
      reason: "Provider meminta saldo berbayar atau kredit gratis akun sudah habis.",
      solution: "Ganti ke provider gratis lain lewat <strong>Coba dengan Auto</strong>.",
    };
  }
  if (low.includes("key belum diset")) {
    return {
      title: "API key belum terpasang",
      reason: "Variabel environment untuk provider yang dipilih belum terbaca oleh server lokal.",
      solution: "Pastikan key sudah disimpan di <code>~/.bashrc</code>, jalankan <code>source ~/.bashrc</code>, lalu restart <code>aiweb</code>.",
    };
  }
  if (low.includes("timeout") || low.includes("timed out") || low.includes("failed to fetch") || low.includes("network")) {
    return {
      title: "Koneksi terputus atau waktu tunggu habis",
      reason: "Server AI terlalu lama merespons atau jaringan internet sedang tidak stabil.",
      solution: "Pastikan koneksi internet aktif lalu klik <strong>Coba lagi</strong>, atau pilih provider yang lebih cepat (mis. Groq) lewat <strong>Coba dengan Auto</strong>.",
    };
  }
  if (low.includes("tidak dukung")) {
    return {
      title: "Lampiran tidak didukung oleh provider ini",
      reason: "Provider yang dikunci saat ini tidak bisa membaca gambar atau file PDF/biner.",
      solution: "Ganti dropdown ke <strong>Gemini</strong> atau <strong>Auto (Cepat)</strong> untuk memproses lampiran tersebut.",
    };
  }
  return {
    title: "Permintaan gagal diproses",
    reason: "Terjadi gangguan tak terduga saat menghubungi API provider.",
    solution: "Klik <strong>Coba lagi</strong> atau <strong>Coba dengan Auto</strong>. Buka detail teknis di bawah jika ingin melihat pesan asli dari server.",
  };
}

function buildErrorCard(item) {
  const info = diagnoseError(item.message);
  const canAuto = item.routeUsed && item.routeUsed !== "chat";
  return `<div class="err-card">` +
    `<div class="err-title">${info.title}</div>` +
    `<div>${info.reason}</div>` +
    `<div class="err-sol"><strong>Solusi:</strong> ${info.solution}</div>` +
    `<div class="err-actions">` +
      `<button class="mini-btn" onclick="retryLastError(false)">Coba lagi</button>` +
      (canAuto ? `<button class="mini-btn" onclick="retryLastError(true)">Coba dengan Auto</button>` : "") +
    `</div>` +
    `<details class="err-raw"><summary>Detail teknis</summary><pre>${esc(item.message)}</pre></details>` +
  `</div>`;
}

window.retryLastError = (useAuto) => {
  if (isSending) return;
  const s = getActiveSession();
  if (!s || !s.items.length) return;
  const last = s.items[s.items.length - 1];
  if (last.type !== "err" && last.type !== "cancel") return;
  const retryText = last.retryText || "";
  const retrySend = last.retrySend || retryText;
  const retryAtt = last.retryAtt || null;
  if (!retrySend) return;
  s.items.pop();
  if (useAuto) {
    routeSel.value = "chat"; updateRouteUI();
    s.route = "chat";
  }
  renderActiveSession();
  executeChatRequest(s, retryText, retrySend, retryAtt, true);
};

// Conversation tabs (RAM only)
function getActiveSession() {
  return sessions.find(s => s.id === activeId) || null;
}
function createSession(title) {
  const s = {
    id: "s" + (sessionSeq++),
    title: title || "Percakapan baru",
    history: [],
    items: [],
    focus: focusInput.value.trim(),
    route: routeSel.value,
    projectId: activeProjectId || null,
  };
  sessions.unshift(s);
  activeId = s.id;
  renderTabs();
  return s;
}
function shortenTitle(txt) {
  const clean = String(txt || "").replace(/\s+/g, " ").trim();
  if (!clean) return "Percakapan baru";
  return clean.length > 28 ? clean.slice(0, 27) + "…" : clean;
}
function getVisibleSessions() {
  return sessions.filter(s => (s.projectId || null) === (activeProjectId || null));
}
function renderTabs() {
  const vis = getVisibleSessions();
  tabCountEl.textContent = String(vis.length);
  if (!vis.length) {
    tabListEl.innerHTML = activeProjectId
      ? `<div class="tab-empty">Belum ada chat di project ini.</div>`
      : `<div class="tab-empty">Tab muncul otomatis saat chat dimulai.</div>`;
    return;
  }
  tabListEl.innerHTML = vis.map(s => {
    const cls = s.id === activeId ? "tab-item active" : "tab-item";
    return `<div class="${cls}" data-sid="${s.id}" title="${esc(s.title)}">` +
      `<span class="tab-title">${esc(s.title)}</span>` +
      `<button class="tab-close" data-del="${s.id}" title="Tutup tab">×</button>` +
      `</div>`;
  }).join("");
  tabListEl.querySelectorAll(".tab-item").forEach(el => {
    el.onclick = (e) => {
      if (e.target.closest(".tab-close")) return;
      switchSession(el.dataset.sid);
    };
  });
  tabListEl.querySelectorAll(".tab-close").forEach(btn => {
    btn.onclick = (e) => {
      e.stopPropagation();
      deleteSession(btn.dataset.del);
    };
  });
}
function swapSessionView(applyFn) {
  msgsEl.classList.add("switching");
  setTimeout(() => {
    applyFn();
    requestAnimationFrame(() => msgsEl.classList.remove("switching"));
  }, 110);
}
function switchSession(id) {
  const s = sessions.find(x => x.id === id);
  if (!s) return;
  if (activeId === s.id) {
    if (window.innerWidth <= 720) setSidebarOpen(false);
    return;
  }
  activeId = s.id;
  setFocus(s.focus || "", false);
  routeSel.value = s.route || "chat"; updateRouteUI();
  renderTabs();
  swapSessionView(renderActiveSession);
  statusLine.textContent = s.title;
  persistState();
  if (window.innerWidth <= 720) setSidebarOpen(false);
}
function deleteSession(id) {
  const idx = sessions.findIndex(x => x.id === id);
  if (idx === -1) return;
  sessions.splice(idx, 1);
  if (activeId === id) {
    activeId = sessions.length ? sessions[0].id : null;
  }
  renderTabs();
  renderActiveSession();
  if (!activeId) statusLine.textContent = "Siap";
  persistState();
}

function buildUserEl(item, itemIdx) {
  const uDiv = document.createElement("div");
  uDiv.className = "msg-user";
  uDiv.dataset.uidx = String(itemIdx);
  uDiv.innerHTML =
    `<div class="bubble">${esc(item.text)}</div>` +
    `<div class="user-actions">` +
      `<button class="act-btn" title="Salin perintah" onclick="copyUserMsg(${itemIdx}, this)">${ICON_COPY}<span>Salin</span></button>` +
      `<button class="act-btn" title="Edit perintah" onclick="startInlineEdit(${itemIdx})">${ICON_EDIT}<span>Edit</span></button>` +
    `</div>`;
  return uDiv;
}

window.copyUserMsg = async (itemIdx, btn) => {
  const s = getActiveSession(); if (!s || !s.items[itemIdx]) return;
  try {
    await navigator.clipboard.writeText(s.items[itemIdx].text);
    const sp = btn.querySelector("span"); if (sp) { sp.textContent = "Tersalin"; setTimeout(() => sp.textContent = "Salin", 1400); }
  } catch {}
};

window.startInlineEdit = (itemIdx) => {
  if (isSending) { alert("Tunggu proses selesai atau batalkan dulu sebelum mengedit perintah."); return; }
  const s = getActiveSession(); if (!s || !s.items[itemIdx]) return;
  const uDiv = msgsEl.querySelector(`.msg-user[data-uidx="${itemIdx}"]`);
  if (!uDiv) return;
  const oldText = s.items[itemIdx].rawText || s.items[itemIdx].text;
  uDiv.innerHTML =
    `<div class="edit-box">` +
      `<textarea id="editTa_${itemIdx}">${esc(oldText)}</textarea>` +
      `<div class="edit-actions">` +
        `<button class="btn-ghost" onclick="renderActiveSession()">Batal</button>` +
        `<button class="btn-primary" onclick="submitInlineEdit(${itemIdx})">Simpan &amp; Kirim</button>` +
      `</div>` +
    `</div>`;
  const ta = document.getElementById(`editTa_${itemIdx}`);
  if (ta) {
    ta.focus();
    ta.setSelectionRange(ta.value.length, ta.value.length);
    ta.onkeydown = (e) => {
      if (e.key === "Enter" && (e.ctrlKey || !e.shiftKey)) { e.preventDefault(); submitInlineEdit(itemIdx); }
      if (e.key === "Escape") { renderActiveSession(); }
    };
  }
};

window.submitInlineEdit = (itemIdx) => {
  const ta = document.getElementById(`editTa_${itemIdx}`);
  if (!ta) return;
  const newText = ta.value.trim();
  if (!newText) return;
  const s = getActiveSession(); if (!s || !s.items[itemIdx]) return;
  const cutHist = typeof s.items[itemIdx].histIdx === "number" ? s.items[itemIdx].histIdx : s.history.length;
  s.items = s.items.slice(0, itemIdx);
  s.history = s.history.slice(0, cutHist);
  if (itemIdx === 0) {
    s.title = shortenTitle(newText);
    renderTabs();
  }
  renderActiveSession();
  executeChatRequest(s, newText, newText, null, false);
};

function renderActiveSession() {
  codeStore = [];
  aiStore = [];
  msgsEl.innerHTML = "";
  const s = getActiveSession();
  if (!s || !s.items.length) {
    msgsEl.appendChild(emptyEl);
    emptyEl.style.display = "block";
    return;
  }
  emptyEl.style.display = "none";
  s.items.forEach((item, idx) => {
    if (item.type === "user") {
      msgsEl.appendChild(buildUserEl(item, idx));
    } else if (item.type === "ai") {
      const aDiv = document.createElement("div");
      aDiv.className = "msg-ai";
      aDiv.innerHTML = buildAiHtml(item);
      msgsEl.appendChild(aDiv);
    } else if (item.type === "err") {
      const aDiv = document.createElement("div");
      aDiv.className = "msg-ai";
      aDiv.innerHTML = buildErrorCard(item);
      msgsEl.appendChild(aDiv);
    } else if (item.type === "cancel") {
      const aDiv = document.createElement("div");
      aDiv.className = "msg-ai";
      aDiv.innerHTML = `<div class="cancel-note">Perintah dibatalkan oleh pengguna.</div>` +
        `<div class="err-actions"><button class="mini-btn" onclick="retryLastError(false)">Kirim ulang</button></div>`;
      msgsEl.appendChild(aDiv);
    }
  });
  renderMermaidIn(msgsEl); renderMathIn(msgsEl);
  chatEl.scrollTop = chatEl.scrollHeight;
  setTimeout(updateJumpButtons, 80);
}

function renderLiquidityCard(liq) {
  if (!liq || !liq.asset) return "";
  const pctCls = (p) => (p > 2 ? "up" : (p < -2 ? "dn" : "flat"));
  const fmtPct = (p) => `${p > 0 ? "+" : ""}${Number(p).toFixed(2)}%`;
  const v1 = liq.has_vol ? Number(liq.start_vol) : Number(liq.start_price);
  const v2 = liq.has_vol ? Number(liq.end_vol) : Number(liq.end_price);
  const hi = Math.max(v1, v2, 1e-9), lo = Math.min(v1, v2);
  const pad = hi === lo ? 0.5 : (hi - lo) * 0.2;
  const mapY = (v) => {
    if (hi === lo) return 24;
    return 36 - ((v - (lo - pad)) / ((hi + pad) - (lo - pad))) * 26;
  };
  const y1 = mapY(v1).toFixed(1), y2 = mapY(v2).toFixed(1);
  const chartLabel = liq.has_vol ? "Likuiditas" : "Harga";
  const svg =
    `<svg class="liq-svg" viewBox="0 0 132 50" aria-label="Grafik perbandingan ${esc(chartLabel)}">` +
    `<line x1="18" y1="40" x2="114" y2="40" stroke="var(--border)" stroke-width="1"/>` +
    `<line x1="22" y1="${y1}" x2="110" y2="${y2}" stroke="var(--accent)" stroke-width="2.2" stroke-linecap="round"/>` +
    `<circle cx="22" cy="${y1}" r="3.5" fill="var(--bg)" stroke="var(--muted)" stroke-width="1.8"/>` +
    `<circle cx="110" cy="${y2}" r="4" fill="var(--accent)"/>` +
    `<text x="22" y="48" text-anchor="middle" font-size="8.5" fill="var(--muted)">Awal</text>` +
    `<text x="110" y="48" text-anchor="middle" font-size="8.5" fill="var(--accent)">Kini</text>` +
    `</svg>`;
  const volRow = liq.has_vol
    ? `<div class="liq-row"><span class="liq-lbl">Likuiditas</span><span class="liq-val">${esc(liq.end_vol_fmt)}</span><span class="liq-sym">${esc(liq.vol_sym)}</span><span class="liq-val" style="opacity:.8">${esc(liq.start_vol_fmt)}</span><span class="liq-pct ${pctCls(liq.vol_pct)}">(${fmtPct(liq.vol_pct)})</span></div>`
    : "";
  const priceRow =
    `<div class="liq-row"><span class="liq-lbl">Harga</span><span class="liq-val">${esc(liq.end_price_fmt)}</span><span class="liq-sym">${esc(liq.price_sym)}</span><span class="liq-val" style="opacity:.8">${esc(liq.start_price_fmt)}</span><span class="liq-pct ${pctCls(liq.price_pct)}">(${fmtPct(liq.price_pct)})</span></div>`;
  return (
    `<div class="liq-card">` +
    `<div class="liq-head"><span>${esc(liq.asset)} · ${esc(liq.range_label)} <span class="liq-src">(${esc(liq.start_date)} → ${esc(liq.end_date)})</span></span><span class="liq-src">${esc(liq.source)}</span></div>` +
    `<div class="liq-grid"><div class="liq-rows">${priceRow}${volRow}</div>${svg}</div>` +
    `</div>`
  );
}
const agentToggle = document.getElementById("agentToggle");
const webActiveChip = document.getElementById("webActiveChip");
const webChipOff = document.getElementById("webChipOff");
const webMenuPill = document.getElementById("webMenuPill");
const agentActiveChip = document.getElementById("agentActiveChip");
const agentChipLabel = document.getElementById("agentChipLabel");
const agentChipOff = document.getElementById("agentChipOff");
const agentMenuPill = document.getElementById("agentMenuPill");
let agentEnabled = false;
let agentConfig = { maxSteps: 5, instructions: "" };
let voiceConfig = { provider: "edge", edgeVoice: "id-ID-GadisNeural", speedOffset: 0.5, volume: 100, idleTimeoutSec: 30, lineOffsetSec: 0.2 };
let _edgeTtsAvailable = null;
const TTS_COOLDOWN_MS = 60000;
const TTS_LOAD_TIMEOUT_MS = 6000;
const _ttsCooldownUntil = { edge: 0, google: 0, browser: 0 };
let _ttsWatchdogTimer = null;
let _lastTtsError = "";
function _clearTtsWatchdog() {
  if (_ttsWatchdogTimer) { clearTimeout(_ttsWatchdogTimer); _ttsWatchdogTimer = null; }
}
function _ttsProvLabel(p) {
  if (p === "edge") return `Edge TTS (${_edgeVoiceShortLabel()})`;
  if (p === "google") return "Google Translate";
  return "Browser Lokal";
}
function _getTtsChain(primary) {
  if (primary === "browser") return ["browser"];
  if (primary === "google") return ["google", "edge", "browser"];
  return ["edge", "google", "browser"];
}
function _isTtsUsable(prov) {
  if (prov === "edge" && _edgeTtsAvailable === false) return false;
  return Date.now() >= (_ttsCooldownUntil[prov] || 0);
}
function _markTtsFailed(prov) {
  if (prov === "edge" || prov === "google") {
    _ttsCooldownUntil[prov] = Date.now() + TTS_COOLDOWN_MS;
  }
}
function _getVoiceEdgeVoice() {
  return voiceConfig.edgeVoice === "id-ID-ArdiNeural" ? "id-ID-ArdiNeural" : "id-ID-GadisNeural";
}
function _edgeVoiceShortLabel() {
  return _getVoiceEdgeVoice() === "id-ID-ArdiNeural" ? "Ardi" : "Gadis";
}
async function _refreshEdgeTtsStatus() {
  const sub = document.getElementById("voiceEdgeStatusSub");
  const vt = document.getElementById("voiceTtsStatus");
  try {
    const r = await fetch("/api/edge_tts_status");
    const d = await r.json();
    _edgeTtsAvailable = Boolean(d && d.available);
  } catch {
    _edgeTtsAvailable = false;
  }
  if (sub) {
    sub.style.color = _edgeTtsAvailable ? "var(--ok)" : "var(--muted)";
    sub.textContent = _edgeTtsAvailable
      ? "edge-tts terpasang — siap dipakai (audio sementara lewat RAM)."
      : "edge-tts belum terpasang. Jalankan: pip install edge-tts (otomatis fallback ke Google Translate).";
  }
  if (vt && _getVoiceProvider() === "edge") vt.textContent = _formatVoiceStatusText("edge");
}
function _normalizeLineOffset(val) {
  const n = Number(val);
  if (!Number.isFinite(n)) return 0.2;
  const clamped = Math.max(-1, Math.min(1, n));
  return Math.round(clamped * 10) / 10;
}
function _formatLineOffsetHint(val) {
  const o = _normalizeLineOffset(val);
  if (o > 0) return `+${o.toFixed(1)} dtk (garis sedikit di depan suara)`;
  if (o < 0) return `${o.toFixed(1)} dtk (garis sedikit di belakang suara)`;
  return `0.0 dtk (tepat sesuai estimasi audio)`;
}
function _getVoiceProvider() {
  if (voiceConfig.provider === "google" || voiceConfig.provider === "browser") return voiceConfig.provider;
  return "edge";
}
function _normalizeSpeedOffset(val) {
  const n = Number(val);
  if (!Number.isFinite(n)) return 0.5;
  const clamped = Math.max(0, Math.min(2, n));
  return Math.round(clamped * 4) / 4;
}
function _getVoicePlaybackRate() {
  return Number((1.0 + _normalizeSpeedOffset(voiceConfig.speedOffset)).toFixed(2));
}
function _formatVoiceStatusText(providerOverride) {
  const prov = providerOverride || _getVoiceProvider();
  const info = _inspectBrowserTts();
  const rate = _getVoicePlaybackRate();
  if (prov === "edge") {
    const st = _edgeTtsAvailable === true ? "terpasang" : (_edgeTtsAvailable === false ? "belum terpasang" : "memeriksa...");
    return `Utama: Edge TTS (${_edgeVoiceShortLabel()} · ${rate}x · ${st}). Cadangan: Google Translate → lokal.`;
  }
  if (prov === "google") {
    return `Utama: Google Translate TTS (suara perempuan · ${rate}x). Cadangan lokal: ${info.voices.length} suara.`;
  }
  return `Utama: Browser Lokal (${rate}x) · ${info.text}`;
}
function syncModeChips(webLabelOverride = "") {
  const webOn = Boolean(webEnabled && webAvailable);
  if (webActiveChip) webActiveChip.style.display = webOn ? "inline-flex" : "none";
  if (webMenuPill) {
    webMenuPill.textContent = webLabelOverride || (webOn ? "ON" : "OFF");
    webMenuPill.classList.toggle("on", webOn && !webLabelOverride);
  }
  if (webToggleBtn) { webToggleBtn.setAttribute("aria-checked", webOn ? "true" : "false"); }
  if (agentActiveChip) agentActiveChip.style.display = agentEnabled ? "inline-flex" : "none";
  if (agentChipLabel) agentChipLabel.textContent = `Agent · maks ${agentConfig.maxSteps}`;
  if (agentMenuPill) { agentMenuPill.textContent = agentEnabled ? "ON" : "OFF"; agentMenuPill.classList.toggle("on", agentEnabled); }
  if (agentToggle) {
    agentToggle.classList.toggle("active", agentEnabled);
    agentToggle.setAttribute("aria-pressed", agentEnabled ? "true" : "false");
    agentToggle.setAttribute("aria-checked", agentEnabled ? "true" : "false");
  }
}
if (agentToggle) {
  agentToggle.addEventListener("click", () => {
    agentEnabled = !agentEnabled;
    syncModeChips();
    attachMenu.classList.remove("open");
    attachBtn.setAttribute("aria-expanded", "false");
    statusLine.textContent = agentEnabled ? `Mode Agent aktif (maks ${agentConfig.maxSteps} langkah)` : "Siap";
  });
}
if (agentChipOff) {
  agentChipOff.addEventListener("click", () => {
    agentEnabled = false;
    syncModeChips();
    statusLine.textContent = "Siap";
  });
}
if (webChipOff) {
  webChipOff.addEventListener("click", () => {
    webEnabled = false;
    updateWebToggleUI(null);
  });
}
// Dual-mode Voice Input + Dropdown (1 Arah Dikte / 2 Arah Voice Loop TTS)
const micBtn = document.getElementById("micBtn");
const micWrap = document.getElementById("micWrap");
const voiceModeMenu = document.getElementById("voiceModeMenu");
let voiceMode = "one-way"; // default: 1 arah
let _voiceLoopActive = false;
let _voiceSpeaking = false;
let _voiceLoopIdleDeadline = 0;
let _voiceRetryTimer = null;
let _srRec = null, _mediaRec = null, _mediaStream = null, _audioChunks = [], _micActive = false;
function _clearVoiceRetry() {
  if (_voiceRetryTimer) { clearTimeout(_voiceRetryTimer); _voiceRetryTimer = null; }
}
function _armVoiceIdleTimer() {
  const sec = Math.max(5, Math.min(180, Number(voiceConfig.idleTimeoutSec) || 30));
  _voiceLoopIdleDeadline = Date.now() + sec * 1000;
}
function _inspectBrowserTts() {
  if (!("speechSynthesis" in window)) {
    return { supported: false, voices: [], best: null, text: "Browser ini tidak mendukung Web Speech Synthesis (TTS)." };
  }
  const voices = window.speechSynthesis.getVoices() || [];
  const best = voices.find(v => /id[-_]id/i.test(v.lang)) || voices.find(v => /^id/i.test(v.lang)) || voices[0] || null;
  if (!voices.length) {
    return { supported: true, voices, best: null, text: "Utama: Google Translate TTS (aktif, suara natural RAM-only). Cadangan browser: 0 suara lokal terdeteksi." };
  }
  const idHint = /id/i.test(best.lang) ? `suara Indonesia: ${best.name}` : `belum ada suara id-ID, memakai: ${best.name} (${best.lang})`;
  return { supported: true, voices, best, text: `Aktif · ${voices.length} suara tersedia (${idHint}).` };
}

function _closeVoiceModeMenu() {
  if (voiceModeMenu) voiceModeMenu.classList.remove("open");
  if (micBtn) micBtn.setAttribute("aria-expanded", "false");
}
function _updateVoiceModeUI() {
  const isTwo = voiceMode === "two-way";
  if (micBtn) {
    micBtn.classList.toggle("loop-on", isTwo && !_micActive && !_voiceSpeaking);
    if (!_micActive && !_voiceSpeaking) {
      micBtn.title = isTwo ? "Pilih mode suara (terakhir: 2 Arah Voice Loop)" : "Pilih mode suara (default: 1 Arah Dikte)";
    }
  }
  if (voiceModeMenu) {
    voiceModeMenu.querySelectorAll(".dd-item").forEach(el => {
      el.classList.toggle("active", el.getAttribute("data-vmode") === voiceMode);
    });
  }
}
let _activeTtsAudio = null;
let _ttsRunId = 0;
let _ttsRafId = 0;
let _ttsAutoScroll = true;
let _ttsLastScrollAt = 0;
let _ttsHighlightState = null;

(function _bindTtsManualScrollStop() {
  if (!chatEl) return;
  const cancelAutoScroll = () => { if (_voiceSpeaking && _ttsAutoScroll) _ttsAutoScroll = false; };
  chatEl.addEventListener("wheel", cancelAutoScroll, { passive: true });
  chatEl.addEventListener("touchmove", cancelAutoScroll, { passive: true });
  chatEl.addEventListener("pointerdown", (e) => {
    if (e.clientX >= chatEl.getBoundingClientRect().right - 22) cancelAutoScroll();
  }, { passive: true });
})();

function _ttsNormWord(s) {
  return String(s || "").toLowerCase().replace(/[^a-z0-9]/g, "");
}
function _clearTtsHighlight() {
  if (_ttsRafId) { cancelAnimationFrame(_ttsRafId); _ttsRafId = 0; }
  const st = _ttsHighlightState;
  _ttsHighlightState = null;
  if (!st || !st.tokens || !st.tokens.length) return;
  const parents = new Set();
  for (const tk of st.tokens) {
    if (tk.el && tk.el.parentNode) {
      parents.add(tk.el.parentNode);
      tk.el.parentNode.replaceChild(document.createTextNode(tk.text), tk.el);
    }
  }
  parents.forEach(p => { try { p.normalize(); } catch {} });
}
function _prepareTtsDom(rootEl) {
  _clearTtsHighlight();
  if (!rootEl) return null;
  const skipSel = "pre, code, .katex, .msg-meta, .msg-actions, .ai-actions, .code-head, button, script, style, svg";
  const walker = document.createTreeWalker(rootEl, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      if (!node.nodeValue || !node.nodeValue.trim()) return NodeFilter.FILTER_REJECT;
      const p = node.parentElement;
      if (!p || p.closest(skipSel)) return NodeFilter.FILTER_REJECT;
      return NodeFilter.FILTER_ACCEPT;
    }
  });
  const textNodes = [];
  let n;
  while ((n = walker.nextNode())) textNodes.push(n);
  const tokens = [];
  for (const tn of textNodes) {
    const parts = tn.nodeValue.split(/(\s+)/);
    if (parts.length === 1 && !parts[0]) continue;
    const frag = document.createDocumentFragment();
    let changed = false;
    for (const part of parts) {
      if (!part) continue;
      if (/^\s+$/.test(part)) {
        frag.appendChild(document.createTextNode(part));
      } else {
        const sp = document.createElement("span");
        sp.className = "tts-tw";
        sp.textContent = part;
        frag.appendChild(sp);
        tokens.push({ el: sp, text: part, norm: _ttsNormWord(part), weight: Math.max(1, part.length) });
        changed = true;
      }
    }
    if (changed && tn.parentNode) tn.parentNode.replaceChild(frag, tn);
  }
  _ttsHighlightState = { rootEl, tokens, cursor: 0, activeFrom: -1, activeTo: -1 };
  return _ttsHighlightState;
}
function _findChunkTokenRange(st, chunkText) {
  if (!st || !st.tokens.length) return null;
  const words = String(chunkText || "").split(/\s+/).map(_ttsNormWord).filter(Boolean);
  if (!words.length) return null;
  const tokens = st.tokens;
  const prevCursor = st.cursor || 0;
  const searchEnd = Math.min(tokens.length, prevCursor + 120);
  let start = -1;
  let startWordIdx = 0;
  // Pass 1: 2-word anchor near cursor
  for (let wi = 0; wi < Math.min(4, words.length) && start === -1; wi++) {
    const a1 = words[wi];
    const a2 = words[wi + 1] || "";
    if (!a1) continue;
    for (let i = prevCursor; i < searchEnd; i++) {
      if (tokens[i].norm === a1 && (!a2 || (i + 1 < tokens.length && tokens[i + 1].norm === a2))) {
        start = i;
        startWordIdx = wi;
        break;
      }
    }
  }
  // Pass 2: 1-word anchor within near window
  if (start === -1) {
    const nearEnd = Math.min(tokens.length, prevCursor + 70);
    for (let wi = 0; wi < Math.min(4, words.length) && start === -1; wi++) {
      const a1 = words[wi];
      if (a1.length < 2) continue;
      for (let i = prevCursor; i < nearEnd; i++) {
        if (tokens[i].norm === a1) {
          start = i;
          startWordIdx = wi;
          break;
        }
      }
    }
  }
  // If still unmatched, do NOT advance cursor so next sentence recovers cleanly
  if (start === -1) return null;
  let ti = start;
  let wi = startWordIdx;
  let matchedEnd = start;
  let misses = 0;
  while (ti < tokens.length && wi < words.length && misses < 6) {
    if (!tokens[ti].norm) { ti++; continue; }
    if (tokens[ti].norm === words[wi]) {
      matchedEnd = ti;
      wi++;
      ti++;
      misses = 0;
    } else if (ti + 1 < tokens.length && tokens[ti + 1].norm === words[wi]) {
      matchedEnd = ti + 1;
      wi++;
      ti += 2;
      misses = 0;
    } else if (wi + 1 < words.length && tokens[ti].norm === words[wi + 1]) {
      matchedEnd = ti;
      wi += 2;
      ti++;
      misses = 0;
    } else {
      wi++;
      misses++;
    }
  }
  if (matchedEnd >= prevCursor && matchedEnd < tokens.length) {
    st.cursor = Math.min(tokens.length - 1, matchedEnd + 1);
  }
  return { from: start, to: Math.max(start, matchedEnd) };
}
function _setActiveSentenceRange(st, range) {
  if (!st) return;
  if (st.activeFrom >= 0) {
    for (let i = st.activeFrom; i <= st.activeTo; i++) {
      const tk = st.tokens[i];
      if (tk && tk.el) {
        tk.el.classList.remove("tts-sent-active");
        tk.el.style.removeProperty("--p");
      }
    }
  }
  if (!range) { st.activeFrom = -1; st.activeTo = -1; return; }
  st.activeFrom = range.from;
  st.activeTo = range.to;
  for (let i = range.from; i <= range.to; i++) {
    const tk = st.tokens[i];
    if (tk && tk.el) {
      tk.el.classList.add("tts-sent-active");
      tk.el.style.setProperty("--p", "0%");
    }
  }
  _maybeAutoScrollToEl(st.tokens[range.from]?.el, true);
}
function _maybeAutoScrollToEl(el, forceCheck = false) {
  if (!_ttsAutoScroll || !el || !chatEl) return;
  const now = performance.now();
  if (!forceCheck && now - _ttsLastScrollAt < 260) return;
  const cRect = chatEl.getBoundingClientRect();
  const eRect = el.getBoundingClientRect();
  const topBound = cRect.top + Math.min(90, cRect.height * 0.18);
  const botBound = cRect.bottom - Math.min(130, cRect.height * 0.28);
  if (eRect.bottom > botBound || eRect.top < topBound) {
    _ttsLastScrollAt = now;
    const targetTop = chatEl.scrollTop + (eRect.top - cRect.top) - Math.min(140, cRect.height * 0.30);
    chatEl.scrollTo({ top: Math.max(0, targetTop), behavior: "smooth" });
  }
}
function _paintActiveSentenceProgress(st, range, prog) {
  if (!st || !range) return;
  const p = Math.max(0, Math.min(1, prog));
  let totalW = 0;
  for (let i = range.from; i <= range.to; i++) totalW += st.tokens[i].weight;
  if (totalW <= 0) return;
  const targetW = totalW * p;
  let acc = 0;
  let leadEl = st.tokens[range.from]?.el;
  for (let i = range.from; i <= range.to; i++) {
    const tk = st.tokens[i];
    const nextAcc = acc + tk.weight;
    let pct = 0;
    if (targetW >= nextAcc) pct = 100;
    else if (targetW > acc) {
      pct = Math.round(((targetW - acc) / tk.weight) * 100);
      leadEl = tk.el;
    }
    if (tk.el) tk.el.style.setProperty("--p", `${pct}%`);
    acc = nextAcc;
  }
  _maybeAutoScrollToEl(leadEl, false);
}
const _ID_MONTHS = ["Januari","Februari","Maret","April","Mei","Juni","Juli","Agustus","September","Oktober","November","Desember"];
const _ID_SMALL = ["","satu","dua","tiga","empat","lima","enam","tujuh","delapan","sembilan","sepuluh","sebelas"];
function _numToWordsId(n) {
  n = Math.floor(Math.abs(Number(n) || 0));
  if (n === 0) return "nol";
  if (n < 12) return _ID_SMALL[n];
  if (n < 20) return _ID_SMALL[n - 10] + " belas";
  if (n < 100) return _ID_SMALL[Math.floor(n / 10)] + " puluh" + (n % 10 ? " " + _ID_SMALL[n % 10] : "");
  if (n < 200) return "seratus" + (n % 100 ? " " + _numToWordsId(n - 100) : "");
  if (n < 1000) return _ID_SMALL[Math.floor(n / 100)] + " ratus" + (n % 100 ? " " + _numToWordsId(n % 100) : "");
  if (n < 2000) return "seribu" + (n % 1000 ? " " + _numToWordsId(n - 1000) : "");
  if (n < 1e6) return _numToWordsId(Math.floor(n / 1000)) + " ribu" + (n % 1000 ? " " + _numToWordsId(n % 1000) : "");
  if (n < 1e9) return _numToWordsId(Math.floor(n / 1e6)) + " juta" + (n % 1e6 ? " " + _numToWordsId(n % 1e6) : "");
  if (n < 1e12) return _numToWordsId(Math.floor(n / 1e9)) + " miliar" + (n % 1e9 ? " " + _numToWordsId(n % 1e9) : "");
  return _numToWordsId(Math.floor(n / 1e12)) + " triliun" + (n % 1e12 ? " " + _numToWordsId(n % 1e12) : "");
}
function _decDigitsId(decStr) {
  const clean = String(decStr || "").replace(/0+$/, "");
  if (!clean) return "";
  const map = ["nol","satu","dua","tiga","empat","lima","enam","tujuh","delapan","sembilan"];
  return " koma " + clean.split("").map(c => map[Number(c)] ?? c).join(" ");
}
function _parseSmartNum(raw) {
  let s = String(raw || "").trim();
  const hasDot = s.includes(".");
  const hasComma = s.includes(",");
  if (hasDot && hasComma) {
    // Whichever appears last is the decimal separator
    if (s.lastIndexOf(".") > s.lastIndexOf(",")) {
      const [intP, decP] = s.split(/\.(?=[^.]*$)/);
      return { intVal: Number(intP.replace(/,/g, "")) || 0, decStr: decP || "" };
    }
    const [intP, decP] = s.split(/,(?=[^,]*$)/);
    return { intVal: Number(intP.replace(/\./g, "")) || 0, decStr: decP || "" };
  }
  if (hasDot) {
    const parts = s.split(".");
    if (parts.length > 2 || (parts.length === 2 && parts[1].length === 3 && parts[0].length <= 3)) {
      return { intVal: Number(s.replace(/\./g, "")) || 0, decStr: "" };
    }
    return { intVal: Number(parts[0]) || 0, decStr: parts[1] || "" };
  }
  if (hasComma) {
    const parts = s.split(",");
    if (parts.length > 2 || (parts.length === 2 && parts[1].length === 3 && parts[0].length <= 3)) {
      return { intVal: Number(s.replace(/,/g, "")) || 0, decStr: "" };
    }
    return { intVal: Number(parts[0]) || 0, decStr: parts[1] || "" };
  }
  return { intVal: Number(s) || 0, decStr: "" };
}
function _speakNumId(raw, suffixWord = "") {
  const { intVal, decStr } = _parseSmartNum(raw);
  const dec = _decDigitsId(decStr);
  return (_numToWordsId(intVal) + dec + (suffixWord ? " " + suffixWord : "")).replace(/\s+/g, " ").trim();
}
function _normalizeForSpeechId(text) {
  const sfxMap = { K: "ribu", M: "juta", B: "miliar", T: "triliun" };
  let out = String(text || "");
  // Dates YYYY-MM-DD
  out = out.replace(/\b(\d{4})-(\d{2})-(\d{2})\b/g, (_, y, m, d) => {
    const mi = Number(m) - 1;
    const mn = _ID_MONTHS[mi] || m;
    return `${_numToWordsId(Number(d))} ${mn} ${_numToWordsId(Number(y))}`;
  });
  // Times HH:MM(:SS)
  out = out.replace(/(?:\bpukul\s+)?\b(\d{1,2}):(\d{2})(?::\d{1,2})?\b/gi, (_, h, m) => {
    const hh = Number(h), mm = Number(m);
    if (hh > 23 || mm > 59) return _;
    return mm === 0 ? `pukul ${_numToWordsId(hh)}` : `pukul ${_numToWordsId(hh)} lewat ${_numToWordsId(mm)}`;
  });
  // Currency with K/M/B/T suffix: $12.62B
  out = out.replace(/\$\s*(\d[\d.,]*)\s*([KMBT])\b/gi, (_, n, sf) => _speakNumId(n, `${sfxMap[sf.toUpperCase()] || ""} dolar`));
  // Currency $1.500 / $49,301.11
  out = out.replace(/\$\s*(\d[\d.,]*)/g, (_, n) => _speakNumId(n, "dolar"));
  // Rupiah Rp 15.000 / Rp15.000
  out = out.replace(/\bRp\.?\s*(\d[\d.,]*)/gi, (_, n) => _speakNumId(n, "rupiah"));
  // Euro €250
  out = out.replace(/€\s*(\d[\d.,]*)/g, (_, n) => _speakNumId(n, "euro"));
  // Percentages +4.80% / -36.07% / 4.80%
  out = out.replace(/([+-])?(\d[\d.,]*)\s*%/g, (_, sign, n) => {
    const pre = sign === "+" ? "plus " : (sign === "-" ? "minus " : "");
    return pre + _speakNumId(n, "persen");
  });
  // Plain number with K/M/B/T suffix (e.g. 12.5B)
  out = out.replace(/\b(\d+(?:[.,]\d+)?)([KMBT])\b/g, (_, n, sf) => _speakNumId(n, sfxMap[sf.toUpperCase()] || ""));
  // Standalone formatted numbers (1.500, 49,301.11, 10000)
  out = out.replace(/\b(\d{1,3}(?:[.,]\d{3})+(?:[.,]\d+)?|\d+[.,]\d+|\d{2,})\b/g, (m) => {
    if (m.length > 15) return m;
    return _speakNumId(m);
  });
  // Indonesian abbreviations
  out = out
    .replace(/\bs\/d\b|\bs\.d\./gi, "sampai dengan")
    .replace(/\bmis\./gi, "misalnya")
    .replace(/\bcth\./gi, "contoh")
    .replace(/\bdll\./gi, "dan lain-lain")
    .replace(/\bdst\./gi, "dan seterusnya")
    .replace(/\bdsb\./gi, "dan sebagainya")
    .replace(/\btgl\./gi, "tanggal")
    .replace(/\bvol\./gi, "volume")
    .replace(/\bno\./gi, "nomor")
    .replace(/\bdtk\b/gi, "detik")
    .replace(/\bmnt\b/gi, "menit")
    .replace(/\bmgg\b/gi, "minggu")
    .replace(/\bbln\b/gi, "bulan")
    .replace(/\bthn\b/gi, "tahun");
  // Crypto & trading terms
  out = out
    .replace(/\bBTC\b/g, "Bitcoin")
    .replace(/\bETH\b/g, "Ethereum")
    .replace(/\bSOL\b/g, "Solana")
    .replace(/\bUSD\b/g, "dolar AS")
    .replace(/\bIDR\b/g, "rupiah")
    .replace(/\bSL\b/g, "stop loss")
    .replace(/\bTP\b/g, "take profit")
    .replace(/\bRR\b/g, "risk reward")
    .replace(/\bBOS\b/g, "break of structure")
    .replace(/\bCHoCH\b|\bCHOCH\b/g, "change of character")
    .replace(/\bFVG\b/g, "fair value gap")
    .replace(/\bHTF\b/g, "higher timeframe")
    .replace(/\bLTF\b/g, "lower timeframe")
    .replace(/\bTF\b/g, "timeframe")
    .replace(/\bATH\b/g, "all time high")
    .replace(/\bATL\b/g, "all time low");
  // Symbols
  out = out
    .replace(/\s*&\s*/g, " dan ")
    .replace(/\s*→\s*/g, " menuju ")
    .replace(/±/g, " kurang lebih ")
    .replace(/≈/g, " sekitar ")
    .replace(/×/g, " kali ")
    .replace(/≥/g, " lebih dari sama dengan ")
    .replace(/≤/g, " kurang dari sama dengan ")
    .replace(/([A-Za-z]{2,})\/([A-Za-z]{2,})/g, "$1 atau $2");
  return out.replace(/\s+/g, " ").trim();
}
function _splitSpeechChunks(text, maxLen = 175) {
  const clean = String(text || "").replace(/\s+/g, " ").trim();
  if (!clean) return [];
  // Protect dots inside numbers & abbreviations so sentences never split inside $1.500 or mis.
  const shielded = clean
    .replace(/(\d)\.(\d)/g, "$1\u0007$2")
    .replace(/\b(mis|cth|dll|dst|dsb|tgl|vol|no|s\.d|dr|rp)\./gi, "$1\u0007")
    .replace(/(\b\d{1,2})\.(\s+[A-Z])/g, "$1\u0007$2");
  const rawSentences = shielded.split(/(?<=[.!?])\s+/).map(x => x.replace(/\u0007/g, ".").trim()).filter(Boolean);
  const sentences = rawSentences.length ? rawSentences : [clean];
  const chunks = [];
  let buf = "";
  for (const s of sentences) {
    const part = s.trim();
    if (!part) continue;
    if ((buf + " " + part).trim().length <= maxLen) {
      buf = (buf + " " + part).trim();
    } else {
      if (buf) chunks.push(buf);
      if (part.length <= maxLen) {
        buf = part;
      } else {
        const words = part.split(" ");
        buf = "";
        for (const w of words) {
          if ((buf + " " + w).trim().length <= maxLen) {
            buf = (buf + " " + w).trim();
          } else {
            if (buf) chunks.push(buf);
            buf = w.slice(0, maxLen);
          }
        }
      }
    }
  }
  if (buf) chunks.push(buf);
  return chunks;
}
const ICON_SPEAKER = `<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>`;
const ICON_STOP_SQ = `<svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor"><rect x="5" y="5" width="14" height="14" rx="2"/></svg>`;
let _activeReplayBtn = null;
function _resetReplayBtn() {
  if (_activeReplayBtn) {
    _activeReplayBtn.classList.remove("playing");
    _activeReplayBtn.title = "Putar suara jawaban";
    _activeReplayBtn.innerHTML = `${ICON_SPEAKER}<span>Putar</span>`;
    _activeReplayBtn = null;
  }
}
let _ttsActiveObjUrl = null;
let _ttsPrefetch = null; // { url, ctrl, promise }
function _revokeActiveObjUrl() {
  if (_ttsActiveObjUrl) {
    try { URL.revokeObjectURL(_ttsActiveObjUrl); } catch {}
    _ttsActiveObjUrl = null;
  }
}
function _clearTtsPrefetch() {
  if (_ttsPrefetch) {
    try { if (_ttsPrefetch.ctrl) _ttsPrefetch.ctrl.abort(); } catch {}
    _ttsPrefetch = null;
  }
}
function _splitNormalizedSafe(text, maxLen) {
  const s = String(text || "").replace(/\s+/g, " ").trim();
  if (!s) return [];
  if (s.length <= maxLen) return [s];
  const words = s.split(" ");
  const out = [];
  let buf = "";
  for (const w of words) {
    if ((buf + " " + w).trim().length <= maxLen) {
      buf = (buf + " " + w).trim();
    } else {
      if (buf) out.push(buf);
      buf = w.length > maxLen ? w.slice(0, maxLen) : w;
    }
  }
  if (buf) out.push(buf);
  return out;
}
function _buildTtsUrl(prov, text) {
  return prov === "edge"
    ? `/api/tts_edge?voice=${encodeURIComponent(_getVoiceEdgeVoice())}&q=${encodeURIComponent(text)}`
    : `/api/tts?tl=id&q=${encodeURIComponent(text)}`;
}
function _startTtsPrefetch(url) {
  if (!url) return;
  if (_ttsPrefetch && _ttsPrefetch.url === url) return;
  _clearTtsPrefetch();
  const ctrl = new AbortController();
  const promise = fetch(url, { signal: ctrl.signal, cache: "no-store" })
    .then(r => (r.ok ? r.blob() : null))
    .catch(() => null);
  _ttsPrefetch = { url, ctrl, promise };
}
function _consumeTtsPrefetch(url) {
  if (_ttsPrefetch && _ttsPrefetch.url === url) {
    const p = _ttsPrefetch.promise;
    _ttsPrefetch = null;
    return p;
  }
  return null;
}
function _stopVoiceTTS() {
  _ttsRunId++;
  _voiceSpeaking = false;
  _clearTtsWatchdog();
  _clearTtsPrefetch();
  if (_ttsRafId) { cancelAnimationFrame(_ttsRafId); _ttsRafId = 0; }
  if (_activeTtsAudio) {
    try { _activeTtsAudio.pause(); _activeTtsAudio.src = ""; } catch {}
    _activeTtsAudio = null;
  }
  _revokeActiveObjUrl();
  try { if ("speechSynthesis" in window) window.speechSynthesis.cancel(); } catch {}
  _clearTtsHighlight();
  _resetReplayBtn();
  if (micBtn) micBtn.classList.remove("speaking");
}
function _playGoogleTts(spokenText, onDone, onFail, targetEl = null, providerMode = "edge") {
  // Unified chunk-resuming TTS player with watchdog timeout + 60s cooldown failover
  const chunks = _splitSpeechChunks(spokenText, 175);
  if (!chunks.length) { if (onDone) onDone(); return; }
  const runId = ++_ttsRunId;
  const hlState = targetEl ? _prepareTtsDom(targetEl) : null;
  const chain = _getTtsChain(providerMode);
  let i = 0;
  let lastRange = null;

  const pickNextRemote = (failedSet) => {
    for (const p of chain) {
      if (p === "browser") continue;
      if (failedSet.has(p)) continue;
      if (_isTtsUsable(p)) return p;
    }
    return null;
  };

  const _getNextPrefetchUrl = (prov, chunkIdx, subParts, subIdx) => {
    const maxApiLen = prov === "edge" ? 580 : 195;
    if (subIdx + 1 < subParts.length) {
      return _buildTtsUrl(prov, subParts[subIdx + 1]);
    }
    if (chunkIdx + 1 < chunks.length) {
      const nextNorm = _normalizeForSpeechId(chunks[chunkIdx + 1]) || chunks[chunkIdx + 1];
      const nextParts = _splitNormalizedSafe(nextNorm, maxApiLen);
      if (nextParts.length) return _buildTtsUrl(prov, nextParts[0]);
    }
    return null;
  };

  const playChunk = (chunkIdx, failedSet, subIdx = 0) => {
    if (runId !== _ttsRunId) return;
    _clearTtsWatchdog();
    if (_ttsRafId) { cancelAnimationFrame(_ttsRafId); _ttsRafId = 0; }
    if (chunkIdx >= chunks.length) {
      _clearTtsPrefetch();
      _revokeActiveObjUrl();
      _activeTtsAudio = null;
      _clearTtsHighlight();
      if (onDone) onDone();
      return;
    }
    const rawChunk = chunks[chunkIdx];
    const range = (failedSet.size === 0 && subIdx === 0)
      ? (hlState ? _findChunkTokenRange(hlState, rawChunk) : null)
      : lastRange;
    lastRange = range;
    if (hlState && failedSet.size === 0 && subIdx === 0) _setActiveSentenceRange(hlState, range);

    const prov = pickNextRemote(failedSet);
    if (!prov) {
      const remText = chunks.slice(chunkIdx).join(" ");
      _clearTtsPrefetch();
      _revokeActiveObjUrl();
      _activeTtsAudio = null;
      if (targetEl) {
        statusLine.textContent = "Semua TTS online macet, lanjut pakai Browser Lokal...";
        _speakBrowserFallback(remText, onDone, targetEl);
      } else {
        _clearTtsHighlight();
        if (onFail) onFail(remText);
      }
      return;
    }

    const isEdge = prov === "edge";
    if (failedSet.size > 0 && targetEl) {
      statusLine.textContent = `TTS pindah otomatis ke ${_ttsProvLabel(prov)} (${_getVoicePlaybackRate()}x)... klik mic untuk berhenti`;
    }
    const maxApiLen = isEdge ? 580 : 195;
    const normFull = _normalizeForSpeechId(rawChunk) || rawChunk;
    const subParts = _splitNormalizedSafe(normFull, maxApiLen);
    if (!subParts.length) {
      playChunk(chunkIdx + 1, new Set(), 0);
      return;
    }
    const safeSubIdx = Math.min(subIdx, subParts.length - 1);
    const url = _buildTtsUrl(prov, subParts[safeSubIdx]);
    const totalSubs = subParts.length;

    let failedOnce = false;
    const audio = new Audio();
    _activeTtsAudio = audio;
    audio.volume = Math.max(0, Math.min(1, (Number(voiceConfig.volume) || 0) / 100));
    audio.playbackRate = _getVoicePlaybackRate();
    try { audio.preservesPitch = true; } catch {}
    try { audio.webkitPreservesPitch = true; } catch {}
    try { audio.mozPreservesPitch = true; } catch {}

    const handleChunkFail = () => {
      if (failedOnce || runId !== _ttsRunId) return;
      failedOnce = true;
      _clearTtsWatchdog();
      _clearTtsPrefetch();
      if (_ttsRafId) { cancelAnimationFrame(_ttsRafId); _ttsRafId = 0; }
      try { audio.pause(); audio.src = ""; } catch {}
      _revokeActiveObjUrl();
      if (_activeTtsAudio === audio) _activeTtsAudio = null;
      if (!_lastTtsError) _lastTtsError = `${_ttsProvLabel(prov)} gagal/timeout`;
      _markTtsFailed(prov);
      failedSet.add(prov);
      playChunk(chunkIdx, failedSet, 0);
    };

    _ttsWatchdogTimer = setTimeout(handleChunkFail, TTS_LOAD_TIMEOUT_MS);

    const tick = () => {
      if (runId !== _ttsRunId || _activeTtsAudio !== audio) return;
      if (hlState && range) {
        const dur = audio.duration;
        const off = _normalizeLineOffset(voiceConfig.lineOffsetSec);
        if (Number.isFinite(dur) && dur > 0) {
          const eff = Math.max(0, (audio.currentTime || 0) + off);
          const subProg = Math.max(0, Math.min(1, eff / dur));
          _paintActiveSentenceProgress(hlState, range, (safeSubIdx + subProg) / totalSubs);
        }
      }
      _ttsRafId = requestAnimationFrame(tick);
    };
    audio.onplaying = () => {
      if (runId !== _ttsRunId) return;
      _clearTtsWatchdog();
      if (_ttsRafId) cancelAnimationFrame(_ttsRafId);
      _ttsRafId = requestAnimationFrame(tick);
      const nextUrl = _getNextPrefetchUrl(prov, chunkIdx, subParts, safeSubIdx);
      if (nextUrl) _startTtsPrefetch(nextUrl);
    };
    audio.onended = () => {
      if (runId !== _ttsRunId || failedOnce) return;
      _clearTtsWatchdog();
      _revokeActiveObjUrl();
      if (hlState && range) _paintActiveSentenceProgress(hlState, range, (safeSubIdx + 1) / totalSubs);
      if (safeSubIdx + 1 < totalSubs) {
        playChunk(chunkIdx, failedSet, safeSubIdx + 1);
      } else {
        i = chunkIdx + 1;
        playChunk(i, new Set(), 0);
      }
    };
    audio.onerror = handleChunkFail;

    const startWithSrc = (srcUrl, isObjUrl) => {
      if (runId !== _ttsRunId || failedOnce) {
        if (isObjUrl) { try { URL.revokeObjectURL(srcUrl); } catch {} }
        return;
      }
      _revokeActiveObjUrl();
      if (isObjUrl) _ttsActiveObjUrl = srcUrl;
      audio.src = srcUrl;
      audio.playbackRate = _getVoicePlaybackRate();
      const p = audio.play();
      if (p && typeof p.catch === "function") p.catch(handleChunkFail);
    };

    const prefetched = _consumeTtsPrefetch(url);
    if (prefetched) {
      prefetched.then(blob => {
        if (runId !== _ttsRunId || failedOnce) return;
        if (blob && blob.size > 0) startWithSrc(URL.createObjectURL(blob), true);
        else startWithSrc(url, false);
      });
    } else {
      startWithSrc(url, false);
    }
  };

  playChunk(0, new Set(), 0);
}
let _voiceSendTimer = null;
function _clearVoiceSendTimer() {
  if (_voiceSendTimer) { clearTimeout(_voiceSendTimer); _voiceSendTimer = null; }
}
function _stopVoiceAll(cancelLoop = true) {
  _clearVoiceRetry();
  _clearVoiceSendTimer();
  if (cancelLoop) { _voiceLoopActive = false; _voiceLoopIdleDeadline = 0; }
  _stopVoiceTTS();
  if (_srRec) { try { _srRec.stop(); } catch {} _srRec = null; }
  if (_mediaRec && _mediaRec.state === "recording") { try { _mediaRec.stop(); } catch {} }
  _setMicRecording(false);
  _updateVoiceModeUI();
}
function _cleanForSpeech(md) {
  return String(md || "")
    .replace(/```[\s\S]*?```/g, " Blok kode atau visual tersedia di layar. ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\[Selengkapnya\]\([^)]+\)/gi, "")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .replace(/https?:\/\/\S+/g, "")
    .replace(/^\s*#{1,6}\s+/gm, "")
    .replace(/[*_~>]/g, "")
    .replace(/\|/g, ", ")
    .replace(/\s+/g, " ")
    .trim();
}
function _speakBrowserFallback(spoken, onFinish, targetEl = null) {
  if (!("speechSynthesis" in window)) {
    statusLine.textContent = "Suara gagal (Google TTS offline & browser TTS tidak tersedia).";
    _voiceSpeaking = false; _voiceLoopActive = false; _updateVoiceModeUI();
    return;
  }
  const info = _inspectBrowserTts();
  if (!info.voices.length) {
    statusLine.textContent = "Google TTS gagal & 0 suara TTS lokal tersedia.";
    _voiceSpeaking = false; _voiceLoopActive = false; _updateVoiceModeUI();
    return;
  }
  try {
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(_normalizeForSpeechId(spoken) || spoken);
    u.lang = info.best ? info.best.lang : "id-ID";
    u.rate = _getVoicePlaybackRate();
    u.volume = Math.max(0, Math.min(1, (Number(voiceConfig.volume) || 0) / 100));
    if (info.best) u.voice = info.best;
    const hlState = targetEl ? _prepareTtsDom(targetEl) : null;
    const range = hlState && hlState.tokens.length ? { from: 0, to: hlState.tokens.length - 1 } : null;
    if (hlState && range) _setActiveSentenceRange(hlState, range);
    const estDurSec = Math.max(1.2, spoken.length / (13 * Math.max(0.5, u.rate || 1)));
    const startMs = performance.now();
    const runId = _ttsRunId;
    const tick = () => {
      if (runId !== _ttsRunId) return;
      if (hlState && range) {
        const elapsed = ((performance.now() - startMs) / 1000) + _normalizeLineOffset(voiceConfig.lineOffsetSec);
        _paintActiveSentenceProgress(hlState, range, Math.max(0, elapsed / estDurSec));
      }
      _ttsRafId = requestAnimationFrame(tick);
    };
    u.onstart = () => { if (runId === _ttsRunId) _ttsRafId = requestAnimationFrame(tick); };
    u.onend = () => {
      _clearTtsHighlight();
      if (onFinish) onFinish();
    };
    u.onerror = () => {
      _clearTtsHighlight();
      _voiceSpeaking = false;
      if (micBtn) micBtn.classList.remove("speaking");
      statusLine.textContent = "Gagal membacakan suara TTS.";
      _updateVoiceModeUI();
    };
    window.speechSynthesis.speak(u);
  } catch {
    _voiceSpeaking = false;
    _updateVoiceModeUI();
  }
}
function _speakVoiceLoopReply(replyMd, targetEl = null) {
  if (!_voiceLoopActive || voiceMode !== "two-way") return;
  const spoken = _cleanForSpeech(replyMd);
  if (!spoken) {
    if (_voiceLoopActive && !isSending) setTimeout(() => { if (_voiceLoopActive) _startVoiceCapture(); }, 450);
    return;
  }
  _ttsAutoScroll = true;
  const finish = () => {
    _clearTtsHighlight();
    _voiceSpeaking = false;
    if (micBtn) micBtn.classList.remove("speaking");
    _updateVoiceModeUI();
    if (_voiceLoopActive && voiceMode === "two-way" && !isSending) {
      _armVoiceIdleTimer();
      _voiceRetryTimer = setTimeout(() => { if (_voiceLoopActive && !isSending) _startVoiceCapture(); }, 400);
    }
  };
  _voiceSpeaking = true;
  if (micBtn) { micBtn.classList.add("speaking"); micBtn.title = "Sedang membacakan... klik untuk berhenti"; }
  const prov = _getVoiceProvider();
  const rate = _getVoicePlaybackRate();
  if (prov === "browser") {
    statusLine.textContent = `Membacakan jawaban · Browser Lokal (${rate}x · vol ${voiceConfig.volume}%)... klik mic untuk berhenti`;
    _speakBrowserFallback(spoken, finish, targetEl);
    return;
  }
  statusLine.textContent = `Membacakan jawaban · ${_ttsProvLabel(prov)} (${rate}x · vol ${voiceConfig.volume}%)... klik mic untuk berhenti`;
  _playGoogleTts(
    spoken,
    finish,
    (remText) => {
      if (!_voiceLoopActive) return;
      statusLine.textContent = "Semua TTS online macet, beralih ke Browser Lokal...";
      _speakBrowserFallback(remText || spoken, finish, targetEl);
    },
    targetEl,
    prov
  );
}
function _handleVoiceTranscript(txt) {
  const clean = String(txt || "").trim();
  if (!clean) {
    if (_voiceLoopActive && voiceMode === "two-way") {
      statusLine.textContent = "Tidak ada suara terdeteksi — Voice Loop berhenti.";
      _voiceLoopActive = false;
      _updateVoiceModeUI();
    }
    return;
  }
  _appendVoiceText(clean);
  if (voiceMode === "two-way" && _voiceLoopActive && !isSending) {
    statusLine.textContent = "Mengirim pesan suara...";
    setTimeout(() => { if (!isSending && inputEl.value.trim()) send(); }, 120);
  } else {
    statusLine.textContent = "Suara dikonversi ke teks";
  }
}
if (voiceModeMenu) {
  voiceModeMenu.querySelectorAll(".dd-item").forEach(el => {
    el.addEventListener("click", () => {
      const next = el.getAttribute("data-vmode") === "two-way" ? "two-way" : "one-way";
      voiceMode = next;
      _closeVoiceModeMenu();
      _voiceLoopActive = (voiceMode === "two-way");
      if (_voiceLoopActive) _armVoiceIdleTimer();
      _updateVoiceModeUI();
      _startVoiceCapture();
    });
  });
  document.addEventListener("pointerdown", (e) => {
    if (micWrap && !micWrap.contains(e.target)) _closeVoiceModeMenu();
  });
}

function _setMicRecording(on) {
  _micActive = on;
  if (!micBtn) return;
  micBtn.classList.toggle("recording", on);
  if (on) {
    micBtn.title = voiceMode === "two-way" ? "Berhenti Voice Loop" : "Berhenti merekam";
  } else {
    _updateVoiceModeUI();
  }
}
function _appendVoiceText(txt) {
  const clean = String(txt || "").trim();
  if (!clean) return;
  const cur = inputEl.value.trim();
  inputEl.value = cur ? `${cur} ${clean}` : clean;
  inputEl.style.height = "auto";
  inputEl.style.height = Math.min(inputEl.scrollHeight, 160) + "px";
  inputEl.focus();
}
async function _startFallbackRecorder() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia || typeof MediaRecorder === "undefined") {
    statusLine.textContent = "Browser tidak mendukung input suara.";
    _setMicRecording(false);
    return;
  }
  try {
    _mediaStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    _audioChunks = [];
    const mime = MediaRecorder.isTypeSupported("audio/webm") ? "audio/webm" : "";
    _mediaRec = mime ? new MediaRecorder(_mediaStream, { mimeType: mime }) : new MediaRecorder(_mediaStream);
    _mediaRec.ondataavailable = (ev) => { if (ev.data && ev.data.size > 0) _audioChunks.push(ev.data); };
    _mediaRec.onstop = async () => {
      try { _mediaStream.getTracks().forEach(t => t.stop()); } catch {}
      _mediaStream = null;
      const blob = new Blob(_audioChunks, { type: _mediaRec.mimeType || "audio/webm" });
      _setMicRecording(false);
      if (blob.size < 400) { statusLine.textContent = "Rekaman terlalu singkat."; return; }
      statusLine.textContent = "Mentranskripsi suara (Groq Whisper)...";
      try {
        const buf = await blob.arrayBuffer();
        let bin = ""; const bytes = new Uint8Array(buf);
        for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
        const res = await fetch("/api/transcribe", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ audio_b64: btoa(bin), mime_type: blob.type || "audio/webm", filename: "voice.webm" }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Transkripsi gagal");
        _handleVoiceTranscript(data.text);
      } catch (e) {
        statusLine.textContent = "Voice error: " + e.message;
      }
    };
    _mediaRec.start();
    _setMicRecording(true);
    statusLine.textContent = "Merekam suara (fallback Whisper)... klik mic untuk berhenti";
  } catch (e) {
    statusLine.textContent = "Izin mikrofon ditolak: " + e.message;
    _setMicRecording(false);
  }
}
function _startVoiceCapture() {
  if (_micActive) return;
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (SR) {
    try {
      const rec = new SR();
      _srRec = rec;
      rec.lang = "id-ID";
      rec.continuous = true;
      rec.interimResults = true;
      rec.maxAlternatives = 1;
      let gotResult = false;
      const baseText = (voiceMode === "one-way" ? inputEl.value : "").trim();
      let finalBuf = "";
      let interimBuf = "";
      let manualSendTriggered = false;
      const _syncLiveInput = () => {
        const joined = [baseText, finalBuf, interimBuf].filter(Boolean).join(" ").replace(/\s+/g, " ").trim();
        inputEl.value = joined;
        inputEl.dispatchEvent(new Event("input"));
        inputEl.scrollTop = inputEl.scrollHeight;
        return joined;
      };
      rec.onstart = () => {
        _clearVoiceSendTimer();
        _setMicRecording(true);
        statusLine.textContent = voiceMode === "two-way"
          ? "Voice Loop mendengarkan... (jeda 2 dtk untuk kirim otomatis)"
          : "Mendengarkan... klik mic lagi untuk berhenti";
      };
      rec.onresult = (ev) => {
        interimBuf = "";
        for (let i = ev.resultIndex; i < ev.results.length; i++) {
          const t = (ev.results[i][0] && ev.results[i][0].transcript) || "";
          if (ev.results[i].isFinal) {
            finalBuf = (finalBuf + " " + t).trim();
          } else {
            interimBuf = (interimBuf + " " + t).trim();
          }
        }
        const live = _syncLiveInput();
        if (!live) return;
        gotResult = true;
        if (voiceMode === "two-way" && _voiceLoopActive && !isSending) {
          _armVoiceIdleTimer();
          _clearVoiceSendTimer();
          statusLine.textContent = "Mendengarkan... (berhenti bicara 2 dtk untuk kirim otomatis)";
          _voiceSendTimer = setTimeout(() => {
            _voiceSendTimer = null;
            if (!_voiceLoopActive || voiceMode !== "two-way" || isSending) return;
            const committed = [finalBuf, interimBuf].filter(Boolean).join(" ").replace(/\s+/g, " ").trim();
            if (!committed) return;
            manualSendTriggered = true;
            inputEl.value = committed;
            try { rec.stop(); } catch {}
            statusLine.textContent = "Mengirim pesan suara...";
            setTimeout(() => { if (!isSending && inputEl.value.trim()) send(); }, 80);
          }, 2000);
        }
      };
      rec.onerror = (ev) => {
        _clearVoiceSendTimer();
        _srRec = null;
        _setMicRecording(false);
        if (ev.error === "not-allowed" || ev.error === "service-not-allowed") {
          _voiceLoopActive = false;
          _updateVoiceModeUI();
          statusLine.textContent = "Izin mikrofon ditolak browser.";
        } else if (ev.error === "no-speech") {
          if (_voiceLoopActive && voiceMode === "two-way") {
            const rem = _voiceLoopIdleDeadline - Date.now();
            if (rem > 500) {
              const secLeft = Math.ceil(rem / 1000);
              statusLine.textContent = `Menunggu suara... mati otomatis dlm ${secLeft} dtk (klik mic utk stop)`;
              _clearVoiceRetry();
              _voiceRetryTimer = setTimeout(() => { if (_voiceLoopActive && !isSending) _startVoiceCapture(); }, 300);
            } else {
              _voiceLoopActive = false;
              _updateVoiceModeUI();
              statusLine.textContent = `Voice Loop berhenti (hening selama ${voiceConfig.idleTimeoutSec} dtk).`;
            }
          } else {
            statusLine.textContent = gotResult ? "Suara dikonversi ke teks" : "Tidak ada suara terdeteksi.";
          }
        } else if (ev.error === "aborted") {
          if (voiceMode === "one-way" && gotResult) statusLine.textContent = "Suara dikonversi ke teks";
        } else {
          _startFallbackRecorder();
        }
      };
      rec.onend = () => {
        _clearVoiceSendTimer();
        _srRec = null;
        _setMicRecording(false);
        if (manualSendTriggered) return;
        const committed = _syncLiveInput();
        if (voiceMode === "two-way" && _voiceLoopActive && !isSending) {
          if (committed) {
            inputEl.value = committed;
            statusLine.textContent = "Mengirim pesan suara...";
            setTimeout(() => { if (!isSending && inputEl.value.trim()) send(); }, 100);
          } else {
            const rem = _voiceLoopIdleDeadline - Date.now();
            if (rem > 500) {
              _clearVoiceRetry();
              _voiceRetryTimer = setTimeout(() => { if (_voiceLoopActive && !isSending) _startVoiceCapture(); }, 300);
            } else {
              _voiceLoopActive = false;
              _updateVoiceModeUI();
              statusLine.textContent = `Voice Loop berhenti (hening selama ${voiceConfig.idleTimeoutSec} dtk).`;
            }
          }
          return;
        }
        if (gotResult) {
          statusLine.textContent = "Suara dikonversi ke teks";
        } else if (statusLine.textContent.includes("Mendengarkan")) {
          statusLine.textContent = "Siap";
        }
      };
      rec.start();
      return;
    } catch {
      _srRec = null;
    }
  }
  _startFallbackRecorder();
}
if (micBtn) {
  micBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    if (_micActive || _voiceSpeaking) {
      _closeVoiceModeMenu();
      _stopVoiceAll(true);
      statusLine.textContent = "Suara dihentikan";
      return;
    }
    if (voiceModeMenu) {
      const willOpen = !voiceModeMenu.classList.contains("open");
      _closeVoiceModeMenu();
      if (willOpen) {
        _updateVoiceModeUI();
        voiceModeMenu.classList.add("open");
        micBtn.setAttribute("aria-expanded", "true");
      }
    }
  });
}
function renderAgentTrace(steps) {
  if (!Array.isArray(steps) || !steps.length) return "";
  const body = steps.map(st => {
    const inp = st.input ? `<div style="font-size:11.5px;color:var(--text)"><code>${esc(st.input)}</code></div>` : "";
    const th = st.thought ? `<div style="color:var(--muted);font-size:12px">${esc(st.thought)}</div>` : "";
    const obs = st.observation ? `<div class="agent-step-obs">${esc(st.observation)}</div>` : "";
    return `<div class="agent-step"><div class="agent-step-head"><span>Langkah ${st.step}</span><span class="agent-badge">${esc(st.action)}</span></div>${th}${inp}${obs}</div>`;
  }).join("");
  return `<details class="agent-trace"><summary>Agent · ${steps.length} langkah tool</summary><div class="agent-steps">${body}</div></details>`;
}
function buildAiHtml(data) {
  const aiIdx = aiStore.length;
  aiStore.push({ reply: data.reply || "", provider: data.provider || "", model: data.model || "", web: data.web || null, liquidity: data.liquidity || null });
  let html = "";
  if (data.web && data.web.used && Array.isArray(data.web.sources) && data.web.sources.length) {
    const items = data.web.sources.map(s => {
      const dom = s.domain ? esc(s.domain) : "";
      const dt = s.date ? ` · ${esc(s.date)}` : "";
      let badge = `<span style="opacity:.65"> [Non-mainstream]</span>`;
      if (s.tier === 1) badge = `<span style="color:var(--accent);font-weight:700"> [Primer/Resmi]</span>`;
      else if (s.tier === 2 || s.trusted) badge = `<span style="color:var(--accent);font-weight:600"> [Mainstream]</span>`;
      return `<li><a href="${esc(s.url)}" target="_blank" rel="noopener noreferrer">${esc(s.title || s.url)}</a>${badge}${dom || dt ? `<span style="color:var(--muted);font-size:11px"> — ${dom}${dt}</span>` : ""}</li>`;
    }).join("");
    const vLabel = (data.web.verification && data.web.verification.label) ? data.web.verification.label : `${data.web.sources.length} hasil`;
    html += `<details class="web-sources"><summary>Sumber web · ${esc(data.web.provider)} — ${esc(vLabel)}</summary><ul>${items}</ul></details>`;
  } else if (data.web && !data.web.used && data.web.note) {
    html += `<div class="web-warn">${data.web.all_exhausted ? "Kuota semua API search habis — toggle Web dimatikan otomatis." : "Pencarian web tidak aktif: " + esc(data.web.note)}</div>`;
  }
  if (data.reasoning) html += `<details class="think"><summary>Langkah berpikir</summary><pre>${esc(data.reasoning)}</pre></details>`;
  if (data.agent_steps && data.agent_steps.length) html += renderAgentTrace(data.agent_steps);
  if (data.liquidity) html += renderLiquidityCard(data.liquidity);
  html += `<div class="ai-body">${renderMd(data.reply)}</div>`;
  html += `<div class="ai-actions">` +
    `<button class="act-btn" title="Salin jawaban" onclick="copyAiMsg(${aiIdx}, this)">${ICON_COPY}<span>Salin</span></button>` +
    `<span class="export-wrap">` +
      `<button class="act-btn" title="Ekspor jawaban ke berbagai format" onclick="toggleExportMenu(event, ${aiIdx})">${ICON_DL}<span>Ekspor ▾</span></button>` +
      `<div class="export-menu" id="exportMenu_${aiIdx}">` +
        `<button type="button" class="export-item" onclick="exportAiMsg(${aiIdx}, 'pdf')">Cetak / PDF<small>Simpan sebagai PDF dari browser</small></button>` +
        `<button type="button" class="export-item" onclick="exportAiMsg(${aiIdx}, 'doc')">Dokumen Word (.doc)<small>Bisa dibuka di Word / Docs / LibreOffice</small></button>` +
        `<button type="button" class="export-item" onclick="exportAiMsg(${aiIdx}, 'html')">Halaman Web (.html)<small>Tampilan lengkap &amp; berwarna</small></button>` +
        `<button type="button" class="export-item" onclick="exportAiMsg(${aiIdx}, 'md')">Catatan (.md)<small>Format Markdown rapi</small></button>` +
        ((/^\|.+\|\s*\n\|[\s:|\-]+\|/m.test(data.reply || ""))
          ? `<button type="button" class="export-item" onclick="exportAiMsg(${aiIdx}, 'csv')">Tabel (.csv)<small>Buka di Excel / Google Sheets</small></button>`
          : "") +
        `<button type="button" class="export-item" onclick="exportAiMsg(${aiIdx}, 'txt')">Teks Biasa (.txt)<small>Teks polos tanpa format</small></button>` +
      `</div>` +
    `</span>` +
    `<button class="act-btn" title="Bagikan jawaban" onclick="shareAiMsg(${aiIdx}, this)">${ICON_SHARE}<span>Bagikan</span></button>` +
    `<button class="act-btn tts-replay-btn" title="Putar suara jawaban" onclick="replayAiMsg(${aiIdx}, this)">${ICON_SPEAKER}<span>Putar</span></button>` +
    `<span class="meta" style="margin-left:auto"><span>${esc(data.provider)} · ${esc(data.model)}</span><span>${data.elapsed}s</span></span>` +
  `</div>`;
  return html;
}

window.copyAiMsg = async (idx, btn) => {
  const item = aiStore[idx]; if (!item) return;
  try {
    await navigator.clipboard.writeText(item.reply);
    const sp = btn.querySelector("span"); if (sp) { sp.textContent = "Tersalin"; setTimeout(() => sp.textContent = "Salin", 1400); }
  } catch {}
};
window.dlAiMsg = (idx) => {
  const item = aiStore[idx]; if (!item) return;
  const blob = new Blob([item.reply], { type: "text/markdown;charset=utf-8" });
  const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = `jawaban_${idx+1}.md`; a.click(); URL.revokeObjectURL(a.href);
};
window.shareAiMsg = async (idx, btn) => {
  const item = aiStore[idx]; if (!item) return;
  const sp = btn.querySelector("span");
  if (navigator.share) {
    try { await navigator.share({ title: "AI Hub Lokal", text: item.reply }); return; } catch {}
  }
  try {
    await navigator.clipboard.writeText(item.reply);
    if (sp) { sp.textContent = "Tersalin"; setTimeout(() => sp.textContent = "Bagikan", 1500); }
  } catch {}
};
window.replayAiMsg = (idx, btn) => {
  const item = aiStore[idx];
  if (!item) return;
  if (_activeReplayBtn === btn && _voiceSpeaking) {
    _stopVoiceTTS();
    statusLine.textContent = "Pemutaran suara dihentikan.";
    return;
  }
  _stopVoiceTTS();
  const spoken = _cleanForSpeech(item.reply);
  if (!spoken) {
    statusLine.textContent = "Tidak ada teks untuk dibacakan.";
    return;
  }
  const targetEl = btn ? btn.closest(".msg-ai") : null;
  _ttsAutoScroll = true;
  _voiceSpeaking = true;
  if (btn) {
    _activeReplayBtn = btn;
    btn.classList.add("playing");
    btn.title = "Hentikan pemutaran suara";
    btn.innerHTML = `${ICON_STOP_SQ}<span>Berhenti</span>`;
  }
  const finish = () => {
    _clearTtsHighlight();
    _resetReplayBtn();
    _voiceSpeaking = false;
    if (micBtn) micBtn.classList.remove("speaking");
    statusLine.textContent = "Siap";
  };
  const prov = _getVoiceProvider();
  const rate = _getVoicePlaybackRate();
  if (prov === "browser") {
    statusLine.textContent = `Memutar ulang · Browser Lokal (${rate}x · vol ${voiceConfig.volume}%)...`;
    _speakBrowserFallback(spoken, finish, targetEl);
    return;
  }
  statusLine.textContent = `Memutar ulang · ${_ttsProvLabel(prov)} (${rate}x · vol ${voiceConfig.volume}%)...`;
  _playGoogleTts(
    spoken,
    finish,
    (remText) => {
      statusLine.textContent = "Semua TTS online macet, lanjut pakai Browser Lokal...";
      _speakBrowserFallback(remText || spoken, finish, targetEl);
    },
    targetEl,
    prov
  );
};

document.getElementById("newChat").onclick = () => {
  if (isSending) { openStopModal(); return; }
  activeId = null;
  codeStore = [];
  aiStore = [];
  renderTabs();
  swapSessionView(renderActiveSession);
  statusLine.textContent = "Percakapan baru";
  persistState();
  if (window.innerWidth <= 720) setSidebarOpen(false);
  inputEl.focus();
};

function setFocus(val, syncSession = true) {
  focusInput.value = val;
  focusBadge.textContent = val ? `Fokus: ${val}` : "";
  document.querySelectorAll(".pill-btn").forEach(b => b.classList.toggle("active", b.dataset.focus === val));
  if (syncSession) {
    const s = getActiveSession();
    if (s) { s.focus = val; persistState(); }
  }
}
focusInput.oninput = () => setFocus(focusInput.value.trim());
document.querySelectorAll(".pill-btn").forEach(b => b.onclick = () => setFocus(b.dataset.focus));
routeSel.onchange = () => {
  const s = getActiveSession();
  if (s) { s.route = routeSel.value; persistState(); }
};

fileInput.onchange = async () => {
  const files = Array.from(fileInput.files || []);
  if (!files.length) return;
  let curTxt = attachments.filter(x => x.kind === "text").reduce((s, x) => s + getAttSize(x), 0);
  let curBin = attachments.filter(x => x.kind !== "text").reduce((s, x) => s + getAttSize(x), 0);
  const skipped = [];
  for (const f of files) {
    const isText = /^text\//.test(f.type) || /\.(py|js|ts|sh|md|txt|json|csv|html|css|pine|yaml|yml|sql|xml|log|ini|conf)$/i.test(f.name);
    if (isText) {
      if (curTxt + f.size > getMaxTextBytes()) { skipped.push(`${f.name} (total teks > ${uploadLimits.textMb} MB)`); continue; }
      const text = await f.text();
      attachments.push({ kind: "text", name: f.name, text, size: f.size });
      curTxt += f.size;
    } else {
      if (curBin + f.size > getMaxBinBytes()) { skipped.push(`${f.name} (total lampiran > ${uploadLimits.binMb} MB)`); continue; }
      const dataUrl = await new Promise((res, rej) => {
        const r = new FileReader(); r.onload = () => res(r.result); r.onerror = rej; r.readAsDataURL(f);
      });
      const b64 = String(dataUrl).split(",")[1];
      const kind = f.type.startsWith("image/") ? "image" : "binary";
      attachments.push({ kind, name: f.name, mime: f.type || "application/octet-stream", data: b64, size: f.size });
      curBin += f.size;
    }
  }
  fileInput.value = "";
  renderFileTray();
  if (skipped.length) {
    alert("Sebagian file dilewati agar aman untuk RAM/API:\n- " + skipped.join("\n- "));
  }
};

function esc(s) {
  return String(s).replace(/[&<>"]/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;" }[c]));
}
function inlineMd(s) {
  return s
    .replace(/`([^`]+)`/g, (_, c) => `<code>${c}</code>`)
    .replace(/(<code>[\s\S]*?<\/code>)|&lt;br\s*\/?&gt;/gi, (m, code) => code ? code : "<br>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, label, url) => {
      const cleanUrl = url.replace(/"/g, "&quot;");
      if (/^selengkapnya$/i.test(label.trim())) {
        let host = cleanUrl;
        try { host = new URL(url.replace(/&amp;/g, "&")).hostname.replace(/^www\./, ""); } catch {}
        return `<a class="cite-link" href="${cleanUrl}" target="_blank" rel="noopener noreferrer" data-url-tip="${host} — ${cleanUrl}">Selengkapnya ↗</a>`;
      }
      return `<a href="${cleanUrl}" target="_blank" rel="noopener noreferrer">${label}</a>`;
    })
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*\n]+)\*/g, "<em>$1</em>");
}
const mathStore = [];
function renderMd(raw) {
  const blocks = [];
  let text = String(raw || "").replace(/```([a-zA-Z0-9_+-]*)\r?\n([\s\S]*?)```/g, (_, lang, code) => {
    const idx = codeStore.length; const cleanLang = (lang || "text").trim();
    codeStore.push({ lang: cleanLang, code });
    const id = `@@CODE_${blocks.length}@@`;
    if (cleanLang.toLowerCase() === "mermaid") {
      blocks.push(
        `<div class="mermaid-box" data-mid="${idx}">` +
        `<div class="code-head"><span>diagram · mermaid</span>` +
        `<div class="code-actions">` +
        `<button class="mini-btn" onclick="toggleMermaid(${idx}, this)">Kode</button>` +
        `<button class="mini-btn" onclick="openViewer(${idx}, true)">Penuh</button>` +
        `<button class="mini-btn" onclick="copyCode(${idx}, this)">Salin</button>` +
        `<button class="mini-btn" onclick="dlMermaidSvg(${idx})">SVG</button>` +
        `<button class="mini-btn" onclick="dlCode(${idx})">.mmd</button>` +
        `</div></div>` +
        `<div class="mermaid-canvas"><span class="mermaid-status">Merender diagram...</span></div>` +
        `<pre class="mermaid-raw"><code>${esc(code)}</code></pre>` +
        `</div>`
      );
    } else {
      const lineCount = String(code || "").split(/\r?\n/).length;
      blocks.push(
        `<div class="code-box" data-cid="${idx}">` +
        `<div class="code-head"><span>${esc(cleanLang)}</span>` +
        `<div class="code-actions">` +
        ((cleanLang.toLowerCase() === "html" || cleanLang.toLowerCase() === "htm")
          ? `<button class="mini-btn" onclick="previewHtmlCode(${idx})">Preview</button>`
          : "") +
        `<button class="code-icon-btn" data-tip="Salin" aria-label="Salin" onclick="copyCode(${idx}, this)">${ICON_COPY}</button>` +
        `<button class="code-icon-btn" data-tip="Download" aria-label="Download" onclick="dlCode(${idx})">${ICON_DL}</button>` +
        `<button class="code-icon-btn" data-tip="Layar penuh" aria-label="Layar penuh" onclick="openViewer(${idx}, false)">${ICON_EXPAND}</button>` +
        `<button class="code-icon-btn close-code" data-tip="Ciutkan jadi file" aria-label="Ciutkan" onclick="toggleCodeCard(${idx}, true)">${ICON_CLOSE}</button>` +
        `</div></div>` +
        `<pre><code>${esc(code)}</code></pre>` +
        `<div class="code-file-card">` +
        `<div class="code-file-left">${ICON_CODE_FILE}<div><div class="code-file-name">${esc(cleanLang)}</div><div class="code-file-meta">${lineCount} baris · klik Buka untuk melihat</div></div></div>` +
        `<button class="btn-primary" style="padding:5px 14px;font-size:12px" onclick="toggleCodeCard(${idx}, false)">Buka</button>` +
        `</div>` +
        `</div>`
      );
    }
    return `\n${id}\n`;
  });
  text = text.replace(/\$\$([\s\S]+?)\$\$/g, (_, expr) => {
    const id = mathStore.length; mathStore.push({ expr: expr.trim(), display: true });
    return `@@MATH_${id}@@`;
  }).replace(/\\\[([\s\S]+?)\\\]/g, (_, expr) => {
    const id = mathStore.length; mathStore.push({ expr: expr.trim(), display: true });
    return `@@MATH_${id}@@`;
  }).replace(/\\\(([\s\S]+?)\\\)/g, (_, expr) => {
    const id = mathStore.length; mathStore.push({ expr: expr.trim(), display: false });
    return `@@MATH_${id}@@`;
  }).replace(/(^|[^\\\$])\$([^\s\$\n][^\$\n]*?[^\s\$\n]|[^\s\$\n])\$(?=[^\d]|$)/g, (m, pre, expr) => {
    if (!/[\\^_{}=+\-*/<>]/.test(expr) && !/[a-zA-Z]/.test(expr)) return m;
    if (/^\d+(?:[.,]\d+)?$/.test(expr.trim())) return m;
    const id = mathStore.length; mathStore.push({ expr: expr.trim(), display: false });
    return `${pre}@@MATH_${id}@@`;
  });
  if (window.marked && typeof window.marked.parse === "function" && window.DOMPurify && typeof window.DOMPurify.sanitize === "function") {
    try {
      const rawHtml = window.marked.parse(text, { gfm: true, breaks: true });
      let safe = window.DOMPurify.sanitize(rawHtml, {
        USE_PROFILES: { html: true },
        FORBID_TAGS: ["style", "script", "iframe", "object", "embed", "form"],
        ADD_ATTR: ["target", "rel", "data-url-tip"]
      });
      // Wrap tables for horizontal scrolling on narrow screens
      safe = safe.replace(/<table>/gi, '<div class="table-wrap"><table>').replace(/<\/table>/gi, '</table></div>');
      // Enhance links: target=_blank + Selengkapnya ↗ pill
      safe = safe.replace(/<a\s+([^>]*href=["'](https?:\/\/[^"']+)["'][^>]*)>([\s\S]*?)<\/a>/gi, (m, attrs, url, label) => {
        const cleanLabel = label.replace(/<[^>]+>/g, "").trim();
        if (/^selengkapnya$/i.test(cleanLabel)) {
          let host = url;
          try { host = new URL(url.replace(/&amp;/g, "&")).hostname.replace(/^www\./, ""); } catch {}
          return `<a class="cite-link" href="${url}" target="_blank" rel="noopener noreferrer" data-url-tip="${esc(host)} — ${url.replace(/"/g, "&quot;")}">Selengkapnya ↗</a>`;
        }
        return `<a href="${url}" target="_blank" rel="noopener noreferrer">${label}</a>`;
      });
      // Restore protected code/mermaid boxes and math nodes after sanitization
      safe = safe
        .replace(/<p>\s*@@CODE_(\d+)@@\s*<\/p>/g, (_, n) => blocks[+n] || "")
        .replace(/@@CODE_(\d+)@@/g, (_, n) => blocks[+n] || "")
        .replace(/@@MATH_(\d+)@@/g, (_, idx) => {
          const item = mathStore[+idx];
          if (!item) return "";
          return item.display
            ? `<span class="math-node math-display" data-math="${+idx}">${esc("$$" + item.expr + "$$")}</span>`
            : `<span class="math-node" data-math="${+idx}">${esc("$" + item.expr + "$")}</span>`;
        });
      return safe;
    } catch (e) {
      // Fall through to built-in regex parser
    }
  }
  const lines = esc(text).split("\n");
  let out = [], i = 0;
  while (i < lines.length) {
    const ln = lines[i];
    if (/^@@CODE_\d+@@$/.test(ln.trim())) { out.push(blocks[parseInt(ln.match(/\d+/)[0], 10)]); i++; continue; }
    if (/^---+$/.test(ln.trim())) { out.push("<hr>"); i++; continue; }
    const hm = ln.match(/^(#{1,3})\s+(.*)$/);
    if (hm) { out.push(`<h${hm[1].length}>${inlineMd(hm[2])}</h${hm[1].length}>`); i++; continue; }
    if (ln.includes("|") && i + 1 < lines.length && /^\s*\|?[\s:|-]+\|[\s:|-]*$/.test(lines[i+1])) {
      const parseRow = r => r.trim().replace(/^\||\|$/g, "").split("|").map(c => inlineMd(c.trim()));
      const head = parseRow(ln); i += 2; let rows = [];
      while (i < lines.length && lines[i].includes("|") && lines[i].trim() !== "") { rows.push(parseRow(lines[i])); i++; }
      out.push(`<div class="table-wrap"><table><thead><tr>${head.map(c=>`<th>${c}</th>`).join("")}</tr></thead><tbody>${rows.map(r=>`<tr>${r.map(c=>`<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`);
      continue;
    }
    if (/^\s*[-*]\s+/.test(ln)) {
      let items = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) { items.push(`<li>${inlineMd(lines[i].replace(/^\s*[-*]\s+/, ""))}</li>`); i++; }
      out.push(`<ul>${items.join("")}</ul>`); continue;
    }
    if (/^\s*\d+\.\s+/.test(ln)) {
      let items = [];
      while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) { items.push(`<li>${inlineMd(lines[i].replace(/^\s*\d+\.\s+/, ""))}</li>`); i++; }
      out.push(`<ol>${items.join("")}</ol>`); continue;
    }
    if (ln.trim() === "") { i++; continue; }
    out.push(`<p>${inlineMd(ln)}</p>`); i++;
  }
  return out.join("").replace(/@@MATH_(\d+)@@/g, (_, i) => {
    const item = mathStore[+i];
    if (!item) return "";
    return item.display
      ? `<span class="math-node math-display" data-math="${+i}">${esc("$$" + item.expr + "$$")}</span>`
      : `<span class="math-node" data-math="${+i}">${esc("$" + item.expr + "$")}</span>`;
  });
}

window.copyCode = async (idx, btn) => {
  const isIcon = btn.classList.contains("code-icon-btn");
  try {
    await navigator.clipboard.writeText(codeStore[idx].code);
    if (isIcon) {
      const oldTip = btn.getAttribute("data-tip") || "Salin";
      btn.classList.add("copied");
      btn.setAttribute("data-tip", "Tersalin");
      btn.innerHTML = ICON_CHECK;
      setTimeout(() => {
        btn.classList.remove("copied");
        btn.setAttribute("data-tip", oldTip);
        btn.innerHTML = ICON_COPY;
      }, 1400);
    } else {
      btn.textContent = "Tersalin";
      setTimeout(() => btn.textContent = "Salin", 1500);
    }
  } catch {
    if (!isIcon) btn.textContent = "Gagal";
  }
};
window.toggleCodeCard = (idx, collapse) => {
  const box = document.querySelector(`.code-box[data-cid="${idx}"]`);
  if (!box) return;
  box.classList.toggle("collapsed", Boolean(collapse));
  updateJumpButtons();
};

// Per-turn (command-by-command) jump anchor pills centered inside text column
const jumpUpBtn = document.getElementById("jumpUpBtn");
const jumpDownBtn = document.getElementById("jumpDownBtn");

function getTurnAnchors() {
  const userNodes = Array.from(msgsEl.querySelectorAll(".msg-user"));
  return userNodes.map((u, i) => {
    const start = Math.max(0, u.offsetTop - 16);
    const nextU = userNodes[i + 1];
    const end = nextU
      ? Math.max(start, nextU.offsetTop - 24)
      : Math.max(0, chatEl.scrollHeight - chatEl.clientHeight);
    return { start, end };
  });
}

let _lastScrollY = 0;
let _jumpHideTimer = null;
let _hoveringJump = false;

function hideJumpButtons() {
  if (_hoveringJump) return;
  jumpUpBtn.classList.remove("visible");
  jumpDownBtn.classList.remove("visible");
}

function scheduleJumpHide() {
  if (_jumpHideTimer) clearTimeout(_jumpHideTimer);
  _jumpHideTimer = setTimeout(hideJumpButtons, 1100);
}

[jumpUpBtn, jumpDownBtn].forEach(btn => {
  btn.addEventListener("mouseenter", () => {
    _hoveringJump = true;
    if (_jumpHideTimer) clearTimeout(_jumpHideTimer);
  });
  btn.addEventListener("mouseleave", () => {
    _hoveringJump = false;
    scheduleJumpHide();
  });
});

function updateJumpButtons(fromScroll = false) {
  const maxScroll = Math.max(0, chatEl.scrollHeight - chatEl.clientHeight);
  const y = chatEl.scrollTop;
  if (maxScroll < 60) {
    hideJumpButtons();
    _lastScrollY = y;
    return;
  }
  if (!fromScroll) {
    _lastScrollY = y;
    return;
  }
  const delta = y - _lastScrollY;
  _lastScrollY = y;
  if (Math.abs(delta) < 3) return;
  if (delta > 0) {
    // Scrolling down -> show ONLY ↓
    jumpUpBtn.classList.remove("visible");
    jumpDownBtn.classList.toggle("visible", y < maxScroll - 32);
  } else {
    // Scrolling up -> show ONLY ↑
    jumpDownBtn.classList.remove("visible");
    jumpUpBtn.classList.toggle("visible", y > 32);
  }
  scheduleJumpHide();
}

jumpUpBtn.onclick = () => {
  const anchors = getTurnAnchors();
  if (!anchors.length) { chatEl.scrollTo({ top: 0, behavior: "smooth" }); return; }
  const y = chatEl.scrollTop;
  // Jump to start of current command; if already near it, jump to previous command
  let target = 0;
  for (let i = anchors.length - 1; i >= 0; i--) {
    if (anchors[i].start < y - 36) {
      target = anchors[i].start;
      break;
    }
  }
  chatEl.scrollTo({ top: Math.max(0, target), behavior: "smooth" });
};

jumpDownBtn.onclick = () => {
  const maxScroll = Math.max(0, chatEl.scrollHeight - chatEl.clientHeight);
  const anchors = getTurnAnchors();
  if (!anchors.length) { chatEl.scrollTo({ top: maxScroll, behavior: "smooth" }); return; }
  const y = chatEl.scrollTop;
  // Jump to end of current command answer; if already near it, jump to next command start/end
  let target = maxScroll;
  for (let i = 0; i < anchors.length; i++) {
    if (y >= anchors[i].start - 40 && y < anchors[i].end - 36) {
      target = anchors[i].end;
      break;
    }
    if (anchors[i].start > y + 36) {
      target = anchors[i].start;
      break;
    }
  }
  chatEl.scrollTo({ top: Math.min(maxScroll, target), behavior: "smooth" });
};

chatEl.addEventListener("scroll", () => updateJumpButtons(true), { passive: true });
window.addEventListener("resize", updateJumpButtons);
window.dlCode = (idx) => {
  const extMap = { python:".py", py:".py", bash:".sh", sh:".sh", javascript:".js", js:".js", html:".html", css:".css", json:".json", pine:".pine", sql:".sql", mermaid:".mmd" };
  const item = codeStore[idx]; const ext = extMap[item.lang.toLowerCase()] || ".txt";
  const blob = new Blob([item.code], { type: "text/plain;charset=utf-8" });
  const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = `kode_${idx+1}${ext}`; a.click(); URL.revokeObjectURL(a.href);
};
window.toggleMermaid = (idx, btn) => {
  const box = btn.closest(".mermaid-box"); if (!box) return;
  const showCode = box.classList.toggle("show-code");
  btn.textContent = showCode ? "Diagram" : "Kode";
};
window.dlMermaidSvg = (idx) => {
  const box = document.querySelector(`.mermaid-box[data-mid="${idx}"]`);
  const svgEl = box && box.querySelector(".mermaid-canvas svg");
  if (!svgEl) { alert("Diagram belum ter-render. Gunakan tombol .mmd untuk mengunduh kode sumber."); return; }
  const blob = new Blob([svgEl.outerHTML], { type: "image/svg+xml;charset=utf-8" });
  const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = `diagram_${idx+1}.svg`; a.click(); URL.revokeObjectURL(a.href);
};

// Fullscreen viewer modal for code & diagrams
window.openViewer = (idx, isMermaid) => {
  const item = codeStore[idx]; if (!item) return;
  viewerIdx = idx;
  viewerIsSvg = false;
  if (isMermaid) {
    const box = document.querySelector(`.mermaid-box[data-mid="${idx}"]`);
    const svgEl = box && box.querySelector(".mermaid-canvas svg");
    if (svgEl && !box.classList.contains("show-code")) {
      viewerTitle.textContent = "Diagram Penuh · mermaid";
      viewerBody.innerHTML = svgEl.outerHTML;
      viewerIsSvg = true;
    } else {
      viewerTitle.textContent = "Kode · mermaid";
      viewerBody.innerHTML = `<pre><code>${esc(item.code)}</code></pre>`;
    }
  } else {
    viewerTitle.textContent = `Kode · ${item.lang}`;
    viewerBody.innerHTML = `<pre><code>${esc(item.code)}</code></pre>`;
  }
  viewerModal.classList.add("open");
  viewerModal.setAttribute("aria-hidden", "false");
};
function closeViewer() {
  viewerModal.classList.remove("open");
  viewerModal.setAttribute("aria-hidden", "true");
}
document.getElementById("viewerCloseBtn").onclick = closeViewer;
viewerModal.onclick = (e) => { if (e.target === viewerModal) closeViewer(); };
viewerCopyBtn.onclick = () => { if (viewerIdx !== null) copyCode(viewerIdx, viewerCopyBtn); };
viewerDlBtn.onclick = () => {
  if (viewerIdx === null) return;
  if (viewerIsSvg) dlMermaidSvg(viewerIdx); else dlCode(viewerIdx);
};

// Stop confirmation modal
function openStopModal() {
  stopModal.classList.add("open");
  stopModal.setAttribute("aria-hidden", "false");
}
function closeStopModal() {
  stopModal.classList.remove("open");
  stopModal.setAttribute("aria-hidden", "true");
}
document.getElementById("stopKeepBtn").onclick = closeStopModal;
document.getElementById("stopCloseX").onclick = closeStopModal;
stopModal.onclick = (e) => { if (e.target === stopModal) closeStopModal(); };
document.getElementById("stopConfirmBtn").onclick = () => {
  closeStopModal();
  if (activeAbort) activeAbort.abort();
};

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    closeStopModal();
    closeViewer();
    closeCloudModal();
    toggleAttachMenu(false);
    statusModal.classList.remove("open");
    statusModal.setAttribute("aria-hidden", "true");
  }
});

let _katexLoading = null;
function loadKatex() {
  if (window.katex) return Promise.resolve(window.katex);
  if (_katexLoading) return _katexLoading;
  _katexLoading = new Promise((resolve, reject) => {
    const css = document.createElement("link");
    css.rel = "stylesheet";
    css.href = "https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css";
    document.head.appendChild(css);
    const s = document.createElement("script");
    s.src = "https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js";
    s.onload = () => resolve(window.katex);
    s.onerror = () => reject(new Error("Gagal memuat KaTeX dari CDN."));
    document.head.appendChild(s);
  });
  return _katexLoading;
}
async function renderMathIn(container) {
  const nodes = container.querySelectorAll(".math-node[data-math]");
  if (!nodes.length) return;
  let katex;
  try { katex = await loadKatex(); } catch { return; }
  nodes.forEach(el => {
    const item = mathStore[+el.getAttribute("data-math")];
    if (!item) return;
    try {
      katex.render(item.expr, el, { displayMode: !!item.display, throwOnError: false });
    } catch {}
  });
}

let _mermaidLoading = null;
function loadMermaid() {
  if (window.mermaid) return Promise.resolve(window.mermaid);
  if (_mermaidLoading) return _mermaidLoading;
  _mermaidLoading = new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.min.js";
    s.onload = () => {
      window.mermaid.initialize(getMermaidConfig());
      resolve(window.mermaid);
    };
    s.onerror = () => reject(new Error("Gagal memuat Mermaid dari CDN (offline/diblokir)."));
    document.head.appendChild(s);
  });
  return _mermaidLoading;
}
async function renderMermaidIn(container) {
  const boxes = container.querySelectorAll(".mermaid-box[data-mid]");
  if (!boxes.length) return;
  let m;
  try {
    m = await loadMermaid();
    m.initialize(getMermaidConfig());
  } catch (err) {
    boxes.forEach(box => {
      box.classList.add("show-code");
      const cv = box.querySelector(".mermaid-canvas"); if (cv) cv.innerHTML = "";
      if (!box.querySelector(".mermaid-err")) {
        const e = document.createElement("div"); e.className = "mermaid-err";
        e.textContent = err.message + " Menampilkan kode sumber.";
        box.appendChild(e);
      }
      const btn = box.querySelector(".mini-btn"); if (btn) btn.textContent = "Diagram";
    });
    return;
  }
  for (const box of boxes) {
    const idx = parseInt(box.dataset.mid, 10);
    const rawCode = (codeStore[idx] && codeStore[idx].code) || "";
    const cleanCode = stripMermaidStyles(rawCode);
    const cv = box.querySelector(".mermaid-canvas");
    const oldErr = box.querySelector(".mermaid-err"); if (oldErr) oldErr.remove();
    try {
      const uid = `mmd_${idx}_${Date.now()}_${Math.floor(Math.random()*1000)}`;
      const res = await m.render(uid, cleanCode);
      cv.innerHTML = res.svg;
    } catch (err) {
      box.classList.add("show-code");
      cv.innerHTML = "";
      const e = document.createElement("div"); e.className = "mermaid-err";
      e.textContent = "Sintaks diagram gagal dirender — menampilkan kode sumber.";
      box.appendChild(e);
      const btn = box.querySelector(".mini-btn"); if (btn) btn.textContent = "Diagram";
    }
  }
}

// Status API Modal
function renderStatusTable(d) {
  const wsProvs = (d.web_search && Array.isArray(d.web_search.providers)) ? d.web_search.providers : [];
  const wsActive = wsProvs.filter(p => p.active).length;
  const totalApis = (d.total_count || 0) + wsProvs.length;
  const activeApis = (d.active_count || 0) + wsActive;
  if (statusDot) statusDot.className = activeApis > 0 ? "dot-ok" : "dot-off";
  if (statusSummary) statusSummary.textContent = `${activeApis}/${totalApis} aktif`;
  if (d.web_search) {
    updateWebToggleUI(d.web_search);
    if (searchStatusBody) {
      searchStatusBody.innerHTML = (d.web_search.providers || []).map(p => {
        let badge = `<span class="badge off">KOSONG</span>`;
        if (p.active && !p.exhausted) badge = `<span class="badge ok">SIAP</span>`;
        else if (p.active && p.exhausted) badge = `<span class="badge off">HABIS</span>`;
        const extra = p.exhausted && p.retry_in_sec > 0
          ? `<div style="font-size:11px;color:var(--muted);margin-top:2px">${esc(p.reason || "limit")} · ~${Math.max(1, Math.ceil(p.retry_in_sec / 60))} mnt</div>`
          : (!p.active ? `<div style="font-size:11px;color:var(--muted);margin-top:2px">set ${esc(p.key_env)}</div>` : "");
        const used = p.n > 0 ? `${p.n}x <span style="color:var(--muted);font-size:11.5px">(last ${p.last}s)</span>` : `<span style="color:var(--muted)">0x</span>`;
        return `<tr><td><strong>${esc(p.label)}</strong></td><td>${badge}${extra}</td><td>${used}</td><td style="color:var(--muted);font-size:12.5px">${esc(p.quota_note)}</td></tr>`;
      }).join("");
    }
  }
  const orMeterBox = document.getElementById("orMeterBox");
  const orUsageBody = document.getElementById("orUsageBody");
  if (d.openrouter_usage && orMeterBox && orUsageBody) {
    const m = d.openrouter_usage.meter || {};
    if (!m.configured) {
      orMeterBox.textContent = "OPENROUTER_API_KEY belum diset di ~/.bashrc.";
    } else if (m.error) {
      orMeterBox.textContent = `Gagal cek saldo OpenRouter: ${m.error}`;
    } else {
      const limTxt = m.limit !== null && m.limit !== undefined
        ? ` · Sisa limit key: <b>$${Number(m.limit_remaining ?? (m.limit - m.usage)).toFixed(4)}</b> / $${Number(m.limit).toFixed(2)}`
        : "";
      orMeterBox.innerHTML =
        `<div>Terpakai total key: <b>$${Number(m.usage || 0).toFixed(4)}</b>${limTxt}</div>` +
        `<div style="font-size:11.5px;color:var(--muted);margin-top:3px">Harian: $${Number(m.usage_daily || 0).toFixed(4)} · Mingguan: $${Number(m.usage_weekly || 0).toFixed(4)} · Bulanan: $${Number(m.usage_monthly || 0).toFixed(4)}${m.is_free_tier ? " · Tier Gratis" : ""}</div>`;
    }
    const rows = d.openrouter_usage.models || [];
    if (!rows.length) {
      orUsageBody.innerHTML = `<tr><td colspan="4" style="color:var(--muted)">Belum ada pemakaian OpenRouter di sesi ini.</td></tr>`;
    } else {
      orUsageBody.innerHTML = rows.map(r => {
        const costTxt = r.cost > 0 ? `$${r.cost.toFixed(5)}` : "Free / $0";
        return `<tr><td><span class="model-tag">${esc(r.model)}</span></td><td>${r.n}x</td><td style="font-variant-numeric:tabular-nums">${r.in_tok.toLocaleString("id-ID")} / ${r.out_tok.toLocaleString("id-ID")}</td><td style="font-variant-numeric:tabular-nums">${r.tot_tok.toLocaleString("id-ID")} · <span style="color:var(--muted)">${costTxt}</span></td></tr>`;
      }).join("");
    }
  }
    statusTableBody.innerHTML = d.providers.map(p => {
    const badge = `<span class="badge ${p.active ? "ok" : "off"}">${p.active ? "AKTIF" : "KOSONG"}</span>`;
    const lat = p.n > 0 && p.avg !== null
      ? `${p.avg.toFixed(1)}s <span style="color:var(--muted);font-size:11.5px">(last ${p.last.toFixed(1)}s · ${p.n}x)</span>`
      : `<span style="color:var(--muted)">belum diukur</span>`;
    const chatM = p.chat_models.map(m => `<span class="model-tag">${esc(m)}</span>`).join("");
    const codeM = p.code_models.map(m => `<span class="model-tag">${esc(m)}</span>`).join("");
    return `<tr>` +
      `<td><strong>${esc(p.name)}</strong></td>` +
      `<td>${badge}</td>` +
      `<td><div style="font-size:11px;color:var(--muted)">Chat:</div>${chatM}<div style="font-size:11px;color:var(--muted);margin-top:4px">Code:</div>${codeM}</td>` +
      `<td>${lat}</td>` +
      `<td>${esc(p.quota)}</td>` +
      `<td style="color:var(--muted);font-size:12.5px">${esc(p.reset)}</td>` +
      `</tr>`;
  }).join("");
}
async function refreshStatus(live = false) {
  try {
    const r = await fetch(live ? "/api/status?live=1" : "/api/status");
    const d = await r.json();
    renderStatusTable(d);
  } catch {
    statusSummary.textContent = "offline";
  }
}
document.getElementById("openStatusFromSettings").onclick = () => {
  closeSettingsModal();
  statusModal.classList.add("open");
  statusModal.setAttribute("aria-hidden", "false");
  refreshStatus(false);
};
document.getElementById("closeStatusBtn").onclick = () => {
  statusModal.classList.remove("open");
  statusModal.setAttribute("aria-hidden", "true");
};
document.getElementById("refreshStatusBtn").onclick = () => {
  statusTableBody.innerHTML = `<tr><td colspan="6" style="color:var(--muted)">Mengecek kuota terbaru...</td></tr>`;
  refreshStatus(true);
};
statusModal.onclick = (e) => {
  if (e.target === statusModal) {
    statusModal.classList.remove("open");
    statusModal.setAttribute("aria-hidden", "true");
  }
};

inputEl.oninput = () => { inputEl.style.height = "auto"; inputEl.style.height = Math.min(inputEl.scrollHeight, 180) + "px"; };
if (window.visualViewport) {
  let _vvH = window.visualViewport.height;
  window.visualViewport.addEventListener("resize", () => {
    const vv = window.visualViewport;
    const isZoomed = (vv.scale || 1) > 1.02;
    const curH = vv.height;
    if (window.innerWidth <= 720 && !isZoomed) {
      document.body.style.height = curH + "px";
      if (curH < _vvH - 80 && document.activeElement === inputEl) {
        setTimeout(() => { chatEl.scrollTo({ top: chatEl.scrollHeight, behavior: "smooth" }); }, 60);
      }
    } else {
      document.body.style.height = "";
    }
    if (!isZoomed) _vvH = curH;
  });
}
inputEl.addEventListener("focus", () => {
  if (window.innerWidth <= 720) {
    setTimeout(() => { chatEl.scrollTo({ top: chatEl.scrollHeight, behavior: "smooth" }); }, 160);
  }
});
inputEl.onkeydown = (e) => {
  const sp = document.getElementById("slashPop");
  if (sp && sp.classList.contains("open") && slashMatches.length) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      slashActiveIdx = (slashActiveIdx + 1) % slashMatches.length;
      updateSlashActive();
      return;
    }
    if (e.key === "ArrowUp") {
      e.preventDefault();
      slashActiveIdx = (slashActiveIdx - 1 + slashMatches.length) % slashMatches.length;
      updateSlashActive();
      return;
    }
    if (e.key === "Tab" || (e.key === "Enter" && !e.shiftKey)) {
      e.preventDefault();
      const chosen = slashMatches[slashActiveIdx] || slashMatches[0];
      if (chosen) window.pickSlash(chosen.cmd);
      return;
    }
  }
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    if (!isSending) send();
  }
};
sendBtn.onclick = () => {
  if (isSending) openStopModal(); else send();
};

async function send() {
  const rawText = inputEl.value.trim();
  if ((!rawText && !attachments.length) || isSending) return;
  let session = getActiveSession();
  const displayTitle = rawText || (attachments.length === 1 ? attachments[0].name : `${attachments.length} file`);
  if (!session) {
    session = createSession(shortenTitle(displayTitle));
  } else if (session.items.length === 0) {
    session.title = shortenTitle(displayTitle);
    renderTabs();
  }

  let searchQuery = rawText;
  let displayMsg = rawText || (attachments.length === 1 ? `Analisis file: ${attachments[0].name}` : `Analisis ${attachments.length} file`);
  let sendContent = rawText || "Analisis semua lampiran ini dengan ringkas dan jelas.";
  if (rawText.startsWith("/")) {
    const spIdx = rawText.indexOf(" ");
    const cmdKey = (spIdx === -1 ? rawText.slice(1) : rawText.slice(1, spIdx)).toLowerCase();
    const argText = spIdx === -1 ? "" : rawText.slice(spIdx + 1).trim();
    const sk = skillsState.find(x => x.cmd === cmdKey);
    if (sk) {
      if (sk.focus) setFocus(sk.focus, false);
      if (["chat", "code"].includes(routeSel.value) && sk.route && Array.from(routeSel.options).some(o => o.value === sk.route)) { routeSel.value = sk.route; updateRouteUI(); }
      if (sk.useWeb && webAvailable) { webEnabled = true; updateWebToggleUI(null); }
      sendContent = sk.prompt.includes("{{input}}")
        ? sk.prompt.replace(/\{\{input\}\}/g, argText || "(gunakan konteks lampiran / pertanyaan umum)")
        : (argText ? `${sk.prompt}\n\n${argText}` : sk.prompt);
      displayMsg = `[Skill /${sk.cmd}]${argText ? " " + argText : ""}`;
      searchQuery = argText || sk.name;
    }
  }
  const _spEl = document.getElementById("slashPop"); if (_spEl) _spEl.classList.remove("open");
  const sendAtts = [];
  if (attachments.length) {
    const badges = attachments.map(a => `[${a.name}]`).join(" ");
    displayMsg = `${badges}\n${displayMsg}`;
    const textBlocks = [];
    for (const a of attachments) {
      if (a.kind === "text") {
        textBlocks.push(`Berikut isi file ${a.name}:\n\`\`\`\n${a.text}\n\`\`\``);
      } else {
        sendAtts.push({ kind: a.kind, name: a.name, mime: a.mime, data: a.data });
      }
    }
    if (textBlocks.length) {
      sendContent = `${textBlocks.join("\n\n")}\n\n${sendContent}`;
    }
  }

  inputEl.value = ""; inputEl.style.height = "auto";
  attachments = [];
  renderFileTray();
  executeChatRequest(session, displayMsg, sendContent, sendAtts, false, searchQuery);
}

async function executeChatRequest(session, displayMsg, sendContent, sendAtt, isRetry, searchQuery = "") {
  emptyEl.style.display = "none";
  const histIdx = session.history.length;
  if (!isRetry) {
    const userItem = { type: "user", text: displayMsg, rawText: displayMsg, histIdx };
    session.items.push(userItem);
    msgsEl.appendChild(buildUserEl(userItem, session.items.length - 1));
  }
  session.history.push({ role: "user", content: sendContent });
  session.focus = focusInput.value.trim();
  session.route = routeSel.value;

  const aDiv = document.createElement("div"); aDiv.className = "msg-ai";
  aDiv.innerHTML = `<div class="dots"><span></span><span></span><span></span></div>`;
  msgsEl.appendChild(aDiv);
  chatEl.scrollTop = chatEl.scrollHeight;

  activeAbort = new AbortController();
  setSendBtnState(true);
  const useAgent = Boolean(agentEnabled);
  statusLine.textContent = useAgent ? `Agent bekerja (maks ${agentConfig.maxSteps} langkah)...` : "Memproses...";
  const targetSessionId = session.id;
  const routeUsed = session.route;

  const _isVoiceTwoWay = Boolean(_voiceLoopActive && voiceMode === "two-way");
  const _reqPersonal = _isVoiceTwoWay
    ? {
        ...personalState,
        instructionsEnabled: true,
        instructions: [
          ...(Array.isArray(personalState.instructions) ? personalState.instructions : []),
          "Mode Voice 2 Arah aktif: (1) jawab singkat, padat, jelas, dan langsung ke inti dengan kalimat utuh yang mengalir natural saat didengar — hindari basa-basi, pengulangan, dan daftar bertele-tele; jika topik memang tidak bisa diringkas tanpa mengurangi kejelasan atau akurasi, tetap jelaskan secukupnya. (2) Input pengguna berasal dari suara (STT) sehingga mungkin ada kepeleset kata atau salah transkripsi fonetik — pahami dan koreksi otomatis maksud katanya sesuai konteks tanpa menegur ejaan, dan tanyakan konfirmasi singkat hanya jika maknanya benar-benar ambigu.",
        ],
      }
    : personalState;

  try {
    const res = await fetch(useAgent ? "/api/agent" : "/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      signal: activeAbort.signal,
      body: JSON.stringify({
        route: routeUsed,
        focus: session.focus,
        messages: session.history,
        attachments: Array.isArray(sendAtt) ? sendAtt : (sendAtt ? [sendAtt] : []),
        use_web: webEnabled && webAvailable,
        personal: _reqPersonal,
        search_query: searchQuery || "",
        web_range: selectedWebRange.id,
        project: getSessionProject(session),
        or_model: routeUsed === "OpenRouter" ? selectedOrModel : (selectedProvModels[routeUsed] || ""),
        max_steps: agentConfig.maxSteps,
        agent_instructions: agentConfig.instructions,
      }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || "Request gagal");
    if (data.or_latencies && typeof data.or_latencies === "object") { orLatencyMap = data.or_latencies; if (orModelMenu && orModelMenu.classList.contains("open")) renderOrModelList(); }
    const aiItem = {
      type: "ai",
      reply: data.reply,
      reasoning: data.reasoning,
      provider: data.provider,
      model: data.model,
      elapsed: data.elapsed,
      web: data.web || null,
      liquidity: data.liquidity || null,
      agent_steps: Array.isArray(data.agent_steps) ? data.agent_steps : null,
    };
    if (data.web && data.web.status) updateWebToggleUI(data.web.status);
    session.history.push({ role: "assistant", content: data.reply });
    session.items.push(aiItem);
    if (activeId === targetSessionId) {
      aDiv.innerHTML = buildAiHtml(aiItem);
      renderMermaidIn(aDiv); renderMathIn(aDiv);
      statusLine.textContent = `${data.provider} (${data.elapsed}s)`;
      if (_voiceLoopActive && voiceMode === "two-way") {
        setTimeout(() => _speakVoiceLoopReply(data.reply, aDiv), 120);
      }
    }
    persistState();
    refreshStatus(false);
  } catch (err) {
    session.history.pop();
    if (err.name === "AbortError") {
      const cItem = { type: "cancel", retryText: displayMsg, retrySend: sendContent, retryAtt: sendAtt, routeUsed };
      session.items.push(cItem);
      if (activeId === targetSessionId) {
        aDiv.innerHTML = `<div class="cancel-note">Perintah dibatalkan oleh pengguna.</div>` +
          `<div class="err-actions"><button class="mini-btn" onclick="retryLastError(false)">Kirim ulang</button></div>`;
        statusLine.textContent = "Dibatalkan";
      }
    } else {
      const eItem = { type: "err", message: err.message, retryText: displayMsg, retrySend: sendContent, retryAtt: sendAtt, routeUsed };
      session.items.push(eItem);
      if (activeId === targetSessionId) {
        aDiv.innerHTML = buildErrorCard(eItem);
        statusLine.textContent = "Error";
      }
    }
    persistState();
  } finally {
    activeAbort = null;
    closeStopModal();
    setSendBtnState(false);
    if (activeId === targetSessionId) { chatEl.scrollTop = chatEl.scrollHeight; setTimeout(updateJumpButtons, 80); }
  }
}

const settingsModal = document.getElementById("settingsModal");
const settingsModalTitle = document.getElementById("settingsModalTitle");
const settingsBackBtn = document.getElementById("settingsBackBtn");
const limitTextMbEl = document.getElementById("limitTextMb");
const limitBinMbEl = document.getElementById("limitBinMb");
const memEnabledToggle = document.getElementById("memEnabledToggle");
const instEnabledToggle = document.getElementById("instEnabledToggle");
const newMemInput = document.getElementById("newMemInput");
const newInstInput = document.getElementById("newInstInput");
const memListWrap = document.getElementById("memListWrap");
const instListWrap = document.getElementById("instListWrap");
const defaultBaseSystemText = document.getElementById("defaultBaseSystemText");
const memSummarySub = document.getElementById("memSummarySub");
const instSummarySub = document.getElementById("instSummarySub");
const uploadSummarySub = document.getElementById("uploadSummarySub");
const dataStatusMsg = document.getElementById("dataStatusMsg");
const importFileInput = document.getElementById("importFileInput");

const VIEW_TITLES = {
  setViewHome: "Pengaturan",
  setViewMemory: "Memori",
  setViewInstructions: "Petunjuk untuk AI Hub",
  setViewApps: "Aplikasi Terhubung",
  setViewAgent: "Mode Agent",
  setViewUpload: "Batas Upload",
  setViewVoice: "Suara & Mikrofon",
  setViewData: "Impor & Ekspor Ingatan",
};

function showSettingsView(viewId) {
  document.querySelectorAll(".set-view").forEach(el => el.classList.toggle("active", el.id === viewId));
  settingsModalTitle.textContent = VIEW_TITLES[viewId] || "Pengaturan";
  settingsBackBtn.style.display = viewId === "setViewHome" ? "none" : "inline-flex";
  if (viewId === "setViewHome") updateSettingsSummaries();
  if (viewId === "setViewMemory") renderMemoryList();
  if (viewId === "setViewInstructions") renderInstructionList();
  if (viewId === "setViewAgent") {
    document.getElementById("agentMaxStepsInput").value = agentConfig.maxSteps;
    document.getElementById("agentCustomInstInput").value = agentConfig.instructions || "";
    document.getElementById("agentSaveMsg").textContent = "";
  }
  if (viewId === "setViewUpload") {
    limitTextMbEl.value = uploadLimits.textMb;
    limitBinMbEl.value = uploadLimits.binMb;
  }
  if (viewId === "setViewVoice") {
    const vr = document.getElementById("voiceVolumeRange");
    const vv = document.getElementById("voiceVolumeVal");
    const vi = document.getElementById("voiceIdleSecInput");
    const vt = document.getElementById("voiceTtsStatus");
    const vm = document.getElementById("voiceSaveMsg");
    const vSp = document.getElementById("voiceSpeedOffsetInput");
    const vSpEff = document.getElementById("voiceSpeedEffective");
    const normOff = _normalizeSpeedOffset(voiceConfig.speedOffset);
    voiceConfig.speedOffset = normOff;
    voiceConfig.provider = _getVoiceProvider();
    voiceConfig.edgeVoice = _getVoiceEdgeVoice();
    if (typeof window._syncVoiceProvider === "function") window._syncVoiceProvider(voiceConfig.provider);
    if (typeof window._syncVoiceEdgeVoice === "function") window._syncVoiceEdgeVoice(voiceConfig.edgeVoice);
    const eRow = document.getElementById("voiceEdgeVoiceRow");
    if (eRow) eRow.style.display = voiceConfig.provider === "edge" ? "" : "none";
    _refreshEdgeTtsStatus();
    if (vSp) vSp.value = normOff.toFixed(2);
    if (vSpEff) vSpEff.textContent = `+${normOff.toFixed(2)}x → ${(1 + normOff).toFixed(2)}x kecepatan asli`;
    if (vr) vr.value = voiceConfig.volume;
    if (vv) vv.textContent = `${voiceConfig.volume}%`;
    const vLo = document.getElementById("voiceLineOffsetInput");
    const vLoH = document.getElementById("voiceLineOffsetHint");
    const lo = _normalizeLineOffset(voiceConfig.lineOffsetSec);
    voiceConfig.lineOffsetSec = lo;
    if (vLo) vLo.value = lo.toFixed(1);
    if (vLoH) vLoH.textContent = _formatLineOffsetHint(lo);
    if (vi) vi.value = voiceConfig.idleTimeoutSec;
    if (vt) vt.textContent = _formatVoiceStatusText();
    if (vm) vm.textContent = "";
  }
  if (viewId === "setViewData") dataStatusMsg.textContent = "";
}

function updateSettingsSummaries() {
  const mLen = (personalState.memories || []).length;
  memSummarySub.textContent = personalState.memoryEnabled
    ? (mLen ? `${mLen} catatan aktif` : "Aktif · belum ada catatan")
    : `Nonaktif (${mLen} tersimpan)`;
  const iLen = (personalState.instructions || []).length;
  instSummarySub.textContent = personalState.instructionsEnabled
    ? (iLen ? `Default + ${iLen} aturan kustom` : "Hanya petunjuk bawaan (default)")
    : `Kustom nonaktif · hanya default`;
  uploadSummarySub.textContent = `${uploadLimits.textMb} MB teks/kode · ${uploadLimits.binMb} MB gambar/PDF`;
  const vSub = document.getElementById("voiceSummarySub");
  const _pCur = _getVoiceProvider();
  const _pLabel = _pCur === "edge" ? `Edge TTS (${_edgeVoiceShortLabel()})` : (_pCur === "browser" ? "Browser Lokal" : "Google Translate");
  if (vSub) vSub.textContent = `${_pLabel} · ${_getVoicePlaybackRate()}x · vol ${voiceConfig.volume}% · ${voiceConfig.idleTimeoutSec} dtk`;
  const agSub = document.getElementById("agentSummarySub");
  if (agSub) agSub.textContent = `Default ${agentConfig.maxSteps} langkah · ${(agentConfig.instructions || "").trim() ? "instruksi kustom aktif" : "aturan ReAct standar"}`;
}

function renderMemoryList() {
  memEnabledToggle.checked = !!personalState.memoryEnabled;
  const list = personalState.memories || [];
  if (!list.length) {
    memListWrap.innerHTML = `<div style="font-size:12px;color:var(--muted);padding:6px 2px">Belum ada catatan memori tersimpan.</div>`;
    return;
  }
  memListWrap.innerHTML = list.map((txt, idx) =>
    `<div class="set-list-item"><div class="set-list-text">${esc(txt)}</div><button type="button" class="mini-btn" onclick="delMemory(${idx})">Hapus</button></div>`
  ).join("");
}

function renderInstructionList() {
  instEnabledToggle.checked = !!personalState.instructionsEnabled;
  const activeBase = (personalState.baseOverride || "").trim() || serverBaseSystem || "Memuat petunjuk default...";
  defaultBaseSystemText.textContent = activeBase;
  const bBadge = document.getElementById("baseStatusBadge");
  if (bBadge) bBadge.textContent = (personalState.baseOverride || "").trim() ? "DIUBAH" : "BAWAAN";
  const list = personalState.instructions || [];
  if (!list.length) {
    instListWrap.innerHTML = `<div style="font-size:12px;color:var(--muted);padding:6px 2px">Belum ada petunjuk kustom tambahan.</div>`;
    return;
  }
  instListWrap.innerHTML = list.map((txt, idx) =>
    `<div class="set-list-item"><div class="set-list-text">${esc(txt)}</div><button type="button" class="mini-btn" onclick="delInstruction(${idx})">Hapus</button></div>`
  ).join("");
}

window.delMemory = (idx) => {
  personalState.memories.splice(idx, 1);
  persistState(); renderMemoryList(); updateSettingsSummaries();
};
window.delInstruction = (idx) => {
  personalState.instructions.splice(idx, 1);
  persistState(); renderInstructionList(); updateSettingsSummaries();
};

function openSettingsModal() {
  showSettingsView("setViewHome");
  settingsModal.classList.add("open");
  settingsModal.setAttribute("aria-hidden", "false");
}
function closeSettingsModal() {
  settingsModal.classList.remove("open");
  settingsModal.setAttribute("aria-hidden", "true");
}

document.getElementById("openSettingsBtn").onclick = () => {
  if (window.innerWidth <= 720) {
    document.body.classList.remove("side-open");
    const side = document.querySelector("aside"); if (side) side.classList.add("collapsed");
  }
  openSettingsModal();
};
document.getElementById("closeSettingsBtn").onclick = closeSettingsModal;
settingsBackBtn.onclick = () => showSettingsView("setViewHome");
document.querySelectorAll(".set-item[data-go]").forEach(btn => {
  btn.onclick = () => showSettingsView(btn.getAttribute("data-go"));
});

memEnabledToggle.onchange = () => { personalState.memoryEnabled = memEnabledToggle.checked; persistState(); updateSettingsSummaries(); };
document.getElementById("addMemBtn").onclick = () => {
  const v = newMemInput.value.trim(); if (!v) return;
  personalState.memories.push(v); newMemInput.value = "";
  persistState(); renderMemoryList(); updateSettingsSummaries();
};
document.getElementById("clearMemBtn").onclick = () => {
  if (!personalState.memories.length) return;
  if (!confirm("Hapus semua catatan memori?")) return;
  personalState.memories = []; persistState(); renderMemoryList(); updateSettingsSummaries();
};

instEnabledToggle.onchange = () => { personalState.instructionsEnabled = instEnabledToggle.checked; persistState(); updateSettingsSummaries(); };
const editBaseWrap = document.getElementById("editBaseWrap");
const editBaseInput = document.getElementById("editBaseInput");
document.getElementById("editBaseBtn").onclick = () => {
  editBaseInput.value = (personalState.baseOverride || "").trim() || serverBaseSystem || "";
  defaultBaseSystemText.style.display = "none";
  editBaseWrap.style.display = "block";
  editBaseInput.focus();
};
document.getElementById("cancelBaseBtn").onclick = () => {
  editBaseWrap.style.display = "none";
  defaultBaseSystemText.style.display = "";
};
document.getElementById("saveBaseBtn").onclick = () => {
  const val = editBaseInput.value.trim();
  personalState.baseOverride = (val && val !== (serverBaseSystem || "").trim()) ? val : "";
  editBaseWrap.style.display = "none";
  defaultBaseSystemText.style.display = "";
  persistState(); renderInstructionList(); updateSettingsSummaries();
};
document.getElementById("resetBaseBtn").onclick = () => {
  if (!(personalState.baseOverride || "").trim()) return;
  if (!confirm("Reset petunjuk default ke setelan awal AI Hub Lokal?")) return;
  personalState.baseOverride = "";
  editBaseWrap.style.display = "none";
  defaultBaseSystemText.style.display = "";
  persistState(); renderInstructionList(); updateSettingsSummaries();
};
document.getElementById("addInstBtn").onclick = () => {
  const v = newInstInput.value.trim(); if (!v) return;
  personalState.instructions.push(v); newInstInput.value = "";
  persistState(); renderInstructionList(); updateSettingsSummaries();
};
document.getElementById("clearInstBtn").onclick = () => {
  if (!personalState.instructions.length) return;
  if (!confirm("Hapus semua petunjuk kustom? (Petunjuk bawaan default tetap aman)")) return;
  personalState.instructions = []; persistState(); renderInstructionList(); updateSettingsSummaries();
};

document.getElementById("resetSettingsBtn").onclick = () => {
  limitTextMbEl.value = DEFAULT_LIMITS.textMb;
  limitBinMbEl.value = DEFAULT_LIMITS.binMb;
};
document.getElementById("saveSettingsBtn").onclick = () => {
  let tMb = parseFloat(limitTextMbEl.value);
  let bMb = parseFloat(limitBinMbEl.value);
  if (!Number.isFinite(tMb)) tMb = DEFAULT_LIMITS.textMb;
  if (!Number.isFinite(bMb)) bMb = DEFAULT_LIMITS.binMb;
  uploadLimits.textMb = Math.max(0.5, Math.min(50, Math.round(tMb * 2) / 2));
  uploadLimits.binMb = Math.max(1, Math.min(100, Math.round(bMb)));
  persistState();
  updateSettingsSummaries();
  showSettingsView("setViewHome");
};

document.getElementById("doExportBtn").onclick = () => {
  const includeChats = document.getElementById("exportIncludeChats").checked;
  const payload = {
    app: "ai-hub-lokal",
    version: 1,
    exportedAt: new Date().toISOString(),
    personal: personalState,
    uploadLimits,
    skills: skillsState,
    projects: projectsState,
    activeProjectId,
    agentConfig,
    voiceConfig,
  };
  if (includeChats) {
    payload.sessions = serializeState().sessions;
  }
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `ai-hub-ingatan-${new Date().toISOString().slice(0,10)}.json`;
  a.click();
  URL.revokeObjectURL(a.href);
  dataStatusMsg.textContent = includeChats ? "Berhasil mengekspor ingatan + tab percakapan." : "Berhasil mengekspor ingatan & pengaturan.";
};

document.getElementById("doImportBtn").onclick = () => { importFileInput.click(); };
importFileInput.onchange = async () => {
  const f = importFileInput.files[0]; if (!f) return;
  try {
    const data = JSON.parse(await f.text());
    const mode = document.getElementById("importModeSel").value;
    if (data.personal && typeof data.personal === "object") {
      const mIn = Array.isArray(data.personal.memories) ? data.personal.memories.filter(x => typeof x === "string" && x.trim()) : [];
      const iIn = Array.isArray(data.personal.instructions) ? data.personal.instructions.filter(x => typeof x === "string" && x.trim()) : [];
      if (mode === "replace") {
        personalState = {
          memoryEnabled: data.personal.memoryEnabled !== false,
          memories: mIn,
          instructionsEnabled: data.personal.instructionsEnabled !== false,
          instructions: iIn,
        };
      } else {
        const mSet = new Set(personalState.memories); mIn.forEach(x => mSet.add(x));
        const iSet = new Set(personalState.instructions); iIn.forEach(x => iSet.add(x));
        personalState.memories = Array.from(mSet);
        personalState.instructions = Array.from(iSet);
      }
    }
    if (data.voiceConfig && typeof data.voiceConfig === "object") {
      const vp = data.voiceConfig.provider;
      const ve = data.voiceConfig.edgeVoice;
      const vs = data.voiceConfig.speedOffset;
      const vv = Number(data.voiceConfig.volume);
      const vi = Number(data.voiceConfig.idleTimeoutSec);
      const vl = data.voiceConfig.lineOffsetSec;
      if (vp === "google" || vp === "edge" || vp === "browser") voiceConfig.provider = vp;
      if (ve === "id-ID-GadisNeural" || ve === "id-ID-ArdiNeural") voiceConfig.edgeVoice = ve;
      if (vs !== undefined && Number.isFinite(Number(vs))) voiceConfig.speedOffset = _normalizeSpeedOffset(vs);
      if (Number.isFinite(vv) && vv >= 0 && vv <= 100) voiceConfig.volume = Math.round(vv);
      if (Number.isFinite(vi) && vi >= 5 && vi <= 180) voiceConfig.idleTimeoutSec = Math.round(vi);
      if (vl !== undefined && Number.isFinite(Number(vl))) voiceConfig.lineOffsetSec = _normalizeLineOffset(vl);
    }
    if (data.agentConfig && typeof data.agentConfig === "object") {
      const ms = parseInt(data.agentConfig.maxSteps, 10);
      if (Number.isFinite(ms) && ms >= 1 && ms <= 20) agentConfig.maxSteps = ms;
      if (typeof data.agentConfig.instructions === "string") agentConfig.instructions = data.agentConfig.instructions;
      if (typeof syncModeChips === "function") syncModeChips();
    }
    if (data.uploadLimits && typeof data.uploadLimits === "object") {
      const tMb = Number(data.uploadLimits.textMb);
      const bMb = Number(data.uploadLimits.binMb);
      if (Number.isFinite(tMb) && tMb >= 0.5 && tMb <= 50) uploadLimits.textMb = tMb;
      if (Number.isFinite(bMb) && bMb >= 1 && bMb <= 100) uploadLimits.binMb = bMb;
    }
    if (Array.isArray(data.skills)) {
      const sIn = data.skills.filter(s => s && s.cmd && s.prompt).map(s => ({
        cmd: String(s.cmd).toLowerCase().replace(/[^a-z0-9_-]/g, "").slice(0, 32),
        name: String(s.name || s.cmd).slice(0, 60),
        focus: String(s.focus || "").slice(0, 120),
        route: String(s.route || "").slice(0, 24),
        category: SKILL_CAT_IDS.has(s.category) ? s.category : "",
        useWeb: !!s.useWeb,
        prompt: String(s.prompt).slice(0, 4000),
      }));
      if (mode === "replace") {
        skillsState = sIn;
      } else {
        const byCmd = new Map(skillsState.map(s => [s.cmd, s]));
        sIn.forEach(s => byCmd.set(String(s.cmd).toLowerCase(), s));
        skillsState = Array.from(byCmd.values());
      }
      if (typeof updateSkillsBadge === "function") updateSkillsBadge();
    }
    if (Array.isArray(data.projects)) {
      const pIn = data.projects.filter(pr => pr && pr.id && pr.name);
      if (mode === "replace") {
        projectsState = pIn;
        activeProjectId = data.activeProjectId && projectsState.some(pr => pr.id === data.activeProjectId) ? data.activeProjectId : null;
      } else {
        const byId = new Map(projectsState.map(pr => [pr.id, pr]));
        pIn.forEach(pr => byId.set(pr.id, pr));
        projectsState = Array.from(byId.values());
      }
      if (typeof updateProjectsUI === "function") updateProjectsUI();
    }
    if (Array.isArray(data.sessions) && data.sessions.length) {
      if (mode === "replace") {
        sessions = data.sessions;
      } else {
        const ids = new Set(sessions.map(s => s.id));
        data.sessions.forEach(s => { if (!ids.has(s.id)) sessions.push(s); });
      }
      if (!activeId && sessions[0]) activeId = sessions[0].id;
      renderTabs(); renderActiveSession();
    }
    persistState(); updateSettingsSummaries();
    dataStatusMsg.textContent = `Impor selesai (${mode === "replace" ? "mengganti semua data" : "digabung dengan data lama"}).`;
  } catch (err) {
    dataStatusMsg.textContent = "File tidak valid: " + err.message;
  } finally {
    importFileInput.value = "";
  }
};

settingsModal.onclick = (e) => { if (e.target === settingsModal) closeSettingsModal(); };
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && settingsModal.classList.contains("open")) closeSettingsModal();
});
const collectionModal = document.getElementById("collectionModal");
const collectionBody = document.getElementById("collectionBody");
const collectionCountEl = document.getElementById("collectionCount");
let colFilter = "all";
let colItemsCache = [];

function collectAiArtifacts() {
  const out = [];
  const fenceRe = /```([a-zA-Z0-9_+-]*)\r?\n([\s\S]*?)```/g;
  (sessions || []).forEach(sess => {
    (sess.items || []).forEach(item => {
      if (item.type !== "ai" || !item.reply) return;
      fenceRe.lastIndex = 0;
      let m;
      while ((m = fenceRe.exec(item.reply)) !== null) {
        const lang = (m[1] || "text").trim();
        const code = m[2] || "";
        const isMermaid = lang.toLowerCase() === "mermaid";
        out.push({
          kind: isMermaid ? "diagram" : "code",
          lang,
          code,
          lines: code.split(/\r?\n/).length,
          sessionId: sess.id,
          sessionTitle: sess.title || "Percakapan",
          provider: item.provider || "",
        });
      }
    });
  });
  return out;
}

function updateCollectionBadge() {
  if (!collectionCountEl) return;
  const total = collectAiArtifacts().length;
  collectionCountEl.textContent = String(total);
}

function renderCollection() {
  colItemsCache = collectAiArtifacts();
  updateCollectionBadge();
  const filtered = colFilter === "all" ? colItemsCache : colItemsCache.filter(x => x.kind === colFilter);
  if (!filtered.length) {
    collectionBody.innerHTML = `<div style="font-size:13px;color:var(--muted);padding:18px 4px;text-align:center">Belum ada ${colFilter === "all" ? "kode atau diagram" : colFilter} yang dihasilkan AI di percakapan aktif.</div>`;
    return;
  }
  collectionBody.innerHTML = `<div class="col-grid">` + filtered.map((x, idx) => {
    const rawIdx = colItemsCache.indexOf(x);
    const preview = esc(x.code.trim().slice(0, 220));
    const title = x.kind === "diagram" ? "Diagram Mermaid" : `Kode · ${esc(x.lang)}`;
    return `<div class="col-card">` +
      `<div class="col-card-head"><div style="min-width:0"><div class="col-card-title">${title}</div><div class="col-card-meta">${x.lines} baris · ${esc(x.sessionTitle)}</div></div></div>` +
      `<div class="col-preview">${preview}</div>` +
      `<div class="col-actions">` +
        `<button type="button" class="mini-btn" onclick="openColItem(${rawIdx})">Buka</button>` +
        `<button type="button" class="mini-btn" onclick="copyColItem(${rawIdx}, this)">Salin</button>` +
        `<button type="button" class="mini-btn" onclick="dlColItem(${rawIdx})">Download</button>` +
        `<button type="button" class="mini-btn" onclick="jumpColSession('${esc(x.sessionId)}')">Ke chat</button>` +
      `</div></div>`;
  }).join("") + `</div>`;
}

window.openColItem = (rawIdx) => {
  const x = colItemsCache[rawIdx]; if (!x) return;
  const idx = codeStore.length;
  codeStore.push({ lang: x.lang, code: x.code });
  openViewer(idx, x.kind === "diagram");
};
window.copyColItem = async (rawIdx, btn) => {
  const x = colItemsCache[rawIdx]; if (!x) return;
  try {
    await navigator.clipboard.writeText(x.code);
    const old = btn.textContent; btn.textContent = "Tersalin";
    setTimeout(() => btn.textContent = old, 1200);
  } catch {}
};
window.dlColItem = (rawIdx) => {
  const x = colItemsCache[rawIdx]; if (!x) return;
  const idx = codeStore.length;
  codeStore.push({ lang: x.lang, code: x.code });
  dlCode(idx);
};
window.jumpColSession = (sid) => {
  collectionModal.classList.remove("open");
  collectionModal.setAttribute("aria-hidden", "true");
  if (typeof switchSession === "function") switchSession(sid);
};

document.getElementById("openCollectionBtn").onclick = () => {
  if (window.innerWidth <= 720) {
    document.body.classList.remove("side-open");
    const side = document.querySelector("aside"); if (side) side.classList.add("collapsed");
  }
  renderCollection();
  collectionModal.classList.add("open");
  collectionModal.setAttribute("aria-hidden", "false");
};
document.getElementById("closeCollectionBtn").onclick = () => {
  collectionModal.classList.remove("open");
  collectionModal.setAttribute("aria-hidden", "true");
};
collectionModal.onclick = (e) => {
  if (e.target === collectionModal) {
    collectionModal.classList.remove("open");
    collectionModal.setAttribute("aria-hidden", "true");
  }
};
document.querySelectorAll("[data-col-filter]").forEach(btn => {
  btn.onclick = () => {
    colFilter = btn.getAttribute("data-col-filter") || "all";
    document.querySelectorAll("[data-col-filter]").forEach(b => b.classList.toggle("active", b === btn));
    renderCollection();
  };
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && collectionModal.classList.contains("open")) {
    collectionModal.classList.remove("open");
    collectionModal.setAttribute("aria-hidden", "true");
  }
});

// Keep Koleksi badge updated when messages finish or tabs hydrate
const _origRenderTabs = typeof renderTabs === "function" ? renderTabs : null;
if (_origRenderTabs) {
  renderTabs = function() { _origRenderTabs(); updateCollectionBadge(); };
}
setInterval(updateCollectionBadge, 2500);

const skillsModal = document.getElementById("skillsModal");
const skillsModalTitle = document.getElementById("skillsModalTitle");
const skillsListView = document.getElementById("skillsListView");
const skillsFormView = document.getElementById("skillsFormView");
const skillsListWrap = document.getElementById("skillsListWrap");
const skillsCountEl = document.getElementById("skillsCount");
const slashPop = document.getElementById("slashPop");
const skBackBtn = document.getElementById("skBackBtn");
const skOpenAddBtn = document.getElementById("skOpenAddBtn");
const skCmdEl = document.getElementById("skCmd");
const skNameEl = document.getElementById("skName");
const skFocusEl = document.getElementById("skFocus");
const skRouteEl = document.getElementById("skRoute");
const skCategoryEl = document.getElementById("skCategory");
const skPromptEl = document.getElementById("skPrompt");
const skUseWebEl = document.getElementById("skUseWeb");
const skDeleteBtn = document.getElementById("skDeleteBtn");
const skResetBtn = document.getElementById("skResetBtn");
const skCancelEditBtn = document.getElementById("skCancelEditBtn");
const skSaveBtn = document.getElementById("skSaveBtn");

function _closeAllSkillDropdowns() {
  document.querySelectorAll(".sk-dd-menu.open").forEach(m => m.classList.remove("open"));
  document.querySelectorAll(".sk-dd-btn[aria-expanded='true']").forEach(b => b.setAttribute("aria-expanded", "false"));
}
function _setupSkillDropdown(wrapId, btnId, menuId, labelId, hiddenEl) {
  const wrap = document.getElementById(wrapId);
  const btn = document.getElementById(btnId);
  const menu = document.getElementById(menuId);
  const lbl = document.getElementById(labelId);
  if (!wrap || !btn || !menu || !lbl || !hiddenEl) return () => {};
  const sync = (val) => {
    const v = String(val || "");
    hiddenEl.value = v;
    let found = null;
    menu.querySelectorAll(".dd-item").forEach(it => {
      const match = (it.getAttribute("data-val") || "") === v;
      it.classList.toggle("active", match);
      if (match) found = it.textContent;
    });
    lbl.textContent = found || menu.querySelector(".dd-item")?.textContent || "";
  };
  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    const willOpen = !menu.classList.contains("open");
    _closeAllSkillDropdowns();
    if (willOpen) { menu.classList.add("open"); btn.setAttribute("aria-expanded", "true"); }
  });
  menu.querySelectorAll(".dd-item").forEach(it => {
    it.addEventListener("click", () => {
      sync(it.getAttribute("data-val") || "");
      _closeAllSkillDropdowns();
    });
  });
  return sync;
}
const _syncSkRoute = _setupSkillDropdown("skRouteDd", "skRouteBtn", "skRouteMenu", "skRouteLabel", skRouteEl);
const _syncSkCategory = _setupSkillDropdown("skCategoryDd", "skCategoryBtn", "skCategoryMenu", "skCategoryLabel", skCategoryEl);
document.addEventListener("pointerdown", (e) => {
  if (!e.target.closest(".sk-dd-wrap")) _closeAllSkillDropdowns();
});

function showSkillsView(mode, titleText) {
  _closeAllSkillDropdowns();
  const isForm = mode === "form";
  if (skillsListView) skillsListView.style.display = isForm ? "none" : "block";
  if (skillsFormView) skillsFormView.style.display = isForm ? "block" : "none";
  if (skBackBtn) skBackBtn.style.display = isForm ? "inline-flex" : "none";
  if (skOpenAddBtn) skOpenAddBtn.style.display = isForm ? "none" : "inline-flex";
  if (skillsModalTitle) skillsModalTitle.textContent = titleText || (isForm ? "Tambah Skill Baru" : "Skills & Perintah Berulang");
}
function updateSkillsBadge() {
  if (skillsCountEl) skillsCountEl.textContent = String(skillsState.length);
}
function resetSkillForm() {
  editingSkillIdx = -1;
  if (skDeleteBtn) skDeleteBtn.style.display = "none";
  if (skResetBtn) skResetBtn.style.display = "none";
  if (skSaveBtn) skSaveBtn.textContent = "Simpan Skill";
  skCmdEl.value = ""; skNameEl.value = ""; skFocusEl.value = "";
  _syncSkRoute(""); _syncSkCategory("");
  skPromptEl.value = ""; skUseWebEl.checked = false;
}
function _fillSkillForm(s) {
  skCmdEl.value = s.cmd || "";
  skNameEl.value = s.name || "";
  skFocusEl.value = s.focus || "";
  _syncSkRoute(s.route || "");
  _syncSkCategory(SKILL_CAT_IDS.has(s.category) ? s.category : "");
  skPromptEl.value = s.prompt || "";
  skUseWebEl.checked = !!s.useWeb;
}
function renderSkillsList() {
  updateSkillsBadge();
  if (!skillsState.length) {
    skillsListWrap.innerHTML = `<div style="font-size:12.5px;color:var(--muted);padding:10px 2px">Belum ada skill tersimpan.</div>`;
    return;
  }
  const groups = groupSkillsWithIndex(skillsState);
  skillsListWrap.innerHTML = groups.map(g => {
    const cards = g.items.map(({ s, origIdx }) => {
      const badges = [
        s.focus ? `<span class="status-pill">Fokus: ${esc(s.focus)}</span>` : "",
        s.route ? `<span class="status-pill">${esc(s.route)}</span>` : "",
        s.useWeb ? `<span class="badge ok">Web</span>` : "",
      ].join("");
      return `<div class="skill-card">` +
        `<div class="skill-head"><div><span class="slash-cmd">/${esc(s.cmd)}</span> · <strong>${esc(s.name)}</strong></div>` +
        `<div style="display:flex;gap:5px">` +
          `<button type="button" class="btn-primary" style="padding:4px 10px;font-size:11.5px" onclick="runSkill(${origIdx})">Pakai</button>` +
          `<button type="button" class="mini-btn" onclick="editSkill(${origIdx})">Edit</button>` +
        `</div></div>` +
        (badges ? `<div class="skill-badges">${badges}</div>` : "") +
        `<div class="skill-preview">${esc(s.prompt)}</div>` +
      `</div>`;
    }).join("");
    return `<div class="skill-group-head"><span>${esc(g.label)}</span><span class="skill-group-count">${g.items.length}</span></div>${cards}`;
  }).join("");
}
window.runSkill = (idx) => {
  const s = skillsState[idx]; if (!s) return;
  skillsModal.classList.remove("open");
  skillsModal.setAttribute("aria-hidden", "true");
  inputEl.value = `/${s.cmd} `;
  inputEl.focus();
  inputEl.dispatchEvent(new Event("input"));
};
window.editSkill = (idx) => {
  const s = skillsState[idx]; if (!s) return;
  editingSkillIdx = idx;
  _fillSkillForm(s);
  if (skDeleteBtn) skDeleteBtn.style.display = "inline-flex";
  if (skResetBtn) skResetBtn.style.display = "inline-flex";
  if (skSaveBtn) skSaveBtn.textContent = "Simpan Perubahan";
  showSkillsView("form", `Edit Skill /${s.cmd}`);
  skCmdEl.focus();
};
window.deleteSkill = (idx) => {
  const s = skillsState[idx]; if (!s) return;
  if (!confirm(`Hapus skill /${s.cmd}?`)) return;
  skillsState.splice(idx, 1);
  resetSkillForm(); persistState(); renderSkillsList();
  showSkillsView("list");
};
if (skDeleteBtn) skDeleteBtn.onclick = () => { if (editingSkillIdx >= 0) window.deleteSkill(editingSkillIdx); };
if (skResetBtn) skResetBtn.onclick = () => {
  if (editingSkillIdx < 0) return;
  const cur = skillsState[editingSkillIdx];
  if (!cur) return;
  const def = DEFAULT_SKILLS.find(d => d.cmd === cur.cmd);
  _fillSkillForm(def || cur);
  statusLine.textContent = def ? `Form /${cur.cmd} direset ke bawaan asli` : `Form /${cur.cmd} dikembalikan ke kondisi tersimpan`;
};
if (skOpenAddBtn) skOpenAddBtn.onclick = () => {
  resetSkillForm();
  showSkillsView("form", "Tambah Skill Baru");
  skCmdEl.focus();
};
if (skBackBtn) skBackBtn.onclick = () => {
  resetSkillForm();
  renderSkillsList();
  showSkillsView("list");
};
skCancelEditBtn.onclick = () => {
  resetSkillForm();
  renderSkillsList();
  showSkillsView("list");
};
skSaveBtn.onclick = () => {
  const cmd = skCmdEl.value.trim().toLowerCase().replace(/^\/+/, "").replace(/[^a-z0-9_-]/g, "").slice(0, 32);
  const prompt = skPromptEl.value.trim();
  if (!cmd || !prompt) { alert("Isi nama perintah dan template prompt terlebih dahulu."); return; }
  const item = {
    cmd,
    name: skNameEl.value.trim() || cmd,
    focus: skFocusEl.value.trim(),
    route: skRouteEl.value,
    category: skCategoryEl && SKILL_CAT_IDS.has(skCategoryEl.value) ? skCategoryEl.value : "",
    useWeb: skUseWebEl.checked,
    prompt,
  };
  if (editingSkillIdx >= 0) {
    skillsState[editingSkillIdx] = item;
  } else {
    const exist = skillsState.findIndex(x => x.cmd === cmd);
    if (exist >= 0) skillsState[exist] = item; else skillsState.push(item);
  }
  resetSkillForm(); persistState(); renderSkillsList();
  showSkillsView("list");
};
document.getElementById("openSkillsBtn").onclick = () => {
  if (window.innerWidth <= 720) {
    document.body.classList.remove("side-open");
    const side = document.querySelector("aside"); if (side) side.classList.add("collapsed");
  }
  resetSkillForm();
  renderSkillsList();
  showSkillsView("list");
  skillsModal.classList.add("open");
  skillsModal.setAttribute("aria-hidden", "false");
};
document.getElementById("closeSkillsBtn").onclick = () => {
  _closeAllSkillDropdowns();
  skillsModal.classList.remove("open");
  skillsModal.setAttribute("aria-hidden", "true");
};
skillsModal.onclick = (e) => {
  if (e.target === skillsModal) {
    _closeAllSkillDropdowns();
    skillsModal.classList.remove("open");
    skillsModal.setAttribute("aria-hidden", "true");
  }
};
function closeSlashPop() {
  slashMatches = [];
  slashActiveIdx = 0;
  slashPop.classList.remove("open");
}
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    closeSlashPop();
    closeWebRangeMenu();
    closeRouteMenu();
    closeOrModelMenu();
    if (typeof _closeVoiceModeMenu === 'function') _closeVoiceModeMenu();
    if (skillsModal.classList.contains("open")) {
      skillsModal.classList.remove("open");
      skillsModal.setAttribute("aria-hidden", "true");
    }
    const _pvM = document.getElementById("htmlPreviewModal");
    if (_pvM && _pvM.classList.contains("open")) {
      _pvM.classList.remove("open");
      _pvM.setAttribute("aria-hidden", "true");
      const _pvF = document.getElementById("htmlPreviewFrame");
      if (_pvF) _pvF.srcdoc = "";
    }
  }
});
document.addEventListener("pointerdown", (e) => {
  if (slashPop.classList.contains("open") && !slashPop.contains(e.target) && e.target !== inputEl) {
    closeSlashPop();
  }
  if (webRangeMenu && webRangeMenu.classList.contains("open") && !webRangeWrap.contains(e.target)) {
    closeWebRangeMenu();
  }
  if (routeMenu && routeMenu.classList.contains("open") && !routeWrap.contains(e.target)) {
    closeRouteMenu();
  }
  if (orModelMenu && orModelMenu.classList.contains("open") && !orModelWrap.contains(e.target)) {
    closeOrModelMenu();
  }
});

// Slash command autocomplete popover (keyboard + mouse)
let slashMatches = [];
let slashActiveIdx = 0;
function updateSlashActive() {
  slashPop.querySelectorAll(".slash-item").forEach((el, idx) => {
    const isAct = idx === slashActiveIdx;
    el.classList.toggle("active", isAct);
    if (isAct) el.scrollIntoView({ block: "nearest" });
  });
}
inputEl.addEventListener("input", () => {
  const val = inputEl.value;
  syncSkillWebFromInput(val);
  if (val.startsWith("/") && !val.includes(" ") && skillsState.length) {
    const q = val.slice(1).toLowerCase();
    const filtered = skillsState.filter(s => s.cmd.includes(q) || s.name.toLowerCase().includes(q));
    if (filtered.length) {
      const groups = groupSkillsWithIndex(filtered);
      slashMatches = [];
      let html = "";
      groups.forEach(g => {
        html += `<div class="slash-group-label">${esc(g.label)}</div>`;
        g.items.forEach(({ s }) => {
          const idx = slashMatches.length;
          slashMatches.push(s);
          html += `<button type="button" class="slash-item${idx === 0 ? " active" : ""}" onmouseenter="slashActiveIdx=${idx};updateSlashActive()" onclick="pickSlash('${esc(s.cmd)}')">` +
            `<span><span class="slash-cmd">/${esc(s.cmd)}</span> · ${esc(s.name)}</span>` +
            `<span style="font-size:11px;color:var(--muted)">${s.useWeb ? "Web" : (s.route || "Auto")}</span>` +
            `</button>`;
        });
      });
      slashActiveIdx = 0;
      slashPop.innerHTML = html;
      slashPop.classList.add("open");
      slashPop.scrollTop = 0;
      return;
    }
  }
  slashMatches = [];
  slashPop.classList.remove("open");
});
function syncSkillWebFromInput(val) {
  const m = String(val || "").match(/^\/([a-z0-9-]+)\s/i);
  if (!m) return;
  const cmd = m[1].toLowerCase();
  const sk = skillsState.find(s => s.cmd.toLowerCase() === cmd);
  if (sk && sk.useWeb && webAvailable && !webEnabled) {
    webEnabled = true;
    updateWebToggleUI(null);
  }
  // Hormati provider manual pengguna (Gemini/Groq/Zai/OpenRouter); skill hanya mengubah mode Auto/Code
  const isManualProvider = !["chat", "code"].includes(routeSel.value);
  if (!isManualProvider && sk && sk.route && Array.from(routeSel.options).some(o => o.value === sk.route)) {
    routeSel.value = sk.route;
    updateRouteUI();
  }
}
window.pickSlash = (cmd) => {
  inputEl.value = `/${cmd} `;
  syncSkillWebFromInput(inputEl.value);
  slashMatches = [];
  slashPop.classList.remove("open");
  inputEl.focus();
};

// ---- Tahap 3: Projects & Memori Terisolasi ----
const projectsModal = document.getElementById("projectsModal");
const projectsModalTitle = document.getElementById("projectsModalTitle");
const projectsListView = document.getElementById("projectsListView");
const projectsFormView = document.getElementById("projectsFormView");
const projBackBtn = document.getElementById("projBackBtn");
const projOpenAddBtn = document.getElementById("projOpenAddBtn");
const projectsCountEl = document.getElementById("projectsCount");
const projectsListEl = document.getElementById("projectsList");
const activeProjChip = document.getElementById("activeProjChip");
const activeProjName = document.getElementById("activeProjName");
const exitProjBtn = document.getElementById("exitProjBtn");
const projNameInput = document.getElementById("projNameInput");
const projFocusInput = document.getElementById("projFocusInput");
const projInstInput = document.getElementById("projInstInput");
const projMemInput = document.getElementById("projMemInput");
const projIncludeGlobal = document.getElementById("projIncludeGlobal");
const projRefsList = document.getElementById("projRefsList");
const projRefFileInput = document.getElementById("projRefFileInput");
const projDeleteBtn = document.getElementById("projDeleteBtn");
const projResetBtn = document.getElementById("projResetBtn");
const projCancelEditBtn = document.getElementById("projCancelEditBtn");
const projSaveBtn = document.getElementById("projSaveBtn");

function showProjectsView(mode, titleText) {
  const isForm = mode === "form";
  if (projectsListView) projectsListView.style.display = isForm ? "none" : "block";
  if (projectsFormView) projectsFormView.style.display = isForm ? "block" : "none";
  if (projBackBtn) projBackBtn.style.display = isForm ? "inline-flex" : "none";
  if (projOpenAddBtn) projOpenAddBtn.style.display = isForm ? "none" : "inline-flex";
  if (projectsModalTitle) projectsModalTitle.textContent = titleText || (isForm ? "Buat Project Baru" : "Projects & Memori Terisolasi");
}
function _fillProjectForm(pr) {
  projNameInput.value = pr.name || "";
  projFocusInput.value = pr.focus || "";
  projInstInput.value = pr.instructions || "";
  projMemInput.value = (pr.memories || []).join("\n");
  projIncludeGlobal.checked = !!pr.includeGlobalMemory;
  draftProjRefs = (pr.refs || []).map(r => ({ name: r.name, content: r.content }));
  renderProjDraftRefs();
}
function updateProjectsUI() {
  if (projectsCountEl) projectsCountEl.textContent = String(projectsState.length);
  const cur = getProjectById(activeProjectId);
  if (activeProjChip && activeProjName) {
    activeProjChip.classList.toggle("show", !!cur);
    activeProjName.textContent = cur ? `Project: ${cur.name}` : "";
  }
}
function resetProjectForm() {
  editingProjectId = null;
  draftProjRefs = [];
  projNameInput.value = "";
  projFocusInput.value = "";
  projInstInput.value = "";
  projMemInput.value = "";
  projIncludeGlobal.checked = false;
  if (projDeleteBtn) projDeleteBtn.style.display = "none";
  if (projResetBtn) projResetBtn.style.display = "none";
  if (projSaveBtn) projSaveBtn.textContent = "Simpan Project";
  renderProjDraftRefs();
}
function renderProjDraftRefs() {
  if (!projRefsList) return;
  if (!draftProjRefs.length) {
    projRefsList.innerHTML = `<div style="font-size:11.5px;color:var(--muted)">Belum ada file referensi.</div>`;
    return;
  }
  projRefsList.innerHTML = draftProjRefs.map((r, i) =>
    `<div class="proj-ref-item"><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(r.name)} <span style="color:var(--muted);font-size:11px">(${Math.max(1, Math.round(r.content.length/1024))} KB)</span></span>` +
    `<button type="button" class="mini-btn" onclick="removeDraftProjRef(${i})">Hapus</button></div>`
  ).join("");
}
window.removeDraftProjRef = (i) => {
  draftProjRefs.splice(i, 1);
  renderProjDraftRefs();
};
function renderProjectsList() {
  if (!projectsListEl) return;
  if (!projectsState.length) {
    projectsListEl.innerHTML = `<div style="font-size:12.5px;color:var(--muted);padding:10px 2px">Belum ada project tersimpan. Klik <strong>+ Tambah Project</strong> di kanan atas untuk membuat project pertama.</div>`;
    return;
  }
  projectsListEl.innerHTML = projectsState.map(pr => {
    const isAct = pr.id === activeProjectId;
    const chatCnt = sessions.filter(s => (s.projectId || null) === pr.id).length;
    const refCnt = Array.isArray(pr.refs) ? pr.refs.length : 0;
    const memCnt = Array.isArray(pr.memories) ? pr.memories.length : 0;
    return `<div class="proj-card${isAct ? " active" : ""}">` +
      `<div class="proj-card-head">` +
        `<div><b style="font-size:13.5px;color:var(--text)">${esc(pr.name)}</b>` +
        `<div class="proj-meta">${chatCnt} chat · ${memCnt} memori · ${refCnt} referensi${pr.includeGlobalMemory ? " · ikut global" : " · terisolasi"}</div></div>` +
        `<div style="display:flex;gap:6px;flex-wrap:wrap">` +
          `<button type="button" class="btn-primary" style="padding:4px 10px;font-size:11.5px" onclick="activateProject('${esc(pr.id)}')">${isAct ? "Aktif" : "Aktifkan"}</button>` +
          `<button type="button" class="mini-btn" onclick="editProject('${esc(pr.id)}')">Edit</button>` +
        `</div>` +
      `</div>` +
      (pr.instructions ? `<div style="font-size:12px;color:var(--muted);white-space:pre-wrap;max-height:54px;overflow:hidden">${esc(pr.instructions.slice(0, 180))}${pr.instructions.length > 180 ? "…" : ""}</div>` : "") +
    `</div>`;
  }).join("");
}
window.activateProject = (pid) => {
  activeProjectId = pid || null;
  const pr = getProjectById(activeProjectId);
  updateProjectsUI();
  const vis = getVisibleSessions();
  if (vis.length) {
    activeId = vis[0].id;
    renderActiveSession();
  } else {
    activeId = null;
    if (pr && pr.focus) setFocus(pr.focus, false);
    renderActiveSession();
  }
  renderTabs();
  renderProjectsList();
  persistState();
  projectsModal.classList.remove("open");
  projectsModal.setAttribute("aria-hidden", "true");
};
window.editProject = (pid) => {
  const pr = getProjectById(pid);
  if (!pr) return;
  editingProjectId = pr.id;
  _fillProjectForm(pr);
  if (projDeleteBtn) projDeleteBtn.style.display = "inline-flex";
  if (projResetBtn) projResetBtn.style.display = "inline-flex";
  if (projSaveBtn) projSaveBtn.textContent = "Simpan Perubahan";
  showProjectsView("form", `Edit Project: ${pr.name}`);
  projNameInput.focus();
};
window.deleteProject = (pid) => {
  const pr = getProjectById(pid);
  if (!pr) return;
  if (!confirm(`Hapus project "${pr.name}"? Tab chat di dalamnya akan dipindahkan ke chat umum.`)) return;
  projectsState = projectsState.filter(x => x.id !== pid);
  sessions.forEach(s => { if (s.projectId === pid) s.projectId = null; });
  if (activeProjectId === pid) activeProjectId = null;
  resetProjectForm();
  updateProjectsUI();
  renderTabs();
  renderProjectsList();
  showProjectsView("list");
  persistState();
};
if (projDeleteBtn) projDeleteBtn.onclick = () => { if (editingProjectId) window.deleteProject(editingProjectId); };
if (projResetBtn) projResetBtn.onclick = () => {
  if (!editingProjectId) return;
  const pr = getProjectById(editingProjectId);
  if (!pr) return;
  _fillProjectForm(pr);
  statusLine.textContent = `Form "${pr.name}" dikembalikan ke kondisi tersimpan`;
};
if (projOpenAddBtn) projOpenAddBtn.onclick = () => {
  resetProjectForm();
  showProjectsView("form", "Buat Project Baru");
  projNameInput.focus();
};
if (projBackBtn) projBackBtn.onclick = () => {
  resetProjectForm();
  renderProjectsList();
  showProjectsView("list");
};
if (exitProjBtn) {
  exitProjBtn.onclick = () => {
    activeProjectId = null;
    updateProjectsUI();
    const vis = getVisibleSessions();
    activeId = vis.length ? vis[0].id : null;
    renderTabs();
    renderActiveSession();
    persistState();
  };
}
document.getElementById("openProjectsBtn").onclick = () => {
  resetProjectForm();
  renderProjectsList();
  showProjectsView("list");
  projectsModal.classList.add("open");
  projectsModal.setAttribute("aria-hidden", "false");
};
document.getElementById("closeProjectsBtn").onclick = () => {
  projectsModal.classList.remove("open");
  projectsModal.setAttribute("aria-hidden", "true");
};
projectsModal.onclick = (e) => {
  if (e.target === projectsModal) {
    projectsModal.classList.remove("open");
    projectsModal.setAttribute("aria-hidden", "true");
  }
};
projCancelEditBtn.onclick = () => {
  resetProjectForm();
  renderProjectsList();
  showProjectsView("list");
};
document.getElementById("projRefUploadBtn").onclick = () => projRefFileInput.click();
projRefFileInput.onchange = async () => {
  const files = Array.from(projRefFileInput.files || []);
  for (const f of files) {
    if (draftProjRefs.length >= 10) { alert("Maksimal 10 file referensi per project."); break; }
    const text = (await f.text()).slice(0, 12000);
    if (text.trim()) draftProjRefs.push({ name: f.name, content: text });
  }
  projRefFileInput.value = "";
  renderProjDraftRefs();
};
document.getElementById("projSaveBtn").onclick = () => {
  const name = projNameInput.value.trim();
  if (!name) { projNameInput.focus(); return; }
  const obj = {
    id: editingProjectId || ("p" + Date.now().toString(36)),
    name: name.slice(0, 80),
    focus: projFocusInput.value.trim().slice(0, 120),
    instructions: projInstInput.value.trim().slice(0, 4000),
    memories: projMemInput.value.split(/\r?\n/).map(x => x.trim()).filter(Boolean).slice(0, 40),
    includeGlobalMemory: !!projIncludeGlobal.checked,
    refs: draftProjRefs.map(r => ({ name: r.name, content: r.content })).slice(0, 10),
  };
  if (editingProjectId) {
    const idx = projectsState.findIndex(x => x.id === editingProjectId);
    if (idx >= 0) projectsState[idx] = obj;
  } else {
    projectsState.unshift(obj);
  }
  resetProjectForm();
  updateProjectsUI();
  renderProjectsList();
  showProjectsView("list");
  persistState();
};
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && projectsModal.classList.contains("open")) {
    projectsModal.classList.remove("open");
    projectsModal.setAttribute("aria-hidden", "true");
  }
});

(function(){
  const vpEl = document.getElementById("voiceProviderInput");
  const veEl = document.getElementById("voiceEdgeVoiceInput");
  const veRow = document.getElementById("voiceEdgeVoiceRow");
  const vSp = document.getElementById("voiceSpeedOffsetInput");
  const vSpEff = document.getElementById("voiceSpeedEffective");
  const vr = document.getElementById("voiceVolumeRange");
  const vv = document.getElementById("voiceVolumeVal");
  const vi = document.getElementById("voiceIdleSecInput");
  const vLo = document.getElementById("voiceLineOffsetInput");
  const vLoH = document.getElementById("voiceLineOffsetHint");
  const vt = document.getElementById("voiceTtsStatus");
  const vm = document.getElementById("voiceSaveMsg");
  const testBtn = document.getElementById("voiceTestBtn");
  const saveBtn = document.getElementById("voiceSaveBtn");
  const resetBtn = document.getElementById("voiceResetBtn");
  const _syncVoiceProvider = _setupSkillDropdown("voiceProviderDd", "voiceProviderBtn", "voiceProviderMenu", "voiceProviderLabel", vpEl);
  window._syncVoiceProvider = _syncVoiceProvider;
  const _syncVoiceEdgeVoice = _setupSkillDropdown("voiceEdgeVoiceDd", "voiceEdgeVoiceBtn", "voiceEdgeVoiceMenu", "voiceEdgeVoiceLabel", veEl);
  window._syncVoiceEdgeVoice = _syncVoiceEdgeVoice;
  const _updateSpeedLabel = (off) => {
    const norm = _normalizeSpeedOffset(off);
    if (vSpEff) vSpEff.textContent = `+${norm.toFixed(2)}x → ${(1 + norm).toFixed(2)}x kecepatan asli`;
    return norm;
  };
  document.querySelectorAll("#voiceProviderMenu .dd-item").forEach(it => {
    it.addEventListener("click", () => {
      const raw = it.getAttribute("data-val");
      const prov = raw === "edge" ? "edge" : (raw === "browser" ? "browser" : "google");
      voiceConfig.provider = prov;
      if (veRow) veRow.style.display = prov === "edge" ? "" : "none";
      if (prov === "edge") _refreshEdgeTtsStatus();
      if (vt) vt.textContent = _formatVoiceStatusText(prov);
    });
  });
  document.querySelectorAll("#voiceEdgeVoiceMenu .dd-item").forEach(it => {
    it.addEventListener("click", () => {
      const ev = it.getAttribute("data-val") === "id-ID-ArdiNeural" ? "id-ID-ArdiNeural" : "id-ID-GadisNeural";
      voiceConfig.edgeVoice = ev;
      if (vt) vt.textContent = _formatVoiceStatusText();
    });
  });
  if (vSp) {
    const onSpeedInput = () => {
      const norm = _updateSpeedLabel(vSp.value);
      voiceConfig.speedOffset = norm;
      if (_activeTtsAudio) {
        try { _activeTtsAudio.playbackRate = _getVoicePlaybackRate(); } catch {}
      }
      if (vt) vt.textContent = _formatVoiceStatusText();
    };
    vSp.addEventListener("input", onSpeedInput);
    vSp.addEventListener("change", () => {
      const norm = _normalizeSpeedOffset(vSp.value);
      vSp.value = norm.toFixed(2);
      onSpeedInput();
    });
  }
  if (vLo) {
    const onLo = () => {
      const o = _normalizeLineOffset(vLo.value);
      voiceConfig.lineOffsetSec = o;
      if (vLoH) vLoH.textContent = _formatLineOffsetHint(o);
    };
    vLo.addEventListener("input", onLo);
    vLo.addEventListener("change", () => {
      const o = _normalizeLineOffset(vLo.value);
      vLo.value = o.toFixed(1);
      onLo();
    });
  }
  if (vr && vv) {
    vr.addEventListener("input", () => {
      const val = Math.max(0, Math.min(100, parseInt(vr.value, 10) || 0));
      vv.textContent = `${val}%`;
      voiceConfig.volume = val;
      if (_activeTtsAudio) {
        try { _activeTtsAudio.volume = Math.max(0, Math.min(1, val / 100)); } catch {}
      }
    });
  }
  if (testBtn) {
    testBtn.onclick = async () => {
      const rawProv = vpEl ? vpEl.value : "edge";
      const prov = rawProv === "edge" ? "edge" : (rawProv === "browser" ? "browser" : "google");
      voiceConfig.provider = prov;
      if (veEl) voiceConfig.edgeVoice = veEl.value === "id-ID-ArdiNeural" ? "id-ID-ArdiNeural" : "id-ID-GadisNeural";
      if (vSp) voiceConfig.speedOffset = _normalizeSpeedOffset(vSp.value);
      // Clear cooldown on manual test so user always gets a fresh attempt
      _ttsCooldownUntil.edge = 0;
      _ttsCooldownUntil.google = 0;
      _lastTtsError = "";
      const rate = _getVoicePlaybackRate();
      const info = _inspectBrowserTts();
      if (prov === "edge") await _refreshEdgeTtsStatus();
      if (vt) vt.textContent = _formatVoiceStatusText(prov);
      _stopVoiceTTS();
      if (prov === "edge") {
        const startMsg = _edgeTtsAvailable === false
          ? `edge-tts belum terpasang — otomatis mencoba Google Translate (${rate}x · vol ${voiceConfig.volume}%)...`
          : `Memutar tes Edge TTS ${_edgeVoiceShortLabel()} (${rate}x · vol ${voiceConfig.volume}%)...`;
        if (vm) { vm.style.color = _edgeTtsAvailable === false ? "var(--muted)" : "var(--ok)"; vm.textContent = startMsg; }
        _playGoogleTts(
          `Halo, tes suara AI Hub Lokal berhasil.`,
          () => {
            if (vm) {
              vm.style.color = "var(--ok)";
              vm.textContent = _edgeTtsAvailable === false
                ? "Tes selesai lewat cadangan Google Translate (edge-tts belum terpasang)."
                : `Tes suara selesai (${rate}x · vol ${voiceConfig.volume}%).`;
            }
          },
          () => {
            if (vm) {
              vm.style.color = "var(--err)";
              const reason = _lastTtsError ? ` (${_lastTtsError})` : "";
              vm.textContent = `Edge TTS & Google Translate gagal${reason}. Cek terminal aiweb atau koneksi internet.`;
            }
          },
          null,
          "edge"
        );
        return;
      }
      if (prov === "browser") {
        if (!info.voices.length) {
          if (vm) { vm.style.color = "var(--err)"; vm.textContent = "0 suara lokal tersedia di perangkat ini."; }
          return;
        }
        if (vm) { vm.style.color = "var(--ok)"; vm.textContent = `Memutar tes Browser Lokal (${rate}x · vol ${voiceConfig.volume}%)...`; }
        try {
          const u = new SpeechSynthesisUtterance("Halo, tes suara AI Hub Lokal dari browser lokal berhasil.");
          u.lang = info.best ? info.best.lang : "id-ID";
          u.rate = rate;
          u.volume = Math.max(0, Math.min(1, (Number(voiceConfig.volume) || 0) / 100));
          if (info.best) u.voice = info.best;
          u.onend = () => { if (vm) { vm.style.color = "var(--ok)"; vm.textContent = "Tes suara Browser Lokal selesai."; } };
          u.onerror = () => { if (vm) { vm.style.color = "var(--err)"; vm.textContent = "Gagal memutar suara browser lokal."; } };
          window.speechSynthesis.speak(u);
        } catch (e) {
          if (vm) { vm.style.color = "var(--err)"; vm.textContent = "Gagal tes suara: " + e.message; }
        }
        return;
      }
      _ttsCooldownUntil.google = 0;
      _ttsCooldownUntil.edge = 0;
      _lastTtsError = "";
      if (vm) { vm.style.color = "var(--ok)"; vm.textContent = `Memutar tes Google Translate TTS (${rate}x · vol ${voiceConfig.volume}%)...`; }
      _playGoogleTts(
        "Halo, tes suara AI Hub Lokal berhasil. Suara ini memakai Google Translate.",
        () => { if (vm) { vm.style.color = "var(--ok)"; vm.textContent = "Tes suara Google Translate selesai."; } },
        () => {
          if (!info.voices.length) {
            if (vm) { vm.style.color = "var(--err)"; vm.textContent = "Google TTS gagal & tidak ada suara cadangan lokal."; }
            return;
          }
          if (vm) { vm.style.color = "var(--muted)"; vm.textContent = "Google TTS gagal, mencoba cadangan TTS browser..."; }
          try {
            const u = new SpeechSynthesisUtterance("Halo, ini suara cadangan browser.");
            u.lang = info.best ? info.best.lang : "id-ID";
            u.rate = rate;
            u.volume = Math.max(0, Math.min(1, (Number(voiceConfig.volume) || 0) / 100));
            if (info.best) u.voice = info.best;
            window.speechSynthesis.speak(u);
          } catch (e) {
            if (vm) { vm.style.color = "var(--err)"; vm.textContent = "Gagal tes suara: " + e.message; }
          }
        }
      );
    };
  }
  if (saveBtn) {
    saveBtn.onclick = () => {
      const rawProv = vpEl ? vpEl.value : "google";
      const prov = rawProv === "edge" ? "edge" : (rawProv === "browser" ? "browser" : "google");
      const ev = (veEl && veEl.value === "id-ID-ArdiNeural") ? "id-ID-ArdiNeural" : "id-ID-GadisNeural";
      const off = _normalizeSpeedOffset(vSp ? vSp.value : 0.5);
      const vol = parseInt(vr ? vr.value : "100", 10);
      const sec = parseInt(vi ? vi.value : "30", 10);
      const lo = _normalizeLineOffset(vLo ? vLo.value : 0.2);
      voiceConfig.provider = prov;
      voiceConfig.edgeVoice = ev;
      voiceConfig.speedOffset = off;
      voiceConfig.volume = Number.isFinite(vol) ? Math.max(0, Math.min(100, vol)) : 100;
      voiceConfig.idleTimeoutSec = Number.isFinite(sec) ? Math.max(5, Math.min(180, sec)) : 30;
      voiceConfig.lineOffsetSec = lo;
      _syncVoiceProvider(prov);
      _syncVoiceEdgeVoice(ev);
      if (veRow) veRow.style.display = prov === "edge" ? "" : "none";
      if (vSp) vSp.value = off.toFixed(2);
      _updateSpeedLabel(off);
      if (vr) vr.value = voiceConfig.volume;
      if (vv) vv.textContent = `${voiceConfig.volume}%`;
      if (vi) vi.value = voiceConfig.idleTimeoutSec;
      if (vLo) vLo.value = lo.toFixed(1);
      if (vLoH) vLoH.textContent = _formatLineOffsetHint(lo);
      if (vt) vt.textContent = _formatVoiceStatusText(prov);
      updateSettingsSummaries();
      const provLbl = prov === "edge" ? `Edge TTS (${_edgeVoiceShortLabel()})` : (prov === "browser" ? "Browser Lokal" : "Google Translate");
      if (vm) { vm.style.color = "var(--ok)"; vm.textContent = `Tersimpan (${provLbl} · ${ _getVoicePlaybackRate() }x · vol ${voiceConfig.volume}% · ${voiceConfig.idleTimeoutSec} dtk).`; }
    };
  }
  if (resetBtn) {
    resetBtn.onclick = () => {
      voiceConfig = { provider: "edge", edgeVoice: "id-ID-GadisNeural", speedOffset: 0.5, volume: 100, idleTimeoutSec: 30, lineOffsetSec: 0.2 };
      _syncVoiceProvider("edge");
      _syncVoiceEdgeVoice("id-ID-GadisNeural");
      if (veRow) veRow.style.display = "";
      _refreshEdgeTtsStatus();
      if (vSp) vSp.value = "0.50";
      _updateSpeedLabel(0.5);
      if (vr) vr.value = 100;
      if (vv) vv.textContent = "100%";
      if (vi) vi.value = 30;
      if (vLo) vLo.value = "0.2";
      if (vLoH) vLoH.textContent = _formatLineOffsetHint(0.2);
      if (vt) vt.textContent = _formatVoiceStatusText("edge");
      updateSettingsSummaries();
      if (vm) { vm.style.color = "var(--ok)"; vm.textContent = "Direset ke default (Edge TTS Gadis · +0.50x/1.50x · vol 100% · 30 dtk)."; }
    };
  }
  if ("speechSynthesis" in window) {
    try { window.speechSynthesis.onvoiceschanged = () => { if (vt) vt.textContent = _formatVoiceStatusText(); }; } catch {}
  }
})();

updateProjectsUI();
updateSkillsBadge();
if (typeof _refreshEdgeTtsStatus === "function") _refreshEdgeTtsStatus();
initApp();

(function(){
  const saveBtn = document.getElementById("agentSaveBtn");
  const resetBtn = document.getElementById("agentResetBtn");
  const stepsEl = document.getElementById("agentMaxStepsInput");
  const instEl = document.getElementById("agentCustomInstInput");
  const msgEl = document.getElementById("agentSaveMsg");
  if (saveBtn) saveBtn.onclick = () => {
    const v = parseInt(stepsEl.value, 10);
    agentConfig.maxSteps = Number.isFinite(v) ? Math.max(1, Math.min(20, v)) : 5;
    agentConfig.instructions = (instEl.value || "").trim();
    stepsEl.value = agentConfig.maxSteps;
    if (typeof syncModeChips === "function") syncModeChips();
    if (typeof updateSettingsSummaries === "function") updateSettingsSummaries();
    msgEl.textContent = `Tersimpan (maks ${agentConfig.maxSteps} langkah).`;
  };
  if (resetBtn) resetBtn.onclick = () => {
    agentConfig = { maxSteps: 5, instructions: "" };
    stepsEl.value = 5; instEl.value = "";
    if (typeof syncModeChips === "function") syncModeChips();
    if (typeof updateSettingsSummaries === "function") updateSettingsSummaries();
    msgEl.textContent = "Direset ke default (5 langkah, aturan standar).";
  };
  if (typeof syncModeChips === "function") syncModeChips();
})();

let _activePreviewIdx = null;
function _printHtmlString(htmlStr) {
  const f = document.createElement("iframe");
  f.style.cssText = "position:fixed;right:0;bottom:0;width:0;height:0;border:0;visibility:hidden";
  f.setAttribute("sandbox", "allow-same-origin allow-modals");
  document.body.appendChild(f);
  f.onload = () => {
    try { f.contentWindow.focus(); f.contentWindow.print(); } catch {}
    setTimeout(() => f.remove(), 1200);
  };
  f.srcdoc = htmlStr;
}
function _buildThemedPreviewHtml(rawHtml) {
  const theme = rootEl.getAttribute("data-theme") === "light" ? "light" : "dark";
  const vars = theme === "light"
    ? `--bg:#f5efe4;--surface:#ece3d3;--surface-2:#e7ddcb;--border:#d0c3ad;--text:#2c241e;--muted:#6c5f52;--accent:#9f5a2c;--accent-soft:rgba(159,90,44,.12);--ok:#3e6b46;--ok-soft:rgba(62,107,70,.12);--err:#a43d32;--err-soft:rgba(164,61,50,.10);color-scheme:light;`
    : `--bg:#1b1815;--surface:#28231e;--surface-2:#322c26;--border:#3a332b;--text:#e8e0d5;--muted:#a69c90;--accent:#d8a96c;--accent-soft:rgba(216,169,108,.14);--ok:#8ab88f;--ok-soft:rgba(138,184,143,.14);--err:#e08275;--err-soft:rgba(224,130,117,.12);color-scheme:dark;`;
  const darkOverride = theme === "dark" ? `
    html, body { background: var(--bg) !important; color: var(--text) !important; }
    .container, .wrap, .wrapper, .page, .sheet, .card, .panel, main, section, article {
      background-color: transparent; color: var(--text);
    }
    svg text { fill: var(--text); }
    svg [fill="#fff"], svg [fill="#ffffff"], svg [fill="white"], svg [fill="#f8fafc"], svg [fill="#f9fafb"], svg [fill="#f3f4f6"] { fill: var(--surface) !important; }
    svg [fill="#eff6ff"], svg [fill="#dbeafe"] { fill: var(--accent-soft) !important; }
    svg [fill="#fef3c7"], svg [fill="#fffbeb"] { fill: var(--surface-2) !important; }
    svg [stroke="#3b82f6"], svg [stroke="#2563eb"], svg [stroke="#1d4ed8"] { stroke: var(--accent) !important; }
    svg [stroke="#cbd5e1"], svg [stroke="#94a3b8"], svg [stroke="#64748b"], svg [stroke="#d1d5db"], svg [stroke="#e5e7eb"], svg [stroke="#475569"], svg [stroke="#334155"] { stroke: var(--border) !important; }
    svg [fill="#0f172a"], svg [fill="#111827"], svg [fill="#1e293b"], svg [fill="#334155"], svg [fill="#1e40af"], svg [fill="#1d4ed8"], svg [fill="#92400e"] { fill: var(--text) !important; }
    svg [fill="#475569"], svg [fill="#64748b"], svg [fill="#6b7280"] { fill: var(--muted) !important; }
  ` : `
    html, body { background: var(--bg) !important; color: var(--text) !important; }
  `;
  const injectedStyle = `<style id="ai-hub-theme-sync">
    :root { ${vars} }
    * { box-sizing: border-box; }
    html, body, h1, h2, h3, h4, h5, h6, p, li, td, th, div, span, button, input, text {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif !important;
    }
    code, pre, kbd, samp {
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace !important;
    }
    body {
      margin: 0; padding: 22px;
      line-height: 1.55; word-wrap: break-word; overflow-wrap: break-word;
    }
    h1, h2, h3, h4 { color: var(--text); margin: 0 0 10px; line-height: 1.3; }
    h1, h2 { border-bottom: 1px solid var(--border); padding-bottom: 8px; margin-bottom: 14px; }
    p { margin: 0 0 10px; }
    table { width: 100%; border-collapse: collapse; margin: 12px 0; font-size: 13.5px; }
    th, td { border: 1px solid var(--border); padding: 8px 10px; text-align: left; vertical-align: top; }
    th { background: var(--surface); color: var(--text); font-weight: 600; }
    svg { max-width: 100%; height: auto; display: block; margin: 0 auto; overflow: visible; }
    ${darkOverride}
    @media (max-width: 640px) { body { padding: 14px; } }
    @media print {
      :root { --bg:#ffffff;--surface:#f4f4f5;--surface-2:#fafafa;--border:#d4d4d8;--text:#18181b;--muted:#52525b;--accent:#8a4f23;--accent-soft:#f5efe4;color-scheme:light; }
      html, body { background: #ffffff !important; color: #18181b !important; padding: 0; }
      svg text { fill: #18181b !important; }
    }
  </style>`;
  const src = String(rawHtml || "");
  const hasHtml = /<html[\s>]/i.test(src);
  if (hasHtml) {
    if (/<\/head>/i.test(src)) return src.replace(/<\/head>/i, injectedStyle + "</head>");
    return src.replace(/<html([^>]*)>/i, `<html$1><head>${injectedStyle}</head>`);
  }
  return `<!DOCTYPE html><html lang="id"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">${injectedStyle}</head><body>${src}</body></html>`;
}
window.previewHtmlCode = (idx) => {
  const item = codeStore[idx]; if (!item) return;
  _activePreviewIdx = idx;
  const modal = document.getElementById("htmlPreviewModal");
  const frame = document.getElementById("htmlPreviewFrame");
  if (!modal || !frame) return;
  frame.srcdoc = _buildThemedPreviewHtml(item.code || "");
  modal.classList.add("open");
  modal.setAttribute("aria-hidden", "false");
};
function _buildPrintHtmlWithFonts(rawHtml) {
  const printStyle = `<style id="ai-hub-print-fonts">
    @page { size: A4; margin: 14mm; }
    :root {
      --bg:#f5efe4; --surface:#ece3d3; --surface-2:#e7ddcb; --border:#d0c3ad;
      --text:#2c241e; --muted:#6c5f52; --accent:#9f5a2c; --accent-soft:rgba(159,90,44,.12);
      --ok:#3e6b46; --ok-soft:rgba(62,107,70,.12); --err:#a43d32; --err-soft:rgba(164,61,50,.10);
      color-scheme: light;
    }
    *, *::before, *::after {
      box-sizing: border-box;
      -webkit-print-color-adjust: exact !important;
      print-color-adjust: exact !important;
    }
    html, body, h1, h2, h3, h4, h5, h6, p, li, td, th, div, span, button, input, text {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif !important;
    }
    code, pre, kbd, samp {
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace !important;
    }
    html, body {
      background: var(--bg) !important;
      color: var(--text) !important;
      margin: 0; padding: 18px;
      line-height: 1.55;
      word-wrap: break-word; overflow-wrap: break-word;
    }
    h1, h2, h3, h4 { color: var(--text) !important; margin: 0 0 10px; line-height: 1.3; }
    h1, h2 { border-bottom: 1px solid var(--border); padding-bottom: 8px; margin-bottom: 14px; }
    p { margin: 0 0 10px; }
    table { width: 100%; border-collapse: collapse; margin: 12px 0; font-size: 13px; }
    th, td { border: 1px solid var(--border); padding: 8px 10px; text-align: left; vertical-align: top; }
    th { background: var(--surface) !important; color: var(--text) !important; font-weight: 600; }
    .card, .panel, .box, .node, .step, .timeline-item {
      background: var(--surface) !important;
      border-color: var(--border) !important;
      color: var(--text) !important;
    }
    svg { max-width: 100%; height: auto; display: block; margin: 0 auto; overflow: visible; }
    svg text { fill: var(--text) !important; }
    svg [fill="#fff"], svg [fill="#ffffff"], svg [fill="white"], svg [fill="#f8fafc"], svg [fill="#f9fafb"], svg [fill="#f3f4f6"] { fill: var(--surface) !important; }
    svg [fill="#eff6ff"], svg [fill="#dbeafe"] { fill: var(--accent-soft) !important; }
    svg [stroke="#3b82f6"], svg [stroke="#2563eb"], svg [stroke="#1d4ed8"] { stroke: var(--accent) !important; }
    svg [stroke="#cbd5e1"], svg [stroke="#94a3b8"], svg [stroke="#64748b"], svg [stroke="#d1d5db"], svg [stroke="#e5e7eb"] { stroke: var(--border) !important; }
    svg [fill="#0f172a"], svg [fill="#111827"], svg [fill="#1e293b"], svg [fill="#1e40af"], svg [fill="#1d4ed8"], svg [fill="#2563eb"] { fill: var(--accent) !important; }
    @media print {
      html, body { padding: 0; }
    }
  </style>`;
  const src = String(rawHtml || "");
  if (/<html[\s>]/i.test(src)) {
    if (/<\/head>/i.test(src)) return src.replace(/<\/head>/i, printStyle + "</head>");
    return src.replace(/<html([^>]*)>/i, `<html$1><head>${printStyle}</head>`);
  }
  return `<!DOCTYPE html><html lang="id"><head><meta charset="UTF-8">${printStyle}</head><body>${src}</body></html>`;
}
window.printHtmlCode = (idx) => {
  const item = codeStore[idx]; if (!item) return;
  _printHtmlString(_buildPrintHtmlWithFonts(item.code || ""));
};
(function(){
  const modal = document.getElementById("htmlPreviewModal");
  const closeBtn = document.getElementById("previewCloseBtn");
  const expBtn = document.getElementById("previewExportBtn");
  const expMenu = document.getElementById("previewExportMenu");
  const frame = document.getElementById("htmlPreviewFrame");
  const close = () => {
    _closeAllExportMenus();
    if (modal) { modal.classList.remove("open"); modal.setAttribute("aria-hidden", "true"); }
    if (frame) frame.srcdoc = "";
  };
  if (closeBtn) closeBtn.onclick = close;
  if (modal) modal.addEventListener("click", (e) => { if (e.target === modal) close(); });
  if (expBtn && expMenu) {
    expBtn.onclick = (e) => {
      e.stopPropagation();
      const willOpen = !expMenu.classList.contains("open");
      _closeAllExportMenus();
      if (willOpen) expMenu.classList.add("open");
    };
    expMenu.querySelectorAll("[data-pv-fmt]").forEach(btn => {
      btn.onclick = () => {
        _closeAllExportMenus();
        if (_activePreviewIdx == null) return;
        const item = codeStore[_activePreviewIdx];
        if (!item) return;
        const raw = item.code || "";
        const base = `preview_${_activePreviewIdx + 1}`;
        const fmt = btn.getAttribute("data-pv-fmt");
        if (fmt === "pdf") { _printHtmlString(_buildPrintHtmlWithFonts(raw)); return; }
        if (fmt === "html") { _dlBlob(_buildPrintHtmlWithFonts(raw), "text/html;charset=utf-8", `${base}.html`); return; }
        if (fmt === "doc") { _dlBlob("\ufeff" + _buildPrintHtmlWithFonts(raw), "application/msword;charset=utf-8", `${base}.doc`); return; }
        if (fmt === "txt") {
          const doc = new DOMParser().parseFromString(raw, "text/html");
          const txt = (doc.body?.innerText || doc.body?.textContent || "").trim();
          _dlBlob(txt, "text/plain;charset=utf-8", `${base}.txt`);
        }
      };
    });
  }
})();

function _closeAllExportMenus() {
  document.querySelectorAll(".export-menu.open").forEach(m => m.classList.remove("open"));
}
window.toggleExportMenu = (e, idx) => {
  e.stopPropagation();
  const menu = document.getElementById(`exportMenu_${idx}`);
  if (!menu) return;
  const willOpen = !menu.classList.contains("open");
  _closeAllExportMenus();
  if (willOpen) menu.classList.add("open");
};
document.addEventListener("pointerdown", (e) => {
  if (!e.target.closest(".export-wrap")) _closeAllExportMenus();
});

function _buildPrintableDoc(replyMd, title = "Dokumen AI Hub Lokal") {
  const bodyHtml = renderMd(replyMd || "");
  return `<!doctype html><html lang="id"><head><meta charset="utf-8"><title>${esc(title)}</title><style>` +
    `@page{size:A4;margin:18mm}` +
    `body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Inter,sans-serif;color:#1f2328;line-height:1.6;max-width:780px;margin:24px auto;padding:0 16px}` +
    `code,pre,kbd,samp{font-family:ui-monospace,SFMono-Regular,Menlo,monospace}` +
    `h1,h2,h3{margin:16px 0 8px;line-height:1.3}table{width:100%;border-collapse:collapse;margin:12px 0;font-size:13px}` +
    `th,td{border:1px solid #d0d7de;padding:7px 9px;text-align:left;vertical-align:top;word-break:normal}` +
    `th{background:#f6f8fa;font-weight:600}pre{background:#f6f8fa;border:1px solid #d0d7de;border-radius:6px;padding:10px;overflow-x:auto;font-size:12px}` +
    `blockquote{border-left:3px solid #8c6d46;margin:10px 0;padding:4px 12px;color:#57606a;background:#faf8f5}` +
    `code{background:#f6f8fa;padding:1px 4px;border-radius:4px;font-size:0.92em}` +
    `.code-head,.code-file-card{display:none}` +
    `@media print{body{margin:0;padding:0;max-width:none}}` +
    `</style></head><body>${bodyHtml}</body></html>`;
}
function _extractCsvFromMd(md) {
  const lines = String(md || "").split(/\r?\n/);
  const out = [];
  for (let i = 0; i < lines.length; i++) {
    if (lines[i].includes("|") && i + 1 < lines.length && /^\s*\|?[\s:|\-]+\|[\s:|\-]*$/.test(lines[i + 1])) {
      const parse = r => r.trim().replace(/^\||\|$/g, "").split("|").map(c => `"${c.trim().replace(/"/g, '""')}"`).join(",");
      out.push(parse(lines[i]));
      i += 2;
      while (i < lines.length && lines[i].includes("|") && lines[i].trim() !== "") { out.push(parse(lines[i])); i++; }
      break;
    }
  }
  return out.join("\n");
}
function _dlBlob(content, mime, filename) {
  const blob = new Blob([content], { type: mime });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 500);
}
window.exportAiMsg = (idx, fmt) => {
  _closeAllExportMenus();
  const item = aiStore[idx]; if (!item) return;
  const reply = item.reply || "";
  const base = `dokumen_${idx + 1}`;
  if (fmt === "pdf") { _printHtmlString(_buildPrintableDoc(reply, base)); return; }
  if (fmt === "md") { _dlBlob(reply, "text/markdown;charset=utf-8", `${base}.md`); return; }
  if (fmt === "txt") { _dlBlob(reply.replace(/[#*_`>]/g, ""), "text/plain;charset=utf-8", `${base}.txt`); return; }
  if (fmt === "html") { _dlBlob(_buildPrintableDoc(reply, base), "text/html;charset=utf-8", `${base}.html`); return; }
  if (fmt === "doc") { _dlBlob("\ufeff" + _buildPrintableDoc(reply, base), "application/msword;charset=utf-8", `${base}.doc`); return; }
  if (fmt === "csv") {
    const csv = _extractCsvFromMd(reply);
    if (!csv) { alert("Tidak ada tabel ditemukan pada jawaban ini."); return; }
    _dlBlob("\ufeff" + csv, "text/csv;charset=utf-8", `${base}.csv`);
  }
};
</script>
</body>
</html>
"""


OR_MODELS_CACHE = {"ts": 0.0, "models": []}
OR_MODEL_LATENCY = {}  # {model_id: float seconds (last measured)}
OR_USAGE_LOG = {}      # {model_id: {"n": int, "in_tok": int, "out_tok": int, "tot_tok": int, "cost": float}}
OR_KEY_CACHE = {"ts": 0.0, "data": None}
_CALL_TLS = threading.local() if "threading" in globals() else None


def _ensure_threading():
    global _CALL_TLS
    if _CALL_TLS is None:
        import threading as _th
        _CALL_TLS = _th.local()
    return _CALL_TLS


def fetch_or_key_meter(force: bool = False):
    api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        return {"configured": False, "error": "OPENROUTER_API_KEY belum diset"}
    now = time.time()
    if not force and OR_KEY_CACHE["data"] and (now - OR_KEY_CACHE["ts"] < 60):
        return OR_KEY_CACHE["data"]
    try:
        req = urllib.request.Request(
            "https://openrouter.ai/api/v1/key",
            headers={"Authorization": f"Bearer {api_key}", "User-Agent": "AI-Hub-Lokal/1.0"},
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = json.loads(resp.read().decode("utf-8", errors="replace"))
        d = raw.get("data") or {}
        out = {
            "configured": True,
            "usage": float(d.get("usage") or 0.0),
            "usage_daily": float(d.get("usage_daily") or 0.0),
            "usage_weekly": float(d.get("usage_weekly") or 0.0),
            "usage_monthly": float(d.get("usage_monthly") or 0.0),
            "limit": float(d["limit"]) if d.get("limit") is not None else None,
            "limit_remaining": float(d["limit_remaining"]) if d.get("limit_remaining") is not None else None,
            "is_free_tier": bool(d.get("is_free_tier", False)),
            "error": "",
        }
        OR_KEY_CACHE["ts"] = now
        OR_KEY_CACHE["data"] = out
        return out
    except Exception as e:
        return {"configured": True, "error": str(e)[:120]}


def build_or_usage_status(live: bool = False):
    meter = fetch_or_key_meter(force=live)
    rows = []
    for mid, st in OR_USAGE_LOG.items():
        rows.append({
            "model": mid,
            "n": st["n"],
            "in_tok": st["in_tok"],
            "out_tok": st["out_tok"],
            "tot_tok": st["tot_tok"],
            "cost": round(st["cost"], 6),
        })
    rows.sort(key=lambda r: (-r["tot_tok"], -r["n"], r["model"].lower()))
    return {"meter": meter, "models": rows}


def fetch_openrouter_models(force: bool = False):
    now = time.time()
    def _attach_lat(lst):
        out_l = []
        for it in lst:
            mid = it["id"]
            lat = OR_MODEL_LATENCY.get(mid)
            cp = dict(it)
            cp["latency"] = round(lat, 2) if lat is not None else None
            out_l.append(cp)
        out_l.sort(key=lambda x: (x["id"] != "openrouter/free", not x["free"], x["latency"] is None, x["latency"] if x["latency"] is not None else 9999.0, x["id"].lower()))
        return out_l
    if not force and OR_MODELS_CACHE["models"] and (now - OR_MODELS_CACHE["ts"] < 3600):
        return {"models": _attach_lat(OR_MODELS_CACHE["models"]), "cached": True, "latencies": OR_MODEL_LATENCY}
    fallback_ids = list(dict.fromkeys(
        PROVIDERS["OpenRouter"]["chat_models"] + PROVIDERS["OpenRouter"]["code_models"]
    ))
    fallback = [{"id": mid, "name": mid, "free": True, "ctx": 0} for mid in fallback_ids]
    try:
        req = urllib.request.Request(
            "https://openrouter.ai/api/v1/models",
            headers={"User-Agent": "AI-Hub-Lokal/1.0", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = json.loads(resp.read().decode("utf-8", errors="replace"))
        items = raw.get("data") or []
        out = []
        seen = set()
        out.append({"id": "openrouter/free", "name": "Auto Gratis (openrouter/free)", "free": True, "ctx": 0})
        seen.add("openrouter/free")
        for m in items:
            mid = str(m.get("id") or "").strip()
            if not mid or mid in seen:
                continue
            seen.add(mid)
            pr = m.get("pricing") or {}
            try:
                p_in = float(pr.get("prompt", "1") or "1")
                p_out = float(pr.get("completion", "1") or "1")
            except (ValueError, TypeError):
                p_in, p_out = 1.0, 1.0
            is_free = mid.endswith(":free") or (p_in == 0.0 and p_out == 0.0)
            out.append({
                "id": mid,
                "name": str(m.get("name") or mid).strip()[:80],
                "free": bool(is_free),
                "ctx": int(m.get("context_length") or 0),
            })
        out.sort(key=lambda x: (x["id"] != "openrouter/free", not x["free"], x["id"].lower()))
        OR_MODELS_CACHE["ts"] = now
        OR_MODELS_CACHE["models"] = out
        return {"models": _attach_lat(out), "cached": False, "latencies": OR_MODEL_LATENCY}
    except Exception:
        if OR_MODELS_CACHE["models"]:
            return {"models": OR_MODELS_CACHE["models"], "cached": True}
        return {"models": fallback, "cached": False}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _send_json(self, code: int, obj: dict):
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/" or self.path.startswith("/?"):
            raw = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        elif self.path.startswith("/api/status"):
            live = "live=1" in self.path
            self._send_json(200, build_status_payload(live=live))
        elif self.path.startswith("/api/openrouter/models"):
            force = "refresh=1" in self.path
            self._send_json(200, fetch_openrouter_models(force=force))
        elif self.path == "/api/edge_tts_status":
            cmd = _edge_tts_cmd()
            self._send_json(200, {
                "available": bool(cmd),
                "voices": [
                    {"id": "id-ID-GadisNeural", "label": "Gadis (Perempuan · Indonesia)"},
                    {"id": "id-ID-ArdiNeural", "label": "Ardi (Laki-laki · Indonesia)"},
                ],
            })
        elif self.path.startswith("/api/tts_edge"):
            cmd = _edge_tts_cmd()
            if not cmd:
                self._send_json(503, {"error": "edge-tts belum terpasang. Jalankan: pip install edge-tts"})
                return
            try:
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                q_text = (qs.get("q", [""])[0] or "").strip()[:600]
                voice = (qs.get("voice", ["id-ID-GadisNeural"])[0] or "id-ID-GadisNeural").strip()
                if voice not in ("id-ID-GadisNeural", "id-ID-ArdiNeural"):
                    voice = "id-ID-GadisNeural"
                if not q_text:
                    self._send_json(400, {"error": "Teks kosong."})
                    return
                tmp_base = "/dev/shm" if os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK) else None
                with tempfile.TemporaryDirectory(prefix="aiweb_tts_", dir=tmp_base) as td:
                    out_mp3 = os.path.join(td, "out.mp3")
                    proc = subprocess.run(
                        cmd + ["--voice", voice, "--text", q_text, "--write-media", out_mp3],
                        capture_output=True,
                        timeout=18,
                    )
                    if proc.returncode != 0 or not os.path.isfile(out_mp3):
                        err_txt = (proc.stderr.decode("utf-8", errors="ignore") or "").strip()[:180]
                        self._send_json(502, {"error": f"Edge TTS gagal: {err_txt or 'exit ' + str(proc.returncode)}"})
                        return
                    with open(out_mp3, "rb") as af:
                        audio_bytes = af.read(2 * 1024 * 1024)
                if not audio_bytes:
                    self._send_json(502, {"error": "Audio Edge TTS kosong."})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(audio_bytes)))
                self.end_headers()
                self.wfile.write(audio_bytes)
            except subprocess.TimeoutExpired:
                self._send_json(504, {"error": "Edge TTS timeout."})
            except Exception as e:
                self._send_json(502, {"error": f"Edge TTS gagal: {e}"})
        elif self.path.startswith("/api/tts"):
            try:
                parsed = urllib.parse.urlparse(self.path)
                qs = urllib.parse.parse_qs(parsed.query)
                q_text = (qs.get("q", [""])[0] or "").strip()[:200]
                tl = (qs.get("tl", ["id"])[0] or "id").strip().lower()
                if tl not in ("id", "en"):
                    tl = "id"
                if not q_text:
                    self._send_json(400, {"error": "Teks kosong."})
                    return
                tts_url = (
                    "https://translate.google.com/translate_tts?ie=UTF-8&client=tw-ob"
                    f"&tl={urllib.parse.quote(tl)}&q={urllib.parse.quote(q_text)}"
                )
                req = urllib.request.Request(
                    tts_url,
                    headers={
                        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
                        "Referer": "https://translate.google.com/",
                    },
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    audio_bytes = resp.read(512 * 1024)
                if not audio_bytes:
                    self._send_json(502, {"error": "Audio TTS kosong."})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "audio/mpeg")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(audio_bytes)))
                self.end_headers()
                self.wfile.write(audio_bytes)
            except Exception as e:
                self._send_json(502, {"error": f"Google TTS gagal: {e}"})
        elif self.path == "/api/sessions":
            self._send_json(200, SESSION_STORE)
        else:
            self._send_json(404, {"error": "Not found"})

    def do_POST(self):
        if self.path == "/api/sessions":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                if isinstance(body.get("sessions"), list):
                    SESSION_STORE["sessions"] = body["sessions"][:30]
                SESSION_STORE["activeId"] = body.get("activeId")
                if body.get("sessionSeq"):
                    SESSION_STORE["sessionSeq"] = int(body["sessionSeq"])
                if body.get("theme") in ("dark", "light"):
                    SESSION_STORE["theme"] = body["theme"]
                ul = body.get("uploadLimits")
                if isinstance(ul, dict):
                    try:
                        t_mb = max(0.5, min(50.0, float(ul.get("textMb", 2.0))))
                        b_mb = max(1.0, min(100.0, float(ul.get("binMb", 20.0))))
                        SESSION_STORE["uploadLimits"] = {"textMb": t_mb, "binMb": b_mb}
                    except Exception:
                        pass
                pers = body.get("personal")
                if isinstance(pers, dict):
                    mems = pers.get("memories") if isinstance(pers.get("memories"), list) else []
                    insts = pers.get("instructions") if isinstance(pers.get("instructions"), list) else []
                    SESSION_STORE["personal"] = {
                        "memoryEnabled": bool(pers.get("memoryEnabled", True)),
                        "memories": [str(x).strip()[:1000] for x in mems if str(x).strip()][:100],
                        "instructionsEnabled": bool(pers.get("instructionsEnabled", True)),
                        "instructions": [str(x).strip()[:2000] for x in insts if str(x).strip()][:50],
                        "baseOverride": str(pers.get("baseOverride") or "").strip()[:4000],
                    }
                sks = body.get("skills")
                if isinstance(sks, list):
                    clean_sk = []
                    for s in sks[:50]:
                        if not isinstance(s, dict):
                            continue
                        cmd = re.sub(r"[^a-z0-9_-]", "", str(s.get("cmd", "")).lower().lstrip("/"))[:32]
                        tpl = str(s.get("prompt", "")).strip()[:4000]
                        if not cmd or not tpl:
                            continue
                        clean_sk.append({
                            "cmd": cmd,
                            "name": str(s.get("name") or cmd).strip()[:60],
                            "focus": str(s.get("focus") or "").strip()[:120],
                            "route": str(s.get("route") or "").strip()[:24],
                            "useWeb": bool(s.get("useWeb", False)),
                            "prompt": tpl,
                        })
                    SESSION_STORE["skills"] = clean_sk
                self._send_json(200, {"ok": True})
            except Exception as e:
                self._send_json(400, {"error": str(e)})
            return
        if self.path == "/api/fetch_url":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                self._send_json(200, fetch_cloud_url(body.get("url", "")))
            except Exception as e:
                self._send_json(400, {"error": str(e)})
            return
        if self.path == "/api/agent":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                atts = body.get("attachments")
                if atts is None and body.get("attachment"):
                    atts = [body.get("attachment")]
                res = dispatch_agent(
                    route=body.get("route", "chat"),
                    messages=body.get("messages", []),
                    focus=body.get("focus", ""),
                    attachments=atts,
                    personal=body.get("personal"),
                    web_range=str(body.get("web_range") or ""),
                    project=body.get("project"),
                    or_model=str(body.get("or_model") or ""),
                    max_steps=int(body.get("max_steps") or 5),
                    custom_instructions=str(body.get("agent_instructions") or ""),
                )
                self._send_json(200, res)
            except Exception as e:
                self._send_json(500, {"error": str(e)})
            return
        if self.path == "/api/transcribe":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                out = transcribe_audio_groq(
                    body.get("audio_b64", ""),
                    body.get("mime_type", "audio/webm"),
                    body.get("filename", "voice.webm"),
                )
                code = 200 if "text" in out else 400
                self._send_json(code, out)
            except Exception as e:
                self._send_json(500, {"error": str(e)})
            return
        if self.path != "/api/chat":
            self._send_json(404, {"error": "Not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            atts = body.get("attachments")
            if atts is None and body.get("attachment"):
                atts = [body.get("attachment")]
            res = dispatch_chat(
                route=body.get("route", "chat"),
                messages=body.get("messages", []),
                focus=body.get("focus", ""),
                attachments=atts,
                use_web=bool(body.get("use_web", False)),
                personal=body.get("personal"),
                search_query=body.get("search_query", ""),
                web_range=str(body.get("web_range") or ""),
                project=body.get("project"),
                or_model=str(body.get("or_model") or ""),
            )
            self._send_json(200, res)
        except Exception as e:
            self._send_json(500, {"error": str(e)})


def choose_storage_mode():
    env_mode = os.getenv("AI_WEB_STORAGE", "").strip().lower()
    if env_mode in ("ram", "local"):
        return env_mode
    print("Pilih mode simpan riwayat percakapan:")
    print("  [1] RAM server (Default - tahan reload browser, bersih saat Ctrl+C, aman microSD)")
    print("  [2] LocalStorage browser (tetap ada walau server dimatikan)")
    try:
        ans = input("Pilihan [1]: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        ans = "1"
    return "local" if ans == "2" else "ram"


if __name__ == "__main__":
    STORAGE_MODE = choose_storage_mode()
    label = "RAM server (nol tulis microSD)" if STORAGE_MODE == "ram" else "LocalStorage browser"
    print(f"Mode riwayat: {label}")
    print(f"AI Hub Lokal berjalan di: http://{HOST}:{PORT}")
    print("Tekan Ctrl+C untuk berhenti.")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()