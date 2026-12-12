"""Trusted playback metadata kept separate from other speakers' room chat."""

import re
from html import unescape


def current_media_query(query: str) -> bool:
    if re.fullmatch(r"what(?:'s| is) (?:the )?title[.!?]*", query.strip(), re.I):
        return True
    return bool(
        re.search(
            r"\b(?:currently playing|now playing|playing now|current (?:movie|film|show|video|title)|"
            r"this (?:movie|film|show|episode|video|one)|what(?:'s| is) playing|what are we watching|"
            r"what (?:movie|film|show) (?:is this|are we watching))\b",
            query,
            re.I,
        )
    )


def playback_snapshot(video: dict | None) -> dict | None:
    if not video or not isinstance(video.get("title"), str):
        return None
    raw = " ".join(unescape(re.sub(r"<[^>]*>", "", video["title"])).split())[:500]
    if not raw or raw.casefold() == "unknown":
        return None
    title = re.sub(r"\.(?:mkv|mp4|avi|webm)$", "", raw, flags=re.I).strip()
    year_match = re.search(r"\s*[\[(]((?:18|19|20)\d{2})[\])]\s*$", title)
    year = int(year_match[1]) if year_match else None
    if year_match:
        title = title[: year_match.start()].strip()
    commentary = re.match(r"^(?:rifftrax|mst3k)\s*(?::|presents\s*:)?\s*", title, re.I)
    if commentary:
        title = title[commentary.end() :]
        title = re.sub(r"^(?:presents\s*:\s*)+", "", title, flags=re.I)
    title = title.strip(" -:")
    if not title or not re.search(r"[A-Za-z0-9]", title):
        return None
    display = re.sub(r"(?:Presents:\s*){2,}", "Presents: ", raw, flags=re.I)
    return {
        "display_title": display,
        "title": title,
        "year": year,
        "commentary_wrapper": bool(commentary),
    }
