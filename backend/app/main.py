from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.alertas import router as alertas_router
from app.api.archivos import router as archivos_router
from app.api.auth import router as auth_router
from app.api.cargas import router as cargas_router
from app.api.conversaciones import router as conversaciones_router
from app.api.empresa_usuarios import router as empresa_usuarios_router
from app.api.empresas import router as empresas_router
from app.api.evaluaciones import router as evaluaciones_router
from app.api.rag import router as rag_router
from app.api.revision_archivos import router as revision_archivos_router
from app.api.superadmin import router as superadmin_router
from app.core.config import settings


def _cors_origins() -> list[str]:
    """Lee CORS_ORIGINS como lista separada por comas."""
    return [
        origen.strip()
        for origen in settings.cors_origins.split(",")
        if origen.strip()
    ]


app = FastAPI(title=settings.app_name)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["Authorization", "Content-Type", "ngrok-skip-browser-warning"],
)

app.include_router(auth_router)
app.include_router(empresas_router)
app.include_router(empresa_usuarios_router)
app.include_router(alertas_router)
app.include_router(cargas_router)
app.include_router(rag_router)
app.include_router(conversaciones_router)
app.include_router(evaluaciones_router)
app.include_router(archivos_router)
app.include_router(revision_archivos_router)
app.include_router(superadmin_router)


@app.get("/health")
async def health() -> dict[str, bool]:
    return {"ok": True}
