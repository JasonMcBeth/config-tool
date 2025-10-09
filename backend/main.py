"""
Five9 Config Tool – Backend (FIXED)
---------------------------

FastAPI backend for cloning template campaigns, skills, and lists
for a new location using Five9 SOAP Web Services.

Key Fix: Five9 doesn't have clone operations - we must GET, then CREATE with modified settings.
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


@app.get("/api/list-methods")
def list_methods():
    """
    Lists all available SOAP methods in both Admin and Configuration services.
    This helps identify the correct method names for your Five9 instance.
    """
    admin_client, config_client = get_five9_clients()
    
    try:
        # Extract method names from Admin service
        admin_methods = []
        if hasattr(admin_client.wsdl, 'services') and len(admin_client.wsdl.services) > 0:
            service = admin_client.wsdl.services[0]
            if hasattr(service, 'ports') and len(service.ports) > 0:
                port = service.ports[0]
                if hasattr(port, 'binding') and hasattr(port.binding, '_operations'):
                    admin_methods = sorted([op.name for op in port.binding._operations.values()])
        
        # Extract method names from Configuration service
        config_methods = []
        if hasattr(config_client.wsdl, 'services') and len(config_client.wsdl.services) > 0:
            service = config_client.wsdl.services[0]
            if hasattr(service, 'ports') and len(service.ports) > 0:
                port = service.ports[0]
                if hasattr(port, 'binding') and hasattr(port.binding, '_operations'):
                    config_methods = sorted([op.name for op in port.binding._operations.values()])
        
        logger.info(f"Found {len(admin_methods)} Admin methods and {len(config_methods)} Config methods")
        
        return {
            "admin_service": {
                "wsdl": ADMIN_WSDL,
                "method_count": len(admin_methods),
                "methods": admin_methods
            },
            "configuration_service": {
                "wsdl": CONFIG_WSDL,
                "method_count": len(config_methods),
                "methods": config_methods
            }
        }
    except Exception as e:
        logger.error(f"Failed to list methods: {e}")
        raise HTTPException(status_code=500, detail=f"Failed to list methods: {e}")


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
        # 1 – Clone Campaigns (GET existing, CREATE new)
        # ---------------------------------------------------------------
        try:
            # Get all campaigns
            campaigns = config_client.service.getCampaigns()
            
            # Filter template campaigns - handle both dict and object responses
            template_campaigns = []
            for c in campaigns:
                campaign_name = c["name"] if isinstance(c, dict) else c.name
                if template_location in campaign_name:
                    template_campaigns.append(c)
            
            logger.info(f"Found {len(template_campaigns)} template campaigns.")
            
            for c in template_campaigns:
                old_name = c["name"] if isinstance(c, dict) else c.name
                new_name = old_name.replace(template_location, location)
                
                try:
                    # Get full campaign details
                    campaign_details = config_client.service.getCampaign(old_name)
                    
                    # Modify the name
                    if hasattr(campaign_details, 'name'):
                        campaign_details.name = new_name
                    elif isinstance(campaign_details, dict):
                        campaign_details['name'] = new_name
                    
                    # Create the new campaign with copied settings
                    config_client.service.createCampaign(campaign_details)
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
        # 2 – Clone Skills (GET existing, CREATE new)
        # ---------------------------------------------------------------
        try:
            # Get all skills
            skills = admin_client.service.getSkills()
            
            # Filter template skills
            template_skills = []
            for s in skills:
                skill_name = s["name"] if isinstance(s, dict) else s.name
                if template_location in skill_name:
                    template_skills.append(s)
            
            logger.info(f"Found {len(template_skills)} template skills.")
            
            for s in template_skills:
                old_name = s["name"] if isinstance(s, dict) else s.name
                new_name = old_name.replace(template_location, location)
                
                try:
                    # Get full skill details
                    skill_details = admin_client.service.getSkill(old_name)
                    
                    # Modify the name
                    if hasattr(skill_details, 'name'):
                        skill_details.name = new_name
                    elif isinstance(skill_details, dict):
                        skill_details['name'] = new_name
                    
                    # Create the new skill with copied settings
                    admin_client.service.createSkill(skill_details)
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
        # 3 – Clone Lists (GET existing, CREATE new)
        # ---------------------------------------------------------------
        try:
            # Try getContactLists or getCallVariables - API naming varies
            try:
                lists = config_client.service.getContactLists()
            except:
                # Fallback to different method name
                lists = config_client.service.getCallVariables()
            
            # Filter template lists
            template_lists = []
            for l in lists:
                list_name = l["name"] if isinstance(l, dict) else l.name
                if template_location in list_name:
                    template_lists.append(l)
            
            logger.info(f"Found {len(template_lists)} template lists.")
            
            for l in template_lists:
                old_name = l["name"] if isinstance(l, dict) else l.name
                new_name = old_name.replace(template_location, location)
                
                try:
                    # Create new list with the new name
                    config_client.service.createList(new_name)
                    
                    # Note: You may need to copy list records separately
                    # This creates an empty list with the new name
                    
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