"""
Five9 WSDL Inspector
--------------------
This script will connect to your Five9 instance and list ALL available methods
from both AdminWebService and ConfigurationWebService WSDLs.

Run this to see the exact API signatures before making any assumptions!
"""

import os
import requests
from requests.auth import HTTPBasicAuth
from zeep import Client, Settings
from zeep.transports import Transport


FIVE9_USERNAME = os.getenv("FIVE9_USERNAME")
FIVE9_PASSWORD = os.getenv("FIVE9_PASSWORD")

ADMIN_WSDL  = "https://api.five9.com/wsadmin/v12/AdminWebService?wsdl"
CONFIG_WSDL = "https://api.five9.com/wsadmin/v12/ConfigurationWebService?wsdl"


def inspect_wsdl(wsdl_url, service_name):
    """Inspect a WSDL and print all available methods with their signatures."""
    
    print(f"\n{'='*80}")
    print(f"{service_name}")
    print(f"{'='*80}\n")
    
    try:
        session = requests.Session()
        session.auth = HTTPBasicAuth(FIVE9_USERNAME, FIVE9_PASSWORD)
        transport = Transport(session=session, timeout=60)
        settings = Settings(strict=False, xml_huge_tree=True)
        
        client = Client(wsdl=wsdl_url, settings=settings, transport=transport)
        
        # Print all service methods
        print("AVAILABLE METHODS:")
        print("-" * 80)
        
        for service in client.wsdl.services.values():
            for port in service.ports.values():
                operations = sorted(port.binding._operations.keys())
                
                for op_name in operations:
                    operation = port.binding.get(op_name)
                    
                    # Get input parameters
                    input_sig = operation.input.signature()
                    
                    print(f"\n{op_name}")
                    print(f"  Input:  {input_sig}")
                    
                    # Get output type
                    if operation.output.body:
                        output_type = operation.output.body.type
                        print(f"  Output: {output_type}")
        
        print("\n" + "="*80)
        print(f"Total methods in {service_name}: {len(operations)}")
        print("="*80)
        
        # Print all types for reference
        print(f"\n\nAVAILABLE TYPES in {service_name}:")
        print("-" * 80)
        
        type_names = sorted([t.name for t in client.wsdl.types.types if hasattr(t, 'name')])
        for type_name in type_names:
            print(f"  - {type_name}")
        
        return client
        
    except Exception as e:
        print(f"ERROR inspecting {service_name}: {e}")
        return None


def search_methods(client, search_term):
    """Search for methods containing a specific term."""
    print(f"\n\nSearching for methods containing '{search_term}':")
    print("-" * 80)
    
    for service in client.wsdl.services.values():
        for port in service.ports.values():
            operations = port.binding._operations.keys()
            
            matching = [op for op in operations if search_term.lower() in op.lower()]
            
            for op_name in sorted(matching):
                operation = port.binding.get(op_name)
                input_sig = operation.input.signature()
                print(f"\n{op_name}({input_sig})")


if __name__ == "__main__":
    if not FIVE9_USERNAME or not FIVE9_PASSWORD:
        print("ERROR: Set FIVE9_USERNAME and FIVE9_PASSWORD environment variables")
        exit(1)
    
    print("Inspecting Five9 WSDL files...")
    print("This may take a minute...\n")
    
    # Inspect Admin Web Service
    admin_client = inspect_wsdl(ADMIN_WSDL, "AdminWebService")
    
    # Inspect Configuration Web Service  
    config_client = inspect_wsdl(CONFIG_WSDL, "ConfigurationWebService")
    
    # Search for specific campaign-related methods
    if config_client:
        search_methods(config_client, "campaign")
        search_methods(config_client, "profile")
        search_methods(config_client, "disposition")
    
    if admin_client:
        search_methods(admin_client, "skill")
        search_methods(admin_client, "user")
    
    print("\n\n✓ Inspection complete!")
    print("\nNow you know EXACTLY what methods are available!")