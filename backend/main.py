import os
import csv
import traceback
import logging
import sys
from typing import Dict, List, Optional
import requests
from requests.auth import HTTPBasicAuth
from zeep import Client, Settings, Transport
from zeep.exceptions import Fault
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# ==============================================================
# 🔧 LOGGING CONFIGURATION
# ==============================================================

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    stream=sys.stdout
)
logger = logging.getLogger(__name__)

# ==============================================================
# 🔧 CONFIGURATION
# ==============================================================

DEFAULT_LOCATION_MAP = {
    "CST": "Brookfield",
    "EST": "Miami",
    "MST": "Phoenix",
    "PST": "Fullerton"
}

ADMIN_WSDL = "https://api.five9.com/wsadmin/v12/AdminWebService?wsdl"
CONFIG_WSDL = "https://api.five9.com/wsadmin/v12/ConfigurationWebService?wsdl"

# ==============================================================
# 🚀 FASTAPI SETUP
# ==============================================================

app = FastAPI(title="Five9 Config Backend", version="7.0.0")

frontend_origin = os.getenv("FRONTEND_URL", "").strip()
origins = [
    frontend_origin,
    "https://five9-config-frontend.onrender.com",
    "http://localhost:3000",
]
origins = [o for o in origins if o]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ==============================================================
# 📦 REQUEST MODEL
# ==============================================================

class ConfigPayload(BaseModel):
    username: str
    password: str
    location: str
    timezone: str
    ghlLocationId: str = ""

# ==============================================================
# 🛠️ HELPER FUNCTIONS
# ==============================================================

def create_soap_clients(username: str, password: str) -> tuple:
    """Create and return configured SOAP clients for Config and Admin services."""
    settings = Settings(strict=False, xml_huge_tree=True)
    
    try:
        # Config client
        config_session = requests.Session()
        config_session.auth = HTTPBasicAuth(username, password)
        config_transport = Transport(session=config_session, timeout=60)
        config_client = Client(wsdl=CONFIG_WSDL, settings=settings, transport=config_transport)
        config_factory = config_client.type_factory('ns0')

        # Admin client
        admin_session = requests.Session()
        admin_session.auth = HTTPBasicAuth(username, password)
        admin_transport = Transport(session=admin_session, timeout=60)
        admin_client = Client(wsdl=ADMIN_WSDL, settings=settings, transport=admin_transport)
        admin_factory = admin_client.type_factory('ns0')

        return config_client, config_factory, admin_client, admin_factory
    
    except Exception as e:
        logger.error(f"Failed to create SOAP clients: {e}")
        traceback.print_exc()
        raise HTTPException(status_code=401, detail=f"Failed to authenticate with Five9 API: {e}")

def safe_api_call(func, *args, **kwargs) -> Optional[any]:
    """Wrapper for API calls with error handling."""
    try:
        return func(*args, **kwargs)
    except Fault as e:
        if "already exists" in e.message.lower():
            logger.warning(f"Resource already exists: {e.message}")
            return None
        else:
            logger.error(f"API Fault: {e.message}")
            raise
    except Exception as e:
        logger.error(f"Unexpected error in API call: {e}")
        traceback.print_exc()
        raise

def get_campaign_dispositions(config_client, profile_name: str) -> List:
    """Get dispositions from a campaign profile."""
    try:
        # Use getCampaignProfileDispositions method from API
        dispositions = config_client.service.getCampaignProfileDispositions(
            profileName=profile_name
        )
        return dispositions if dispositions else []
    except Exception as e:
        logger.error(f"Failed to get dispositions for profile '{profile_name}': {e}")
        return []

def copy_dispositions_to_profile(admin_client, admin_factory, source_profile: str, target_profile: str) -> bool:
    """Copy disposition assignments from source profile to target profile."""
    try:
        # Get dispositions from source profile
        source_dispositions = admin_client.service.getCampaignProfileDispositions(
            profileName=source_profile
        )
        
        if not source_dispositions:
            logger.info(f"No dispositions found on source profile '{source_profile}'")
            return True
        
        logger.info(f"Found {len(source_dispositions)} disposition(s) on source profile")
        
        # Extract disposition names
        disposition_names = []
        for disp_count in source_dispositions:
            if hasattr(disp_count, 'dispositions'):
                disposition_names.extend(disp_count.dispositions)
        
        if not disposition_names:
            logger.warning("No disposition names extracted from source profile")
            return True
        
        # Create dispositionCount objects for target profile
        disp_counts = []
        for disp_count in source_dispositions:
            new_disp_count = admin_factory.dispositionCount(
                count=disp_count.count,
                dispositions=disp_count.dispositions
            )
            disp_counts.append(new_disp_count)
        
        # Add dispositions to target profile using modifyCampaignProfileDispositions
        admin_client.service.modifyCampaignProfileDispositions(
            profileName=target_profile,
            addDispositionCounts=disp_counts,
            removeDispositionCounts=[]
        )
        
        logger.info(f"Successfully copied {len(disposition_names)} disposition(s) to profile '{target_profile}'")
        return True
        
    except Fault as e:
        if "already" in e.message.lower():
            logger.info(f"Dispositions already assigned to profile '{target_profile}'")
            return True
        else:
            logger.error(f"Failed to copy dispositions: {e.message}")
            return False
    except Exception as e:
        logger.error(f"Error copying dispositions: {e}")
        traceback.print_exc()
        return False

