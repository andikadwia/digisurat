"""
DigiSurat AI Engine
Pipeline: upload dataset → preprocess → TF-IDF → train KNN → save .pkl
Feature: extract_pdf_fields — otomatis baca teks PDF dan parsing field surat
"""

import json
import os
import re
import time
from datetime import datetime

try:
    import pdfplumber  # type: ignore
    _PDF_AVAILABLE = True
except ImportError:
    _PDF_AVAILABLE = False

try:
    import pytesseract  # type: ignore
    from pdf2image import convert_from_path  # type: ignore
    _OCR_AVAILABLE = True
    if os.name == 'nt':
        for _tess_path in (
            r'C:\Program Files\Tesseract-OCR\tesseract.exe',
            r'C:\Program Files (x86)\Tesseract-OCR\tesseract.exe',
        ):
            if os.path.isfile(_tess_path):
                pytesseract.pytesseract.tesseract_cmd = _tess_path
                break
except ImportError:
    _OCR_AVAILABLE = False

import joblib
import numpy as np
import pandas as pd
from Sastrawi.Stemmer.StemmerFactory import StemmerFactory  # type: ignore
from Sastrawi.StopWordRemover.StopWordRemoverFactory import StopWordRemoverFactory  # type: ignore
from sklearn.feature_extraction.text import CountVectorizer, TfidfVectorizer
from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score
from sklearn.model_selection import StratifiedKFold, cross_val_score, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.neighbors import KNeighborsClassifier

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODELS_DIR = os.path.join(BASE_DIR, 'models')
DATASETS_DIR = os.path.join(BASE_DIR, 'datasets')
METADATA_PATH = os.path.join(MODELS_DIR, 'metadata.json')

VECTORIZER_PATH = os.path.join(MODELS_DIR, 'tfidf_vectorizer.pkl')
KNN_MODEL_PATH = os.path.join(MODELS_DIR, 'knn.pkl')

DEFAULT_CONFIG = {
    'vectorizer': 'tfidf',
    'knn_k': 11,
    'knn_metric': 'euclidean',
    'active_param': 'preprocessing',
}

VALID_ACTIVE_PARAMS = {'preprocessing', 'knn'}
VALID_TARGETS = {'preprocessing', 'knn'}

# Nilai lama dari sebelum Naive Bayes dihapus -> padanannya di sistem KNN saja.
_LEGACY_ACTIVE_PARAMS = {'naive_bayes': 'knn', 'both': 'knn'}


def normalize_active_param(value):
    """Petakan nilai parameter lama (Naive Bayes) ke parameter KNN yang valid."""
    return _LEGACY_ACTIVE_PARAMS.get(value, value)

TEXT_COLUMNS = ['teks', 'text', 'perihal', 'isi', 'content']
LABEL_COLUMNS = ['kategori', 'label', 'category', 'kelas']


def ensure_dirs():
    os.makedirs(MODELS_DIR, exist_ok=True)
    os.makedirs(DATASETS_DIR, exist_ok=True)


def _get_stemmer():
    return StemmerFactory().create_stemmer()


def _get_stopwords():
    return StopWordRemoverFactory().create_stop_word_remover()


def preprocess_text(text):
    if not isinstance(text, str):
        text = str(text) if text is not None else ''
    text = text.lower().strip()
    text = re.sub(r'[^a-z0-9\s]', ' ', text)
    text = re.sub(r'\s+', ' ', text).strip()
    if not text:
        return ''
    stopwords = _get_stopwords()
    stemmer = _get_stemmer()
    filtered = stopwords.remove(text)
    tokens = [t for t in filtered.split() if t]
    return ' '.join(stemmer.stem(t) for t in tokens)


def load_metadata():
    ensure_dirs()
    if os.path.exists(METADATA_PATH):
        with open(METADATA_PATH, 'r', encoding='utf-8') as f:
            return json.load(f)
    return {
        'trained': False,
        'last_trained': None,
        'total_samples': 0,
        'config': DEFAULT_CONFIG.copy(),
        'metrics': {},
        'best_model': None,
        'labels': [],
    }


