# DigiSurat

DigiSurat is a web-based application for archiving incoming and outgoing
letters (*surat masuk* and *surat keluar*), with automatic letter
classification using a K-Nearest Neighbor (KNN) model.

Each uploaded letter is classified into one of three categories:

- Surat Keputusan
- Surat Pemberitahuan
- Surat Undangan

## Classification method

Classification uses a single algorithm, **KNN**. The feature-extraction
technique (TF-IDF, Count Vectorizer, or Binary), the value of K, and the
distance metric (Euclidean, Manhattan, or Cosine) are configurable on the
**Pengaturan AI** page; TF-IDF with Cosine is the recommended pairing.

1. Letter text is extracted from the PDF (see "Supported files" below).
2. The text is converted to a feature vector with the configured technique.
3. The K nearest training documents are found with the configured metric.
4. The predicted category is the majority label among those neighbors.
   The upload result shows the neighbor votes, the value of K, and the
   classification time in milliseconds.

Training data: `datasets/dataset.csv` (150 rows, 50 per category), split
into 120 training rows and 30 test rows. Training also computes the mean
accuracy of a 5-fold stratified cross-validation. The **Pengaturan AI**
page shows the model status, the last training time, and the latest
evaluation accuracy. The admin dashboard chart (*Grafik Metrik Evaluasi*)
shows the evaluation metrics (accuracy, precision, recall, F1-score) from
the most recent training run, and the Akurasi Model card shows the
cross-validation accuracy when available; neither is affected by letters
uploaded to the archive.

## Roles

### Admin

- **Dashboard** — summary cards: Total Surat, Perlu Ditinjau,
  Surat Masuk/Keluar, and Akurasi Model (cross-validation accuracy when
  available), plus the evaluation-metrics chart and recent letters.
- **Manajemen Surat** — upload, edit, view, download, and delete letters,
  including a delete-all action. Letters can be filtered by category,
  letter type (Masuk/Keluar), review status, and date range.
- **Kategori Surat** — manage letter categories.
- **Manajemen User** — manage Admin and Karyawan accounts.
- **Pengaturan AI** — view the model status and latest evaluation
  accuracy, configure the feature-extraction technique, K, and distance
  metric in one form, and retrain the KNN model.
- **Laporan Arsip** — archive reports, exportable to PDF and Excel,
  including the average classification time.

### Karyawan (Employee)

Karyawan can browse the letter archive, view letter details, and download
letter files. Karyawan cannot upload, edit, or delete letters.

## Letter workflow

1. Admin uploads a letter in **Manajemen Surat** and selects its type:
   **Masuk** (received by the institution) or **Keluar** (issued/sent by
   the institution). The file is uploaded for archiving in both cases;
   the type is chosen manually and can be changed later via Edit.
   Letters archived before this feature existed default to Masuk.
2. The system extracts the text and classifies the letter automatically,
   showing the predicted category, confidence, neighbor votes, and
   classification time.
3. Letters classified with confidence below 60% are flagged
   **Perlu ditinjau** (needs review). After checking the category, the
   admin can mark the letter **Sudah ditinjau**; the confidence value is
   kept as a record. No retraining or re-upload is needed.
4. Duplicate letter numbers are rejected on upload.

## Supported files

- PDF with a text layer — text is read directly.
- Scanned (image-only) PDF — text is read with OCR (Tesseract with
  Indonesian language data, plus Poppler). Both programs must be
  installed on the machine running DigiSurat; they are not Python
  packages.
- DOCX and image files (JPG/PNG) are not supported.

Sample letters for testing are available from the upload dialog
(`static/contoh/`).

## Running locally

Requirements: Python, MySQL, and (for scanned PDFs) Tesseract OCR and
Poppler.

1. Create a MySQL database (default name `arsip_surat`) and import
   `database/arsip_surat.sql` if you want the seeded data.
2. Create a local `.env` file with `DB_HOST`, `DB_PORT`, `DB_USER`,
   `DB_PASSWORD`, `DB_NAME`, and your own `SECRET_KEY`. The `.env`
   file is never committed to this repository.
3. Create and activate a virtual environment, then install dependencies:

   ```powershell
   python -m venv .venv
   .venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

4. Start the application:

   ```powershell
   python app.py
   ```

   On Windows, `jalankan.bat` can be used as a shortcut. Then open
   `http://127.0.0.1:5000` in a browser.

## Demo Account

The following accounts can be used to access DigiSurat:

### Admin Account

Username: `admin@polibatam.ac.id`
Password: `admin123`

### Employee Account

Username: `karyawan@polibatam.ac.id`
Password: `karyawan123`

## Tech stack

Flask, Flask-Login, Flask-SQLAlchemy, MySQL (PyMySQL), scikit-learn,
pandas, Sastrawi, pdfplumber, pytesseract + pdf2image (OCR), reportlab,
and openpyxl.
