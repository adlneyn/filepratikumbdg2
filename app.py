"""Application entrypoint. MODE replaced per folder in the packaged release."""
import os
import traceback
from importlib import import_module
from pathlib import Path
from flask import Flask, jsonify, request, send_file

# Resolve application modules through importlib so they do not require an
# "app" package name or an IDE-specific package layout.
_core = import_module('core')
APP_VERSION = _core.APP_VERSION
DB = _core.DB
MODEL = _core.MODEL
PublicError = _core.PublicError
get_driver = _core.get_driver
inspect_schema = _core.inspect_schema
generate_cypher = _core.generate_cypher
execute_generated = _core.execute_generated
answer_question = _core.answer_question
redact = _core.redact

_extras = import_module('extras')
censor = _extras.censor
censor_rows = _extras.censor_rows
register = _extras.register

try:
    _understand = import_module('understand')
    rewrite_question = _understand.rewrite_question
except (ImportError, AttributeError):
    def rewrite_question(question, schema):
        """Fallback when the optional question-rewriting module is unavailable."""
        return question

MODE = 'text2cypher'
PORT = int(os.getenv('APP_PORT', '5061'))
ROOT = Path(__file__).parent
app = Flask(__name__)
register(app)  # menambah /api/share dan /s/<id>

if MODE == 'hybrid':
    vector_store = import_module('vector_store')
    cache_status = vector_store.cache_status
    search_vectors = vector_store.search_vectors
    build_index = vector_store.build_index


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


@app.post('/api/ask')
def ask():
    payload = request.get_json(silent=True) or {}
    question = str(payload.get('question') or '').strip()
    if not 3 <= len(question) <= 500:
        raise PublicError('Pertanyaan harus 3–500 karakter.', 400)

    schema = inspect_schema()
    clean = rewrite_question(question, schema)  # pahami bahasa sehari-hari
    cypher = generate_cypher(clean, schema)
    try:
        raw_rows = execute_generated(cypher)
    except Exception as exc:
        # One attempt to repair unsupported/syntax Cypher without modifying graph.
        feedback = f'{type(exc).__name__}: {str(exc)[:260]}'
        try:
            cypher = generate_cypher(clean, schema, correction=feedback)
            raw_rows = execute_generated(cypher)
        except PublicError:
            raise
        except Exception as second:
            raise PublicError('Cypher tidak berhasil dieksekusi setelah 1x perbaikan: '
                              f'{type(second).__name__}: {str(second)[:240]}', 422) from second

    rows = redact(raw_rows)
    vector_rows = []
    if MODE == 'hybrid':
        try:
            vector_rows = search_vectors(question)
        except Exception as exc:
            raise PublicError('Vector Search belum siap: '
                              f'{type(exc).__name__}: {str(exc)[:280]}. '
                              'Jalankan python buat_embedding.py atau periksa .env.', 503) from exc
    answer = answer_question(question, cypher, rows, vector_rows)

    # Sensor kata kasar (opsional): kirim {"censor": true} dari frontend.
    censored = bool(payload.get('censor'))
    if censored:
        answer = censor(answer)
        rows = censor_rows(rows)
        vector_rows = censor_rows(vector_rows)

    return jsonify(answer=answer, cypher=cypher, evidence=rows, vector_evidence=vector_rows,
                   result_count=len(rows), mode=MODE, database=DB, model=MODEL,
                   censored=censored, understood_as=clean)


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