def save_metadata(metadata):
    ensure_dirs()
    with open(METADATA_PATH, 'w', encoding='utf-8') as f:
        json.dump(metadata, f, ensure_ascii=False, indent=2)


def _detect_columns(df):
    text_col = next((c for c in TEXT_COLUMNS if c in df.columns), None)
    label_col = next((c for c in LABEL_COLUMNS if c in df.columns), None)

    if text_col and label_col:
        return text_col, label_col

    cols_lower = {c.lower(): c for c in df.columns}
    text_col = next((cols_lower[k] for k in TEXT_COLUMNS if k in cols_lower), None)
    label_col = next((cols_lower[k] for k in LABEL_COLUMNS if k in cols_lower), None)

    if text_col and label_col:
        return text_col, label_col

    if len(df.columns) >= 2:
        return df.columns[0], df.columns[1]

    raise ValueError(
        'Format dataset tidak valid. Kolom wajib: perihal/teks + kategori/label.'
    )


def load_dataset(file_path):
    ext = os.path.splitext(file_path)[1].lower()
    if ext == '.csv':
        df = pd.read_csv(file_path)
    elif ext in ('.xlsx', '.xls'):
        df = pd.read_excel(file_path)
    elif ext == '.json':
        df = pd.read_json(file_path)
    else:
        raise ValueError('Format file tidak didukung. Gunakan CSV, XLSX, atau JSON.')

    text_col, label_col = _detect_columns(df)
    df = df[[text_col, label_col]].copy()
    df.columns = ['teks', 'kategori']
    df['teks'] = df['teks'].astype(str).str.strip()
    df['kategori'] = df['kategori'].astype(str).str.strip()
    df = df[(df['teks'] != '') & (df['kategori'] != '')]
    df = df.drop_duplicates()

    if len(df) < 6:
        raise ValueError('Dataset minimal 6 baris data valid untuk pelatihan.')

    return df


def _build_vectorizer(config):
    method = config.get('vectorizer', 'tfidf')
    if method == 'count':
        return CountVectorizer()
    if method == 'bow':
        return CountVectorizer(binary=True)
    return TfidfVectorizer()


def _build_knn_model(config):
    metric_map = {
        'euclidean': 'minkowski',
        'manhattan': 'manhattan',
        'cosine': 'cosine',
    }
    return KNeighborsClassifier(
        n_neighbors=int(config.get('knn_k', 11)),
        metric=metric_map.get(config.get('knn_metric', 'euclidean'), 'minkowski'),
    )


def _cross_validate(X_raw, y, config, folds=5):
    """Validasi silang k-fold (stratified) di atas seluruh dataset.

    Evaluasi tambahan supaya angka akurasi tidak hanya bertumpu pada satu
    kali split latih/uji. Mengembalikan None bila dataset terlalu kecil
    untuk jumlah fold, atau bila evaluasi gagal — pelatihan utama tidak
    boleh gagal karena langkah ini.
    """
    try:
        counts = pd.Series(y).value_counts()
        if len(counts) < 2 or int(counts.min()) < folds:
            return None
        pipeline = Pipeline([
            ('vectorizer', _build_vectorizer(config)),
            ('knn', _build_knn_model(config)),
        ])
        skf = StratifiedKFold(n_splits=folds, shuffle=True, random_state=42)
        scores = cross_val_score(pipeline, X_raw, y, cv=skf, scoring='accuracy')
        return {
            'folds': folds,
            'mean_accuracy': round(float(scores.mean()), 4),
            'std_accuracy': round(float(scores.std()), 4),
            'fold_accuracies': [round(float(s), 4) for s in scores],
        }
    except Exception:
        return None


