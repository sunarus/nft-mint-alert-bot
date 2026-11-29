#!/usr/bin/env python3
"""Bot alert NFT free mint / FCFS dan klaim airdrop (cek sekali jalan).

Cara pakai:
    python3 check.py            # cek lalu kirim alert Telegram bila ada yang baru
    python3 check.py --dry-run  # hanya tampilkan alert di layar, tanpa kirim apa pun

Bot ini HANYA mengirim peringatan. Bot ini TIDAK PERNAH mint, menandatangani
transaksi, mengklaim token, atau menyentuh wallet Anda. Mint dan klaim harus
Anda lakukan sendiri di browser Anda, dengan wallet Anda sendiri.

Konfigurasi lewat environment variable (lihat .env.example):
    TELEGRAM_BOT_TOKEN   token bot Telegram dari @BotFather
    TELEGRAM_CHAT_ID     id chat / grup tujuan alert
    WATCH_WALLETS        daftar alamat wallet EVM, dipisah koma
    STATE_PATH           lokasi state.json (default: state.json)
    MINTS_FILE           lokasi daftar mint kurasi (default: mints.json)

Sumber data (semua publik, tanpa API key):
    - nftcalendar.io, halaman upcoming drops (best-effort: situs ini sering
      memblokir fetch otomatis dengan Cloudflare, jadi sumber ini boleh gagal
      dan bot tetap jalan dengan sumber lain).
    - Northline Unclaimed API (gratis, tanpa key) untuk cek klaim tiap wallet.
    - mints.json, daftar mint kurasi yang Anda rawat sendiri (formatnya lihat
      mints.example.json). Ini jalur yang paling bisa diandalkan.
"""

import argparse
import html
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

# ---------------------------------------------------------------------------
# Konfigurasi
# ---------------------------------------------------------------------------

WITA = timezone(timedelta(hours=8))  # WITA = UTC+8

# Wallet default: alamat publik milik pembuat (bisa diubah lewat WATCH_WALLETS).
# Ini HANYA alamat publik untuk pengecekan read-only, bukan kunci apa pun.
DEFAULT_WALLETS = [
    "0xbb7ae3f19aafe374eecedec0d65611d445921826",  # wallet mint NFT (OpenSea defisniper)
    "0xdfaefdb83108ac53251002425fc1152d3a6b0d5e",  # wallet kedua, klaim saja
]

NFTCALENDAR_URL = "https://nftcalendar.io/upcoming-nft-drops/"
NORTHLINE_URL = "https://northline-unclaimed.northline-c86.workers.dev/v1/summary?address={address}"
TELEGRAM_URL = "https://api.telegram.org/bot{token}/sendMessage"
HTTP_TIMEOUT = 20

# Chain yang dipantau. Nama lain dipetakan ke nama kanonis di bawah.
FOCUS_CHAINS = {"Ethereum", "BNB Chain", "Base", "Robinhood Chain", "Solana"}
CHAIN_ALIASES = {
    "ethereum": "Ethereum", "eth": "Ethereum",
    "bnb": "BNB Chain", "bnb chain": "BNB Chain",
    "binance smart chain": "BNB Chain", "bsc": "BNB Chain",
    "base": "Base",
    "robinhood": "Robinhood Chain", "robinhood chain": "Robinhood Chain",
    "arbitrum": "Arbitrum",
    "solana": "Solana", "sol": "Solana",
}

# Kata kunci: mint yang mensyaratkan Binance Agent ID selalu dilewati.
# (Akun Agent ID pembuat sedang bermasalah, dan mint semacam ini tidak bisa
# diikuti dengan wallet biasa.)
AGENT_ID_KEYWORDS = (
    "agent id", "agent-id", "binance agent", ".ai agent", "agent operators",
    "soul agent", "fluffies", "triforge",
)

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


def load_config():
    """Baca konfigurasi dari environment variable."""
    wallets = os.environ.get("WATCH_WALLETS", "")
    wallet_list = [w.strip() for w in wallets.split(",") if w.strip()]
    return {
        "token": os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(),
        "chat_id": os.environ.get("TELEGRAM_CHAT_ID", "").strip(),
        "wallets": wallet_list or list(DEFAULT_WALLETS),
        "state_path": os.environ.get("STATE_PATH", "state.json"),
        "mints_file": os.environ.get("MINTS_FILE", "mints.json"),
    }


