import os
import csv
import traceback
import requests
from requests.auth import HTTPBasicAuth
from zeep import Client, Settings, Transport
from zeep.exceptions import Fault
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# ==============================================================
# 🔧 CONFIGURATION
# ==============================================================

DEFAULT_LOCATION_MAP = {
    "CST": "Brookfield",
    "EST": "Miami",
    "MST": "Phoenix",
    "PST": "Fullerton"
}

# ⚠️ Adjust to match your Five9 region (e.g., api.us2.five9.com)
ADMIN_WSDL = "https://api.five9.com/wsadmin/v12/AdminWebService?wsdl"
CONFIG_WSDL = "https://api.five9.com/wsadmin/v12/ConfigurationWebService?wsdl"

# ==============================================================
# 🚀 FASTAPI SETUP
# ==============================================================

app = FastAPI(title="Five9 Config Backend", version="6.0.0") # Definitive Type Factory Fix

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

# ==============================================================
# 🧠 MAIN ENDPOINT
# ==============================================================

@app.post("/api/configure")
async def create_configuration(payload: ConfigPayload):
    print(f"--- Received request for new location: '{payload.location}' ({payload.timezone}) ---")
    sanitized_location_name = payload.location.replace(' ', '_')
    print(f"--- Sanitized location name to: '{sanitized_location_name}' ---")

    try:
        # 1️⃣ Determine template and create regex search pattern
        default_location = DEFAULT_LOCATION_MAP.get(payload.timezone)
        if not default_location:
            raise HTTPException(status_code=400, detail=f"Invalid timezone: '{payload.timezone}'.")

        search_pattern = f".*{default_location}.*"
        print(f"-> Using '{search_pattern}' as template search pattern.")

        # 2️⃣ SOAP client setup with complete isolation
        settings = Settings(strict=False, xml_huge_tree=True)
        try:
            config_session = requests.Session()
            config_session.auth = HTTPBasicAuth(payload.username, payload.password)
            config_transport = Transport(session=config_session, timeout=60)
            config_client = Client(wsdl=CONFIG_WSDL, settings=settings, transport=config_transport)

            admin_session = requests.Session()
            admin_session.auth = HTTPBasicAuth(payload.username, payload.password)
            admin_transport = Transport(session=admin_session, timeout=60)
            admin_client = Client(wsdl=ADMIN_WSDL, settings=settings, transport=admin_transport)

            # DEFINITIVE FIX: Create explicit type factories to prevent namespace conflicts
            config_factory = config_client.type_factory('ns0')
            admin_factory = admin_client.type_factory('ns0')

        except Exception as e:
            traceback.print_exc()
            raise HTTPException(status_code=401, detail=f"Failed to authenticate with Five9 API: {e}")

        # ==============================================================
        # 🔍 CLONING LOGIC
        # ==============================================================

        # --- Skills (uses CONFIG client) ---
        print(f"Step 2: Searching for Skills containing '{default_location}'...")
        skills_response = config_client.service.getSkillsInfo(skillNamePattern=search_pattern)
        skills_to_clone = skills_response if skills_response else []
        for skill_info in skills_to_clone:
            new_skill_name = ""
            try:
                original_skill_name = skill_info.skill.name
                new_skill_name = original_skill_name.replace(default_location, sanitized_location_name)
                print(f"  - Cloning skill: '{original_skill_name}' to '{new_skill_name}'")
                original_skill = config_client.service.getSkill(original_skill_name)
                new_skill_obj = config_factory.skill(name=new_skill_name, description=original_skill.description)
                new_skill_info_obj = config_factory.skillInfo(skill=new_skill_obj)
                config_client.service.createSkill(skillInfo=new_skill_info_obj)
                print(f"    -> Cloned successfully.")
            except Fault as e:
                if "already exists" in e.message:
                    print(f"    -> SKIPPED: Skill '{new_skill_name}' already exists.")
                else:
                    print(f"    -> FAILED to clone skill '{original_skill_name}': {e.message}")

        # --- User Profiles (uses ADMIN client) ---
        print(f"Step 3: Searching for User Profiles containing '{default_location}'...")
        profiles_to_clone = config_client.service.getUserProfiles(userProfileNamePatern=search_pattern)
        if profiles_to_clone:
            for profile in profiles_to_clone:
                new_profile_name = ""
                try:
                    new_profile_name = profile.name.replace(default_location, sanitized_location_name)
                    print(f"  - Cloning profile: '{profile.name}' to '{new_profile_name}'")
                    original_profile = admin_client.service.getUserProfile(profile.name)
                    new_profile_obj = admin_factory.userProfile(
                        name=new_profile_name,
                        description=original_profile.description,
                        roles=original_profile.roles
                    )
                    admin_client.service.createUserProfile(userProfile=new_profile_obj)
                    print(f"    -> Cloned successfully.")
                except Fault as e:
                    if "already exists" in e.message:
                        print(f"    -> SKIPPED: Profile '{new_profile_name}' already exists.")
                    else:
                        print(f"    -> FAILED to clone profile '{profile.name}': {e.message}")

        # --- Agent Groups (uses ADMIN client) ---
        print(f"Step 4: Searching for Agent Groups containing '{default_location}'...")
        groups_to_clone = admin_client.service.getAgentGroups(groupNamePattern=search_pattern)
        if groups_to_clone:
            for group in groups_to_clone:
                new_group_name = ""
                try:
                    new_group_name = group.name.replace(default_location, sanitized_location_name)
                    print(f"  - Creating group: '{new_group_name}'")
                    new_agent_group = admin_factory.agentGroup(name=new_group_name)
                    admin_client.service.createAgentGroup(group=new_agent_group)
                    print(f"    -> Created successfully.")
                except Fault as e:
                    if "already exists" in e.message:
                        print(f"    -> SKIPPED: Group '{new_group_name}' already exists.")
                    else:
                        print(f"    -> FAILED to create group: {e.message}")

        # --- Lists (uses CONFIG client) ---
        print("Step 5: Creating new standard lists...")
        list_names_to_create = [
            f"{sanitized_location_name}_Leads",
            f"{sanitized_location_name}_Manual_Outbound"
        ]
        newly_created_campaign_lists = []
        for list_name in list_names_to_create:
            try:
                print(f"  - Creating list: '{list_name}'")
                # 🔧 FIX: Use listInfo instead of list
                new_list_info_obj = config_factory.listInfo(name=list_name, description=f"List for {payload.location}.")
                config_client.service.createList(listInfo=new_list_info_obj)
                print(f"    -> Created successfully.")
            except Fault as e:
                if "already exists" in e.message:
                    print(f"    -> SKIPPED: List '{list_name}' already exists.")
                else:
                    print(f"    -> FAILED to create list '{list_name}': {e.message}")
        newly_created_campaign_lists.append(f"{sanitized_location_name}_Leads")

        # --- Campaign Profiles (uses CONFIG client) ---
        print(f"Step 6: Searching for Campaign Profiles containing '{default_location}'...")
        campaign_profiles_response = config_client.service.getCampaignProfiles(namePattern=search_pattern)
        if campaign_profiles_response:
            for cp in campaign_profiles_response:
                new_cp_name = ""
                try:
                    new_cp_name = cp.name.replace(default_location, sanitized_location_name)
                    print(f"  - Creating campaign profile: '{cp.name}' to '{new_cp_name}'")
                    new_cp_obj = config_factory.campaignProfile(name=new_cp_name, description=cp.description)
                    config_client.service.createCampaignProfile(campaignProfile=new_cp_obj)
                    print(f"    -> Created successfully.")
                except Fault as e:
                    if "already exists" in e.message:
                        print(f"    -> SKIPPED: Profile '{new_cp_name}' already exists.")
                    else:
                        print(f"    -> FAILED to create profile '{new_cp_name}': {e.message}")

        # --- Campaigns (uses ADMIN client for creation) ---
        print(f"Step 7: Searching for Campaigns containing '{default_location}'...")
        campaigns_to_clone = config_client.service.getCampaigns(campaignNamePattern=search_pattern)
        if campaigns_to_clone:
            for camp in campaigns_to_clone:
                new_camp_name = ""
                try:
                    new_camp_name = camp.name.replace(default_location, sanitized_location_name)
                    print(f"  - Cloning campaign: '{camp.name}' to '{new_camp_name}'")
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
                    print(f"    -> Cloned successfully.")
                except Fault as e:
                    if "already exists" in e.message:
                        print(f"    -> SKIPPED: Campaign '{new_camp_name}' already exists.")
                    else:
                        print(f"    -> FAILED to clone campaign '{camp.name}': {e.message}")

        # --- CSV Lead Insert (uses CONFIG client for types AND action) ---
        manual_outbound_list_name = f"{sanitized_location_name}_Manual_Outbound"
        print(f"Step 8: Inserting lead from 'DNC Manual.csv' into '{manual_outbound_list_name}'...")
        try:
            csv_path = os.path.join(os.path.dirname(__file__), "DNC Manual.csv")
            with open(csv_path, mode="r", encoding="utf-8") as csvfile:
                first_record = next(csv.DictReader(csvfile), None)
                if first_record and "number" in first_record:
                    record_to_add = config_factory.record(fields=[first_record["number"]])
                    list_add_obj = config_factory.listAddRecords(fields=['number1'], records=[record_to_add])
                    config_client.service.addRecordsToList(listName=manual_outbound_list_name, listAddRecords=list_add_obj)
                    print(f"    -> Inserted record: {first_record['number']}")
        except FileNotFoundError:
            print("    -> WARNING: 'DNC Manual.csv' not found. Skipping.")
        except Exception as e:
            print(f"    -> FAILED to insert lead from CSV: {e}")

        # --- Re-link Campaigns (uses ADMIN for modify, CONFIG for list attach) ---
        print("Step 9: Re-linking campaigns to new profiles, skills, and lists...")
        if campaigns_to_clone:
            for camp in campaigns_to_clone:
                try:
                    new_camp_name = camp.name.replace(default_location, sanitized_location_name)
                    print(f"  - Modifying campaign '{new_camp_name}'")
                    
                    new_profile = camp.profileName.replace(default_location, sanitized_location_name) if hasattr(camp, 'profileName') and camp.profileName else ""
                    new_skill = camp.skillName.replace(default_location, sanitized_location_name) if hasattr(camp, 'skillName') and camp.skillName else ""

                    if camp.type == 'INBOUND':
                        campaign_to_modify = admin_client.service.getInboundCampaign(new_camp_name)
                        if new_profile: campaign_to_modify.profileName = new_profile
                        admin_client.service.modifyInboundCampaign(campaign=campaign_to_modify)
                        print(f"    -> Set Profile to '{new_profile}'.")

                    elif camp.type in ['OUTBOUND', 'AUTODIAL']:
                        campaign_to_modify = admin_client.service.getOutboundCampaign(new_camp_name) if camp.type == 'OUTBOUND' else admin_client.service.getAutodialCampaign(new_camp_name)
                        if new_profile: campaign_to_modify.profileName = new_profile
                        
                        if camp.type == 'OUTBOUND':
                            admin_client.service.modifyOutboundCampaign(campaign=campaign_to_modify)
                        else:
                            admin_client.service.modifyAutodialCampaign(campaign=campaign_to_modify)
                        print(f"    -> Set Profile to '{new_profile}'.")

                        if new_skill:
                            admin_client.service.addSkillsToCampaign(campaignName=new_camp_name, skills=[new_skill])
                            print(f"    -> Linked Skill: '{new_skill}'")
                        
                        if newly_created_campaign_lists:
                            config_client.service.addListsToCampaign(campaignName=new_camp_name, lists=newly_created_campaign_lists)
                            print(f"    -> Added {len(newly_created_campaign_lists)} lists.")
                            
                except Fault as e:
                    print(f"    -> FAILED to re-link campaign '{new_camp_name}': {e.message}")

        return {"message": f"Successfully completed configuration for {payload.location}."}

    except Exception as e:
        print("FATAL BACKEND ERROR:")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"An unexpected server error occurred: {e}")