def get_dataset_info():
    """Info dataset bawaan (datasets/dataset.csv): total, per label, split 80/20."""
    try:
        dataset_path = os.path.join(DATASETS_DIR, 'dataset.csv')
        if not os.path.exists(dataset_path):
            return None
        df = load_dataset(dataset_path)
        total = len(df)
        per_label = {str(k): int(v) for k, v in df['kategori'].value_counts().items()}
        test_n = int(round(total * 0.2))
        return {
            'file': 'dataset.csv',
            'total': total,
            'per_label': per_label,
            'train': total - test_n,
            'test': test_n,
        }
    except Exception:
        return None


def _metric_kwargs(y_test):
    labels = sorted(set(y_test))
    average = 'weighted' if len(labels) > 2 else 'binary'
    return {'average': average, 'zero_division': 0, 'labels': labels}


def _evaluate_model(model, X_test, y_test):
    y_pred = model.predict(X_test)
    kwargs = _metric_kwargs(y_test)
    return {
        'accuracy': round(accuracy_score(y_test, y_pred), 4),
        'precision': round(precision_score(y_test, y_pred, **kwargs), 4),
        'recall': round(recall_score(y_test, y_pred, **kwargs), 4),
        'f1': round(f1_score(y_test, y_pred, **kwargs), 4),
    }


def _pick_best_model(metrics):
    if not metrics:
        return None
    scores = {}
    for name, m in metrics.items():
        scores[name] = (m['f1'] + m['accuracy']) / 2
    return max(scores, key=scores.get)


def _resolve_train_targets(target):
    target = normalize_active_param(target or 'preprocessing')
    if target not in VALID_TARGETS:
        raise ValueError('Parameter aktif tidak valid.')
    if target == 'preprocessing':
        return {'knn'}
    return {target}


def train_models(dataset_path, config=None, target=None):
    ensure_dirs()
    config = {**DEFAULT_CONFIG, **(config or {})}
    train_targets = _resolve_train_targets(target or config.get('active_param'))
    df = load_dataset(dataset_path)

    df['teks_bersih'] = df['teks'].apply(preprocess_text)
    df = df[df['teks_bersih'] != '']
    if len(df) < 6:
        raise ValueError('Setelah preprocessing, data latih kurang dari 6 baris.')

    X_raw = df['teks_bersih'].tolist()
    y = df['kategori'].tolist()
    labels = sorted(set(y))

    test_size = 0.2 if len(df) >= 15 else max(1 / len(df), 0.15)
    stratify = y if len(set(y)) > 1 and min(pd.Series(y).value_counts()) >= 2 else None

    X_train_raw, X_test_raw, y_train, y_test = train_test_split(
        X_raw, y, test_size=test_size, random_state=42, stratify=stratify
    )

    vectorizer = _build_vectorizer(config)
    X_train = vectorizer.fit_transform(X_train_raw)
    X_test = vectorizer.transform(X_test_raw)
    joblib.dump(vectorizer, VECTORIZER_PATH)

    existing = load_metadata()
    metrics = dict(existing.get('metrics', {}))

    # Naive Bayes dihapus: hanya KNN yang dilatih. Bersihkan sisa metrik
    # dan file model lama bila masih ada dari pelatihan sebelumnya.
    metrics.pop('naive_bayes', None)
    _stale_nb = os.path.join(MODELS_DIR, 'naive_bayes.pkl')
    if os.path.exists(_stale_nb):
        os.remove(_stale_nb)

    if 'knn' in train_targets:
        knn_model = _build_knn_model(config)
        knn_model.fit(X_train, y_train)
        joblib.dump(knn_model, KNN_MODEL_PATH)
        metrics['knn'] = _evaluate_model(knn_model, X_test, y_test)
    else:
        metrics.pop('knn', None)
        if os.path.exists(KNN_MODEL_PATH):
            os.remove(KNN_MODEL_PATH)

    cv_result = _cross_validate(X_raw, y, config) if 'knn' in metrics else None

    best_model = _pick_best_model(metrics)
    trained_algorithms = ['knn'] if 'knn' in metrics else []

    metadata = {
        'trained': len(trained_algorithms) > 0,
        'last_trained': datetime.now().strftime('%d %B %Y, %H:%M'),
        'total_samples': len(df),
        'config': config,
        'metrics': metrics,
        'cv': cv_result,
        'best_model': best_model,
        'labels': labels,
        'dataset_file': os.path.basename(dataset_path),
        'last_trained_target': sorted(train_targets),
    }
    save_metadata(metadata)

    return metadata


