"""Curated, offline disaster-management guidance for Tactical Copilot."""

from dataclasses import dataclass
import re
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class KnowledgeTopic:
    title: str
    keywords: Tuple[str, ...]
    guidance: Tuple[str, ...]
    references: Tuple[str, ...]


KNOWLEDGE_TOPICS = (
    KnowledgeTopic(
        title="Floods",
        keywords=(
            "flood",
            "floods",
            "flooding",
            "floodwater",
            "rising water",
            "flash flood",
            "flash floods",
        ),
        guidance=(
            "Move to higher ground and follow official evacuation instructions.",
            "Never walk, swim, or drive through floodwater; avoid bridges and fast-moving water.",
            "If trapped, move to the safest high level available and signal for help without entering the water.",
        ),
        references=("Ready.gov — Floods", "National Weather Service — Flood Safety"),
    ),
    KnowledgeTopic(
        title="Earthquakes",
        keywords=(
            "earthquake",
            "earthquakes",
            "quake",
            "aftershock",
            "aftershocks",
            "tremor",
        ),
        guidance=(
            "Indoors, drop, cover, and hold on; protect your head and stay away from glass.",
            "Outdoors, move to an open area away from buildings, trees, and utility wires.",
            "After shaking stops, check for immediate hazards, expect aftershocks, and avoid damaged structures.",
        ),
        references=("Ready.gov — Earthquakes", "USGS — Earthquake Hazards"),
    ),
    KnowledgeTopic(
        title="Fires",
        keywords=("fire", "fires", "wildfire", "wildfires", "smoke", "house fire"),
        guidance=(
            "Leave by the safest available exit, stay low if there is smoke, and close doors behind you.",
            "Follow evacuation orders early and move away from the fire and smoke.",
            "Do not re-enter a burning or evacuated area until authorities say it is safe.",
        ),
        references=("Ready.gov — Wildfires", "U.S. Fire Administration — Fire Safety"),
    ),
    KnowledgeTopic(
        title="Landslides",
        keywords=("landslide", "landslides", "mudslide", "debris flow", "slope failure"),
        guidance=(
            "If a slide is occurring and you can move safely, get out of its path and toward stable ground.",
            "Watch for new ground cracks, leaning trees, unusual water changes, or rumbling, and heed local warnings.",
            "Stay clear of slide areas afterward; additional movement and damaged utilities may remain hazardous.",
        ),
        references=("USGS — Landslide Hazards Program",),
    ),
    KnowledgeTopic(
        title="Cyclones and hurricanes",
        keywords=(
            "cyclone",
            "cyclones",
            "hurricane",
            "hurricanes",
            "typhoon",
            "typhoons",
            "tropical storm",
            "storm surge",
        ),
        guidance=(
            "Follow official forecasts and evacuation orders; use a sturdy shelter away from windows.",
            "Keep a charged phone, essential medication, water, and needed supplies with you if sheltering.",
            "Do not go outside during a lull or enter floodwater; wait for an official all-clear.",
        ),
        references=("Ready.gov — Hurricanes", "NOAA National Hurricane Center — Prepare"),
    ),
    KnowledgeTopic(
        title="Disaster preparedness",
        keywords=(
            "preparedness",
            "prepare",
            "preparing",
            "emergency kit",
            "go bag",
            "family plan",
            "evacuation plan",
            "emergency plan",
        ),
        guidance=(
            "Make a household communication and meeting plan, and identify more than one safe exit route.",
            "Keep essential medication, water, food, a light source, a radio, and copies of key information ready.",
            "Plan for children, older adults, people with disabilities, and pets; review and practice the plan.",
        ),
        references=("Ready.gov — Make a Plan", "Ready.gov — Build a Kit"),
    ),
    KnowledgeTopic(
        title="Emergency response",
        keywords=(
            "emergency response",
            "first aid",
            "evacuation",
            "responders",
            "emergency services",
            "after a disaster",
        ),
        guidance=(
            "Protect life and scene safety first; contact local emergency services for immediate danger.",
            "Share the exact location, observed hazards, people needing help, and a safe access route.",
            "Give first aid only within your training and do not enter unsafe buildings, water, or fire areas.",
        ),
        references=("FEMA — National Incident Management System", "American Red Cross — Emergency Preparedness"),
    ),
    KnowledgeTopic(
        title="Rescue coordination",
        keywords=(
            "rescue coordination",
            "rescue team",
            "rescue teams",
            "search and rescue",
            "dispatch",
            "deployment",
            "mission",
        ),
        guidance=(
            "Report requests through the authorized dispatcher or incident coordinator; do not self-deploy.",
            "Give responders a verified location, immediate hazards, access constraints, and the specific need.",
            "Maintain check-in and task accountability through the designated coordinator.",
        ),
        references=("FEMA — National Incident Management System",),
    ),
    KnowledgeTopic(
        title="Hospital and shelter coordination",
        keywords=(
            "hospital",
            "hospitals",
            "shelter",
            "shelters",
            "bed availability",
            "shelter capacity",
            "medical facility",
        ),
        guidance=(
            "Confirm facility status, capacity, accessibility, and acceptance through authorized local channels before referral.",
            "Share only verified needs and information required for coordination.",
            "This assistant has no live hospital, shelter, bed, or occupancy status.",
        ),
        references=("FEMA — National Incident Management System",),
    ),
    KnowledgeTopic(
        title="Emergency resource allocation",
        keywords=(
            "resource allocation",
            "resource allocations",
            "allocate resources",
            "resources",
            "supplies",
            "inventory",
            "equipment",
        ),
        guidance=(
            "Base allocation on verified requests, life-safety needs, access, and confirmed inventory.",
            "Record the requester, item, quantity, destination, status, and authorized approval.",
            "This assistant cannot see live stock, team locations, or deployment status and does not dispatch resources.",
        ),
        references=("FEMA — National Incident Management System",),
    ),
)

