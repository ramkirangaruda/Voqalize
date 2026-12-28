"""The screen commands the co-pilot sends to the page.

Each class is a Voqalize ``Action``: the fields are the payload and the wire name
is pinned with ``name=`` so a rename cannot silently break the page. In a voice
call they travel as RTVI ``ui-command`` messages; in text mode the same objects
are returned as JSON by ``/api/chat``, and the page handles both the same way.
"""

from __future__ import annotations

from voqalize.sdk import Action


class ShowRoute(Action, name="show_route"):
    truck_id: str
    points: list[list[float]]
    roads: list[str]
    km: float
    minutes: int
    rerouted: bool = False
    avoided: list[str] = []
    destination: str = ""


class FocusMap(Action, name="focus_map"):
    lat: float
    lng: float
    zoom: int = 13


class ShowWarning(Action, name="show_warning"):
    level: str  # info | warn | danger
    title: str
    body: str
    restriction_id: str | None = None


class ConfirmReport(Action, name="confirm_report"):
    kind: str
    value: float | None
    label: str
    lat: float
    lng: float


class AskConfirm(Action, name="ask_confirm"):
    """A yes/no question on screen ("Should I start the trip?"), so in a loud cab the
    driver can tap instead of shouting. The buttons send the words yes or no."""

    question: str


class ClearCard(Action, name="clear_card"):
    pass


class AddHazardPin(Action, name="add_hazard_pin"):
    id: str
    kind: str
    value: float | None
    lat: float
    lng: float
    note: str
    reported_by: str | None


class SetLanguage(Action, name="set_language"):
    lang: str


class TripState(Action, name="trip_state"):
    status: str


class FleetFilter(Action, name="fleet_filter"):
    truck_ids: list[str]
    metric: str
    title: str


class FleetFocus(Action, name="fleet_focus"):
    truck_id: str


def action_json(a: Action) -> dict:
    """The same ``{command, payload}`` shape Voqalize puts on the wire."""
    return {"command": type(a).__voqal_action__, "payload": a.model_dump(by_alias=True, mode="json")}


class PlayMusic(Action, name="play_music"):
    """Open a station in the driver's own music app (app/music.py). ``autoplay`` is set when
    the driver asked by voice: the phone app then asks the music app to play the search at
    once. ``choices`` (other picks) are sent only while the truck is stopped."""

    station: str
    title: str
    query: str
    reason: str = ""
    provider: str = "youtube_music"
    links: dict[str, str] = {}
    autoplay: bool = False
    moving: bool = False
    choices: list[dict] = []


class MusicControl(Action, name="music_control"):
    """pause | resume | next_song: sent to whatever music app is playing (media keys)."""

    op: str


class MusicPrefs(Action, name="music_prefs"):
    """The driver's music taste changed; the page refreshes its music panel."""

    prefs: dict
class ShowFood(Action, name="show_food"):
    """Food stops along the route on screen (the driver asked where to eat, or a meal is
    coming up): the pick for the next meal and the good stops ahead, nearest first."""

    stops: list[dict] = []
    meal: dict | None = None
    focus_id: str | None = None
