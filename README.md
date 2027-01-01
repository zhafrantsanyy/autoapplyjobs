# AutoApply — Lamaran Kerja Otomatis (JobStreet + LinkedIn)

Bot yang mencari lowongan di **JobStreet** dan **LinkedIn**, mencocokkannya dengan
CV kamu, membuat surat lamaran, lalu melamar otomatis.

## Unduh

| Laptop | File |
|---|---|
| Windows 10 / 11 | [**AutoApply-Setup.exe**](https://github.com/zhafrantsanyy/autoapplyjobs/releases/latest/download/AutoApply-Setup.exe) |
| Mac dengan chip M1 ke atas | [**AutoApply-Mac-AppleSilicon.dmg**](https://github.com/zhafrantsanyy/autoapplyjobs/releases/latest/download/AutoApply-Mac-AppleSilicon.dmg) |
| Mac Intel | [**AutoApply-Mac-Intel.dmg**](https://github.com/zhafrantsanyy/autoapplyjobs/releases/latest/download/AutoApply-Mac-Intel.dmg) |

Cek jenis Mac di menu Apple > **About This Mac**. Semua versi butuh Google Chrome. Cara memasang:
[Aplikasi Windows](#aplikasi-windows) atau [Aplikasi Mac](#aplikasi-mac). Panduan bergambar:
[Panduan-AutoApply.pdf](docs/Panduan-AutoApply.pdf). Yang baru di tiap versi: [halaman rilis](https://github.com/zhafrantsanyy/autoapplyjobs/releases/latest).

**Baca sebelum memakai:** JobStreet dan LinkedIn melarang otomasi, jadi akunmu bisa dibatasi dan risikonya
kamu tanggung sendiri. Lamaran dikirim atas namamu. Lihat [bagian 14](#14-etika--risiko-baca-sebelum-dipakai).

## Pilih dulu: manual atau otomatis penuh

Bot hanya bekerja selama komputernya menyala. Jadi tentukan dulu cara pakainya:

| | Manual | Otomatis setiap hari |
|---|---|---|
| Dijalankan di | Laptop atau PC pribadi | Komputer yang menyala terus, atau VPS Windows |
| Cara mulai | Kamu klik **Cari dan lamar** saat mau melamar | Jadwal di dashboard menjalankannya ([bagian 11](#11-otomatis-tiap-hari-opsional)) |
| Komputer | Menyala dan tidak sleep sampai proses selesai, lalu boleh dimatikan | Menyala dan tidak sleep di jam jadwal, AutoApply tetap terbuka, akun tetap login |
| Pemasangan | Aplikasi Windows/Mac, atau kode sumber | Sama |
| Biaya tambahan | Tidak ada | Sewa VPS, atau listrik komputer yang menyala terus |

Mulailah dari manual. VPS **tidak wajib**, dan hanya berguna kalau kamu mau bot jalan tiap hari tanpa
menyalakan laptop sendiri.

Otomatis penuh pun tetap butuh kamu sesekali: lamaran LinkedIn menunggu persetujuanmu, pertanyaan
baru perlu dijawab, dan login ulang atau captcha harus diselesaikan sendiri. Yang terkirim tanpa
persetujuan satu per satu hanya lamaran JobStreet.

**Cara termudah: pasang aplikasinya** dari tabel Unduh di atas. Tidak perlu memasang Python.

**Dari kode sumber:** jalankan `setup.bat` sekali, lalu
double-click **`dashboard.bat`**. Semua langkah di bawah (isi profil, unggah CV,
buka Chrome, jalankan bot, pantau lamaran) bisa dilakukan dari browser.
Lihat [bagian 0](#0-dashboard).

---

## 0. Dashboard

Double-click **`dashboard.bat`**, browser terbuka ke `http://127.0.0.1:8765`.
Biarkan jendela hitamnya terbuka selama dipakai.

| Menu | Isinya |
|---|---|
| Ringkasan | Daftar persiapan, kuota 24 jam, tombol jalankan/hentikan bot, log langsung, grafik 14 hari |
| Lamaran | Yang perlu tindakanmu (kirim LinkedIn, tinjau, lamar manual), terkirim dan kabarnya, follow up, tingkat balasan per CV dan portal, gagal, unduh Excel |
| Lowongan | Semua lowongan dengan skor, pencarian, detail, skill yang cocok dengan CV, surat lamaran, dan tombol Lewati |
| Pertanyaan | Pertanyaan screening yang membuat bot berhenti. Jawab di sini, aturannya masuk ke `screening.yaml` |
| Pengaturan | Isi `profile.yaml`, `screening.yaml`, `config.yaml`, atur jadwal, unggah CV, dan lihat saran perbaikan CV |

Yang perlu diketahui:

- **Cari dan lamar** menjalankan langkah yang sama dengan `jalan.bat`.
  **Cari saja** berhenti sebelum melamar. **Uji coba** mengisi satu formulir
  JobStreet tanpa mengirim.
- Lamaran LinkedIn tetap hanya terkirim atas persetujuanmu: **Kirim lamaran** untuk satu
  lowongan, atau **Kirim semua** untuk antrean yang sudah kamu cek. Kirim semua memberi
  jeda 1 sampai 2,5 menit antar lamaran, mengikuti kuota harian, dan berhenti kalau ada
  hasil yang tidak pasti (misalnya captcha).
- **Hentikan** menunggu lamaran yang sedang diisi selesai dan tercatat dulu.
  Menutup paksa jendela hitamnya bisa membuat lamaran terkirim tapi tidak tercatat.
- Lowongan yang tertahan pertanyaan dicoba lagi otomatis setelah kamu menjawabnya.
  **Antrekan lagi** di menu Lamaran memaksa coba ulang, termasuk untuk yang gagal teknis.
  **Siapkan ulang** melakukan hal yang sama untuk LinkedIn, misalnya kalau tab Chrome-nya sudah tertutup.
- **Catat kabar dari perusahaan** di Lamaran > Terkirim: Dibalas, Wawancara, atau Ditolak. Bot tidak membaca
  email atau pesanmu, jadi ini diisi sendiri. Lamaran yang sudah ada kabarnya hilang dari daftar follow up.
  Yang ditandai **Sudah saya follow up** muncul lagi setelah 7 hari, maksimal dua kali.
- Tab **Balasan** membandingkan CV dan portal berdasarkan kabar yang kamu catat. Persentasenya baru muncul
  setelah 10 lamaran.
- **Saran perbaikan CV** ada di Pengaturan > CV: skill yang sering diminta lowongan tetapi belum tertulis di CV.
  Yang dikenali hanya skill di profilmu dan kamus bawaan (kebanyakan bidang digital, data, dan kantor).
- Dashboard hanya bisa dibuka dari laptop ini dan tidak punya opsi untuk dibuka ke jaringan.
- File YAML tetap bisa diedit manual. Sebelum menyimpan, dashboard membuat cadangan
  `*.bak-dash-*` (10 terbaru).

Kalau port 8765 terpakai aplikasi lain, dashboard otomatis memakai port berikutnya.

---

### Aplikasi Windows

1. Buka `AutoApply-Setup.exe`. Kalau Windows menampilkan "Windows protected your PC",
   klik **More info** lalu **Run anyway** (aplikasinya belum ditandatangani secara digital).
2. AutoApply terbuka di browser, dengan jendela hitam yang harus tetap terbuka.
3. Ikuti daftar **Siapkan dulu**: isi profil, unggah CV, lalu buka Chrome bot dan login
   JobStreet serta LinkedIn dengan akunmu sendiri.

Isian, CV, dan riwayat lamaran tersimpan di `%LOCALAPPDATA%\AutoApply`, terpisah dari
programnya, jadi aman saat memasang versi baru atau uninstall.

**Membagikan ke teman:** kirim tautan halaman ini, atau file `AutoApply-Setup.exe` / `.dmg` saja. Jangan mengirim folder
AutoApply yang sudah kamu pakai, karena isinya data pribadimu.

**Membuat installer baru:** GitHub Actions ("Aplikasi Windows dan Mac") membangun dan menguji
versi Windows di setiap pull request, dan versi Mac lewat tombol **Run workflow**; hasilnya ada
di bagian Artifacts.

**Membuat rilis:** di GitHub buka Releases > **Draft a new release**, buat tag baru seperti `v1.0.0`
dengan target `main`, lalu **Publish release**. Installer Windows dan Mac ditambahkan ke rilis itu
setelah selesai dibangun dan diuji. Push tag dari terminal juga bisa.

### Aplikasi Mac

Pakai `AutoApply-Mac-AppleSilicon.dmg` untuk Mac dengan chip M1 ke atas, atau
`AutoApply-Mac-Intel.dmg` untuk Mac Intel (cek di menu Apple > About This Mac).

1. Buka file `.dmg`, lalu seret AutoApply ke **Applications**.
2. Buka AutoApply. Mac menolaknya karena belum terdaftar di Apple; klik **Done**.
3. Buka **System Settings > Privacy & Security**, gulir ke bawah, klik **Open Anyway**.
   Cukup sekali.
4. Ikuti daftar **Siapkan dulu** di browser.

Tidak ada jendela hitam di Mac. Tutup lewat tombol **Tutup AutoApply** di dashboard, dan
klik ikonnya untuk membuka lagi. Data tersimpan di `~/Library/Application Support/AutoApply`.

---

## 1. Yang kamu butuhkan

| Kebutuhan | Keterangan |
|---|---|
| Windows 10 / 11 | Laptop/PC pribadi |
| Google Chrome | Browser yang dipakai untuk login JobStreet + LinkedIn |
| Python 3.11+ | https://www.python.org/downloads/ — centang **"Add python.exe to PATH"** saat install |
| Akun JobStreet | Akun yang sudah pernah melamar minimal 1x (supaya profil & CV tersimpan) |
| Akun LinkedIn | Akun normal, sudah login di Chrome |
| File CV | .pdf / .docx / .txt / .md, jumlah & nama bebas |

> Catatan: **tidak perlu** `playwright install`. Bot menumpang Chrome yang kamu
> buka sendiri lewat port debug (lihat langkah 4).

---

## 2. Siapkan folder

1. Ekstrak folder `autoapply` ke tempat permanen, misal `C:\Users\KAMU\autoapply`.
   **Jangan taruh di folder yang sering dihapus (Downloads/Temp).**
2. Buka folder itu di File Explorer.

Isi folder:

```
autoapply/
├─ setup.bat            ← install kebutuhan (sekali saja)
├─ dashboard.bat        ← buka dashboard di browser
├─ dashboard.py, dash_*.py, dashboard_ui/ ← kode dashboard (jadwal: dash_schedule.py)
├─ autoapply_app.py, packaging/ ← aplikasi & installer Windows
├─ start-chrome.bat     ← buka Chrome untuk bot
├─ jalan.bat            ← jalankan seluruh pipeline
├─ preflight.py         ← cek konfigurasi sebelum melamar
├─ core.py              ← modul bersama: DB, migrasi, kuota, util, validasi
├─ tracker.py           ← helper laporan (Excel & Google Sheets)
├─ templates/           ← contoh kosong untuk tiga file di bawah
├─ profile.yaml         ← EDIT: profil & skill kamu (dibuat otomatis)
├─ screening.yaml       ← EDIT: jawaban pertanyaan screening (dibuat otomatis)
├─ config.yaml          ← pencarian, batas harian, jeda LinkedIn (dibuat otomatis)
├─ requirements.txt     ← daftar library
├─ cv/                  ← TARUH file PDF CV kamu di sini
├─ out/                 ← hasil: surat lamaran, screenshot bukti
├─ data/jobs.db         ← database lowongan (dibuat otomatis)
├─ cv_index.py          ← baca CV jadi data
├─ discover.py          ← cari lowongan LinkedIn (guest API)
├─ enrich.py            ← ambil deskripsi lowongan LinkedIn
├─ jobstreet_cdp.py     ← cari lowongan JobStreet
├─ jobstreet_detail.py  ← ambil deskripsi lowongan JobStreet
├─ score.py             ← nilai lowongan & pilih CV terbaik
├─ ai.py, ai_review.py  ← (opsional) bantuan AI
├─ matching.py          ← cocokkan jawaban ke opsi/kolom formulir
├─ coverletter.py       ← buat surat lamaran per lowongan
├─ batch_apply.py       ← lamar otomatis di JobStreet
├─ apply_linkedin.py    ← lamar LinkedIn (Easy Apply, dengan approval)
├─ manual_list.py       ← daftar lowongan yang harus dilamar manual
├─ export_tracker.py    ← ekspor ke Excel (.xlsx)
├─ google_tracker.py    ← (opsional) ekspor ke Google Sheets
├─ google_auth.py       ← (opsional) otorisasi Google Sheets
├─ report.py            ← ringkasan status pipeline, kuota, pertanyaan macet
├─ jobstreet_apply.py   ← apply JobStreet 1 lowongan (prepare/submit manual)
├─ quickstart.py        ← wizard isi profile.yaml & screening.yaml
├─ tailor.py            ← laporan keyword gap iklan vs CV (saran saja)
├─ followup.py          ← pengingat follow-up lamaran + template
├─ outcomes.py          ← kabar setelah melamar & tingkat balasan
├─ notify.py            ← (opsional) ringkasan harian ke Telegram
├─ housekeeping.py      ← (opsional) arsip lowongan basi & prune screenshot
├─ requirements-dev.txt / pyproject.toml / .github/ ← dev, lint, CI
└─ tests/               ← test suite (pytest)
```

---

## 3. Install (sekali saja)

Double-click **`setup.bat`**. Dia akan:

- memeriksa Python 3.11+
- membuat virtualenv `.venv`
- meng-install library dari `requirements.txt` (playwright, requests, pyyaml,
  pypdfium2, openpyxl, python-docx, google-auth*, google-api-python-client)
- membuat folder `data/` dan `out/`

Kalau berhasil, di akhir muncul `semua library OK`. Kalau gagal, script berhenti
dan memberi tahu penyebabnya.

---

## 4. Login JobStreet & LinkedIn di Chrome khusus bot

Double-click **`start-chrome.bat`**. Akan terbuka jendela Chrome baru dengan
profil terpisah (`C:\Users\KAMU\chrome-jobapply`) dan port debug 9222.
Script menunggu sampai `http://127.0.0.1:9222` aktif.

Di jendela Chrome itu:

1. Buka `https://id.jobstreet.com` → login.
2. Buka `https://www.linkedin.com` → login.
3. Pastikan profil JobStreet kamu sudah punya **CV tersimpan** dan
   profil LinkedIn sudah lengkap (bagian *Resume/CV*).

**Penting:**
- Jendela Chrome ini harus tetap terbuka selama bot jalan, tapi boleh di-minimize:
  bot bekerja di tab latar belakang dan hanya memunculkan jendelanya kalau JobStreet
  minta login ulang atau captcha.
- Jangan logout. Login sekali, bot pakai sesi itu terus.
- Jangan pakai Chrome biasa untuk login — bot pakai profil `chrome-jobapply`.
- Port debug 9222 hanya terbuka di localhost. Jangan pernah di-expose ke internet.

---

## 5. Isi profil kamu — `profile.yaml`

File ini dibuat otomatis dari `templates/` saat pertama dijalankan (`setup.bat`),
dan tidak ikut Git. Buka dengan Notepad / VS Code. Isi minimal (contoh):

```yaml
nama: "Nama Lengkap Kamu"
email: "emailkamu@gmail.com"
telepon: "+62 8xx xxxx xxxx"

target_roles:          # posisi yang kamu cari
  - staf akuntansi
  - accounting staff

tahun_pengalaman: 2
level: "mid"           # junior | mid | senior

skills:                # skill kamu, makin sesuai CV makin bagus skornya
  - pembukuan
  - excel
  - accurate

lokasi_diterima:       # kota yang kamu mau; di luar ini DILEWATI (kecuali remote)
  - jakarta
  - remote

dealbreaker:           # kata di JUDUL lowongan → langsung dilewati
  - "intern"
  - "magang"
```

Tentang `lokasi_diterima`: lowongan di luar daftar otomatis dilewati. Menulis
`indonesia` di samping nama kota hanya meloloskan lowongan yang lokasinya tertulis
"Indonesia" saja; kalau `indonesia` satu-satunya isi daftar, semua kota diterima.
Set `filter_lokasi: false` untuk mematikan filter ini.

`skills` dan `target_roles` juga menentukan apa yang boleh diklaim bot saat screening
(lihat bagian 6), jadi isi hanya yang benar-benar kamu kuasai.

Opsional: `salary_min_idr` (atau `gaji_minimum`) untuk melewati lowongan yang
gajinya jelas di bawah minimum (yang gajinya tidak diketahui tetap lolos),
`cover_letter_language: id|en` untuk bahasa surat lamaran, dan `quickstart.py`
bisa mengisi placeholder di profil + screening secara interaktif.

Pencocokan memakai **batas kata**: `intern` tidak akan membuang lowongan
"International Marketing", dan `5+ years` tidak cocok dengan "15+ years".

---

## 6. Isi jawaban screening — `screening.yaml`

Ini aturan untuk menjawab pertanyaan yang muncul saat melamar
("Berapa gaji yang diharapkan?", "Apakah punya gelar S1?", dll).

**Wajib diganti (cari dan edit):**

| Baris | Ganti jadi |
|---|---|
| `expected_salary_text` | ekspektasi gaji, mis. `"Rp 10 million"` |
| `years_experience_text` | pengalaman kerja, mis. `"2 years"` |
| `qualification_text` | pendidikan terakhir, mis. `"Bachelor Degree (S1)"` |
| `current_salary_text` | gaji saat ini/terakhir (kosong = bot berhenti kalau ditanya) |
| `skill_years` | lama pengalaman per skill, mis. `seo: 2` (opsional) |
| Semua `value: "GANTI: ..."` | jawabanmu untuk hal yang disebut di teksnya: domisili, pendidikan, bahasa, kesediaan lembur, URL profil, dan lainnya (boleh `N/A`) |

**Cara kerja aturannya:**

- Setiap `match` adalah pola (regex, case-insensitive) yang dicocokkan ke teks
  pertanyaan. Kalau cocok → dijawab sesuai `value`.
- `rules` dicoba berurutan; aturan pertama yang cocok menang.
- Pertanyaan yang **tidak cocok** aturan mana pun → bot **berhenti** dan
  meninggalkan lowongan itu di status `needs_review`. Bot tidak mengarang jawaban.
- `blocked_topics` adalah daftar **regex** topik yang **SELALU** dihentikan
  (tidak pernah di-fallback), mis. pertanyaan EEO/data pribadi (agama, gender,
  tanggal lahir, disabilitas, KTP/NPWP, sponsorship visa), SIM, gaji yang
  dipotong. Tambah pola lain di sini kalau perlu.
- "Punya pengalaman X?" (`value: skill`, atau `value: "skill:seo"` untuk skill tertentu) dijawab "Yes" **hanya** kalau skill itu ada di
  `profile.yaml`. "Berapa tahun pengalaman X" juga berhenti kalau X tidak ada di
  `skill_years`, `skills`, maupun `target_roles`.
- Pertanyaan centang ("tools apa yang kamu kuasai?") hanya mencentang yang ada di
  profilmu, tidak pernah semuanya.
- Jawaban dicocokkan per kata utuh; opsi yang ambigu membuat bot berhenti.
- `positive_fallback` sekarang default **`false`**. Kalau diubah `true`,
  pertanyaan Ya/Tidak yang tidak dikenal akan dijawab "Ya" — ini bisa
  mengklaim pengalaman yang belum tentu kamu punya. Biarkan `false` kalau ragu.
  Pertanyaan di `blocked_topics` tetap berhenti walau `positive_fallback: true`.

**Tips:** tambahkan aturan sendiri saat bot berhenti di pertanyaan yang sering
muncul. Formatnya:

```yaml
rules:
  - match: "pertanyaan|pola regex"
    value: "Jawaban"
```

Lihat pertanyaan yang pernah muncul & jawabannya di `out/questions.jsonl`
(mencatat waktu, job id, pertanyaan, jawaban, status answered/blocked/unresolved/fallback/error).

---

## 7. Taruh CV

Copy file CV kamu ke folder `cv/`. Nama **bebas** (misal `cv-marketing.pdf`,
`cv-data-analyst.pdf`, `.docx` juga didukung). Lalu jalankan sekali:

```powershell
.venv\Scripts\python.exe cv_index.py --scan
.venv\Scripts\python.exe cv_index.py --list
```

Kalau label/skill hasil deteksi kurang pas, buat file `cv/cvs.yaml`:

```yaml
"cv-data-analyst.pdf":
  label: "Data Analyst"
  roles: ["data analyst", "business analyst"]
  skills: ["sql", "python", "excel", "tableau"]
  level: junior
```

Bot mencocokkan nama CV di halaman lamaran dari data index ini (tidak ada lagi
nama file yang di-hardcode).

---

## 8. Cek konfigurasi dulu (preflight)

```powershell
.venv\Scripts\python.exe preflight.py
.venv\Scripts\python.exe preflight.py --check-db
```

Bot **menolak melamar** selama masih ada nilai contoh/placeholder (`GANTI:`,
`NAMA UNIVERSITASMU`, `NAMA PERUSAHAAN SEKARANG`, `emailkamu@gmail.com`, dst),
regex tidak valid, atau nilai config aneh. Perbaiki sesuai pesan yang muncul.
Kalau memang mau memaksa jalan dengan placeholder, set environment variable
`AUTOAPPLY_ALLOW_PLACEHOLDERS=1` (tidak disarankan untuk lamaran sungguhan).
Env ini HANYA melewati masalah placeholder; regex rusak/angka negatif/portal
tidak dikenal tetap menggagalkan preflight. `quickstart.py` bisa mengisi
placeholder secara interaktif (dengan backup otomatis).

---

## 9. Jalankan

Pastikan jendela Chrome dari `start-chrome.bat` masih terbuka dan sudah login.
Double-click **`jalan.bat`**. Urutannya:

1. `jobstreet_cdp.py` — cari lowongan JobStreet
2. `discover.py` — cari lowongan dari semua portal di `config.yaml` (default LinkedIn)
3. `enrich.py` — ambil deskripsi lowongan LinkedIn
4. `score.py --rescore` — nilai awal & pilih CV terbaik
5. `jobstreet_detail.py` — ambil deskripsi lowongan JobStreet
6. `score.py --rescore` — nilai ulang dengan deskripsi lengkap
   Kalau bantuan AI aktif: `ai_review.py` menilai kecocokan (bagian 16)
7. `coverletter.py` — buat surat lamaran
8. `batch_apply.py` — **lamar otomatis di JobStreet** (jeda 90–240 detik)
9. `apply_linkedin.py --probe` — cek lowongan LinkedIn yang punya tombol Easy Apply
10. `apply_linkedin.py --queue` — isi formulir Easy Apply **sampai halaman Review** (belum dikirim)
11. `apply_linkedin.py --list` — lihat daftar yang menunggu persetujuanmu
12. `notify.py` — (opsional) kirim ringkasan ke Telegram; tanpa env hanya cetak

Kalau satu portal gagal (mis. JobStreet kena Cloudflare atau sesi login LinkedIn habis),
langkah lain di portal itu dilewati dan portal lainnya tetap jalan; di akhir muncul
peringatan. Kegagalan di langkah bersama (skor, surat lamaran) menghentikan semuanya.
Data yang sudah tersimpan aman; perbaiki lalu jalankan ulang, lowongan yang sudah
diproses tidak diulang.

`batch_apply.py --dry-run` sengaja boleh dijalankan walau konfigurasi belum
lengkap (tidak submit apa pun; hanya melihat antrean & mengisi formulir).
Untuk melamar sungguhan, preflight tetap wajib lolos.

Setelah `batch_apply.py`, `needs_review` berarti bot menemukan pertanyaan yang
belum ada aturannya (lihat `out/questions.jsonl` + screenshot). Tambahkan
aturannya di `screening.yaml`, lalu jalankan lagi: lowongan itu otomatis dicoba
sekali lagi setiap kali `screening.yaml`/`profile.yaml` berubah (atau paksa dengan
`--retry-review`). Yang gagal teknis dicoba ulang dengan `--retry-failed`.

`submitted` hanya dicatat kalau halaman benar-benar menyatakan lamaran terkirim.
Selain itu statusnya `submit_unconfirmed`: tombol Submit sudah diklik tapi tidak ada
bukti. Lamaran ini dihitung ke kuota dan **tidak pernah** diulang otomatis supaya
tidak melamar dua kali; cek di riwayat lamaran JobStreet/LinkedIn.

Kalau sesi login habis, muncul captcha, atau Chrome mati, batch berhenti dan tab
dibiarkan terbuka. Lowongan yang belum diproses tidak ditandai apa pun.

### Mengirim lamaran LinkedIn

LinkedIn **tidak** dikirim otomatis. Bot menyiapkan sampai halaman Review
(termasuk upload CV, jawaban pertanyaan, surat lamaran), lalu kamu putuskan:

```powershell
.venv\Scripts\python.exe apply_linkedin.py --list
.venv\Scripts\python.exe apply_linkedin.py --approve JOB_ID
```

- `--approve-many ID1,ID2` mengirim beberapa sekaligus dengan jeda acak (`--min-gap`/`--max-gap`,
  default 60 sampai 150 detik).
- Tab Chrome untuk lowongan yang siap di-approve (`queued`) dibiarkan terbuka.
- Lowongan `needs_review` juga meninggalkan tab terbuka supaya bisa dijawab manual;
  setelah aturan/profil diubah, `--queue` berikutnya otomatis mencoba ulang. Tanpa
  perubahan, antrean lanjut ke lowongan lain (paksa ulang dengan `--retry-review`;
  yang `failed` dengan `--retry-failed`).
- Pertanyaan **opsional** yang belum ada jawabannya dikosongkan dan ditulis di log
  (`dikosongkan (opsional)`), jadi tidak menghentikan lamaran. Yang wajib tetap berhenti.
- Kalau LinkedIn meminta login atau verifikasi setelah Submit diklik, statusnya
  `submit_unconfirmed`, "Kirim semua" berhenti, dan tabnya dibiarkan terbuka.
- `--approve` menolak kalau lowongan sudah pernah terkirim / `submit_unconfirmed`
  atau kuota harian habis. Kalau tab Review hilang, antrean `queued` di-reset ke
  `needs_review` agar bisa di-queue ulang (tidak nyangkut selamanya).
- Kuota `--queue` dikurangi jumlah antrean `queued` yang belum di-approve.
- Screenshot bukti tersimpan di `out/li-done-<JOB_ID>.png`. Tanpa tulisan konfirmasi
  dari LinkedIn, status dicatat `submit_unconfirmed` (cek manual di My Jobs > Applied).
- Kalau sesi Chrome ditutup/restart, antrean `queued` tidak bisa di-approve;
  klik **Siapkan ulang** di menu Lamaran lalu **Siapkan LinkedIn** di Ringkasan, atau
  jalankan `--approve <JOB_ID>` (di-reset ke `needs_review`) lalu `--queue 3 --retry-review`.

### Kalau bot berhenti di sebuah pertanyaan

Bot menulis ke layar mis.:

```
? [radio] Do you have experience using Tensorflow Software?
```

Itu artinya pertanyaan itu belum ada aturannya. Pilihanmu:

- tambahkan aturan di `screening.yaml` lalu jalankan ulang, atau
- klik **Submit** manual di tab Chrome yang dibiarkan terbuka.

---

## 10. Batas harian & jeda (penting agar akun aman)

Di `config.yaml`:

```yaml
daily_apply_limit: 20       # maksimal lamaran terkirim per 24 jam (semua portal)
min_apply_score: 45         # skor minimal (0-100) supaya sebuah lowongan dilamar
linkedin_queue_limit: 3     # lamaran LinkedIn yang disiapkan per proses
linkedin_request_delay: 20  # jeda antar request LinkedIn (detik)
search_max_age_days: 7      # hanya lowongan yang tayang N hari terakhir; 0 = semua umur
linkedin_easy_apply_only: true   # utamakan lowongan LinkedIn yang bisa Easy Apply
```

- `min_apply_score` dan `linkedin_queue_limit` bisa diubah di Pengaturan > Pencarian dan batas, dan berlaku juga
  untuk `jalan.bat`. `--min-score` dan `--queue N` di perintah mengalahkan nilai config.
- `search_max_age_days` berlaku untuk LinkedIn dan JobStreet, supaya hasil tiap hari tidak
  berulang. JobStreet hanya punya pilihan 1, 3, 7, 14, dan 31 hari; dipakai yang terdekat di atasnya.
- `linkedin_easy_apply_only` hanya permintaan ke LinkedIn dan tidak selalu dipatuhi, jadi bot
  tetap mengecek tombolnya. Kalau hasilnya kosong, pencarian diulang tanpa filter ini.

- Kuota dihitung dari semua lamaran `submitted` dan `submit_unconfirmed` (semua portal) dalam
  24 jam terakhir. `batch_apply.py` dan `apply_linkedin.py --queue/--approve`
  sama-sama menghormatinya. Nilai `0` = tidak boleh melamar sama sekali.
- Jeda antar lamaran JobStreet diatur di `batch_apply.py` lewat `--min-gap` dan
  `--max-gap` (satuan detik). Default `jalan.bat` pakai 90–240 detik.
- Guest API LinkedIn gampang kena 429: bot menunggu 40–70 detik lalu mengulang
  (maks 3x). Jeda default 20 detik + acak untuk `discover.py` dan `enrich.py`.
  Mengambil 40 deskripsi bisa makan waktu sampai sekitar satu jam; dashboard menampilkan
  jumlah yang sudah diproses dan perkiraan sisa waktunya.
- Saran: mulai dari `daily_apply_limit: 15–20`, lihat 2–3 hari apakah aman,
  baru naik. Bot ini melamar dengan akun kamu sendiri — otomasi agresif berisiko
  akun dibatasi JobStreet/LinkedIn.

---

## 11. Otomatis tiap hari (opsional)

Di dashboard buka **Pengaturan > Jadwal**, pilih jam, hari, dan yang dijalankan (**Cari dan lamar** atau
**Cari saja**), centang **Jalankan otomatis sesuai jadwal**, lalu Simpan. Berlaku untuk aplikasi Windows,
aplikasi Mac, dan kode sumber.

- Bot jalan paling banyak sekali sehari, selama AutoApply terbuka dan komputer menyala. Browser
  dashboard boleh ditutup. Chrome bot yang tertutup dibuka sendiri.
- Kalau jamnya terlewat (komputer sleep atau AutoApply tertutup), bot jalan begitu aktif lagi di hari
  yang sama.
- Selama bot bekerja, AutoApply mencegah komputer sleep sendiri. Menutup layar laptop tetap membuatnya sleep.
- Hasil terakhir dan jadwal berikutnya tampil di Ringkasan.
- **Cari dan lamar** mengirim lamaran JobStreet tanpa bertanya dulu. LinkedIn tetap hanya disiapkan.
- Kuota dihitung 24 jam bergulir, jadi proses terjadwal menunggu kuota kemarin terbuka (paling lama 90
  menit per lamaran) supaya setiap hari tetap bisa melamar.

Supaya AutoApply terbuka sendiri setelah komputer menyala: di Windows tekan **Win+R**, ketik
`shell:startup`, lalu taruh shortcut AutoApply (atau `dashboard.bat`) di folder itu. Di Mac tambahkan AutoApply di
**System Settings > General > Login Items**.

### Tanpa dashboard: Windows Task Scheduler

Pilihan untuk kode sumber kalau dashboard tidak dibuka terus. Jangan dipakai bersamaan dengan jadwal di
dashboard. Cara ini tidak menunggu kuota, jadi kalau kuotanya habis terpakai kemarin, hari itu bisa
melamar lebih sedikit. Jalankan sekali di PowerShell (ganti path):

```powershell
$folder = "$env:USERPROFILE\autoapply"
$action = New-ScheduledTaskAction -Execute "cmd.exe" `
  -Argument "/c set AUTOAPPLY_NO_PAUSE=1&& `"$folder\jalan.bat`"" `
  -WorkingDirectory $folder
$trigger = New-ScheduledTaskTrigger -Daily -At 9am
Register-ScheduledTask -TaskName "AutoApplyHarian" -Action $action -Trigger $trigger -Force
```

Syaratnya: komputer menyala dan tidak sleep dari jam 9 sampai prosesnya selesai, kamu masih login ke
Windows (layar boleh terkunci), dan Chrome bot sudah terbuka + login JobStreet dan LinkedIn.
`AUTOAPPLY_NO_PAUSE=1` membuat `jalan.bat` tidak berhenti di `pause` saat
dijalankan otomatis oleh Task Scheduler.

### Di VPS

Pakai VPS **Windows** dengan layar desktop (Remote Desktop), karena bot butuh jendela Chrome sungguhan.
Langkahnya sama seperti di laptop: pasang, isi pengaturan, login, lalu nyalakan jadwal di dashboard. Yang berbeda:

- Selesai mengatur, **tutup jendela Remote Desktop saja, jangan Sign out**. Sign out menutup AutoApply dan Chrome bot.
- Setelah VPS restart, masuk lagi lewat Remote Desktop supaya AutoApply bisa terbuka.
- JobStreet dan LinkedIn bisa lebih sering meminta verifikasi, karena login datang dari alamat IP pusat data.
- CV, data pribadi, dan sesi login akunmu tersimpan di VPS itu. Pakai password kuat dan penyedia tepercaya.

Cara VPS ini belum diuji oleh proyek ini. Coba dulu dengan `daily_apply_limit` kecil dan periksa hasilnya.

---

## 12. Lihat hasil

- `out/coverletters/jobstreet-<id>.md` — surat lamaran
- `out/apply-done-<id>.png` — bukti lamaran JobStreet
- `out/li-done-<id>.png` — bukti lamaran LinkedIn
- `out/questions.jsonl` — semua pertanyaan screening + jawabannya (audit, berisi job id & waktu; izin file 0600)
- `out/batch-report.json` — ringkasan run terakhir `batch_apply.py`
- `data/jobs.db.bak-*` — backup otomatis sebelum migrasi kolom DB lama (disimpan 3 terbaru)
- Ringkasan cepat semua status, kuota 24 jam, top lowongan, dan pertanyaan yang
  belum ada aturannya:

```powershell
.venv\Scripts\python.exe report.py
.venv\Scripts\python.exe report.py --json
```

- Keyword gap per lowongan (mana skill iklan yang sudah/belum terlihat di CV;
  hanya saran, tidak pernah mengubah CV):

```powershell
.venv\Scripts\python.exe tailor.py --job linkedin:123456 --save
.venv\Scripts\python.exe tailor.py --top 3
```

- Pengingat follow-up (lamaran terkirim >= N hari tanpa kabar + template):

```powershell
.venv\Scripts\python.exe followup.py --days 7
.venv\Scripts\python.exe followup.py --days 7 --lang en --save
```

- Notifikasi Telegram (opsional, tanpa env hanya cetak ringkasan):

```powershell
$env:TELEGRAM_BOT_TOKEN="..."; $env:TELEGRAM_CHAT_ID="..."
.venv\Scripts\python.exe notify.py --dry-run
.venv\Scripts\python.exe notify.py
```

- Housekeeping opsional (arsip lowongan yang tak terlihat >= N hari & hapus
  screenshot lama; default mati, ada `--dry-run`):

```powershell
.venv\Scripts\python.exe housekeeping.py --archive-stale-days 30 --prune-screenshots-days 14 --dry-run
```

- Daftar yang harus dilamar manual (lamaran dialihkan ke situs perusahaan,
  termasuk lowongan Dealls/Kalibrr/Karirhub/Himalayas yang lolos skor & filter):

```powershell
.venv\Scripts\python.exe manual_list.py --min-score 55 --limit 10
```

- Ekspor semua lamaran ke Excel:

```powershell
.venv\Scripts\python.exe export_tracker.py
```
→ `out/job-application-tracker.xlsx` (termasuk status `queued`/`needs_review`)

### Google Sheets (opsional)

Butuh OAuth client Google (Desktop app) dan file token di
`~/.config/autoapply/google-oauth-token.json` berisi `client_id` +
`client_secret` (atau path lain via env `GOOGLE_OAUTH_TOKEN`). Lalu:

```powershell
.venv\Scripts\python.exe google_auth.py --url          # buka URL, login, izinkan
.venv\Scripts\python.exe google_auth.py --code "<URL redirect lengkap termasuk ?state=...>"
.venv\Scripts\python.exe google_tracker.py             # buat/update spreadsheet
```

Token disimpan dengan izin 0600; scope hanya Google Sheets. Parameter `state`
wajib cocok dan file state dihapus setelah dipakai. Jangan pernah push token ke repo.

---

## 13. Masalah yang sering muncul

| Gejala | Penyebab & solusi |
|---|---|
| `PREFLIGHT GAGAL` | Masih ada placeholder di `profile.yaml`/`screening.yaml`. Perbaiki sesuai daftar, cek dengan `preflight.py`. |
| `ECONNREFUSED 127.0.0.1:9222` | Chrome bot belum dibuka. Jalankan `start-chrome.bat`. |
| `Tidak bisa tersambung ke Chrome bot` / `Browser context management is not supported` | Chrome bot hidup tapi tidak bisa dipakai, atau port 9222 dipakai program lain. Tutup Chrome bot sepenuhnya (Mac: Cmd+Q), lalu klik **Buka Chrome bot** di dashboard. Kalau berulang, lihat baris "Yang menjawab di ..." di log. |
| Lowongan `blocked: true` / muncul "Just a moment..." | Cloudflare. Bot menunggu ~30 detik; kalau tetap, selesaikan captcha di tab Chrome yang dibiarkan terbuka, tunggu 5–10 menit, jangan jalankan berulang cepat. |
| LinkedIn 429 di `discover`/`enrich` | Terlalu cepat. Naikkan `linkedin_request_delay` (mis. 30), jalankan lagi besok. |
| `database is locked` | Ada proses lain yang masih jalan. Tutup jendela bot yang lain, tunggu 1 menit, jalankan lagi. |
| Bot berhenti: `? [radio] ...` atau `? [blocked] ...` | Pertanyaan belum ada aturannya / masuk `blocked_topics` → tambah aturan di `screening.yaml` atau submit manual di tab yang terbuka. |
| `tombol Easy Apply tidak muncul` | Lowongan LinkedIn itu tidak pakai Easy Apply (lamaran di situs perusahaan). Lihat `manual_list.py`. |
| `deskripsi kosong` / `sudah ditutup (expired)` | Lowongan sudah tidak tersedia; bot menandai `archived` dan lanjut. |
| Skor semua rendah | `profile.yaml`: `skills` dan `target_roles` belum sesuai isi CV. Tambah skill yang benar-benar kamu punya. |
| Tidak ada lowongan baru | Keyword di `config.yaml` terlalu sempit, lokasi di `lokasi_diterima` kurang, atau `search_max_age_days` terlalu kecil. Tambah keyword/lokasi atau naikkan umurnya. |
| `submit_unconfirmed` | Submit sudah diklik tapi tidak ada tulisan "terkirim". Cek riwayat lamaran & screenshot di `out/`. Kalau ternyata selalu terkirim, kalimat konfirmasi situsnya belum dikenal: lihat teks "setelah klik Submit" di layar dan tambahkan ke `_SENT` di `jobstreet_apply.py`. |
| `BATCH BERHENTI` | Login habis / captcha / Chrome mati. Bereskan di tab yang terbuka, lalu jalankan lagi. |
| Banyak lowongan `lokasi:luar` | Kotanya tidak ada di `lokasi_diterima`. Tambah kota, atau set `filter_lokasi: false`. |
| Sesi login habis | Login ulang di jendela Chrome bot, lalu jalankan ulang. |
| DB lama setelah update | `core.connect()` otomatis menambah kolom baru dan menyimpan backup `data/jobs.db.bak-*`. Cek kesehatan dengan `preflight.py --check-db`. |

---

### Update dari versi lama

`profile.yaml`, `screening.yaml`, dan `config.yaml` sekarang tidak ikut Git. Kalau kamu
sudah mengisinya, **salin dulu ketiganya ke luar folder** sebelum `git pull` atau
menimpa folder, lalu kembalikan `profile.yaml` dan `config.yaml` setelahnya.

`screening.yaml` versi lama menjawab "Yes" untuk banyak hal yang belum tentu benar
(PLC/SCADA, IoT, LLM di produksi, izin kerja di negara mana pun). Kalau kamu sudah
mengisi file lama, jangan dipakai lagi: biarkan versi baru dibuat otomatis lalu isi ulang lewat
dashboard. Cek juga lamaran lama berstatus `submitted`, karena versi lama bisa
mencatatnya walau sebenarnya gagal.

---

## 14. Etika & risiko (baca sebelum dipakai)

- Bot ini melamar **atas nama akunmu**. Semua data yang dikirim (CV, surat,
  jawaban) adalah tanggung jawab kamu. Jangan mengklaim pengalaman yang tidak
  kamu punya — biarkan `positive_fallback: false`.
- JobStreet/LinkedIn punya ketentuan penggunaan yang melarang otomasi. Risiko
  akun dibatasi/ditangguhkan tidak nol. Jeda manusiawi dan batas harian rendah
  mengurangi risiko tapi tidak menghilangkannya. Jangan pernah menurunkan jeda
  LinkedIn ke angka agresif.
- Pertanyaan EEO/data pribadi/legal (agama, gender, tanggal lahir, disabilitas,
  KTP/NPWP, sponsorship visa, izin mengemudi, potong gaji) ada di
  `blocked_topics` — bot berhenti dan kamu jawab manual.
- Jangan pakai untuk lowongan yang meminta data sensitif (KTP, rekening) di
  formulir pihak ketiga. Bot berhenti sendiri kalau formulir pindah ke situs lain
  (`external_site`) — itu tanda harus dilamar manual. Waspadai juga lowongan
  yang meminta biaya pendaftaran / kontak hanya via WhatsApp/Telegram.
- Privasi Windows: izin file 0600/0700 hanya berlaku penuh di macOS/Linux.
  Di Windows, lindungi folder project dengan akun Windows pribadi + BitLocker
  (atau atur ACL manual), karena `chmod` di Windows tidak membatasi user lain.
- File CV, `profile.yaml`, `screening.yaml`, token Google, dan database ada di
  laptop kamu saja dan sudah di-gitignore. Yang ikut Git hanya contoh kosong di
  `templates/`. **Jangan mengirim folder yang sudah kamu pakai ke orang lain**: isinya
  data pribadimu.

---

## 15. Portal tambahan (Dealls / Kalibrr / Karirhub / Himalayas)

`discover.py` bisa menarik lowongan dari **Dealls** (API JSON publik
`api.sejutacita.id`), **Kalibrr** (API JSON publik), **Karirhub** (agregator
lowongan Kemnaker yang juga memuat link Glints/platform lain), dan **Himalayas**
(lowongan remote global) selain LinkedIn. Aktifkan di `config.yaml`:

```yaml
portals:
  - linkedin
  - dealls      # opsional
  - kalibrr     # opsional
  - karirhub    # opsional
  - himalayas   # opsional (remote global, bahasa Inggris)
```

Catatan:
- Lamaran ke Dealls/Kalibrr **tidak** dikirim otomatis oleh bot (belum ada
  adapter form-nya) — bot hanya mencari, menilai, memilih CV, membuat surat,
  lalu menampilkannya lewat `manual_list.py` untuk kamu lamar manual.
- `enrich.py` hanya untuk LinkedIn; Dealls/Karirhub sudah membawa skill/workplace
  type di snippet, Kalibrr membawa salary/deskripsi singkat, Himalayas membawa
  deskripsi penuh.
- Hormati ketentuan platform: selalu buka link asli lowongan untuk melamar &
  jangan re-publish daftar lowongan ke platform lain (khususnya data Himalayas).

---

## 16. Bantuan AI (opsional)

Mati secara bawaan. Aktifkan di dashboard: **Pengaturan > AI**, pilih model, tempel API key milikmu,
lalu centang fiturnya.

| Fitur | Yang dilakukan |
|---|---|
| Nilai kecocokan lowongan | AI membaca iklan dan CV, memberi skor 0 sampai 100 dengan alasan. Skor ini menggantikan skor kata kunci; saringan lokasi, gaji, dan judul tetap berlaku |
| Tulis surat lamaran | Surat khusus per lowongan. Di JobStreet surat ini ikut terkirim otomatis |
| Sarankan jawaban | Tombol di menu Pertanyaan. Hanya mengisi kolomnya; kamu yang memeriksa dan menyimpan |

**Supaya tidak mengarang:** AI wajib menyertakan kutipan dari CV untuk klaim di surat. Kode mengecek
kutipan itu benar ada di CV dan setiap angka di surat berasal dari CV atau profil. Yang tidak lolos
diganti surat template. Pengecekan ini tidak bisa menangkap semua kalimat yang dilebih-lebihkan, jadi
baca beberapa surat pertama di menu Lowongan sebelum menjalankan lamaran otomatis.

### Model dan akun

| Model | Cara bayar |
|---|---|
| `opencode-go/deepseek-v4.1-flash` (bawaan) | Termasuk langganan OpenCode Go |
| `opencode/deepseek-v4.1-flash` | Saldo OpenCode, sekitar $0,005 per lowongan |
| `anthropic/claude-opus-5-6`, `claude-sonnet-5-6`, `claude-haiku-5-5` | Akun Anthropic |

Menyiapkan OpenCode: di Console buka **API keys > Create API key**, lalu di **Settings > Privacy**
pilih **Global** di bagian Regions. Tanpa itu DeepSeek ditolak.

**Model cadangan** dipakai kalau model utama gagal atau jatahnya habis, dan harus dari penyedia yang
berbeda. Akun OpenCode Go kedua sengaja tidak didukung sebagai cadangan:
[ketentuan OpenCode](https://opencode.ai/legal/terms-of-service) melarang memakai beberapa akun untuk
melewati batas pemakaian, dan pelanggaran bisa membuat akun dihentikan.

OpenCode Go [dirancang untuk coding agent](https://opencode.ai/docs/go/) dan lalu lintasnya dipantau.
AutoApply mengirim sedikit permintaan per hari dan memperkenalkan diri sebagai `AutoApply`, tetapi
pemakaian di luar coding tetap atas risikomu. Pilihan yang lebih aman: saldo OpenCode.

### Data dan biaya

**Yang dikirim ke penyedia model:** isi CV, profil, dan iklan lowongan. Nama, email, nomor telepon,
dan tautan dibuang dulu; data lain di CV (mis. alamat atau tanggal lahir) ikut terkirim. Untuk saran
jawaban, isi `screening.yaml` ikut dikirim, termasuk gaji. Pertanyaan di `blocked_topics` tidak
pernah dikirim. DeepSeek lewat OpenCode butuh region Global, jadi datanya bisa diproses di luar Eropa
dan AS, kemungkinan di China; menurut OpenCode
datanya tidak disimpan dan tidak dipakai melatih model. Claude Opus 5.6 menyimpan data 30 hari.

Pengaturan > AI menampilkan pemakaian nyata. `ai_daily_limit` (bawaan 10) membatasi lowongan yang
dinilai dan surat yang ditulis per 24 jam. Lowongan yang sama tidak diproses dua kali selama CV,
profil, dan iklannya tidak berubah.

API key disimpan di `secrets/`, terpisah dari `config.yaml` dan tidak ikut Git. Kalau AI gagal (key
ditolak, jatah habis, offline), bot tetap jalan dengan skor dan surat biasa.

---

## 17. Test & development

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q      # tanpa internet; tes alur browser butuh Chrome
.venv\Scripts\python.exe -m ruff check .   # lint
```

CI GitHub Actions (`.github/workflows/ci.yml`) menjalankan ruff + pytest di
setiap push/PR.

---

## 18. Perintah lengkap (referensi)

Semua dijalankan dari folder `autoapply`, pakai `.venv\Scripts\python.exe`.

```powershell
# Persiapan
.venv\Scripts\python.exe cv_index.py --scan
.venv\Scripts\python.exe cv_index.py --list
.venv\Scripts\python.exe preflight.py --check-db
.venv\Scripts\python.exe quickstart.py
.venv\Scripts\python.exe report.py
.venv\Scripts\python.exe tailor.py --top 3
.venv\Scripts\python.exe followup.py --days 7
.venv\Scripts\python.exe notify.py --dry-run
.venv\Scripts\python.exe housekeeping.py --archive-stale-days 30 --dry-run

# Portal tambahan (opsional, aktifkan di config.yaml portals)
.venv\Scripts\python.exe discover.py -p glints
.venv\Scripts\python.exe discover.py -p dealls
.venv\Scripts\python.exe discover.py -p kalibrr
.venv\Scripts\python.exe discover.py -p karirhub
.venv\Scripts\python.exe discover.py -p himalayas
.venv\Scripts\python.exe apply_portal.py --queue glints --limit 3
.venv\Scripts\python.exe ats_autofill.py --job linkedin:123456

# JobStreet
.venv\Scripts\python.exe jobstreet_cdp.py --pages 2
.venv\Scripts\python.exe jobstreet_detail.py --limit 60
.venv\Scripts\python.exe batch_apply.py --min-gap 90 --max-gap 240
.venv\Scripts\python.exe batch_apply.py --dry-run             # lihat antrean tanpa submit
.venv\Scripts\python.exe batch_apply.py --retry-failed        # coba ulang yang gagal teknis
.venv\Scripts\python.exe batch_apply.py --retry-review        # coba ulang needs_review
.venv\Scripts\python.exe jobstreet_apply.py --prepare jobstreet:96204509
.venv\Scripts\python.exe jobstreet_apply.py --submit  jobstreet:96204509

# LinkedIn
.venv\Scripts\python.exe discover.py -p linkedin
.venv\Scripts\python.exe enrich.py --limit 40
.venv\Scripts\python.exe apply_linkedin.py --probe 15
.venv\Scripts\python.exe apply_linkedin.py --queue
.venv\Scripts\python.exe apply_linkedin.py --list
.venv\Scripts\python.exe apply_linkedin.py --approve <JOB_ID>
.venv\Scripts\python.exe apply_linkedin.py --approve-many <ID1>,<ID2>

# Nilai ulang, surat, tailored CV, & prep wawancara
.venv\Scripts\python.exe score.py --rescore --top 10
.venv\Scripts\python.exe ai_review.py --limit 3              # butuh bantuan AI aktif
.venv\Scripts\python.exe coverletter.py --top 80
.venv\Scripts\python.exe coverletter.py --job jobstreet:96204509
.venv\Scripts\python.exe tailor.py --job linkedin:123456 --tailor
.venv\Scripts\python.exe interview_prep.py --job linkedin:123456

# Sinkronisasi email (read-only) & laporan
.venv\Scripts\python.exe email_sync.py --scan
.venv\Scripts\python.exe manual_list.py --min-score 55 --limit 10
.venv\Scripts\python.exe export_tracker.py
.venv\Scripts\python.exe google_tracker.py
```

---

## 19. Fitur Lanjutan

- **Blacklist perusahaan, cooldown, & deduplikasi lintas portal**: atur `exclude_companies`, `work_modes` (`remote`/`hybrid`/`onsite`), dan `employment_types` di **Pengaturan > Profil**, serta `dedup_cross_portal`, `company_cooldown_days`, dan `max_per_company` di **Pengaturan > Pencarian dan batas**. Lowongan yang tertahan cooldown terbuka lagi sendiri setelah masanya habis.
- **Glints, adapter portal, & Auto-Fill ATS eksternal**: aktifkan `glints` di pencarian; gunakan `apply_portal.py` (mode *prepare-until-review* untuk Glints/Dealls/Kalibrr; kalau portalnya ternyata langsung mengirim begitu tombol Lamar diklik, hasilnya dicatat sebagai terkirim dan ikut batas harian) dan tombol **Isi otomatis ATS** (`ats_autofill.py`) untuk Greenhouse, Lever, Workday, Ashby, dan Google Forms. Pilihan (dropdown, radio, centang) selalu kamu isi sendiri dan ditampilkan di daftar "Perlu diisi manual".
- **Multi-provider AI & Ollama lokal**: mendukung OpenAI, Google Gemini, Groq, OpenRouter, endpoint OpenAI-compatible custom, dan **Ollama lokal** (offline tanpa API key) di **Pengaturan > AI**.
- **Tailored CV (anti-halusinasi) & Interview Prep Brief**: tersedia di modal detail lowongan dan CLI (`tailor.py --tailor`, `interview_prep.py`), menyimpan hasil ke `out/tailored/` (`.md` & `.docx`) dan `out/briefs/`.
- **Mini-CRM, Kanban Board, & Kalender `.ics`**: kelola tahap lengkap (`Dibalas`, `Psikotes / Tes`, `Wawancara HR`, `Wawancara User`, `Offering`, `Diterima`, `Ditolak`, `Ghosted`), catatan, kontak rekruter, tawaran gaji, dan unduh jadwal wawancara `.ics` di menu **Lamaran > Kanban** atau tombol **CRM**.
- **Sinkronisasi kabar dari email (read-only)**: atur IMAP atau Gmail API (`google_auth.py --url --gmail`) di **Pengaturan > Notifikasi & Pemeliharaan**; email yang cocok masuk sebagai usulan di **Lamaran > Perlu tindakan** untuk disetujui manual. Kalau diaktifkan, pemindaian berjalan di akhir setiap proses Cari. Mode Gmail API hanya tersedia dari kode sumber; aplikasi terpasang memakai IMAP.
- **Notifikasi multi-channel, alert real-time, Telegram 2-arah, Rule Tester, & Backup/Restore ZIP**: atur Telegram (termasuk perintah `/status`, `/queue`, `/questions`, `/jawab`; hanya dari chat pribadimu, bukan grup), Discord Webhook, Email SMTP, Housekeeping, dan Backup/Restore 1-klik di **Pengaturan > Notifikasi & Pemeliharaan**, serta uji aturan regex di menu **Pertanyaan**.

