"""
Five9 Config Tool – Backend
---------------------------

FastAPI backend that connects to the Five9 AdminWebService (SOAP)
to clone template campaigns, skills, and lists for a new location.
Now includes structured logging and detailed error reporting.
"""

import os
import requests
import logging
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from requests.auth import HTTPBasicAuth
from zeep import Client, Settings
from zeep.transports import Transport
from zeep.helpers import serialize_object


# ---------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------
logger = logging.getLogger("uvicorn")

# ---------------------------------------------------------------------
# FastAPI setup
# ---------------------------------------------------------------------
app = FastAPI(title="Five9 Config Tool Backend")

ALLOWED_ORIGIN = os.getenv("ALLOWED_ORIGIN", "*")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[ALLOWED_ORIGIN] if ALLOWED_ORIGIN != "*" else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------
# Environment variables
# ---------------------------------------------------------------------
FIVE9_USERNAME = os.getenv("FIVE9_USERNAME")
FIVE9_PASSWORD = os.getenv("FIVE9_PASSWORD")

WSDL_URL = "https://api.five9.com/wsadmin/v12/AdminWebService?wsdl"


# ---------------------------------------------------------------------
# Helper: Build SOAP client
# ---------------------------------------------------------------------
def get_five9_client() -> Client:
    if not FIVE9_USERNAME or not FIVE9_PASSWORD:
        raise HTTPException(
            status_code=500,
            detail="Missing FIVE9_USERNAME or FIVE9_PASSWORD in environment variables.",
        )

    try:
        session = requests.Session()
        session.auth = HTTPBasicAuth(FIVE9_USERNAME, FIVE9_PASSWORD)
        transport = Transport(session=session, timeout=60)
        settings = Settings(strict=False, xml_huge_tree=True)
        client = Client(wsdl=WSDL_URL, settings=settings, transport=transport)
        logger.info("Connected to Five9 AdminWebService successfully.")
        return client
    except Exception as e:
        logger.error(f"SOAP connection failed: {e}")
        raise HTTPException(status_code=500, detail=f"SOAP connection failed: {e}")


# ---------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------
@app.get("/")
def root():
    return {"status": "Five9 Config Tool backend is live"}


@app.get("/api/test-log")
def test_log():
    logger.info("Test log message reached /api/test-log endpoint.")
    return {"status": "ok"}


@app.get("/api/test-connection")
def test_connection():
    client = get_five9_client()
    try:
        version = client.service.getVersion()
        logger.info(f"Connected to Five9 SOAP service version: {version}")
        return {"Five9Version": version}
    except Exception as e:
        logger.error(f"Five9 connection test failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/configure")
def configure(payload: dict):
    """
    Clone template campaigns, skills, and lists for a new location.
    Returns detailed success/failure information for each type.
    """

    location = payload.get("location")
    if not location:
        raise HTTPException(status_code=400, detail="Missing 'location' in request body.")

    tz = payload.get("timezone", "EST").upper()
    template_location = {
        "PST": "Fullerton",
        "MST": "SLC",
        "CST": "Austin",
        "EST": "Detroit",
    }.get(tz, "Detroit")

    logger.info(f"Starting configuration clone for location: {location} (template: {template_location})")

    client = get_five9_client()

    result_summary = {
        "location": location,
        "template_used": template_location,
        "campaigns": {"created": [], "failed": []},
        "skills": {"created": [], "failed": []},
        "lists": {"created": [], "failed": []},
    }

    try:
        # ---------------------------------------------------------------
        # 1. Clone Campaigns
        # ---------------------------------------------------------------
        logger.info("Fetching campaigns from Five9...")
        campaigns = client.service.getCampaigns()
        template_campaigns = [c for c in campaigns if template_location in c["name"]]
        logger.info(f"Found {len(template_campaigns)} template campaigns to clone.")

        for c in template_campaigns:
            data = serialize_object(c)
            for k in ["id", "lastUpdate", "tenantName"]:
                data.pop(k, None)
            new_name = data["name"].replace(template_location, location)
            data["name"] = new_name
            try:
                client.service.createCampaign(data)
                result_summary["campaigns"]["created"].append(new_name)
                logger.info(f"Created campaign: {new_name}")
            except Exception as e:
                error_msg = f"Could not create campaign {new_name}: {e}"
                result_summary["campaigns"]["failed"].append(error_msg)
                logger.warning(error_msg)

        # ---------------------------------------------------------------
        # 2. Clone Skills
        # ---------------------------------------------------------------
        logger.info("Fetching skills from Five9...")
        skills = client.service.getSkills()
        template_skills = [s for s in skills if template_location in s["name"]]
        logger.info(f"Found {len(template_skills)} template skills to clone.")

        for s in template_skills:
            data = serialize_object(s)
            for k in ["id", "tenantName"]:
                data.pop(k, None)
            new_name = data["name"].replace(template_location, location)
            data["name"] = new_name
            try:
                client.service.createSkill(data)
                result_summary["skills"]["created"].append(new_name)
                logger.info(f"Created skill: {new_name}")
            except Exception as e:
                error_msg = f"Could not create skill {new_name}: {e}"
                result_summary["skills"]["failed"].append(error_msg)
                logger.warning(error_msg)

        # ---------------------------------------------------------------
        # 3. Clone Lists
        # ---------------------------------------------------------------
        logger.info("Fetching lists from Five9...")
        lists = client.service.getLists()
        template_lists = [l for l in lists if template_location in l["name"]]
        logger.info(f"Found {len(template_lists)} template lists to clone.")

        for l in template_lists:
            data = serialize_object(l)
            for k in ["id", "tenantName"]:
                data.pop(k, None)
            new_name = data["name"].replace(template_location, location)
            data["name"] = new_name
            try:
                client.service.createList(data)
                result_summary["lists"]["created"].append(new_name)
                logger.info(f"Created list: {new_name}")
            except Exception as e:
                error_msg = f"Could not create list {new_name}: {e}"
                result_summary["lists"]["failed"].append(error_msg)
                logger.warning(error_msg)

        logger.info(f"Finished clone for {location}")
        return {
            "status": "success",
            "message": f"Cloned configuration for {location}",
            "details": result_summary,
        }

    except Exception as e:
        logger.error(f"Clone failed for {location}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------
# Local run (development)
# ---------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
