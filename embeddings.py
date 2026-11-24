"""Text embeddings from any OpenAI-compatible `/embeddings` endpoint, used to suggest group colours (see palette.py) and
to recommend how to reorganise the groups (see regroup.py).

Anki-free and standard library only. One client covers OpenAI and Ollama (which serves the same API under
`http://localhost:11434/v1`), plus anything else that speaks it (LM Studio, llama.cpp, vLLM, Azure/OpenRouter-style
gateways...).

Nothing here runs on its own: embeddings are requested only when the user asks. What is sent is at most
`group_texts()` for colour suggestions (each group's name and a few of its words) and at most `entry_texts()` for
reorganising (every distinct word of the vocabulary, nothing else: no group names, no notes). The user is told which
before anything leaves the computer. "At most": a text this service and model already embedded is answered from
`EmbeddingCache` (a file on this computer) instead of being sent again, so only new or changed texts travel.
"""
import array
import contextlib
import ipaddress
import json
import os
import socket
import sqlite3
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

BATCH_SIZE = 128  # texts per request (OpenAI accepts up to 2048)
MAX_WORDS_PER_GROUP = 8  # sample words sent per group, besides its name
MAX_WORD_CHARS = 40
TIMEOUT_S = 60
# Reorganising embeds every word (hundreds of short texts). A large local model can take most of a minute for 128 of
# them, so those requests are small and may wait longer; the OpenAI endpoint is fast either way.
WORD_BATCH_SIZE = 32
WORD_TIMEOUT_S = 120
MAX_ENTRY_CHARS = 120  # a phrase ("fold in the egg whites") is kept whole, a pasted paragraph is not
CACHE_FILE = "embedding_cache.db"  # in user_files/: it holds the user's words, so it is git-ignored and never packaged
CACHE_MAX_BYTES = 128 * 1024 * 1024  # of vectors: past it the least recently used are dropped (4096 numbers = 16 KB)

PROVIDERS = {
    "openai": {"label": "OpenAI", "baseUrl": "https://api.openai.com/v1", "model": "text-embedding-3-small"},
    "ollama": {"label": "Ollama (local)", "baseUrl": "http://localhost:11434/v1", "model": "nomic-embed-text"},
    "custom": {"label": "Other (OpenAI-compatible)", "baseUrl": "", "model": ""},
}
DEFAULT_PROVIDER = "openai"


class EmbeddingError(Exception):
    """Something the user can act on: a bad URL, a rejected key, a model that is not installed... The message is safe
    to show (it never contains the API key)."""


def normalize_provider_settings(data, environ=None):
    """The provider settings as stored in settings.json, with the missing pieces filled in from the preset. An OpenAI
    key left empty is read from the OPENAI_API_KEY environment variable (Anki started from a terminal sees it)."""
    data = data if isinstance(data, dict) else {}
    provider = str(data.get("provider"))
    if provider not in PROVIDERS:
        provider = DEFAULT_PROVIDER
    preset = PROVIDERS[provider]
    settings = {
        "provider": provider,
        "baseUrl": str(data.get("baseUrl") or preset["baseUrl"]).strip(),
        "model": str(data.get("model") or preset["model"]).strip(),
        "apiKey": str(data.get("apiKey") or "").strip(),
    }
    if not settings["apiKey"] and provider == "openai" and environ:
        settings["apiKey"] = str(environ.get("OPENAI_API_KEY") or "").strip()
    return settings


def is_local_host(hostname):
    if not hostname:
        return False
    if hostname.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def endpoint_url(base_url):
    """`https://host/v1` (or the full `.../embeddings` URL) to the embeddings endpoint, validated."""
    base_url = (base_url or "").strip()
    parts = urllib.parse.urlsplit(base_url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise EmbeddingError(f"“{base_url}” is not a web address. Use something like https://api.openai.com/v1")
    path = parts.path.rstrip("/")
    if not path.endswith("/embeddings"):
        path += "/embeddings"
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, path, "", ""))


def host_of(base_url):
    return urllib.parse.urlsplit((base_url or "").strip()).hostname or ""


