import contextlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import embeddings  # noqa: E402

KEY = "sk-test-SECRET-1234"


@contextlib.contextmanager
def serve(respond):
    """A real HTTP server on localhost. `respond(request)` returns (status, body, extra headers); `request` has
    .path, .headers and .body (the parsed JSON). Yields (base_url, list of the requests received)."""
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", 0))
            request = type("Request", (), {})()
            request.path, request.headers = self.path, self.headers
            request.body = json.loads(self.rfile.read(length) or b"null")
            received.append(request)
            status, body, headers = respond(request)
            raw = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(raw)))
            for key, value in headers.items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1", received
    finally:
        server.shutdown()
        server.server_close()


def vector_for(text):
    return [float(len(text)), float(sum(map(ord, text)) % 97), 1.0]


def openai_reply(request, shuffle=False):
    items = [{"object": "embedding", "index": i, "embedding": vector_for(t)} for i, t in enumerate(request.body["input"])]
    return 200, {"object": "list", "data": items[::-1] if shuffle else items, "model": request.body["model"]}, {}


class RequestTests(unittest.TestCase):
    def test_sends_the_openai_request_and_returns_vectors_in_order(self):
        with serve(openai_reply) as (base, received):
            vectors = embeddings.request_embeddings(["alpha", "be", "gamma ray"], base, "my-model", KEY)
        self.assertEqual(vectors, [vector_for("alpha"), vector_for("be"), vector_for("gamma ray")])
        (request,) = received
        self.assertEqual(request.path, "/v1/embeddings")
        self.assertEqual(request.body, {"model": "my-model", "input": ["alpha", "be", "gamma ray"]})
        self.assertEqual(request.headers["Authorization"], f"Bearer {KEY}")
        self.assertEqual(request.headers["Content-Type"], "application/json")

    def test_no_key_means_no_authorization_header(self):
        with serve(openai_reply) as (base, received):
            embeddings.request_embeddings(["a"], base, "m")
        self.assertIsNone(received[0].headers["Authorization"])

    def test_the_full_embeddings_url_is_accepted_too(self):
        with serve(openai_reply) as (base, received):
            embeddings.request_embeddings(["a"], base + "/embeddings/", "m")
        self.assertEqual(received[0].path, "/v1/embeddings")

    def test_vectors_follow_the_index_field_even_if_the_server_shuffles_them(self):
        with serve(lambda request: openai_reply(request, shuffle=True)) as (base, _):
            vectors = embeddings.request_embeddings(["one", "three", "five five"], base, "m")
        self.assertEqual(vectors, [vector_for("one"), vector_for("three"), vector_for("five five")])

    def test_a_server_without_index_fields_is_read_in_order(self):
        def reply(request):
            return 200, {"data": [{"embedding": vector_for(t)} for t in request.body["input"]]}, {}
        with serve(reply) as (base, _):
            vectors = embeddings.request_embeddings(["x", "yy"], base, "m")
        self.assertEqual(vectors, [vector_for("x"), vector_for("yy")])

    def test_many_texts_are_sent_in_batches_and_come_back_in_order(self):
        texts = [f"group {i}" for i in range(300)]
        with serve(openai_reply) as (base, received):
            vectors = embeddings.request_embeddings(texts, base, "m")
        self.assertEqual([len(r.body["input"]) for r in received], [128, 128, 44])
        self.assertEqual(vectors, [vector_for(t) for t in texts])

    def test_the_batch_size_can_be_chosen(self):
        texts = [f"word {i}" for i in range(70)]
        with serve(openai_reply) as (base, received):
            vectors = embeddings.request_embeddings(texts, base, "m", batch_size=embeddings.WORD_BATCH_SIZE)
        self.assertEqual([len(r.body["input"]) for r in received], [32, 32, 6])
        self.assertEqual(vectors, [vector_for(t) for t in texts])

    def test_a_silly_batch_size_still_works(self):
        with serve(openai_reply) as (base, received):
            vectors = embeddings.request_embeddings(["a", "b", "c"], base, "m", batch_size=0)
        self.assertEqual([len(r.body["input"]) for r in received], [1, 1, 1])
        self.assertEqual(len(vectors), 3)

    def test_progress_is_reported_after_every_batch(self):
        seen = []
        with serve(openai_reply) as (base, _):
            embeddings.request_embeddings([f"w{i}" for i in range(7)], base, "m", batch_size=3,
                                          progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(seen, [(3, 7), (6, 7), (7, 7)])

    def test_no_texts_no_request(self):
        self.assertEqual(embeddings.request_embeddings([], "http://127.0.0.1:1/v1", "m"), [])


class FailureTests(unittest.TestCase):
    def assertFails(self, base, *, contains, texts=("a",), key=KEY, model="m", **kwargs):
        with self.assertRaises(embeddings.EmbeddingError) as context:
            embeddings.request_embeddings(list(texts), base, model, key, **kwargs)
        message = str(context.exception)
        for fragment in contains:
            self.assertIn(fragment, message)
        self.assertNotIn(KEY, message)
        return message

    def test_rejected_key_explains_itself_and_never_repeats_the_key(self):
        def reply(request):
            return 401, {"error": {"message": f"Incorrect API key provided: {KEY}.", "type": "invalid_request_error"}}, {}
        with serve(reply) as (base, _):
            self.assertFails(base, contains=["HTTP 401", "Incorrect API key", "Check the API key"])

    def test_unknown_model(self):
        def reply(request):
            return 404, {"error": {"message": "model \"nope\" not found, try pulling it first"}}, {}
        with serve(reply) as (base, _):
            self.assertFails(base, contains=["HTTP 404", "not found, try pulling it first. Check the model name"], model="nope")

    def test_error_body_that_is_not_json(self):
        with serve(lambda request: (502, b"<html>Bad gateway</html>", {})) as (base, _):
            self.assertFails(base, contains=["HTTP 502", "Bad gateway"])

    def test_success_body_that_is_not_json(self):
        with serve(lambda request: (200, b"not json at all", {})) as (base, _):
            self.assertFails(base, contains=["could not be read"])

    def test_response_in_another_format(self):
        with serve(lambda request: (200, {"embedding": [1, 2, 3]}, {})) as (base, _):
            self.assertFails(base, contains=["OpenAI format"])

    def test_wrong_number_of_embeddings(self):
        def reply(request):
            return 200, {"data": [{"index": 0, "embedding": [1.0, 2.0]}]}, {}
        with serve(reply) as (base, _):
            self.assertFails(base, contains=["1 embeddings for 2 texts"], texts=["a", "b"])

    def test_vectors_of_different_sizes(self):
        def reply(request):
            return 200, {"data": [{"index": 0, "embedding": [1.0, 2.0]}, {"index": 1, "embedding": [1.0]}]}, {}
        with serve(reply) as (base, _):
            self.assertFails(base, contains=["2 embeddings for 2 texts"], texts=["a", "b"])

    def test_nobody_listening(self):
        with serve(openai_reply) as (base, _):
            pass  # the server is gone now: its port is closed
        self.assertFails(base, contains=["Could not reach 127.0.0.1"])

    def test_a_server_that_never_answers_times_out(self):
        def slow(request):
            time.sleep(1.5)
            return openai_reply(request)
        with serve(slow) as (base, _):
            message = self.assertFails(base, contains=["did not answer within"], timeout=0.3)
        self.assertIn("0.3 seconds", message)

    def test_a_missing_model_is_reported_before_any_request(self):
        self.assertFails("http://127.0.0.1:1/v1", contains=["No model"], model="")

    def test_a_key_is_never_sent_in_clear_to_a_remote_host(self):
        self.assertFails("http://api.example.com/v1", contains=["plain http", "Use https"])

    def test_a_key_may_go_over_http_to_this_machine(self):
        with serve(openai_reply) as (base, received):
            embeddings.request_embeddings(["a"], base, "m", KEY)
        self.assertEqual(received[0].headers["Authorization"], f"Bearer {KEY}")

    def test_the_key_does_not_follow_a_redirect_to_another_server(self):
        with serve(lambda request: openai_reply(request)) as (target, target_received):
            with serve(lambda request: (307, b"", {"Location": target + "/embeddings"})) as (base, _):
                try:
                    embeddings.request_embeddings(["a"], base, "m", KEY)
                except embeddings.EmbeddingError:
                    pass  # urllib refuses to re-POST after a redirect; either outcome is fine
        for request in target_received:
            self.assertIsNone(request.headers["Authorization"])

    def test_addresses_that_are_not_web_addresses(self):
        for base in ("", "localhost:11434/v1", "file:///etc/passwd", "ftp://example.com/v1", "http:///v1"):
            with self.assertRaises(embeddings.EmbeddingError, msg=base):
                embeddings.endpoint_url(base)


class AddressTests(unittest.TestCase):
    def test_endpoint_url(self):
        for base in ("https://api.openai.com/v1", "https://api.openai.com/v1/", "https://api.openai.com/v1/embeddings"):
            self.assertEqual(embeddings.endpoint_url(base), "https://api.openai.com/v1/embeddings")
        self.assertEqual(embeddings.endpoint_url(" http://localhost:11434/v1 "), "http://localhost:11434/v1/embeddings")
        self.assertEqual(embeddings.endpoint_url("http://localhost:8080"), "http://localhost:8080/embeddings")

    def test_which_hosts_are_this_machine(self):
        for host in ("localhost", "LOCALHOST", "127.0.0.1", "127.1.2.3", "::1"):
            self.assertTrue(embeddings.is_local_host(host), host)
        for host in ("api.openai.com", "192.168.1.20", "10.0.0.5", "my-laptop.local", "", None):
            self.assertFalse(embeddings.is_local_host(host), host)

    def test_the_user_is_warned_unless_the_endpoint_is_local(self):
        self.assertTrue(embeddings.sends_off_this_computer("https://api.openai.com/v1"))
        self.assertTrue(embeddings.sends_off_this_computer("http://192.168.1.20:11434/v1"))
        self.assertFalse(embeddings.sends_off_this_computer("http://localhost:11434/v1"))
        self.assertFalse(embeddings.sends_off_this_computer("http://[::1]:11434/v1"))


class SettingsTests(unittest.TestCase):
    def test_defaults_come_from_the_preset(self):
        self.assertEqual(embeddings.normalize_provider_settings(None),
                         {"provider": "openai", "baseUrl": "https://api.openai.com/v1",
                          "model": "text-embedding-3-small", "apiKey": ""})
        ollama = embeddings.normalize_provider_settings({"provider": "ollama"})
        self.assertEqual((ollama["baseUrl"], ollama["model"]), ("http://localhost:11434/v1", "nomic-embed-text"))

    def test_stored_values_win_and_junk_is_ignored(self):
        settings = embeddings.normalize_provider_settings(
            {"provider": "custom", "baseUrl": " http://x/v1 ", "model": "m", "apiKey": " k "})
        self.assertEqual(settings, {"provider": "custom", "baseUrl": "http://x/v1", "model": "m", "apiKey": "k"})
        self.assertEqual(embeddings.normalize_provider_settings({"provider": "bogus"})["provider"], "openai")
        self.assertEqual(embeddings.normalize_provider_settings("junk")["provider"], "openai")

    def test_an_empty_openai_key_falls_back_to_the_environment(self):
        environ = {"OPENAI_API_KEY": " sk-env "}
        self.assertEqual(embeddings.normalize_provider_settings({}, environ)["apiKey"], "sk-env")
        self.assertEqual(embeddings.normalize_provider_settings({"apiKey": "mine"}, environ)["apiKey"], "mine")
        self.assertEqual(embeddings.normalize_provider_settings({"provider": "ollama"}, environ)["apiKey"], "")


class GroupTextTests(unittest.TestCase):
    GROUPS = {"People": {}, "cities": {}, "Empty": {}}
    ENTRIES = [{"word": "Ada", "group": "People"}, {"word": "London", "group": "cities"},
               {"word": "Lisbon", "group": "cities"}, {"word": "Ada", "group": "People"},
               {"word": "  ", "group": "People"}, {"word": "stray", "group": "gone"}, {"word": "x", "group": ""}]

    def test_sorted_by_name_with_the_words_after_it(self):
        self.assertEqual(embeddings.group_texts(self.GROUPS, self.ENTRIES),
                         [("cities", "cities: London, Lisbon"), ("Empty", "Empty"), ("People", "People: Ada")])

    def test_only_a_few_words_per_group_and_long_ones_are_cut(self):
        entries = [{"word": f"word{i}", "group": "People"} for i in range(20)] + [{"word": "w" * 100, "group": "cities"}]
        texts = dict(embeddings.group_texts(self.GROUPS, entries, max_words=3))
        self.assertEqual(texts["People"], "People: word0, word1, word2")
        self.assertEqual(texts["cities"], "cities: " + "w" * embeddings.MAX_WORD_CHARS)

    def test_a_big_group_keeps_the_same_text_when_a_word_is_added_after_the_cap(self):
        # the embedding cache keys on this text: a big group must not miss it each time a word is added
        entries = [{"word": f"word{i}", "group": "People"} for i in range(20)]
        before = dict(embeddings.group_texts(self.GROUPS, entries))["People"]
        after = dict(embeddings.group_texts(self.GROUPS, entries + [{"word": "late", "group": "People"}]))["People"]
        self.assertEqual(before, "People: " + ", ".join(f"word{i}" for i in range(embeddings.MAX_WORDS_PER_GROUP)))
        self.assertEqual(before, after)

    def test_the_order_does_not_depend_on_how_the_groups_were_stored(self):
        reversed_groups = dict(reversed(list(self.GROUPS.items())))
        self.assertEqual(embeddings.group_texts(self.GROUPS, self.ENTRIES),
                         embeddings.group_texts(reversed_groups, self.ENTRIES))


class EntryTextTests(unittest.TestCase):
    def entries(self, *words):
        return [{"word": word, "group": "G"} for word in words]

    def test_each_distinct_word_once_in_order_and_an_index_per_entry(self):
        texts, index = embeddings.entry_texts(self.entries("London", "Lisbon", "London", "Oslo"))
        self.assertEqual(texts, ["London", "Lisbon", "Oslo"])
        self.assertEqual(index, [0, 1, 0, 2])

    def test_whitespace_is_squashed_and_blank_words_have_no_text(self):
        texts, index = embeddings.entry_texts(self.entries("output\n  token", "output token", "  ", "", " "))
        self.assertEqual(texts, ["output token"])
        self.assertEqual(index, [0, 0, None, None, None])

    def test_missing_or_odd_words(self):
        texts, index = embeddings.entry_texts([{"group": "G"}, {"word": None}, {"word": 42}])
        self.assertEqual((texts, index), (["42"], [None, None, 0]))

    def test_words_that_differ_only_in_case_stay_apart(self):
        texts, index = embeddings.entry_texts(self.entries("Cat", "cat"))
        self.assertEqual((texts, index), (["Cat", "cat"], [0, 1]))

    def test_only_the_word_is_sent_never_the_group(self):
        texts, _ = embeddings.entry_texts([{"word": "London", "group": "Secret cities"}])
        self.assertEqual(texts, ["London"])

    def test_a_pasted_paragraph_is_cut_but_a_phrase_is_not(self):
        phrase = "fold in the egg whites"
        texts, _ = embeddings.entry_texts(self.entries(phrase, "w" * 500))
        self.assertEqual(texts[0], phrase)
        self.assertEqual(texts[1], "w" * embeddings.MAX_ENTRY_CHARS)

    def test_no_entries(self):
        self.assertEqual(embeddings.entry_texts([]), ([], []))


class CacheTests(unittest.TestCase):
    """Asking again for what was already embedded must cost nothing, and must never change an answer."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "user_files", embeddings.CACHE_FILE)  # the folder does not exist yet
        self.cache = embeddings.EmbeddingCache(self.path)

    def ask(self, base, texts, model="m", **kwargs):
        kwargs.setdefault("cache", self.cache)
        return embeddings.request_embeddings_cached(texts, base, model, KEY, **kwargs)

    def sent(self, received):
        return [request.body["input"] for request in received]

    def test_the_second_run_sends_nothing_and_gives_the_same_numbers(self):
        texts = ["alpha", "be", "gamma ray"]
        with serve(openai_reply) as (base, received):
            first = self.ask(base, texts)
            second = self.ask(base, texts)
        self.assertEqual(self.sent(received), [texts])
        self.assertEqual(first, second)
        self.assertEqual(second, [vector_for(text) for text in texts])

    def test_only_new_texts_are_sent_and_the_order_is_the_callers(self):
        with serve(openai_reply) as (base, received):
            self.ask(base, ["a", "bb"])
            vectors = self.ask(base, ["ccc", "bb", "a", "dddd"])
        self.assertEqual(self.sent(received), [["a", "bb"], ["ccc", "dddd"]])
        self.assertEqual(vectors, [vector_for(text) for text in ("ccc", "bb", "a", "dddd")])

    def test_a_repeated_text_is_sent_once_and_answered_for_each_place(self):
        with serve(openai_reply) as (base, received):
            vectors = self.ask(base, ["a", "bb", "a"])
        self.assertEqual(self.sent(received), [["a", "bb"]])
        self.assertEqual(vectors, [vector_for("a"), vector_for("bb"), vector_for("a")])

    def test_another_model_or_another_endpoint_is_another_vector(self):
        with serve(openai_reply) as (base, received), serve(openai_reply) as (other, other_received):
            self.ask(base, ["a"], model="m")
            self.ask(base, ["a"], model="other-model")
            self.ask(other, ["a"], model="m")
            self.ask(base, ["a"], model="m")
        self.assertEqual(self.sent(received), [["a"], ["a"]])
        self.assertEqual(self.sent(other_received), [["a"]])

    def test_the_way_the_address_is_written_does_not_matter(self):
        with serve(openai_reply) as (base, received):
            self.ask(base, ["a"])
            self.ask(base + "/", ["a"])
            self.ask(base + "/embeddings", ["a"])
        self.assertEqual(len(received), 1)

    def test_the_api_key_does_not_matter_and_is_never_stored(self):
        with serve(openai_reply) as (base, received):
            self.ask(base, ["a"])
            embeddings.request_embeddings_cached(["a"], base, "m", "another-key", cache=self.cache)
        self.assertEqual(len(received), 1)
        with open(self.path, "rb") as file:
            self.assertNotIn(KEY.encode(), file.read())

    def test_refresh_asks_for_everything_and_replaces_what_was_saved(self):
        answers = iter([1.0, 2.0, 2.0])

        def reply(request):
            value = next(answers)
            return 200, {"data": [{"index": i, "embedding": [value, 0.0]} for i, _ in enumerate(request.body["input"])]}, {}
        with serve(reply) as (base, received):
            self.assertEqual(self.ask(base, ["a"]), [[1.0, 0.0]])
            self.assertEqual(self.ask(base, ["a"]), [[1.0, 0.0]])
            self.assertEqual(self.ask(base, ["a"], refresh=True), [[2.0, 0.0]])
            self.assertEqual(self.ask(base, ["a"]), [[2.0, 0.0]])
        self.assertEqual(len(received), 2)

    def test_a_run_that_fails_halfway_keeps_what_arrived(self):
        failing = {"on": True}

        def reply(request):
            if failing["on"] and request.body["input"][0] == "c":
                return 500, {"error": {"message": "overloaded"}}, {}
            return openai_reply(request)
        texts = ["a", "b", "c", "d"]
        with serve(reply) as (base, received):
            with self.assertRaises(embeddings.EmbeddingError):
                self.ask(base, texts, batch_size=2)
            failing["on"] = False
            vectors = self.ask(base, texts, batch_size=2)
        self.assertEqual(self.sent(received), [["a", "b"], ["c", "d"], ["c", "d"]])
        self.assertEqual(vectors, [vector_for(text) for text in texts])

    def test_fresh_vectors_are_rounded_like_saved_ones(self):
        """0.1 is not a float32: if only the saved ones were rounded, run 2 would differ from run 1 in the last digits."""
        def reply(request):
            return 200, {"data": [{"index": i, "embedding": [0.1, 1 / 3]} for i, _ in enumerate(request.body["input"])]}, {}
        with serve(reply) as (base, _):
            first = self.ask(base, ["a"])
            second = self.ask(base, ["a"])
            without_cache = self.ask(base, ["a"], cache=None)
        self.assertEqual(first, second)
        self.assertEqual(first, without_cache)
        self.assertNotEqual(first[0][0], 0.1)
        self.assertAlmostEqual(first[0][0], 0.1, places=7)

    def test_a_model_replaced_by_one_of_another_size_does_not_mix_old_and_new(self):
        size = {"n": 3}

        def reply(request):
            return 200, {"data": [{"index": i, "embedding": [float(len(t))] * size["n"]}
                                  for i, t in enumerate(request.body["input"])]}, {}
        with serve(reply) as (base, received):
            self.ask(base, ["a", "bb"])
            size["n"] = 5
            vectors = self.ask(base, ["a", "bb", "ccc"])
            again = self.ask(base, ["a", "bb", "ccc"])
        self.assertEqual({len(vector) for vector in vectors}, {5})
        self.assertEqual(vectors, [[1.0] * 5, [2.0] * 5, [3.0] * 5])
        self.assertEqual(again, vectors)
        self.assertEqual(self.sent(received), [["a", "bb"], ["ccc"], ["a", "bb"]])  # the old ones were asked for again

    def test_progress_counts_the_saved_texts_as_done(self):
        seen = []
        with serve(openai_reply) as (base, _):
            self.ask(base, ["a", "b"])
            self.ask(base, ["a", "b", "c", "d", "e"], batch_size=2, progress=lambda done, total: seen.append((done, total)))
        self.assertEqual(seen, [(2, 5), (4, 5), (5, 5)])

    def test_nothing_to_embed_touches_nothing(self):
        self.assertEqual(embeddings.request_embeddings_cached([], "http://127.0.0.1:1/v1", "m", cache=self.cache), [])
        self.assertFalse(os.path.exists(self.path))

    def test_without_a_cache_it_is_a_plain_request(self):
        with serve(openai_reply) as (base, received):
            self.ask(base, ["a"], cache=None)
            self.ask(base, ["a"], cache=None)
        self.assertEqual(len(received), 2)

    def test_the_failures_of_a_plain_request_are_the_same(self):
        with self.assertRaises(embeddings.EmbeddingError):
            self.ask("ftp://nope", ["a"])
        with self.assertRaises(embeddings.EmbeddingError):
            self.ask("http://127.0.0.1:1/v1", ["a"], model="")

    def test_uncached_texts_are_what_would_be_sent(self):
        with serve(openai_reply) as (base, _):
            self.ask(base, ["a", "b"])
        self.assertEqual(embeddings.uncached_texts(["b", "c", "a", "c"], base, "m", self.cache), ["c"])
        self.assertEqual(embeddings.uncached_texts(["b", "c", "a", "c"], base, "m", self.cache, refresh=True),
                         ["b", "c", "a"])
        self.assertEqual(embeddings.uncached_texts(["b", "b"], base, "m", None), ["b"])
        self.assertEqual(embeddings.uncached_texts(["b"], base, "other", self.cache), ["b"])

    def test_the_file_is_readable_by_this_user_only(self):
        if os.name != "posix":
            self.skipTest("POSIX permissions")
        self.cache.put("scope", {"word": [1.0]})
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_a_file_that_is_not_a_database_is_replaced(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, "wb") as file:
            file.write(b"this is not a database" * 100)
        self.assertEqual(self.cache.known("scope"), set())
        self.cache.put("scope", {"word": [1.0, 2.0]})
        self.assertEqual(self.cache.get("scope", ["word"]), {"word": [1.0, 2.0]})

    def test_a_cache_that_cannot_be_used_never_stops_a_request(self):
        os.makedirs(self.path)  # a folder where the file should be: SQLite cannot open it
        with serve(openai_reply) as (base, received):
            vectors = self.ask(base, ["a"])
            self.ask(base, ["a"])
        self.assertEqual(vectors, [vector_for("a")])
        self.assertEqual(len(received), 2)  # nothing was saved, so it asked again, and worked

    def test_the_least_recently_used_go_first_when_the_file_is_too_big(self):
        cache = embeddings.EmbeddingCache(self.path, max_bytes=36)  # three vectors of three float32
        for text in ("a", "b", "c"):
            cache.put("s", {text: [1.0, 2.0, 3.0]})
        cache.get("s", ["a"])  # a is used again: b is now the oldest
        cache.put("s", {"d": [1.0, 2.0, 3.0]})
        self.assertEqual(cache.known("s"), {"a", "d"})

    def test_forget_one_scope_or_all(self):
        self.cache.put("one", {"a": [1.0]})
        self.cache.put("two", {"a": [1.0]})
        self.cache.forget("one")
        self.assertEqual((self.cache.known("one"), self.cache.known("two")), (set(), {"a"}))
        self.cache.forget()
        self.assertEqual(self.cache.known("two"), set())

    def test_it_works_from_another_thread_than_the_one_that_made_it(self):
        self.cache.put("s", {"a": [1.0]})
        results = []
        worker = threading.Thread(target=lambda: results.append((self.cache.get("s", ["a"]), self.cache.put("s", {"b": [2.0]}))))
        worker.start()
        worker.join()
        self.assertEqual(results[0][0], {"a": [1.0]})
        self.assertEqual(self.cache.known("s"), {"a", "b"})

    def test_a_long_list_of_texts_is_looked_up_in_pieces(self):
        texts = [f"word {i}" for i in range(1200)]  # more than SQLite's older limit of 999 values in one query
        self.cache.put("s", {text: [float(i)] for i, text in enumerate(texts)})
        found = self.cache.get("s", texts)
        self.assertEqual(len(found), 1200)
        self.assertEqual(found["word 1199"], [1199.0])


if __name__ == "__main__":
    unittest.main()
