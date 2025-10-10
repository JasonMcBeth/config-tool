"""
Five9 Config Tool – Targeted Discovery Version
---------------------------

Captures only essential WSDL info in JSON format.
Minimal logging, maximum useful data.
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


logger = logging.getLogger("uvicorn")

app = FastAPI(title="Five9 Config Tool Backend")

ALLOWED_ORIGIN = os.getenv("ALLOWED_ORIGIN", "*")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[ALLOWED_ORIGIN] if ALLOWED_ORIGIN != "*" else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

FIVE9_USERNAME = os.getenv("FIVE9_USERNAME")
FIVE9_PASSWORD = os.getenv("FIVE9_PASSWORD")

ADMIN_WSDL  = "https://api.five9.com/wsadmin/v12/AdminWebService?wsdl"
CONFIG_WSDL = "https://api.five9.com/wsadmin/v12/ConfigurationWebService?wsdl"

# Store WSDL info globally
WSDL_INFO = {"admin": {}, "config": {}}


def extract_wsdl_methods(client, service_name):
    """Extract key methods we care about"""
    methods = {}
    
    for service in client.wsdl.services.values():
        for port in service.ports.values():
            for operation in port.binding._operations.values():
                op_name = operation.name
                
                # Only capture methods we actually use
                if any(keyword in op_name.lower() for keyword in [
                    'create', 'get', 'modify', 'delete', 'skill', 'campaign', 
                    'profile', 'list', 'disposition', 'user'
                ]):
                    try:
                        sig = operation.input.signature() if operation.input else "()"
                        methods[op_name] = sig
                    except:
                        methods[op_name] = "(...)"
    
    return methods


def get_five9_clients():
    global WSDL_INFO
    
    if not FIVE9_USERNAME or not FIVE9_PASSWORD:
        raise HTTPException(status_code=500, detail="Missing credentials")

    try:
        session = requests.Session()
        session.auth = HTTPBasicAuth(FIVE9_USERNAME, FIVE9_PASSWORD)
        transport = Transport(session=session, timeout=60)
        settings = Settings(strict=False, xml_huge_tree=True)

        admin_client  = Client(wsdl=ADMIN_WSDL,  settings=settings, transport=transport)
        config_client = Client(wsdl=CONFIG_WSDL, settings=settings, transport=transport)

        # Extract method signatures (only once)
        if not WSDL_INFO["admin"]:
            WSDL_INFO["admin"] = extract_wsdl_methods(admin_client, "Admin")
            WSDL_INFO["config"] = extract_wsdl_methods(config_client, "Config")

        return admin_client, config_client
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/")
def root():
    return {"status": "Five9 Config Tool live"}


@app.get("/api/wsdl-methods")
def wsdl_methods():
    """View all relevant WSDL methods in browser"""
    get_five9_clients()  # Ensure WSDL is loaded
    
    # Filter to most relevant methods
    relevant_admin = {k: v for k, v in WSDL_INFO["admin"].items() 
                     if k in ['createSkill', 'getSkill', 'createUserProfile', 'getUserProfile', 
                             'getContactRecords', 'addToList']}
    relevant_config = {k: v for k, v in WSDL_INFO["config"].items() 
                      if k in ['createCampaignProfile', 'getCampaignProfileFilter', 
                              'modifyCampaignProfileCrmCriteria', 'createInboundCampaign', 
                              'createOutboundCampaign', 'createAutodialCampaign', 'getDispositions',
                              'createDisposition', 'createList']}
    
    return {
        "critical_admin_methods": relevant_admin,
        "critical_config_methods": relevant_config,
        "note": "These are the exact signatures Five9 API expects"
    }


@app.get("/api/test-connection")
def test_connection():
    admin_client, config_client = get_five9_clients()
    try:
        version = admin_client.service.getVersion()
        return {"Five9Version": version, "wsdl_loaded": len(WSDL_INFO["admin"]) > 0}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/configure")
def configure(payload: dict):
    location = payload.get("location")
    ghl_location_id = payload.get("ghlLocationId")
    ghl_pipeline_id = payload.get("ghlPipelineId")
    
    if not all([location, ghl_location_id, ghl_pipeline_id]):
        raise HTTPException(status_code=400, detail="Missing required fields")

    tz = payload.get("timezone", "EST").upper()
    template_location = {"PST": "Fullerton", "MST": "SLC", "CST": "Austin", "EST": "Detroit"}.get(tz, "Detroit")

    admin_client, config_client = get_five9_clients()

    result = {
        "location": location,
        "template": template_location,
        "summary": {"profiles": 0, "user_profiles": 0, "skills": 0, "campaigns": 0, "lists": 0},
        "errors": [],
        "notes": []
    }

    try:
        # === CAMPAIGN PROFILES ===
        profiles = config_client.service.getCampaignProfiles()
        for p in profiles:
            if hasattr(p, 'name') and template_location in p.name and location not in p.name:
                new_name = p.name.replace(template_location, location)
                try:
                    try:
                        config_client.service.deleteCampaignProfile(new_name)
                    except:
                        pass
                    
                    profile = config_client.type_factory('ns0').campaignProfileInfo()
                    profile.name = new_name
                    if hasattr(p, 'description'):
                        profile.description = p.description
                    
                    config_client.service.createCampaignProfile(profile)
                    result["summary"]["profiles"] += 1
                except Exception as e:
                    result["errors"].append(f"Profile {new_name}: {str(e)[:100]}")

        # === USER PROFILES ===
        user_profiles = admin_client.service.getUserProfiles()
        template_isr = f"{template_location}_ISRs"
        
        for up in user_profiles:
            if hasattr(up, 'name') and template_location in up.name and location not in up.name:
                new_name = up.name.replace(template_location, location)
                try:
                    try:
                        admin_client.service.deleteUserProfile(new_name)
                    except:
                        pass
                    
                    source = admin_client.service.getUserProfile(template_isr)
                    source_dict = serialize_object(source)
                    
                    new_up = admin_client.type_factory('ns0').userProfile()
                    for key, value in source_dict.items():
                        if hasattr(new_up, key) and value is not None:
                            try:
                                setattr(new_up, key, value)
                            except:
                                pass
                    
                    new_up.name = new_name
                    new_up.agentsCanPerformCrmLookup = True
                    new_up.crmLookupCondition = f"(ghlLocationId = {ghl_location_id})"
                    new_up.crmSourceVariables = [f"ghlLocationId={ghl_location_id}"]
                    
                    admin_client.service.createUserProfile(new_up)
                    result["summary"]["user_profiles"] += 1
                except Exception as e:
                    result["errors"].append(f"UserProfile {new_name}: {str(e)[:100]}")

        # === SKILLS === 
        skills = admin_client.service.getSkills()
        for s in skills:
            if hasattr(s, 'name') and template_location in s.name and location not in s.name:
                new_name = s.name.replace(template_location, location)
                try:
                    try:
                        admin_client.service.deleteSkill(new_name)
                    except:
                        pass
                    
                    # Try just name first (most common)
                    try:
                        admin_client.service.createSkill(new_name)
                    except:
                        # If that fails, try with object
                        source = admin_client.service.getSkill(s.name)
                        new_skill = admin_client.type_factory('ns0').skill()
                        new_skill.name = new_name
                        if hasattr(source, 'description'):
                            new_skill.description = source.description
                        admin_client.service.createSkill(new_skill)
                    
                    result["summary"]["skills"] += 1
                except Exception as e:
                    result["errors"].append(f"Skill {new_name}: {str(e)[:100]}")

        # === CAMPAIGNS ===
        campaigns = config_client.service.getCampaigns()
        for c in campaigns:
            if hasattr(c, 'name') and template_location in c.name and location not in c.name:
                new_name = c.name.replace(template_location, location)
                campaign_type = getattr(c, 'type', 'OUTBOUND')
                
                try:
                    try:
                        config_client.service.deleteCampaign(new_name)
                    except:
                        pass
                    
                    if campaign_type == "INBOUND":
                        source = config_client.service.getInboundCampaign(c.name)
                        new_camp = config_client.type_factory('ns0').inboundCampaign()
                        create_fn = config_client.service.createInboundCampaign
                    elif campaign_type == "AUTODIAL":
                        source = config_client.service.getAutodialCampaign(c.name)
                        new_camp = config_client.type_factory('ns0').autodialCampaign()
                        create_fn = config_client.service.createAutodialCampaign
                    else:
                        source = config_client.service.getOutboundCampaign(c.name)
                        new_camp = config_client.type_factory('ns0').outboundCampaign()
                        create_fn = config_client.service.createOutboundCampaign
                    
                    source_dict = serialize_object(source)
                    for key, value in source_dict.items():
                        if hasattr(new_camp, key) and value is not None:
                            try:
                                setattr(new_camp, key, value)
                            except:
                                pass
                    
                    new_camp.name = new_name
                    if hasattr(new_camp, 'profileName') and new_camp.profileName:
                        new_camp.profileName = new_camp.profileName.replace(template_location, location)
                    if hasattr(new_camp, 'lists') and new_camp.lists:
                        new_camp.lists = [l.replace(template_location, location) for l in new_camp.lists]
                    if hasattr(new_camp, 'skills') and new_camp.skills:
                        new_camp.skills = [s.replace(template_location, location) for s in new_camp.skills]
                    
                    create_fn(new_camp)
                    result["summary"]["campaigns"] += 1
                    
                    # Copy dispositions
                    try:
                        disps = config_client.service.getDispositions(c.name)
                        for disp in disps:
                            d_dict = serialize_object(disp)
                            new_disp = config_client.type_factory('ns0').disposition()
                            for key, value in d_dict.items():
                                if hasattr(new_disp, key):
                                    try:
                                        setattr(new_disp, key, value)
                                    except:
                                        pass
                            config_client.service.createDisposition(new_name, new_disp)
                    except:
                        pass
                        
                except Exception as e:
                    result["errors"].append(f"Campaign {new_name}: {str(e)[:100]}")

        # === LISTS ===
        lists = config_client.service.getListsInfo()
        for l in lists:
            if hasattr(l, 'name') and template_location in l.name and location not in l.name:
                new_name = l.name.replace(template_location, location)
                try:
                    try:
                        config_client.service.deleteList(new_name)
                    except:
                        pass
                    config_client.service.createList(new_name)
                    result["summary"]["lists"] += 1
                except Exception as e:
                    result["errors"].append(f"List {new_name}: {str(e)[:100]}")

        result["notes"].append(f"Configure filters manually with Pipeline ID: {ghl_pipeline_id}")
        result["notes"].append(f"Visit /api/wsdl-methods to see exact API signatures")
        
        return {"status": "success", "result": result}

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)