# ---------------------------------------------------------------------------
# Utilitas waktu & teks
# ---------------------------------------------------------------------------

def parse_time(value):
    """Ubah berbagai format waktu menjadi datetime (UTC). Gagal -> None."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    text = str(value).strip()
    if not text:
        return None
    candidate = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(candidate)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d", "%d %b %Y %H:%M", "%d %b %Y",
                "%b %d, %Y", "%B %d, %Y", "%d/%m/%Y %H:%M", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def fmt_wita(moment):
    """Format datetime ke WITA, contoh: Sab, 29 Nov 2026 20:00 WITA."""
    if moment is None:
        return "TBA (jam belum diumumkan)"
    hari = ["Sen", "Sel", "Rab", "Kam", "Jum", "Sab", "Min"]
    bulan = ["Jan", "Feb", "Mar", "Apr", "Mei", "Jun",
             "Jul", "Agu", "Sep", "Okt", "Nov", "Des"]
    local = moment.astimezone(WITA)
    return (f"{hari[local.weekday()]}, {local.day} {bulan[local.month - 1]} "
            f"{local.year} {local.hour:02d}:{local.minute:02d} WITA")


def short_wallet(address):
    """Persingkat alamat wallet untuk pesan, contoh: 0xbb7a…1826."""
    address = address or ""
    return f"{address[:6]}…{address[-4:]}" if len(address) > 12 else address


def normalise_chain(raw):
    """Petakan nama chain ke nama kanonis, atau None bila tidak dikenal."""
    if not raw:
        return None
    return CHAIN_ALIASES.get(str(raw).strip().lower())


def looks_free(price_text):
    """True bila teks harga menunjukkan mint gratis."""
    if price_text is None:
        return False
    text = str(price_text).strip().lower()
    if text in ("free", "gratis", "0", "0.0", "0 eth", "0.00 eth"):
        return True
    return text.startswith("free") or text.startswith("gratis")


def needs_agent_id(mint):
    """True bila mint mensyaratkan Binance Agent ID (harus dilewati).

    Frasa penegasian seperti "tidak butuh Agent ID" / "tanpa Agent ID"
    TIDAK dihitung sebagai syarat — mint seperti itu justru boleh diikuti.
    """
    blob = " ".join([
        str(mint.get("name", "")),
        str(mint.get("notes", "")),
        str(mint.get("phase", "")),
    ]).lower()
    negations = ("tidak butuh", "tidak perlu", "tanpa agent",
                 "no agent id", "not require", "tidak butuh agent",
                 "tidak membutuhkan", "tanpa binance agent")
    if any(neg in blob for neg in negations):
        return False
    return any(kw in blob for kw in AGENT_ID_KEYWORDS)


def mint_key(mint):
    """Kunci unik mint untuk state: nama + chain + link (huruf kecil)."""
    parts = [str(mint.get("name", "")).strip().lower(),
             str(mint.get("chain", "")).strip().lower(),
             str(mint.get("link", "")).strip().lower()]
    return "|".join(parts)


# ---------------------------------------------------------------------------
# State (state.json) — supaya alert hanya dikirim sekali per kejadian
# ---------------------------------------------------------------------------

def load_state(path):
    """Muat state; bila belum ada atau rusak, mulai dari state kosong."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("mints", {})
            data.setdefault("claims", {})
            return data
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        pass
    return {"version": 1, "mints": {}, "claims": {}}


def save_state(path, state):
    """Simpan state ke disk (atomic: tulis file sementara lalu ganti)."""
    target = Path(path)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    tmp.replace(target)


# ---------------------------------------------------------------------------
# Sumber 1: nftcalendar.io (best-effort — sering diblokir Cloudflare)
# ---------------------------------------------------------------------------

