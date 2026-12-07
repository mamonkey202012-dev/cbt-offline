PRAGMA journal_mode = WAL;
PRAGMA busy_timeout = 5000;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS kelas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kode_kelas TEXT UNIQUE,
    nama_kelas TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kode_unik TEXT UNIQUE,
    username_nisn TEXT NOT NULL UNIQUE,
    password TEXT NOT NULL,
    nama_lengkap TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('ADMIN_GURU', 'SISWA')),
    kelas TEXT DEFAULT '-'
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    role TEXT NOT NULL,
    sesi_ujian_id INTEGER NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS paket_ujian (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kode_ujian TEXT NOT NULL UNIQUE,
    judul_ujian TEXT NOT NULL,
    mapel TEXT NOT NULL,
    kelas_target TEXT NOT NULL DEFAULT 'SEMUA',
    kode_kelas TEXT DEFAULT '',
    durasi_menit INTEGER NOT NULL DEFAULT 60,
    token_ujian TEXT NOT NULL UNIQUE,
    status_ujian TEXT NOT NULL DEFAULT 'AKTIF' CHECK (status_ujian IN ('AKTIF', 'NONAKTIF')),
    acak_soal INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS tujuan_pembelajaran (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paket_id INTEGER NOT NULL,
    ruang_lingkup TEXT NOT NULL,
    tujuan_pembelajaran TEXT NOT NULL,
    UNIQUE(paket_id, ruang_lingkup, tujuan_pembelajaran),
    FOREIGN KEY (paket_id) REFERENCES paket_ujian(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS bank_soal (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paket_id INTEGER NOT NULL,
    tipe_soal TEXT NOT NULL CHECK (tipe_soal IN ('PG', 'BS', 'MJ', 'IS')),
    pertanyaan TEXT NOT NULL,
    gambar_url TEXT DEFAULT '',
    opsi_json TEXT NOT NULL,
    kunci_json TEXT NOT NULL,
    bobot_skor REAL NOT NULL DEFAULT 10.0,
    ruang_lingkup TEXT DEFAULT '',
    tujuan_pembelajaran TEXT DEFAULT '',
    kelas TEXT DEFAULT '',
    kode_kelas TEXT DEFAULT '',
    FOREIGN KEY (paket_id) REFERENCES paket_ujian(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS sesi_ujian_siswa (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paket_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    waktu_mulai DATETIME NOT NULL,
    waktu_batas DATETIME NOT NULL,
    waktu_selesai DATETIME NULL,
    status TEXT NOT NULL DEFAULT 'MENGERJAKAN' CHECK (status IN ('MENGERJAKAN', 'SELESAI', 'TERKUNCI')),
    jumlah_pelanggaran INTEGER NOT NULL DEFAULT 0,
    skor_akhir REAL NOT NULL DEFAULT 0.0,
    skor_maksimal REAL NOT NULL DEFAULT 0.0,
    nilai_final REAL NOT NULL DEFAULT 0.0,
    rekap_tp_json TEXT DEFAULT '[]',
    detail_jawaban_json TEXT DEFAULT '{}',
    UNIQUE(paket_id, user_id),
    FOREIGN KEY (paket_id) REFERENCES paket_ujian(id) ON DELETE CASCADE,
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_tp_paket ON tujuan_pembelajaran(paket_id);
CREATE INDEX IF NOT EXISTS idx_bank_soal_paket ON bank_soal(paket_id);
CREATE INDEX IF NOT EXISTS idx_sesi_paket_user ON sesi_ujian_siswa(paket_id, user_id);
