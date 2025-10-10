"""
Five9 Config Tool – WSDL DISCOVERY VERSION
---------------------------

This version logs all available WSDL methods and their signatures
so we can see exactly what the API provides.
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
logger.setLevel(logging.INFO)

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


def log_wsdl_methods(client, service_name):
    """Log all available methods and their signatures from WSDL"""
    logger.info(f"\n{'='*80}")
    logger.info(f"WSDL METHODS FOR {service_name}")
    logger.info(f"{'='*80}")
    
    for service in client.wsdl.services.values():
        logger.info(f"\nService: {service.name}")
        for port in service.ports.values():
            operations = sorted(port.binding._operations.values(), key=lambda x: x.name)
            
            for operation in operations:
                # Get operation details
                op_name = operation.name
                
                # Try to get input signature
                try:
                    if operation.input:
                        input_sig = operation.input.signature()
                        logger.info(f"\n  {op_name}{input_sig}")
                    else:
                        logger.info(f"\n  {op_name}()")
                except:
                    logger.info(f"\n  {op_name}(...)")
    
    logger.info(f"\n{'='*80}\n")


def get_five9_clients():
    if not FIVE9_USERNAME or not FIVE9_PASSWORD:
        raise HTTPException(status_code=500, detail="Missing credentials")

    try:
        session = requests.Session()
        session.auth = HTTPBasicAuth(FIVE9_USERNAME, FIVE9_PASSWORD)
        transport = Transport(session=session, timeout=60)
        settings = Settings(strict=False, xml_huge_tree=True)

        admin_client  = Client(wsdl=ADMIN_WSDL,  settings=settings, transport=transport)
        config_client = Client(wsdl=CONFIG_WSDL, settings=settings, transport=transport)

        # Log all available methods
        log_wsdl_methods(admin_client, "AdminWebService")
        log_wsdl_methods(config_client, "ConfigurationWebService")

        logger.info("Connected to Five9 successfully")
        return admin_client, config_client
    except Exception as e:
        logger.error(f"Connection failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


def safe_delete(client, item_type, name):
    """Try to delete, return True if we can create new"""
    try:
        if item_type == "campaign":
            client.service.deleteCampaign(name)
        elif item_type == "skill":
            client.service.deleteSkill(name)
        elif item_type == "list":
            client.service.deleteList(name)
        elif item_type == "profile":
            client.service.deleteCampaignProfile(name)
        elif item_type == "user_profile":
            client.service.deleteUserProfile(name)
        logger.info(f"✓ Deleted {name}")
        return True
    except Exception as e:
        error_msg = str(e).lower()
        if "doesn't exist" in error_msg:
            return True
        if "in use" in error_msg:
            logger.info(f"Item in use: {name}")
            return False
        logger.warning(f"Delete error for {name}: {e}")
        return True


@app.get("/")
def root():
    return {"status": "Five9 Config Tool live"}


@app.get("/api/test-connection")
def test_connection():
    admin_client, config_client = get_five9_clients()
    try:
        version = admin_client.service.getVersion()
        return {
            "Five9Version": version,
            "note": "Check server logs for complete WSDL method listings"
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/wsdl-info")
def wsdl_info():
    """Endpoint to trigger WSDL discovery and view in logs"""
    admin_client, config_client = get_five9_clients()
    
    # Count methods
    admin_methods = []
    config_methods = []
    
    for service in admin_client.wsdl.services.values():
        for port in service.ports.values():
            admin_methods = [op.name for op in port.binding._operations.values()]
    
    for service in config_client.wsdl.services.values():
        for port in service.ports.values():
            config_methods = [op.name for op in port.binding._operations.values()]
    
    return {
        "message": "WSDL methods logged to server console",
        "admin_method_count": len(admin_methods),
        "config_method_count": len(config_methods),
        "sample_admin_methods": sorted(admin_methods)[:20],
        "sample_config_methods": sorted(config_methods)[:20],
        "note": "Check Render logs for complete method signatures"
    }


@app.post("/api/configure")
def configure(payload: dict):
    location = payload.get("location")
    ghl_location_id = payload.get("ghlLocationId")
    ghl_pipeline_id = payload.get("ghlPipelineId")
    
    if not all([location, ghl_location_id, ghl_pipeline_id]):
        raise HTTPException(status_code=400, detail="Missing required fields")

    tz = payload.get("timezone", "EST").upper()
    template_location = {"PST": "Fullerton", "MST": "SLC", "CST": "Austin", "EST": "Detroit"}.get(tz, "Detroit")

    logger.info(f"\n{'='*80}")
    logger.info(f"STARTING CLONE: {template_location} → {location}")
    logger.info(f"GHL Location ID: {ghl_location_id}")
    logger.info(f"Pipeline ID: {ghl_pipeline_id}")
    logger.info(f"{'='*80}\n")
    
    admin_client, config_client = get_five9_clients()

    result = {
        "location": location,
        "template": template_location,
        "profiles": {"created": [], "failed": []},
        "user_profiles": {"created": [], "failed": []},
        "skills": {"created": [], "failed": []},
        "campaigns": {"created": [], "failed": []},
        "lists": {"created": [], "failed": []},
        "notes": []
    }

    try:
        # === CAMPAIGN PROFILES ===
        logger.info("Processing Campaign Profiles...")
        profiles = config_client.service.getCampaignProfiles()
        
        for p in profiles:
            if hasattr(p, 'name') and template_location in p.name and location not in p.name:
                old_name = p.name
                new_name = old_name.replace(template_location, location)
                
                logger.info(f"\nAttempting to clone profile: {old_name} → {new_name}")
                
                try:
                    can_create = safe_delete(config_client, "profile", new_name)
                    
                    if not can_create:
                        logger.info(f"Skipping {new_name} - already exists and in use")
                        result["profiles"]["created"].append(f"{new_name} (existing)")
                        continue
                    
                    # Serialize source to see all properties
                    source_dict = serialize_object(p)
                    logger.info(f"Source profile properties: {list(source_dict.keys())}")
                    
                    # Create new profile
                    new_profile = config_client.type_factory('ns0').campaignProfileInfo()
                    new_profile.name = new_name
                    
                    # Copy safe properties
                    for key in ['description', 'initialCallPriority', 'numberOfAttempts']:
                        if key in source_dict and source_dict[key]:
                            setattr(new_profile, key, source_dict[key])
                    
                    config_client.service.createCampaignProfile(new_profile)
                    result["profiles"]["created"].append(new_name)
                    logger.info(f"✓ Created profile: {new_name}")
                    
                except Exception as e:
                    error_msg = str(e)
                    logger.error(f"✗ Failed to create profile {new_name}: {error_msg}")
                    result["profiles"]["failed"].append(f"{new_name}: {error_msg}")

        # === USER PROFILES ===
        logger.info("\nProcessing User Profiles...")
        user_profiles = admin_client.service.getUserProfiles()
        template_isr = f"{template_location}_ISRs"
        
        for up in user_profiles:
            if hasattr(up, 'name') and template_location in up.name and location not in up.name:
                old_name = up.name
                new_name = old_name.replace(template_location, location)
                
                logger.info(f"\nAttempting to clone user profile: {old_name} → {new_name}")
                
                try:
                    safe_delete(admin_client, "user_profile", new_name)
                    
                    # Get complete ISRs template
                    source = admin_client.service.getUserProfile(template_isr)
                    source_dict = serialize_object(source)
                    logger.info(f"Source user profile properties: {list(source_dict.keys())}")
                    
                    # Create new profile with all properties
                    new_up = admin_client.type_factory('ns0').userProfile()
                    
                    # Copy all properties except name
                    for key, value in source_dict.items():
                        if key != 'name' and hasattr(new_up, key) and value is not None:
                            try:
                                setattr(new_up, key, value)
                            except:
                                pass
                    
                    # Set new values
                    new_up.name = new_name
                    new_up.agentsCanPerformCrmLookup = True
                    new_up.crmLookupCondition = f"(ghlLocationId = {ghl_location_id})"
                    new_up.crmSourceVariables = [f"ghlLocationId={ghl_location_id}"]
                    
                    admin_client.service.createUserProfile(new_up)
                    result["user_profiles"]["created"].append(new_name)
                    logger.info(f"✓ Created user profile: {new_name}")
                    
                except Exception as e:
                    error_msg = str(e)
                    logger.error(f"✗ Failed to create user profile {new_name}: {error_msg}")
                    result["user_profiles"]["failed"].append(f"{new_name}: {error_msg}")

        # === SKILLS ===
        logger.info("\nProcessing Skills...")
        skills = admin_client.service.getSkills()
        
        for s in skills:
            if hasattr(s, 'name') and template_location in s.name and location not in s.name:
                old_name = s.name
                new_name = old_name.replace(template_location, location)
                
                logger.info(f"\nAttempting to clone skill: {old_name} → {new_name}")
                
                try:
                    safe_delete(admin_client, "skill", new_name)
                    
                    # Get complete skill
                    source = admin_client.service.getSkill(old_name)
                    source_dict = serialize_object(source)
                    logger.info(f"Source skill properties: {list(source_dict.keys())}")
                    
                    # Try different createSkill signatures based on WSDL
                    try:
                        # Attempt 1: Just name
                        logger.info(f"Trying createSkill(name='{new_name}')")
                        admin_client.service.createSkill(new_name)
                        logger.info(f"✓ Success with createSkill(name)")
                    except Exception as e1:
                        logger.info(f"Attempt 1 failed: {e1}")
                        try:
                            # Attempt 2: Skill object
                            logger.info(f"Trying createSkill(skill_object)")
                            new_skill = admin_client.type_factory('ns0').skill()
                            new_skill.name = new_name
                            if 'description' in source_dict:
                                new_skill.description = source_dict['description']
                            if 'routeVoicemailsBySkill' in source_dict:
                                new_skill.routeVoicemailsBySkill = source_dict['routeVoicemailsBySkill']
                            admin_client.service.createSkill(new_skill)
                            logger.info(f"✓ Success with createSkill(skill_object)")
                        except Exception as e2:
                            logger.error(f"All createSkill attempts failed: {e2}")
                            raise e2
                    
                    result["skills"]["created"].append(new_name)
                    logger.info(f"✓ Created skill: {new_name}")
                    
                except Exception as e:
                    error_msg = str(e)
                    logger.error(f"✗ Failed to create skill {new_name}: {error_msg}")
                    result["skills"]["failed"].append(f"{new_name}: {error_msg}")

        # === CAMPAIGNS ===
        logger.info("\nProcessing Campaigns...")
        campaigns = config_client.service.getCampaigns()
        
        for c in campaigns:
            if hasattr(c, 'name') and template_location in c.name and location not in c.name:
                old_name = c.name
                new_name = old_name.replace(template_location, location)
                campaign_type = getattr(c, 'type', 'OUTBOUND')
                
                logger.info(f"\nAttempting to clone {campaign_type} campaign: {old_name} → {new_name}")
                
                try:
                    safe_delete(config_client, "campaign", new_name)
                    
                    # Get complete campaign
                    if campaign_type == "INBOUND":
                        source = config_client.service.getInboundCampaign(old_name)
                    elif campaign_type == "AUTODIAL":
                        source = config_client.service.getAutodialCampaign(old_name)
                    else:
                        source = config_client.service.getOutboundCampaign(old_name)
                    
                    source_dict = serialize_object(source)
                    logger.info(f"Source campaign properties: {list(source_dict.keys())[:10]}...")
                    
                    # Update location references
                    source_dict['name'] = new_name
                    if source_dict.get('profileName') and template_location in source_dict['profileName']:
                        source_dict['profileName'] = source_dict['profileName'].replace(template_location, location)
                    if source_dict.get('lists'):
                        source_dict['lists'] = [l.replace(template_location, location) if template_location in l else l 
                                                for l in source_dict['lists']]
                    if source_dict.get('skills'):
                        source_dict['skills'] = [s.replace(template_location, location) if template_location in s else s 
                                                 for s in source_dict['skills']]
                    
                    # Recreate campaign
                    if campaign_type == "INBOUND":
                        new_camp = config_client.type_factory('ns0').inboundCampaign()
                        create_method = config_client.service.createInboundCampaign
                    elif campaign_type == "AUTODIAL":
                        new_camp = config_client.type_factory('ns0').autodialCampaign()
                        create_method = config_client.service.createAutodialCampaign
                    else:
                        new_camp = config_client.type_factory('ns0').outboundCampaign()
                        create_method = config_client.service.createOutboundCampaign
                    
                    # Copy all properties
                    for key, value in source_dict.items():
                        if hasattr(new_camp, key) and value is not None:
                            try:
                                setattr(new_camp, key, value)
                            except:
                                pass
                    
                    create_method(new_camp)
                    result["campaigns"]["created"].append(new_name)
                    logger.info(f"✓ Created campaign: {new_name}")
                    
                    # Copy dispositions
                    try:
                        disps = config_client.service.getDispositions(old_name)
                        for disp in disps:
                            disp_dict = serialize_object(disp)
                            new_disp = config_client.type_factory('ns0').disposition()
                            for key, value in disp_dict.items():
                                if hasattr(new_disp, key) and value is not None:
                                    try:
                                        setattr(new_disp, key, value)
                                    except:
                                        pass
                            config_client.service.createDisposition(new_name, new_disp)
                        logger.info(f"  ✓ Copied {len(disps)} dispositions")
                    except Exception as de:
                        logger.warning(f"  Could not copy dispositions: {de}")
                        
                except Exception as e:
                    error_msg = str(e)
                    logger.error(f"✗ Failed to create campaign {new_name}: {error_msg}")
                    result["campaigns"]["failed"].append(f"{new_name}: {error_msg}")

        # === LISTS ===
        logger.info("\nProcessing Lists...")
        lists = config_client.service.getListsInfo()
        
        for l in lists:
            if hasattr(l, 'name') and template_location in l.name and location not in l.name:
                old_name = l.name
                new_name = old_name.replace(template_location, location)
                
                logger.info(f"\nAttempting to create list: {new_name}")
                
                try:
                    safe_delete(config_client, "list", new_name)
                    config_client.service.createList(new_name)
                    result["lists"]["created"].append(new_name)
                    logger.info(f"✓ Created list: {new_name}")
                except Exception as e:
                    error_msg = str(e)
                    logger.error(f"✗ Failed to create list {new_name}: {error_msg}")
                    result["lists"]["failed"].append(f"{new_name}: {error_msg}")

        # Add notes
        result["notes"].append(f"IMPORTANT: Configure campaign profile filters manually with Pipeline ID: {ghl_pipeline_id}")
        result["notes"].append("Check Render logs for detailed WSDL method information")
        
        logger.info(f"\n{'='*80}")
        logger.info(f"CLONE COMPLETE: {template_location} → {location}")
        logger.info(f"{'='*80}\n")
        
        return {
            "status": "success",
            "message": f"Cloned {template_location} to {location}",
            "result": result
        }

    except Exception as e:
        logger.error(f"Clone operation failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)