def add_dispositions_to_campaign(admin_client, campaign_name: str, disposition_names: List[str]) -> bool:
    """Add dispositions to a campaign using addDispositionsToCampaign method."""
    if not disposition_names:
        return True
    
    try:
        admin_client.service.addDispositionsToCampaign(
            campaignName=campaign_name,
            dispositions=disposition_names,
            isSkipPreviewDisposition=False
        )
        logger.info(f"Added {len(disposition_names)} disposition(s) to campaign '{campaign_name}'")
        return True
    except Fault as e:
        if "already" in e.message.lower():
            logger.info(f"Dispositions already assigned to campaign '{campaign_name}'")
            return True
        else:
            logger.error(f"Failed to add dispositions to campaign: {e.message}")
            return False
    except Exception as e:
        logger.error(f"Error adding dispositions to campaign: {e}")
        return False

# ==============================================================
# 🧠 MAIN ENDPOINT
# ==============================================================

@app.post("/api/configure")
async def create_configuration(payload: ConfigPayload):
    logger.info(f"Received request for new location: '{payload.location}' ({payload.timezone})")
    sanitized_location_name = payload.location.replace(' ', '_')
    logger.info(f"Sanitized location name to: '{sanitized_location_name}'")

    try:
        # 1️⃣ Determine template
        default_location = DEFAULT_LOCATION_MAP.get(payload.timezone)
        if not default_location:
            raise HTTPException(status_code=400, detail=f"Invalid timezone: '{payload.timezone}'.")

        search_pattern = f".*{default_location}.*"
        logger.info(f"Using '{search_pattern}' as template search pattern")

        # 2️⃣ Create SOAP clients
        config_client, config_factory, admin_client, admin_factory = create_soap_clients(
            payload.username, 
            payload.password
        )

        # ==============================================================
        # 🔍 CLONING LOGIC
        # ==============================================================

        # --- Skills ---
        logger.info(f"Step 2: Searching for Skills containing '{default_location}'...")
        skills_response = config_client.service.getSkillsInfo(skillNamePattern=search_pattern)
        skills_to_clone = skills_response if skills_response else []
        
        for skill_info in skills_to_clone:
            try:
                original_skill_name = skill_info.skill.name
                new_skill_name = original_skill_name.replace(default_location, sanitized_location_name)
                logger.info(f"Cloning skill: '{original_skill_name}' to '{new_skill_name}'")
                
                original_skill = config_client.service.getSkill(original_skill_name)
                new_skill_obj = config_factory.skill(
                    name=new_skill_name, 
                    description=original_skill.description
                )
                new_skill_info_obj = config_factory.skillInfo(skill=new_skill_obj)
                config_client.service.createSkill(skillInfo=new_skill_info_obj)
                logger.info(f"  ✓ Cloned successfully")
            except Fault as e:
                if "already exists" in e.message:
                    logger.info(f"  ⊘ SKIPPED: Skill '{new_skill_name}' already exists")
                else:
                    logger.error(f"  ✗ FAILED: {e.message}")

        # --- User Profiles ---
        logger.info(f"Step 3: Searching for User Profiles containing '{default_location}'...")
        profiles_to_clone = config_client.service.getUserProfiles(
            userProfileNamePatern=search_pattern
        )
        
        if profiles_to_clone:
            for profile in profiles_to_clone:
                try:
                    new_profile_name = profile.name.replace(default_location, sanitized_location_name)
                    logger.info(f"Cloning profile: '{profile.name}' to '{new_profile_name}'")
                    
                    original_profile = admin_client.service.getUserProfile(profile.name)
                    new_profile_obj = admin_factory.userProfile(
                        name=new_profile_name,
                        description=original_profile.description,
                        roles=original_profile.roles
                    )
                    admin_client.service.createUserProfile(userProfile=new_profile_obj)
                    logger.info(f"  ✓ Cloned successfully")
                    
                except Fault as e:
                    if "already exists" in e.message:
                        logger.info(f"  ⊘ SKIPPED: Profile '{new_profile_name}' already exists")
                    else:
                        logger.error(f"  ✗ FAILED: {e.message}")

        # --- Agent Groups ---
        logger.info(f"Step 4: Searching for Agent Groups containing '{default_location}'...")
        groups_to_clone = admin_client.service.getAgentGroups(groupNamePattern=search_pattern)
        
        if groups_to_clone:
            for group in groups_to_clone:
                try:
                    new_group_name = group.name.replace(default_location, sanitized_location_name)
                    logger.info(f"Creating group: '{new_group_name}'")
                    
                    new_agent_group = admin_factory.agentGroup(name=new_group_name)
                    admin_client.service.createAgentGroup(group=new_agent_group)
                    logger.info(f"  ✓ Created successfully")
                except Fault as e:
                    if "already exists" in e.message:
                        logger.info(f"  ⊘ SKIPPED: Group '{new_group_name}' already exists")
                    else:
                        logger.error(f"  ✗ FAILED: {e.message}")

        # --- Lists ---
        logger.info("Step 5: Creating new standard lists...")
        list_names_to_create = [
            f"{sanitized_location_name}_Leads",
            f"{sanitized_location_name}_Manual_Outbound"
        ]
        newly_created_campaign_lists = []
        
        for list_name in list_names_to_create:
            try:
                logger.info(f"Creating list: '{list_name}'")
                # createList takes only listName parameter
                config_client.service.createList(listName=list_name)
                logger.info(f"  ✓ Created successfully")
                newly_created_campaign_lists.append(list_name)
            except Fault as e:
                if "already exists" in e.message:
                    logger.info(f"  ⊘ SKIPPED: List '{list_name}' already exists")
                    newly_created_campaign_lists.append(list_name)
                else:
                    logger.error(f"  ✗ FAILED: {e.message}")

        # --- Campaign Profiles ---
        logger.info(f"Step 6: Searching for Campaign Profiles containing '{default_location}'...")
        campaign_profiles_response = config_client.service.getCampaignProfiles(
            namePattern=search_pattern
        )
        
        if campaign_profiles_response:
            for cp in campaign_profiles_response:
                try:
                    new_cp_name = cp.name.replace(default_location, sanitized_location_name)
                    logger.info(f"Creating campaign profile: '{cp.name}' -> '{new_cp_name}'")
                    
                    new_cp_obj = config_factory.campaignProfileInfo(
                        name=new_cp_name, 
                        description=cp.description
                    )
                    config_client.service.createCampaignProfile(campaignProfile=new_cp_obj)
                    logger.info(f"  ✓ Created successfully")
                    
                    # Copy filters
                    try:
                        logger.info(f"  → Copying campaign profile filters...")
                        original_filter = config_client.service.getCampaignProfileFilter(cp.name)
                        
                        if original_filter and hasattr(original_filter, 'criteria'):
                            config_client.service.modifyCampaignProfileCrmCriteria(
                                campaignProfileName=new_cp_name,
                                crmCriteria=original_filter.criteria
                            )
                            logger.info(f"  ✓ Filters copied successfully")
                        else:
                            logger.info(f"  ℹ No filters found on source profile")
                    except Exception as filter_error:
                        logger.warning(f"  ⚠ Could not copy filters: {filter_error}")
                    
                    # Copy dispositions to the new profile
                    copy_dispositions_to_profile(admin_client, admin_factory, cp.name, new_cp_name)
                        
                except Fault as e:
                    if "already exists" in e.message:
                        logger.info(f"  ⊘ SKIPPED: Profile '{new_cp_name}' already exists")
                    else:
                        logger.error(f"  ✗ FAILED: {e.message}")

        # --- Campaigns ---
        logger.info(f"Step 7: Searching for Campaigns containing '{default_location}'...")
        campaigns_to_clone = config_client.service.getCampaigns(
            campaignNamePattern=search_pattern
        )
        
        if campaigns_to_clone:
            for camp in campaigns_to_clone:
                try:
                    new_camp_name = camp.name.replace(default_location, sanitized_location_name)
                    logger.info(f"Cloning campaign: '{camp.name}' -> '{new_camp_name}'")
                    
                    if camp.type == 'INBOUND':
                        original_campaign = admin_client.service.getInboundCampaign(camp.name)
                        original_campaign.name = new_camp_name
                        admin_client.service.createInboundCampaign(campaign=original_campaign)
                        
                    elif camp.type == 'OUTBOUND':
                        original_campaign = admin_client.service.getOutboundCampaign(camp.name)
                        original_campaign.name = new_camp_name
                        admin_client.service.createOutboundCampaign(campaign=original_campaign)
                        
                    elif camp.type == 'AUTODIAL':
                        original_campaign = admin_client.service.getAutodialCampaign(camp.name)
                        original_campaign.name = new_camp_name
                        admin_client.service.createAutodialCampaign(campaign=original_campaign)
                        
                    logger.info(f"  ✓ Cloned successfully")
                    
                    # Get dispositions from the campaign profile and add to campaign
                    if hasattr(camp, 'profileName') and camp.profileName:
                        source_profile_name = camp.profileName
                        new_profile_name = source_profile_name.replace(default_location, sanitized_location_name)
                        
                        try:
                            # Get disposition names from profile
                            profile_disps = admin_client.service.getCampaignProfileDispositions(
                                profileName=new_profile_name
                            )
                            
                            if profile_disps:
                                disposition_names = []
                                for disp_count in profile_disps:
                                    if hasattr(disp_count, 'dispositions'):
                                        disposition_names.extend(disp_count.dispositions)
                                
                                if disposition_names:
                                    add_dispositions_to_campaign(
                                        admin_client, 
                                        new_camp_name, 
                                        disposition_names
                                    )
                        except Exception as disp_err:
                            logger.warning(f"  ⚠ Could not add dispositions to campaign: {disp_err}")
                    
                except Fault as e:
                    if "already exists" in e.message:
                        logger.info(f"  ⊘ SKIPPED: Campaign '{new_camp_name}' already exists")
                    else:
                        logger.error(f"  ✗ FAILED: {e.message}")

        # --- CSV Lead Insert ---
        manual_outbound_list_name = f"{sanitized_location_name}_Manual_Outbound"
        logger.info(f"Step 8: Inserting lead from 'DNC Manual.csv' into '{manual_outbound_list_name}'...")
        
        try:
            csv_path = os.path.join(os.path.dirname(__file__), "DNC Manual.csv")
            
            if not os.path.exists(csv_path):
                logger.warning("  ⚠ 'DNC Manual.csv' not found. Skipping.")
            else:
                with open(csv_path, mode="r", encoding="utf-8") as csvfile:
                    reader = csv.DictReader(csvfile)
                    first_record = next(reader, None)
                    
                    if first_record and "number1" in first_record:
                        # Use recordData type (not record) with fields parameter
                        record_to_add = config_factory.recordData(fields=[first_record["number1"]])
                        
                        # Use addRecordToList method with proper parameters
                        list_update_settings = config_factory.listUpdateSettings(
                            fieldsMapping=[
                                config_factory.fieldEntry(
                                    columnNumber=1,
                                    fieldName='number1',
                                    key=True
                                )
                            ],
                            separator=',',
                            skipHeaderLine=False,
                            cleanListBeforeUpdate=False,
                            crmAddMode='ADD_NEW',
                            crmUpdateMode='UPDATE_FIRST',
                            listAddMode='ADD_FIRST',
                            callNowMode='NONE'
                        )
                        
                        # Use addRecordToList (not addRecordsToList)
                        result = config_client.service.addRecordToList(
                            listName=manual_outbound_list_name,
                            listUpdateSettings=list_update_settings,
                            record=record_to_add
                        )
                        logger.info(f"  ✓ Inserted record: {first_record['number1']}")
                    else:
                        logger.warning("  ⚠ No 'number1' column found in CSV")
                        
        except Exception as e:
            logger.error(f"  ✗ FAILED to insert lead from CSV: {e}")
            traceback.print_exc()

        # --- Re-link Campaigns ---
        logger.info("Step 9: Re-linking campaigns to new profiles, skills, and lists...")
        blended_skill_name = f"{sanitized_location_name}_Blended_Inbound_Outbound"
        
        if campaigns_to_clone:
            for camp in campaigns_to_clone:
                try:
                    new_camp_name = camp.name.replace(default_location, sanitized_location_name)
                    logger.info(f"Modifying campaign '{new_camp_name}'")
                    
                    new_profile = camp.profileName.replace(default_location, sanitized_location_name) if hasattr(camp, 'profileName') and camp.profileName else ""
                    new_skill = camp.skillName.replace(default_location, sanitized_location_name) if hasattr(camp, 'skillName') and camp.skillName else ""

                    if camp.type == 'INBOUND':
                        campaign_to_modify = admin_client.service.getInboundCampaign(new_camp_name)
                        if new_profile:
                            campaign_to_modify.profileName = new_profile
                        admin_client.service.modifyInboundCampaign(campaign=campaign_to_modify)
                        logger.info(f"  ✓ Set Profile to '{new_profile}'")

                    elif camp.type in ['OUTBOUND', 'AUTODIAL']:
                        if camp.type == 'OUTBOUND':
                            campaign_to_modify = admin_client.service.getOutboundCampaign(new_camp_name)
                        else:
                            campaign_to_modify = admin_client.service.getAutodialCampaign(new_camp_name)
                        
                        if new_profile:
                            campaign_to_modify.profileName = new_profile
                        
                        if camp.type == 'OUTBOUND':
                            admin_client.service.modifyOutboundCampaign(campaign=campaign_to_modify)
                        else:
                            admin_client.service.modifyAutodialCampaign(campaign=campaign_to_modify)
                        
                        logger.info(f"  ✓ Set Profile to '{new_profile}'")

                        # Add skill to campaign
                        if new_skill:
                            try:
                                admin_client.service.addSkillsToCampaign(
                                    campaignName=new_camp_name, 
                                    skills=[new_skill]
                                )
                                logger.info(f"  ✓ Linked Skill: '{new_skill}'")
                            except Fault as skill_e:
                                if "already" in skill_e.message.lower():
                                    logger.info(f"  ℹ Skill already linked")
                                else:
                                    logger.warning(f"  ⚠ Could not link skill: {skill_e.message}")
                        
                        # Add lists to campaign
                        if newly_created_campaign_lists:
                            try:
                                list_states = []
                                for list_name in newly_created_campaign_lists:
                                    list_state = admin_factory.listState(listName=list_name)
                                    list_states.append(list_state)
                                
                                admin_client.service.addListsToCampaign(
                                    campaignName=new_camp_name, 
                                    lists=list_states
                                )
                                logger.info(f"  ✓ Added {len(list_states)} list(s)")
                            except Fault as list_e:
                                if "already" in list_e.message.lower():
                                    logger.info(f"  ℹ Lists already added")
                                else:
                                    logger.warning(f"  ⚠ Could not add lists: {list_e.message}")
                    
                    # Assign Blended_Inbound_Outbound skill to ALL campaigns
                    try:
                        admin_client.service.addSkillsToCampaign(
                            campaignName=new_camp_name, 
                            skills=[blended_skill_name]
                        )
                        logger.info(f"  ✓ Assigned '{blended_skill_name}' skill")
                    except Fault as skill_fault:
                        if "already" in skill_fault.message.lower():
                            logger.info(f"  ℹ '{blended_skill_name}' already assigned")
                        else:
                            logger.warning(f"  ⚠ Could not assign blended skill: {skill_fault.message}")
                            
                except Fault as e:
                    logger.error(f"  ✗ FAILED to re-link campaign '{new_camp_name}': {e.message}")
                except Exception as e:
                    logger.error(f"  ✗ Unexpected error: {e}")
                    traceback.print_exc()

        # --- Assign Blended skill to User Profile ---
        logger.info(f"Step 10: Assigning '{blended_skill_name}' to User Profile...")
        new_user_profile_name = f"{sanitized_location_name}_ISRs"
        
        try:
            admin_client.service.modifyUserProfileSkills(
                userProfileName=new_user_profile_name, 
                addSkills=[blended_skill_name],
                removeSkills=[]
            )
            logger.info(f"  ✓ Successfully assigned '{blended_skill_name}' to profile '{new_user_profile_name}'")
        except Fault as e:
            if "already" in e.message.lower():
                logger.info(f"  ℹ Skill '{blended_skill_name}' already assigned to profile")
            else:
                logger.warning(f"  ⚠ Could not assign skill to profile: {e.message}")

        logger.info("=" * 60)
        logger.info(f"✓ Successfully completed configuration for {payload.location}")
        logger.info("=" * 60)

        return {
            "message": f"Successfully completed configuration for {payload.location}.",
            "manual_steps_required": [
                "User Profile: Configure field restrictions (view/edit only fields) manually in Five9 UI",
                "User Profile: Configure lookup criteria filter (ghlLocationId condition) manually in Five9 UI"
            ]
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error("FATAL BACKEND ERROR:")
        logger.error(str(e))
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"An unexpected server error occurred: {e}")

# ==============================================================
# ✅ HEALTH CHECK
# ==============================================================

@app.get("/")
def health_check():
    return {"status": "ok", "message": "Five9 Config Backend is running (v7.0.0)"}