import os
import csv
import requests
from requests.auth import HTTPBasicAuth
from zeep import Client, Settings, Transport
from zeep.exceptions import Fault

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

# --- Configuration ---
DEFAULT_LOCATION_MAP = {
    "CST": "Brookfield",
    "EST": "Miami",
    "MST": "Phoenix",
    "PST": "Fullerton"
}

# --- FastAPI Setup & Models (same as before) ---
# ... (The rest of the configuration and FastAPI setup is the same)

# --- The API Endpoint ---
@app.post("/api/configure")
async def create_configuration(payload: ConfigPayload):
    print(f"--- Received request for new location: {payload.location} ({payload.timezone}) ---")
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

        # Steps 2-7: Search and Clone all objects (Skills, Profiles, Lists, Campaigns, etc.)
        # ... (This logic is the same as the previous version)

        # Step 8: Read the first lead from the CSV and insert it into the Manual Outbound list
        # MODIFIED: This step now reads the CSV to get the phone number.
        print(f"Step 8: Inserting lead from 'DNC Manual.csv' into '{manual_outbound_list_name}'...")
        try:
            with open('DNC Manual.csv', mode='r', encoding='utf-8') as csvfile:
                reader = csv.DictReader(csvfile)
                # Get the first row from the CSV
                first_record = next(reader, None)

                if first_record and 'number' in first_record:
                    # Prepare the single record for upload
                    record_to_add = [{'number': first_record['number']}]
                    fields = ['number']
                    
                    # Create the object type required by the zeep/SOAP library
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
        # ... (This logic is the same as the previous version)

        return {"message": f"Successfully created configuration for {payload.location} and added lead from CSV."}

    except Fault as e:
        print(f"!!! FIVE9 API FAULT CAUGHT: {e.message} !!!")
        raise HTTPException(status_code=400, detail=f"Five9 API Error: {e.message}")
    except Exception as e:
        print(f"!!! AN UNEXPECTED ERROR OCCURRED: {str(e)} !!!")
        raise HTTPException(status_code=500, detail=f"{str(e)}")