def get_config():
    metadata = load_metadata()
    config = dict(metadata.get('config', DEFAULT_CONFIG.copy()))
    if config.get('active_param') not in VALID_ACTIVE_PARAMS:
        config['active_param'] = normalize_active_param(config.get('active_param')) \
            if config.get('active_param') in _LEGACY_ACTIVE_PARAMS else 'preprocessing'
    return config


def update_config(new_config, active_param=None):
    metadata = load_metadata()
    config = {**DEFAULT_CONFIG, **metadata.get('config', {}), **new_config}

    if active_param:
        active_param = normalize_active_param(active_param)
        if active_param not in VALID_ACTIVE_PARAMS:
            raise ValueError('Parameter aktif tidak valid.')
        config['active_param'] = active_param

    metadata['config'] = config
    save_metadata(metadata)
    return config


def save_active_param_config(active_param, values):
    active_param = normalize_active_param(active_param)
    if active_param not in VALID_ACTIVE_PARAMS:
        raise ValueError('Parameter aktif tidak valid.')

    payload = {'active_param': active_param}
    if active_param == 'preprocessing':
        payload['vectorizer'] = values.get('vectorizer', 'tfidf')
    elif active_param == 'knn':
        payload['knn_k'] = int(values.get('knn_k', 11))
        payload['knn_metric'] = values.get('knn_metric', 'euclidean')

    return update_config(payload, active_param=active_param)


def get_status():
    metadata = load_metadata()
    # Saring metrik lama Naive Bayes agar tidak tampil lagi di dashboard.
    metrics = {k: v for k, v in (metadata.get('metrics') or {}).items()
               if k != 'naive_bayes'}
    return {
        'trained': metadata.get('trained', False),
        'last_trained': metadata.get('last_trained'),
        'total_samples': metadata.get('total_samples', 0),
        'metrics': metrics,
        'best_model': 'knn' if metadata.get('trained') else None,
        'config': get_config(),
        'labels': metadata.get('labels', []),
        'dataset_file': metadata.get('dataset_file'),
        'last_prediction_confidence': metadata.get('last_prediction_confidence'),
        'cv': metadata.get('cv'),
        'dataset_info': get_dataset_info(),
        'timing_stats': metadata.get('timing_stats'),
    }


def _load_artifacts():
    if not os.path.exists(VECTORIZER_PATH):
        return None, None

    vectorizer = joblib.load(VECTORIZER_PATH)
    knn_model = joblib.load(KNN_MODEL_PATH) if os.path.exists(KNN_MODEL_PATH) else None

    if knn_model is None:
        return None, None

    return vectorizer, knn_model


