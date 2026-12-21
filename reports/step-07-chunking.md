# Step 7 indexing counts

Gemini returned 31 active documents and confirmed a unique resource name for each article. The File Search Store, Document, and completed upload operation responses do not expose an indexed chunk count. Grounding chunks returned by a later query show retrieval for that query and cannot measure the entire index.

The 31 Markdown files total 388,251 UTF-8 bytes on disk. For each file, estimate input tokens as the character count divided by 3 to 5 and rounded up. With a 500-token chunk and 100-token overlap, estimate the chunk count as `1 + ceil(max(0, tokens - 500) / 400)` per file. Summing these values gives **203 to 329 estimated chunks** and approximately **94,717 to 158,985 token positions including overlap**. This is a sliding-window estimate. Gemini's tokenizer and chunk boundaries may differ.

At the published paid rate of USD 0.15 per million text tokens for the store's `gemini-embedding-001`, estimated indexing cost was USD 0.014208 to USD 0.023848. Actual charges were not verified.

- [Document API fields](https://aistudio.google.com/api-reference/file-search/documents)
- [File Search chunk configuration](https://ai.google.dev/gemini-api/docs/file-search#chunking-configuration)
- [Embedding pricing](https://ai.google.dev/gemini-api/docs/pricing#gemini-embedding)
