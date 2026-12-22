"""`Api` for the stage 1 checks kept as a regression: it drops what later stages added."""
import api


class Api(api.Api):
    def __init__(self, base_url: str, limit: float = api.LIMIT, legacy: int = 1):
        super().__init__(base_url, limit, legacy)