def classify_text(text, model_name=None):
    metadata = load_metadata()
    if not metadata.get('trained'):
        return {'status': 'error', 'message': 'Model belum dilatih. Latih dataset di Pengaturan AI.'}

    vectorizer, knn_model = _load_artifacts()
    if vectorizer is None or knn_model is None:
        return {'status': 'error', 'message': 'File model (.pkl) tidak ditemukan.'}

    cleaned = preprocess_text(text)
    if not cleaned:
        return {'status': 'error', 'message': 'Teks tidak valid untuk klasifikasi.'}

    t0 = time.perf_counter()
    X = vectorizer.transform([cleaned])
    model = knn_model
    display_name = 'K-NN'
    model_name = 'knn'

    prediction = str(model.predict(X)[0])
    confidence = None
    votes = None
    k = int(getattr(model, 'n_neighbors', 0) or 0)
    if hasattr(model, 'predict_proba'):
        proba = model.predict_proba(X)[0]
        confidence = round(float(np.max(proba)) * 100, 1)
        if k:
            # Bobot seragam: peluang = suara/k, jadi suara = peluang x k.
            votes = {str(label): int(round(float(pr) * k))
                     for label, pr in zip(model.classes_, proba)}
            # Koreksi pembulatan supaya jumlah suara tepat = k.
            diff = k - sum(votes.values())
            if diff and prediction in votes:
                votes[prediction] += diff
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)

    return {
        'status': 'success',
        'kategori': prediction,
        'model': model_name,
        'model_display': display_name,
        'confidence': confidence,
        'votes': votes,
        'k': k or None,
        'waktu_klasifikasi_ms': elapsed_ms,
        # Aturan imbang KNN (sklearn, bobot seragam): bila suara sama,
        # dipilih label yang urutannya paling awal.
        'tie_break': 'Bila suara imbang, dipilih label yang urutannya paling awal.',
    }


# ==============================================================================
# PDF EXTRACTION — Baca teks PDF dan parsing field surat otomatis
# ==============================================================================

_BULAN_MAP = {
    'januari': '01', 'februari': '02', 'maret': '03', 'april': '04',
    'mei': '05', 'juni': '06', 'juli': '07', 'agustus': '08',
    'september': '09', 'oktober': '10', 'november': '11', 'desember': '12',
}

# Harus di awal baris + boundary agar tidak match "NO" di "TEKNOLOGI"
_RE_NOMOR_LABELED = re.compile(
    r'(?:^|\n)\s*(?:nomor(?:\s+surat)?|no\.)\s*:?\s*(.+)',
    re.IGNORECASE,
)
_RE_NOMOR_SLASH = re.compile(
    r'\b(\d{1,4}/[A-Z0-9][\w\.\-]*/[\w\.\-/]+(?:/\d{4})?)\b',
    re.IGNORECASE,
)
_RE_NOMOR_PREFIX = re.compile(
    r'\b([A-Z]{1,10}-?\d{1,4}/[\w\.\-/]+(?:/[\w\.\-/]+)*)\b',
    re.IGNORECASE,
)
_RE_TANGGAL_ID = re.compile(
    r'\b(\d{1,2})\s+(januari|februari|maret|april|mei|juni|juli|agustus|'
    r'september|oktober|november|desember)\s+(\d{4})\b',
    re.IGNORECASE,
)
_RE_TANGGAL_NUM = re.compile(r'\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\b')
_RE_PERIHAL = re.compile(
    r'(?:perihal|hal)\s*[:\-]\s*(.+)',
    re.IGNORECASE,
)
_RE_DARI = re.compile(
    r'(?:dari|pengirim|asal)\s*[:\-]\s*(.+)',
    re.IGNORECASE,
)


def _clean_nomor_value(raw: str) -> str:
    val = raw.strip()
    val = _RE_TANGGAL_ID.sub('', val).strip()
    val = _RE_TANGGAL_NUM.sub('', val).strip()
    val = re.sub(r'\s*/\s*', '/', val)
    val = re.sub(r'/\s+', '/', val)
    return val.strip(' .,-')[:100]


def _parse_nomor(text: str) -> str:
    for m in _RE_NOMOR_LABELED.finditer(text):
        val = _clean_nomor_value(m.group(1).split('\n')[0])
        if len(val) >= 3 and not val.lower().startswith('lampiran'):
            return val

    header = text[:1500]
    for pattern in (_RE_NOMOR_PREFIX, _RE_NOMOR_SLASH):
        m = pattern.search(header)
        if m:
            val = _clean_nomor_value(m.group(1))
            if len(val) >= 5:
                return val
    return ''


