from app.pipeline.answer_release import validated_answer_chunks


def test_chunks_join_to_the_same_answer():
    answer = "An X-ray is more useful after a hard fall, twist, or blow."
    parts = validated_answer_chunks(answer, width=12)
    assert "".join(parts) == answer
    visible = ""
    for part in parts:
        visible += part
        assert answer.startswith(visible)


def test_empty_answer_releases_nothing():
    assert validated_answer_chunks("") == []
