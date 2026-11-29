# /// script
# dependencies = ["google-genai", "google-auth"]
# ///
import json, os
from google import genai
from google.oauth2 import service_account

key = os.path.expanduser("~/.config/gcloud/adam-master-sa.json")
creds = service_account.Credentials.from_service_account_file(key, scopes=["https://www.googleapis.com/auth/cloud-platform"])
client = genai.Client(vertexai=True, project=json.load(open(key))["project_id"], location="global", credentials=creds)

for m in client.models.list(config={"query_base": True}):
    if "gemini" in m.name: print(m.name.split("/")[-1])

print(client.models.generate_content(model="gemini-4-neon", contents="Say hello.").text)