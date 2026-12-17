"""StaffOS Managed Agents -- Python client.

from staffos_managed import ManagedAgentsClient

client = ManagedAgentsClient("https://example.com/staffos/api/v1/managed", token)
session = client.create_session(agent_id, message="summarise yesterday's alerts")
for event in client.follow(session["id"]):
    print(event["type"], event.get("data"))
"""

from .client import ManagedAgentsClient, ManagedAgentsError

__all__ = ["ManagedAgentsClient", "ManagedAgentsError"]
__version__ = "0.1.0"
