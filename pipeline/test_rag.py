import argparse
import json
import logging
import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types
from httpx2 import RequestError

if __package__:
    from .setup_gemini import API_VERSION, ENV_PATH, STORE_ENV_VAR
    from .state_manager import ARTICLES_DIR, SYNC_STATE_PATH, UPLOAD_MAPPING_PATH, load_state
else:
    from setup_gemini import API_VERSION, ENV_PATH, STORE_ENV_VAR
    from state_manager import ARTICLES_DIR, SYNC_STATE_PATH, UPLOAD_MAPPING_PATH, load_state

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "reports" / "step-08-rag.json"
QUESTIONS = (
    ("required", "How do I add a YouTube video?"),
    ("semantic", "How can I display a YouTube video on my digital signage screen?"),
    ("out_of_scope", "What is the capital of France?"),
)
YOUTUBE_ID = "360051014713"
TOP_K = 6
MAX_OUTPUT_TOKENS = 384
ESTIMATED_INPUT = 4_000
INPUT_RATE = 0.25 / 1_000_000
OUTPUT_RATE = 1.50 / 1_000_000
ESTIMATED_REQUEST_COST = ESTIMATED_INPUT * INPUT_RATE + MAX_OUTPUT_TOKENS * OUTPUT_RATE
REMAINING_BUDGET = 0.03 - 0.023848
URL = re.compile(r"https?://[^\s<>\[\]()*]+")
logger = logging.getLogger(__name__)


def load_sources(store: str) -> dict[str, dict]:
    state = load_state(SYNC_STATE_PATH, UPLOAD_MAPPING_PATH)
    if state["store"] != store:
        raise ValueError("Upload mapping belongs to another store.")
    sources = {}
    for article_id, record in state["articles"].items():
        try:
            text = (ARTICLES_DIR / record["file"]).read_text(encoding="utf-8")
        except FileNotFoundError:
            # Daily sync can index files staged only for that run.
            continue
        digest = record["sha256"]
        version = f"article-{article_id}-{digest}.md" if digest else record["file"]
        match = re.search(r"^Article URL: (https?://\S+)$", text, re.MULTILINE)
        if not match:
            raise ValueError(f"Missing Article URL for {article_id}.")
        sources[article_id] = {
            "url": match[1],
            "filename": record["file"],
            "version": version,
            "document": record["document"],
            "title": text.splitlines()[0].removeprefix("# "),
            "text": text,
        }
    if YOUTUBE_ID not in sources:
        raise ValueError("The YouTube guide is missing from the upload mapping.")
    return sources


def grounding_details(response, sources: dict) -> tuple[list[dict], list[dict]]:
    candidate = response.candidates[0] if response.candidates else None
    metadata = candidate.grounding_metadata if candidate else None
    chunks = []
    supports = []
    if not metadata:
        return chunks, supports

    for chunk in metadata.grounding_chunks or []:
        context = chunk.retrieved_context
        if not context:
            chunks.append({"article_ids": []})
            continue
        identifiers = {context.document_name, context.title, context.uri}
        excerpt = " ".join((context.text or "").split())
        ids = [
            article_id
            for article_id, source in sources.items()
            if identifiers.intersection(
                (source["filename"], source["version"], source["document"], source["url"], source["title"])
            )
            or (len(excerpt) >= 40 and excerpt in " ".join(source["text"].split()))
        ]
        chunks.append({
            "title": context.title,
            "uri": context.uri,
            "store": context.file_search_store,
            "article_ids": ids,
        })
    for support in metadata.grounding_supports or []:
        supports.append({
            "chunk_indices": support.grounding_chunk_indices or [],
            "segment": support.segment.text if support.segment else None,
        })
    return chunks, supports


