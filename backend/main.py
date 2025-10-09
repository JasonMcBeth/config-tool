"""
Five9 Config Tool – Backend (COMPLETE FIX v4)
---------------------------

Fixes:
- Uses correct SOAP types (campaignProfileInfo not campaignProfile)
- Proper skill creation with correct parameter name (skillInfo)
- Modifies campaign profiles instead of deleting when in use
- Deep copy protection for source templates
- List content copying for Manual lists (fixed lookup criteria)
- Fixed CRM criteria grouping for campaign profiles
- Fixed user profile role requirement
- Assigns lists by modifying campaigns (not addListToCampaign)
- Assigns skills to all newly created campaigns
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
        "assignments": {"lists": [], "skills": [], "failed": []},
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
                # CRITICAL: Only match template location, NOT the new location
                if profile_name and template_location in profile_name and location not in profile_name:
                    template_profiles.append(profile_name)
            
            logger.info(f"Found {len(template_profiles)} template campaign profiles from {template_location}.")
            
            for old_name in template_profiles:
                new_name = old_name.replace(template_location, location)
                try:
                    # Try to delete if exists (OVERWRITE)
                    can_delete = safe_delete_item(config_client, "campaign_profile", new_name, logger)
                    
                    # Get source profile (DON'T MODIFY)
                    source_profile = config_client.service.getCampaignProfileFilter(old_name)
                    
                    if can_delete:
                        # Create new profile using correct type: campaignProfileInfo
                        profile = config_client.type_factory('ns0').campaignProfileInfo()
                        profile.name = new_name
                        
                        # Copy safe attributes
                        if hasattr(source_profile, 'description'):
                            profile.description = source_profile.description
                        if hasattr(source_profile, 'initialCallPriority'):
                            profile.initialCallPriority = source_profile.initialCallPriority
                        if hasattr(source_profile, 'numberOfAttempts'):
                            profile.numberOfAttempts = source_profile.numberOfAttempts
                        
                        config_client.service.createCampaignProfile(profile)
                        result["campaign_profiles"]["cloned"].append(new_name)
                        logger.info(f"✓ Created campaign profile: {new_name}")
                    else:
                        # Profile exists and is in use, just update the filter
                        result["campaign_profiles"]["cloned"].append(f"{new_name} (updated)")
                        logger.info(f"✓ Updating existing campaign profile: {new_name}")
                    
                    # Update filter with Pipeline ID using proper CRM criteria grouping
                    try:
                        # Create proper CRM criteria grouping
                        criteria_grouping = config_client.type_factory('ns0').crmCriteriaGrouping()
                        criteria_grouping.type = 'AND'  # Use AND logic for criteria
                        
                        # Create the criteria
                        criteria = config_client.type_factory('ns0').crmCriteria()
                        criteria.field = 'ghlStageID'
                        criteria.operator = 'EQUAL_TO'
                        criteria.value = str(ghl_pipeline_id)
                        
                        criteria_grouping.criteria = [criteria]
                        
                        config_client.service.modifyCampaignProfileCrmCriteria(new_name, criteria_grouping)
                        logger.info(f"✓ Updated filter with pipeline ID: {ghl_pipeline_id}")
                    except Exception as fe:
                        logger.warning(f"Could not update filter: {fe}")
                    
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
            # Get ISRs template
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
                # CRITICAL: Only match template location, NOT the new location
                if profile_name and template_location in profile_name and location not in profile_name:
                    template_user_profiles.append(profile_name)
            
            logger.info(f"Found {len(template_user_profiles)} template user profiles from {template_location}.")
            
            for old_name in template_user_profiles:
                new_name = old_name.replace(template_location, location)
                try:
                    # Delete if exists (OVERWRITE)
                    safe_delete_item(admin_client, "user_profile", new_name, logger)
                    
                    # Get source (DON'T MODIFY)
                    source_profile = admin_client.service.getUserProfile(old_name)
                    
                    # Create new profile
                    user_profile = admin_client.type_factory('ns0').userProfile()
                    user_profile.name = new_name
                    
                    # Copy attributes
                    for attr in ['description', 'maxChatsPerAgent', 'maxEmailsPerAgent']:
                        if hasattr(source_profile, attr):
                            setattr(user_profile, attr, getattr(source_profile, attr))
                    
                    # FIXED: Copy roles from source (required!)
                    if hasattr(source_profile, 'roles') and source_profile.roles:
                        user_profile.roles = source_profile.roles
                    else:
                        # If no roles in source, assign a default role
                        user_profile.roles = ['Agent']
                        logger.info(f"No roles in source, using default: Agent")
                    
                    # Set lookup condition with GHL Location ID
                    user_profile.crmLookupCondition = f"(ghlLocationId = {ghl_location_id})"
                    
                    # Copy data fields from ISRs template
                    if isr_template_profile and hasattr(isr_template_profile, 'crmDataFields'):
                        user_profile.crmDataFields = isr_template_profile.crmDataFields
                        logger.info(f"Copied data fields from {isr_template_name}")
                    
                    admin_client.service.createUserProfile(user_profile)
                    result["user_profiles"]["cloned"].append(new_name)
                    logger.info(f"✓ Cloned user profile: {new_name}")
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
                # CRITICAL: Only match template location, NOT the new location
                if skill_name and template_location in skill_name and location not in skill_name:
                    template_skills.append(skill_name)
            
            logger.info(f"Found {len(template_skills)} template skills from {template_location}.")
            
            for old_name in template_skills:
                new_name = old_name.replace(template_location, location)
                
                try:
                    # Delete if exists (OVERWRITE)
                    safe_delete_item(admin_client, "skill", new_name, logger)
                    
                    # Get source (DON'T MODIFY)
                    source_skill = admin_client.service.getSkill(old_name)
                    
                    # Create new skill
                    skill = admin_client.type_factory('ns0').skill()
                    skill.name = new_name
                    
                    # Copy attributes
                    for attr in ['description', 'routeVoicemailsBySkill']:
                        if hasattr(source_skill, attr):
                            setattr(skill, attr, getattr(source_skill, attr))
                    
                    # FIXED: Correct parameter name is 'skillInfo'
                    admin_client.service.createSkill(skillInfo=skill)
                    result["skills"]["cloned"].append(new_name)
                    created_skills.append(new_name)  # Track for later assignment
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
                # CRITICAL: Only match template location, NOT the new location
                if campaign_name and template_location in campaign_name and location not in campaign_name:
                    template_campaigns.append((campaign_name, campaign_type))
            
            logger.info(f"Found {len(template_campaigns)} template campaigns from {template_location}.")
            
            for old_name, campaign_type in template_campaigns:
                new_name = old_name.replace(template_location, location)
                
                try:
                    # Delete if exists (OVERWRITE)
                    safe_delete_item(config_client, "campaign", new_name, logger)
                    
                    # Get source (DON'T MODIFY - we'll deep copy it)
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
                    
                    # Create campaign
                    if campaign_type == "INBOUND":
                        config_client.service.createInboundCampaign(new_campaign)
                    elif campaign_type == "AUTODIAL":
                        config_client.service.createAutodialCampaign(new_campaign)
                    else:
                        config_client.service.createOutboundCampaign(new_campaign)
                    
                    result["campaigns"]["cloned"].append(new_name)
                    created_campaigns.append((new_name, campaign_type))  # Track for later assignment
                    logger.info(f"✓ Cloned campaign: {new_name}")
                    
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
                # CRITICAL: Only match template location, NOT the new location
                if list_name and template_location in list_name and location not in list_name:
                    template_lists.append(list_name)
            
            logger.info(f"Found {len(template_lists)} template lists from {template_location}.")
            
            for old_name in template_lists:
                new_name = old_name.replace(template_location, location)
                
                try:
                    # Delete if exists (OVERWRITE)
                    safe_delete_item(config_client, "list", new_name, logger)
                    
                    # Create list
                    config_client.service.createList(new_name)
                    result["lists"]["cloned"].append(new_name)
                    logger.info(f"✓ Created list: {new_name}")
                    
                    # Copy contents if "Manual" in name
                    if "Manual" in old_name:
                        try:
                            # FIXED: getContactRecords only needs list name
                            records = admin_client.service.getContactRecords(old_name)
                            
                            if records and len(records) > 0:
                                fields_result = admin_client.service.getContactFields()
                                field_names = [getattr(f, "name") for f in fields_result]
                                
                                records_to_import = []
                                for record in records:
                                    record_values = getattr(record, "values", None)
                                    if record_values:
                                        data = getattr(record_values, "data", [])
                                        records_to_import.append(data)
                                
                                if records_to_import:
                                    admin_client.service.addToList(new_name, field_names, records_to_import)
                                    logger.info(f"✓ Copied {len(records_to_import)} records to {new_name}")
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
        # 6 – Assign Lists to Campaigns (by modifying campaigns)
        # ---------------------------------------------------------------
        logger.info("Starting list assignments to campaigns...")
        
        leads_list_name = f"{location}_Leads"
        manual_list_name = f"{location}_Manual_Outbound"
        manual_campaign_name = f"{location}_Manual_Outbound"
        
        for campaign_name, campaign_type in created_campaigns:
            try:
                # Skip INBOUND campaigns - they don't use lists
                if campaign_type == "INBOUND":
                    continue
                
                # Determine which list to assign
                list_to_assign = None
                
                # Check if this is the Manual_Outbound campaign
                if campaign_name == manual_campaign_name:
                    list_to_assign = manual_list_name
                # Skip campaigns with Manual, DNIS, or Inbound in name
                elif any(keyword in campaign_name for keyword in ["Manual", "DNIS", "Inbound"]):
                    continue
                else:
                    # Assign Leads list to all other campaigns
                    list_to_assign = leads_list_name
                
                if list_to_assign:
                    # Get the campaign, modify it to add the list, then update it
                    if campaign_type == "AUTODIAL":
                        campaign_obj = config_client.service.getAutodialCampaign(campaign_name)
                        # Add list to campaign's list array
                        if not hasattr(campaign_obj, 'lists') or campaign_obj.lists is None:
                            campaign_obj.lists = []
                        if list_to_assign not in campaign_obj.lists:
                            campaign_obj.lists.append(list_to_assign)
                        config_client.service.modifyAutodialCampaign(campaign_obj)
                    else:  # OUTBOUND
                        campaign_obj = config_client.service.getOutboundCampaign(campaign_name)
                        # Add list to campaign's list array
                        if not hasattr(campaign_obj, 'lists') or campaign_obj.lists is None:
                            campaign_obj.lists = []
                        if list_to_assign not in campaign_obj.lists:
                            campaign_obj.lists.append(list_to_assign)
                        config_client.service.modifyOutboundCampaign(campaign_obj)
                    
                    result["assignments"]["lists"].append(f"{list_to_assign} → {campaign_name}")
                    logger.info(f"✓ Assigned list {list_to_assign} to campaign {campaign_name}")
                    
            except Exception as e:
                msg = f"Failed to assign list to {campaign_name}: {str(e)}"
                result["assignments"]["failed"].append(msg)
                logger.warning(f"✗ {msg}")

        # ---------------------------------------------------------------
        # 7 – Assign Skills to Campaigns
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
                
                # Add all created skills to this campaign
                skills_added = False
                for skill_name in created_skills:
                    if skill_name not in campaign_obj.skills:
                        campaign_obj.skills.append(skill_name)
                        skills_added = True
                        result["assignments"]["skills"].append(f"{skill_name} → {campaign_name}")
                        logger.info(f"✓ Assigned skill {skill_name} to campaign {campaign_name}")
                
                # Update the campaign if skills were added
                if skills_added:
                    if campaign_type == "INBOUND":
                        config_client.service.modifyInboundCampaign(campaign_obj)
                    elif campaign_type == "AUTODIAL":
                        config_client.service.modifyAutodialCampaign(campaign_obj)
                    else:
                        config_client.service.modifyOutboundCampaign(campaign_obj)
                        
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