"""Audio-to-MIDI & Stem Splitter engine for Stellar Theory Studio (ST-12)."""

from .audio_io import detect_tempo
from .chord_detector import detect_chords_to_midi
from .drum_detector import detect_drums_to_midi
from .melody_detector import detect_melody_to_midi
from .midi_writer import MidiMarker, MidiNote, MidiTrackSpec, write_midi_file
from .stem_splitter import detect_stem_backends, split_audio_stems

__all__ = [
    "MidiMarker",
    "MidiNote",
    "MidiTrackSpec",
    "write_midi_file",
    "detect_stem_backends",
    "detect_tempo",
    "split_audio_stems",
    "detect_chords_to_midi",
    "detect_melody_to_midi",
    "detect_drums_to_midi",
]
