from model.taxonomy import sector_for, add_taxonomy


def test_industry_lookup_and_unknown():
    assert sector_for("Dyes/Pigments") == ("Materials", "Chemicals")
    assert sector_for("No Such Industry") == ("Other", "Unclassified")


def test_add_taxonomy_sets_fields_on_every_company():
    cos = {"A": {"industry": "Dyes/Pigments"}, "B": {"financials": {"industry": "No Such Industry"}}, "C": {}}
    add_taxonomy(cos)
    assert cos["A"]["sector"] == "Materials"
    assert cos["B"]["sub_sector"] == "Unclassified"
    assert cos["C"]["sector"] == "Other"
