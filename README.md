# AutoApply — Lamaran Kerja Otomatis (JobStreet + LinkedIn)

Repo: <https://github.com/zhafrantsanyy/autoapplyjobs>

Bot yang mencari lowongan di **JobStreet** dan **LinkedIn**, mencocokkannya dengan
CV kamu, membuat surat lamaran, lalu melamar otomatis.

Semua jalan di **laptop kamu sendiri** (Windows). Tidak butuh VPS, tidak butuh
server, tidak butuh langganan apa pun.

---

## 1. Yang kamu butuhkan

| Kebutuhan | Keterangan |
|---|---|
| Windows 10 / 11 | Laptop/PC pribadi |
| Google Chrome | Browser yang dipakai untuk login JobStreet + LinkedIn |
| Python 3.11+ | https://www.python.org/downloads/ — centang **"Add python.exe to PATH"** saat install |
| Akun JobStreet | Akun yang sudah pernah melamar minimal 1x (supaya profil & CV tersimpan) |
| Akun LinkedIn | Akun normal, sudah login di Chrome |
| File CV (PDF) | 1 sampai 4 versi, misal: CV data, CV marketing, CV engineer |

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
├─ start-chrome.bat     ← buka Chrome untuk bot
├─ jalan.bat            ← jalankan seluruh pipeline
├─ profile.yaml         ← EDIT: profil & skill kamu
├─ screening.yaml       ← EDIT: jawaban pertanyaan screening
├─ config.yaml          ← pengaturan pencarian & batas harian
├─ cv/                  ← TARUH file PDF CV kamu di sini
├─ out/                 ← hasil: surat lamaran, screenshot bukti
├─ data/jobs.db         ← database lowongan (dibuat otomatis)
├─ cv_index.py          ← baca CV jadi data
├─ discover.py          ← cari lowongan LinkedIn
├─ jobstreet_cdp.py     ← cari lowongan JobStreet
├─ jobstreet_detail.py  ← ambil deskripsi lowongan JobStreet
├─ score.py             ← nilai lowongan & pilih CV terbaik
├─ coverletter.py       ← buat surat lamaran per lowongan
├─ batch_apply.py       ← lamar otomatis di JobStreet
├─ apply_linkedin.py    ← lamar LinkedIn (Easy Apply, dengan approval)
├─ manual_list.py       ← daftar lowongan yang harus dilamar manual
└─ export_tracker.py    ← ekspor ke Excel (.xlsx)
```

---

## 3. Install (sekali saja)

Double-click **`setup.bat`**. Dia akan:

- membuat virtualenv `.venv`
- meng-install `playwright`, `requests`, `pyyaml`, `pymupdf`, `openpyxl`
- membuat folder `data/` dan `out/`

Kalau berhasil, di akhir muncul `semua library OK`.

---

## 4. Login JobStreet & LinkedIn di Chrome khusus bot

Double-click **`start-chrome.bat`**. Akan terbuka jendela Chrome baru dengan
profil terpisah (`C:\Users\KAMU\chrome-jobapply`) dan port debug 9222.

Di jendela Chrome itu:

1. Buka `https://id.jobstreet.com` → login.
2. Buka `https://www.linkedin.com` → login.
3. Pastikan profil JobStreet kamu sudah punya **CV tersimpan** dan
   profil LinkedIn sudah lengkap (bagian *Resume/CV*).

**Penting:**
- Jendela Chrome ini harus tetap terbuka selama bot jalan.
- Jangan logout. Login sekali, bot pakai sesi itu terus.
- Jangan pakai Chrome biasa untuk login — bot pakai profil `chrome-jobapply`.

Cek cepat bahwa port debug hidup: buka `http://127.0.0.1:9222/json/version`
di Chrome mana pun. Kalau muncul JSON berisi `Browser: Chrome/...`, berarti siap.

---

## 5. Isi profil kamu — `profile.yaml`

Buka dengan Notepad / VS Code. Ganti minimal:

```yaml
nama: "Nama Lengkap Kamu"
email: "emailkamu@gmail.com"
telepon: "+62 8xx xxxx xxxx"

target_roles:          # posisi yang kamu cari
  - digital marketing
  - seo specialist

tahun_pengalaman: 2
level: "mid"           # junior | mid | senior

skills:                # skill kamu, makin sesuai CV makin bagus skornya
  - python
  - seo
  - google ads

lokasi_diterima:       # kota yang kamu mau
  - jakarta
  - remote

dealbreaker:           # kata di judul lowongan → langsung dilewati
  - "intern"
  - "magang"
```

Bagian `dealbreaker` sangat penting: tambahkan kata yang membuat kamu tidak mau
melamar (misal `"mandarin"`, `"sales"`, `"admin"`).

---

## 6. Isi jawaban screening — `screening.yaml`

