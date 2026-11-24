"""A fake OpenAI-compatible `/v1/embeddings` server for the harness drivers. NOT part of the shipped add-on.

It runs inside the throwaway Anki (a thread of the driver), on 127.0.0.1 with a random port, so the checks and the
screenshots need no real service, no key and no network. The "meaning" is invented: each demo group name has a
fixed position in a small space (cities near countries, drugs near diseases...), anything else gets a stable
pseudo-random position. The Reorganize checks send single words instead: `reorganize_world()` is a small untidy
vocabulary (a word filed in the wrong group, an ungrouped one, a group that mixes two things) and every word in it
sits near the topic it means.

    server = FakeEmbeddings()
    base_url = server.start()      # "http://127.0.0.1:<port>/v1"
    server.requests                # what arrived: {"path", "authorization", "body"}
    server.mode = "unauthorized"   # answer 401 (the message repeats the key, as a careless service might)
    server.stop()
"""
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# group name -> position in an invented meaning space (geography, medicine, programming, people, time)
MEANING = {
    "Cities": [1.0, 0.2, 0.0, 0.0, 0.0], "Countries": [0.9, 0.3, 0.0, 0.0, 0.1], "Rivers": [0.7, 0.1, 0.0, 0.0, 0.0],
    "Places": [0.95, 0.25, 0.0, 0.0, 0.0],
    "Drugs": [0.0, 1.0, 0.1, 0.0, 0.0], "Diseases": [0.0, 0.9, 0.0, 0.1, 0.0],
    "Python": [0.0, 0.0, 1.0, 0.1, 0.0], "JavaScript": [0.0, 0.0, 0.95, 0.15, 0.0], "Code": [0.0, 0.0, 0.9, 0.0, 0.0],
    "People": [0.0, 0.1, 0.0, 1.0, 0.0], "Scientists": [0.05, 0.1, 0.0, 0.9, 0.05],
    "Dates": [0.0, 0.0, 0.0, 0.1, 1.0],
}


# Reorganising embeds each word alone, so every word of the demo world below has a topic: a direction in an
# 8-dimensional space (plus a little stable noise, so words of one topic are near each other but not identical).
# Countries sit close to cities, which is what makes them worth joining; food and animals are far apart; the rest are
# unrelated.
TOPICS = {
    "city": [1, 0, 0, 0, 0, 0, 0, 0], "country": [0.9, 0.436, 0, 0, 0, 0, 0, 0],
    "medicine": [0, 0, 1, 0, 0, 0, 0, 0], "code": [0, 0, 0, 1, 0, 0, 0, 0], "people": [0, 0, 0, 0, 1, 0, 0, 0],
    "dates": [0, 0, 0, 0, 0, 1, 0, 0], "food": [0, 0, 0, 0, 0, 0, 1, 0], "animals": [0, 0, 0, 0, 0, 0, -0.5, 0.866],
}
WORD_TOPIC = {}
for _topic, _words in {
    "city": "Paris London Kyoto Lima Oslo Rome",  # Rome is in no demo vocabulary: the checks add it as a new word
    "country": "France Japan Peru Norway",
    "medicine": "flu fever cough rash migraine",
    "code": "async await lambda yield",
    "people": "Ada Turing Babbage Hopper",
    "dates": "1843 1969 1991 2001",
    "food": "bread cheese butter honey",
    "animals": "cat dog horse",
}.items():
    WORD_TOPIC.update({word: _topic for word in _words.split()})


def reorganize_world():
    """(groups, entries) of an untidy demo vocabulary: "migraine" sits in Cities (it belongs with the medical words),
    "Oslo" has no group, Cities and Countries mean nearly the same, and Mixed holds food and animals."""
    colors = {"Cities": "#d9534f", "Countries": "#f0ad4e", "Medicine": "#5bc0de", "Code": "#5cb85c",
              "People": "#9b59b6", "Dates": "#95a5a6", "Mixed": "#16a085"}
    groups = {name: {"color": color, "bold": False} for name, color in colors.items()}
    filed = {
        "Cities": "Paris London Kyoto Lima migraine",
        "Countries": "France Japan Peru Norway",
        "Medicine": "flu fever cough rash",
        "Code": "async await lambda yield",
        "People": "Ada Turing Babbage Hopper",
        "Dates": "1843 1969 1991 2001",
        "Mixed": "bread cheese butter honey cat dog horse",
    }
    entries = [{"word": word, "group": name} for name, words in filed.items() for word in words.split()]
    entries.append({"word": "Oslo", "group": ""})
    return groups, entries


def vector_for(text):
    name = text.split(":", 1)[0]
    if name in MEANING:
        return MEANING[name]
    if text in WORD_TOPIC:
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        return [axis + (byte / 255 - 0.5) * 0.1 for axis, byte in zip(TOPICS[WORD_TOPIC[text]], digest)]
    digest = hashlib.sha256(name.encode("utf-8")).digest()
    return [byte / 255 - 0.5 for byte in digest[:5]]


class FakeEmbeddings:
    def __init__(self):
        self.requests = []
        self.mode = "ok"
        self._server = None

    def start(self):
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"null")
                owner.requests.append({"path": self.path, "authorization": self.headers.get("Authorization"),
                                       "body": body})
                if owner.mode == "unauthorized":
                    status = 401
                    reply = {"error": {"message": f"Incorrect API key provided: {self.headers.get('Authorization')}."}}
                else:
                    status = 200
                    reply = {"object": "list", "model": body["model"],
                             "data": [{"object": "embedding", "index": i, "embedding": vector_for(text)}
                                      for i, text in enumerate(body["input"])]}
                raw = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        return f"http://127.0.0.1:{self._server.server_port}/v1"

    def stop(self):
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
