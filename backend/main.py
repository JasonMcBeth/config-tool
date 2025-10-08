"""
Five9 Config Tool – Backend
---------------------------

FastAPI app that connects to the Five9 AdminWebService (SOAP)
to clone template campaigns, skills, and lists for a new location.
"""

import os
import requests
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from requests.auth import HTTPBasicAuth
from zeep import Client, Settings
from zeep.transports import Transport


# ---------------------------------------------------------------------
# App setup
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
# Environment variables / credentials
# ---------------------------------------------------------------------
FIVE9_USERNAME = os.getenv("FIVE9_USERNAME")
FIVE9_PASSWORD = os.getenv("FIVE9_PASSWORD")

WSDL_URL = "https://api.five9.com/wsadmin/v12/AdminWebService?wsdl"


def get_five9_client() -> Client:
    """
    Build and return a zeep SOAP client for the Five9 AdminWebService.
    """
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
        client = Client(wsdl=WSDL_URL, settings=settings, transport=transport)
        return client
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"SOAP connection failed: {e}")


# ---------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------
@app.get("/")
def root():
    return {"status": "Five9 Config Tool backend is live"}


@app.post("/api/configure")
def configure(payload: dict):
    """
    Clone template campaigns (and optionally skills/lists) for a new location.
    Example payload:
    {
        "location": "Chevy_Chase",
        "timezone": "EST",
        "ghlLocationId": "...",
        "ghlPipelineId": "..."
    }
    """

    location = payload.get("location")
    if not location:
        raise HTTPException(status_code=400, detail="Missing 'location' in request body.")

    # choose template name based on region / timezone
    tz = payload.get("timezone", "EST").upper()
    template_location = {
        "PST": "Fullerton",
        "MST": "SLC",
        "CST": "Austin",
        "EST": "Detroit",
    }.get(tz, "Detroit")

    client = get_five9_client()

    try:
        # ---------------------------------------------------------------
        # 1. Clone Campaigns
        # ---------------------------------------------------------------
        campaigns = client.service.getCampaigns()
        template_campaigns = [
            c for c in campaigns if template_location in c["name"]
        ]

        created_campaigns = []
        for c in template_campaigns:
            new_name = c["name"].replace(template_location, location)
            c["name"] = new_name
            try:
                client.service.createCampaign(c)
                created_campaigns.append(new_name)
            except Exception as e:
                print(f"[WARN] Could not create campaign {new_name}: {e}")

        # ---------------------------------------------------------------
        # 2. Clone Skills
        # ---------------------------------------------------------------
        skills = client.service.getSkills()
        template_skills = [s for s in skills if template_location in s["name"]]
        created_skills = []
        for s in template_skills:
            new_name = s["name"].replace(template_location, location)
            s["name"] = new_name
            try:
                client.service.createSkill(s)
                created_skills.append(new_name)
            except Exception as e:
                print(f"[WARN] Could not create skill {new_name}: {e}")

        # ---------------------------------------------------------------
        # 3. Clone Lists
        # ---------------------------------------------------------------
        lists = client.service.getLists()
        template_lists = [l for l in lists if template_location in l["name"]]
        created_lists = []
        for l in template_lists:
            new_name = l["name"].replace(template_location, location)
            l["name"] = new_name
            try:
                client.service.createList(l)
                created_lists.append(new_name)
            except Exception as e:
                print(f"[WARN] Could not create list {new_name}: {e}")

        summary = {
            "location": location,
            "template_used": template_location,
            "campaigns_cloned": len(created_campaigns),
            "skills_cloned": len(created_skills),
            "lists_cloned": len(created_lists),
        }

        return {
            "status": "success",
            "message": f"Cloned configuration for {location}",
            "details": summary,
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------
# Run locally (for development)
# ---------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
