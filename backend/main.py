"""
Five9 Config Tool – Backend (COMPLETE FIX v5)
---------------------------

Comprehensive fixes:
- User profile: copies layout, enables lookup, sets CRM source variable
- Skills: fixed creation with proper syntax
- Manual list: copies contacts properly
- Campaigns: assigns lists and copies dispositions
- Campaign profiles: copies full filter with layout, updates pipeline ID
"""

import os
import requests
import logging
import copy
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
# Helper – Safely delete existing items (OVERWRITE MODE)
# ---------------------------------------------------------------------
def safe_delete_item(client, item_type, item_name, logger):
    """Delete an existing Five9 item if it exists."""
    try:
        if item_type == "campaign":
            client.service.deleteCampaign(item_name)
            logger.info(f"✓ Deleted existing campaign: {item_name}")
        elif item_type == "skill":
            client.service.deleteSkill(item_name)
            logger.info(f"✓ Deleted existing skill: {item_name}")
        elif item_type == "list":
            client.service.deleteList(item_name)
            logger.info(f"✓ Deleted existing list: {item_name}")
        elif item_type == "campaign_profile":
            client.service.deleteCampaignProfile(item_name)
            logger.info(f"✓ Deleted existing campaign profile: {item_name}")
        elif item_type == "user_profile":
            client.service.deleteUserProfile(item_name)
            logger.info(f"✓ Deleted existing user profile: {item_name}")
        return True
    except Exception as e:
        error_msg = str(e).lower()
        if "doesn't exist" in error_msg or "not found" in error_msg:
            return True  # Item doesn't exist, that's fine
        if "in use" in error_msg:
            logger.info(f"Item in use, will modify instead: {item_name}")
            return False  # Item exists and is in use
        logger.warning(f"Error deleting {item_type} {item_name}: {e}")
        return True  # Continue anyway


