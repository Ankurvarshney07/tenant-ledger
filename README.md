pip install -r requirements.txt
uvicorn app.main:app --reload          # API + Swagger UI at http://localhost:8000/docs
pytest -v                              # Run test suite (no external DB needed)
# Bootstrap a firm: POST /v1/firms {"name":"Northbridge"} -> returns admin_api_key for X-API-Key header.
# Production: swap sqlite3 get_conn() for PostgreSQL pool (same SQL/schema) and Redis rate limiter.
