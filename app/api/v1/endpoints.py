from fastapi import APIRouter, Request, Depends, HTTPException

from app.core.dependencies import get_client_config
from app.core.loader import ConfigLoader
from app.core.engine import FlowError, SynapseEngine
from app.database import SessionLocal
from app.models.sites_models import Site
from app.schemas.dynamic import SchemaFactory

router = APIRouter()
engine = SynapseEngine()
loader = ConfigLoader()


@router.get("/schema")
async def get_form_schema(
        config: dict = Depends(get_client_config)
):
    return {
        "title": config.get("form_name"),
        "fields": config.get("fields")
    }


def get_site_id(config: dict = Depends(get_client_config)) -> str:
    """The registered site the form belongs to: X-Client-ID is its slug."""
    # Not get_db: it would hold a connection for the whole request while the flow opens another one,
    # and simultaneous submissions would exhaust the pool.
    with SessionLocal() as db:
        site = db.query(Site.id).filter(Site.slug == config["client_id"]).first()
    if not site:
        raise HTTPException(status_code=404, detail="Site is not registered")
    return site.id


@router.post("/signal")
async def receive_signal(
        request: Request,
        config: dict = Depends(get_client_config),
        site_id: str = Depends(get_site_id)
):

    raw_data = await request.json()

    fields_config = config["fields"]
    DynamicModel = SchemaFactory.create_v_model("FormModel", fields_config)

    try:
        instance = DynamicModel(**raw_data)
        validated_dict = instance.model_dump()
    except Exception as e:
        raise HTTPException(status_code=422, detail=str(e))

    try:
        results = await engine.run_flow(
            flow_config=config.get("flow", []),
            data=validated_dict,
            context={"site_id": site_id, "client_id": config["client_id"], "form_name": config["form_name"]}
        )

        return {
            "status": "success",
            "actions_executed": results
        }

    except FlowError:
        # Sites show this text to the visitor. The cause is in the log and in action_runs.
        raise HTTPException(
            status_code=500,
            detail="Your message could not be processed. Please try again later."
        )