def fetch_nftcalendar_drops():
    """Ambil daftar upcoming drops dari nftcalendar.io.

    Mengembalikan list dict mint. Bila situs memblokir (403) atau formatnya
    berubah, kembalikan list kosong dan biarkan pemanggil mencatat warning —
    bot TIDAK boleh crash karena satu sumber gagal.
    """
    try:
        resp = requests.get(NFTCALENDAR_URL, headers={"User-Agent": USER_AGENT},
                            timeout=HTTP_TIMEOUT)
    except requests.RequestException as exc:
        print(f"[peringatan] nftcalendar.io tidak bisa dihubungi: {exc}", file=sys.stderr)
        return []
    if resp.status_code != 200:
        print(f"[peringatan] nftcalendar.io balas HTTP {resp.status_code} "
              f"(kemungkinan diblokir Cloudflare), sumber ini dilewati.",
              file=sys.stderr)
        return []

    page = resp.text
    mints = []
    # Kartu drop di halaman ini berbentuk tautan ke /nft-drop/<slug>/ dengan
    # judul, tanggal, dan harga di sekitarnya. Parser ini sengaja toleran:
    # bila markup berubah, kartu yang tidak lengkap dilewati, bukan crash.
    for match in re.finditer(
            r'href="(/nft-drop/[^"]+/?)"[^>]*>(.*?)</a>', page, re.S | re.I):
        link_path, inner = match.group(1), match.group(2)
        title = re.sub(r"<[^>]+>", " ", inner)
        title = html.unescape(re.sub(r"\s+", " ", title)).strip()
        if not title or len(title) < 3:
            continue
        # Ambil potongan HTML di sekitar kartu untuk mencari harga & tanggal.
        start = max(0, match.start() - 200)
        end = min(len(page), match.end() + 1200)
        context = re.sub(r"<[^>]+>", " ", page[start:end])
        context = html.unescape(re.sub(r"\s+", " ", context))
        price_match = re.search(
            r"(FREE|Free|gratis|0(?:\.0+)?\s*ETH|[\d.]+ ETH)", context)
        date_match = re.search(
            r"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]* "
            r"\d{1,2},? \d{4})", context, re.I)
        chain_match = re.search(
            r"\b(Ethereum|BNB Chain|Base|Robinhood Chain|Solana|Arbitrum)\b",
            context, re.I)
        mints.append({
            "name": title,
            "chain": chain_match.group(1) if chain_match else None,
            "price": price_match.group(1) if price_match else None,
            "supply": None,
            "mint_time": parse_time(date_match.group(1)) if date_match else None,
            "phase": None,
            "link": "https://nftcalendar.io" + link_path,
            "notes": "",
            "source": "nftcalendar.io",
        })

    # Buang duplikat (judul sama) dan kartu tanpa nama yang jelas.
    seen, unique = set(), []
    for mint in mints:
        key = mint["name"].lower()
        if key not in seen:
            seen.add(key)
            unique.append(mint)
    return unique


# ---------------------------------------------------------------------------
# Sumber 2: daftar mint kurasi (mints.json)
# ---------------------------------------------------------------------------

