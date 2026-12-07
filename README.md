# CBT Ujian Sekolah (100% Offline LAN — Windows & Android)

Aplikasi Computer-Based Test (CBT) sekolah berbasis **Python Flask + SQLite (WAL)** yang berjalan **100% offline** di jaringan lokal (Wi-Fi/LAN/Hotspot). Server berjalan di komputer **Windows**, dan dapat diakses langsung dari browser **Windows, Chromebook, maupun HP Android** (baik antarmuka **Siswa** maupun **Guru/Admin**).

## Fitur Utama
- **Manajemen Siswa & Kode Unik (`SW-XXXXXX`)**: Setiap siswa yang diinput (manual maupun impor Excel) otomatis mendapat kode unik permanen agar nilai tidak tertukar meski nama sama.
- **Isolasi Kelas & Kode Unik Kelas (`KLS-XXXX`)**: Setiap kelas (misal *Kelas 5*, *Kelas 6*) memiliki kode unik sendiri. Paket ujian dan soal difokuskan per kode unik kelas sehingga soal antar kelas tidak bercampur.
- **4 Tipe Soal + Gambar Lokal Offline**: Pilihan Ganda (`PG`), Benar-Salah (`BS`), Menjodohkan bergambar per baris (`MJ`), dan Isian Singkat (`IS`).
- **Sinkronisasi Ruang Lingkup Materi & Tujuan Pembelajaran (TP)**: Kolom `ruang_lingkup` dan `tujuan_pembelajaran` tersedia langsung di template Excel (Kolom B & C), form input soal, antarmuka ujian siswa, dan rekap penilaian.
- **Hapus Soal Satuan & Global**: Hapus soal satu per satu, hapus semua soal per paket, atau hapus global seluruh soal milik kelas tertentu (misal khusus Kelas 5 atau Kelas 6).
- **Halaman Penilaian per TP & Skor Final Akhir (`/hasil.html`)**: Rapor capaian tiap TP + Skor Final Akhir (skala 0–100) untuk siswa & guru, siap cetak PDF maupun ekspor Excel (`.xlsx`).
- **Responsif Android (Siswa & Guru/Admin)**: Layout adaptif mobile, tombol ramah sentuhan, tabel scrollable halus, serta proteksi layar penuh yang aman di browser Android.

---

## Cara Deploy & Menjalankan di OS Windows

### 1. Persyaratan
- Windows 10 / Windows 11
- Python 3.10+ terinstal (centang *Add Python to PATH* saat instalasi)

### 2. Buka Port Firewall (Sekali Saja — untuk Akses HP Android via Wi-Fi/LAN)
Klik kanan **`Buka_Firewall_Android_LAN.bat`** → pilih **Run as Administrator**.

### 3. Jalankan Server CBT
Klik ganda **`Mulai_Server_CBT.bat`** (atau jalankan lewat PowerShell):
```powershell
.\.venv\Scripts\python.exe backend\app.py
```
Server akan otomatis:
1. Membuat virtual environment `.venv` dan menginstal dependensi dari `backend/requirements.txt` (jika belum ada).
2. Menginisialisasi database lokal `database/cbt_offline.db` (SQLite WAL).
3. Membuka `http://localhost:5000` di browser Windows dan menampilkan alamat IP LAN (misal `http://192.168.1.10:5000`).

---

## Cara Menggunakan di HP Android (Siswa & Guru/Admin)
1. Hubungkan HP Android ke **Wi-Fi / Hotspot yang sama** dengan komputer server Windows.
2. Buka **Google Chrome** di Android, lalu ketik alamat IP LAN yang tampil di terminal atau header Dasbor Admin (contoh: `http://192.168.1.10:5000`).
3. **Untuk Siswa**: Login menggunakan **Kode Unik Siswa (`SW-XXXXXX`)** atau NISN, Password, dan Token Ujian (6 karakter).
4. **Untuk Guru/Admin**: Pilih tab **Login Guru / Admin** untuk memantau ujian, mengelola siswa/kelas, membuat paket, mengatur TP, hingga melihat rekap nilai per TP langsung dari HP Android.
5. *(Opsional)* Di Chrome Android, ketuk menu **⋮ → Tambahkan ke layar utama** agar terbuka seperti aplikasi.

---

## Akun Default (Seed Awal)
- **Admin / Guru**: Username `admin` | Password `admin123`
- **Contoh Siswa**: NISN `0081234567` (atau Kode Unik yang tampil di tab *Data Siswa & Kelas*) | Password `123456` | Token Paket Awal `CBT123`
