import argparse
import json
import sys

import requests


ARTICLES_URL = "https://support.optisigns.com/api/v2/help_center/en-us/articles.json"


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect one public Zendesk article.")
    parser.add_argument("--pagination", choices=("cursor", "offset"), default="cursor")
    args = parser.parse_args()
    size_parameter = "page[size]" if args.pagination == "cursor" else "per_page"

    try:
        response = requests.get(
            ARTICLES_URL,
            params={size_parameter: 1},
            headers={"Accept": "application/json"},
            timeout=15,
            allow_redirects=False,
        )
        print(f"GET {response.url}")
        print(f"HTTP {response.status_code} {response.reason}")
        print(f"Content-Type: {response.headers.get('Content-Type')}")
        for header in ("X-Rate-Limit", "X-Rate-Limit-Remaining", "Retry-After"):
            if header in response.headers:
                print(f"{header}: {response.headers[header]}")
        print(f"Authorization sent: {'Authorization' in response.request.headers}")
        response.raise_for_status()
        if response.status_code != 200:
            print("Expected HTTP 200.", file=sys.stderr)
            return 1
        data = response.json()
    except requests.RequestException as error:
        print(f"Request failed: {error}", file=sys.stderr)
        return 1

    if not isinstance(data, dict) or not isinstance(data.get("articles"), list):
        print("Expected a JSON object with an articles list.", file=sys.stderr)
        return 1

    articles = data["articles"]
    pagination = {key: value for key, value in data.items() if key != "articles"}
    print(f"Top-level keys: {', '.join(data)}")
    print(f"Articles returned: {len(articles)}")
    print("Pagination:", json.dumps(pagination, indent=2))
    if not articles or not isinstance(articles[0], dict):
        print("No sample article object returned.", file=sys.stderr)
        return 1

    article = articles[0]
    fields = ("id", "title", "body", "html_url", "created_at", "updated_at")
    missing_fields = [field for field in fields if field not in article]
    if missing_fields:
        print(f"Missing article fields: {', '.join(missing_fields)}", file=sys.stderr)
        return 1

    sample = {field: article[field] for field in fields}
    if isinstance(sample["body"], str):
        sample["body"] = sample["body"][:160]
    print("Sample article (body limited to 160 characters):")
    print(json.dumps(sample, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
