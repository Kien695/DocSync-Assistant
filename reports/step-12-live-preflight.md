# Step 12 backend live integration preflight

Decision: stopped before starting the live backend or submitting any Gemini request. The approved estimated budget was USD 0.002.

The configured model is Gemini 3.1 Flash-Lite. The backend uses File Search with the existing store, topK 6, minimal thinking, no automatic retries and an output limit of 384 tokens.

Paid standard rates are USD 0.25 per million text input tokens and USD 1.50 per million output tokens. File Search embeddings at query time are free, and retrieved document tokens are charged as model input. This preflight does not include indexing because no documents would be uploaded.

| Scenario | Input tokens | Output tokens | Estimated USD |
|---|---:|---:|---:|
| Step 8 recorded run for the identical question (Python SDK) | 5,643 | 372 | 0.00196875 |
| Same observed input with the backend output limit | 5,643 | 384 | 0.00198675 |
| Planning case | 6,000 | 384 | 0.00207600 |
| Planning case with more File Search context | 8,000 | 384 | 0.00257600 |

The Step 8 input combines 77 prompt tokens and 5,566 tool-use prompt tokens. With 384 output tokens, the budget permits 5,696 input tokens, just 53 more than the recorded run. The backend does not have a documented way to cap total File Search tool-use prompt tokens at that value. The previous usage is a reference, not a quote for the new request.

No backend live response, HTTP status, response time, citation result or new token usage was produced. No API key was recorded.

- [Gemini 3.1 Flash-Lite pricing](https://aistudio.google.com/docs/models/gemini-3.1-flash-lite#pricing)
- [File Search pricing](https://aistudio.google.com/docs/file-search#pricing)
- [Recorded Step 8 evidence](step-08-rag.json)
