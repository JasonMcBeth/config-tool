import os
import requests
from requests.auth import HTTPBasicAuth
from zeep import Client, Settings, Transport
from zeep.exceptions import Fault

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

# --- Configuration ---
# Replace these with the EXACT names of your template objects in Five9.
# This is the most important step for you to customize.
TEMPLATE_SKILL = "TEMPLATE_IVR_Skill"
TEMPLATE_USER_PROFILE = "TEMPLATE_Standard_Agent_Profile"
TEMPLATE_LIST = "TEMPLATE_Master_List"
TEMPLATE_CAMPAIGN_PROFILE = "TEMPLATE_Campaign_Profile"
TEMPLATE_CAMPAIGN = "TEMPLATE_Outbound_Campaign"

# Five9 WSDL URLs
ADMIN_WSDL = "https://api.five.com/wsadmin/v12/AdminWebService?wsdl"
CONFIG_WSDL = "https://api.five9.com/wsadmin/v12/ConfigurationWebService?wsdl"

# --- FastAPI Setup ---
app = FastAPI()

# Pydantic model to validate the incoming data from your web form
class ConfigPayload(BaseModel):
    username: str
    password: str
    location: str
    timezone: str
    ghlLocationId: str | None = Field(default=None)
    ghlPipelineId: str | None = Field(default=None)

# --- The API Endpoint ---
@app.post("/api/configure")
async def create_configuration(payload: ConfigPayload):
    """
    This endpoint automates the creation of Five9 objects in the correct order:
    1. Skill -> 2. User Profile -> 3. List -> 4. Campaign Profile -> 5. Campaign
    Finally, it links them all together.
    """
    try:
        # 1. Initialize Zeep SOAP Clients for both Config and Admin services
        session = requests.Session()
        session.auth = HTTPBasicAuth(payload.username, payload.password)
        transport = Transport(session=session, timeout=60)
        settings = Settings(strict=False, xml_huge_tree=True)
        
        config_client = Client(wsdl=CONFIG_WSDL, settings=settings, transport=transport)
        admin_client = Client(wsdl=ADMIN_WSDL, settings=settings, transport=transport)
        
        # --- Step 1: Create Skill ---
        print(f"Cloning Skill for '{payload.location}'...")
        new_skill_name = f"{payload.location} Skill"
        config_client.service.cloneSkill(name=TEMPLATE_SKILL, newName=new_skill_name)
        print(f"-> Created Skill: '{new_skill_name}'")

        # --- Step 2: Create User Profile ---
        print(f"Cloning User Profile for '{payload.location}'...")
        new_user_profile_name = f"{payload.location} User Profile"
        admin_client.service.cloneUserProfile(name=TEMPLATE_USER_PROFILE, newName=new_user_profile_name)
        print(f"-> Created User Profile: '{new_user_profile_name}'")

        # --- Step 3: Create List ---
        print(f"Cloning List for '{payload.location}'...")
        new_list_name = f"{payload.location} List"
        config_client.service.cloneList(name=TEMPLATE_LIST, newName=new_list_name)
        print(f"-> Created List: '{new_list_name}'")

        # --- Step 4: Create Campaign Profile ---
        print(f"Cloning Campaign Profile for '{payload.location}'...")
        new_profile_name = f"{payload.location} Profile"
        config_client.service.cloneCampaignProfile(name=TEMPLATE_CAMPAIGN_PROFILE, newName=new_profile_name)
        print(f"-> Created Campaign Profile: '{new_profile_name}'")

        # --- Step 5: Create Campaign ---
        print(f"Cloning Campaign for '{payload.location}'...")
        new_campaign_name = f"{payload.location} Campaign"
        config_client.service.cloneCampaign(name=TEMPLATE_CAMPAIGN, newName=new_campaign_name)
        print(f"-> Created Campaign: '{new_campaign_name}'")
        
        # --- Step 6: Link Everything Together ---
        print("Linking all created objects...")
        
        # Modify the campaign to link it to the new profile and skill
        campaign_fields_to_update = config_client.get_type('ns0:campaign')()
        campaign_fields_to_update.profileName = new_profile_name
        campaign_fields_to_update.skillName = new_skill_name
        config_client.service.modifyCampaign(name=new_campaign_name, properties=campaign_fields_to_update)
        print(f"-> Linked Campaign to Profile and Skill.")
        
        # Assign the new list to the new campaign
        config_client.service.addListsToCampaign(campaignName=new_campaign_name, lists=[new_list_name])
        print(f"-> Assigned List to Campaign.")

        # Assign dispositions from the template campaign
        template_dispositions = config_client.service.getDispositionsForCampaign(TEMPLATE_CAMPAIGN)
        if template_dispositions:
            config_client.service.setDispositionsToCampaign(
                campaignName=new_campaign_name,
                dispositions=template_dispositions
            )
            print(f"-> Assigned {len(template_dispositions)} dispositions.")
        else:
            print("-> No dispositions found on template to assign.")
            
        # --- Final Success Response ---
        return {
            "message": f"Successfully created and linked configuration for {payload.location}."
        }

    except Fault as e:
        # Handle specific Five9 API errors
        print(f"ERROR: A Five9 API error occurred: {e.message}")
        raise HTTPException(status_code=400, detail=f"Five9 API Error: {e.message}")
    except Exception as e:
        # Handle other errors (network, etc.)
        print(f"ERROR: An unexpected error occurred: {e}")
        raise HTTPException(status_code=500, detail=f"An internal server error occurred: {str(e)}")