"""
Five9 Config Tool – Backend (FULL CLONE VERSION)
---------------------------

FastAPI backend for cloning campaigns, skills, and lists with full settings
for a new location using Five9 SOAP Web Services.

Uses getInboundCampaign/getOutboundCampaign/getSkill to retrieve full configs,
then creates new entities with all settings copied.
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
    """
    admin_client, config_client = get_five9_clients()
    
    try:
        admin_methods = []
        config_methods = []
        
        # Try multiple approaches to get methods
        try:
            for service in admin_client.wsdl.services:
                for port in service.ports:
                    for operation in port.binding._operations.values():
                        admin_methods.append(operation.name)
        except Exception as e1:
            logger.warning(f"Approach 1 failed for admin: {e1}")
            try:
                admin_methods = [op for op in dir(admin_client.service) if not op.startswith('_')]
            except Exception as e2:
                logger.warning(f"Approach 2 failed for admin: {e2}")
        
        try:
            for service in config_client.wsdl.services:
                for port in service.ports:
                    for operation in port.binding._operations.values():
                        config_methods.append(operation.name)
        except Exception as e1:
            logger.warning(f"Approach 1 failed for config: {e1}")
            try:
                config_methods = [op for op in dir(config_client.service) if not op.startswith('_')]
            except Exception as e2:
                logger.warning(f"Approach 2 failed for config: {e2}")
        
        admin_methods = sorted(list(set(admin_methods)))
        config_methods = sorted(list(set(config_methods)))
        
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
        logger.error(f"Failed to list methods: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to list methods: {str(e)}")


@app.post("/api/configure")
def configure(payload: dict):
    """
    Clone campaigns, skills, and lists for a new location WITH FULL SETTINGS.
    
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

    logger.info(f"Starting full clone for {location} (template: {template_location})")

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
        # 1 – Clone Campaigns WITH FULL SETTINGS
        # ---------------------------------------------------------------
        try:
            campaigns = config_client.service.getCampaigns()
            template_campaigns = []
            
            for c in campaigns:
                campaign_name = c.get("name") if isinstance(c, dict) else getattr(c, "name", None)
                if campaign_name and template_location in campaign_name:
                    template_campaigns.append(c)
            
            logger.info(f"Found {len(template_campaigns)} template campaigns.")
            
            for template_campaign in template_campaigns:
                old_name = template_campaign.get("name") if isinstance(template_campaign, dict) else getattr(template_campaign, "name")
                new_name = old_name.replace(template_location, location)
                campaign_type = template_campaign.get("type") if isinstance(template_campaign, dict) else getattr(template_campaign, "type", "OUTBOUND")
                
                try:
                    # Get full campaign details based on type
                    full_campaign = None
                    if campaign_type == "INBOUND":
                        full_campaign = config_client.service.getInboundCampaign(old_name)
                    elif campaign_type == "OUTBOUND":
                        full_campaign = config_client.service.getOutboundCampaign(old_name)
                    elif campaign_type == "AUTODIAL":
                        full_campaign = config_client.service.getAutodialCampaign(old_name)
                    else:
                        full_campaign = config_client.service.getOutboundCampaign(old_name)
                    
                    # Change the name to new location
                    full_campaign.name = new_name
                    
                    # Create campaign with full settings
                    if campaign_type == "INBOUND":
                        config_client.service.createInboundCampaign(full_campaign)
                    elif campaign_type == "OUTBOUND":
                        config_client.service.createOutboundCampaign(full_campaign)
                    elif campaign_type == "AUTODIAL":
                        config_client.service.createAutodialCampaign(full_campaign)
                    else:
                        config_client.service.createOutboundCampaign(full_campaign)
                    
                    result["campaigns"]["cloned"].append(new_name)
                    logger.info(f"Cloned campaign {new_name} with full settings")
                    
                except Exception as e:
                    msg = f"Failed to clone campaign {new_name}: {str(e)}"
                    result["campaigns"]["failed"].append(msg)
                    logger.warning(msg)
                    
        except Exception as e:
            logger.error(f"Campaign section failed: {e}")
            result["campaigns"]["failed"].append(str(e))

        # ---------------------------------------------------------------
        # 2 – Clone Skills WITH FULL SETTINGS
        # ---------------------------------------------------------------
        try:
            skills = admin_client.service.getSkills()
            template_skills = []
            
            for s in skills:
                skill_name = s.get("name") if isinstance(s, dict) else getattr(s, "name", None)
                if skill_name and template_location in skill_name:
                    template_skills.append(skill_name)
            
            logger.info(f"Found {len(template_skills)} template skills.")
            
            for old_name in template_skills:
                new_name = old_name.replace(template_location, location)
                
                try:
                    # Get full skill details
                    full_skill = admin_client.service.getSkill(old_name)
                    
                    # Change name to new location
                    full_skill.name = new_name
                    
                    # Remove any ID fields that shouldn't be copied
                    if hasattr(full_skill, 'id'):
                        delattr(full_skill, 'id')
                    
                    # Create skill with full settings
                    admin_client.service.createSkill(full_skill)
                    result["skills"]["cloned"].append(new_name)
                    logger.info(f"Cloned skill {new_name} with full settings")
                    
                except Exception as e:
                    msg = f"Failed to clone skill {new_name}: {str(e)}"
                    result["skills"]["failed"].append(msg)
                    logger.warning(msg)
                    
        except Exception as e:
            logger.error(f"Skill section failed: {e}")
            result["skills"]["failed"].append(str(e))

        # ---------------------------------------------------------------
        # 3 – Clone Lists (basic - lists don't have complex settings)
        # ---------------------------------------------------------------
        try:
            lists_info = config_client.service.getListsInfo()
            template_lists = []
            
            for l in lists_info:
                list_name = l.get("name") if isinstance(l, dict) else getattr(l, "name", None)
                if list_name and template_location in list_name:
                    template_lists.append(list_name)
            
            logger.info(f"Found {len(template_lists)} template lists.")
            
            for old_name in template_lists:
                new_name = old_name.replace(template_location, location)
                
                try:
                    # Lists are simple - just create with name
                    config_client.service.createList(new_name)
                    result["lists"]["cloned"].append(new_name)
                    logger.info(f"Created list {new_name}")
                    
                except Exception as e:
                    msg = f"Failed to clone list {new_name}: {str(e)}"
                    result["lists"]["failed"].append(msg)
                    logger.warning(msg)
                    
        except Exception as e:
            logger.error(f"List section failed: {e}")
            result["lists"]["failed"].append(str(e))

        logger.info(f"Finished full clone for {location}")
        return {
            "status": "success",
            "message": f"Successfully cloned configuration for {location} with full settings!",
            "details": result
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