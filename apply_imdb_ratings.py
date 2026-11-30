#!/usr/bin/env python3
"""Set every list item's `rating` to its IMDb rating.

Covers every list file under dump/ (newDump, the flat lists and tvshow).
Each item's IMDb id comes from TMDB external_ids (cached in .imdb-id-cache.json,
seeded from .tmdb-images-cache.json). The rating comes from IMDb's official
title.ratings.tsv dataset (https://datasets.imdbws.com/title.ratings.tsv.gz).
Items with no IMDb id or no IMDb rating keep the rating they already had.
Only the rating field changes; file formatting is preserved.

Usage: python3 apply_imdb_ratings.py /path/to/title.ratings.tsv [--dry-run]
"""

import concurrent.futures as cf
import csv
import glob
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
ID_CACHE = os.path.join(ROOT, ".imdb-id-cache.json")
IMG_CACHE = os.path.join(ROOT, ".tmdb-images-cache.json")
KEY_SRC = os.path.join(ROOT, "..", "netflixScrape", "tmdb-lists.mjs")


def tmdb_key():
    if os.environ.get("TMDB_API_KEY"):
        return os.environ["TMDB_API_KEY"]
    return re.search(r'TMDB_API_KEY \|\| "([^"]+)"', open(KEY_SRC).read()).group(1)


def kind(item):
    return "tv" if item.get("type") in ("tv", "show") else "movie"


def fetch_imdb_id(key, k):
    media, tid = k.split(":")
    url = f"https://api.themoviedb.org/3/{media}/{tid}/external_ids?api_key={key}"
    for attempt in range(6):
        try:
            with urllib.request.urlopen(url, timeout=30) as res:
                return k, json.load(res).get("imdb_id") or None
        except urllib.error.HTTPError as err:
            if err.code == 404:
                return k, None
            if err.code == 429:
                time.sleep(0.5 * (attempt + 1))
                continue
            return k, "ERR"
        except Exception:
            time.sleep(0.5 * (attempt + 1))
    return k, "ERR"


def list_files():
    out = []
    for path in sorted(glob.glob(os.path.join(ROOT, "dump", "**", "*.json"), recursive=True)):
        raw = open(path, encoding="utf-8").read()
        try:
            data = json.loads(raw)
        except ValueError:
            continue
        if isinstance(data, list) and data and isinstance(data[0], dict) and "rating" in data[0] and "tmdbId" in data[0]:
            out.append((path, raw, data))
    return out


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    tsv, dry = sys.argv[1], "--dry-run" in sys.argv
    ratings = {}
    with open(tsv, encoding="utf-8") as fh:
        for row in csv.reader(fh, delimiter="\t"):
            if row[0] != "tconst":
                ratings[row[0]] = (float(row[1]), int(row[2]))
    print(f"IMDb ratings loaded: {len(ratings)}")

    files = list_files()
    print(f"list files: {len(files)}")
    ids = json.load(open(ID_CACHE)) if os.path.exists(ID_CACHE) else {}
    if os.path.exists(IMG_CACHE):
        for k, v in json.load(open(IMG_CACHE)).items():
            if isinstance(v, dict) and v.get("imdbId") and k not in ids:
                ids[k] = v["imdbId"]
    wanted = {f"{kind(it)}:{it['tmdbId']}" for _, _, data in files for it in data}
    todo = [k for k in wanted if k not in ids or ids[k] == "ERR"]
    print(f"unique titles: {len(wanted)}; IMDb ids to look up on TMDB: {len(todo)}")
    key = tmdb_key()
    with cf.ThreadPoolExecutor(12) as ex:
        for n, (k, v) in enumerate(ex.map(lambda k: fetch_imdb_id(key, k), todo), 1):
            ids[k] = v
            if n % 1000 == 0:
                print(f"  looked up {n}/{len(todo)}")
                json.dump(ids, open(ID_CACHE, "w"))
    json.dump(ids, open(ID_CACHE, "w"))

    stats = {"items": 0, "changed": 0, "same": 0, "no_imdb_id": 0, "no_imdb_rating": 0, "files_changed": 0}
    for path, raw, data in files:
        changed = False
        for it in data:
            stats["items"] += 1
            imdb = ids.get(f"{kind(it)}:{it['tmdbId']}")
            if not imdb or imdb == "ERR":
                stats["no_imdb_id"] += 1
                continue
            if imdb not in ratings:
                stats["no_imdb_rating"] += 1
                continue
            new = ratings[imdb][0]
            if it.get("rating") == new:
                stats["same"] += 1
            else:
                it["rating"] = new
                stats["changed"] += 1
                changed = True
        if changed and not dry:
            out = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            if raw.endswith("\n"):
                out += "\n"
            open(path, "w", encoding="utf-8").write(out)
            stats["files_changed"] += 1
    print(json.dumps(stats, indent=1))


if __name__ == "__main__":
    main()
