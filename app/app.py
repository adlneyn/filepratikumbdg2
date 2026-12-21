"""Application entrypoint. MODE replaced per folder in the packaged release."""
import os
import traceback
from pathlib import Path
from flask import Flask, jsonify, request, send_file

from core import (APP_VERSION, DB, MODEL, MAX_ROWS, PublicError, get_driver,
                  inspect_schema, generate_cypher, execute_generated,
                  answer_question, redact,
                  build_graph, keyword_fallback)  # [BARU]

MODE = 'text2cypher'
PORT = int(os.getenv('APP_PORT', '5061'))
ROOT = Path(__file__).parent
app = Flask(__name__)

FALLBACK = 'Tidak menemukan jawaban yang anda inginkan, silahkan tulis pertanyaan lain.'

# [BARU] Pesan untuk AI kalau query sebelumnya berjalan tapi hasilnya kosong
EMPTY_FEEDBACK = ('Query berjalan tetapi hasilnya KOSONG. Longgarkan filter: pakai CONTAINS tanpa '
                  'peduli huruf besar/kecil (jangan pakai = untuk nama), ikuti format contoh nilai '
                  'di skema (terutama tanggal), dan hapus syarat yang tidak disebut pengguna.')
MAX_ATTEMPTS = 3  # [BARU]

if MODE == 'hybrid':
    from importlib import import_module

    _vector_store = import_module('vector_store')
    cache_status = _vector_store.cache_status
    search_vectors = _vector_store.search_vectors
    build_index = _vector_store.build_index


@app.get('/')
def home():
    return send_file(ROOT / 'index.html')


@app.get('/favicon.ico')
def favicon():
    return '', 204


@app.get('/api/health')
def health():
    return jsonify(ok=True, application='GraphRAG Dinamis', version=APP_VERSION,
                   mode=MODE, port=PORT, ask_method='POST')


@app.get('/api/schema')
def schema():
    refresh = request.args.get('refresh', '0') == '1'
    return jsonify(inspect_schema(refresh=refresh))


@app.get('/api/status')
def status():
    get_driver().verify_connectivity()
    graph = inspect_schema()
    extra = {'vector': cache_status()} if MODE == 'hybrid' else {}
    return jsonify(neo4j='connected', db=DB, model=MODEL, mode=MODE,
                   node_labels=len(graph['nodes']), relationship_types=len(graph['relationships']),
                   **extra)


@app.get('/api/ask')
def ask_get():
    return jsonify(error='Endpoint ini menerima POST JSON: {"question":"..."}.'), 405


def find_rows(question, schema):
    """[BARU] Coba sampai MAX_ATTEMPTS kali; kalau gagal/kosong, minta AI memperbaiki query.
    Cadangan terakhir: cari kata kunci langsung di data. Return (cypher, rows)."""
    cypher, feedback = '', None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            cypher = generate_cypher(question, schema, correction=feedback)
            print(f'CYPHER (percobaan {attempt}):', cypher, flush=True)
            raw_rows = execute_generated(cypher)
        except PublicError as exc:
            if exc.status != 422:
                raise  # error Groq/konfigurasi: tampilkan apa adanya
            print('GENERATE DITOLAK:', exc, flush=True)
            feedback = str(exc)[:300]
            continue
        except Exception as exc:
            print('EXECUTE GAGAL:', type(exc).__name__, str(exc)[:300], flush=True)
            feedback = f'{type(exc).__name__}: {str(exc)[:260]}'
            continue

        rows = redact(raw_rows)
        if rows:
            return cypher, rows
        print('HASIL KOSONG untuk CYPHER:', cypher, flush=True)
        feedback = EMPTY_FEEDBACK

    # Cadangan terakhir tanpa AI: cari kata kunci di semua data
    try:
        rows = redact(keyword_fallback(question))
        if rows:
            print('MEMAKAI PENCARIAN KATA KUNCI, hasil:', len(rows), flush=True)
            return 'pencarian kata kunci', rows
    except Exception as exc:
        print('KATA KUNCI GAGAL:', type(exc).__name__, str(exc)[:300], flush=True)
    return cypher, []


@app.post('/api/ask')
def ask():
    payload = request.get_json(silent=True) or {}
    question = str(payload.get('question') or '').strip()
    if not 3 <= len(question) <= 500:
        raise PublicError('Pertanyaan harus 3–500 karakter.', 400)

    schema = inspect_schema()
    cypher, rows = find_rows(question, schema)  # [BARU]

    if not rows:
        return jsonify(answer=FALLBACK, result_count=0, mode=MODE)

    vector_rows = []
    if MODE == 'hybrid':
        try:
            vector_rows = search_vectors(question)
        except Exception as exc:
            raise PublicError('Vector Search belum siap: '
                              f'{type(exc).__name__}: {str(exc)[:280]}. '
                              'Jalankan python buat_embedding.py atau periksa .env.', 503) from exc
    answer = answer_question(question, cypher, rows, vector_rows)

    # [BARU] Graph hanya dibuat jika tombol toggle di web aktif.
    graph = None
    if payload.get('show_graph') is True:
        try:
            graph = build_graph(question, schema, cypher)
        except Exception as exc:  # graph gagal tidak boleh merusak jawaban teks
            print('GRAPH GAGAL:', type(exc).__name__, str(exc)[:300], flush=True)

    # Cypher dan data mentah sengaja tidak dikirim ke browser.
    return jsonify(answer=answer, result_count=len(rows), mode=MODE, graph=graph)  # [BARU: graph]


@app.errorhandler(PublicError)
def public_error(exc):
    return jsonify(error=str(exc)), exc.status


@app.errorhandler(Exception)
def unexpected(exc):
    print('ERROR:', type(exc).__name__, str(exc), flush=True)
    traceback.print_exc()
    return jsonify(error=f'Kesalahan server ({type(exc).__name__}). Periksa terminal Flask.'), 500


if __name__ == '__main__':
    print(f'\nGraphRAG Dinamis [{MODE}], port {PORT}, database: {DB}\n', flush=True)
    app.run(host='127.0.0.1', port=PORT, debug=False)