def sends_off_this_computer(base_url):
    """True unless the endpoint is on this machine: the user is asked before anything is sent there."""
    return not is_local_host(host_of(base_url))


def _ssl_context():
    try:
        import certifi  # bundled with Anki; the system store may be missing in its Python
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _error_text(raw, api_key):
    try:
        body = json.loads(raw)
        message = body["error"]["message"] if isinstance(body["error"], dict) else body["error"]
    except Exception:
        message = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
    message = " ".join(str(message).split())[:300]
    return message.replace(api_key, "***") if api_key else message


def _post(url, payload, api_key, timeout, opener):
    request = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "Accept": "application/json"})
    if api_key:  # unredirected: a redirect to another host must not receive the key
        request.add_unredirected_header("Authorization", f"Bearer {api_key}")
    host = host_of(url)
    try:
        with opener(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        try:
            detail = _error_text(error.read(), api_key)
        finally:
            error.close()
        hint = " Check the API key." if error.code in (401, 403) else ""
        hint = hint or (" Check the model name (is it installed or available?)." if error.code == 404 else "")
        if hint and not detail.endswith((".", "!", "?")):
            detail += "."
        raise EmbeddingError(f"{host} answered HTTP {error.code}: {detail}{hint}") from None
    except urllib.error.URLError as error:
        if isinstance(error.reason, socket.timeout):
            raise EmbeddingError(f"{host} did not answer within {timeout} seconds.") from None
        raise EmbeddingError(f"Could not reach {host}: {error.reason}") from None
    except socket.timeout:  # an alias of TimeoutError only from Python 3.10 on
        raise EmbeddingError(f"{host} did not answer within {timeout} seconds.") from None
    except (ValueError, OSError) as error:  # bad JSON, dropped connection...
        raise EmbeddingError(f"{host} sent a response that could not be read ({error}).") from None


def request_embeddings(texts, base_url, model, api_key="", timeout=TIMEOUT_S, opener=None, batch_size=BATCH_SIZE,
                       progress=None):
    """One embedding vector per text, in order, asked for `batch_size` texts at a time. `progress(done, total)` is
    called after each batch (from the calling thread). `opener` replaces urllib's `urlopen` (for tests)."""
    if not texts:
        return []
    if not model:
        raise EmbeddingError("No model is set.")
    url = endpoint_url(base_url)
    if api_key and urllib.parse.urlsplit(url).scheme == "http" and not is_local_host(host_of(url)):
        raise EmbeddingError("Refusing to send an API key over plain http to a remote host. Use https.")
    context = _ssl_context() if opener is None else None

    def open_url(request, timeout):
        if opener is not None:
            return opener(request, timeout=timeout)
        return urllib.request.urlopen(request, timeout=timeout, context=context)

    vectors = []
    batch_size = max(1, int(batch_size))
    for start in range(0, len(texts), batch_size):
        batch = texts[start:start + batch_size]
        body = _post(url, {"model": model, "input": batch}, api_key, timeout, open_url)
        try:
            data = [item for _, item in sorted(enumerate(body["data"]), key=lambda pair: pair[1].get("index", pair[0]))]
            embeddings = [[float(x) for x in item["embedding"]] for item in data]
        except (KeyError, TypeError, ValueError):
            raise EmbeddingError(f"{host_of(url)} did not return embeddings in the OpenAI format.") from None
        if len(embeddings) != len(batch) or len({len(e) for e in embeddings}) != 1:
            raise EmbeddingError(f"{host_of(url)} returned {len(embeddings)} embeddings for {len(batch)} texts.")
        vectors.extend(embeddings)
        if progress is not None:
            progress(len(vectors), len(texts))
    return vectors


# --- the cache of what was already embedded ---------------------------------------------------------------------------

def cache_scope(base_url, model):
    """What a saved embedding belongs to: the endpoint (however its address was written) and the model, never the API
    key. The same text embedded by another endpoint or model is another vector."""
    return f"{endpoint_url(base_url)}\n{(model or '').strip()}"


def _float32(vector):
    """The vector with every number rounded to float32, which is how the cache keeps them. Fresh vectors are rounded
    too, so a second run sees exactly the numbers the first one used, cached or not."""
    return array.array("f", vector).tolist()


def _chunks(items, size):
    for start in range(0, len(items), size):
        yield items[start:start + size]


class EmbeddingCache:
    """The embeddings already received, in one small SQLite file (standard library): (scope, text) -> vector, the
    vector as float32. It holds the user's words, so the file is readable by this user only.

    The cache is an optimisation and never a reason to fail: a file that cannot be opened or written makes every call
    behave as if nothing were saved, and a file that is not a database (damaged, or something else) is replaced, as it
    only held copies. Each call opens its own short-lived connection in the calling thread, so the dialog (main
    thread) and the request (background thread) can both use one instance. The least recently used vectors are dropped
    when the file grows past `max_bytes`."""

    _SCHEMA = ("CREATE TABLE IF NOT EXISTS vectors (scope TEXT NOT NULL, text TEXT NOT NULL, vector BLOB NOT NULL, "
               "used REAL NOT NULL, PRIMARY KEY (scope, text))")

    def __init__(self, path, max_bytes=CACHE_MAX_BYTES):
        self.path, self.max_bytes = path, max_bytes

    def _run(self, work, default):
        """work(connection) in one transaction, or `default` when the file cannot be used."""
        for attempt in (0, 1):
            try:
                os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
                db = sqlite3.connect(self.path, timeout=10)
                try:
                    db.execute(self._SCHEMA)
                    with db:
                        result = work(db)
                finally:
                    db.close()
                with contextlib.suppress(OSError):
                    os.chmod(self.path, 0o600)
                return result
            except sqlite3.OperationalError:  # locked, read-only, no such folder...: go without
                return default
            except sqlite3.DatabaseError:  # not a database, or damaged: start again, once
                if attempt:
                    return default
                with contextlib.suppress(OSError):
                    os.remove(self.path)
            except OSError:
                return default
        return default

    def known(self, scope):
        """The set of texts saved for `scope`. Only the texts are read, not the vectors."""
        return self._run(lambda db: {row[0] for row in db.execute("SELECT text FROM vectors WHERE scope = ?", (scope,))},
                         set())

    def get(self, scope, texts):
        """{text: vector} for the saved ones among `texts`, which count as just used."""
        def work(db):
            found, now = {}, time.time()
            for chunk in _chunks(list(texts), 400):
                marks = ",".join("?" * len(chunk))
                for text, blob in db.execute(f"SELECT text, vector FROM vectors WHERE scope = ? AND text IN ({marks})",
                                             (scope, *chunk)):
                    vector = array.array("f")
                    try:
                        vector.frombytes(blob)
                    except ValueError:  # not a whole number of floats: treat it as not saved
                        continue
                    found[text] = vector.tolist()
                db.execute(f"UPDATE vectors SET used = ? WHERE scope = ? AND text IN ({marks})", (now, scope, *chunk))
            return found
        return self._run(work, {})

    def put(self, scope, vectors):
        """Save {text: vector} (replacing what was there), then drop the least recently used past the size limit."""
        def work(db):
            now = time.time()
            db.executemany("INSERT OR REPLACE INTO vectors (scope, text, vector, used) VALUES (?, ?, ?, ?)",
                           [(scope, text, array.array("f", vector).tobytes(), now) for text, vector in vectors.items()])
            total = db.execute("SELECT COALESCE(SUM(LENGTH(vector)), 0) FROM vectors").fetchone()[0]
            if total > self.max_bytes:
                for rowid, size in db.execute("SELECT rowid, LENGTH(vector) FROM vectors ORDER BY used, rowid").fetchall():
                    if total <= self.max_bytes * 0.9:
                        break
                    db.execute("DELETE FROM vectors WHERE rowid = ?", (rowid,))
                    total -= size
        self._run(work, None)

    def forget(self, scope=None):
        """Drop what is saved for `scope`, or everything."""
        if scope is None:
            self._run(lambda db: db.execute("DELETE FROM vectors"), None)
        else:
            self._run(lambda db: db.execute("DELETE FROM vectors WHERE scope = ?", (scope,)), None)


def uncached_texts(texts, base_url, model, cache, refresh=False):
    """The distinct `texts` a request would send: the ones the cache does not have for this endpoint and model (all of
    them with `refresh`, or without a cache). What the user is told before anything leaves the computer."""
    distinct = list(dict.fromkeys(texts))
    if cache is None or refresh:
        return distinct
    saved = cache.known(cache_scope(base_url, model))
    return [text for text in distinct if text not in saved]


def request_embeddings_cached(texts, base_url, model, api_key="", cache=None, refresh=False, progress=None,
                              batch_size=BATCH_SIZE, **options):
    """One vector per text, in order, like `request_embeddings`, but a text `cache` already holds for this endpoint
    and model is not asked for again (`refresh` asks for everything and overwrites what was saved). Every batch is
    saved as it arrives, so a run that fails halfway keeps its first half. Without a cache this still rounds the
    vectors to float32, so results do not depend on whether anything was cached. `progress(done, total)` counts the
    saved texts as done; `options` are the other arguments of `request_embeddings` (timeout, opener)."""
    if not texts:
        return []
    scope = cache_scope(base_url, model)
    distinct = list(dict.fromkeys(texts))
    saved = cache.get(scope, distinct) if cache is not None and not refresh else {}
    if len({len(vector) for vector in saved.values()}) > 1:  # sizes that disagree: it was not one model
        saved = {}
    pending = [text for text in distinct if text not in saved]
    fresh, width, batch_size = {}, None, max(1, int(batch_size))
    if progress is not None and saved:
        progress(len(saved), len(distinct))
    while pending:
        chunk, pending = pending[:batch_size], pending[batch_size:]
        vectors = [_float32(vector) for vector in request_embeddings(chunk, base_url, model, api_key,
                                                                     batch_size=len(chunk), **options)]
        if width is not None and len(vectors[0]) != width:
            raise EmbeddingError(f"{host_of(base_url)} returned embeddings of different sizes.")
        width = len(vectors[0])
        if saved and len(next(iter(saved.values()))) != width:  # the model behind this name was replaced: ask for all
            if cache is not None:
                cache.forget(scope)
            pending, saved = list(saved) + pending, {}
        fresh.update(zip(chunk, vectors))
        if cache is not None:
            cache.put(scope, dict(zip(chunk, vectors)))
        if progress is not None:
            progress(len(saved) + len(fresh), len(distinct))
    found = {**saved, **fresh}
    return [found[text] for text in texts]


def group_texts(groups, entries, max_words=MAX_WORDS_PER_GROUP):
    """[(group name, text sent)], sorted by name so that colours do not depend on the file order. The text is the name
    followed by up to `max_words` of the group's words ("Cities: London, Lisbon"): a name alone can mean little
    ("Reliqs"), the words say what the group is about."""
    words = {name: [] for name in groups}
    for entry in entries:
        group, word = entry.get("group"), str(entry.get("word", "")).strip()
        if group in words and word and word[:MAX_WORD_CHARS] not in words[group] and len(words[group]) < max_words:
            words[group].append(word[:MAX_WORD_CHARS])
    ordered = sorted(groups, key=lambda name: (name.lower(), name))
    return [(name, f"{name}: {', '.join(words[name])}" if words[name] else name) for name in ordered]


def entry_texts(entries, max_chars=MAX_ENTRY_CHARS):
    """(texts, index): the distinct words to embed, in the order they first appear, and for each entry the position
    of its word in `texts` (None for an entry without one). This is all that reorganising sends: the words alone, so
    that each is judged by its meaning and not by the name of the group it sits in. Runs of whitespace count as one
    space (a phrase is the same phrase however the note wrapped it); "Cat" and "cat" stay two texts, as the colouring
    treats them as two words."""
    texts, positions, index = [], {}, []
    for entry in entries:
        word = " ".join(str(entry.get("word") or "").split())[:max_chars].strip()
        if not word:
            index.append(None)
            continue
        if word not in positions:
            positions[word] = len(texts)
            texts.append(word)
        index.append(positions[word])
    return texts, index
