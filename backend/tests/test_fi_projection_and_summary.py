"""The Fixed Income projection typed on the form, and the lead paragraphs the summary takes."""

from types import SimpleNamespace

from cytonn_weekly.fixed_income import weekly as fiw
from cytonn_weekly.weekly import inputs as wi


def test_the_projection_is_a_note_key():
    assert "inflation_projection" in wi.NOTE_KEYS


def test_typed_projection_is_a_supplied_block():
    inputs = SimpleNamespace(notes={"inflation_projection": "We expect inflation to remain within 7.2% - 7.5%."})
    block = fiw.inflation_projection_block(inputs, True)
    assert block["id"] == "inflation_projection" and block["kind"] == "supplied"
    assert "7.2%" in block["body_md"]


def test_missing_projection_is_asked_for_in_an_inflation_week_and_left_out_otherwise():
    inputs = SimpleNamespace(notes={})
    asked = fiw.inflation_projection_block(inputs, True)
    assert asked["kind"] == "unavailable" and "start screen" in asked["unblock"]
    assert fiw.inflation_projection_block(inputs, False) is None


def test_summary_takes_tbills_prospectus_and_projection_in_order():
    def block(id_, kind, text):
        return {"id": id_, "kind": kind, "body_md": text}

    blocks = [block("tbills", "computed", "T-bills paragraph."),
              block("tbond_prospectus", "computed", "Prospectus paragraph."),
              block("bidding_range", "supplied", "Bid range paragraph."),
              block("inflation_projection", "supplied", "Projection paragraph."),
              block("inflation_drivers", "computed", "Drivers are not a lead.")]
    assert fiw.compose_summary(blocks).split("\n\n") == [
        "T-bills paragraph.", "Prospectus paragraph.", "Bid range paragraph.", "Projection paragraph."]