def load_curated_mints(path):
    """Muat daftar mint dari file JSON lokal. Tidak ada file = list kosong."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (json.JSONDecodeError, OSError) as exc:
        print(f"[peringatan] {path} rusak dan dilewati: {exc}", file=sys.stderr)
        return []
    if isinstance(data, dict):
        data = data.get("mints", [])
    if not isinstance(data, list):
        return []
    mints = []
    for item in data:
        if not isinstance(item, dict) or not item.get("name"):
            continue
        mints.append({
            "name": str(item["name"]).strip(),
            "chain": item.get("chain"),
            "price": item.get("price"),
            "supply": item.get("supply"),
            "mint_time": parse_time(item.get("mint_time")),
            "phase": item.get("phase"),
            "link": item.get("link", ""),
            "notes": item.get("notes", ""),
            "source": "mints.json",
        })
    return mints


# ---------------------------------------------------------------------------
# Sumber 3: cek klaim airdrop (Northline, read-only, tanpa key)
# ---------------------------------------------------------------------------

def check_claims(wallets):
    """Cek klaim terbuka tiap wallet via Northline. Kembalikan dict hasil."""
    results = {}
    for wallet in wallets:
        url = NORTHLINE_URL.format(address=wallet)
        try:
            resp = requests.get(url, headers={"User-Agent": USER_AGENT},
                                timeout=HTTP_TIMEOUT)
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            print(f"[peringatan] cek klaim {short_wallet(wallet)} gagal: {exc}",
                  file=sys.stderr)
            results[wallet] = {"error": str(exc)}
            continue
        found = data.get("found") or []
        items = []
        for entry in found:
            if not isinstance(entry, dict):
                continue
            name = (entry.get("name") or entry.get("project")
                    or entry.get("token") or entry.get("source")
                    or "Klaim tanpa nama")
            amount = (entry.get("amount") or entry.get("value")
                      or entry.get("usdValue") or entry.get("usd_value") or "")
            link = entry.get("claimUrl") or entry.get("url") or entry.get("link") or ""
            items.append({"name": str(name), "amount": str(amount), "link": str(link)})
        results[wallet] = {
            "open_claims": int(data.get("openClaims") or 0),
            "approx_total_usd": str(data.get("approxTotalUsd") or "$0"),
            "dust_items": int(data.get("dustItems") or 0),
            "items": items,
        }
    return results


# ---------------------------------------------------------------------------
# Format pesan alert (Bahasa Indonesia)
# ---------------------------------------------------------------------------

def format_mint_alert(mint, kind):
    """Format satu alert mint. kind: 'baru' atau '24jam'."""
    lines = []
    if kind == "baru":
        lines.append(f"🆓 MINT GRATIS BARU: {mint['name']}")
    else:
        lines.append(f"⏰ MINT BUKA < 24 JAM LAGI: {mint['name']}")
    lines.append(f"⛓ Chain: {mint.get('chain') or 'tidak diketahui'}")
    price = mint.get("price") or "GRATIS"
    lines.append(f"💰 Harga: {price} (gas tetap berlaku)")
    if mint.get("supply"):
        lines.append(f"📦 Supply: {mint['supply']}")
    if mint.get("phase"):
        lines.append(f"🎯 Fase: {mint['phase']}")
    lines.append(f"🕐 Mint: {fmt_wita(mint.get('mint_time'))}")
    if mint.get("link"):
        lines.append(f"🔗 {mint['link']}")
    if mint.get("notes"):
        lines.append(f"📝 {mint['notes']}")
    lines.append("⚠️ Cek syarat di halaman resmi proyek sebelum mint. "
                "Bot ini tidak pernah mint untuk Anda.")
    return "\n".join(lines)


def format_claim_alert(wallet, item):
    """Format satu alert klaim baru."""
    lines = [f"🪙 KLAIM BARU: {item['name']}"]
    if item.get("amount"):
        lines.append(f"💰 Jumlah: {item['amount']}")
    lines.append(f"👛 Wallet: {short_wallet(wallet)}")
    if item.get("link"):
        lines.append(f"🔗 {item['link']}")
    lines.append("⚠️ Klaim hanya lewat link resmi proyek. "
                "Jangan pernah kirim seed phrase / private key ke siapa pun.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Kirim ke Telegram
# ---------------------------------------------------------------------------

def send_telegram(token, chat_id, text):
    """Kirim satu pesan teks via Bot API. Kembalikan True bila sukses."""
    try:
        resp = requests.post(
            TELEGRAM_URL.format(token=token),
            json={"chat_id": chat_id, "text": text,
                  "disable_web_page_preview": False},
            timeout=HTTP_TIMEOUT)
    except requests.RequestException as exc:
        print(f"[error] kirim Telegram gagal: {exc}", file=sys.stderr)
        return False
    if resp.status_code != 200:
        print(f"[error] Telegram balas HTTP {resp.status_code}: "
              f"{resp.text[:300]}", file=sys.stderr)
        return False
    return True


# ---------------------------------------------------------------------------
# Alur utama
# ---------------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Cek NFT free mint / FCFS dan klaim airdrop, lalu alert via Telegram.")
    parser.add_argument("--dry-run", action="store_true",
                        help="tampilkan alert di layar saja, tanpa kirim Telegram "
                             "dan tanpa mengubah state")
    parser.add_argument("--state", default=None,
                        help="lokasi state.json (default dari env STATE_PATH)")
    parser.add_argument("--mints-file", default=None,
                        help="lokasi mints.json (default dari env MINTS_FILE)")
    args = parser.parse_args(argv)

    config = load_config()
    state_path = args.state or config["state_path"]
    mints_file = args.mints_file or config["mints_file"]
    now = datetime.now(timezone.utc)
    in_24h = now + timedelta(hours=24)

    if args.dry_run:
        print("[dry-run] mode uji: tidak ada pesan Telegram yang dikirim, "
              "state tidak diubah.\n")

    # 1. Kumpulkan mint dari semua sumber.
    mints = []
    mints.extend(fetch_nftcalendar_drops())
    mints.extend(load_curated_mints(mints_file))
    print(f"[info] {len(mints)} mint ditemukan dari semua sumber.")

    # 2. Saring: hanya chain yang dipantau, hanya yang gratis, tanpa Agent ID.
    state = load_state(state_path)
    alerts = []
    skipped_agent_id = 0
    for mint in mints:
        chain = normalise_chain(mint.get("chain"))
        if chain is None or chain not in FOCUS_CHAINS:
            continue
        mint["chain"] = chain
        if needs_agent_id(mint):
            skipped_agent_id += 1
            continue
        if not looks_free(mint.get("price")):
            continue  # bukan free mint — bukan urusan bot ini
        key = mint_key(mint)
        record = state["mints"].setdefault(key, {
            "name": mint["name"], "chain": chain,
            "first_seen": now.isoformat(),
            "alerted_new": False, "alerted_24h": False,
        })
        moment = mint.get("mint_time")
        if not record["alerted_new"]:
            alerts.append(format_mint_alert(mint, "baru"))
            record["alerted_new"] = True
        elif (moment is not None and now < moment <= in_24h
                and not record["alerted_24h"]):
            alerts.append(format_mint_alert(mint, "24jam"))
            record["alerted_24h"] = True
    if skipped_agent_id:
        print(f"[info] {skipped_agent_id} mint dilewati "
              f"(mensyaratkan Binance Agent ID).")

    # 3. Cek klaim tiap wallet, bandingkan dengan state.
    claim_results = check_claims(config["wallets"])
    for wallet, result in claim_results.items():
        if "error" in result:
            continue
        previous = state["claims"].get(wallet, {"open_claims": 0, "items": []})
        prev_names = {item.get("name") for item in previous.get("items", [])}
        for item in result["items"]:
            if item["name"] not in prev_names:
                alerts.append(format_claim_alert(wallet, item))
        # Klaim yang jumlahnya naik tapi namanya sudah dikenal tetap dicatat
        # di state tanpa alert ulang (hindari spam).
        state["claims"][wallet] = {
            "open_claims": result["open_claims"],
            "approx_total_usd": result["approx_total_usd"],
            "items": result["items"],
            "checked_at": now.isoformat(),
        }
        print(f"[info] klaim {short_wallet(wallet)}: "
              f"{result['open_claims']} klaim terbuka "
              f"({result['approx_total_usd']}), "
              f"{result['dust_items']} dust.")

    # 4. Kirim (atau tampilkan) alert.
    sent = 0
    if alerts:
        if args.dry_run:
            for text in alerts:
                print("\n--- [dry-run] alert yang AKAN dikirim ---")
                print(text)
        else:
            if not config["token"] or not config["chat_id"]:
                print("[error] TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID belum diisi; "
                      f"{len(alerts)} alert tidak terkirim.", file=sys.stderr)
            else:
                for text in alerts:
                    if send_telegram(config["token"], config["chat_id"], text):
                        sent += 1
                print(f"[info] {sent}/{len(alerts)} alert terkirim ke Telegram.")
    else:
        print("[info] tidak ada yang baru — tidak ada alert.")

    if not args.dry_run:
        save_state(state_path, state)
        print(f"[info] state disimpan ke {state_path}.")
    print(f"[info] selesai: {len(alerts)} alert, {sent} terkirim.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
