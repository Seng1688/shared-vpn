import json
import os
from http.client import HTTPException, HTTPSConnection
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit


def main():
    for name in ("AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_DEPLOYMENT", "AZURE_OPENAI_API_VERSION"):
        if not os.environ.get(name):
            raise SystemExit(f"Set {name} in .env.")

    endpoint = urlsplit(os.environ["AZURE_OPENAI_ENDPOINT"])
    if (
        endpoint.scheme != "https"
        or not endpoint.hostname
        or endpoint.username is not None
        or endpoint.path not in ("", "/")
        or endpoint.query
        or endpoint.fragment
    ):
        raise SystemExit("AZURE_OPENAI_ENDPOINT must be an HTTPS resource base URL.")

    api_key = Path("/run/secrets/azure_openai_api_key").read_text().strip()
    if not api_key:
        raise SystemExit("The Azure OpenAI API key is empty.")

    deployment = quote(os.environ["AZURE_OPENAI_DEPLOYMENT"], safe="")
    query = urlencode({"api-version": os.environ["AZURE_OPENAI_API_VERSION"]})
    path = f"/openai/deployments/{deployment}/chat/completions?{query}"
    body = json.dumps({
        "messages": [{"role": "user", "content": "Reply with exactly: Hello from Azure OpenAI!"}],
        "max_completion_tokens": 128,
    })
    connection = HTTPSConnection(endpoint.hostname, endpoint.port, timeout=30)
    try:
        connection.request(
            "POST", path, body,
            {"api-key": api_key, "Content-Type": "application/json"},
        )
        with connection.getresponse() as response:
            if response.status != 200:
                raise SystemExit(f"Azure OpenAI returned HTTP {response.status}.")
            reply = json.load(response)["choices"][0]["message"]["content"]
    except (HTTPException, OSError) as error:
        raise SystemExit(f"Azure OpenAI request failed: {type(error).__name__}.") from None
    finally:
        connection.close()

    if not reply:
        raise SystemExit("Azure OpenAI returned no text.")
    print(reply)


if __name__ == "__main__":
    main()
