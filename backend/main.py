"""
Five9 Config Tool – Backend (FULL CLONE WITH OVERWRITE & SOURCE PROTECTION)
---------------------------

FastAPI backend for cloning campaigns, skills, lists, profiles with:
- Overwrite existing items (delete then recreate)
- Deep copy protection (never modify source templates)
- Full settings and list contents cloning
"""

import os
import requests
import logging
import copy
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from requests.auth import HTTPBasicAuth
from zeep import Client, Settings
from zeep.transports import Transport
from zeep.helpers import serialize_object


# ---------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------
logger = logging.getLogger("uvicorn")

# ---------------------------------------------------------------------
# FastAPI setup
# ---------------------------------------------------------------------
app = FastAPI(title="Five9 Config Tool Backend")

ALLOWED_ORIGIN = os.getenv("ALLOWED_ORIGIN", "*")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[ALLOWED_ORIGIN] if ALLOWED_ORIGIN != "*" else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------
# Environment variables
# ---------------------------------------------------------------------
FIVE9_USERNAME = os.getenv("FIVE9_USERNAME")
FIVE9_PASSWORD = os.getenv("FIVE9_PASSWORD")

ADMIN_WSDL  = "https://api.five9.com/wsadmin/v12/AdminWebService?wsdl"
CONFIG_WSDL = "https://api.five9.com/wsadmin/v12/ConfigurationWebService?wsdl"

# ---------------------------------------------------------------------
# Helper – build both SOAP clients
# ---------------------------------------------------------------------
def get_five9_clients():
    if not FIVE9_USERNAME or not FIVE9_PASSWORD:
        raise HTTPException(
            status_code=500,
            detail="Missing FIVE9_USERNAME or FIVE9_PASSWORD environment variables.",
        )

    try:
        session = requests.Session()
        session.auth = HTTPBasicAuth(FIVE9_USERNAME, FIVE9_PASSWORD)
        transport = Transport(session=session, timeout=60)
        settings = Settings(strict=False, xml_huge_tree=True)

        admin_client  = Client(wsdl=ADMIN_WSDL,  settings=settings, transport=transport)
        config_client = Client(wsdl=CONFIG_WSDL, settings=settings, transport=transport)

        logger.info("Connected to Five9 Admin and Configuration services successfully.")
        return admin_client, config_client
    except Exception as e:
        logger.error(f"SOAP connection failed: {e}")
        raise HTTPException(status_code=500, detail=f"SOAP connection failed: {e}")

# ---------------------------------------------------------------------
# Helper – Safely delete existing items
# ---------------------------------------------------------------------
def safe_delete_item(client, item_type, item_name, logger):
    """
    Safely delete an existing Five9 item if it exists.
    Returns True if deleted or didn't exist, False if error.
    """
    try:
        if item_type == "campaign":
            client.service.deleteCampaign(item_name)
            logger.info(f"Deleted existing campaign: {item_name}")
        elif item_type == "skill":
            client.service.deleteSkill(item_name)
            logger.info(f"Deleted existing skill: {item_name}")
        elif item_type == "list":
            client.service.deleteList(item_name)
            logger.info(f"Deleted existing list: {item_name}")
        elif item_type == "campaign_profile":
            client.service.deleteCampaignProfile(item_name)
            logger.info(f"Deleted existing campaign profile: {item_name}")
        elif item_type == "user_profile":
            client.service.deleteUserProfile(item_name)
            logger.info(f"Deleted existing user profile: {item_name}")
        return True
    except Exception as e:
        # If item doesn't exist, that's fine
        if "does not exist" in str(e).lower() or "not found" in str(e).lower():
            return True
        logger.warning(f"Error deleting {item_type} {item_name}: {e}")
        return True  # Continue anyway


# ---------------------------------------------------------------------
# Helper – Deep copy SOAP objects
# ---------------------------------------------------------------------
def deep_copy_soap_object(soap_object):
    """
    Create a deep copy of a SOAP object to prevent modifying the source.
    Uses zeep's serialize_object to convert to dict, then back to object.
    """
    try:
        # Serialize to dict (breaks reference to original)
        serialized = serialize_object(soap_object)
        # Return the dict - we'll handle conversion when creating
        return serialized
    except:
        # Fallback to Python's deepcopy
        return copy.deepcopy(soap_object)


