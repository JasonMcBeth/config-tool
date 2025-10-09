from pathlib import Path

# Creating updated backend file main_five9_v12_fixed.py with dry_run feature and v12 schema fixes
main_five9_v12_fixed_code = r'''"""
Five9 Config Tool – Backend (v12, DRY-RUN SUPPORT + NAMESPACE FIXES)
-------------------------------------------------------------------
- Compatible with v12 Five9 Admin and Configuration Services
- Adds dry-run support (set payload["dry_run"] = true to simulate actions)
- Fixes type mismatches (uses campaignProfileInfo instead of campaignProfile)
- Prevents unmarshalling errors from unexpected elements
- Fully compatible with provided frontend (index.html, app.js)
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
# Logging setup
# ---------------------------------------------------------------------
logger = logging.getLogger("uvicorn")

# ---------------------------------------------------------------------
# FastAPI setup
# ---------------------------------------------------------------------
app = FastAPI(title="Five9 Config Tool Backend (v12 + DryRun)")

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
# Helper – build SOAP clients
# ---------------------------------------------------------------------
def get_five9_clients():
    if not FIVE9_USERNAME or not FIVE9_PASSWORD:
        raise HTTPException(status_code=500, detail="Missing FIVE9_USERNAME or FIVE9_PASSWORD env vars.")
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
# Helper – Deep copy SOAP object safely
# ---------------------------------------------------------------------
def deep_copy_soap_object(soap_object):
    try:
        return serialize_object(soap_object)
    except Exception:
        return copy.deepcopy(soap_object)

# ---------------------------------------------------------------------
# Helper – field filter
# ---------------------------------------------------------------------
def filter_allowed_fields(dct, allowed):
    return {k: v for k, v in dct.items() if k in allowed and v is not None}

# ---------------------------------------------------------------------
# Root route
# ---------------------------------------------------------------------
@app.get("/")
def root():
    return {"status": "Five9 Config Tool backend (v12) is running"}

# ---------------------------------------------------------------------
# Main configuration route
# ---------------------------------------------------------------------
@app.post("/api/configure")
def configure(payload: dict):
    dry_run = payload.get("dry_run", False)
    location = payload.get("location")
    ghl_location_id = payload.get("ghlLocationId")
    ghl_pipeline_id = payload.get("ghlPipelineId")
    tz = payload.get("timezone", "EST").upper()

    if not location:
        raise HTTPException(status_code=400, detail="Missing 'location' in payload.")

    template_location = {
        "PST": "Fullerton",
        "MST": "SLC",
        "CST": "Austin",
        "EST": "Detroit",
    }.get(tz, "Detroit")

    logger.info(f"Starting full clone for {location} (template: {template_location}) {'[DRY RUN]' if dry_run else ''}")
    logger.info(f"GHL Location ID: {ghl_location_id}, Pipeline ID: {ghl_pipeline_id}")

    admin_client, config_client = get_five9_clients()

    result = {
        "mode": "dry_run" if dry_run else "live",
        "location": location,
        "template_used": template_location,
        "campaign_profiles": {"cloned": [], "failed": []},
        "user_profiles": {"cloned": [], "failed": []},
        "skills": {"cloned": [], "failed": []},
        "campaigns": {"cloned": [], "failed": []},
        "lists": {"cloned": [], "failed": []},
    }

    try:
        # -----------------------------
        # Campaign Profiles
        # -----------------------------
        profiles = config_client.service.getCampaignProfiles()
        template_profiles = [
            getattr(p, "name", None) for p in profiles if getattr(p, "name", None) and template_location in p.name
        ]
        logger.info(f"Found {len(template_profiles)} template campaign profiles.")

        allowed_profile_fields = {
            "name", "description", "dialingSchedule", "initialCallPriority",
            "numberOfAttempts", "ANI", "dialingTimeout", "maxCharges"
        }

        for old_name in template_profiles:
            new_name = old_name.replace(template_location, location)
            try:
                if dry_run:
                    logger.info(f"[DRY RUN] Would clone campaign profile {old_name} -> {new_name}")
                    result["campaign_profiles"]["cloned"].append(new_name)
                    continue

                source_profile = config_client.service.getCampaignProfileFilter(old_name)
                profile_copy = deep_copy_soap_object(source_profile)
                filtered = filter_allowed_fields(profile_copy, allowed_profile_fields)

                factory = config_client.type_factory("ns0")
                profile = factory.campaignProfileInfo()
                filtered["name"] = new_name
                for key, value in filtered.items():
                    setattr(profile, key, value)

                config_client.service.createCampaignProfile(profile)
                logger.info(f"Cloned campaign profile: {new_name}")
                result["campaign_profiles"]["cloned"].append(new_name)

                try:
                    filter_string = f"(ghlStageID = {ghl_pipeline_id})"
                    config_client.service.modifyCampaignProfileCrmCriteria(new_name, filter_string)
                    logger.info(f"Updated filter for {new_name}: {filter_string}")
                except Exception as fe:
                    logger.warning(f"Could not update filter for {new_name}: {fe}")
            except Exception as e:
                logger.warning(f"Failed to clone campaign profile {new_name}: {e}")
                result["campaign_profiles"]["failed"].append(str(e))

        # -----------------------------
        # Skills
        # -----------------------------
        skills = admin_client.service.getSkills()
        template_skills = [
            getattr(s, "name", None) for s in skills if getattr(s, "name", None) and template_location in s.name
        ]
        logger.info(f"Found {len(template_skills)} template skills.")

        for old_name in template_skills:
            new_name = old_name.replace(template_location, location)
            try:
                if dry_run:
                    logger.info(f"[DRY RUN] Would clone skill {old_name} -> {new_name}")
                    result["skills"]["cloned"].append(new_name)
                    continue

                full_skill = admin_client.service.getSkill(old_name)
                tf = admin_client.type_factory("ns0")
                skill_req = tf.skill()
                skill_req.name = new_name
                for attr in ("description", "priority", "type"):
                    if hasattr(full_skill, attr):
                        setattr(skill_req, attr, getattr(full_skill, attr))
                admin_client.service.createSkill(skill_req, [])
                logger.info(f"Cloned skill: {new_name}")
                result["skills"]["cloned"].append(new_name)
            except Exception as e:
                result["skills"]["failed"].append(str(e))
                logger.warning(f"Failed to clone skill {new_name}: {e}")

        # -----------------------------
        # Lists
        # -----------------------------
        lists_info = config_client.service.getListsInfo()
        template_lists = [(getattr(l, "name", None), l) for l in lists_info if getattr(l, "name", None) and template_location in l.name]
        logger.info(f"Found {len(template_lists)} template lists.")

        for old_name, _ in template_lists:
            new_name = old_name.replace(template_location, location)
            try:
                if dry_run:
                    logger.info(f"[DRY RUN] Would create list {old_name} -> {new_name}")
                    result["lists"]["cloned"].append(new_name)
                    continue

                config_client.service.createList(new_name)
                logger.info(f"Created list: {new_name}")
                result["lists"]["cloned"].append(new_name)
            except Exception as e:
                result["lists"]["failed"].append(str(e))
                logger.warning(f"Failed to clone list {new_name}: {e}")

        logger.info(f"Finished full clone for {location} ({'DRY RUN' if dry_run else 'LIVE'})")
        return {"status": "success", "mode": "dry_run" if dry_run else "live", "details": result}

    except Exception as e:
        logger.error(f"Clone failed for {location}: {e}")
        raise HTTPException(status_code=500, detail=str(e))

# ---------------------------------------------------------------------
# Local run
# ---------------------------------------------------------------------
if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main_five9_v12_fixed:app", host="0.0.0.0", port=8000, reload=True)
'''

Path("/mnt/data/main_five9_v12_fixed.py").write_text(main_five9_v12_fixed_code)
print("Wrote /mnt/data/main_five9_v12_fixed.py")
