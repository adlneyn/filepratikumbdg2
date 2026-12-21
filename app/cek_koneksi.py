"""Check Neo4j metadata and Groq access without printing secrets."""
from core import DB, MODEL, get_driver, inspect_schema, chat

print(f"Database: {DB}")
try:
    get_driver().verify_connectivity()
    schema = inspect_schema(refresh=True)
    print(f"Neo4j OK: {len(schema['nodes'])} node labels; {len(schema['relationships'])} rel types")
    print("Contoh label:", ", ".join(n["label"] for n in schema['nodes'][:8]))
except Exception as exc:
    print("Neo4j gagal:", type(exc).__name__, str(exc)[:350])
print(f"Groq model: {MODEL}")
try:
    message = chat([{"role": "user", "content": "Balas dengan tepat satu kata: OK"}], max_tokens=30)
    print("Groq OK:", message[:150])
except Exception as exc:
    print("Groq gagal:", type(exc).__name__, str(exc)[:350])