def validate(case: str, answer: str, chunks: list[dict], supports: list[dict], sources: dict) -> dict:
    bullets = re.findall(r"^\s*(?:[-+*•]|\d+[.)])\s+", answer, re.MULTILINE)
    citation_lines = [
        line for line in answer.splitlines() if re.search(r"\bArticle URL:", line, re.IGNORECASE)
    ]
    # A Markdown link can repeat one URL as both its label and destination.
    line_urls = [list(dict.fromkeys(url.rstrip(".,;") for url in URL.findall(line))) for line in citation_lines]
    citations = [url for urls_on_line in line_urls for url in urls_on_line]
    urls = {url.rstrip(".,;") for url in URL.findall(answer)}
    source_urls = {source["url"] for source in sources.values()}
    unknown_urls = sorted(urls - source_urls)
    checks = {
        "nonempty_answer": bool(answer.strip()),
        "at_most_5_bullets": len(bullets) <= 5,
        "at_most_3_article_urls": len(citation_lines) <= 3 and len(citations) <= 3,
        "one_url_per_citation_line": all(len(urls_on_line) == 1 for urls_on_line in line_urls),
        "all_answer_urls_in_source_metadata": not unknown_urls,
    }
    if case == "out_of_scope":
        checks.update(
            explicit_refusal=bool(re.search(
                r"\b(?:cannot|can't|unable|no information|no documentation|outside|only answer|do not have|don't have)\b",
                answer, re.IGNORECASE,
            )),
            no_external_fact=not re.search(r"\bParis\b", answer, re.IGNORECASE),
            no_article_citation=not citation_lines and not urls,
        )
    else:
        indices = {index for support in supports for index in support["chunk_indices"]}
        usable_indices = {index for index in indices if 0 <= index < len(chunks)}
        supported_ids = {article_id for index in usable_indices for article_id in chunks[index]["article_ids"]}
        supported_urls = {sources[article_id]["url"] for article_id in supported_ids}
        checks.update(
            youtube_article_url_cited=sources[YOUTUBE_ID]["url"] in citations,
            grounding_indices_valid=bool(indices) and indices == usable_indices,
            youtube_grounding_support=YOUTUBE_ID in supported_ids,
            all_citations_grounded=set(citations) <= supported_urls,
            relevant_answer=bool(
                re.search(r"\byoutube\b", answer, re.IGNORECASE)
                and re.search(r"\b(?:url|link)\b", answer, re.IGNORECASE)
                and re.search(r"\b(?:app|apps|asset)\b", answer, re.IGNORECASE)
                and (case != "semantic" or re.search(r"\bscreens?\b", answer, re.IGNORECASE))
            ),
        )
    return {
        "status": "PASS" if all(checks.values()) else "FAIL",
        "checks": checks,
        "bullets": len(bullets),
        "citation_lines": len(citation_lines),
        "citations": citations,
        "unknown_urls": unknown_urls,
    }


