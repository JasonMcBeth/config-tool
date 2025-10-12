import os
import csv
import requests
from requests.auth import HTTPBasicAuth
from zeep import Client, Settings, Transport
from zeep.exceptions import Fault

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

# --- Configuration & FastAPI Setup (same as before) ---
# ...

@app.post("/api/configure")
async def create_configuration(payload: ConfigPayload):
    print(f"--- Received request for new location: '{payload.location}' ({payload.timezone}) ---")
    
    # ADDED: Sanitize the location name to replace spaces with underscores
    sanitized_location_name = payload.location.replace(' ', '_')
    print(f"--- Sanitized location name to: '{sanitized_location_name}' ---")

    try:
        # Step 1: Get the default location to use as a search pattern
        default_location = DEFAULT_LOCATION_MAP.get(payload.timezone)
        if not default_location:
            raise HTTPException(status_code=400, detail=f"Invalid timezone: '{payload.timezone}'. No location mapping found.")
        print(f"-> Using '{default_location}' as the template search pattern.")

        # Initialize SOAP Clients
        # ... (client initialization is the same)
        session = requests.Session()
        session.auth = HTTPBasicAuth(payload.username, payload.password)
        transport = Transport(session=session, timeout=60)
        settings = Settings(strict=False, xml_huge_tree=True)
        config_client = Client(wsdl=CONFIG_WSDL, settings=settings, transport=transport)
        admin_client = Client(wsdl=ADMIN_WSDL, settings=settings, transport=transport)

        # MODIFIED: All instances of 'payload.location' are now 'sanitized_location_name'
        
        # Step 2: Search and Clone all matching SKILLS
        print(f"Step 2: Searching for Skills containing '{default_location}'...")
        skills_to_clone = config_client.service.getSkillsInfo(skillNamePattern=default_location)
        for skill in skills_to_clone:
            new_skill_name = skill.name.replace(default_location, sanitized_location_name) # MODIFIED
            print(f"  - Cloning '{skill.name}' -> '{new_skill_name}'")
            config_client.service.cloneSkill(name=skill.name, newName=new_skill_name)

        # Step 3: Search and Clone all matching USER PROFILES
        print(f"Step 3: Searching for User Profiles containing '{default_location}'...")
        profiles_to_clone = admin_client.service.getUserProfilesInfo(profileNamePattern=default_location)
        for profile in profiles_to_clone:
            new_profile_name = profile.name.replace(default_location, sanitized_location_name) # MODIFIED
            print(f"  - Cloning '{profile.name}' -> '{new_profile_name}'")
            admin_client.service.cloneUserProfile(name=profile.name, newName=new_profile_name)

        # Step 4: Search and Clone all matching AGENT GROUPS
        print(f"Step 4: Searching for Agent Groups containing '{default_location}'...")
        groups_to_clone = admin_client.service.getAgentGroups(groupNamePattern=default_location)
        for group in groups_to_clone:
            new_group_name = group.name.replace(default_location, sanitized_location_name) # MODIFIED
            print(f"  - Cloning '{group.name}' -> '{new_group_name}'")
            try:
                admin_client.service.createAgentGroup(groupName=new_group_name)
            except Fault as e:
                print(f"    - WARNING: Could not create group '{new_group_name}'. It may already exist. Error: {e.message}")

        # Step 5: Search and Clone all matching LISTS
        print(f"Step 5: Searching for Lists containing '{default_location}'...")
        lists_to_clone = config_client.service.getListsInfo(listNamePattern=default_location)
        newly_created_campaign_lists = []
        manual_outbound_list_name = f"{sanitized_location_name}_Manual_Outbound" # MODIFIED
        
        for flist in lists_to_clone:
            new_list_name = flist.name.replace(default_location, sanitized_location_name) # MODIFIED
            print(f"  - Cloning '{flist.name}' -> '{new_list_name}'")
            config_client.service.cloneList(name=flist.name, newName=new_list_name)
            if "Manual" not in new_list_name:
                newly_created_campaign_lists.append(new_list_name)

        # ... and so on for the rest of the script ...
        
        # Step 6: Search and Clone all matching CAMPAIGN PROFILES
        print(f"Step 6: Searching for Campaign Profiles containing '{default_location}'...")
        campaign_profiles_to_clone = config_client.service.getCampaignProfiles(profileNamePattern=default_location)
        for cp in campaign_profiles_to_clone:
            new_cp_name = cp.name.replace(default_location, sanitized_location_name) # MODIFIED
            print(f"  - Cloning '{cp.name}' -> '{new_cp_name}'")
            config_client.service.cloneCampaignProfile(name=cp.name, newName=new_cp_name)

        # Step 7: Search and Clone all matching CAMPAIGNS
        print(f"Step 7: Searching for Campaigns containing '{default_location}'...")
        campaigns_to_clone = config_client.service.getCampaigns(campaignNamePattern=default_location)
        for camp in campaigns_to_clone:
            new_camp_name = camp.name.replace(default_location, sanitized_location_name) # MODIFIED
            print(f"  - Cloning '{camp.name}' -> '{new_camp_name}'")
            config_client.service.cloneCampaign(name=camp.name, newName=new_camp_name)

        # Step 8: Read and insert lead from CSV
        # ... (This logic is unchanged)
        
        # Step 9: Re-link Cloned Campaigns with other new Cloned Objects
        print("Step 9: Re-linking all cloned objects...")
        for camp in campaigns_to_clone:
            original_camp_details = config_client.service.getCampaign(camp.name)
            new_camp_name = camp.name.replace(default_location, sanitized_location_name) # MODIFIED
            
            new_profile_name_to_link = original_camp_details.profileName.replace(default_location, sanitized_location_name) # MODIFIED
            new_skill_name_to_link = original_camp_details.skillName.replace(default_location, sanitized_location_name) # MODIFIED

            print(f"  - Modifying '{new_camp_name}': Setting Profile to '{new_profile_name_to_link}' and Skill to '{new_skill_name_to_link}'")

            fields_to_update = config_client.get_type('ns0:campaign')()
            fields_to_update.profileName = new_profile_name_to_link
            fields_to_update.skillName = new_skill_name_to_link
            config_client.service.modifyCampaign(name=new_camp_name, properties=fields_to_update)
            
            if newly_created_campaign_lists:
                config_client.service.addListsToCampaign(campaignName=new_camp_name, lists=newly_created_campaign_lists)

        return {"message": f"Successfully created configuration for {payload.location}."}

    # ... (Exception handling is the same)
    except Fault as e:
        print(f"!!! FIVE9 API FAULT CAUGHT: {e.message} !!!")
        raise HTTPException(status_code=400, detail=f"Five9 API Error: {e.message}")
    except Exception as e:
        print(f"!!! AN UNEXPECTED ERROR OCCURRED: {str(e)} !!!")
        raise HTTPException(status_code=500, detail=f"{str(e)}")