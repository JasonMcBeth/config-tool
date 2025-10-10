"""
Five9 Config Tool – CORRECT API SIGNATURES
---------------------------

Based on actual WSDL discovery:
- createSkill(skillInfo: ns0:skillInfo)
- addToList(listName, listUpdateSettings, importData)
- modifyCampaignProfileCrmCriteria(profileName, grouping, addCriteria[], removeCriteria[])
- createDisposition(disposition) - not (campaignName, disposition)
"""

import os
import requests
import logging
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from requests.auth import HTTPBasicAuth
from zeep import Client, Settings
from zeep.transports import Transport
from zeep.helpers import serialize_object


logger = logging.getLogger("uvicorn")

app = FastAPI(title="Five9 Config Tool Backend")

ALLOWED_ORIGIN = os.getenv("ALLOWED_ORIGIN", "*")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[ALLOWED_ORIGIN] if ALLOWED_ORIGIN != "*" else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

FIVE9_USERNAME = os.getenv("FIVE9_USERNAME")
FIVE9_PASSWORD = os.getenv("FIVE9_PASSWORD")

ADMIN_WSDL  = "https://api.five9.com/wsadmin/v12/AdminWebService?wsdl"
CONFIG_WSDL = "https://api.five9.com/wsadmin/v12/ConfigurationWebService?wsdl"


def get_five9_clients():
    if not FIVE9_USERNAME or not FIVE9_PASSWORD:
        raise HTTPException(status_code=500, detail="Missing credentials")

    try:
        session = requests.Session()
        session.auth = HTTPBasicAuth(FIVE9_USERNAME, FIVE9_PASSWORD)
        transport = Transport(session=session, timeout=60)
        settings = Settings(strict=False, xml_huge_tree=True)

        admin_client  = Client(wsdl=ADMIN_WSDL,  settings=settings, transport=transport)
        config_client = Client(wsdl=CONFIG_WSDL, settings=settings, transport=transport)

        return admin_client, config_client
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/")
def root():
    return {"status": "Five9 Config Tool live"}


@app.get("/api/test-connection")
def test_connection():
    admin_client, config_client = get_five9_clients()
    try:
        version = admin_client.service.getVersion()
        return {"Five9Version": version}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/configure")
