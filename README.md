# RepoMind

Give RepoMind a public GitHub repository and ask how it works in plain words. Every answer points to the files and lines it came from.

It reads Python, JavaScript, TypeScript and Java. The stack is FastAPI, LangChain, PostgreSQL with pgvector, tree-sitter and React.

## What it does

| View | What you get |
|---|---|
| **Overview** | Size, languages, outside packages, and a suggested reading order for newcomers |
| **Ask** | Streamed answers with numbered citations, next to the source lines. Follow-up questions and saved history |
| **Code** | File browser. Click a function to see what a change to it could break, and what it runs |
| **Map** | Interactive graph of which files import which. Pick a file to see everything a change could reach |
| **Health** | Riskiest functions to change, import cycles, and possibly unused functions |

Press <kbd>Ctrl K</kbd> in any repository to jump to a function, class or file.

## Run it

You only need [Docker Desktop](https://www.docker.com/products/docker-desktop).

**Windows:** double-click `start.cmd`. **Mac and Linux:** run `./start.sh`.

The script creates a database password, builds everything, and prints the address, normally <http://127.0.0.1:8000>. The first start takes several minutes. Later starts take seconds. To stop it, run `stop.cmd`, or on Mac and Linux `docker compose --profile full --profile local-ai stop`. Your data is kept.

Paste a GitHub address to begin. Reading code runs on your processor, so a repository the size of Flask takes a few minutes the first time.

### Choose what writes the answers

Search, the map and all code analysis work straight away, with no account. For written explanations, open **AI settings** and pick one:

| Option | Cost | What you need | Where your question goes |
|---|---|---|---|
| Local model (Ollama) | Free | Start with `.\start.cmd -LocalAI` or `./start.sh --local-ai`. About 5 GB of downloads | Stays on your computer |
| Google Gemini | Free tier with a daily limit | [A key from Google AI Studio](https://aistudio.google.com/apikey) | Google. Free-tier content may be used to improve its products |
| Groq | Free tier with a per-minute limit | [A key from the Groq console](https://console.groq.com/keys) | Groq |

The local model is small, so that it runs without a graphics card. Its explanations are basic, can be wrong and often lack citations. RepoMind says so under any answer that cites nothing. For dependable explanations, choose a hosted model. Providers change their limits, so check their sites.

Keys entered in the app are checked first, then stored unencrypted in the local database. They are never shown again. You can put them in `.env` instead (see `.env.example`), for example `GEMINI_API_KEY`.

### If something goes wrong

| Problem | Fix |
|---|---|
| A port is already in use | Set `REPOMIND_PORT` or `POSTGRES_PORT` in `.env` and start again |
| "Ollama isn't answering" | Start with the local AI option above |
| "Usage limit was reached" | Wait, or switch provider in AI settings |
| Anything else | `docker compose --profile full logs app` |

## How it works

**Indexing**

1. Shallow-clone the repository. Skip dependencies, build output, lock files, generated files and very large files.
2. Parse code with tree-sitter into functions, classes, imports and calls.
3. Resolve those into a graph, following re-exports, relative imports, inheritance and simple variable types. A call matched only by a unique method name is marked as a guess.
4. Split code along function boundaries, so each chunk keeps exact line numbers.
5. Embed the chunks locally and save everything in one transaction. Re-indexing reuses the embedding of every unchanged chunk.

**Answering**

1. Search by meaning (pgvector), by keyword (PostgreSQL full-text search) and by symbol names in the question. Merge the rankings with reciprocal rank fusion.
2. Add code that the best matches call, or that calls them.
3. Send the best numbered excerpts that fit the chosen model, and stream the answer.
4. Check that each citation refers to an excerpt that was retrieved. This catches invented references. It doesn't prove that the excerpt supports the claim, so the lines are shown beside the answer.

```
backend/app/
  api/routes.py          HTTP endpoints
  services/github.py     cloning and file selection
  services/parser.py     tree-sitter parsing
  services/graph.py      import, call and inheritance links
  services/chunker.py    structure-aware chunks
  services/embeddings.py local embedding model
  services/indexer.py    the indexing pipeline
  services/retrieval.py  hybrid search
  services/llm.py        AI providers and connection checks
  services/rag.py        prompts, streaming, citation checks
  services/insights.py   impact, call tracing, hotspots, cycles
frontend/src/            React dashboard
```

API documentation is at <http://127.0.0.1:8000/docs> while the app runs.

## Development

You need Python 3.12 or newer, Node 22 or newer, Git and Docker.

```powershell
copy .env.example .env          # then set a password
docker compose up -d            # the database only
cd backend
python -m venv venv
venv\Scripts\python -m pip install -r requirements-dev.txt
venv\Scripts\python -m pytest
venv\Scripts\python -m uvicorn app.main:app --port 8000 --reload
```

In a second terminal, run `npm install` and `npm run dev` in `frontend`, then open <http://localhost:5173>.

Tests use a separate `repomind_test` database and local stand-ins for the AI services, so they cost nothing. GitHub Actions runs them on every push.

## Limits

- Only public GitHub repositories, and at most 4,000 files each.
- Analysis is static. Calls made through reflection, dependency injection or callbacks can be missed.
- There are no user accounts. It only accepts connections from your own computer, and is not meant for a public server.

## Licence

[MIT](LICENSE)
