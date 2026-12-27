#!/usr/bin/env python3
"""Build a training-ready text dataset on any topic.

Install (Python 3.10+):
  pip install aiohttp trafilatura lxml ddgs protego py3langid datasets tqdm

Run:
  python scraper.py crypto --size 1GB --keywords "crypto,cryptocurrency,bitcoin,ethereum,blockchain,defi,stablecoin"

Sources (--source):
  corpus  filter FineWeb, a public pre-crawled web dataset (use for large sizes)
  web     search and crawl live pages, obeying robots.txt (use for fresh data)
  auto    web if the size is under 200MB or --seeds is given, else corpus (default)

Output: data/<topic>/train-*.jsonl and val-*.jsonl (about 98% / 2%),
one {"text", "url", "source"} object per line.
Run the same command again to resume. Set HF_TOKEN for faster FineWeb access.
"""
import argparse
import asyncio
import hashlib
import json
import os
import re
import signal
import time
import unicodedata
from collections import Counter, OrderedDict, deque
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from urllib.parse import urldefrag, urljoin, urlsplit

import aiohttp
import lxml.html
import py3langid
import trafilatura
from protego import Protego
from tqdm import tqdm

USER_AGENT = "TopicDatasetBot/1.0"
MAX_PAGE_BYTES = 3_000_000
SEARCH_SUFFIXES = ["", "guide", "explained", "news", "analysis", "tutorial", "research",
                   "blog", "forum", "history", "for beginners", "risks", "faq"]
SKIP_EXT = re.compile(r"\.(jpe?g|png|gif|webp|svg|ico|css|js|json|xml|pdf|zip|gz|mp[34]|mov|exe|woff2?)$", re.I)
SKIP_SITES = ("facebook.com", "twitter.com", "x.com", "instagram.com", "youtube.com",
              "tiktok.com", "linkedin.com", "t.me")
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u200b\ufeff]")
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")


def parse_size(value):
    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([KMG]?)B?\s*", value, re.I)
    if not match:
        raise argparse.ArgumentTypeError(f"bad size {value!r}, try 500MB or 1GB")
    power = {"": 0, "K": 1, "M": 2, "G": 3}[match[2].upper()]
    return int(float(match[1]) * 1024 ** power)


def digest(text):
    return int.from_bytes(hashlib.blake2b(text.encode("utf-8", "ignore"), digest_size=8).digest(), "big")


