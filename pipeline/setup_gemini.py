import logging
import os
import re
from pathlib import Path

from dotenv import load_dotenv, set_key
from google import genai
from google.genai import errors, types
from httpx2 import RequestError


ENV_PATH = Path(__file__).resolve().parents[1] / ".env"
API_VERSION = "v1beta"
STORE_DISPLAY_NAME = "doc-sync-knowledge-base"
STORE_ENV_VAR = "GEMINI_FILE_SEARCH_STORE"
logger = logging.getLogger(__name__)


class SetupError(RuntimeError):
    """The Gemini configuration requires attention before setup can proceed."""


def _store_name(value: str | None) -> str:
    if not value or not re.fullmatch(r"fileSearchStores/[a-z0-9-]+", value):
        raise SetupError(f"Expected a resource name like fileSearchStores/<id> for {STORE_ENV_VAR}.")
    return value


def get_or_create_store(client: genai.Client, configured_name: str) -> types.FileSearchStore:
    if configured_name:
        name = _store_name(configured_name)
        store = client.file_search_stores.get(name=name)
        logger.info("Verified configured File Search store.")
        return store

    matching = [
        store
        for store in client.file_search_stores.list()
        if store.display_name == STORE_DISPLAY_NAME
    ]
    if len(matching) > 1:
        names = ", ".join(_store_name(store.name) for store in matching)
        raise SetupError(f"Several stores have the expected display name. Choose {STORE_ENV_VAR} from: {names}")
    if matching:
        name = _store_name(matching[0].name)
        logger.info("Reusing File Search store found by display name.")
    else:
        created = client.file_search_stores.create(config={"display_name": STORE_DISPLAY_NAME})
        name = _store_name(created.name)
        logger.info("Created empty File Search store: %s", name)

    return client.file_search_stores.get(name=name)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    # SDK transport logs may contain request metadata. Use the sanitized messages below.
    for transport_logger in ("google.genai", "httpx2", "httpcore2"):
        logging.getLogger(transport_logger).setLevel(logging.CRITICAL)

    load_dotenv(ENV_PATH, override=False, interpolate=False)
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        logger.error("Set GEMINI_API_KEY in the root .env or environment before running setup.")
        return 1

    model = os.getenv("GEMINI_MODEL", "").strip()
    if not model:
        logger.error("Set GEMINI_MODEL in the root .env or environment before running setup.")
        return 1
    configured_name = os.getenv(STORE_ENV_VAR, "").strip()
    operation = "retrieve model metadata"
    try:
        with genai.Client(
            api_key=api_key,
            vertexai=False,
            http_options=types.HttpOptions(
                api_version=API_VERSION,
                timeout=30_000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        ) as client:
            client.models.get(model=model)
            logger.info("Gemini authentication and model metadata verified (%s).", API_VERSION)
            operation = "verify or provision the File Search store"
            store = get_or_create_store(client, configured_name)
        name = _store_name(store.name)
        operation = "save the store name to the root .env"
        saved, _, _ = set_key(ENV_PATH, STORE_ENV_VAR, name, encoding="utf-8")
        if not saved:
            raise SetupError(f"Could not save {STORE_ENV_VAR} to the root .env.")
        logger.info("Verified store and saved %s=%s in the root .env.", STORE_ENV_VAR, name)
    except SetupError as error:
        logger.error("%s", error)
        return 1
    except errors.APIError as error:
        message = (error.message or "").casefold()
        if error.code == 402 or any(term in message for term in ("billing", "paid tier", "payment")):
            logger.error("Gemini reported a billing requirement while attempting to %s (HTTP %s).", operation, error.code)
        else:
            logger.error("Gemini could not %s (HTTP %s).", operation, error.code)
        return 1
    except (OSError, RequestError) as error:
        logger.error("Could not %s (%s).", operation, type(error).__name__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
