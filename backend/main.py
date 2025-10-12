import os
import csv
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

# Default timezone → location mapping for cloning templates
DEFAULT_LOCATION_MAP = {
    "CST": "Brookfield",
    "EST": "Miami",
    "MST": "Phoenix",
    "PST": "Fullerton"
}

# Five9 SOAP WSDL URLs
ADMIN_WSDL = "https://api.five9.com/wsadmin/v12/AdminWebService?wsdl"
CONFIG_WSDL = "https://api.five9.com/wsadmin/v12/ConfigurationWebService?wsdl"

# ==============================================================
# 🚀 FASTAPI SETUP
# ==============================================================

app = FastAPI(title="Five9 Config Backend", version="1.0.0")

# Automatically allow the frontend origin from environment variable
# (e.g., REACT_APP_FRONTEND_URL=https://five9-config-frontend.onrender.com)
frontend_origin = os.getenv("FRONTEND_URL", "").strip()

# Define allowed origins
origins = [
    frontend_origin,               # dynamic frontend domain
    "https://five9-config-frontend.onrender.com",  # fallback default
    "http://localhost:3000",       # for local dev
]

# Filter out any empty strings
origins = [o for o in origins if o]

# Enable CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ==============================================================
# 📦 REQUEST PAYLOAD MODEL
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
        # 1️⃣ Determine template location by timezone
        default_location = DEFAULT_LOCATION_MAP.get(payload.timezone)
        if not default_location:
            raise HTTPException(status_code=400, detail=f"Invalid timezone: '{payload.timezone}'.")

        print(f"-> Using '{default_location}' as template search pattern.")

        # 2️⃣ Initialize SOAP clients
        session = requests.Session()
        session.auth = HTTPBasicAuth(payload.username, payload.password)
        transport = Transport(session=session, timeout=60)
        settings = Settings(strict=False, xml_huge_tree=True)

        config_client = Client(wsdl=CONFIG_WSDL, settings=settings, transport=transport)
        admin_client = Client(wsdl=ADMIN_WSDL, settings=settings, transport=transport)

        # ==============================================================
        # 🔁 CLONING LOGIC
        # ==============================================================

        # --- Step 2: Skills ---
        print(f"Step 2: Searching for Skills containing '{default_location}'...")
        skills_to_clone = config_client.service.getSkillsInfo(skillNamePattern=default_location)
        for skill in skills_to_clone:
            new_skill_name = skill.name.replace(default_location, sanitized_location_name)
            print(f"  - Cloning '{skill.name}' -> '{new_skill_name}'")
            config_client.service.cloneSkill(name=skill.name, newName=new_skill_name)

        # --- Step 3: User Profiles ---
        print(f"Step 3: Searching for User Profiles containing '{default_location}'...")
        profiles_to_clone = admin_client.service.getUserProfilesInfo(profileNamePattern=default_location)
        for profile in profiles_to_clone:
            new_profile_name = profile.name.replace(default_location, sanitized_location_name)
            print(f"  - Cloning '{profile.name}' -> '{new_profile_name}'")
            admin_client.service.cloneUserProfile(name=profile.name, newName=new_profile_name)

        # --- Step 4: Agent Groups ---
        print(f"Step 4: Searching for Agent Groups containing '{default_location}'...")
        groups_to_clone = admin_client.service.getAgentGroups(groupNamePattern=default_location)
        for group in groups_to_clone:
            new_group_name = group.name.replace(default_location, sanitized_location_name)
            print(f"  - Creating '{new_group_name}'")
            try:
                admin_client.service.createAgentGroup(groupName=new_group_name)
            except Fault as e:
                print(f"    - WARNING: Could not create group '{new_group_name}'. It may already exist. Error: {e.message}")

        # --- Step 5: Lists ---
        print(f"Step 5: Searching for Lists containing '{default_location}'...")
        lists_to_clone = config_client.service.getListsInfo(listNamePattern=default_location)
        newly_created_campaign_lists = []
        manual_outbound_list_name = f"{sanitized_location_name}_Manual_Outbound"

        for flist in lists_to_clone:
            new_list_name = flist.name.replace(default_location, sanitized_location_name)
            print(f"  - Cloning '{flist.name}' -> '{new_list_name}'")
            config_client.service.cloneList(name=flist.name, newName=new_list_name)
            if "Manual" not in new_list_name:
                newly_created_campaign_lists.append(new_list_name)

        # --- Step 6: Campaign Profiles ---
        print(f"Step 6: Searching for Campaign Profiles containing '{default_location}'...")
        campaign_profiles_to_clone = config_client.service.getCampaignProfiles(profileNamePattern=default_location)
        for cp in campaign_profiles_to_clone:
            new_cp_name = cp.name.replace(default_location, sanitized_location_name)
            print(f"  - Cloning '{cp.name}' -> '{new_cp_name}'")
            config_client.service.cloneCampaignProfile(name=cp.name, newName=new_cp_name)

        # --- Step 7: Campaigns ---
        print(f"Step 7: Searching for Campaigns containing '{default_location}'...")
        campaigns_to_clone = config_client.service.getCampaigns(campaignNamePattern=default_location)
        for camp in campaigns_to_clone:
            new_camp_name = camp.name.replace(default_location, sanitized_location_name)
            print(f"  - Cloning '{camp.name}' -> '{new_camp_name}'")
            config_client.service.cloneCampaign(name=camp.name, newName=new_camp_name)

        # --- Step 8: Optional CSV Lead Insert ---
        print(f"Step 8: Inserting lead from 'DNC Manual.csv' into '{manual_outbound_list_name}'...")
        try:
            with open('DNC Manual.csv', mode='r', encoding='utf-8') as csvfile:
                reader = csv.DictReader(csvfile)
                first_record = next(reader, None)

                if first_record and 'number' in first_record:
                    record_to_add = [{'number': first_record['number']}]
                    fields = ['number']

                    list_add_records = admin_client.get_type('ns0:listAddRecords')()
                    list_add_records.fields = fields
                    list_add_records.records = record_to_add

                    admin_client.service.addRecordsToList(
                        listName=manual_outbound_list_name,
                        listAddRecords=list_add_records
                    )
                    print(f"-> Successfully inserted record: {record_to_add[0]}")
                elif not first_record:
                    print("-> CSV file is empty. No record to insert.")
                else:
                    print("-> ERROR: CSV file is missing the 'number' column header.")
        except FileNotFoundError:
            print("-> WARNING: 'DNC Manual.csv' not found. Skipping lead insert.")
        except Exception as e:
            print(f"-> ERROR during lead insert: {e}")

        # --- Step 9: Re-link Campaigns ---
        print("Step 9: Re-linking all cloned objects...")
        for camp in campaigns_to_clone:
            original_camp_details = config_client.service.getCampaign(camp.name)
            new_camp_name = camp.name.replace(default_location, sanitized_location_name)

            new_profile_name_to_link = original_camp_details.profileName.replace(default_location, sanitized_location_name)
            new_skill_name_to_link = original_camp_details.skillName.replace(default_location, sanitized_location_name)

            print(f"  - Modifying '{new_camp_name}': Linking Profile='{new_profile_name_to_link}', Skill='{new_skill_name_to_link}'")

            fields_to_update = config_client.get_type('ns0:campaign')()
            fields_to_update.profileName = new_profile_name_to_link
            fields_to_update.skillName = new_skill_name_to_link
            config_client.service.modifyCampaign(name=new_camp_name, properties=fields_to_update)

            if newly_created_campaign_lists:
                config_client.service.addListsToCampaign(campaignName=new_camp_name, lists=newly_created_campaign_lists)

        # ✅ SUCCESS RESPONSE
        return {"message": f"Successfully created configuration for {payload.location}."}

    except Fault as e:
        print(f"!!! FIVE9 API FAULT CAUGHT: {e.message} !!!")
        raise HTTPException(status_code=400, detail=f"Five9 API Error: {e.message}")
    except Exception as e:
        print(f"!!! AN UNEXPECTED ERROR OCCURRED: {str(e)} !!!")
        raise HTTPException(status_code=500, detail=f"{str(e)}")

# ==============================================================
# ✅ HEALTH CHECK ENDPOINT
# ==============================================================

@app.get("/")
def health_check():
    return {"status": "ok", "message": "Five9 Config Backend is running."}
