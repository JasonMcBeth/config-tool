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

# ⚠️ Adjust these if your Five9 region is different (e.g. api.us2.five9.com)
ADMIN_WSDL = "https://api.five9.com/wsadmin/v12/AdminWebService?wsdl"
CONFIG_WSDL = "https://api.five9.com/wsadmin/v12/ConfigurationWebService?wsdl"

# ==============================================================
# 🚀 FASTAPI SETUP
# ==============================================================

app = FastAPI(title="Five9 Config Backend", version="1.0.3")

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
        # 1️⃣ Determine template location
        default_location = DEFAULT_LOCATION_MAP.get(payload.timezone)
        if not default_location:
            raise HTTPException(status_code=400, detail=f"Invalid timezone: '{payload.timezone}'.")

        print(f"-> Using '{default_location}' as template search pattern.")

        # 2️⃣ Initialize SOAP clients
        session = requests.Session()
        session.auth = HTTPBasicAuth(payload.username, payload.password)
        transport = Transport(session=session, timeout=60)
        settings = Settings(strict=False, xml_huge_tree=True)

        try:
            config_client = Client(wsdl=CONFIG_WSDL, settings=settings, transport=transport)
            admin_client = Client(wsdl=ADMIN_WSDL, settings=settings, transport=transport)
        except Exception:
            print("!!! SOAP client initialization failed !!!")
            traceback.print_exc()
            raise HTTPException(status_code=401, detail="Failed to authenticate with Five9 API. Check credentials or WSDL URL.")

        # ==============================================================
        # 🔁 CLONING LOGIC (All namePattern parameters fixed)
        # ==============================================================

        # --- Step 2: Skills ---
        print(f"Step 2: Searching for Skills containing '{default_location}'...")
        try:
            skills_to_clone = config_client.service.getSkillsInfo(namePattern=default_location)
        except Exception as e:
            traceback.print_exc()
            raise HTTPException(status_code=502, detail=f"Error fetching skills: {e}")

        for skill in skills_to_clone:
            new_skill_name = skill.name.replace(default_location, sanitized_location_name)
            print(f"  - Cloning '{skill.name}' -> '{new_skill_name}'")
            try:
                config_client.service.cloneSkill(name=skill.name, newName=new_skill_name)
            except Fault as f:
                print(f"Skill clone failed: {f.message}")

        # --- Step 3: Users ---
        print(f"Step 3: Searching for Users containing '{default_location}'...")
        try:
            users_to_clone = admin_client.service.getUsersInfo(namePattern=default_location)
        except Exception as e:
            traceback.print_exc()
            raise HTTPException(status_code=502, detail=f"Error fetching users: {e}")

        for user in users_to_clone:
            new_user_name = user.name.replace(default_location, sanitized_location_name)
            print(f"  - Cloning '{user.name}' -> '{new_user_name}'")
            try:
                admin_client.service.cloneUser(name=user.name, newName=new_user_name)
            except Fault as f:
                print(f"User clone failed: {f.message}")

        # --- Step 4: Agent Groups ---
        print(f"Step 4: Searching for Agent Groups containing '{default_location}'...")
        try:
            groups_to_clone = admin_client.service.getAgentGroups(namePattern=default_location)
        except Exception as e:
            traceback.print_exc()
            raise HTTPException(status_code=502, detail=f"Error fetching agent groups: {e}")

        for group in groups_to_clone:
            new_group_name = group.name.replace(default_location, sanitized_location_name)
            print(f"  - Creating '{new_group_name}'")
            try:
                admin_client.service.createAgentGroup(groupName=new_group_name)
            except Fault as e:
                print(f"    - WARNING: Could not create group '{new_group_name}'. {e.message}")

        # --- Step 5: Lists ---
        print(f"Step 5: Searching for Lists containing '{default_location}'...")
        try:
            lists_to_clone = config_client.service.getListsInfo(namePattern=default_location)
        except Exception as e:
            traceback.print_exc()
            raise HTTPException(status_code=502, detail=f"Error fetching lists: {e}")

        newly_created_campaign_lists = []
        manual_outbound_list_name = f"{sanitized_location_name}_Manual_Outbound"

        for flist in lists_to_clone:
            new_list_name = flist.name.replace(default_location, sanitized_location_name)
            print(f"  - Cloning '{flist.name}' -> '{new_list_name}'")
            try:
                config_client.service.cloneList(name=flist.name, newName=new_list_name)
                if "Manual" not in new_list_name:
                    newly_created_campaign_lists.append(new_list_name)
            except Fault as f:
                print(f"List clone failed: {f.message}")

        # --- Step 6: Campaign Profiles ---
        print(f"Step 6: Searching for Campaign Profiles containing '{default_location}'...")
        try:
            campaign_profiles_to_clone = config_client.service.getCampaignProfiles(namePattern=default_location)
        except Exception as e:
            traceback.print_exc()
            raise HTTPException(status_code=502, detail=f"Error fetching campaign profiles: {e}")

        for cp in campaign_profiles_to_clone:
            new_cp_name = cp.name.replace(default_location, sanitized_location_name)
            print(f"  - Cloning '{cp.name}' -> '{new_cp_name}'")
            try:
                config_client.service.cloneCampaignProfile(name=cp.name, newName=new_cp_name)
            except Fault as f:
                print(f"Campaign profile clone failed: {f.message}")

        # --- Step 7: Campaigns ---
        print(f"Step 7: Searching for Campaigns containing '{default_location}'...")
        try:
            campaigns_to_clone = config_client.service.getCampaigns(namePattern=default_location)
        except Exception as e:
            traceback.print_exc()
            raise HTTPException(status_code=502, detail=f"Error fetching campaigns: {e}")

        for camp in campaigns_to_clone:
            new_camp_name = camp.name.replace(default_location, sanitized_location_name)
            print(f"  - Cloning '{camp.name}' -> '{new_camp_name}'")
            try:
                config_client.service.cloneCampaign(name=camp.name, newName=new_camp_name)
            except Fault as f:
                print(f"Campaign clone failed: {f.message}")

        # --- Step 8: Optional Lead Insert ---
        print(f"Step 8: Inserting lead from 'DNC Manual.csv'...")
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
        except Exception:
            print("-> ERROR during lead insert:")
            traceback.print_exc()

        # --- Step 9: Re-link Campaigns ---
        print("Step 9: Re-linking campaigns...")
        for camp in campaigns_to_clone:
            original_camp_details = config_client.service.getCampaign(camp.name)
            new_camp_name = camp.name.replace(default_location, sanitized_location_name)
            new_profile = original_camp_details.profileName.replace(default_location, sanitized_location_name)
            new_skill = original_camp_details.skillName.replace(default_location, sanitized_location_name)
            fields_to_update = config_client.get_type("ns0:campaign")()
            fields_to_update.profileName = new_profile
            fields_to_update.skillName = new_skill
            config_client.service.modifyCampaign(name=new_camp_name, properties=fields_to_update)
            if newly_created_campaign_lists:
                config_client.service.addListsToCampaign(
                    campaignName=new_camp_name,
                    lists=newly_created_campaign_lists
                )

        return {"message": f"Successfully created configuration for {payload.location}."}

    except Fault as e:
        print(f"!!! FIVE9 API FAULT CAUGHT: {e.message} !!!")
        traceback.print_exc()
        raise HTTPException(status_code=400, detail=f"Five9 API Error: {e.message}")
    except Exception as e:
        print("!!! UNEXPECTED ERROR !!!")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=str(e))

# ==============================================================
# ✅ HEALTH CHECK ENDPOINT
# ==============================================================

@app.get("/")
def health_check():
    return {"status": "ok", "message": "Five9 Config Backend is running."}