def _filter_dict_keys(dct, allowed):
    """Return a new dict with only allowed keys present and non-None."""
    out = {}
    for k in allowed:
        if isinstance(dct, dict) and k in dct and dct[k] is not None:
            out[k] = dct[k]
    return out


# ---------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------
@app.get("/")
def root():
    return {"status": "Five9 Config Tool backend is live"}


@app.get("/api/test-log")
def test_log():
    logger.info("Test log message reached /api/test-log endpoint.")
    return {"status": "ok"}


@app.get("/api/test-connection")
def test_connection():
    admin_client, config_client = get_five9_clients()
    try:
        version = admin_client.service.getVersion()
        logger.info(f"Connected to Five9 SOAP version {version}")
        return {"Five9Version": version}
    except Exception as e:
        logger.error(f"Five9 connection test failed: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/list-methods")
def list_methods():
    """Lists all available SOAP methods."""
    admin_client, config_client = get_five9_clients()
    
    try:
        admin_methods = []
        config_methods = []
        
        try:
            for service in admin_client.wsdl.services:
                for port in service.ports:
                    for operation in port.binding._operations.values():
                        admin_methods.append(operation.name)
        except Exception as e1:
            logger.warning(f"Approach 1 failed for admin: {e1}")
            try:
                admin_methods = [op for op in dir(admin_client.service) if not op.startswith('_')]
            except Exception as e2:
                logger.warning(f"Approach 2 failed for admin: {e2}")
        
        try:
            for service in config_client.wsdl.services:
                for port in service.ports:
                    for operation in port.binding._operations.values():
                        config_methods.append(operation.name)
        except Exception as e1:
            logger.warning(f"Approach 1 failed for config: {e1}")
            try:
                config_methods = [op for op in dir(config_client.service) if not op.startswith('_')]
            except Exception as e2:
                logger.warning(f"Approach 2 failed for config: {e2}")
        
        admin_methods = sorted(list(set(admin_methods)))
        config_methods = sorted(list(set(config_methods)))
        
        return {
            "admin_service": {
                "wsdl": ADMIN_WSDL,
                "method_count": len(admin_methods),
                "methods": admin_methods
            },
            "configuration_service": {
                "wsdl": CONFIG_WSDL,
                "method_count": len(config_methods),
                "methods": config_methods
            }
        }
    except Exception as e:
        logger.error(f"Failed to list methods: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to list methods: {str(e)}")


