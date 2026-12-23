"""Requests as people say them, with a stand-in for the Music Assistant server."""
from unittest.mock import MagicMock

import pytest
from mediavocab import MediaType, Signals

from ovos_media_provider_mass import MAssMediaProvider


TRACKS = [("Snowman", "Sia"), ("Wonderwall", "Oasis"), ("Thriller", "Michael Jackson")]


def search(title, lang="en-US", tracks=TRACKS):
    provider = MAssMediaProvider({"url": "http://mass.test"})
    api = provider._api = MagicMock()
    api.search_media.return_value = {"tracks": [
        {"media_type": "track", "name": name, "is_playable": True, "uri": f"library://track/{i}",
         "artists": [{"name": artist}], "album": {"name": ""}} for i, (name, artist) in enumerate(tracks)]}
    return provider.search(Signals(title=title, medium=MediaType.MUSIC), lang), api


def sent(title, lang):
    calls = search(title, lang)[1].search_media.call_args_list
    return calls[0].args[0] if calls else None



@pytest.mark.parametrize("lang,title,query", [
    ("en-US", "queen on music assistant", "queen"),
    ("pt-PT", "queen no music assistant", "queen"),
    ("es-ES", "queen en music assistant", "queen"),
    ("fr-FR", "queen sur music assistant", "queen"),
    ("de-DE", "queen auf music assistant", "queen"),
    ("it-IT", "queen su music assistant", "queen"),
    ("nl-NL", "queen op music assistant", "queen"),
    ("ca-ES", "queen en music assistant", "queen"),
    ("gl-ES", "queen en music assistant", "queen"),
    ("da-DK", "queen på music assistant", "queen"),
    ("pl-PL", "queen na music assistant", "queen"),
    ("ru-RU", "queen на music assistant", "queen"),
    ("en-US", "music assistant", None),
    ("en-US", "queen", "queen"),
])
def test_the_name_of_the_service_is_not_searched(lang, title, query):
    assert sent(title, lang) == query


@pytest.mark.parametrize("title,best", [
    ("thriller by michael jackson", "Thriller"),
    ("michael jackson thriller", "Thriller"),
    ("thriller on music assistant", "Thriller"),
    ("oasis on music assistant", "Wonderwall"),
])
def test_the_title_and_the_artist_give_the_score(title, best):
    """The pipeline drops a result below 0.5."""
    scores = {r.work.title: r.match_confidence for r in search(title)[0]}
    assert scores.pop(best) >= 0.7
    assert max(scores.values()) < 0.5


@pytest.mark.parametrize("title,best", [
    ("music assistant sessions", "Music Assistant Sessions"),
    ("sessions on music assistant", "Sessions"),
    ("sessions", "Sessions"),
    ("music assistant thriller", "Thriller"),
])
def test_a_title_can_contain_the_name_of_the_service(title, best):
    tracks = [("Sessions", "Sia"), ("Music Assistant Sessions", "Oasis"), ("Thriller", "Michael Jackson")]
    results = search(title, tracks=tracks)[0]
    assert max(results, key=lambda r: r.match_confidence).work.title == best
