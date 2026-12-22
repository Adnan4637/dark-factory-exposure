"""`Api` for the stage 1 checks kept as a regression: it drops `"ecosystem": "plain"`."""
import api


class Api(api.Api):
    def __init__(self, base_url: str, limit: float = api.LIMIT, legacy: bool = True):
        super().__init__(base_url, limit, legacy)
