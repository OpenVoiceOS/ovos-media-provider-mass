"""OVOS MediaProvider plugin for Music Assistant.

Replaces the catalog/search half of the deprecated OCP skill
``ovos-skill-music-assistant``. Instead of answering ``ovos.common_play.query``
over the bus, this provider is loaded in-process by the OCP pipeline and its
:meth:`search` is called directly. Any request it cannot satisfy (no query, no
server configured, the server offline) yields an empty list.

All Music Assistant access is delegated to the ``py-music-assistant`` client and
its mediavocab bridge (``search_to_releases``), which yields
``mediavocab.Release`` objects. Each ``Release.uri`` is a
``library://<type>/<id>`` identifier that the companion
``ovos-media-plugin-mass`` audio backend resolves and plays.
"""
from os.path import dirname, join
from typing import ClassVar, List, Optional, Set

from ovos_spec_tools.resources import LocaleResources
from ovos_utils.log import LOG

from mediavocab import MediaType, Release, Signals
from mediavocab.text import fuzzy_ratio, token_sort_ratio
from ovos_plugin_manager.templates.media_provider import MediaProvider

from py_music_assistant import (
    SimpleHTTPMusicAssistantClient,
    search_to_releases,
)

from ovos_media_provider_mass.version import __version__  # noqa: F401


def confidence(query: str, title: str, artist: str = "") -> float:
    """How well ``query`` matches a title, an artist, or both together, 0.0-1.0.

    An artist alone gets 0.9 at most: many songs have the name of something else.
    """
    return max(fuzzy_ratio(query, title), 0.9 * fuzzy_ratio(query, artist),
               token_sort_ratio(query, f"{title} {artist}"))


def score_release(release: Release, signals: Signals) -> float:
    """Score a Release against the parsed request, in ``0.0``–``1.0``.

    :func:`confidence` of the title and artist is the base; a small bonus is added when
    the requested artist appears in the result and when the item is a Music
    Assistant favourite. The OCP pipeline ranks across providers, so only the
    relative order within this provider's results matters.
    """
    query = (signals.title or "").strip().lower()
    artist = (release.work.extra.get("artist") or "").lower()
    score = confidence(query, release.work.title, artist) if query else 0.5

    want_artist = (signals.artist or "").strip().lower()
    if artist and (want_artist or query):
        if (want_artist and want_artist in artist) or (query and artist in query):
            score = min(1.0, score + 0.1)
    if release.work.extra.get("favorite"):
        score = min(1.0, score + 0.1)
    return round(score, 3)


class MAssMediaProvider(MediaProvider):
    """Search a Music Assistant server and return ``mediavocab.Release`` playables.

    Serves the audio library types Music Assistant indexes — ``MUSIC``,
    ``RADIO``, ``PODCAST``, ``AUDIOBOOK`` — all consumed as audio streams.
    """

    name: ClassVar[str] = "music_assistant"

    #: library media types this provider can satisfy; a request for any other
    #: medium narrows to nothing and ``search`` returns ``[]``.
    SERVED_MEDIA: ClassVar[Set[MediaType]] = {
        MediaType.MUSIC,
        MediaType.RADIO,
        MediaType.PODCAST,
        MediaType.AUDIOBOOK,
    }

    def __init__(self, config: Optional[dict] = None):
        super().__init__(config)
        self._locale = LocaleResources(join(dirname(__file__), "locale"))
        self.url: str = (self.config.get("url") or "").strip()
        self.token: Optional[str] = self.config.get("token")
        self.max_results: int = int(self.config.get("max_results", 10))
        self._api: Optional[SimpleHTTPMusicAssistantClient] = None

    @property
    def api(self) -> Optional[SimpleHTTPMusicAssistantClient]:
        """Lazily-built client. Returns ``None`` when no server url is set."""
        if not self.url:
            return None
        if self._api is None:
            self._api = SimpleHTTPMusicAssistantClient(self.url, token=self.token)
        return self._api

    def _queries(self, title: str, lang: str) -> List[str]:
        """The texts to compare with a result: "queen on music assistant" gives ["queen"].

        Without a preposition the name can be a part of the title, so "music assistant sessions"
        gives itself and "sessions". Nothing for the name alone.
        """
        # a language without the file uses the English one: it is a brand name
        voc_lang = lang if self._locale.voc_list("mass", lang) else "en-US"
        title = " ".join(title.split())
        short = " ".join(self._locale.remove_voc(title, "mass", voc_lang).split())
        with_preposition = tuple(f" {s}" for s in self._locale.voc_list("mass", voc_lang)
                                 if s != "music assistant")
        if not short or title.lower().endswith(with_preposition):
            return [short] if short else []
        return list(dict.fromkeys((title, short)))

    def search(self, signals: Signals, lang: str = "en-us", *,
               supported_playback_types: Optional[Set[str]] = None,
               blocked_genres: Optional[Set[str]] = None,
               region: Optional[str] = None,
               session_id: Optional[str] = None) -> List[Release]:
        """Search Music Assistant for ``signals.title`` and return scored Releases.

        When ``signals.medium`` names a specific type this provider serves, the
        results are narrowed to that type; otherwise all playable results are
        returned. Each result's ``match_confidence`` is set by
        :func:`score_release`. Returns ``[]`` when there is no query, no server
        configured, or the server is unreachable.
        """
        queries = self._queries(signals.title or "", lang)
        if not queries or self.api is None:
            return []

        found = {}
        for query in queries:
            try:
                res = self.api.search_media(query, limit=self.max_results)
            except Exception:
                LOG.exception(f"Music Assistant search failed for query: {query!r}")
                continue
            for rel in search_to_releases(res):
                found.setdefault(rel.uri, rel)

        medium = signals.medium
        narrow = medium in self.SERVED_MEDIA  # a specific type we serve was requested

        out: List[Release] = []
        for rel in found.values():
            if narrow and rel.work.media_type != medium:
                continue
            # one point less for the second text: on a tie the full title wins
            rel.match_confidence = max(
                score_release(rel, signals.model_copy(update={"title": q})) - i / 100
                for i, q in enumerate(queries))
            out.append(rel)
        return out