def configure(payload: dict):
    location = payload.get("location")
    ghl_location_id = payload.get("ghlLocationId")
    ghl_pipeline_id = payload.get("ghlPipelineId")
    
    if not all([location, ghl_location_id, ghl_pipeline_id]):
        raise HTTPException(status_code=400, detail="Missing required fields")

    tz = payload.get("timezone", "EST").upper()
    template_location = {"PST": "Fullerton", "MST": "SLC", "CST": "Austin", "EST": "Detroit"}.get(tz, "Detroit")

    logger.info(f"Cloning {template_location} → {location}")
    admin_client, config_client = get_five9_clients()

    result = {
        "location": location,
        "profiles": [],
        "user_profiles": [],
        "skills": [],
        "campaigns": [],
        "lists": [],
        "errors": [],
        "notes": []
    }

    try:
        # === CAMPAIGN PROFILES ===
        profiles = config_client.service.getCampaignProfiles()
        for p in profiles:
            if hasattr(p, 'name') and template_location in p.name and location not in p.name:
                new_name = p.name.replace(template_location, location)
                try:
                    try:
                        config_client.service.deleteCampaignProfile(new_name)
                    except:
                        pass
                    
                    # Correct: createCampaignProfile(campaignProfile: ns0:campaignProfileInfo)
                    profile = config_client.type_factory('ns0').campaignProfileInfo()
                    profile.name = new_name
                    if hasattr(p, 'description'):
                        profile.description = p.description
                    if hasattr(p, 'initialCallPriority'):
                        profile.initialCallPriority = p.initialCallPriority
                    if hasattr(p, 'numberOfAttempts'):
                        profile.numberOfAttempts = p.numberOfAttempts
                    
                    config_client.service.createCampaignProfile(profile)
                    result["profiles"].append(new_name)
                    logger.info(f"✓ Profile: {new_name}")
                    
                    # Now copy and update the filter
                    try:
                        # Get source filter
                        source_filter = config_client.service.getCampaignProfileFilter(p.name)
                        
                        if source_filter and hasattr(source_filter, 'crmCriteria'):
                            # Get the grouping from source
                            grouping = source_filter.crmCriteria
                            
                            # Recursively update pipeline ID in the grouping
                            def update_pipeline_in_grouping(obj):
                                if hasattr(obj, 'criteria') and obj.criteria:
                                    for crit in obj.criteria:
                                        if hasattr(crit, 'field') and crit.field == 'ghlStageID':
                                            crit.value = str(ghl_pipeline_id)
                                        # Recurse if nested grouping
                                        if hasattr(crit, 'criteria'):
                                            update_pipeline_in_grouping(crit)
                                if hasattr(obj, 'groups') and obj.groups:
                                    for grp in obj.groups:
                                        update_pipeline_in_grouping(grp)
                            
                            update_pipeline_in_grouping(grouping)
                            
                            # Correct signature: profileName, grouping, addCriteria[], removeCriteria[]
                            config_client.service.modifyCampaignProfileCrmCriteria(
                                new_name,  # profileName
                                grouping,  # grouping object
                                [],        # addCriteria (empty)
                                []         # removeCriteria (empty)
                            )
                            logger.info(f"  ✓ Copied filter with Pipeline ID {ghl_pipeline_id}")
                    except Exception as fe:
                        logger.warning(f"  Filter warning: {str(fe)[:100]}")
                        result["notes"].append(f"Manual: Set filter for {new_name} with Pipeline ID {ghl_pipeline_id}")
                    
                except Exception as e:
                    result["errors"].append(f"Profile {new_name}: {str(e)[:150]}")

        # === USER PROFILES ===
        user_profiles = admin_client.service.getUserProfiles()
        template_isr = f"{template_location}_ISRs"
        
        for up in user_profiles:
            if hasattr(up, 'name') and template_location in up.name and location not in up.name:
                new_name = up.name.replace(template_location, location)
                try:
                    try:
                        admin_client.service.deleteUserProfile(new_name)
                    except:
                        pass
                    
                    # Get source and serialize
                    source = admin_client.service.getUserProfile(template_isr)
                    source_dict = serialize_object(source)
                    
                    # Correct: createUserProfile(userProfile: ns0:userProfile)
                    new_up = admin_client.type_factory('ns0').userProfile()
                    for key, value in source_dict.items():
                        if hasattr(new_up, key) and value is not None:
                            try:
                                setattr(new_up, key, value)
                            except:
                                pass
                    
                    new_up.name = new_name
                    new_up.agentsCanPerformCrmLookup = True
                    new_up.crmLookupCondition = f"(ghlLocationId = {ghl_location_id})"
                    new_up.crmSourceVariables = [f"ghlLocationId={ghl_location_id}"]
                    
                    admin_client.service.createUserProfile(new_up)
                    result["user_profiles"].append(new_name)
                    logger.info(f"✓ UserProfile: {new_name}")
                except Exception as e:
                    result["errors"].append(f"UserProfile {new_name}: {str(e)[:150]}")

        # === SKILLS === 
        skills = admin_client.service.getSkills()
        for s in skills:
            if hasattr(s, 'name') and template_location in s.name and location not in s.name:
                new_name = s.name.replace(template_location, location)
                try:
                    try:
                        admin_client.service.deleteSkill(new_name)
                    except:
                        pass
                    
                    # Get source
                    source = admin_client.service.getSkill(s.name)
                    source_dict = serialize_object(source)
                    
                    # Correct: createSkill(skillInfo: ns0:skillInfo) - NOT skill!
                    skill_info = admin_client.type_factory('ns0').skillInfo()
                    skill_info.name = new_name
                    if 'description' in source_dict:
                        skill_info.description = source_dict['description']
                    if 'routeVoicemailsBySkill' in source_dict:
                        skill_info.routeVoicemailsBySkill = source_dict['routeVoicemailsBySkill']
                    
                    admin_client.service.createSkill(skill_info)
                    result["skills"].append(new_name)
                    logger.info(f"✓ Skill: {new_name}")
                except Exception as e:
                    result["errors"].append(f"Skill {new_name}: {str(e)[:150]}")

        # === CAMPAIGNS ===
        campaigns = config_client.service.getCampaigns()
        for c in campaigns:
            if hasattr(c, 'name') and template_location in c.name and location not in c.name:
                new_name = c.name.replace(template_location, location)
                campaign_type = getattr(c, 'type', 'OUTBOUND')
                
                try:
                    try:
                        config_client.service.deleteCampaign(new_name)
                    except:
                        pass
                    
                    # Get source
                    if campaign_type == "INBOUND":
                        source = config_client.service.getInboundCampaign(c.name)
                        new_camp = config_client.type_factory('ns0').inboundCampaign()
                        create_fn = config_client.service.createInboundCampaign
                    elif campaign_type == "AUTODIAL":
                        source = config_client.service.getAutodialCampaign(c.name)
                        new_camp = config_client.type_factory('ns0').autodialCampaign()
                        create_fn = config_client.service.createAutodialCampaign
                    else:
                        source = config_client.service.getOutboundCampaign(c.name)
                        new_camp = config_client.type_factory('ns0').outboundCampaign()
                        create_fn = config_client.service.createOutboundCampaign
                    
                    source_dict = serialize_object(source)
                    
                    # Copy all properties
                    for key, value in source_dict.items():
                        if hasattr(new_camp, key) and value is not None:
                            try:
                                setattr(new_camp, key, value)
                            except:
                                pass
                    
                    # Update location-specific references
                    new_camp.name = new_name
                    if hasattr(new_camp, 'profileName') and new_camp.profileName and template_location in new_camp.profileName:
                        new_camp.profileName = new_camp.profileName.replace(template_location, location)
                    if hasattr(new_camp, 'lists') and new_camp.lists:
                        new_camp.lists = [l.replace(template_location, location) if template_location in l else l 
                                         for l in new_camp.lists]
                    if hasattr(new_camp, 'skills') and new_camp.skills:
                        new_camp.skills = [sk.replace(template_location, location) if template_location in sk else sk 
                                          for sk in new_camp.skills]
                    
                    create_fn(new_camp)
                    result["campaigns"].append(new_name)
                    logger.info(f"✓ Campaign: {new_name}")
                    
                    # Copy dispositions - Correct: createDisposition(disposition: ns0:disposition)
                    try:
                        # Get dispositions for the OLD campaign name (source)
                        disps = config_client.service.getDispositions(c.name)
                        for disp in disps:
                            d_dict = serialize_object(disp)
                            new_disp = config_client.type_factory('ns0').disposition()
                            
                            for key, value in d_dict.items():
                                if hasattr(new_disp, key) and value is not None:
                                    try:
                                        setattr(new_disp, key, value)
                                    except:
                                        pass
                            
                            # Update the campaign name in the disposition
                            new_disp.campaignName = new_name
                            
                            # Correct signature: just the disposition object
                            config_client.service.createDisposition(new_disp)
                        
                        logger.info(f"  ✓ Copied {len(disps)} dispositions")
                    except Exception as de:
                        logger.warning(f"  Disposition copy warning: {str(de)[:100]}")
                        
                except Exception as e:
                    result["errors"].append(f"Campaign {new_name}: {str(e)[:150]}")

        # === LISTS ===
        lists = config_client.service.getListsInfo()
        for l in lists:
            if hasattr(l, 'name') and template_location in l.name and location not in l.name:
                new_name = l.name.replace(template_location, location)
                try:
                    try:
                        config_client.service.deleteList(new_name)
                    except:
                        pass
                    
                    # Correct: createList(listName: xsd:string)
                    config_client.service.createList(new_name)
                    result["lists"].append(new_name)
                    logger.info(f"✓ List: {new_name}")
                    
                    # Note: addToList requires listUpdateSettings and importData - skip for now
                    if "Manual" in new_name:
                        result["notes"].append(f"Manual list {new_name} created empty")
                        
                except Exception as e:
                    result["errors"].append(f"List {new_name}: {str(e)[:150]}")

        result["notes"].append("Import manual list data via Five9 UI if needed")
        
        logger.info(f"✓ Clone complete: {len(result['campaigns'])} campaigns, {len(result['skills'])} skills")
        
        return {
            "status": "success",
            "message": f"Cloned {template_location} to {location}",
            "result": result
        }

    except Exception as e:
        logger.error(f"Clone failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)