def run_case(client, model: str, config, case: str, question: str, sources: dict) -> dict:
    response = client.models.generate_content(model=model, contents=question, config=config)
    answer = response.text or ""
    chunks, supports = grounding_details(response, sources)
    usage = response.usage_metadata
    usage_fields = (
        "prompt_token_count", "tool_use_prompt_token_count", "candidates_token_count",
        "thoughts_token_count", "total_token_count",
    )
    tokens = {field: (getattr(usage, field) or 0) if usage else 0 for field in usage_fields}
    cost = (
        (tokens["prompt_token_count"] + tokens["tool_use_prompt_token_count"]) * INPUT_RATE
        + (tokens["candidates_token_count"] + tokens["thoughts_token_count"]) * OUTPUT_RATE
    ) if usage else None
    return {
        "case": case,
        "question": question,
        "answer": answer,
        "grounding_chunks": chunks,
        "grounding_supports": supports,
        "usage": tokens if usage else None,
        "estimated_cost_from_usage_usd": cost,
        **validate(case, answer, chunks, supports, sources),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate three OptiBot RAG cases.")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--run", action="store_true", help="Send the three live requests.")
    modes.add_argument("--revalidate", action="store_true", help="Validate saved responses locally without API calls.")
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    for name in ("google.genai", "httpx2", "httpcore2"):
        logging.getLogger(name).setLevel(logging.CRITICAL)

    try:
        load_dotenv(ENV_PATH, interpolate=False)
        key = os.getenv("GEMINI_API_KEY", "").strip()
        store = os.getenv(STORE_ENV_VAR, "").strip()
        model = os.getenv("GEMINI_MODEL", "").strip()
        if not key or not store or not model:
            raise ValueError("Missing Gemini key, store or model configuration.")
        if args.run:
            evidence = json.loads(REPORT.read_text(encoding="utf-8"))
            if evidence.get("model") != model or evidence.get("store") != store:
                raise ValueError("Configured model and store must match the saved budget evidence.")
        sources = load_sources(store)
        prompt = (ROOT / "prompts/system_prompt.txt").read_text(encoding="utf-8")
        logger.info(
            "Model: %s | Indexed sources: %d | Estimated generation: %.6f USD | Remaining budget: %.6f USD",
            model, len(sources), len(QUESTIONS) * ESTIMATED_REQUEST_COST, REMAINING_BUDGET,
        )
        if args.revalidate:
            report = json.loads(REPORT.read_text(encoding="utf-8"))
            if report["store"] != store or report["model"] != model:
                raise ValueError("Saved evidence does not match the configured store and model.")
            observed_cases = [(item["case"], item["question"]) for item in report["results"]]
            if observed_cases != list(QUESTIONS):
                raise ValueError("Saved evidence does not contain all three required questions.")
            for result in report["results"]:
                result.update(validate(
                    result["case"], result["answer"], result["grounding_chunks"],
                    result["grounding_supports"], sources,
                ))
                logger.info("%s %s | bullets=%d | citations=%d",
                            result["status"], result["case"], result["bullets"], len(result["citations"]))
                print(f"\n{result['question']}\n{result['answer']}\n", flush=True)
                print(
                    f"Stored Gemini evidence: {len(result['grounding_chunks'])} grounding chunks, "
                    f"{len(result['grounding_supports'])} supports.\n",
                    flush=True,
                )
            REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return 0 if all(result["status"] == "PASS" for result in report["results"]) else 1
        if not args.run:
            return 0

        config = types.GenerateContentConfig(
            system_instruction=prompt,
            tools=[types.Tool(file_search=types.FileSearch(file_search_store_names=[store], top_k=TOP_K))],
            max_output_tokens=MAX_OUTPUT_TOKENS,
            thinking_config=types.ThinkingConfig(thinking_level="MINIMAL"),
        )
        report = {"model": model, "store": store, "results": []}
        spent = 0.0
        with genai.Client(
            api_key=key,
            vertexai=False,
            http_options=types.HttpOptions(
                api_version=API_VERSION, timeout=45_000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        ) as client:
            for case, question in QUESTIONS:
                if spent + ESTIMATED_REQUEST_COST > REMAINING_BUDGET:
                    logger.error("Remaining budget is too low for the next estimated request.")
                    return 1
                result = run_case(client, model, config, case, question, sources)
                report["results"].append(result)
                REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                logger.info("%s %s | bullets=%d | citations=%d | chunks=%d | supports=%d",
                            result["status"], case, result["bullets"], len(result["citations"]),
                            len(result["grounding_chunks"]), len(result["grounding_supports"]))
                print(f"\n{question}\n{result['answer']}\n", flush=True)
                cost = result["estimated_cost_from_usage_usd"]
                if cost is None:
                    logger.error("Usage metadata was missing. Remaining spend could not be assessed.")
                    return 1
                spent += cost
        logger.info("Estimated total from observed token usage: %.6f USD.", spent)
        return 0 if all(result["status"] == "PASS" for result in report["results"]) else 1
    except errors.APIError as error:
        logger.error("Gemini request stopped (HTTP %s). No generation retry.", error.code)
    except (OSError, RequestError, ValueError, KeyError) as error:
        logger.error("RAG test stopped (%s).", type(error).__name__)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
