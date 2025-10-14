import requests
from requests.auth import HTTPBasicAuth
from zeep import Client
from zeep.transports import Transport
import logging
import traceback

# --- Logging Setup ---
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# --- Configuration ---
CONFIG_WSDL = "https://api.five9.com/wsadmin/AdminWebService?wsdl"
REST_BASE = "https://api.five9.com/appsvcs/rs/svc"

# --- SOAP Client Factory ---
def create_admin_client(username: str, password: str):
    try:
        session = requests.Session()
        session.auth = (username, password)
        transport = Transport(session=session, timeout=60)
        client = Client(wsdl=CONFIG_WSDL, transport=transport)
        logger.info("SOAP Admin client created successfully.")
        return client
    except Exception as e:
        logger.error(f"Failed to create SOAP client: {e}")
        raise

# --- Clone Campaign Dispositions ---
def clone_campaign_dispositions(admin_client, org_id: str, source_campaign_id: str, target_campaign_name: str):
    """
    Clone all dispositions (including custom parameters) from one campaign to another.
    Uses REST to pull configurations and SOAP to create + attach.

    Reference documentation:
    - Agent Supervisor REST API: GET /orgs/{orgId}/campaigns/{campaignId}/dispositions
    - Configuration Web Services: getDispositions, createDisposition, addDispositionsToCampaign, modifyDisposition
    """
    try:
        logger.info(f"Pulling dispositions from source campaign ID {source_campaign_id}...")

        # Step 1: REST - get all dispositions for source campaign
        rest_url = f"{REST_BASE}/orgs/{org_id}/campaigns/{source_campaign_id}/dispositions"
        auth = admin_client.transport.session.auth

        rest_resp = requests.get(
            rest_url,
            auth=HTTPBasicAuth(auth[0], auth[1]),
            headers={"Accept": "application/json"}
        )

        if rest_resp.status_code != 200:
            logger.error(f"Failed to fetch dispositions: {rest_resp.text}")
            return False

        source_dispos = rest_resp.json().get("dispositions", [])
        logger.info(f"Found {len(source_dispos)} dispositions in source campaign.")

        # Step 2: SOAP - get existing dispositions in the domain
        domain_dispos = {d.name: d for d in admin_client.service.getDispositions()}

        # Step 3: Create any missing dispositions
        for disp in source_dispos:
            name = disp["name"]
            if name not in domain_dispos:
                logger.info(f"Creating missing disposition: {name}")
                admin_client.service.createDisposition({
                    'name': name,
                    'description': disp.get('description', ''),
                    'active': disp.get('active', True),
                    'finalDisposition': disp.get('finalDisposition', False),
                    'recycle': disp.get('recycle', False)
                })

        # Step 4: Attach dispositions to target campaign
        disp_names = [d["name"] for d in source_dispos]
        if disp_names:
            logger.info(f"Attaching {len(disp_names)} dispositions to campaign '{target_campaign_name}'...")
            admin_client.service.addDispositionsToCampaign(
                campaignName=target_campaign_name,
                dispositions=disp_names
            )

        # Step 5: Update disposition parameters to match source configuration
        for disp in source_dispos:
            logger.info(f"Updating disposition settings for {disp['name']}")
            admin_client.service.modifyDisposition({
                'name': disp['name'],
                'description': disp.get('description', ''),
                'active': disp.get('active', True),
                'finalDisposition': disp.get('finalDisposition', False),
                'recycle': disp.get('recycle', False)
            })

        logger.info(f"Successfully cloned dispositions to campaign '{target_campaign_name}'.")
        return True

    except Exception as e:
        logger.error(f"Error cloning campaign dispositions: {e}")
        traceback.print_exc()
        return False

# --- Example Execution ---
if __name__ == "__main__":
    USERNAME = "admin@example.com"
    PASSWORD = "yourpassword"
    ORG_ID = "12345"
    SOURCE_CAMPAIGN_ID = "6789"
    TARGET_CAMPAIGN_NAME = "NewCampaign2025"

    admin_client = create_admin_client(USERNAME, PASSWORD)

    success = clone_campaign_dispositions(
        admin_client,
        org_id=ORG_ID,
        source_campaign_id=SOURCE_CAMPAIGN_ID,
        target_campaign_name=TARGET_CAMPAIGN_NAME
    )

    if success:
        logger.info("Dispositions successfully cloned.")
    else:
        logger.error("Failed to clone dispositions.")
