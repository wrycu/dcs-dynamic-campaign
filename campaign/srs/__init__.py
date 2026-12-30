"""SRS (DCS-SimpleRadioStandalone) for the campaign: a client of its own (client.py, packet.py) and text to speech (speaker.py, a
program of its own). What's said, and when: campaign/radio.py."""
from .client import DEFAULT_PORT, Radio, SrsClient, SrsError
from .packet import Modulation, VoicePacket

__all__ = ["DEFAULT_PORT", "Modulation", "Radio", "SrsClient", "SrsError", "VoicePacket"]
