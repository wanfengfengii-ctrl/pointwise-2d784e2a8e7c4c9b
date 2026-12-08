"""Published lens-change 口径: policy=auto.

Runs the exact ``samples/lens.json`` scenario from LENS.md against a loopback
service and asserts the auto outcome: the order switches at the application
center [0,0] (the first qualified position), the instinctful Y-first trial is
refused with 202 without moving, and X-Y-X then completes all three walked
cells under ``detail``. The signed lens ledger is printed.
"""

import json

from tests.support import Lab, observation, sample


def prepare_lens(lab: Lab):
    fixture = sample("lens")
    for slide in fixture["slides"]:
        assert lab.post("/slides", **slide)["status"] in ("registered", "reused")
    frozen = lab.post("/lessons", **fixture["lesson"])
    loaded = lab.post("/load", manifest=frozen["manifest"])
    assert loaded["version"] == "wide" and loaded["center"] == [0, 0]
    starts = [lab.post("/moves", **move) for move in fixture["moves"]]
    assert [start["status"] for start in starts] == ["started", "started"]
    return fixture


def main():
    fixture = sample("lens")
    session = fixture["lesson"]["session"]
    with Lab(lens_policy="auto") as lab:
        prepare_lens(lab)

        order = lab.lens_change()
        assert order == {
            "session": session, "request_id": "L",
            "from_version": "wide", "to_version": "detail",
            "policy": "auto", "status": "switched", "can_switch": False,
            "receipt": {
                "session": session, "request_id": "L",
                "from_version": "wide", "to_version": "detail",
                "center": [0, 0], "after_sequence": 0,
            },
        }, order
        assert lab.view(session)["version"] == "detail"
        assert lab.view(session)["center"] == [0, 0]

        # Y first would land on [0,1], blank in detail: trial refused (202),
        # lens center and walk sequence stay unchanged.
        blocked = lab.call("POST", "/step", payload={"session": session, "axis": "y"}, expect=202)
        assert blocked["status"] == "switched" and blocked["request_id"] == "L", blocked
        assert lab.view(session)["center"] == [0, 0]

        walk = [
            lab.step("x", session=session)["observation"],
            lab.step("y", session=session)["observation"],
            lab.step("x", session=session)["observation"],
        ]
        expected_walk = [
            {**observation(1, 1, 0, "X", "x"), "version": "detail"},
            {**observation(2, 1, 1, "Y", "y"), "version": "detail"},
            {**observation(3, 2, 1, "X", "x"), "version": "detail"},
        ]
        assert walk == expected_walk, walk
        assert lab.view(session)["center"] == [2, 1]

        # Same original number/parameters reclaim the same fixed receipt.
        assert lab.lens_status() == order
        assert lab.lens_change() == order
        assert lab.lens_confirm() == order

        signed = lab.close("lens-auto-record", session=session)
        record = signed["record"]
        expected_record = {
            "receipt_id": "lens-auto-record", "session": session,
            "through_sequence": 3,
            "walk": expected_walk,
            "coverage": [[1, 0], [1, 1], [2, 1]], "coverage_count": 3,
            "lens_change": order["receipt"],
        }
        assert record == expected_record, json.dumps(record, ensure_ascii=False)

        lab.restart()
        assert lab.get("/records", receipt_id="lens-auto-record")["record"] == expected_record
        assert lab.lens_status() == order
        print(json.dumps(record, ensure_ascii=False))
        print("LENS AUTO CHECK PASS")


if __name__ == "__main__":
    main()
