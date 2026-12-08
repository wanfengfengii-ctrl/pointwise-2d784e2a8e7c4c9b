import json

from tests.support import Lab, observation, sample


def main():
    fixture = sample("lens")
    session = fixture["lesson"]["session"]
    with Lab() as lab:
        for slide in fixture["slides"]:
            assert lab.post("/slides", **slide)["status"] == "registered"
        frozen = lab.post("/lessons", **fixture["lesson"])
        loaded = lab.post("/load", manifest=frozen["manifest"])
        assert loaded["version"] == "wide" and loaded["center"] == [0, 0]
        starts = [lab.post("/moves", **move) for move in fixture["moves"]]
        assert [start["status"] for start in starts] == ["started", "started"]
        assert lab.close("lens-baseline", session=session)["status"] == "closing_pending"
        walk = [lab.step(axis, session=session)["observation"] for axis in "yxx"]
        expected_walk = [observation(1, 0, 1, "Y", "y"), observation(2, 1, 1, "X", "x"),
                         observation(3, 2, 1, "X", "x")]
        assert walk == expected_walk
        signed = lab.close("lens-baseline", session=session)
        assert signed == {"status": "signed", "record": {
            "receipt_id": "lens-baseline", "session": session, "through_sequence": 3,
            "walk": expected_walk, "coverage": [[0, 1], [1, 1], [2, 1]], "coverage_count": 3,
        }}
        lab.restart()
        assert lab.get("/records", receipt_id="lens-baseline")["record"] == signed["record"]
        print(json.dumps(signed["record"], ensure_ascii=False))


if __name__ == "__main__":
    main()
