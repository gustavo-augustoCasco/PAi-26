import os
import sys
from pathlib import Path

import requests
from dotenv import load_dotenv

# Load the key from a .env file next to this script (works no matter which folder you run it from).
# A real environment variable, if set, takes priority over the .env file.
load_dotenv(Path(__file__).with_name(".env"))

API_KEY = os.getenv("OPENROUTER_API_KEY")
if not API_KEY:
    sys.exit(
        "OPENROUTER_API_KEY not found.\n"
        "Copy .env.example to .env (in the same folder as this script) "
        "and paste your key from https://openrouter.ai/keys after the = sign."
    )
if not API_KEY.startswith("sk-or-"):
    sys.exit("OPENROUTER_API_KEY looks incomplete: it should start with 'sk-or-v1-'. Copy the whole key into .env.")

# Which model to use: set OPENROUTER_MODEL in .env (copy the ID from openrouter.ai/models).
MODEL = os.getenv("OPENROUTER_MODEL") or "cohere/transcribe-2-nano"

response = requests.post(
    "https://openrouter.ai/api/v1/responses",
    headers={
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
    },
    json={
        "model": MODEL,
        "input": "hello",
    },
)

if not response.ok:  # bad key, expired key, no credits... show OpenRouter's own explanation
    sys.exit(f"OpenRouter error {response.status_code}: {response.text}")
data = response.json()

# The answer text lives inside output -> message -> content -> output_text
for item in data["output"]:
    if item["type"] == "message":
        for part in item["content"]:
            if part["type"] == "output_text":
                print(part["text"])