Ini aturan untuk menjawab pertanyaan yang muncul saat melamar
("Berapa gaji yang diharapkan?", "Apakah punya gelar S1?", dll).

**Wajib diganti (cari dan edit):**

| Baris | Ganti jadi |
|---|---|
| `expected_salary_text` | ekspektasi gaji, mis. `"Rp 8 million"` |
| `years_experience_text` | pengalaman kerja, mis. `"2 years"` |
| `qualification_text` | pendidikan terakhir, mis. `"Bachelor Degree (S1)"` |
| `value: "10000000"` (beberapa baris) | angka gaji yang kamu mau (dalam rupiah penuh) |
| `- match: "^school"` → `value:` | nama universitasmu |
| `current company` → `value:` | nama perusahaan kamu sekarang |
| `current title` → `value:` | jabatan kamu sekarang |
| `current location` → `value:` | kota kamu |

**Cara kerja aturannya:**
- Setiap `match` adalah pola (regex, case-insensitive) yang dicocokkan ke teks
  pertanyaan. Kalau cocok → dijawab sesuai `value`.
- Pertanyaan yang **tidak cocok** aturan mana pun → bot **berhenti** dan
  meninggalkan lowongan itu di status *needs_review*. Bot tidak mengarang jawaban.
- `positive_fallback: true` → pertanyaan bentuk Ya/Tidak yang tidak dikenal
  otomatis dijawab **"Ya"**. Ini menguntungkan (lebih banyak lamaran lolos), tapi
  artinya bot bisa mengklaim pengalaman yang belum tentu kamu punya.
  Kalau tidak nyaman, ubah menjadi `false`.

**Tips:** tambahkan aturan sendiri saat bot berhenti di pertanyaan yang sering
muncul. Formatnya:

```yaml
  - match: "pertanyaan|pola regex"
    value: "Jawaban"
```

---

## 7. Taruh CV

Copy file PDF CV kamu ke folder `cv/`. Boleh 1–4 file, nama bebas, misal:

```
cv/cv-marketing.pdf
cv/cv-data-analyst.pdf
```

Lalu jalankan sekali (buka PowerShell di folder autoapply):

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

---

## 8. Jalankan

Pastikan jendela Chrome dari `start-chrome.bat` masih terbuka dan sudah login.

Double-click **`jalan.bat`**. Urutannya:

1. `jobstreet_cdp.py` — cari lowongan JobStreet (2 halaman × semua keyword)
2. `jobstreet_detail.py` — ambil deskripsi (untuk skor & surat)
3. `discover.py` + `enrich.py` — cari lowongan LinkedIn
4. `score.py` — nilai semua lowongan, pilih CV terbaik per lowongan
5. `coverletter.py` — buat surat lamaran
6. `batch_apply.py` — **lamar otomatis di JobStreet** (jeda 90–240 detik antar lamaran)
7. `apply_linkedin.py --probe` — cek lowongan LinkedIn mana yang punya tombol Easy Apply
8. `apply_linkedin.py --queue` — isi formulir Easy Apply **sampai halaman Review** (belum dikirim)
9. `apply_linkedin.py --list` — lihat daftar yang menunggu persetujuanmu

### Mengirim lamaran LinkedIn

LinkedIn **tidak** dikirim otomatis. Bot menyiapkan sampai halaman Review
(termasuk upload CV, jawaban pertanyaan, surat lamaran), lalu kamu putuskan:

```powershell
.venv\Scripts\python.exe apply_linkedin.py --list
.venv\Scripts\python.exe apply_linkedin.py --approve <JOB_ID>
```

Screenshot bukti tersimpan di `out/li-done-<JOB_ID>.png`.

### Kalau bot berhenti di sebuah pertanyaan

Bot menulis ke layar mis.:

```
? [radio] Do you have experience using Tensorflow Software?
```

Itu artinya pertanyaan itu belum ada aturannya. Pilihanmu:

- tambahkan aturan di `screening.yaml` lalu jalankan ulang, atau
- klik **Submit** manual di tab Chrome yang dibiarkan terbuka.

---

## 9. Batas harian & jeda (penting agar akun aman)

Di `config.yaml`:

```yaml
daily_apply_limit: 50      # maksimal lamaran per 24 jam (bisa diturunkan)
```

Jeda antar lamaran JobStreet diatur di `batch_apply.py` lewat `--min-gap` dan
`--max-gap` (satuan detik). Default `jalan.bat` pakai 90–240 detik.

Saran: mulai dari `daily_apply_limit: 15`, lihat 2–3 hari apakah aman, baru naik.
Bot ini melamar dengan akun kamu sendiri — kalau terlalu agresif, akun bisa
dibatasi JobStreet/LinkedIn.

---

## 10. Otomatis tiap hari (opsional)

Windows Task Scheduler, jalankan sekali di PowerShell (ganti path):