# ==============================================================
# ✅ HEALTH CHECK
# ==============================================================
@app.get("/")
def health_check():
    return {"status": "ok", "message": "Five9 Config Backend is running."}import os
import csv
import traceback
import requests
from requests.auth import HTTPBasicAuth
from zeep import Client, Settings, Transport
from zeep.exceptions import Fault
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

# ==============================================================
# 🔧 CONFIGURATION
# ==============================================================

DEFAULT_LOCATION_MAP = {
    "CST": "Brookfield",
    "EST": "Miami",
    "MST": "Phoenix",
    "PST": "Fullerton"
}

# ⚠️ Adjust to match your Five9 region (e.g., api.us2.five9.com)
ADMIN_WSDL = "https://api.five9.com/wsadmin/v12/AdminWebService?wsdl"
CONFIG_WSDL = "https://api.five9.com/wsadmin/v12/ConfigurationWebService?wsdl"

# ==============================================================
# 🚀 FASTAPI SETUP
# ==============================================================

app = FastAPI(title="Five9 Config Backend", version="6.0.0") # Definitive Type Factory Fix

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

# ==============================================================
# 🧠 MAIN ENDPOINT
# ==============================================================

@app.post("/api/configure")
async def create_configuration(payload: ConfigPayload):
    print(f"--- Received request for new location: '{payload.location}' ({payload.timezone}) ---")
    sanitized_location_name = payload.location.replace(' ', '_')
    print(f"--- Sanitized location name to: '{sanitized_location_name}' ---")

    try:
        # 1️⃣ Determine template and create regex search pattern
        default_location = DEFAULT_LOCATION_MAP.get(payload.timezone)
        if not default_location:
            raise HTTPException(status_code=400, detail=f"Invalid timezone: '{payload.timezone}'.")

        search_pattern = f".*{default_location}.*"
        print(f"-> Using '{search_pattern}' as template search pattern.")

        # 2️⃣ SOAP client setup with complete isolation
        settings = Settings(strict=False, xml_huge_tree=True)
        try:
            config_session = requests.Session()
            config_session.auth = HTTPBasicAuth(payload.username, payload.password)
            config_transport = Transport(session=config_session, timeout=60)
            config_client = Client(wsdl=CONFIG_WSDL, settings=settings, transport=config_transport)

            admin_session = requests.Session()
            admin_session.auth = HTTPBasicAuth(payload.username, payload.password)
            admin_transport = Transport(session=admin_session, timeout=60)
            admin_client = Client(wsdl=ADMIN_WSDL, settings=settings, transport=admin_transport)

            # DEFINITIVE FIX: Create explicit type factories to prevent namespace conflicts
            config_factory = config_client.type_factory('ns0')
            admin_factory = admin_client.type_factory('ns0')

        except Exception as e:
            traceback.print_exc()
            raise HTTPException(status_code=401, detail=f"Failed to authenticate with Five9 API: {e}")

        # ==============================================================
        # 🔍 CLONING LOGIC
        # ==============================================================

        # --- Skills (uses CONFIG client) ---
        print(f"Step 2: Searching for Skills containing '{default_location}'...")
        skills_response = config_client.service.getSkillsInfo(skillNamePattern=search_pattern)
        skills_to_clone = skills_response if skills_response else []
        for skill_info in skills_to_clone:
            new_skill_name = ""
            try:
                original_skill_name = skill_info.skill.name
                new_skill_name = original_skill_name.replace(default_location, sanitized_location_name)
                print(f"  - Cloning skill: '{original_skill_name}' to '{new_skill_name}'")
                original_skill = config_client.service.getSkill(original_skill_name)
                new_skill_obj = config_factory.skill(name=new_skill_name, description=original_skill.description)
                new_skill_info_obj = config_factory.skillInfo(skill=new_skill_obj)
                config_client.service.createSkill(skillInfo=new_skill_info_obj)
                print(f"    -> Cloned successfully.")
            except Fault as e:
                if "already exists" in e.message:
                    print(f"    -> SKIPPED: Skill '{new_skill_name}' already exists.")
                else:
                    print(f"    -> FAILED to clone skill '{original_skill_name}': {e.message}")

        # --- User Profiles (uses ADMIN client) ---
        print(f"Step 3: Searching for User Profiles containing '{default_location}'...")
        profiles_to_clone = config_client.service.getUserProfiles(userProfileNamePatern=search_pattern)
        if profiles_to_clone:
            for profile in profiles_to_clone:
                new_profile_name = ""
                try:
                    new_profile_name = profile.name.replace(default_location, sanitized_location_name)
                    print(f"  - Cloning profile: '{profile.name}' to '{new_profile_name}'")
                    original_profile = admin_client.service.getUserProfile(profile.name)
                    new_profile_obj = admin_factory.userProfile(
                        name=new_profile_name,
                        description=original_profile.description,
                        roles=original_profile.roles
                    )
                    admin_client.service.createUserProfile(userProfile=new_profile_obj)
                    print(f"    -> Cloned successfully.")
                except Fault as e:
                    if "already exists" in e.message:
                        print(f"    -> SKIPPED: Profile '{new_profile_name}' already exists.")
                    else:
                        print(f"    -> FAILED to clone profile '{profile.name}': {e.message}")

        # --- Agent Groups (uses ADMIN client) ---
        print(f"Step 4: Searching for Agent Groups containing '{default_location}'...")
        groups_to_clone = admin_client.service.getAgentGroups(groupNamePattern=search_pattern)
        if groups_to_clone:
            for group in groups_to_clone:
                new_group_name = ""
                try:
                    new_group_name = group.name.replace(default_location, sanitized_location_name)
                    print(f"  - Creating group: '{new_group_name}'")
                    new_agent_group = admin_factory.agentGroup(name=new_group_name)
                    admin_client.service.createAgentGroup(group=new_agent_group)
                    print(f"    -> Created successfully.")
                except Fault as e:
                    if "already exists" in e.message:
                        print(f"    -> SKIPPED: Group '{new_group_name}' already exists.")
                    else:
                        print(f"    -> FAILED to create group: {e.message}")

        # --- Lists (uses CONFIG client) ---
        print("Step 5: Creating new standard lists...")
        list_names_to_create = [
            f"{sanitized_location_name}_Leads",
            f"{sanitized_location_name}_Manual_Outbound"
        ]
        newly_created_campaign_lists = []
        for list_name in list_names_to_create:
            try:
                print(f"  - Creating list: '{list_name}'")
                # 🔧 FIX: Use listInfo instead of list
                new_list_info_obj = config_factory.listInfo(name=list_name, description=f"List for {payload.location}.")
                config_client.service.createList(listInfo=new_list_info_obj)
                print(f"    -> Created successfully.")
            except Fault as e:
                if "already exists" in e.message:
                    print(f"    -> SKIPPED: List '{list_name}' already exists.")
                else:
                    print(f"    -> FAILED to create list '{list_name}': {e.message}")
        newly_created_campaign_lists.append(f"{sanitized_location_name}_Leads")

        # --- Campaign Profiles (uses CONFIG client) ---
        print(f"Step 6: Searching for Campaign Profiles containing '{default_location}'...")
        campaign_profiles_response = config_client.service.getCampaignProfiles(namePattern=search_pattern)
        if campaign_profiles_response:
            for cp in campaign_profiles_response:
                new_cp_name = ""
                try:
                    new_cp_name = cp.name.replace(default_location, sanitized_location_name)
                    print(f"  - Creating campaign profile: '{cp.name}' to '{new_cp_name}'")
                    new_cp_obj = config_factory.campaignProfile(name=new_cp_name, description=cp.description)
                    config_client.service.createCampaignProfile(campaignProfile=new_cp_obj)
                    print(f"    -> Created successfully.")
                except Fault as e:
                    if "already exists" in e.message:
                        print(f"    -> SKIPPED: Profile '{new_cp_name}' already exists.")
                    else:
                        print(f"    -> FAILED to create profile '{new_cp_name}': {e.message}")

        # --- Campaigns (uses ADMIN client for creation) ---
        print(f"Step 7: Searching for Campaigns containing '{default_location}'...")
        campaigns_to_clone = config_client.service.getCampaigns(campaignNamePattern=search_pattern)
        if campaigns_to_clone:
            for camp in campaigns_to_clone:
                new_camp_name = ""
                try:
                    new_camp_name = camp.name.replace(default_location, sanitized_location_name)
                    print(f"  - Cloning campaign: '{camp.name}' to '{new_camp_name}'")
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
                    print(f"    -> Cloned successfully.")
                except Fault as e:
                    if "already exists" in e.message:
                        print(f"    -> SKIPPED: Campaign '{new_camp_name}' already exists.")
                    else:
                        print(f"    -> FAILED to clone campaign '{camp.name}': {e.message}")

        # --- CSV Lead Insert (uses CONFIG client for types AND action) ---
        manual_outbound_list_name = f"{sanitized_location_name}_Manual_Outbound"
        print(f"Step 8: Inserting lead from 'DNC Manual.csv' into '{manual_outbound_list_name}'...")
        try:
            csv_path = os.path.join(os.path.dirname(__file__), "DNC Manual.csv")
            with open(csv_path, mode="r", encoding="utf-8") as csvfile:
                first_record = next(csv.DictReader(csvfile), None)
                if first_record and "number" in first_record:
                    record_to_add = config_factory.record(fields=[first_record["number"]])
                    list_add_obj = config_factory.listAddRecords(fields=['number1'], records=[record_to_add])
                    config_client.service.addRecordsToList(listName=manual_outbound_list_name, listAddRecords=list_add_obj)
                    print(f"    -> Inserted record: {first_record['number']}")
        except FileNotFoundError:
            print("    -> WARNING: 'DNC Manual.csv' not found. Skipping.")
        except Exception as e:
            print(f"    -> FAILED to insert lead from CSV: {e}")

        # --- Re-link Campaigns (uses ADMIN for modify, CONFIG for list attach) ---
        print("Step 9: Re-linking campaigns to new profiles, skills, and lists...")
        if campaigns_to_clone:
            for camp in campaigns_to_clone:
                try:
                    new_camp_name = camp.name.replace(default_location, sanitized_location_name)
                    print(f"  - Modifying campaign '{new_camp_name}'")
                    
                    new_profile = camp.profileName.replace(default_location, sanitized_location_name) if hasattr(camp, 'profileName') and camp.profileName else ""
                    new_skill = camp.skillName.replace(default_location, sanitized_location_name) if hasattr(camp, 'skillName') and camp.skillName else ""

                    if camp.type == 'INBOUND':
                        campaign_to_modify = admin_client.service.getInboundCampaign(new_camp_name)
                        if new_profile: campaign_to_modify.profileName = new_profile
                        admin_client.service.modifyInboundCampaign(campaign=campaign_to_modify)
                        print(f"    -> Set Profile to '{new_profile}'.")

                    elif camp.type in ['OUTBOUND', 'AUTODIAL']:
                        campaign_to_modify = admin_client.service.getOutboundCampaign(new_camp_name) if camp.type == 'OUTBOUND' else admin_client.service.getAutodialCampaign(new_camp_name)
                        if new_profile: campaign_to_modify.profileName = new_profile
                        
                        if camp.type == 'OUTBOUND':
                            admin_client.service.modifyOutboundCampaign(campaign=campaign_to_modify)
                        else:
                            admin_client.service.modifyAutodialCampaign(campaign=campaign_to_modify)
                        print(f"    -> Set Profile to '{new_profile}'.")

                        if new_skill:
                            admin_client.service.addSkillsToCampaign(campaignName=new_camp_name, skills=[new_skill])
                            print(f"    -> Linked Skill: '{new_skill}'")
                        
                        if newly_created_campaign_lists:
                            config_client.service.addListsToCampaign(campaignName=new_camp_name, lists=newly_created_campaign_lists)
                            print(f"    -> Added {len(newly_created_campaign_lists)} lists.")
                            
                except Fault as e:
                    print(f"    -> FAILED to re-link campaign '{new_camp_name}': {e.message}")

        return {"message": f"Successfully completed configuration for {payload.location}."}

    except Exception as e:
        print("FATAL BACKEND ERROR:")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"An unexpected server error occurred: {e}")

# ==============================================================
# ✅ HEALTH CHECK
# ==============================================================
@app.get("/")
def health_check():
    return {"status": "ok", "message": "Five9 Config Backend is running."}