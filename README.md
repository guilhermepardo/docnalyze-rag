# docnalyze-rag

Turns Docnalyze's PDFs into searchable chunks with vectors. Only docnalyze-api calls it.

An upload queues a job in docnalyze-api, which calls `POST /ingest` and waits for the answer:

1. `download.py`: the PDF, from a short-lived Cloudinary link.
2. `extract.py`: the text of each page, with pdfium in a separate process. No OCR.
3. `chunk.py`: semantic chunks of 300 to 1,600 characters. Every sentence gets a vector, and chunks end between the
   neighbouring sentences that are the least alike.
4. `embed.py`: one vector per chunk (and per sentence, for step 3), from Cloudflare Workers AI (`@cf/baai/bge-m3`).
5. `store.py`: replaces the file's chunks in Postgres, in one transaction.

There is no queue here: retries, delays and each file's status are kept in docnalyze-api (`App\Jobs\IngestFile`).

| Answer | Meaning | What docnalyze-api does |
|---|---|---|
| 200 | `indexed` or `no_text` | Saves the status |
| 409 | A newer version is already indexed | Nothing |
| 422 with `message` | The file cannot be indexed | Marks it failed |
| 503 | Something is down; `Retry-After` when the daily quota is used up | Tries again |

## Run it

Copy `.env.example` to `.env`, fill it in, start docnalyze-api's containers, then:

```bash
docker compose up -d --build
```

To index the files that already exist, in docnalyze-api: `docker compose exec app php artisan files:ingest`
(`--all` also indexes again the ones already done, for example after changing the chunk size).

## Test it

```bash
docker compose up -d postgres
uv run pytest
uv run ruff check . && uv run ruff format --check .
```