# ---------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------
@app.get("/")
def root():
    return {"status": "Five9 Config Tool backend is live"}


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
    """Full clone with OVERWRITE and source protection."""

    location = payload.get("location")
    ghl_location_id = payload.get("ghlLocationId")
    ghl_pipeline_id = payload.get("ghlPipelineId")
    
    if not location:
        raise HTTPException(status_code=400, detail="Missing 'location' in request body.")
    if not ghl_location_id:
        raise HTTPException(status_code=400, detail="Missing 'ghlLocationId' in request body.")
    if not ghl_pipeline_id:
        raise HTTPException(status_code=400, detail="Missing 'ghlPipelineId' in request body.")

    tz = payload.get("timezone", "EST").upper()
    template_location = {
        "PST": "Fullerton",
        "MST": "SLC",
        "CST": "Austin",
        "EST": "Detroit",
    }.get(tz, "Detroit")

    logger.info(f"Starting OVERWRITE clone for {location} (template: {template_location})")
    logger.info(f"GHL Location ID: {ghl_location_id}, Pipeline ID: {ghl_pipeline_id}")

    admin_client, config_client = get_five9_clients()

    result = {
        "location": location,
        "template_used": template_location,
        "campaign_profiles": {"cloned": [], "failed": []},
        "user_profiles": {"cloned": [], "failed": []},
        "skills": {"cloned": [], "failed": []},
        "campaigns": {"cloned": [], "failed": []},
        "lists": {"cloned": [], "failed": []},
        "assignments": {"lists": [], "skills": [], "dispositions": [], "failed": []},
    }

    # Track created items for later assignment
    created_campaigns = []
    created_skills = []

    try:
        # ---------------------------------------------------------------
        # 1 – Clone Campaign Profiles (ONLY FROM TEMPLATE)
        # ---------------------------------------------------------------
        try:
            profiles = config_client.service.getCampaignProfiles()
            template_profiles = []
            
            for p in profiles:
                profile_name = getattr(p, "name", None)
                if profile_name and template_location in profile_name and location not in profile_name:
                    template_profiles.append(profile_name)
            
            logger.info(f"Found {len(template_profiles)} template campaign profiles from {template_location}.")
            
            for old_name in template_profiles:
                new_name = old_name.replace(template_location, location)
                try:
                    can_delete = safe_delete_item(config_client, "campaign_profile", new_name, logger)
                    
                    # Get FULL source profile with filter
                    source_profile = config_client.service.getCampaignProfile(old_name)
                    
                    if can_delete:
                        # Deep copy the entire profile
                        new_profile = copy.deepcopy(source_profile)
                        new_profile.name = new_name
                        
                        config_client.service.createCampaignProfile(new_profile)
                        result["campaign_profiles"]["cloned"].append(new_name)
                        logger.info(f"✓ Created campaign profile: {new_name}")
                    else:
                        result["campaign_profiles"]["cloned"].append(f"{new_name} (updated)")
                        logger.info(f"✓ Updating existing campaign profile: {new_name}")
                    
                    # Get the full filter with layout from source
                    try:
                        source_filter = config_client.service.getCampaignProfileFilter(old_name)
                        
                        if source_filter:
                            # Deep copy the filter to preserve layout
                            new_filter = copy.deepcopy(source_filter)
                            
                            # Update the pipeline ID in the criteria
                            if hasattr(new_filter, 'criteria') and new_filter.criteria:
                                for criterion in new_filter.criteria:
                                    if hasattr(criterion, 'field') and criterion.field == 'ghlStageID':
                                        criterion.value = str(ghl_pipeline_id)
                                        logger.info(f"Updated ghlStageID to {ghl_pipeline_id}")
                            
                            # Apply the complete filter with layout
                            config_client.service.modifyCampaignProfileCrmCriteria(new_name, new_filter)
                            logger.info(f"✓ Applied filter with layout and updated pipeline ID")
                    except Exception as fe:
                        logger.warning(f"Could not copy/update filter: {fe}")
                    
                except Exception as e:
                    msg = f"{new_name}: {str(e)}"
                    result["campaign_profiles"]["failed"].append(msg)
                    logger.warning(f"✗ Failed: {msg}")
        except Exception as e:
            logger.error(f"Campaign profile section failed: {e}")
            result["campaign_profiles"]["failed"].append(str(e))

        # ---------------------------------------------------------------
        # 2 – Clone User Profiles (ONLY FROM TEMPLATE)
        # ---------------------------------------------------------------
        try:
            # Use the template location's ISRs profile
            isr_template_name = f"{template_location}_ISRs"
            isr_template_profile = None
            
            try:
                isr_template_profile = admin_client.service.getUserProfile(isr_template_name)
                logger.info(f"Found ISRs template: {isr_template_name}")
            except:
                logger.warning(f"ISRs template not found: {isr_template_name}")
            
            user_profiles = admin_client.service.getUserProfiles()
            template_user_profiles = []
            
            for up in user_profiles:
                profile_name = getattr(up, "name", None)
                if profile_name and template_location in profile_name and location not in profile_name:
                    template_user_profiles.append(profile_name)
            
            logger.info(f"Found {len(template_user_profiles)} template user profiles from {template_location}.")
            
            for old_name in template_user_profiles:
                new_name = old_name.replace(template_location, location)
                try:
                    safe_delete_item(admin_client, "user_profile", new_name, logger)
                    
                    # Get source profile (use ISRs template for this location)
                    source_profile = admin_client.service.getUserProfile(isr_template_name if isr_template_profile else old_name)
                    
                    # Deep copy the entire profile to preserve layout
                    new_profile = copy.deepcopy(source_profile)
                    new_profile.name = new_name
                    
                    # CRITICAL: Enable "Users Can Perform Lookup"
                    new_profile.agentsCanPerformCrmLookup = True
                    
                    # Set the CRM source variable with GHL Location ID
                    if not hasattr(new_profile, 'crmSourceVariables') or new_profile.crmSourceVariables is None:
                        new_profile.crmSourceVariables = admin_client.type_factory('ns0').stringList()
                    
                    # Add the ghlLocationId as a source variable
                    new_profile.crmSourceVariables = [f"ghlLocationId={ghl_location_id}"]
                    
                    # Update lookup condition
                    new_profile.crmLookupCondition = f"(ghlLocationId = {ghl_location_id})"
                    
                    admin_client.service.createUserProfile(new_profile)
                    result["user_profiles"]["cloned"].append(new_name)
                    logger.info(f"✓ Cloned user profile: {new_name} with lookup enabled")
                    
                except Exception as e:
                    msg = f"{new_name}: {str(e)}"
                    result["user_profiles"]["failed"].append(msg)
                    logger.warning(f"✗ Failed: {msg}")
        except Exception as e:
            logger.error(f"User profile section failed: {e}")
            result["user_profiles"]["failed"].append(str(e))

        # ---------------------------------------------------------------
        # 3 – Clone Skills (ONLY FROM TEMPLATE)
        # ---------------------------------------------------------------
        try:
            skills = admin_client.service.getSkills()
            template_skills = []
            
            for s in skills:
                skill_name = getattr(s, "name", None)
                if skill_name and template_location in skill_name and location not in skill_name:
                    template_skills.append(skill_name)
            
            logger.info(f"Found {len(template_skills)} template skills from {template_location}.")
            
            for old_name in template_skills:
                new_name = old_name.replace(template_location, location)
                
                try:
                    safe_delete_item(admin_client, "skill", new_name, logger)
                    
                    # Get source skill
                    source_skill = admin_client.service.getSkill(old_name)
                    
                    # Deep copy to preserve all properties
                    new_skill = copy.deepcopy(source_skill)
                    new_skill.name = new_name
                    
                    # Create with empty user list
                    admin_client.service.createSkill(new_skill, [])
                    result["skills"]["cloned"].append(new_name)
                    created_skills.append(new_name)
                    logger.info(f"✓ Cloned skill: {new_name}")
                    
                except Exception as e:
                    msg = f"{new_name}: {str(e)}"
                    result["skills"]["failed"].append(msg)
                    logger.warning(f"✗ Failed: {msg}")
                    
        except Exception as e:
            logger.error(f"Skill section failed: {e}")
            result["skills"]["failed"].append(str(e))

        # ---------------------------------------------------------------
        # 4 – Clone Campaigns (ONLY FROM TEMPLATE)
        # ---------------------------------------------------------------
        try:
            campaigns = config_client.service.getCampaigns()
            template_campaigns = []
            
            for c in campaigns:
                campaign_name = getattr(c, "name", None)
                campaign_type = getattr(c, "type", "OUTBOUND")
                if campaign_name and template_location in campaign_name and location not in campaign_name:
                    template_campaigns.append((campaign_name, campaign_type))
            
            logger.info(f"Found {len(template_campaigns)} template campaigns from {template_location}.")
            
            for old_name, campaign_type in template_campaigns:
                new_name = old_name.replace(template_location, location)
                
                try:
                    safe_delete_item(config_client, "campaign", new_name, logger)
                    
                    # Get source campaign
                    if campaign_type == "INBOUND":
                        source_campaign = config_client.service.getInboundCampaign(old_name)
                    elif campaign_type == "AUTODIAL":
                        source_campaign = config_client.service.getAutodialCampaign(old_name)
                    else:
                        source_campaign = config_client.service.getOutboundCampaign(old_name)
                    
                    # Deep copy to avoid modifying source
                    new_campaign = copy.deepcopy(source_campaign)
                    
                    # Change name and profile reference
                    new_campaign.name = new_name
                    if hasattr(new_campaign, 'profileName') and new_campaign.profileName:
                        if template_location in new_campaign.profileName:
                            new_campaign.profileName = new_campaign.profileName.replace(template_location, location)
                    
                    # Update list names if they exist
                    if hasattr(new_campaign, 'lists') and new_campaign.lists:
                        updated_lists = []
                        for list_name in new_campaign.lists:
                            if template_location in list_name:
                                updated_lists.append(list_name.replace(template_location, location))
                            else:
                                updated_lists.append(list_name)
                        new_campaign.lists = updated_lists
                    
                    # Create campaign
                    if campaign_type == "INBOUND":
                        config_client.service.createInboundCampaign(new_campaign)
                    elif campaign_type == "AUTODIAL":
                        config_client.service.createAutodialCampaign(new_campaign)
                    else:
                        config_client.service.createOutboundCampaign(new_campaign)
                    
                    result["campaigns"]["cloned"].append(new_name)
                    created_campaigns.append((new_name, campaign_type))
                    logger.info(f"✓ Cloned campaign: {new_name}")
                    
                    # Copy dispositions
                    try:
                        source_dispositions = config_client.service.getDispositions(old_name)
                        if source_dispositions:
                            for disp in source_dispositions:
                                # Deep copy disposition
                                new_disp = copy.deepcopy(disp)
                                config_client.service.createDisposition(new_name, new_disp)
                            result["assignments"]["dispositions"].append(f"Copied {len(source_dispositions)} dispositions to {new_name}")
                            logger.info(f"✓ Copied {len(source_dispositions)} dispositions to {new_name}")
                    except Exception as de:
                        logger.warning(f"Could not copy dispositions for {new_name}: {de}")
                    
                except Exception as e:
                    msg = f"{new_name}: {str(e)}"
                    result["campaigns"]["failed"].append(msg)
                    logger.warning(f"✗ Failed: {msg}")
                    
        except Exception as e:
            logger.error(f"Campaign section failed: {e}")
            result["campaigns"]["failed"].append(str(e))

        # ---------------------------------------------------------------
        # 5 – Clone Lists (ONLY FROM TEMPLATE, with Manual list contents)
        # ---------------------------------------------------------------
        try:
            lists_info = config_client.service.getListsInfo()
            template_lists = []
            
            for l in lists_info:
                list_name = getattr(l, "name", None)
                if list_name and template_location in list_name and location not in list_name:
                    template_lists.append(list_name)
            
            logger.info(f"Found {len(template_lists)} template lists from {template_location}.")
            
            for old_name in template_lists:
                new_name = old_name.replace(template_location, location)
                
                try:
                    safe_delete_item(config_client, "list", new_name, logger)
                    
                    # Create list
                    config_client.service.createList(new_name)
                    result["lists"]["cloned"].append(new_name)
                    logger.info(f"✓ Created list: {new_name}")
                    
                    # Copy contents if "Manual" in name
                    if "Manual" in old_name:
                        try:
                            # Get list data from old list
                            list_data = config_client.service.getListData(old_name)
                            
                            if list_data and hasattr(list_data, 'records') and list_data.records:
                                # Get field mapping
                                fields = list_data.fields if hasattr(list_data, 'fields') else []
                                
                                # Import records to new list
                                if fields and len(list_data.records) > 0:
                                    config_client.service.loadListData(
                                        listName=new_name,
                                        fieldsMapping=fields,
                                        records=list_data.records
                                    )
                                    logger.info(f"✓ Copied {len(list_data.records)} records to {new_name}")
                        except Exception as e:
                            logger.warning(f"Could not copy list contents: {e}")
                    
                except Exception as e:
                    msg = f"{new_name}: {str(e)}"
                    result["lists"]["failed"].append(msg)
                    logger.warning(f"✗ Failed: {msg}")
                    
        except Exception as e:
            logger.error(f"List section failed: {e}")
            result["lists"]["failed"].append(str(e))

        # ---------------------------------------------------------------
        # 6 – Assign Skills to Campaigns
        # ---------------------------------------------------------------
        logger.info("Starting skill assignments to campaigns...")
        
        for campaign_name, campaign_type in created_campaigns:
            try:
                # Get the campaign object
                if campaign_type == "INBOUND":
                    campaign_obj = config_client.service.getInboundCampaign(campaign_name)
                elif campaign_type == "AUTODIAL":
                    campaign_obj = config_client.service.getAutodialCampaign(campaign_name)
                else:
                    campaign_obj = config_client.service.getOutboundCampaign(campaign_name)
                
                # Ensure skills array exists
                if not hasattr(campaign_obj, 'skills') or campaign_obj.skills is None:
                    campaign_obj.skills = []
                
                # Add all created skills
                skills_added = False
                for skill_name in created_skills:
                    if skill_name not in campaign_obj.skills:
                        campaign_obj.skills.append(skill_name)
                        skills_added = True
                        result["assignments"]["skills"].append(f"{skill_name} → {campaign_name}")
                
                # Update campaign if skills were added
                if skills_added:
                    if campaign_type == "INBOUND":
                        config_client.service.modifyInboundCampaign(campaign_obj)
                    elif campaign_type == "AUTODIAL":
                        config_client.service.modifyAutodialCampaign(campaign_obj)
                    else:
                        config_client.service.modifyOutboundCampaign(campaign_obj)
                    logger.info(f"✓ Assigned skills to {campaign_name}")
                        
            except Exception as e:
                msg = f"Failed to assign skills to {campaign_name}: {str(e)}"
                result["assignments"]["failed"].append(msg)
                logger.warning(f"✗ {msg}")

        logger.info(f"✓ Finished clone for {location}")
        return {
            "status": "success",
            "message": f"Clone completed for {location}!",
            "details": result
        }

    except Exception as e:
        logger.error(f"Clone failed for {location}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)