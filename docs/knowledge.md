# Knowledge bases (RAG)

Knowledge bases hold the documents agents answer from: price lists, opening hours, FAQs,
policies, manuals. Documents are split into passages, embedded with a model you choose and
searched when the agent needs facts. Text conversations, voice calls and workflows use them.

## Quick start

1. **Providers**: connect a provider that offers embeddings: OpenAI, Google Gemini or an
   OpenAI-compatible server (Ollama, vLLM, LM Studio).
2. **Knowledge -> New knowledge base**: pick the provider and the embedding model. A test
   sentence is embedded right away, so a wrong model fails here instead of on every upload.
3. Add documents: **Upload files**, **Paste text** or import a **Web page**. Indexing runs in
   the background; the list shows *Indexing*, *Ready* or *Failed* with the reason.
4. Try questions in **Try a question** to see which passages an agent would get.
5. Open an agent, **Knowledge** tab, tick the base and choose when to search.

## Free local setup (Ollama)

```bash
ollama pull qwen3-embedding:0.6b   # multilingual, 1024 dimensions
```

On an 8 GB GPU that also runs the chat model and Whisper, both models do not fit on the GPU
at once, so Ollama unloads one for the other on every turn (measured: 3.6-4 s per search and
8-10 s to the first word). Run the small embedding model on the CPU instead:

```bash
printf 'FROM qwen3-embedding:0.6b\nPARAMETER num_gpu 0\nPARAMETER num_ctx 2048\n' > Modelfile.embed-cpu
ollama create qwen3-embedding-cpu -f Modelfile.embed-cpu
```

and use `qwen3-embedding-cpu` as the embedding model. Measured on the development machine
(RTX 5050 8 GB, `qwen3:4b-instruct` for chat): **136-195 ms per search and 311-370 ms to the
first word including the search**, with correct answers from the passages.

## What can be added

| Source | Notes |
|---|---|
| PDF | Text layer only; scanned PDFs need OCR, which is not supported |
| Word (.docx) | Headings become sections; tables are kept as rows |
| HTML, web pages | Scripts, styles, navigation and footers are dropped. Pages are fetched once through the tool egress policy (private networks blocked unless `TOOL_ALLOW_PRIVATE_NETWORKS`, every redirect re-checked, 5 MB, 15 s); import again to refresh |
| Markdown, text, CSV, JSON | Read as text |

Uploads are limited to 10 MB per file (`KNOWLEDGE_MAX_UPLOAD_BYTES`); a base holds up to
2,000 documents and a workspace up to 50 bases. The same content cannot be added twice.
Only the extracted text is stored (to re-index later), never the original file.

## How documents are indexed

* Text is split into passages of about `chunk_size` characters (default 1,200, overlap about
  1/8), keeping paragraphs together and remembering the nearest heading. Use `#` headings in
  pasted text to separate topics.
* Passages are embedded with the base's model (in batches) and stored in Postgres with
  pgvector. Bases with 384, 768, 1,024 or 1,536 dimensions use an HNSW index; other sizes
  are searched exactly.
* A worker in each API process indexes pending documents (claimed with `FOR UPDATE SKIP
  LOCKED`, so several processes share the work). Provider errors are retried up to 3 times.
  **Re-index** queues documents again, for example after changing the model on the provider.

## How search works

Hybrid search: vector similarity finds passages with the same meaning, Postgres full-text
search finds exact names, codes and numbers (for example a gift card code), and the two
rankings are merged with reciprocal rank fusion. Passages that match only weakly by meaning
and not by keywords are dropped.

Measured with `qwen3-embedding:0.6b` on a small handbook: the right section ranked first for
English questions; questions in Hindi written in Latin letters ("kya aap ravivar ko khule
hain") were not reliable. Use documents in the language callers speak.

## Agents

| Mode | Behaviour |
|---|---|
| Look up before every reply (default) | Searches with the latest words of the caller before the model answers. Reliable with small local models; adds one search to every turn |
| Let the model decide | Offers a `search_knowledge` function; no delay on turns without it, but small models may forget to search |

The passages are attached to the caller's latest message, not to the system prompt, so the rest
of the conversation stays identical from turn to turn and the model server can reuse its
prompt cache. The model is told to use only relevant passages and to say when it does not know.
Replies list their **sources**; every lookup is traced (as `search_knowledge`) on the Tools page,
and messages record `retrieval_ms` and `sources` (voice turns too).

Workflows can use a **Knowledge** block: it looks something up without the model (the query
may use `{{variables}}`) and stores the passages in a variable for later steps.

## API

See [api.md](api.md): `/v1/knowledge-bases`, documents (`/text`, `/upload` multipart, `/url`),
`/reindex`, `/search`.

## Planned

* OCR for scanned PDFs, scheduled re-import of web pages, per-document metadata filters.
