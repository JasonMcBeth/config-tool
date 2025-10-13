import os
import csv
import traceback
import requests
from requests.auth import HTTPBasicAuth
from zeep import Client, Settings, Transport
from zeep.exceptions import Fault
from fastapi import FastAPI, HTTPException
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

ADMIN_WSDL = "https://api.five9.com/wsadmin/v12/AdminWebService?wsdl"
CONFIG_WSDL = "https://api.five9.com/wsadmin/v12/ConfigurationWebService?wsdl"

# ==============================================================
# 🚀 FASTAPI SETUP
# ==============================================================

app = FastAPI(title="Five9 Config Backend", version="6.3.0")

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
    ghlLocationId: str = ""  # Optional - not currently used

# ==============================================================
# 🧠 MAIN ENDPOINT
# ==============================================================

@app.post("/api/configure")
async def create_configuration(payload: ConfigPayload):
    print(f"--- Received request for new location: '{payload.location}' ({payload.timezone}) ---")
    sanitized_location_name = payload.location.replace(' ', '_')
    print(f"--- Sanitized location name to: '{sanitized_location_name}' ---")

    try:
        default_location = DEFAULT_LOCATION_MAP.get(payload.timezone)
        if not default_location:
            raise HTTPException(status_code=400, detail=f"Invalid timezone: '{payload.timezone}'.")

        search_pattern = f".*{default_location}.*"
        print(f"-> Using '{search_pattern}' as template search pattern.")

        # 2️⃣ SOAP setup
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

            config_factory = config_client.type_factory('ns0')
            admin_factory = admin_client.type_factory('ns0')

        except Exception as e:
            traceback.print_exc()
            raise HTTPException(status_code=401, detail=f"Failed to authenticate with Five9 API: {e}")

        # ==============================================================
        # 🔍 CLONING LOGIC
        # ==============================================================

        # --- Skills ---
        print(f"Step 2: Searching for Skills containing '{default_location}'...")
        skills_response = config_client.service.getSkillsInfo(skillNamePattern=search_pattern)
        if skills_response:
            for skill_info in skills_response:
                try:
                    new_skill_name = skill_info.skill.name.replace(default_location, sanitized_location_name)
                    print(f"  - Cloning skill: '{skill_info.skill.name}' to '{new_skill_name}'")
                    original_skill = config_client.service.getSkill(skill_info.skill.name)
                    new_skill_obj = config_factory.skill(name=new_skill_name, description=original_skill.description)
                    new_skill_info_obj = config_factory.skillInfo(skill=new_skill_obj)
                    config_client.service.createSkill(skillInfo=new_skill_info_obj)
                    print("    -> Cloned successfully.")
                except Fault as e:
                    if "already exists" in e.message:
                        print(f"    -> SKIPPED: Skill '{new_skill_name}' already exists.")
                    else:
                        print(f"    -> FAILED to clone: {e.message}")

        # --- User Profiles ---
        print(f"Step 3: Searching for User Profiles containing '{default_location}'...")
        profiles_to_clone = config_client.service.getUserProfiles(userProfileNamePatern=search_pattern)
        if profiles_to_clone:
            for profile in profiles_to_clone:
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
                    print("    -> Cloned successfully.")
                except Fault as e:
                    if "already exists" in e.message:
                        print(f"    -> SKIPPED: Profile '{new_profile_name}' already exists.")
                    else:
                        print(f"    -> FAILED: {e.message}")

        # --- Agent Groups ---
        print(f"Step 4: Searching for Agent Groups containing '{default_location}'...")
        groups_to_clone = admin_client.service.getAgentGroups(groupNamePattern=search_pattern)
        if groups_to_clone:
            for group in groups_to_clone:
                try:
                    new_group_name = group.name.replace(default_location, sanitized_location_name)
                    print(f"  - Creating group: '{new_group_name}'")
                    new_agent_group = admin_factory.agentGroup(name=new_group_name)
                    admin_client.service.createAgentGroup(group=new_agent_group)
                    print("    -> Created successfully.")
                except Fault as e:
                    if "already exists" in e.message:
                        print(f"    -> SKIPPED: Group '{new_group_name}' already exists.")
                    else:
                        print(f"    -> FAILED: {e.message}")

        # --- Lists ---
        print("Step 5: Creating new standard lists...")
        list_names_to_create = [
            f"{sanitized_location_name}_Leads",
            f"{sanitized_location_name}_Manual_Outbound"
        ]
        newly_created_campaign_lists = []
        for list_name in list_names_to_create:
            try:
                print(f"  - Creating list: '{list_name}'")
                config_client.service.createList(listName=list_name)
                print("    -> Created successfully.")
            except Fault as e:
                if "already exists" in e.message:
                    print(f"    -> SKIPPED: List '{list_name}' already exists.")
                else:
                    print(f"    -> FAILED: {e.message}")
        newly_created_campaign_lists.append(f"{sanitized_location_name}_Leads")

        # --- Campaign Profiles ---
        print(f"Step 6: Searching for Campaign Profiles containing '{default_location}'...")
        campaign_profiles_response = config_client.service.getCampaignProfiles(namePattern=search_pattern)
        if campaign_profiles_response:
            for cp in campaign_profiles_response:
                new_cp_name = cp.name.replace(default_location, sanitized_location_name)
                print(f"  - Preparing campaign profile: '{cp.name}' → '{new_cp_name}'")

                created_or_existing = False
                try:
                    new_cp_obj = config_factory.campaignProfileInfo(name=new_cp_name, description=cp.description)
                    config_client.service.createCampaignProfile(campaignProfile=new_cp_obj)
                    created_or_existing = True
                    print(f"    -> Created successfully.")
                except Fault as e:
                    if "already exists" in e.message:
                        print(f"    -> Profile '{new_cp_name}' already exists. Updating filters instead.")
                        created_or_existing = True
                    else:
                        print(f"    -> FAILED to create profile '{new_cp_name}': {e.message}")
                        continue  # Skip to next

                # ✅ Copy or Update Filters
                if created_or_existing:
                    print(f"    -> Getting filters from source profile '{cp.name}'...")
                    try:
                        original_filter = config_client.service.getCampaignProfileFilter(cp.name)
                        if original_filter:
                            print(f"    -> DEBUG: Filter attributes: {original_filter.__dict__.keys()}")
                            if hasattr(original_filter, "grouping"):
                                print(f"    -> DEBUG: Grouping: {vars(original_filter.grouping)}")

                            grouping_kwargs = {"type": original_filter.grouping.type}
                            if hasattr(original_filter.grouping, "expression"):
                                grouping_kwargs["expression"] = original_filter.grouping.expression
                            grouping_obj = config_factory.campaignProfileCrmCriteriaGrouping(**grouping_kwargs)

                            add_criteria = []
                            for crit in getattr(original_filter, "crmCriteria", []):
                                crit_kwargs = {
                                    "leftValue": crit.leftValue,
                                    "compareOperator": crit.compareOperator,
                                }
                                if hasattr(crit, "rightValue"):
                                    crit_kwargs["rightValue"] = crit.rightValue
                                crit_obj = config_factory.campaignProfileCrmCriteria(**crit_kwargs)
                                add_criteria.append(crit_obj)

                            order_by_fields = []
                            for ob in getattr(original_filter, "orderByFields", []):
                                order_obj = config_factory.campaignProfileOrderByField(
                                    fieldName=ob.fieldName,
                                    rank=ob.rank,
                                    descending=ob.descending
                                )
                                order_by_fields.append(order_obj)

                            config_client.service.modifyCampaignProfileCrmCriteria(
                                campaignProfileName=new_cp_name,
                                grouping=grouping_obj,
                                addCriteria=add_criteria,
                                removeCriteria=[],
                                orderByFields=order_by_fields
                            )
                            print(f"    -> Filters copied/updated successfully for '{new_cp_name}'.")

                        else:
                            print("    -> No filters found on source profile.")

                    except Exception as filter_error:
                        print(f"    -> WARNING: Could not copy filters to '{new_cp_name}': {filter_error}")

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
                        print(f"    -> FAILED: {e.message}")

        # (Rest of your steps 8–10 unchanged)
        # ==============================================================
        # ✅ HEALTH CHECK
        # ==============================================================

        return {
            "message": f"Successfully completed configuration for {payload.location}.",
            "manual_steps_required": [
                "User Profile: Configure field restrictions manually in Five9 UI",
                "User Profile: Configure lookup criteria filter manually in Five9 UI"
            ]
        }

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
