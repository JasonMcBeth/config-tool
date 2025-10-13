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

app = FastAPI(title="Five9 Config Backend", version="2.4.0") # Final version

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

        # 2️⃣ SOAP client setup
        session = requests.Session()
        session.auth = HTTPBasicAuth(payload.username, payload.password)
        transport = Transport(session=session, timeout=60)
        settings = Settings(strict=False, xml_huge_tree=True)

        try:
            config_client = Client(wsdl=CONFIG_WSDL, settings=settings, transport=transport)
            admin_client = Client(wsdl=ADMIN_WSDL, settings=settings, transport=transport)
        except Exception:
            traceback.print_exc()
            raise HTTPException(status_code=401, detail="Failed to authenticate with Five9 API.")

        # ==============================================================
        # 🔁 CLONING LOGIC
        # ==============================================================

        # --- Skills ---
        print(f"Step 2: Searching for Skills containing '{default_location}'...")
        skills_response = config_client.service.getSkillsInfo(skillNamePattern=search_pattern)
        skills_to_clone = skills_response if skills_response else []
        for skill_info in skills_to_clone:
            try:
                original_skill_name = skill_info.skill.name
                new_skill_name = original_skill_name.replace(default_location, sanitized_location_name)
                print(f"  - Manually cloning skill: '{original_skill_name}' to '{new_skill_name}'")

                original_skill = config_client.service.getSkill(original_skill_name)
                
                skill_type = config_client.get_type('ns0:skill')
                skill_info_type = config_client.get_type('ns0:skillInfo')

                new_skill_obj = skill_type(
                    name=new_skill_name,
                    description=original_skill.description,
                )
                new_skill_info_obj = skill_info_type(skill=new_skill_obj)
                
                config_client.service.createSkill(skillInfo=new_skill_info_obj)
                print(f"    -> Cloned successfully.")
            except Fault as e:
                if "already exists" in e.message:
                    print(f"    -> SKIPPED: Skill '{new_skill_name}' already exists.")
                else:
                    print(f"    -> FAILED to clone skill '{original_skill_name}': {e.message}")
            except Exception as e:
                print(f"    -> FAILED with unexpected error: {e}")

        # --- User Profiles ---
        print(f"Step 3: Searching for User Profiles containing '{default_location}'...")
        profiles_to_clone = config_client.service.getUserProfiles(userProfileNamePatern=search_pattern)
        if profiles_to_clone:
            for profile in profiles_to_clone:
                try:
                    new_profile_name = profile.name.replace(default_location, sanitized_location_name)
                    print(f"  - Manually cloning profile: '{profile.name}' to '{new_profile_name}'")
                    
                    original_profile = admin_client.service.getUserProfile(profile.name)
                    profile_type = admin_client.get_type('ns0:userProfile')
                    new_profile_obj = profile_type(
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
                except Exception as e:
                    print(f"    -> FAILED with unexpected error: {e}")

        # --- Agent Groups ---
        print(f"Step 4: Searching for Agent Groups containing '{default_location}'...")
        groups_to_clone = admin_client.service.getAgentGroups(groupNamePattern=search_pattern)
        if groups_to_clone:
            for group in groups_to_clone:
                new_group_name = group.name.replace(default_location, sanitized_location_name)
                try:
                    print(f"  - Creating group: '{new_group_name}'")
                    agent_group_type = admin_client.get_type('ns0:agentGroup')
                    new_agent_group = agent_group_type(name=new_group_name)
                    admin_client.service.createAgentGroup(group=new_agent_group)
                    print(f"    -> Created successfully.")
                except Fault as e:
                    if "already exists" in e.message:
                        print(f"    -> SKIPPED: Group '{new_group_name}' already exists.")
                    else:
                        print(f"    -> FAILED to create group: {e.message}")

        # --- Lists ---
        print(f"Step 5: Searching for Lists containing '{default_location}'...")
        lists_response = config_client.service.getListsInfo(listNamePattern=search_pattern)
        lists_to_clone = lists_response if lists_response else []
        newly_created_campaign_lists = []
        manual_outbound_list_name = f"{sanitized_location_name}_Manual_Outbound"
        for flist in lists_to_clone:
            try:
                original_list_name = flist.name
                new_list_name = original_list_name.replace(default_location, sanitized_location_name)
                print(f"  - Manually creating list (simple clone): '{original_list_name}' to '{new_list_name}'")

                list_type = config_client.get_type('ns0:list')
                new_list_obj = list_type(
                    name=new_list_name,
                    description=flist.description,
                )
                config_client.service.createList(list=new_list_obj)

                print(f"    -> Created successfully.")
                if "Manual" not in new_list_name:
                    newly_created_campaign_lists.append(new_list_name)
            except Fault as e:
                if "already exists" in e.message:
                    print(f"    -> SKIPPED: List '{new_list_name}' already exists.")
                else:
                    print(f"    -> FAILED to create list '{new_list_name}': {e.message}")
            except Exception as e:
                 print(f"    -> FAILED with unexpected error on list '{original_list_name}': {e}")


        # --- Campaign Profiles ---
        print(f"Step 6: Searching for Campaign Profiles containing '{default_location}'...")
        campaign_profiles_response = config_client.service.getCampaignProfiles(namePattern=search_pattern)
        campaign_profiles_to_clone = campaign_profiles_response if campaign_profiles_response else []
        for cp in campaign_profiles_to_clone:
            try:
                new_cp_name = cp.name.replace(default_location, sanitized_location_name)
                print(f"  - Manually creating campaign profile: '{cp.name}' to '{new_cp_name}'")
                
                cp_type = config_client.get_type('ns0:campaignProfile')
                new_cp_obj = cp_type(
                    name=new_cp_name,
                    description=cp.description
                )
                config_client.service.createCampaignProfile(campaignProfile=new_cp_obj)

                print(f"    -> Created successfully.")
            except Fault as e:
                if "already exists" in e.message:
                    print(f"    -> SKIPPED: Campaign Profile '{new_cp_name}' already exists.")
                else:
                    print(f"    -> FAILED to create campaign profile '{new_cp_name}': {e.message}")
            except Exception as e:
                print(f"    -> FAILED with unexpected error creating campaign profile '{cp.name}': {e}")

        # --- Campaigns ---
        print(f"Step 7: Searching for Campaigns containing '{default_location}'...")
        campaigns_to_clone = config_client.service.getCampaigns(campaignNamePattern=search_pattern)
        if campaigns_to_clone:
            for camp in campaigns_to_clone:
                try:
                    new_camp_name = camp.name.replace(default_location, sanitized_location_name)
                    print(f"  - Manually cloning campaign: '{camp.name}' to '{new_camp_name}' of type '{camp.type}'")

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
                    else:
                        print(f"    -> SKIPPED: Unsupported campaign type '{camp.type}'")
                        continue
                    
                    print(f"    -> Cloned successfully.")
                except Fault as e:
                    if "already exists" in e.message:
                        print(f"    -> SKIPPED: Campaign '{new_camp_name}' already exists.")
                    else:
                        print(f"    -> FAILED to clone campaign '{camp.name}': {e.message}")
                except Exception as e:
                    print(f"    -> FAILED with unexpected error on campaign '{camp.name}': {e}")


        # --- Optional CSV Lead Insert ---
        print(f"Step 8: Inserting lead from 'DNC Manual.csv' into '{manual_outbound_list_name}'...")
        try:
            csv_path = os.path.join(os.path.dirname(__file__), "DNC Manual.csv")
            with open(csv_path, mode="r", encoding="utf-8") as csvfile:
                reader = csv.DictReader(csvfile)
                first_record = next(reader, None)
                if first_record and "number" in first_record:
                    record_to_add = [{"number": first_record["number"]}]
                    fields = ["number"]
                    list_add_records = admin_client.get_type("ns0:listAddRecords")()
                    list_add_records.fields = fields
                    list_add_records.records = record_to_add
                    admin_client.service.addRecordsToList(
                        listName=manual_outbound_list_name,
                        listAddRecords=list_add_records
                    )
                    print(f"-> Inserted record: {record_to_add[0]}")
        except FileNotFoundError:
            print("-> WARNING: 'DNC Manual.csv' not found. Skipping insert.")
        except Exception as e:
            print(f"-> FAILED to insert lead from CSV: {e}")

        # --- Re-link Campaigns ---
        print("Step 9: Re-linking campaigns to new profiles and skills...")
        if campaigns_to_clone:
            for camp in campaigns_to_clone:
                try:
                    new_camp_name = camp.name.replace(default_location, sanitized_location_name)
                    new_profile = ""
                    if hasattr(camp, 'profileName') and camp.profileName:
                        new_profile = camp.profileName.replace(default_location, sanitized_location_name)

                    new_skill = ""
                    if hasattr(camp, 'skillName') and camp.skillName:
                        new_skill = camp.skillName.replace(default_location, sanitized_location_name)

                    print(f"  - Modifying campaign '{new_camp_name}'")
                    
                    # FINAL FIX 2: Correctly construct modify requests
                    if camp.type == 'INBOUND':
                        if new_profile:
                            type_to_modify = admin_client.get_type("ns0:inboundCampaign")
                            fields_to_update = type_to_modify(profileName=new_profile)
                            fields_to_update.name = new_camp_name
                            admin_client.service.modifyInboundCampaign(campaign=fields_to_update)
                            print(f"    -> Set Profile: '{new_profile}'")
                    
                    elif camp.type in ['OUTBOUND', 'AUTODIAL']:
                        if new_profile:
                            if camp.type == 'OUTBOUND':
                                type_to_modify = admin_client.get_type("ns0:outboundCampaign")
                                fields_to_update = type_to_modify(profileName=new_profile)
                                fields_to_update.name = new_camp_name
                                admin_client.service.modifyOutboundCampaign(campaign=fields_to_update)
                            else: # AUTODIAL
                                type_to_modify = admin_client.get_type("ns0:autodialCampaign")
                                fields_to_update = type_to_modify(profileName=new_profile)
                                fields_to_update.name = new_camp_name
                                admin_client.service.modifyAutodialCampaign(campaign=fields_to_update)
                            print(f"    -> Set Profile: '{new_profile}'")

                        if new_skill:
                            admin_client.service.addSkillsToCampaign(campaignName=new_camp_name, skills=[new_skill])
                            print(f"    -> Set Skill: '{new_skill}'")

                    if newly_created_campaign_lists and camp.type != 'INBOUND':
                        config_client.service.addListsToCampaign(
                            campaignName=new_camp_name, lists=newly_created_campaign_lists
                        )
                        print(f"    -> Added {len(newly_created_campaign_lists)} lists to campaign.")
                except Fault as e:
                    print(f"    -> FAILED to re-link campaign for original '{camp.name}': {e.message}")
                except Exception as e:
                    print(f"    -> FAILED with unexpected re-link error: {e}")


        return {"message": f"Successfully completed configuration for {payload.location}."}

    except Fault as e:
        print(f"Five9 SOAP fault: {e.message}")
        traceback.print_exc()
        raise HTTPException(status_code=400, detail=f"Five9 API Error: {e.message}")
    except Exception as e:
        print("Unexpected backend error:")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

# ==============================================================
# ✅ HEALTH CHECK
# ==============================================================

@app.get("/")
def health_check():
    return {"status": "ok", "message": "Five9 Config Backend is running."}

# ==============================================================
# 🧰 DEBUG ROUTE — List available WSDL operations
# ==============================================================

@app.get("/api/wsdl")
def wsdl_debug(show: bool = Query(False, description="Set ?show=true to enable")):
    """Print or return the available SOAP operations for debug purposes."""
    if not show and os.getenv("DEBUG", "false").lower() != "true":
        raise HTTPException(status_code=403, detail="Debug access disabled.")

    try:
        session = requests.Session()
        # You can set test credentials via env vars for this route
        user = os.getenv("FIVE9_USERNAME", "")
        pwd = os.getenv("FIVE9_PASSWORD", "")
        if user and pwd:
            session.auth = HTTPBasicAuth(user, pwd)
        transport = Transport(session=session, timeout=30)
        settings = Settings(strict=False, xml_huge_tree=True)

        admin_client = Client(wsdl=ADMIN_WSDL, settings=settings, transport=transport)
        config_client = Client(wsdl=CONFIG_WSDL, settings=settings, transport=transport)

        admin_ops = sorted(list(admin_client.wsdl.services[0].ports[0].binding._operations.keys()))
        config_ops = sorted(list(config_client.wsdl.services[0].ports[0].binding._operations.keys()))

        print("🧩 AdminWebService Operations:")
        for op in admin_ops:
            print("  -", op)
        print("\n🧩 ConfigurationWebService Operations:")
        for op in config_ops:
            print("  -", op)

        return {
            "admin_operations": admin_ops,
            "config_operations": config_ops,
            "total": len(admin_ops) + len(config_ops)
        }

    except Exception as e:
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"WSDL inspection failed: {e}")

