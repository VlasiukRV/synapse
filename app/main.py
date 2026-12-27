import logging

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.auth import require_admin_api_key, require_builder_api_key
from app.database import engine, Base

from app.api.v1.endpoints import router as api_v1_router
from app.api.v1.sites_api import router as api_v1_sites_router
from app.api.v1.builder_api import router as api_v1_builder_router
from app.api.v1.submissions_api import router as api_v1_submissions_router

Base.metadata.create_all(bind=engine)

# The builder polls all the time; empty answers would bury everything else in the log.
logging.getLogger("uvicorn.access").addFilter(
    lambda record: not ("/builder/builds/claim" in record.getMessage() and record.getMessage().endswith(" 204"))
)

app = FastAPI()

origins = [
    "http://localhost:4321",
    "http://127.0.0.1:4321",
    "http://192.168.4.25:8098",

    "https://tsb-enterprise.com",
    "https://www.tsb-enterprise.com",
    "https://uptarget-co.tsb-enterprise.com",
    "https://www.uptarget-co.tsb-enterprise.com"
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_v1_router, prefix="/api/v1/synapse")
app.include_router(
    api_v1_sites_router,
    prefix="/api/v1/sites",
    dependencies=[Depends(require_admin_api_key)],
)
app.include_router(
    api_v1_submissions_router,
    prefix="/api/v1",
    dependencies=[Depends(require_admin_api_key)],
)
app.include_router(
    api_v1_builder_router,
    prefix="/api/v1/builder",
    dependencies=[Depends(require_builder_api_key)],
)
