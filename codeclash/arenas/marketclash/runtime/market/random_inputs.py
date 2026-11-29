"""Versioned, event-addressed exogenous draws. Legacy traders never use this class."""

import json
import random


class EventRandom:
    def __init__(self, seed: int, participant: str):
        self.seed = seed
        self.participant = participant

    def at(self, step: int, event: str, index: int = 0) -> random.Random:
        key = json.dumps(["keyed_v1", self.seed, self.participant, step, event, index], separators=(",", ":"))
        return random.Random(key)
