Taruh file PDF CV kamu di folder ini.
Contoh nama:
  cv-marketing.pdf
  cv-data.pdf

Setelah menaruh CV, jalankan dari folder induk (autoapply):
  .venv\Scripts\python.exe cv_index.py --scan
  .venv\Scripts\python.exe cv_index.py --list

Kalau label/skill hasil deteksi otomatis kurang pas, buat file cvs.yaml
di folder ini dengan format:

  "cv-data.pdf":
    label: "Data Analyst"
    roles: ["data analyst", "business analyst"]
    skills: ["sql", "python", "excel", "tableau"]
    level: junior