```powershell
$folder = "$env:USERPROFILE\autoapply"
$action = New-ScheduledTaskAction -Execute "$folder\jalan.bat" -WorkingDirectory $folder
$trigger = New-ScheduledTaskTrigger -Daily -At 9am
Register-ScheduledTask -TaskName "AutoApplyHarian" -Action $action -Trigger $trigger -Force
```

Syaratnya: laptop menyala jam 9 dan Chrome bot sudah terbuka + login.

---

## 11. Lihat hasil

- `out/coverletters/jobstreet-<id>.md` — surat lamaran
- `out/apply-done-<id>.png` — bukti lamaran JobStreet
- `out/li-done-<id>.png` — bukti lamaran LinkedIn
- `out/questions.jsonl` — semua pertanyaan screening + jawabannya (audit)
- Daftar yang harus dilamar manual (lamaran dialihkan ke situs perusahaan):

```powershell
.venv\Scripts\python.exe manual_list.py --min-score 55 --limit 10
```

- Ekspor semua lamaran ke Excel:

```powershell
.venv\Scripts\python.exe export_tracker.py
```
→ `out/job-application-tracker.xlsx`

---

## 12. Masalah yang sering muncul

| Gejala | Penyebab & solusi |
|---|---|
| `ECONNREFUSED 127.0.0.1:9222` | Chrome bot belum dibuka. Jalankan `start-chrome.bat`. |
| Lowongan `blocked: true` / muncul "Just a moment..." | Cloudflare. Tunggu 5–10 menit, jangan jalankan berulang cepat. Pastikan login di Chrome bot dan tidak pakai VPN aneh. |
| `database is locked` | Ada proses lain yang masih jalan. Tutup jendela bot yang lain, tunggu 1 menit, jalankan lagi. |
| Bot berhenti: `? [radio] ...` | Pertanyaan belum ada aturannya → tambah di `screening.yaml` atau submit manual di tab yang terbuka. |
| `tombol Easy Apply tidak muncul` | Lowongan LinkedIn itu tidak pakai Easy Apply (lamaran di situs perusahaan). Lihat `manual_list.py`. |
| `deskripsi kosong` / `sudah ditutup (expired)` | Lowongan sudah tidak tersedia; bot menandai `archived` dan lanjut. |
| Skor semua rendah | `profile.yaml`: `skills` dan `target_roles` belum sesuai isi CV. Tambah skill yang benar-benar kamu punya. |
| Tidak ada lowongan baru | Keyword di `config.yaml` terlalu sempit, atau lokasi di `lokasi_diterima` kurang. Tambah keyword/lokasi. |

---

## 13. Etika & risiko (baca sebelum dipakai)

- Bot ini melamar **atas nama akunmu**. Semua data yang dikirim (CV, surat,
  jawaban) adalah tanggung jawab kamu. Jangan mengklaim pengalaman yang tidak
  kamu punya — `positive_fallback: true` bisa membuat itu terjadi tanpa kamu sadari.
- JobStreet/LinkedIn punya ketentuan penggunaan. Otomasi agresif berisiko akun
  dibatasi/ditangguhkan. Jeda manusiawi dan batas harian rendah mengurangi risiko
  tapi tidak menghilangkannya.
- Jangan pakai untuk lowongan yang meminta data sensitif (KTP, rekening) di
  formulir pihak ketiga. Bot berhenti sendiri kalau formulir pindah ke situs lain
  (`external_site`) — itu tanda harus dilamar manual.
- Bot hanya jalan di laptop kamu; tidak ada data yang dikirim ke server kami.

---

## 14. Perintah lengkap (referensi)

Semua dijalankan dari folder `autoapply`, pakai `.venv\Scripts\python.exe`.

```powershell
# CV
.venv\Scripts\python.exe cv_index.py --scan
.venv\Scripts\python.exe cv_index.py --list

# JobStreet
.venv\Scripts\python.exe jobstreet_cdp.py --pages 2
.venv\Scripts\python.exe jobstreet_detail.py --limit 60
.venv\Scripts\python.exe batch_apply.py --min-score 45 --min-gap 90 --max-gap 240
.venv\Scripts\python.exe batch_apply.py --dry-run          # lihat antrean tanpa melamar

# LinkedIn
.venv\Scripts\python.exe discover.py -p linkedin
.venv\Scripts\python.exe enrich.py
.venv\Scripts\python.exe apply_linkedin.py --probe 15 --min-score 45
.venv\Scripts\python.exe apply_linkedin.py --queue 3 --min-score 45
.venv\Scripts\python.exe apply_linkedin.py --list
.venv\Scripts\python.exe apply_linkedin.py --approve <JOB_ID>

# Nilai ulang & surat
.venv\Scripts\python.exe score.py --rescore --top 10
.venv\Scripts\python.exe coverletter.py --top 80

# Laporan
.venv\Scripts\python.exe manual_list.py --min-score 55 --limit 10
.venv\Scripts\python.exe export_tracker.py
```
