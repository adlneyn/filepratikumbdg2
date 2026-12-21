import os
from dotenv import load_dotenv
from neo4j import GraphDatabase
from sentence_transformers import SentenceTransformer  # pyright: ignore[reportMissingImports]

load_dotenv()
DB = os.getenv("NEO4J_DATABASE", "neo4j")
model = SentenceTransformer("intfloat/multilingual-e5-small")
driver = GraphDatabase.driver(
    os.getenv("NEO4J_URI", "bolt://localhost:7687"),
    auth=(os.getenv("NEO4J_USERNAME", "neo4j"), os.getenv("NEO4J_PASSWORD")),
)

rows, _, _ = driver.execute_query(
    "MATCH (s:Song) WHERE s.e5_embedding IS NULL RETURN s.id AS id, s.e5_text AS t",
    database_=DB,
)
print(len(rows), "lagu perlu embedding di database", DB)

for i in range(0, len(rows), 256):
    b = rows[i:i + 256]
    vecs = model.encode(["passage: " + r["t"] for r in b],
                        normalize_embeddings=True, batch_size=64).tolist()
    driver.execute_query(
        """UNWIND $r AS r
           MATCH (s:Song {id: r.id})
           SET s.e5_embedding = r.v
           SET s:SongE5""",
        r=[{"id": x["id"], "v": v} for x, v in zip(b, vecs)],
        database_=DB,
    )
    print(i + len(b), "/", len(rows))
driver.close()
print("SELESAI")