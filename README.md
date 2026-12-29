# docnalyze-rag

Turns Docnalyze's PDFs into searchable chunks with vectors. Only docnalyze-api calls it.

docnalyze-api sends the ID of each upload to `POST /ingest`, which only adds it to a queue. A worker
(`app/worker.py`) takes one file at a time:

1. `api.py`: a short-lived Cloudinary link, asked from docnalyze-api.
2. `download.py`: the PDF.
3. `extract.py`: headings, paragraphs, lists and tables, in reading order, with [Docling](https://docling-project.github.io/docling/)
   in a separate process. Forms keep what was typed and ticked. No OCR: a scanned PDF has no text.
4. `chunk.py`: chunks of up to 1,600 characters that never mix two sections. A long table is cut between rows, and
   every piece repeats its header.
5. `embed.py`: one vector per chunk, headings included, from Cloudflare Workers AI (`@cf/baai/bge-m3`).
6. `store.py`: replaces the file's chunks in Postgres, in one transaction. Next to the vector, the `words` column is for
   searching exact words.
7. `api.py`: reports `indexed`, `no_text` or `failed` to docnalyze-api.

## The queue

It is kept by [RQ](https://python-rq.org) in docnalyze-api's `redis-queue`, and defined in `app/jobs.py`.

| What happens | What the worker does |
|---|---|
| The file cannot be read | Reports `failed`, with the reason |
| A temporary error, or the worker crashes | Tries again after 30 s, 2 min, 10 min, 30 min, then every 2 h. Reports `failed` after 10 attempts (about 11 h) |
| Workers AI's daily quota is used up | Drops the file, and every other until the quota resets |
| docnalyze-api does not give the link | Drops the file |
| docnalyze-api does not take the report | Repeats only the report, every 5 minutes for a day |
| The file was deleted | Drops it, and saves nothing |

A dropped file is still `pending` in docnalyze-api, whose `files:sync` sends it again every 5 minutes. Sending a file
that is already waiting changes nothing. `GET /files` lists the files that have chunks, for `files:sync` to delete the
ones that no longer exist.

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
docker compose up -d postgres  # And docnalyze-api's redis-queue.
uv run pytest
uv run ruff check . && uv run ruff format --check .
```