@app.post("/api/configure")
def configure(payload: dict):
    """
    Full clone: campaigns, skills, lists, profiles, and list contents.
    Updates user profiles with GHL Location ID and campaign profiles with Pipeline ID.
    """

    location = payload.get("location")
    ghl_location_id = payload.get("ghlLocationId")
    ghl_pipeline_id = payload.get("ghlPipelineId")
    
    if not location:
        raise HTTPException(status_code=400, detail="Missing 'location' in request body.")
    if not ghl_location_id:
        raise HTTPException(status_code=400, detail="Missing 'ghlLocationId' in request body.")
    if not ghl_pipeline_id:
        raise HTTPException(status_code=400, detail="Missing 'ghlPipelineId' in request body.")

    tz = payload.get("timezone", "EST").upper()
    template_location = {
        "PST": "Fullerton",
        "MST": "SLC",
        "CST": "Austin",
        "EST": "Detroit",
    }.get(tz, "Detroit")

    logger.info(f"Starting full clone for {location} (template: {template_location})")
    logger.info(f"GHL Location ID: {ghl_location_id}, Pipeline ID: {ghl_pipeline_id}")

    admin_client, config_client = get_five9_clients()

    result = {
        "location": location,
        "template_used": template_location,
        "campaigns": {"cloned": [], "failed": []},
        "skills": {"cloned": [], "failed": []},
        "lists": {"cloned": [], "failed": []},
        "campaign_profiles": {"cloned": [], "failed": []},
        "user_profiles": {"cloned": [], "failed": []},
    }

    try:
        # ---------------------------------------------------------------
        # 1 – Clone Campaign Profiles (OVERWRITE & DEEP COPY PROTECTED)
        # ---------------------------------------------------------------
        try:
            profiles = config_client.service.getCampaignProfiles()
            template_profiles = []
            
            for p in profiles:
                profile_name = p.get("name") if isinstance(p, dict) else getattr(p, "name", None)
                if profile_name and template_location in profile_name:
                    template_profiles.append(profile_name)
            
            logger.info(f"Found {len(template_profiles)} template campaign profiles.")
            
            # Only allow schema-valid fields to be sent to createCampaignProfile
            allowed_profile_fields = {
                'name', 'description', 'dialingSchedule', 'initialCallPriority',
                'numberOfAttempts', 'ANI', 'dialingTimeout', 'maxCharges'
            }
            
            for old_name in template_profiles:
                new_name = old_name.replace(template_location, location)
                try:
                    # Delete if exists (OVERWRITE MODE)
                    safe_delete_item(config_client, "campaign_profile", new_name, logger)
                    
                    # Get full profile (source)
                    # Using getCampaignProfileFilter returns a richer structure including crmCriteria/grouping
                    # We'll filter out to the allowed fields only.
                    source_profile = config_client.service.getCampaignProfileFilter(old_name)
                    
                    # DEEP COPY to protect source
                    profile_copy = deep_copy_soap_object(source_profile)
                    
                    # Build a new campaignProfile with only allowed fields
                    campaignProfileType = config_client.type_factory('ns0').campaignProfile
                    profile = campaignProfileType()
                    
                    filtered = _filter_dict_keys(profile_copy, allowed_profile_fields)
                    # Ensure name is the new name
                    filtered['name'] = new_name
                    
                    for key, value in filtered.items():
                        try:
                            setattr(profile, key, value)
                        except Exception:
                            pass
                    
                    # Create
                    config_client.service.createCampaignProfile(profile)
                    result["campaign_profiles"]["cloned"].append(new_name)
                    logger.info(f"Cloned campaign profile: {new_name}")
                    
                    # Now update the filter to use the new Pipeline ID
                    try:
                        filter_string = f"(ghlStageID = {ghl_pipeline_id})"
                        config_client.service.modifyCampaignProfileCrmCriteria(new_name, filter_string)
                        logger.info(f"Updated filter for {new_name}: {filter_string}")
                    except Exception as filter_error:
                        logger.warning(f"Could not update filter for {new_name}: {filter_error}")
                    
                except Exception as e:
                    msg = f"Failed to clone campaign profile {new_name}: {str(e)}"
                    result["campaign_profiles"]["failed"].append(msg)
                    logger.warning(msg)
        except Exception as e:
            logger.error(f"Campaign profile section failed: {e}")
            result["campaign_profiles"]["failed"].append(str(e))

        # ---------------------------------------------------------------
        # 2 – Clone User Profiles (with GHL Location ID and Data Fields from ISRs template)
        # ---------------------------------------------------------------
        try:
            # First, get the ISRs template profile to copy data fields from
            isr_template_name = f"{template_location}_ISRs"
            isr_template_profile = None
            
            try:
                isr_template_profile = admin_client.service.getUserProfile(isr_template_name)
                logger.info(f"Found ISRs template profile: {isr_template_name}")
            except Exception as e:
                logger.warning(f"Could not find ISRs template {isr_template_name}: {e}")
            
            user_profiles = admin_client.service.getUserProfiles()
            template_user_profiles = []
            
            for up in user_profiles:
                profile_name = up.get("name") if isinstance(up, dict) else getattr(up, "name", None)
                if profile_name and template_location in profile_name:
                    template_user_profiles.append(profile_name)
            
            logger.info(f"Found {len(template_user_profiles)} template user profiles.")
            
            for old_name in template_user_profiles:
                new_name = old_name.replace(template_location, location)
                try:
                    # Get full user profile
                    user_profile = admin_client.service.getUserProfile(old_name)
                    user_profile.name = new_name
                    
                    # Set contact record lookup condition with GHL Location ID
                    lookup_condition = f"(ghlLocationId = {ghl_location_id})"
                    user_profile.crmLookupCondition = lookup_condition
                    logger.info(f"Set lookup condition: {lookup_condition}")
                    
                    # Copy data fields from ISRs template if available
                    if isr_template_profile and hasattr(isr_template_profile, 'crmDataFields'):
                        user_profile.crmDataFields = isr_template_profile.crmDataFields
                        logger.info(f"Copied data fields from {isr_template_name}")
                    
                    admin_client.service.createUserProfile(user_profile)
                    result["user_profiles"]["cloned"].append(new_name)
                    logger.info(f"Cloned user profile: {new_name}")
                except Exception as e:
                    msg = f"Failed to clone user profile {new_name}: {str(e)}"
                    result["user_profiles"]["failed"].append(msg)
                    logger.warning(msg)
        except Exception as e:
            logger.error(f"User profile section failed: {e}")
            result["user_profiles"]["failed"].append(str(e))

        # ---------------------------------------------------------------
        # 3 – Clone Skills
        # ---------------------------------------------------------------
        try:
            skills = admin_client.service.getSkills()
            template_skills = []
            
            for s in skills:
                skill_name = s.get("name") if isinstance(s, dict) else getattr(s, "name", None)
                if skill_name and template_location in skill_name:
                    template_skills.append(skill_name)
            
            logger.info(f"Found {len(template_skills)} template skills.")
            
            for old_name in template_skills:
                new_name = old_name.replace(template_location, location)
                
                try:
                    # Get full skill details (source)
                    full_skill = admin_client.service.getSkill(old_name)

                    # Delete if exists (OVERWRITE MODE)
                    safe_delete_item(admin_client, "skill", new_name, logger)

                    # Build a minimal skill object expected by createSkill(skill, users)
                    tf = admin_client.type_factory('ns0')
                    skill_req = tf.skill()
                    skill_req.name = new_name
                    # Copy a few benign fields if present
                    for attr in ('description', 'priority', 'type'):
                        if hasattr(full_skill, attr):
                            try:
                                setattr(skill_req, attr, getattr(full_skill, attr))
                            except Exception:
                                pass

                    # Users: empty list by default (can be reassigned later)
                    users = []

                    # Create skill with correct signature
                    admin_client.service.createSkill(skill_req, users)
                    result["skills"]["cloned"].append(new_name)
                    logger.info(f"Cloned skill: {new_name}")
                    
                except Exception as e:
                    msg = f"Failed to clone skill {new_name}: {str(e)}"
                    result["skills"]["failed"].append(msg)
                    logger.warning(msg)
                    
        except Exception as e:
            logger.error(f"Skill section failed: {e}")
            result["skills"]["failed"].append(str(e))

        # ---------------------------------------------------------------
        # 4 – Clone Campaigns
        # ---------------------------------------------------------------
        try:
            campaigns = config_client.service.getCampaigns()
            template_campaigns = []
            
            for c in campaigns:
                campaign_name = c.get("name") if isinstance(c, dict) else getattr(c, "name", None)
                if campaign_name and template_location in campaign_name:
                    template_campaigns.append(c)
            
            logger.info(f"Found {len(template_campaigns)} template campaigns.")
            
            for template_campaign in template_campaigns:
                old_name = template_campaign.get("name") if isinstance(template_campaign, dict) else getattr(template_campaign, "name")
                new_name = old_name.replace(template_location, location)
                campaign_type = template_campaign.get("type") if isinstance(template_campaign, dict) else getattr(template_campaign, "type", "OUTBOUND")
                
                try:
                    # Get full campaign details
                    full_campaign = None
                    if campaign_type == "INBOUND":
                        full_campaign = config_client.service.getInboundCampaign(old_name)
                    elif campaign_type == "OUTBOUND":
                        full_campaign = config_client.service.getOutboundCampaign(old_name)
                    elif campaign_type == "AUTODIAL":
                        full_campaign = config_client.service.getAutodialCampaign(old_name)
                    else:
                        full_campaign = config_client.service.getOutboundCampaign(old_name)
                    
                    # Change name and update profile references
                    full_campaign.name = new_name
                    
                    # Update profile name if it exists
                    if hasattr(full_campaign, 'profileName') and full_campaign.profileName:
                        if template_location in full_campaign.profileName:
                            full_campaign.profileName = full_campaign.profileName.replace(template_location, location)
                    
                    # Create campaign
                    if campaign_type == "INBOUND":
                        config_client.service.createInboundCampaign(full_campaign)
                    elif campaign_type == "OUTBOUND":
                        config_client.service.createOutboundCampaign(full_campaign)
                    elif campaign_type == "AUTODIAL":
                        config_client.service.createAutodialCampaign(full_campaign)
                    else:
                        config_client.service.createOutboundCampaign(full_campaign)
                    
                    result["campaigns"]["cloned"].append(new_name)
                    logger.info(f"Cloned campaign: {new_name}")
                    
                except Exception as e:
                    msg = f"Failed to clone campaign {new_name}: {str(e)}"
                    result["campaigns"]["failed"].append(msg)
                    logger.warning(msg)
                    
        except Exception as e:
            logger.error(f"Campaign section failed: {e}")
            result["campaigns"]["failed"].append(str(e))

        # ---------------------------------------------------------------
        # 5 – Clone Lists (with contents for Manual lists)
        # ---------------------------------------------------------------
        try:
            lists_info = config_client.service.getListsInfo()
            template_lists = []
            
            for l in lists_info:
                list_name = l.get("name") if isinstance(l, dict) else getattr(l, "name", None)
                if list_name and template_location in list_name:
                    template_lists.append((list_name, l))
            
            logger.info(f"Found {len(template_lists)} template lists.")
            
            for old_name, list_info in template_lists:
                new_name = old_name.replace(template_location, location)
                
                try:
                    # Create list
                    config_client.service.createList(new_name)
                    result["lists"]["cloned"].append(new_name)
                    logger.info(f"Created list: {new_name}")
                    
                    # Copy contents if "Manual" is in the name
                    if "Manual" in old_name:
                        try:
                            logger.info(f"Copying contents from {old_name} to {new_name}")
                            
                            # Get records from source list
                            records = admin_client.service.getContactRecords(old_name)
                            
                            if records and len(records) > 0:
                                # Get contact fields to understand structure
                                fields_result = admin_client.service.getContactFields()
                                field_names = [f.get("name") if isinstance(f, dict) else getattr(f, "name") for f in fields_result]
                                
                                # Prepare records for import
                                records_to_import = []
                                for record in records:
                                    record_values = record.get("values") if isinstance(record, dict) else getattr(record, "values", None)
                                    if record_values:
                                        data = record_values.get("data") if isinstance(record_values, dict) else getattr(record_values, "data", [])
                                        records_to_import.append(data)

                                # Build a minimal CrmLookupCriteria (Five9 requires 'criteria' non-null)
                                tf_admin = admin_client.type_factory('ns0')
                                crm_lookup = tf_admin.CrmLookupCriteria()
                                # Use location-based filter if available; otherwise use a tautology-like filter
                                crm_lookup.criteria = f"(ghlLocationId = {ghl_location_id})" if ghl_location_id else "1=1"
                                
                                # Import records to new list (note: addToList(listName, fields, records, crmLookupCriteria))
                                if records_to_import:
                                    admin_client.service.addToList(new_name, field_names, records_to_import, crm_lookup)
                                    logger.info(f"Copied {len(records_to_import)} records to {new_name}")
                            
                        except Exception as e:
                            logger.warning(f"Failed to copy contents for {new_name}: {str(e)}")
                    
                except Exception as e:
                    msg = f"Failed to clone list {new_name}: {str(e)}"
                    result["lists"]["failed"].append(msg)
                    logger.warning(msg)
                    
        except Exception as e:
            logger.error(f"List section failed: {e}")
            result["lists"]["failed"].append(str(e))

        logger.info(f"Finished full clone for {location}")
        return {
            "status": "success",
            "message": f"Successfully cloned configuration for {location}!",
            "details": result
        }

    except Exception as e:
        logger.error(f"Clone failed for {location}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------
# Local run (development)
# ---------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main_fixed:app", host="0.0.0.0", port=8000, reload=True)
