from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.alertas import router as alertas_router
from app.api.auth import router as auth_router
from app.api.cargas import router as cargas_router
from app.api.empresas import router as empresas_router
from app.api.rag import router as rag_router
from app.core.config import settings

app = FastAPI(title=settings.app_name)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router)
app.include_router(empresas_router)
app.include_router(alertas_router)
app.include_router(cargas_router)
app.include_router(rag_router)


@app.get("/health")
async def health() -> dict[str, bool]:
    return {"ok": True}
