from voice_service.registry import STYLES, load_voices
def test_styles_exact():
    assert STYLES == {"teacher_warm": "Speak warmly and expressively, like a friendly teacher in conversation, at a relaxed, unhurried pace with clear pauses between sentences and natural rises and falls in pitch."}
def test_load_voices(tmp_path):
    for name, files in {"reuben": {"ref.wav": b"x", "ref.txt": b"Ref words.\n"}, "Bad Name": {"ref.wav": b"x", "ref.txt": b"y"},
                        "notext": {"ref.wav": b"x", "ref.txt": b"  "}, "nowav": {"ref.txt": b"y"}}.items():
        (tmp_path / name).mkdir()
        for f, data in files.items(): (tmp_path / name / f).write_bytes(data)
    v = load_voices(tmp_path)
    assert list(v) == ["reuben"] and v["reuben"].ref_text == "Ref words." and v["reuben"].ref_wav == tmp_path / "reuben" / "ref.wav"
def test_voice_repr_hides_ref_text(tmp_path):
    from voice_service.registry import Voice
    v = Voice("reuben", tmp_path / "ref.wav", "SENTINEL-REF-TRANSCRIPT")
    assert "SENTINEL-REF-TRANSCRIPT" not in repr(v)