_LIVE_INFORMATION_TERMS = (
    "available now",
    "availability",
    "current",
    "currently",
    "right now",
    "near me",
    "nearest",
    "contact number",
    "phone number",
    "how many",
    "where are the teams",
    "live weather",
    "weather today",
)
_FOLLOW_UP_TERMS = (
    "what about",
    "how about",
    "what next",
    "what should we do next",
    "after that",
    "and then",
)


class LocalKnowledgeAssistant:
    """Answers from curated general guidance without external providers."""

    @staticmethod
    def _matching_topics(text: str) -> List[KnowledgeTopic]:
        ranked = []
        for index, topic in enumerate(KNOWLEDGE_TOPICS):
            matches = sum(
                1
                for keyword in topic.keywords
                if re.search(
                    rf"(?<!\w){re.escape(keyword)}(?!\w)",
                    text,
                    re.IGNORECASE,
                )
            )
            if matches:
                ranked.append((matches, -index, topic))
        ranked.sort(reverse=True)
        return [topic for _matches, _index, topic in ranked[:2]]

    @staticmethod
    def _is_greeting(query: str) -> bool:
        return bool(
            re.search(
                r"\b(?:hello|hi|hey|introduce yourself|who are you)\b",
                query,
                re.IGNORECASE,
            )
        )

    @staticmethod
    def _history_context(history: Optional[List[Dict[str, str]]]) -> str:
        if not history:
            return ""
        user_messages = [
            message.get("content", "")
            for message in history
            if message.get("role") == "user"
            and isinstance(message.get("content"), str)
        ]
        return " ".join(user_messages[-2:])

    def answer(
        self,
        query: str,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> str:
        if not isinstance(query, str) or not query.strip():
            return self._insufficient_information()

        topics = self._matching_topics(query)
        if (
            not topics
            and len(query.split()) <= 10
            and any(term in query.casefold() for term in _FOLLOW_UP_TERMS)
        ):
            topics = self._matching_topics(
                f"{self._history_context(history)} {query}"
            )

        if not topics and self._is_greeting(query):
            return (
                "Hello. I am GeoGuardian AI's Local Knowledge Assistant. I provide "
                "general disaster-preparedness and response guidance from an offline "
                "knowledge base. I do not provide live conditions or dispatch responders. "
                "For life-threatening emergencies, contact your local emergency services."
            )
        if not topics:
            return self._insufficient_information()

        sections = []
        references = []
        for topic in topics:
            bullets = "\n".join(f"- {item}" for item in topic.guidance)
            sections.append(f"{topic.title} — general safety guidance:\n{bullets}")
            references.extend(topic.references)

        response = "\n\n".join(sections)
        if any(term in query.casefold() for term in _LIVE_INFORMATION_TERMS):
            response = (
                "I cannot verify live weather, emergency contacts, facility availability, "
                "resource counts, or team locations. "
                + response
            )
        response += (
            "\n\nThis is general safety guidance, not live local or operational information. "
            "For life-threatening emergencies, contact your local emergency services."
        )
        if references:
            response += "\nGeneral references: " + "; ".join(dict.fromkeys(references)) + "."
        return response

    @staticmethod
    def _insufficient_information() -> str:
        return (
            "I do not have enough information in the local knowledge base to answer that. "
            "It covers floods, earthquakes, fires, landslides, cyclones, preparedness, "
            "emergency response, rescue coordination, hospitals and shelters, and resource "
            "allocation. I cannot verify live local conditions or operational details. "
            "For life-threatening emergencies, contact your local emergency services."
        )
