# docnalyze-rag

Turns Docnalyze's PDFs into searchable chunks with vectors. Only docnalyze-api calls it.

An upload queues a job in docnalyze-api, which calls `POST /ingest` and waits for the answer:

1. `download.py`: the PDF, from a short-lived Cloudinary link.
2. `extract.py`: headings, paragraphs, lists and tables, in reading order, with [Docling](https://docling-project.github.io/docling/)
   in a separate process, one PDF at a time. Forms keep what was typed and ticked. No OCR: a scanned PDF has no text.
3. `chunk.py`: chunks of up to 1,600 characters that never mix two sections. A long table is cut between rows, and
   every piece repeats its header.
4. `embed.py`: one vector per chunk, headings included, from Cloudflare Workers AI (`@cf/baai/bge-m3`).
5. `store.py`: replaces the file's chunks in Postgres, in one transaction. Next to the vector, the `words` column is for
   searching exact words.

There is no queue here: retries, delays and each file's status are kept in docnalyze-api (`App\Jobs\IngestFile`).

| Answer | Meaning | What docnalyze-api does |
|---|---|---|
| 200 | `indexed` or `no_text` | Saves the status |
| 409 | A newer version is already indexed | Nothing |
| 422 with `message` | The file, or some of its pages, cannot be read | Marks it failed |
| 503 | Something is down; `Retry-After` when another PDF is being read or the daily quota is used up | Tries again |

## Run it

Copy `.env.example` to `.env`, fill it in, start docnalyze-api's containers, then:

```bash
docker compose up -d --build
```

To index the files that already exist, in docnalyze-api: `docker compose exec app php artisan files:ingest`
(`--all` also indexes again the ones already done, for example after changing the chunk size).

Docling needs up to 2.5 GB of memory and 1 to 2.5 seconds per page on 4 cores. Reading a PDF may take 7 minutes
(`MAX_SECONDS`), so one with more than about 200 to 350 pages can be marked failed.

## Test it

The first time, download Docling's models (the Docker image downloads its own):

```bash
uv run docling-tools models download --output-dir models layout tableformer form_field_classifier
```

Then:

```bash
docker compose up -d postgres
uv run pytest
uv run ruff check . && uv run ruff format --check .
```