def clean(text):
    text = unicodedata.normalize("NFC", text).replace("\u2028", "\n").replace("\u2029", "\n")
    text = CONTROL.sub("", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return EMAIL.sub("[EMAIL]", text).strip()


def good_quality(text):
    """Reject fragments, number tables, menus and repetitive spam."""
    if not 500 <= len(text) <= 200_000:
        return False
    words = text.split()
    chars = "".join(words)
    lines = [line for line in text.split("\n") if line]
    return (sum(map(str.isalpha, chars)) / len(chars) > 0.7
            and 3 <= len(chars) / len(words) <= 10
            and len(set(lines)) / len(lines) > 0.6
            and len(set(words[:500])) / len(words[:500]) > 0.2)


class Topic:
    """Decides whether a document is really about the topic."""

    def __init__(self, keywords, min_hits):
        self.keywords = [k.lower() for k in keywords]
        self.min_hits = min_hits
        options = "|".join(map(re.escape, sorted(self.keywords, key=len, reverse=True)))
        self.regex = re.compile(rf"(?<!\w)(?:{options})s?(?!\w)")

    def mentions(self, lowered):
        """Cheap first pass that skips clearly unrelated text."""
        return sum(lowered.count(k) for k in self.keywords) >= self.min_hits

    def matches(self, text):
        lowered = text.lower()
        if not self.mentions(lowered):
            return False
        hits = len(self.regex.findall(lowered))
        return hits >= self.min_hits and hits / len(lowered.split()) >= 0.005


class Writer:
    """Filters, deduplicates and writes JSONL shards."""

    def __init__(self, folder, topic, target, shard_size):
        self.folder, self.topic, self.target, self.shard_size = folder, topic, target, shard_size
        folder.mkdir(parents=True, exist_ok=True)
        self.seen, self.urls, self.files = set(), set(), {}
        self.size = self.docs = 0
        for path in sorted(folder.glob("*-*.jsonl")):
            self._load(path)
        self.bar = tqdm(total=target, initial=min(self.size, target), unit="B",
                        unit_scale=True, unit_divisor=1024)

    @property
    def done(self):
        return self.size >= self.target

    @staticmethod
    def _fingerprint(text):
        key = digest(" ".join(text.lower().split()))
        paragraphs = [digest(p.lower()) for p in text.split("\n") if len(p) > 80]
        return key, paragraphs

    def _load(self, path):
        end = 0
        with open(path, "rb") as file:
            for line in file:
                if not line.endswith(b"\n"):
                    break  # half-written line from a crash
                row = json.loads(line)
                key, paragraphs = self._fingerprint(row["text"])
                self.seen.add(key)
                self.seen.update(paragraphs)
                self.urls.add(row["url"])
                self.docs += 1
                end += len(line)
        os.truncate(path, end)
        self.size += end

    def _file(self, split):
        file = self.files.get(split)
        if file is None or file.tell() >= self.shard_size:
            if file:
                file.close()
            shards = sorted(self.folder.glob(f"{split}-*.jsonl"))
            number = len(shards)
            if shards and shards[-1].stat().st_size < self.shard_size:
                number -= 1
            file = self.files[split] = open(self.folder / f"{split}-{number:05d}.jsonl", "ab")
        return file

    def add(self, text, url, source):
        if self.done or url in self.urls or not self.topic.matches(text):
            return False
        text = clean(text)
        if not good_quality(text):
            return False
        key, paragraphs = self._fingerprint(text)
        repeated = sum(p in self.seen for p in paragraphs)
        if key in self.seen or (paragraphs and repeated / len(paragraphs) > 0.6):
            return False  # exact or near duplicate
        self.seen.add(key)
        self.seen.update(paragraphs)
        self.urls.add(url)
        record = json.dumps({"text": text, "url": url, "source": source}, ensure_ascii=False)
        line = (record + "\n").encode("utf-8", "replace")
        self._file("val" if key % 50 == 0 else "train").write(line)
        self.size += len(line)
        self.docs += 1
        self.bar.update(len(line))
        return True

    def state(self):
        path = self.folder / "state.json"
        return json.loads(path.read_text()) if path.exists() else {}

    def checkpoint(self, **changes):
        for file in self.files.values():
            file.flush()
        temp = self.folder / "state.tmp"
        temp.write_text(json.dumps({**self.state(), **changes}))
        temp.replace(self.folder / "state.json")

    def close(self):
        for file in self.files.values():
            file.close()
        self.bar.close()


# ---------- source 1: pre-crawled corpus ----------

def run_corpus(writer, name):
    from datasets import get_dataset_config_names, load_dataset

    state = writer.state()
    finished = state.get("finished", [])
    dumps = sorted((c for c in get_dataset_config_names(name) if c.startswith("CC-MAIN")), reverse=True)
    for dump in dumps:  # newest crawl first
        if dump in finished:
            continue
        rows = load_dataset(name, dump, split="train", streaming=True)
        if state.get("dump") == dump and state.get("position"):
            rows.load_state_dict(state["position"])
        writer.bar.set_description(dump)
        for count, row in enumerate(rows, 1):
            writer.add(row["text"], row["url"], "fineweb")
            if writer.done or count % 10_000 == 0:
                writer.checkpoint(dump=dump, position=rows.state_dict())
            if writer.done:
                return
        finished.append(dump)
        writer.checkpoint(finished=finished, dump=None, position=None)


# ---------- source 2: live web crawl ----------

def extract(body, url):
    """CPU-heavy parsing, run in a worker process."""
    text = trafilatura.extract(body, url=url, include_comments=False, favor_precision=True) or ""
    language = py3langid.classify(text[:3000])[0] if text else ""
    try:
        document = lxml.html.fromstring(body)
        document.make_links_absolute(url, handle_failures="discard")
        links = [a.get("href") for a in document.iterfind(".//a[@href]")]
    except Exception:
        links = []
    return text, language, links


def search(query):
    from ddgs import DDGS
    try:
        return [result["href"] for result in DDGS().text(query, max_results=50)]
    except Exception as error:
        tqdm.write(f"Search failed for {query!r}: {error}")
        return []


async def read_limited(response, limit):
    body = bytearray()
    async for chunk in response.content.iter_chunked(65536):
        body += chunk
        if len(body) > limit:
            return None
    return bytes(body)


class Crawler:
    def __init__(self, writer, args):
        self.writer, self.args = writer, args
        self.queues = OrderedDict()  # host -> URLs waiting
        self.ready, self.busy, self.robots = {}, set(), {}
        self.inflight = set()
        self.per_site = Counter(urlsplit(u).netloc.lower() for u in writer.urls)
        state = writer.state()
        self.seen = set(state.get("visited", [])) | writer.urls
        for url in state.get("frontier", []):
            self.push(url)

    def push(self, url):
        try:
            url = urldefrag(url)[0]
            parts = urlsplit(url)
        except ValueError:
            return
        host = parts.netloc.lower()
        site = host.removeprefix("www.")
        if (parts.scheme not in ("http", "https") or url in self.seen
                or any(site == s or site.endswith("." + s) for s in SKIP_SITES)
                or SKIP_EXT.search(parts.path) or self.per_site[host] >= self.args.max_per_site):
            return
        queue = self.queues.setdefault(host, deque())
        if len(queue) < 200:
            self.seen.add(url)
            if any(k in url.lower() for k in self.writer.topic.keywords):
                queue.appendleft(url)  # likely on topic: fetch sooner
            else:
                queue.append(url)

    def pop(self):
        now = time.monotonic()
        for host, queue in self.queues.items():
            if host not in self.busy and self.ready.get(host, 0) <= now:
                break
        else:
            return None
        url = queue.popleft()
        if queue:
            self.queues.move_to_end(host)
        else:
            del self.queues[host]
        self.busy.add(host)
        self.inflight.add(url)
        return host, url

    async def rules(self, session, url):
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        if base not in self.robots:
            text = "User-agent: *\nDisallow: /"  # unreachable or server error: stay out
            try:
                async with session.get(base + "/robots.txt") as response:
                    if response.status < 400:
                        text = (await read_limited(response, 500_000) or b"").decode("utf-8", "ignore")
                    elif response.status < 500:
                        text = ""  # no robots.txt: allowed
            except (aiohttp.ClientError, asyncio.TimeoutError):
                pass
            self.robots[base] = Protego.parse(text)
        return self.robots[base]

    async def fetch(self, session, pool, host, url):
        delay = self.args.delay
        try:
            rules = await self.rules(session, url)
            if not rules.can_fetch(url, USER_AGENT):
                return
            delay = max(delay, rules.crawl_delay(USER_AGENT) or 0)
            async with session.get(url, allow_redirects=False) as response:
                if response.status in (429, 503):
                    delay = max(delay, 60)  # the site asked us to slow down
                elif response.status in (301, 302, 303, 307, 308):
                    self.push(urljoin(url, response.headers.get("Location", "")))
                if response.status != 200 or "html" not in response.headers.get("Content-Type", ""):
                    return
                body = await read_limited(response, MAX_PAGE_BYTES)
            if body is None:
                return
            loop = asyncio.get_running_loop()
            text, language, links = await loop.run_in_executor(pool, extract, body, url)
            if language == self.args.lang and self.writer.add(text, url, "web"):
                self.per_site[host] += 1
            if self.writer.topic.mentions(body.decode("utf-8", "ignore").lower()):
                for link in links:
                    self.push(link)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            pass  # dead links are normal
        except Exception as error:
            tqdm.write(f"{url}: {error!r}")
        finally:
            self.ready[host] = time.monotonic() + delay
            self.busy.discard(host)
            self.inflight.discard(url)

    def save(self):
        frontier = [*self.inflight, *(url for queue in self.queues.values() for url in queue)]
        self.writer.checkpoint(frontier=frontier, visited=list(self.seen.difference(frontier)))

    async def run(self, seeds):
        for url in seeds:
            self.push(url)
        queries = deque()
        if not self.args.no_search:
            words = [self.args.topic, *self.writer.topic.keywords]
            queries.extend(dict.fromkeys(f"{w} {s}".strip() for s in SEARCH_SUFFIXES for w in words))

        async def discover(query):
            for url in await asyncio.to_thread(search, query):
                self.push(url)
            await asyncio.sleep(2)  # be gentle with the search engine

        tasks, searching, saved_at = set(), None, time.monotonic()
        timeout = aiohttp.ClientTimeout(total=20)
        # workers ignore Ctrl+C so the main process can save and exit cleanly
        with ProcessPoolExecutor(initializer=signal.signal, initargs=(signal.SIGINT, signal.SIG_IGN)) as pool:
            async with aiohttp.ClientSession(headers={"User-Agent": USER_AGENT}, timeout=timeout) as session:
                try:
                    while not self.writer.done:
                        while len(tasks) < self.args.concurrency and (job := self.pop()):
                            tasks.add(asyncio.create_task(self.fetch(session, pool, *job)))
                        if searching is None or searching.done():
                            searching = None
                            if queries and len(self.queues) < self.args.concurrency:
                                searching = asyncio.create_task(discover(queries.popleft()))
                        if not (tasks or self.queues or queries or searching):
                            tqdm.write("Ran out of links before reaching the target size.")
                            break
                        if tasks:
                            _, tasks = await asyncio.wait(tasks, timeout=0.2, return_when=asyncio.FIRST_COMPLETED)
                        else:
                            await asyncio.sleep(0.2)
                        if time.monotonic() - saved_at > 60:
                            self.save()
                            saved_at = time.monotonic()
                finally:
                    self.save()
                    for task in tasks:
                        task.cancel()
                    if searching:
                        searching.cancel()


def main():
    parser = argparse.ArgumentParser(description="Build a training-ready dataset on a topic.")
    parser.add_argument("topic")
    parser.add_argument("--size", type=parse_size, default="1GB")
    parser.add_argument("--keywords", help="comma-separated words that mark a document as on topic")
    parser.add_argument("--source", choices=["auto", "web", "corpus"], default="auto")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--min-hits", type=int, default=4, help="keyword mentions needed per document")
    parser.add_argument("--shard-size", type=parse_size, default="100MB")
    parser.add_argument("--dataset", default="HuggingFaceFW/fineweb", help="corpus: Hugging Face dataset")
    parser.add_argument("--seeds", type=Path, help="web: file of start URLs, one per line")
    parser.add_argument("--no-search", action="store_true", help="web: crawl only from --seeds")
    parser.add_argument("--lang", default="en", help="web: language to keep")
    parser.add_argument("--concurrency", type=int, default=40, help="web: parallel requests")
    parser.add_argument("--delay", type=float, default=1.0, help="web: seconds between hits on one site")
    parser.add_argument("--max-per-site", type=int, default=2000, help="web: documents per site")
    args = parser.parse_args()

    keywords = [k.strip() for k in (args.keywords or args.topic).split(",") if k.strip()]
    folder = args.out or Path("data") / re.sub(r"\W+", "_", args.topic.lower())
    source = args.source
    if source == "auto":
        source = "web" if args.seeds or args.size < parse_size("200MB") else "corpus"
    seeds = args.seeds.read_text().split() if args.seeds else []
    print(f"Source: {source} | keywords: {', '.join(keywords)} | output: {folder}/")

    writer = Writer(folder, Topic(keywords, args.min_hits), args.size, args.shard_size)
    try:
        if source == "corpus":
            run_corpus(writer, args.dataset)
        else:
            asyncio.run(Crawler(writer, args).run(seeds))
    except KeyboardInterrupt:
        tqdm.write("Stopped. Run the same command again to resume.")
    finally:
        writer.close()
    print(f"{writer.docs:,} documents, {writer.size / 1024 ** 2:,.2f} MB in {folder}/")


if __name__ == "__main__":
    main()
