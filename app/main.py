"""
main.py — FastAPI application entry point.
"""
from fastapi import FastAPI
from app.database import init_db, get_conn
from app.routers import firms, clients, transactions, audit


def create_app() -> FastAPI:
    app = FastAPI(
        title="Tenant Ledger API",
        description=(
            "Multi-tenant financial ledger for advisory firms. "
            "Handles deposits, withdrawals, fees, transfers with "
            "deduplication, audit trail, and point-in-time balances."
        ),
        version="1.0.0",
    )

    @app.on_event("startup")
    def startup():
        init_db(get_conn())

    app.include_router(firms.router)
    app.include_router(clients.router)
    app.include_router(transactions.router)
    app.include_router(audit.router)

    @app.get("/health", tags=["meta"])
    def health():
        return {"status": "ok"}

    return app


app = create_app()
