"""Felles feiltype: en melding som er trygg å vise til brukeren."""


class BrukerFeil(Exception):
    def __init__(self, melding, status=400):
        super().__init__(melding)
        self.melding = melding
        self.status = status
