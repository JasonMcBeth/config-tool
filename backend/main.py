import os
import csv
import requests
from requests.auth import HTTPBasicAuth
from zeep import Client, Settings, Transport
from zeep.exceptions import Fault

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

# --- Configuration ---
# This map is the starting point. It connects a timezone to a location name to search for.
DEFAULT_LOCATION_MAP = {
    "CST": "Brookfield",
    "EST": "Miami",
    "MST": "Phoenix",
    "PST": "Fullerton"
}

# Five9 WSDL URLs
ADMIN_WSDL = "https://api.five9.com/wsadmin/v12/AdminWebService?wsdl"
CONFIG_WSDL = "https://api.five9.com/wsadmin/v12/ConfigurationWebService?wsdl"

# --- FastAPI Setup ---
# CORRECT: The FastAPI app instance is created here, before it's used.
app = FastAPI()

class ConfigPayload(BaseModel):
    username: str
    password: str
    location: str # The NEW location name, e.g., "Chevy Chase"
    timezone: str

# --- The API Endpoint ---
@app.post("/api/configure")
async def create_configuration(payload: ConfigPayload):
    print(f"--- Received request for new location: '{payload.location}' ({payload.timezone}) ---")
    
    # Sanitize the location name to replace spaces with underscores
    sanitized_location_name = payload.location.replace(' ', '_')
    print(f"--- Sanitized location name to: '{sanitized_location_name}' ---")

    try:
        # Step 1: Get the default location to use as a search pattern
        default_location = DEFAULT_LOCATION_MAP.get(payload.timezone)
        if not default_location:
            raise HTTPException(status_code=400, detail=f"Invalid timezone: '{payload.timezone}'. No location mapping found.")
        print(f"-> Using '{default_location}' as the template search pattern.")

        # Initialize SOAP Clients
        session = requests.Session()
        session.auth = HTTPBasicAuth(payload.username, payload.password)
        transport = Transport(session=session, timeout=60)
        settings = Settings(strict=False, xml_huge_tree=True)
        config_client = Client(wsdl=CONFIG_WSDL, settings=settings, transport=transport)
        admin_client = Client(wsdl=ADMIN_WSDL, settings=settings, transport=transport)

        # Step 2: Search and Clone all matching SKILLS
        print(f"Step 2: Searching for Skills containing '{default_location}'...")
        skills_to_clone = config_client.service.getSkillsInfo(skillNamePattern=default_location)
        for skill in skills_to_clone:
            new_skill_name = skill.name.replace(default_location, sanitized_location_name)
            print(f"  - Cloning '{skill.name}' -> '{new_skill_name}'")
            config_client.service.cloneSkill(name=skill.name, newName=new_skill_name)

        # Step 3: Search and Clone all matching USER PROFILES
        print(f"Step 3: Searching for User Profiles containing '{default_location}'...")
        profiles_to_clone = admin_client.service.getUserProfilesInfo(profileNamePattern=default_location)
        for profile in profiles_to_clone:
            new_profile_name = profile.name.replace(default_location, sanitized_location_name)
            print(f"  - Cloning '{profile.name}' -> '{new_profile_name}'")
            admin_client.service.cloneUserProfile(name=profile.name, newName=new_profile_name)

        # Step 4: Search and Clone all matching AGENT GROUPS
        print(f"Step 4: Searching for Agent Groups containing '{default_location}'...")
        groups_to_clone = admin_client.service.getAgentGroups(groupNamePattern=default_location)
        for group in groups_to_clone:
            new_group_name = group.name.replace(default_location, sanitized_location_name)
            print(f"  - Creating '{new_group_name}'")
            try:
                admin_client.service.createAgentGroup(groupName=new_group_name)
            except Fault as e:
                print(f"    - WARNING: Could not create group '{new_group_name}'. It may already exist. Error: {e.message}")

        # Step 5: Search and Clone all matching LISTS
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

        # Step 6: Search and Clone all matching CAMPAIGN PROFILES
        print(f"Step 6: Searching for Campaign Profiles containing '{default_location}'...")
        campaign_profiles_to_clone = config_client.service.getCampaignProfiles(profileNamePattern=default_location)
        for cp in campaign_profiles_to_clone:
            new_cp_name = cp.name.replace(default_location, sanitized_location_name)
            print(f"  - Cloning '{cp.name}' -> '{new_cp_name}'")
            config_client.service.cloneCampaignProfile(name=cp.name, newName=new_cp_name)

        # Step 7: Search and Clone all matching CAMPAIGNS
        print(f"Step 7: Searching for Campaigns containing '{default_location}'...")
        campaigns_to_clone = config_client.service.getCampaigns(campaignNamePattern=default_location)
        for camp in campaigns_to_clone:
            new_camp_name = camp.name.replace(default_location, sanitized_location_name)
            print(f"  - Cloning '{camp.name}' -> '{new_camp_name}'")
            config_client.service.cloneCampaign(name=camp.name, newName=new_camp_name)

        # Step 8: Read the first lead from the CSV and insert it into the Manual Outbound list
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

        # Step 9: Re-link Cloned Campaigns with other new Cloned Objects
        print("Step 9: Re-linking all cloned objects...")
        for camp in campaigns_to_clone:
            original_camp_details = config_client.service.getCampaign(camp.name)
            new_camp_name = camp.name.replace(default_location, sanitized_location_name)
            
            new_profile_name_to_link = original_camp_details.profileName.replace(default_location, sanitized_location_name)
            new_skill_name_to_link = original_camp_details.skillName.replace(default_location, sanitized_location_name)

            print(f"  - Modifying '{new_camp_name}': Setting Profile to '{new_profile_name_to_link}' and Skill to '{new_skill_name_to_link}'")

            fields_to_update = config_client.get_type('ns0:campaign')()
            fields_to_update.profileName = new_profile_name_to_link
            fields_to_update.skillName = new_skill_name_to_link
            config_client.service.modifyCampaign(name=new_camp_name, properties=fields_to_update)
            
            if newly_created_campaign_lists:
                config_client.service.addListsToCampaign(campaignName=new_camp_name, lists=newly_created_campaign_lists)

        return {"message": f"Successfully created configuration for {payload.location}."}

    except Fault as e:
        print(f"!!! FIVE9 API FAULT CAUGHT: {e.message} !!!")
        raise HTTPException(status_code=400, detail=f"Five9 API Error: {e.message}")
    except Exception as e:
        print(f"!!! AN UNEXPECTED ERROR OCCURRED: {str(e)} !!!")
        raise HTTPException(status_code=500, detail=f"{str(e)}")