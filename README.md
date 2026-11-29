# Bot Alert NFT Free Mint & Klaim Airdrop

Bot Telegram sederhana yang memantau jadwal **NFT free mint / FCFS** dan **klaim
airdrop (koin)** untuk wallet Anda, lalu mengirim alert ke Telegram saat ada yang
baru. Dijalankan sekali per cek (misalnya tiap jam lewat cron).

> **English summary:** a tiny Python checker that watches free NFT mints / FCFS
> phases and token-claim eligibility for your wallets and sends Telegram alerts
> when something new appears. Alerts only — it never mints, signs, or claims.

## Yang dilakukan bot ini

- Mengambil daftar upcoming drops dari [nftcalendar.io](https://nftcalendar.io)
  (best-effort — lihat catatan di bawah).
- Membaca daftar mint kurasi Anda sendiri dari `mints.json` (formatnya lihat
  `mints.example.json`).
- Mengecek klaim airdrop tiap wallet lewat Northline Unclaimed API (gratis,
  tanpa API key, read-only).
- Mengirim alert Telegram **hanya** bila: ada free mint / FCFS **baru**, ada mint
  yang **buka dalam 24 jam**, atau ada **klaim baru** untuk salah satu wallet.
- Menyimpan state di `state.json` supaya alert yang sama tidak dikirim dua kali.
- Fokus chain: Ethereum, BNB Chain, Base, Robinhood Chain, Solana.
- Melewati semua mint yang mensyaratkan **Binance Agent ID** (tidak bisa diikuti
  dengan wallet biasa).

## Yang TIDAK dilakukan bot ini

- ❌ Tidak pernah mint NFT untuk Anda.
- ❌ Tidak pernah menandatangani transaksi, mengklaim token, atau menggerakkan dana.
- ❌ Tidak pernah meminta seed phrase / private key — jangan pernah memberikannya
  ke siapa pun, termasuk ke bot ini.
- ❌ Tidak menyimpan token, kunci, atau rahasia apa pun di repo (semua lewat
  environment variable).

Mint dan klaim tetap Anda lakukan sendiri di browser Anda, dengan wallet Anda
sendiri. Bot ini hanya memberi tahu **kapan** dan **di mana**.

## Persiapan

### 1. Buat bot Telegram

1. Buka [@BotFather](https://t.me/BotFather) di Telegram, kirim `/newbot`,
   ikuti langkahnya, dan simpan token yang diberikan.
2. Buka bot baru Anda di Telegram dan kirim satu pesan apa saja (misalnya `hi`).
3. Cari chat id Anda: buka di browser
   `https://api.telegram.org/bot<TOKEN>/getUpdates` (ganti `<TOKEN>` dengan token
   Anda) dan lihat angka `id` di dalam `chat`. Untuk grup: tambahkan bot ke grup,
   lalu pakai id grup (biasanya angka negatif).

### 2. Instal & konfigurasi

```bash
git clone https://github.com/<username>/nft-mint-alert-bot.git
cd nft-mint-alert-bot
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# isi TELEGRAM_BOT_TOKEN dan TELEGRAM_CHAT_ID di .env

cp mints.example.json mints.json
# sesuaikan daftar mint di mints.json dengan yang ingin Anda pantau
```

Variabel yang dikenali (lihat `.env.example`):

| Variabel | Wajib | Keterangan |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | ya | Token bot dari @BotFather |
| `TELEGRAM_CHAT_ID` | ya | ID chat / grup tujuan alert |
| `WATCH_WALLETS` | tidak | Alamat wallet EVM dipisah koma (default: dua wallet contoh di `check.py`) |
| `STATE_PATH` | tidak | Lokasi `state.json` (default: `state.json`) |
| `MINTS_FILE` | tidak | Lokasi daftar mint kurasi (default: `mints.json`) |

### 3. Uji dulu tanpa mengirim apa pun

```bash
python3 check.py --dry-run
```

Mode `--dry-run` menampilkan alert yang *akan* dikirim, tanpa menghubungi
Telegram dan tanpa mengubah `state.json`. Cocok untuk memastikan semuanya jalan
sebelum dijadwalkan.

### 4. Jadwalkan tiap jam (cron)

```cron
# Cek tiap jam, log ke file
0 * * * * cd /path/ke/nft-mint-alert-bot && /path/ke/.venv/bin/python check.py >> check.log 2>&1
```

Atau pakai systemd timer / GitHub Actions schedule — intinya jalankan
`python3 check.py` secara berkala; bot ini tidak berjalan terus-menerus.

## Format `mints.json`

Satu entri per mint. `mint_time` memakai ISO 8601 UTC (atau `null` bila jamnya
belum diumumkan — bot akan menampilkannya sebagai TBA).

```json
{
  "mints": [
    {
      "name": "Mopes",
      "chain": "Robinhood Chain",
      "price": "FREE",
      "supply": 1111,
      "mint_time": "2026-11-29T12:00:00Z",
      "phase": "FCFS",
      "link": "https://mopes.art",
      "notes": "Makhluk gambar tangan. Mint 29 Nov 2026 20:00 WITA."
    }
  ]
}
```

- `price` harus berbunyi gratis (`FREE`, `gratis`, `0 ETH`, …) — entri berbayar
  dilewati bot.
- `chain` harus salah satu dari: Ethereum, BNB Chain, Base, Robinhood Chain,
  Solana (nama lain seperti `ETH`, `BSC`, `SOL` dipetakan otomatis).
- Nama/link yang mengandung kata kunci Agent ID (`agent id`, `binance agent`,
  …) otomatis dilewati.

## Catatan soal sumber data

- **nftcalendar.io** sering memblokir fetch otomatis dengan tantangan Cloudflare
  (HTTP 403). Bila itu terjadi, `check.py` mencatat warning dan lanjut dengan
  sumber lain — bot tidak crash. Karena itu **daftar kurasi `mints.json` adalah
  jalur yang paling bisa diandalkan**: tambahkan mint dari pengumuman resmi
  proyek (X / situs resmi) ke sana.
- **Northline Unclaimed API** hanya memeriksa klaim yang bisa dicek dari alamat
  saja. Klaim yang butuh login akun (mis. Grass, StandX) atau koneksi wallet
  (mis. Aster, Midnight, poin Lighter) tidak tercakup — cek manual di situs
  resminya.
- **Robinhood Chain tidak punya token native dan tidak ada airdrop resmi.**
  Tautan klaim token Robinhood Chain apa pun adalah penipuan.
- Selalu verifikasi syarat mint (whitelist, fase, harga gas) di halaman resmi
  proyek sebelum mint. Bot ini tidak pernah menjamin Anda eligible.

## Contoh alert

```
🆓 MINT GRATIS BARU: Mopes
⛓ Chain: Robinhood Chain
💰 Harga: FREE (gas tetap berlaku)
📦 Supply: 1111
🎯 Fase: FCFS
🕐 Mint: Sab, 29 Nov 2026 20:00 WITA
🔗 https://mopes.art
⚠️ Cek syarat di halaman resmi proyek sebelum mint. Bot ini tidak pernah mint untuk Anda.
```

```
🪙 KLAIM BARU: NamaProyek
👛 Wallet: 0xbb7a…1826
🔗 https://proyek.example/claim
⚠️ Klaim hanya lewat link resmi proyek. Jangan pernah kirim seed phrase / private key ke siapa pun.
```

## Pemilik / Owner

Dibuat oleh pemilik wallet publik `0xbb7ae3f19aafe374eecedec0d65611d445921826` (wallet mint NFT, profil OpenSea `defisniper`). Wallet ini dipakai sebagai default yang dipantau bot ini (`WATCH_WALLETS` di `check.py` dan `.env.example`).

## Lisensi

MIT — lihat `LICENSE`.
