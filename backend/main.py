"""
Five9 Config Tool – Backend
---------------------------

FastAPI backend for cloning template campaigns, skills, and lists
for a new location using Five9 SOAP Web Services.
Now uses the correct Admin and Configuration WSDLs and clone operations,
with detailed logging and per-item error reporting.
"""

import os
import requests
import logging
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from requests.auth import HTTPBasicAuth
from zeep import Client, Settings
from zeep.transports import Transport


# ---------------------------------------------------------------------
# Logging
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

ADMIN_WSDL  = "https://api.five9.com/wsadmin/v12/AdminWebService?wsdl"
CONFIG_WSDL = "https://api.five9.com/wsadmin/v12/ConfigurationWebService?wsdl"

# ---------------------------------------------------------------------
# Helper – build both SOAP clients
# ---------------------------------------------------------------------
def get_five9_clients():
    if not FIVE9_USERNAME or not FIVE9_PASSWORD:
        raise HTTPException(
            status_code=500,
            detail="Missing FIVE9_USERNAME or FIVE9_PASSWORD environment variables.",
        )

    try:
        session = requests.Session()
        session.auth = HTTPBasicAuth(FIVE9_USERNAME, FIVE9_PASSWORD)
        transport = Transport(session=session, timeout=60)
        settings = Settings(strict=False, xml_huge_tree=True)

        admin_client  = Client(wsdl=ADMIN_WSDL,  settings=settings, transport=transport)
        config_client = Client(wsdl=CONFIG_WSDL, settings=settings, transport=transport)

        logger.info("Connected to Five9 Admin and Configuration services successfully.")
        return admin_client, config_client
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
    admin_client, config_client = get_five9_clients()
    try:
        version = admin_client.service.getVersion()
        logger.info(f"Connected to Five9 SOAP version {version}")
        return {"Five9Version": version}
    except Exception as e:
        logger.error(f"Five9 connection test failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/configure")
def configure(payload: dict):
    """
    Clone template campaigns, skills, and lists for a new location.
    Example payload:
    {
        "location": "Chevy_Chase",
        "timezone": "EST"
    }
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

    logger.info(f"Starting configuration clone for {location} (template: {template_location})")

    admin_client, config_client = get_five9_clients()

    result = {
        "location": location,
        "template_used": template_location,
        "campaigns": {"cloned": [], "failed": []},
        "skills": {"cloned": [], "failed": []},
        "lists": {"cloned": [], "failed": []},
    }

    try:
        # ---------------------------------------------------------------
        # 1 – Clone Campaigns (using Configuration service)
        # ---------------------------------------------------------------
        try:
            campaigns = config_client.service.getCampaigns()
            template_campaigns = [c for c in campaigns if template_location in c["name"]]
            logger.info(f"Found {len(template_campaigns)} template campaigns.")
            for c in template_campaigns:
                new_name = c["name"].replace(template_location, location)
                try:
                    config_client.service.cloneCampaign(c["name"], new_name)
                    result["campaigns"]["cloned"].append(new_name)
                    logger.info(f"Cloned campaign {new_name}")
                except Exception as e:
                    msg = f"Failed to clone campaign {new_name}: {e}"
                    result["campaigns"]["failed"].append(msg)
                    logger.warning(msg)
        except Exception as e:
            logger.error(f"Campaign section failed: {e}")
            result["campaigns"]["failed"].append(str(e))

        # ---------------------------------------------------------------
        # 2 – Clone Skills (using Admin service)
        # ---------------------------------------------------------------
        try:
            skills = admin_client.service.getSkills()
            template_skills = [s for s in skills if template_location in s["name"]]
            logger.info(f"Found {len(template_skills)} template skills.")
            for s in template_skills:
                new_name = s["name"].replace(template_location, location)
                try:
                    admin_client.service.cloneSkill(s["name"], new_name)
                    result["skills"]["cloned"].append(new_name)
                    logger.info(f"Cloned skill {new_name}")
                except Exception as e:
                    msg = f"Failed to clone skill {new_name}: {e}"
                    result["skills"]["failed"].append(msg)
                    logger.warning(msg)
        except Exception as e:
            logger.error(f"Skill section failed: {e}")
            result["skills"]["failed"].append(str(e))

        # ---------------------------------------------------------------
        # 3 – Clone Lists (using Configuration service)
        # ---------------------------------------------------------------
        try:
            lists = config_client.service.getLists()
            template_lists = [l for l in lists if template_location in l["name"]]
            logger.info(f"Found {len(template_lists)} template lists.")
            for l in template_lists:
                new_name = l["name"].replace(template_location, location)
                try:
                    config_client.service.cloneList(l["name"], new_name)
                    result["lists"]["cloned"].append(new_name)
                    logger.info(f"Cloned list {new_name}")
                except Exception as e:
                    msg = f"Failed to clone list {new_name}: {e}"
                    result["lists"]["failed"].append(msg)
                    logger.warning(msg)
        except Exception as e:
            logger.error(f"List section failed: {e}")
            result["lists"]["failed"].append(str(e))

        logger.info(f"Finished clone for {location}")
        return {"status": "success", "message": f"Clone completed for {location}", "details": result}

    except Exception as e:
        logger.error(f"Clone failed for {location}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------
# Local run (development)
# ---------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
