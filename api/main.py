import psycopg2
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.dependencies import JOBS_DDL
from api.routes import jobs, quarantine, transform
from config import POSTGRES_DSN


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Run DB migrations on startup."""
    conn = psycopg2.connect(POSTGRES_DSN)
    with conn.cursor() as cur:
        cur.execute(JOBS_DDL)
    conn.commit()
    conn.close()
    yield


app = FastAPI(
    title="Smart Routing — Data Transformation API",
    version="1.0.0",
    description=(
        "LLM-based data transformation with RAG + metadata retrieval. "
        "Ingests CSV, Excel, and PDF files, transforms records to the "
        "FundGuard Standard Template, and routes low-confidence outputs "
        "to a quarantine queue for async review."
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],   # tighten in production
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(transform.router)
app.include_router(jobs.router)
app.include_router(quarantine.router)


@app.get("/health", tags=["ops"])
def health():
    """Liveness probe."""
    return {"status": "ok"}


@app.get("/", tags=["ops"])
def root():
    return {
        "service": "smart-routing-api",
        "docs":    "/docs",
        "health":  "/health",
    }