def _parse_tanggal(text: str) -> str:
    """Kembalikan format YYYY-MM-DD."""
    m = _RE_TANGGAL_ID.search(text)
    if m:
        day = m.group(1).zfill(2)
        month = _BULAN_MAP.get(m.group(2).lower(), '01')
        year = m.group(3)
        return f'{year}-{month}-{day}'
    m2 = _RE_TANGGAL_NUM.search(text)
    if m2:
        d, mo, y = m2.group(1).zfill(2), m2.group(2).zfill(2), m2.group(3)
        return f'{y}-{mo}-{d}'
    return ''


def _parse_perihal(text: str) -> str:
    m = _RE_PERIHAL.search(text)
    if m:
        val = m.group(1).strip()
        # Ambil hanya baris pertama
        return val.split('\n')[0].strip()[:200]
    return ''


def _parse_pengirim(lines: list[str]) -> str:
    """
    Heuristik: cari pola 'Dari:' atau ambil baris kop surat
    (baris pertama yang mengandung kata institusi umum).
    """
    text_all = '\n'.join(lines)
    m = _RE_DARI.search(text_all)
    if m:
        return m.group(1).split('\n')[0].strip().rstrip(',').strip()[:150]
    # Ambil baris non-kosong pertama sebagai kop surat
    for line in lines[:10]:
        line = line.strip().rstrip(',').strip()
        if len(line) > 5 and not line.isdigit():
            return line[:150]
    return ''


def extract_pdf_fields(file_path: str) -> dict:
    """
    Baca PDF, ekstrak teks, parsing field surat secara otomatis.

    Returns dict:
        {
            'readable': bool,
            'nomor': str,
            'tanggal': str,   # format YYYY-MM-DD
            'pengirim': str,
            'perihal': str,
            'kategori': str,
            'model': str,
            'confidence': float | None,
            'raw_text': str,  # 500 karakter pertama untuk debug
        }
    """
    result = {
        'readable': False,
        'nomor': '',
        'tanggal': '',
        'pengirim': '',
        'perihal': '',
        'kategori': '',
        'model': '',
        'confidence': None,
        'votes': None,
        'k': None,
        'waktu_klasifikasi_ms': None,
        'tie_break': '',
        'raw_text': '',
    }

    if not _PDF_AVAILABLE:
        return result

    try:
        full_text = ''
        all_lines: list[str] = []

        with pdfplumber.open(file_path) as pdf:
            for page in pdf.pages[:5]:   # baca maks 5 halaman
                page_text = page.extract_text() or ''
                full_text += page_text + '\n'
                all_lines.extend(page_text.splitlines())

        full_text = full_text.strip()

        if not full_text and _OCR_AVAILABLE:
            try:
                images = convert_from_path(file_path, first_page=1, last_page=5)
                ocr_text = ''
                for img in images:
                    ocr_text += pytesseract.image_to_string(img, lang='ind') + '\n'
                full_text = ocr_text.strip()
                if full_text:
                    all_lines = full_text.splitlines()
            except Exception:
                pass

        if not full_text:
            return result

        result['readable'] = True
        result['raw_text'] = full_text[:500]

        result['nomor']    = _parse_nomor(full_text)
        result['tanggal']  = _parse_tanggal(full_text)
        result['pengirim'] = _parse_pengirim(all_lines)
        result['perihal']  = _parse_perihal(full_text)

        text_for_ai = f"{result['pengirim']} {result['perihal']}".strip()
        if text_for_ai:
            ai_result = classify_text(text_for_ai)
            if ai_result.get('status') == 'success':
                result['kategori']   = ai_result.get('kategori', '')
                result['model']      = ai_result.get('model_display', '')
                result['confidence'] = ai_result.get('confidence')
                result['votes'] = ai_result.get('votes')
                result['k'] = ai_result.get('k')
                result['waktu_klasifikasi_ms'] = ai_result.get('waktu_klasifikasi_ms')
                result['tie_break'] = ai_result.get('tie_break', '')

    except Exception:
        pass  # kembalikan result kosong jika ada error

    return result
