import { readFile } from "node:fs/promises";
import { join } from "node:path";

const articleIdPattern = /^[1-9][0-9]*$/;
const filenamePattern = /^article-([1-9][0-9]*)(?:-[0-9a-f]{64})?\.md$/;
const helpCenter = "https://support.optisigns.com";

function urlArticleId(value) {
  if (typeof value !== "string") return null;
  try {
    const url = new URL(value);
    if (url.origin !== helpCenter || url.username || url.password || url.search || url.hash) return null;
    return url.pathname.match(/^\/hc\/en-us\/articles\/([1-9][0-9]*)(?:-[^/]+)?\/?$/)?.[1] ?? null;
  } catch {
    return null;
  }
}

async function readOptional(path) {
  try {
    return await readFile(path, "utf8");
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
    return null;
  }
}

export async function createSourceLookup({ projectRoot, store, fetchSource = fetch }) {
  const pipeline = join(projectRoot, "pipeline");
  const documents = new Map();
  for (const filename of ["state.json", "sync-state.json"]) {
    const contents = await readOptional(join(pipeline, ".gemini-upload", filename));
    if (contents === null) continue;
    const mapping = JSON.parse(contents);
    if (mapping.store !== store) continue;
    for (const [id, record] of Object.entries(mapping.articles ?? {})) {
      if (articleIdPattern.test(id) && record.document?.startsWith(`${store}/documents/`)) {
        documents.set(record.document, id);
      }
    }
  }

  async function resolveArticle(id) {
    const file = await readOptional(join(pipeline, "articles", `article-${id}.md`));
    const localTitle = file?.match(/^# (.+)$/m)?.[1];
    const localUrl = file?.match(/^Article URL: (\S+)$/m)?.[1];
    if (localTitle && urlArticleId(localUrl) === id) return { title: localTitle, url: localUrl };

    // Pilot and later articles may exist in the store without a retained local Markdown copy.
    try {
      const response = await fetchSource(`${helpCenter}/api/v2/help_center/en-us/articles/${id}.json`, {
        signal: AbortSignal.timeout(4_000),
        redirect: "error",
      });
      if (!response.ok) return null;
      const { article } = await response.json();
      if (String(article?.id) === id && typeof article.title === "string" &&
          article.title.trim() && urlArticleId(article.html_url) === id) {
        return { title: article.title.trim(), url: article.html_url };
      }
    } catch {
      // A source that cannot be validated is omitted from citations.
    }
    return null;
  }

  return {
    identify(context) {
      if (!context || (context.fileSearchStore && context.fileSearchStore !== store)) return null;
      const ids = new Set();
      for (const reference of [context.documentName, context.uri]) {
        const id = documents.get(reference) ?? urlArticleId(reference);
        if (id) ids.add(id);
      }
      const fileId = context.title?.match(filenamePattern)?.[1];
      if (fileId) ids.add(fileId);
      for (const item of context.customMetadata ?? []) {
        if (item.key === "article_id" && typeof item.stringValue === "string" &&
            articleIdPattern.test(item.stringValue)) ids.add(item.stringValue);
      }
      return ids.size === 1 ? ids.values().next().value : null;
    },
    resolveArticle,
  };
}

export async function extractCitations(metadata, lookup) {
  const selected = new Set((metadata?.groundingSupports ?? []).flatMap(
    (support) => support.groundingChunkIndices ?? [],
  ));
  const ids = new Set();
  const citations = [];
  for (const index of selected) {
    if (!Number.isInteger(index) || index < 0) continue;
    const id = lookup.identify(metadata.groundingChunks?.[index]?.retrievedContext);
    if (!id || ids.has(id)) continue;
    ids.add(id);
    const citation = await lookup.resolveArticle(id);
    if (citation) citations.push(citation);
    if (ids.size === 3) break;
  }
  return citations;
}
